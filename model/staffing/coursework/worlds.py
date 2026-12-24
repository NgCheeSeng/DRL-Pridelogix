"""Expanded synthetic world builder with delay-enriched training and severe delay/overload stress.

Reuses the exact immutable SQLite/CSV storage format of `model.staffing.data.store` while
parameterizing arrival delays, customs clearance shocks, worker disruption rates, and demand scale.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import heapq
import json
from pathlib import Path
import platform
import tempfile
import tomllib
from importlib.metadata import version
from typing import Any

import numpy as np
import sqlalchemy as sa

from model.staffing.config import (
    DATA,
    ROOT,
    W,
    canonical,
    days,
    digest,
    hours,
    instant,
    minute,
    month,
    neighbor,
    read,
    save,
    sha,
    stamp,
)
from model.staffing.data.generator import STREAMS
from model.staffing.data.store import TABLES, load_tables, meta as v4_meta
from pridelogix.inbound import distribution_for, partition_full_cycle


def load_coursework_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = Path(path) if path else (ROOT / "config" / "coursework.toml")
    return tomllib.loads(cfg_path.read_text(encoding="utf-8"))


def generate_world_tables(seed: int, dataset_cfg: dict[str, Any], regime: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Generate exogenous warehouse world tables with configurable demand scale, customs & gate delays."""
    scale = float(regime["scale"])
    customs_prob = float(regime["customs"])
    jitter_min = int(regime["gate_jitter_min"])
    jitter_max = int(regime["gate_jitter_max"])
    disruption_prob = float(regime["disruption"])
    fixed_lag = regime.get("fixed_pickup_lag")

    def rng(stream: str, key: int):
        return np.random.default_rng([seed, STREAMS[stream], key])

    customers = int(dataset_cfg["customers"])
    entrants = int(dataset_cfg["entrants"])
    rates = dataset_cfg["rates"]
    season = dataset_cfg["season"]
    cancel_prob = float(dataset_cfg["cancel"])
    reserve_dist = dataset_cfg["reserve"]

    profiles, raw, truth, events, arrivals, workforce = [], [], [], [], [], []
    for c in range(customers + entrants):
        gen = rng("customers", c)
        cid = f"C{c + 1:03}"
        start = 0 if c < customers else int(gen.integers(12, 19))
        rate = rates[c % 4] * gen.uniform(0.75, 1.30)
        created = minute(month(start), -15 * 1440 if not start else 0)
        profiles.append(dict(id=cid, created_at=stamp(created), segment=str(c % 4)))
        for i in range(start, 24):
            available = [d for d in days(month(i), month(i + 1)) if hours(d)]
            draws = gen.poisson(rate * season[i % 12] * scale)
            for k in range(draws):
                day = available[int(gen.integers(len(available)))]
                submit = max(created, minute(day, int(gen.integers(480, 1000)) - 1440 * int(gen.integers(1, 15))))
                vehicle = "container" if gen.random() < (0.72, 0.40, 0.56, 0.32)[c % 4] else "lorry"
                box = vehicle == "container"
                for j in range(1 + int(gen.random() < 0.18)):
                    key = ((c * 24 + i) * 10000 + k) * 2 + j
                    size = str(gen.choice(["20ft", "40ft", "40ft_high_cube"], p=[0.47, 0.42, 0.11])) if box else "truck_lorry"
                    cargo = "loose" if gen.random() < (0.83 if box else 0.09) else "palletised"
                    qty = int(gen.integers(250, 1501) if cargo == "loose" else gen.integers(3, 27))
                    raw.append(dict(
                        id=f"R{key:07}",
                        customer_id=cid,
                        submitted_at=stamp(submit),
                        requested_day=day.isoformat(),
                        vehicle=vehicle,
                        size=size,
                        cargo=cargo,
                        quantity=qty,
                        unit="cartons" if cargo == "loose" else "pallets",
                        urgent=int(gen.random() < 0.10),
                        eta=int(gen.integers(480, 840)),
                    ))
                    duration = rng("workload", key).triangular(*distribution_for(size, cargo))
                    fixed, unload, check, putaway = partition_full_cycle(duration, vehicle)
                    lag_val = int(fixed_lag) if fixed_lag is not None else int(rng("collection", key).integers(W.pickup[0], W.pickup[1] + 1))
                    truth.append(dict(
                        request_id=raw[-1]["id"],
                        setup=fixed,
                        unload=unload,
                        checking=check,
                        putaway=putaway,
                        lag=lag_val,
                    ))

    released: list[tuple[int, tuple[date, str]]] = []
    booked: Counter[tuple[date, str]] = Counter()
    for r in sorted(raw, key=lambda x: (x["submitted_at"], x["id"])):
        rid = r["id"]
        key = int(rid[1:])
        g, ag = rng("booking", key), rng("gate", key)
        d = date.fromisoformat(r["requested_day"])
        submit = instant(r["submitted_at"])

        def add_event(kind: str, when: int, service: date | None = None, eta: int | None = None, delay: int = 0) -> None:
            events.append(dict(
                id=f"{rid}-{len(events):06}",
                request_id=rid,
                kind=kind,
                service_day=service.isoformat() if service else None,
                eta=eta,
                effective_at=stamp(when),
                recorded_at=stamp(when + delay),
            ))

        add_event("submitted", submit, d, r["eta"])
        decision = submit + 1
        while released and released[0][0] <= decision:
            booked[heapq.heappop(released)[1]] -= 1
        vehicle = r["vehicle"]
        cap = 3 if vehicle == "container" else 5
        target = d
        if booked[d, vehicle] >= cap:
            if g.random() < 0.55:
                target = neighbor(d)
            if booked[target, vehicle] >= cap:
                add_event("waitlisted" if g.random() < 0.55 else "rejected", decision)
                continue
        booked[target, vehicle] += 1
        add_event("confirmed" if target == d else "postponed", decision, target, r["eta"])
        eta = minute(target, r["eta"])
        if g.random() < cancel_prob:
            cancel_t = int(g.integers(decision + 1, eta))
            add_event("cancelled", cancel_t, target)
            heapq.heappush(released, (cancel_t, (target, vehicle)))
            continue
        delay = int(ag.integers(jitter_min, jitter_max))
        if ag.random() < customs_prob:
            delay += int(ag.integers(2, 6)) * 1440
        gate = max(hours(target)[0], eta + delay)
        if delay > 60:
            add_event("eta", eta - 30, target, gate, delay=10)
        arrivals.append(dict(request_id=rid, occurred_at=stamp(gate), recorded_at=stamp(gate)))

    # Generate 32 months of workforce supply (24 study months + 8 drain-buffer months for severe stress)
    for d in days(month(0), month(32)):
        if not hours(d):
            continue
        key = d.toordinal()
        g = rng("cap", key)
        cap = int(g.integers(4, 7) if g.random() < 0.15 else g.integers(7, 11))
        dis = rng("disruption", key)
        absent = int(dis.integers(1, 4)) if dis.random() < disruption_prob else 0
        workforce.append(dict(
            day=d.isoformat(),
            cap=min(cap, W.max_headcount),
            published_at=stamp(hours(neighbor(d, -1))[1] - 1),
            disrupted=int(absent > 0),
            absences=absent,
            offered=int(rng("reserves", key).choice(5, p=reserve_dist)),
            disclosed_at=stamp(hours(d)[0]),
        ))
    return dict(
        customers=profiles,
        requests=raw,
        request_events=events,
        arrivals=arrivals,
        workforce=workforce,
        simulator_truth=truth,
    )


def write_world_folder(
    folder: Path,
    seed: int,
    split: str,
    regime_name: str,
    dataset_cfg: dict[str, Any],
    regime_cfg: dict[str, Any],
    dataset_id: str,
) -> str:
    rows = generate_world_tables(seed, dataset_cfg, regime_cfg)
    identity = dict(
        contract=DATA,
        dataset=dataset_id,
        split=split,
        regime=regime_name,
        seed=seed,
        scale=float(regime_cfg["scale"]),
        customs=float(regime_cfg["customs"]),
        disruption=float(regime_cfg["disruption"]),
        streams=STREAMS,
        calendar=["2025-01-01", "2026-12-31"],
        generator=sha(Path(__file__)),
        config=digest([dataset_cfg, regime_cfg, W.model_dump(mode="json")]),
    )
    rows["dataset_meta"] = [dict(id=k, value=canonical(v)) for k, v in identity.items()]
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        raise FileExistsError(folder)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "frozen"
        stage.mkdir()
        engine = sa.create_engine(sa.URL.create("sqlite", database=str(stage / "warehouse.db")), poolclass=sa.pool.NullPool)
        with engine.begin() as sql:
            sql.exec_driver_sql("PRAGMA foreign_keys=ON")
            v4_meta.create_all(sql)
            for table in TABLES:
                if rows[table.name]:
                    sql.execute(table.insert(), rows[table.name])
        records = load_tables(stage, export=True)
        times = [v for rs in records.values() for r in rs for k, v in r.items() if k.endswith("_at") and v]
        save(
            stage / "manifest.json",
            dict(
                identity,
                canonical=digest(records),
                bounds=[min(times), max(times)],
                python=platform.python_version(),
                packages={p: version(p) for p in ("numpy", "sqlalchemy", "pydantic")},
                counts={k: len(v) for k, v in records.items()},
                files={p.name: sha(p) for p in stage.iterdir()},
                outcomes=Counter(r["kind"] for r in rows["request_events"]),
                mix=Counter(r["vehicle"] + "-" + r["cargo"] for r in rows["requests"]),
                absences=Counter(r["absences"] for r in rows["workforce"]),
            ),
        )
        stage.rename(folder)
    return sha(folder / "manifest.json")


def load_coursework_world(root: Path, split: str, seed: int) -> dict[str, list[dict[str, Any]]]:
    root = Path(root)
    catalog = read(root / "bundle.json")
    name = f"{split}/seed_{seed}"
    folder = root / name
    mfile = folder / "manifest.json"
    if catalog["contract"] != DATA or sha(mfile) != catalog["worlds"][name]:
        raise ValueError(f"Incompatible manifest {name}")
    m = read(mfile)
    files = {p.name: sha(p) for p in folder.iterdir() if p.name != "manifest.json"}
    if files != m["files"] or m["contract"] != DATA or m["split"] != split or m["seed"] != seed:
        raise ValueError(f"Invalid inputs for {name}")
    records = load_tables(folder, export=False)
    if digest(records) != m["canonical"]:
        raise ValueError(f"Canonical digest mismatch for {name}")
    return records


def build_coursework_dataset(out_dir: Path, *, cfg_path: Path | None = None, overwrite: bool = False) -> dict[str, Any]:
    cfg = load_coursework_config(cfg_path)
    out = Path(out_dir).resolve()
    protected = (
        (ROOT / "data" / "operational").resolve(),
        (ROOT / "model" / "artifacts" / "ppo-plus").resolve(),
    )
    if any(out == p or out.is_relative_to(p) for p in protected):
        raise ValueError(f"Refusing to write inside protected path: {out}")
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"Dataset directory already exists: {out}")
        import shutil
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=False)

    splits = cfg["splits"]
    regimes = cfg["regimes"]
    dataset_cfg = cfg["dataset"]

    # Map split -> (seeds, regime_name)
    plan: list[tuple[str, list[int], str]] = [
        ("training_normal", list(splits["training_normal"]), "normal"),
        ("training_delay", list(splits["training_delay"]), "delay_enriched"),
        ("validation_normal", list(splits["validation_normal"]), "normal"),
        ("validation_delay", list(splits["validation_delay"]), "delay_enriched"),
        ("evaluation", list(splits["evaluation"]), "normal"),
        ("delay_storm", list(splits["delay_storm"]), "delay_storm"),
        ("overload_16", list(splits["overload_16"]), "overload_16"),
        ("overload_20", list(splits["overload_20"]), "overload_20"),
        ("compound_shock", list(splits["compound_shock"]), "compound_shock"),
    ]

    all_seeds = [s for _, ss, _ in plan for s in ss]
    if len(all_seeds) != len(set(all_seeds)):
        raise ValueError("Duplicate seeds detected across splits")

    catalog: dict[str, Any] = {
        "contract": DATA,
        "coursework_version": "drl-pridelogix.coursework.1",
        "config": cfg,
        "warehouse": W.model_dump(mode="json"),
        "worlds": {},
        "world_regimes": {},
    }
    for split, seeds, regime_name in plan:
        regime_cfg = regimes[regime_name]
        for s in seeds:
            name = f"{split}/seed_{s}"
            catalog["worlds"][name] = write_world_folder(
                out / name, s, split, regime_name, dataset_cfg, regime_cfg, out.name
            )
            catalog["world_regimes"][name] = regime_name
        print(f"[worlds] built {split} ({regime_name}): {len(seeds)} worlds", flush=True)

    save(out / "bundle.json", catalog)
    return {"out_dir": str(out), "total_worlds": len(catalog["worlds"]), "bundle_sha256": sha(out / "bundle.json")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m model.staffing.coursework.worlds")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "synthetic" / "coursework-v4")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    res = build_coursework_dataset(args.out, cfg_path=args.config, overwrite=args.overwrite)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
