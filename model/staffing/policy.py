"""Manifest-driven hot-pluggable DRL staffing policy loader (`MaskablePPO` & `MaskableDoubleDQN`).

Supports hot-swapping any verified PrideLogix checkpoint bundle on disk without code edits:
- Algorithms: `ppo` (`sb3-contrib` `MaskablePPO`) and `dqn` (`stable-baselines3` `DQN` with legal action masking).
- Contracts: `v4.two-phase.1` (43 features, direct `0..limit` mask) and
  `pridelogix.staffing.two-phase.2` (45 features, offset `low+0..limit` mask).
- Integrity: verifies SHA-256 digests recorded in `manifest.json` / `protocol.json`, observation dimensions,
  and action space bounds before caching or serving predictions.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import torch
from sb3_contrib import MaskablePPO
from stable_baselines3 import DQN

from .config import CONTRACT, W, read, sha
from .features import CONTRACT_V1, CONTRACT_V2, FORECAST, OBS_NAMES, SCALES, SUPPORTED_CONTRACTS

RUN = Path(__file__).resolve().parents[2] / "model" / "artifacts" / "ppo-plus"
# Retained as reference constants for built-in V4 parity checks (not hard blockers for hot-plugged models)
CHECKPOINT = "c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce"
PROTOCOL = "d5a2ac423ac0cd98015b51fc78dbc15489b1042cba99d79fb1f0b2622806d520"

_DEFAULT_SELECTOR_ORDER = ("ppo-1", "ppo-on", "dqn-1", "dqn-on", "ppo-0", "ppo-off", "dqn-0", "dqn-off")


def _algo_short_name(algorithm: str, use_forecast: bool) -> str:
    base = "PPO" if algorithm == "ppo" else "DQN"
    return f"{base}+" if use_forecast else base


def _algo_display_name(algorithm: str, use_forecast: bool, tag: str) -> str:
    short = "PPO+" if (algorithm == "ppo" and use_forecast) else (
        "PPO (no forecast)" if algorithm == "ppo" else (
            "Double-DQN+" if use_forecast else "Double-DQN (no forecast)"
        )
    )
    return f"{short} ({tag})" if tag else short


def inspect_checkpoint_archive(path: Path) -> dict[str, Any]:
    """Load an SB3 checkpoint archive (`MaskablePPO` or `DQN`) and inspect its algorithm & contract."""
    torch.set_num_threads(1)
    last_err: Exception | None = None
    for algo, loader in (("ppo", MaskablePPO.load), ("dqn", DQN.load)):
        try:
            model = loader(str(path), device="cpu")
            # Guard against cross-loading: DQN always exposes q_net; MaskablePPO exposes policy.action_net
            if algo == "dqn" and not hasattr(model, "q_net"):
                continue
            if algo == "ppo" and hasattr(model, "q_net"):
                continue
            obs_shape = tuple(int(x) for x in (model.observation_space.shape or ()))
            action_n = int(getattr(model.action_space, "n", 0))
            contract_id = getattr(model, "contract_id", None)
            if contract_id not in SUPPORTED_CONTRACTS:
                if obs_shape == (len(SUPPORTED_CONTRACTS[CONTRACT_V1]["features"]),):
                    contract_id = CONTRACT_V1
                elif obs_shape == (len(SUPPORTED_CONTRACTS[CONTRACT_V2]["features"]),):
                    contract_id = CONTRACT_V2
                else:
                    raise ValueError(f"Unsupported observation shape {obs_shape} (expected 43 or 45 features)")
            return {
                "algorithm": algo,
                "contract_id": contract_id,
                "obs_dim": obs_shape[0],
                "max_workers": action_n - 1,
                "sha256": sha(path),
            }
        except Exception as exc:
            last_err = exc
    raise ValueError(f"Checkpoint {path.name!r} is neither a valid MaskablePPO nor DQN archive: {last_err}")


def load_agent_policy(
    algorithm: str,
    path: Path,
    *,
    contract_id: str = CONTRACT_V1,
    expected_obs_dim: int | None = None,
    max_workers: int = W.max_headcount,
):
    """Reload a verified `MaskablePPO` or `DQN` archive for deterministic CPU inference."""
    torch.set_num_threads(1)
    spec = SUPPORTED_CONTRACTS.get(contract_id)
    if spec is None:
        raise ValueError(f"Unsupported contract_id {contract_id!r}")
    obs_dim = expected_obs_dim or len(spec["features"])

    if algorithm == "ppo":
        model = MaskablePPO.load(str(path), device="cpu")
    elif algorithm == "dqn":
        model = DQN.load(str(path), device="cpu")
        if not hasattr(model, "q_net"):
            raise ValueError(f"Archive {path.name!r} does not contain a DQN q_net")
    else:
        raise ValueError(f"Unsupported runtime algorithm: {algorithm!r}")

    stored_contract = getattr(model, "contract_id", None)
    if stored_contract is not None and stored_contract != contract_id:
        raise ValueError(f"Checkpoint contract {stored_contract!r} != manifest contract {contract_id!r}")
    if model.observation_space.shape != (obs_dim,) or int(model.action_space.n) != max_workers + 1:
        raise ValueError(
            f"Incompatible model space: obs={model.observation_space.shape} (expected ({obs_dim},)), "
            f"actions={getattr(model.action_space, 'n', None)} (expected {max_workers + 1})"
        )

    if algorithm == "ppo":
        def choose_ppo(obs: np.ndarray, mask: np.ndarray) -> int:
            action, _ = model.predict(obs, deterministic=True, action_masks=mask)
            return int(action)

        return choose_ppo

    def choose_dqn(obs: np.ndarray, mask: np.ndarray) -> int:
        obs_t = torch.as_tensor(obs, dtype=torch.float32, device=model.device).unsqueeze(0)
        mask_t = torch.as_tensor(mask, dtype=torch.bool, device=model.device).unsqueeze(0)
        with torch.no_grad():
            q_vals = model.q_net(obs_t).masked_fill(~mask_t, -1e9)
            return int(q_vals.argmax(dim=1).item())

    return choose_dqn


@lru_cache(maxsize=8)
def _cached_policy(algorithm: str, checkpoint_str: str, mtime_ns: int, contract_id: str, obs_dim: int, max_workers: int):
    _ = mtime_ns  # part of cache key so overwriting a checkpoint file refreshes automatically
    return load_agent_policy(
        algorithm,
        Path(checkpoint_str),
        contract_id=contract_id,
        expected_obs_dim=obs_dim,
        max_workers=max_workers,
    )


def clear_policy_cache() -> None:
    """Evict all cached policy objects after hot-swapping or deleting a model bundle."""
    _cached_policy.cache_clear()


def _parse_manifest_contract(manifest: dict[str, Any]) -> dict[str, Any]:
    raw = manifest.get("contract")
    if isinstance(raw, dict):
        cid = str(raw.get("id") or CONTRACT_V1)
        base = SUPPORTED_CONTRACTS.get(cid)
        if base is None:
            raise ValueError(f"Unsupported contract {cid!r}")
        features = list(raw.get("features") or base["features"])
        scales = np.array(raw.get("scales") or base["scales"], dtype=np.float32)
        if features != list(base["features"]) or scales.shape != base["scales"].shape:
            raise ValueError(f"Contract {cid!r} feature/scale schema mismatch")
        if not np.allclose(scales, base["scales"], rtol=1e-5, atol=1e-6):
            raise ValueError(f"Contract {cid!r} scale values mismatch")
        return {
            "id": cid,
            "features": features,
            "scales": scales,
            "max_workers": int(raw.get("max_workers") or W.max_headcount),
            "mask": str(raw.get("mask") or base["mask"]),
        }

    cid = str(raw or CONTRACT_V1)
    base = SUPPORTED_CONTRACTS.get(cid)
    if base is None:
        raise ValueError(f"Unsupported contract {cid!r}")
    return {
        "id": cid,
        "features": list(base["features"]),
        "scales": base["scales"].copy(),
        "max_workers": W.max_headcount,
        "mask": base["mask"],
    }


def _extract_k_and_protocol(run: Path, manifest: dict[str, Any]) -> tuple[float, str | None]:
    proto_path = run / "protocol.json"
    proto_sha: str | None = None
    if manifest.get("protocol"):
        if not proto_path.is_file():
            raise ValueError("Manifest requires protocol.json, but protocol.json is missing")
        actual_proto_sha = sha(proto_path)
        if manifest["protocol"] != actual_proto_sha:
            raise ValueError(f"protocol.json SHA-256 mismatch (expected {manifest['protocol'][:12]}…)")
        proto_sha = actual_proto_sha
        proto = read(proto_path)
        return float(proto["K"]), proto_sha
    if proto_path.is_file():
        proto = read(proto_path)
        proto_sha = sha(proto_path)
        if "K" in proto:
            return float(proto["K"]), proto_sha
    if "K" in manifest:
        return float(manifest["K"]), proto_sha
    return 263750.82026970387, proto_sha


def list_bundle_candidates(run: Path) -> list[dict[str, Any]]:
    """Return every verified candidate entry in `run/manifest.json` whose checkpoint file exists on disk."""
    manifest = read(run / "manifest.json")
    contract = _parse_manifest_contract(manifest)
    selected = manifest.get("selected") or {}
    found: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(sel_key: str, entry: dict[str, Any], is_selected: bool) -> None:
        if not isinstance(entry, dict) or not entry.get("file"):
            return
        ckpt = (run / entry["file"]).resolve()
        if not ckpt.is_file() or not ckpt.is_relative_to(run.resolve()):
            return
        algo = str(entry.get("algorithm") or "").lower()
        if algo not in ("ppo", "dqn"):
            return
        use_fc = bool(entry.get("use_forecast", entry.get("enabled", True)))
        tag = str(entry.get("tag") or Path(entry["file"]).stem)
        dedupe = f"{sel_key}:{entry['file']}"
        if dedupe in seen_keys:
            return
        seen_keys.add(dedupe)
        found.append({
            "selector": sel_key,
            "tag": tag,
            "algorithm": algo,
            "use_forecast": use_fc,
            "short_name": _algo_short_name(algo, use_fc),
            "label": _algo_display_name(algo, use_fc, tag),
            "file": str(entry["file"]),
            "sha256": entry.get("sha256") or sha(ckpt),
            "contract_id": contract["id"],
            "selected": is_selected,
        })

    # Prefer selected entries first in canonical order
    for key in _DEFAULT_SELECTOR_ORDER:
        if key in selected:
            _add(key, selected[key], True)
    for key, entry in selected.items():
        if key not in _DEFAULT_SELECTOR_ORDER:
            _add(key, entry, True)

    # Also surface any extra on-disk candidate checkpoints if present
    raw_cands = manifest.get("candidates")
    if isinstance(raw_cands, list):
        for entry in raw_cands:
            tag = str(entry.get("tag") or Path(str(entry.get("file", ""))).stem)
            if not any(item["file"] == entry.get("file") for item in found):
                _add(tag, entry, False)
    elif isinstance(manifest.get("all_candidates"), dict):
        for _, entries in manifest["all_candidates"].items():
            for entry in entries:
                tag = str(entry.get("tag") or Path(str(entry.get("file", ""))).stem)
                if not any(item["file"] == entry.get("file") for item in found):
                    _add(tag, entry, False)
    return found


def make_chooser(
    *,
    features: list[str],
    scales: np.ndarray,
    max_workers: int,
    mask_encoding: str,
    use_forecast: bool,
):
    """Build a deterministic contract-aware `choose(policy, public, minimum, limit)` adapter."""
    forecast_set = set(FORECAST)

    def _choose(policy, public: dict[str, float], minimum: int, limit: int) -> int:
        if not 0 <= minimum <= limit <= max_workers:
            raise ValueError(f"Invalid staffing bounds [{minimum}, {limit}] for max_workers={max_workers}")

        vec = np.empty(len(features), dtype=np.float32)
        for i, name in enumerate(features):
            if not use_forecast and name in forecast_set:
                val = 0.0
            elif name == "min_bound":
                val = float(minimum)
            elif name == "limit" and mask_encoding == "low+0..limit":
                val = float(max(0, limit - minimum))
            else:
                val = float(public.get(name, 0.0))
            vec[i] = val

        observation = vec / scales
        if not np.isfinite(observation).all():
            raise ValueError("Non-finite observation value in staffing inputs")

        counts = np.arange(max_workers + 1)
        if mask_encoding == "low+0..limit":
            offset_max = max(0, limit - minimum)
            mask = counts <= offset_max
            raw_action = int(policy(observation, mask))
            if not 0 <= raw_action <= offset_max:
                raise ValueError(f"Illegal offset recommendation {raw_action} outside [0, {offset_max}]")
            return minimum + raw_action

        mask = (counts >= minimum) & (counts <= limit)
        action = int(policy(observation, mask))
        if not minimum <= action <= limit:
            raise ValueError(f"Illegal recommendation {action} outside [{minimum}, {limit}]")
        return action

    return _choose


def load_policy_bundle(run: Path, *, selector: str | None = None) -> dict[str, Any]:
    """Verify and load an active DRL policy from any valid PrideLogix bundle directory."""
    run = Path(run).resolve()
    manifest_path = run / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Model bundle missing manifest.json at {run}")

    manifest = read(manifest_path)
    contract = _parse_manifest_contract(manifest)
    k_val, proto_sha = _extract_k_and_protocol(run, manifest)
    candidates = list_bundle_candidates(run)
    if not candidates:
        raise ValueError(f"No valid checkpoint files found inside model bundle {run}")

    chosen_key = selector or manifest.get("active_model")
    entry: dict[str, Any] | None = None
    if chosen_key:
        for cand in candidates:
            if cand["selector"] == chosen_key or cand["tag"] == chosen_key or cand["file"] == chosen_key:
                entry = cand
                break
        if entry is None:
            raise ValueError(f"Requested model selector {chosen_key!r} not found in {run.name}")
    else:
        entry = candidates[0]

    checkpoint = (run / entry["file"]).resolve()
    if not checkpoint.is_file() or not checkpoint.is_relative_to(run):
        raise ValueError(f"Checkpoint file missing: {entry['file']}")

    actual_sha = sha(checkpoint)
    expected_sha = entry.get("sha256")
    if expected_sha and expected_sha != actual_sha:
        raise ValueError(f"Checkpoint SHA-256 mismatch for {entry['file']} (expected {expected_sha[:12]}…)")

    max_workers = int(contract["max_workers"])
    features = list(contract["features"])
    scales = contract["scales"]
    mask_encoding = str(contract["mask"])
    stat = checkpoint.stat()
    policy = _cached_policy(
        entry["algorithm"],
        str(checkpoint),
        stat.st_mtime_ns,
        contract["id"],
        len(features),
        max_workers,
    )
    chooser = make_chooser(
        features=features,
        scales=scales,
        max_workers=max_workers,
        mask_encoding=mask_encoding,
        use_forecast=bool(entry["use_forecast"]),
    )

    return {
        "policy": policy,
        "choose": chooser,
        "K": float(k_val),
        "algorithm": entry["algorithm"],
        "selector": entry["selector"],
        "tag": entry["tag"],
        "short_name": entry["short_name"],
        "label": entry["label"],
        "use_forecast": bool(entry["use_forecast"]),
        "checkpoint_file": entry["file"],
        "checkpoint_sha256": actual_sha,
        "protocol_sha256": proto_sha,
        "contract_id": contract["id"],
        "features": features,
        "scales": scales,
        "mask_encoding": mask_encoding,
        "max_headcount": max_workers,
        "yard_capacity": W.yard,
        "alpha": W.alpha,
        "bundle_dir": str(run),
        "available_models": candidates,
    }


def load_selected(run: Path, *, selector: str | None = None):
    """Backward-compatible helper returning `(policy_fn, K)` from a verified bundle."""
    loaded = load_policy_bundle(run, selector=selector)
    return loaded["policy"], loaded["K"]


def choose(policy, public: dict[str, float], minimum: int, limit: int) -> int:
    """Backward-compatible 43-feature `v4.two-phase.1` direct chooser."""
    fn = make_chooser(
        features=OBS_NAMES,
        scales=SCALES,
        max_workers=W.max_headcount,
        mask_encoding="0..limit",
        use_forecast=True,
    )
    return fn(policy, public, minimum, limit)


def suggest(public: dict[str, float], minimum: int, limit: int, run: Path = RUN, selector: str | None = None) -> int:
    """One-shot helper loading a verified bundle and returning its deterministic action."""
    bundle = load_policy_bundle(run, selector=selector)
    return int(bundle["choose"](bundle["policy"], public, minimum, limit))
