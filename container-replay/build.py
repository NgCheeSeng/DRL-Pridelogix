"""Export a standalone, offline replay using the study's original policies.

Keep the display-only diagnostics local to this single-threaded exporter.
Run with python -B container-replay/build.py.
"""
from dataclasses import asdict
from hashlib import sha256
from heapq import heappop
import json
from pathlib import Path
import sys
from unittest.mock import patch

import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from model import scheduling_policies
from model.container_env import CONTINUE, INTERRUPT, RESUME, WAIT
from model.container_evaluation import replay_day
from model.container_study import ledger, settings_for_study
from model.dispatch_study import hash_value
from model.scheduling_env import generate_splits, make_env
from model.scheduling_experiment import load_checkpoint
from model.scheduling_policies import bounded_astar, fcfs, torch_policy

RUN = HERE.parent / "model/results/training/container-dispatch-v3/full-20261217"
ARM = RUN / "enabled"
NAMES = {"fcfs": "FCFS", "astar": "Bounded A*", "dqn": "DQN (deep Q-learning)"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def identifier(full_id):
    return int(full_id.split("-")[-1]) if full_id else None


def verb(a):
    if a == CONTINUE:
        return "Continue"
    if a == RESUME:
        return "Resume"
    if a == WAIT:
        return "Wait"
    return "Switch" if a >= INTERRUPT else "Start"


def trace_search(policy, features, mask):
    """Observe the shared search's final heap and any goal it removed to return."""
    frontier = []
    goal = []
    expanded = 0

    def observe_pop(queue):
        nonlocal frontier, expanded
        frontier = queue  # Keep the live list so the final pushes are included.
        node = heappop(queue)
        if node[3].options:
            expanded += 1
        else:
            goal.append(node)
        return node

    with patch.object(scheduling_policies, "heappop", observe_pop):
        chosen = policy(features, mask)
    ranked = sorted(frontier + goal)
    check(ranked and ranked[0][2] == chosen, "A* diagnostic mismatch")
    best = {}
    for loss, _, root, _ in ranked:
        best.setdefault(root, loss)
    return chosen, expanded, best


def trace_day(env, policy, key, index, seed, net):
    frames, inputs = [], []

    @torch.inference_mode()
    def observe(features, mask):
        legal = env.options
        scores, expanded = {}, None
        if key == "astar" and len(legal) > 1:
            chosen, expanded, scores = trace_search(policy, features, mask)
        else:
            chosen = policy(features, mask)
        check(chosen in legal, "Masked choice")
        inputs.append((features.tobytes(), mask.tobytes()))
        frame = {"action": verb(chosen), "choices": []}
        if expanded is not None:
            frame["expanded"] = expanded
        if key == "dqn" and len(legal) > 1:
            values, _ = net(torch.as_tensor(features))
            scores = {a: values[a].item() for a in legal}
            check(max(scores, key=scores.get) == chosen, "DQN score mismatch")
        for a in legal:
            i = env.target(a)
            target = identifier(env.jobs[i].job.id) if i is not None else None
            choice = {"verb": verb(a), "id": target}
            if a in scores:
                choice["value"] = scores[a]
            frame["choices"].append(choice)
            if a == chosen:
                frame["id"] = target
        frames.append(frame)
        return chosen

    summary, trace = replay_day(env, observe, index, seed + index, detailed=True)
    check(not summary["violations"], str(summary["violations"]))
    for i, (frame, decision) in enumerate(zip(frames, trace["decisions"], strict=True)):
        c = decision["components"]
        check(decision["at"] == 480 + 15*i and identifier(decision["target"]) == frame["id"],
              "Bad time or target")
        frame.update(phase=c["phase"], reward=decision["reward"],
                     costs=[c[k] for k in ("wait_cost", "pause_cost", "switch_cost", "unfinished_split_cost")],
                     public={identifier(row["id"]): [row["score"], row["p50_finish"], row["p90_release"]]
                             for row in decision["visible"] if row["status"] not in ("released", "not_arrived")})
    ends = {identifier(row["id"]): {k: v for k, v in row.items() if k != "id"} for row in trace["outcomes"]}
    export = {"steps": frames, "ends": ends, "completed": summary["completed"],
              "urgent": summary["urgent_completed"], "cost": summary["cost"],
              "reward": summary["reward"], "waits": summary["waits"], "pauses": summary["pauses"]}
    return summary, trace, export, inputs


def main():
    torch.set_num_threads(1)
    hashes = dict(reversed(line.split("  ", 1)) for line in (RUN / "SHA256SUMS.txt").read_text().splitlines())

    def read(path):
        data = (RUN / path).read_bytes()
        check(sha256(data).hexdigest() == hashes[path], f"Changed study file {path}")
        return json.loads(data)

    protocol = read("protocol.json")
    sel = read("enabled/manifest.json")["selected"][NAMES["dqn"]]
    results = {(r["seed"], r["policy"]): r for r in read("enabled/heldout.json")}
    week = {(r["day"], r["policy"]): r for r in read("enabled/weekly-replay.json")}
    settings = settings_for_study(full=True)
    budget = settings.astar_expansions
    check(settings.rules.interruptions and protocol["settings"]["astar_expansions"] == budget, "Changed rules")
    splits = generate_splits(settings.scenario_seeds, settings.rules, settings.full.shifts_per_seed)
    check(hash_value(ledger(splits)) == protocol["ledger_digest"], "Demand ledger mismatch")
    streams = splits["heldout"]
    net = load_checkpoint(ARM / sel["file"], sel["algorithm"], settings.rules, checksum=sel["sha256"])
    factories = {"fcfs": fcfs, "astar": bounded_astar(budget), "dqn": torch_policy(net)}
    days, observations = [], []
    week_checks = 0
    for key, name in NAMES.items():
        n = 0
        for seed in protocol["settings"]["scenario_seeds"]["heldout"]:
            if n == 60:
                break
            shifts = streams[seed]
            saved = results[seed, name]
            check(hash_value([asdict(d) for d in shifts]) == saved["digest"], "Seed digest mismatch")
            env = make_env(shifts, settings.rules)
            policy = factories[key](env, seed)
            for i in range(min(60 - n, len(shifts))):
                summary, trace, data, inputs = trace_day(env, policy, key, i, seed, net)
                check(summary == saved["daily"][i], f"Mismatch {name} seed {seed} index {i}")
                if n < 6:
                    check(week[summary["day"], name] == dict(policy=name, seed=seed,
                          interruptions_enabled=True, **trace), f"Weekly mismatch {name} {n}")
                    week_checks += 1
                orders = {identifier(o["id"]): o for o in trace["requests"]}
                if key == "fcfs":
                    days.append(dict(date=summary["day"], seed=seed, orders=orders,
                                     close=480 + summary["minutes"]))
                day = days[n]
                check((orders, seed, summary["day"]) == (day["orders"], day["seed"], day["date"]), "Pairing")
                day[key] = data
                if key == "astar":
                    observations.append(inputs)
                if key == "dqn":
                    day["forks"] = []
                    day["same"] = []
                    for j, (a, b) in enumerate(zip(day["astar"]["steps"], data["steps"], strict=True)):
                        same = observations[n][j] == inputs[j]
                        day["same"].append(int(same))
                        if same and (a["action"], a["id"]) != (b["action"], b["id"]):
                            day["forks"].append(j)
                n += 1
        check(n == 60, "Insufficient held-out scenarios")
        print(name, n, "matched days,", sum(d[key]["completed"] for d in days), "completed,",
              sum(len(d[key]["pauses"]) for d in days), "interruptions")
    check(week_checks == 18, "Missing first week")
    payload = dict(run=RUN.name, version=protocol["version"], budget=budget, dqn=sel, days=days)
    # Keep the export usable by itself from file://, including on another machine.
    source = HERE / "src"
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    html = (source / "layout.html").read_text(encoding="utf-8")
    for asset in ("style.css", "yard.js", "replay.js"):
        html = html.replace("{{" + asset + "}}", (source / asset).read_text(encoding="utf-8"))
    html = html.replace("{{study}}", data)
    check("{{study}}" not in html and "window.STUDY={" in html, "Invalid HTML template")
    (HERE / "index.html").write_text(html, encoding="utf-8", newline="\n")
    print("Matched weekly traces:", week_checks, "Orders:", sum(len(d["orders"]) for d in days),
          "Decisions:", 3 * sum(len(d["fcfs"]["steps"]) for d in days))
    print("Same-input disagreements (day, minute):",
          [(i+1, 480+j*15) for i, d in enumerate(days) for j in d["forks"]])


if __name__ == "__main__":
    main()
