"""V4.1 local pilot. Reuse the V4 loader and feature scales with a stricter staffing mask.

Only public manager observations enter the adapter. This is a transfer experiment.
The frozen checkpoint has never been trained under the changed service rules.
"""
from calendar import monthrange
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy import text

from model.staffing_v4.agents import load_agent_policy
from model.staffing_v4.config import CONTRACT, MYT, W, read, sha
from model.staffing_v4.env import OBS_NAMES, SCALES
from pridelogix.inbound import estimate
from pridelogix.pilot import due_at, lorry_outcome, weighted_hours

RUN = Path(__file__).resolve().parents[2] / "results/inbound-staffing-v4/full-a"
CHECKPOINT = "c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce"
PROTOCOL = "d5a2ac423ac0cd98015b51fc78dbc15489b1042cba99d79fb1f0b2622806d520"


@lru_cache(maxsize=1)
def load_selected(run):
    manifest = read(run / "manifest.json")
    entry = manifest["selected"]["ppo-1"]
    contract = manifest["contract"]
    checkpoint = run / "checkpoints/ppo-on-13.zip"
    if not (entry["enabled"] and entry["algorithm"] == "ppo" and entry["file"] == "checkpoints/ppo-on-13.zip"
            and manifest["protocol"] == PROTOCOL == sha(run / "protocol.json")
            and entry["sha256"] == CHECKPOINT == sha(checkpoint)
            and contract["id"] == CONTRACT and contract["features"] == OBS_NAMES
            and contract["scales"] == SCALES.tolist() and contract["max_workers"] == W.max_headcount
            and contract["mask"] == "0..limit" and contract["actions"] == ["COMMIT", "REVISE"]):
        raise ValueError("PPO+ checkpoint or contract mismatch")
    return load_agent_policy("ppo", checkpoint), read(run / "protocol.json")["K"]


def choose(policy, public, minimum, limit):
    observation = np.array([public[k] for k in OBS_NAMES], dtype=np.float32) / SCALES
    if not np.isfinite(observation).all() or not 0 <= minimum <= limit <= W.max_headcount:
        raise ValueError("Invalid staffing inputs")
    counts = np.arange(W.max_headcount + 1)
    mask = (counts >= minimum) & (counts <= limit)
    action = policy(observation, mask)
    if not minimum <= action <= limit:
        raise ValueError("Illegal recommendation")
    return action


def suggest(sql, inputs, forecast, rules, now, minimum, limit):
    """Present-time manager review. Never open a scenario truth file or predict dispatch."""
    policy, k = load_selected(RUN)
    day = date.fromisoformat(inputs["day"])
    next_day = date.fromisoformat(rules.next_working_day(day))
    through = rules.next_working_day(next_day)
    morning = inputs["phase"] == "REVISE"
    booked = inputs["committed"] or 0
    absent = inputs["absent"] or 0
    p = dict.fromkeys(OBS_NAMES, 0.)
    p.update(phase=int(morning), cap=inputs["cap"], limit=limit, weekday=day.weekday(),
             month=day.month, hours=8 if day.weekday() == 5 else 10, disclosed=int(morning),
             committed=booked, attending=booked-absent, absent=absent,
             offered=min(inputs["offered"] or 0, inputs["reserve_pool"] or 0),
             monthly_containers=forecast["containers"], monthly_lorries=forecast["lorries"],
             monthly_p50=forecast["p50"], monthly_p90=forecast["p90"], oldest_slack=2880,
             busy=int(forecast["regime"] == "busy"), quiet=int(forecast["regime"] == "quiet"),
             remaining_days=sum(rules.is_open(day.replace(day=i)) for i in
                                range(day.day, monthrange(day.year, day.month)[1]+1)))
    params = {"through": through, "now": now.isoformat(), "today": now.date().isoformat()}
    records = sql.execute(text("""
        SELECT b.id,b.day,r.vehicle_type,r.vehicle_format,r.cargo_type,
          (SELECT occurred_at FROM manager_events WHERE booking_id=b.id AND event='arrival') gate,
          (SELECT occurred_at FROM manager_events WHERE booking_id=b.id AND event='assign') assigned,
          (SELECT occurred_at FROM yard_events WHERE booking_id=b.id AND event='unloading_finish') unloaded,
          (SELECT occurred_at FROM yard_events WHERE booking_id=b.id AND event='stock_visible') visible,
          (SELECT occurred_at FROM yard_events WHERE booking_id=b.id AND event='empty_collection') collected
        FROM bookings b JOIN manager_requests r ON r.booking_id=b.id
        WHERE b.day<=:through AND json_extract(r.payload,'$.direction')='inbound'
          AND julianday(r.created_at)<=julianday(:now)
          AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=r.id AND o.outcome='cancelled')
        ORDER BY b.id"""), params).mappings()
    accrued = 0.
    for row in records:
        truck = row["vehicle_type"] == "lorry"
        fixed, work = estimate(row["vehicle_format"] or ("truck_lorry" if truck else "40ft"), row["cargo_type"])
        total = (fixed + work) / 60
        if not row["gate"]:
            group = "today" if row["day"] == inputs["day"] else "next" if row["day"] > inputs["day"] else "delayed"
            p[group + ("_lorries" if truck else "_containers")] += 1
            p[group + "_hours"] += total
            if group == "today":
                p["est_fixed"] += fixed
                p["est_work"] += work
            continue
        gate = datetime.fromisoformat(row["gate"]).astimezone(MYT)
        if gate > now:
            raise ValueError("Gate after pilot cutoff")
        if gate.strftime("%Y-%m") == inputs["day"][:7]:
            p["month_to_date"] += total
        if truck:
            unloaded = datetime.fromisoformat(row["unloaded"]) if row["unloaded"] else None
            outcome = lorry_outcome(gate, unloaded, now)
            accrued += outcome["driver_minutes"]
            if outcome["assumed"]:
                continue
            if not unloaded:
                p["oldest_lorry"] = max(p["oldest_lorry"], outcome["driver_minutes"])
        elif not row["collected"]:
            p["yard"] += 1
        if row["visible"]:
            continue
        if not truck:
            slack = (due_at(gate, "container", rules)-now).total_seconds()/60
            p["oldest_slack"] = min(slack, p["oldest_slack"])
            if slack < 0:
                p["overdue"] += 1
            elif slack <= 2880:
                p["due24" if slack <= 1440 else "due48"] += 1
        setup = done = 0.
        for s in sql.execute(text("""SELECT stage,start_at,end_at,workers FROM service_segments
              WHERE booking_id=:id AND julianday(recorded_at)<=julianday(:now)"""),
              {"id": row["id"], "now": params["now"]}).mappings():
            minutes = (datetime.fromisoformat(s["end_at"])-datetime.fromisoformat(s["start_at"])).total_seconds()/60
            if s["stage"] == "setup":
                setup += minutes
            else:
                done += minutes * (s["workers"]/4)**W.alpha
        if row["unloaded"]:
            setup, done = fixed, max(done, work * .72)
        elif row["assigned"]:
            p.update(active=1, setup_done=setup, work_done=done)
        p["backlog_fixed"] += max(0, fixed-setup)
        p["backlog_work"] += max(1, work-done)
    p["outside"] = max(0, p["yard"]-W.yard)
    p["yard"] = min(p["yard"], W.yard)
    for s in sql.execute(text("""SELECT service_day,attending,called FROM staffing_decisions
            WHERE phase='REVISE' AND service_day<=:today AND julianday(recorded_at)<=julianday(:now)"""),
            params).mappings():
        d = date.fromisoformat(s["service_day"])
        accrued += 6 * weighted_hours(8 if d.weekday()==5 else 10, s["attending"], s["called"])
    p["accrued"] = accrued / (accrued + k)
    return choose(policy, p, minimum, limit), p
