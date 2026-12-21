"""Independent retrospective reconciliation using the frozen ledger and physical segments."""
from collections import defaultdict
from math import isclose
import numpy as np

from ..config import T, hours, day_at, stamp, MYT


def require(test, message):
    if not test:
        raise ValueError("Audit: "+message)


def near(x,y,message):
    require(isclose(x,y,rel_tol=0,abs_tol=1e-6),f"{message}: {x} vs {y}")


def audit_requests(tables):
    """Account for the complete input ledger, including declined and out-of-horizon vehicles."""
    events = defaultdict(list)
    for row in tables["request_events"]:
        events[row["request_id"]].append(row["kind"])
    keys = {r["id"] for r in tables["requests"]}
    gates = {r["request_id"] for r in tables["arrivals"]}
    require(len(keys) == len(tables["requests"]) and set(events) == keys, "submission identities")
    require(len(gates) == len(tables["arrivals"]) and gates <= keys, "gate identities")
    require({r["request_id"] for r in tables["simulator_truth"]} == keys, "workload identities")
    for key, history in events.items():
        require(history.count("submitted") == 1, "missing or duplicate submission")
        require(sum(history.count(k) for k in ("confirmed", "postponed", "waitlisted", "rejected")) == 1,
                "missing or duplicate disposition")
        accepted = "confirmed" in history or "postponed" in history
        require(("cancelled" not in history or accepted) and
                (key in gates) == (accepted and "cancelled" not in history), "unresolved disposition")


def audit(env):
    sim,w=env.sim,env.world
    require(not env.rejected and not sim.open,"rejected decision or unfinished tail")
    logs=env.logs
    require(len(logs)%2==0,"missing decision phase")
    reg=reserve=capacity=0.
    paid={}
    for com,rev in zip(logs[::2],logs[1::2]):
        d=day_at(rev["at"])
        op,end=hours(d,w.cfg)
        supply=w.supply[d]
        count=com["action"]
        present=count-min(count,supply.absent)
        call=rev["action"]
        require(com["end"]==op==rev["at"] and rev["end"]==end and com["phase"]=="COMMIT"
                and rev["phase"]=="REVISE" and com["day"]==rev["day"]==str(d),"phase clock")
        require(0<=count<=supply.cap and 0<=call<=min(supply.offered,supply.cap-present)
                and present+call==rev["final"] and present==rev["attending"],"workforce")
        require(rev["limit"]==min(supply.offered,supply.cap-present) and com["limit"]==supply.cap,
                "invalid legal action mask")
        paid[d]=present+call
        capacity+=end-op
        reg+=present*(end-op)/60
        reserve+=call*(end-op)/60
    near(capacity,env.capacity,"shift capacity")
    near(reg+reserve,env.actual,"staff-hours")
    near(reg+1.25*reserve,env.weighted,"reserve premium")
    work=defaultdict(float)
    yard=set(w.initial.parked)
    peak=len(yard)
    busy=0.
    last=w.start
    for e in sim.events:
        rid=e["request_id"]
        if e["kind"]=="dropoff":
            require(rid not in yard,"duplicate drop")
            yard.add(rid)
            peak=max(peak,len(yard))
        if e["kind"]=="pickup":
            yard.remove(rid)
        if e["kind"]!="segment":
            continue
        d=day_at(e["start"])
        op,close=hours(d,w.cfg)
        require(op<=e["start"]<=e["at"]<=close and e["start"]>=last-1e-6,"overlap or closure")
        require(e["workers"]==paid[d] and paid[d]>0,"attendance mismatch")
        elapsed=e["at"]-e["start"]
        rate=1 if e["stage"]=="setup" else (paid[d]/4)**w.cfg.alpha
        # Recover duration from the logged reference delta. Ordinal timestamps round at ~1e-7 min.
        busy+=e["reference"]/rate
        delta=elapsed*rate
        near(delta,e["reference"],"segment")
        work[rid]+=e["reference"]
        last=e["at"]
    require(not yard and peak==sim.peak<=w.cfg.yard,"yard occupancy")
    near(busy,sim.busy,"busy minutes")
    gates={k:t for t,k,_ in w.gates if t>w.start}
    require(set(sim.jobs)==set(gates)|set(env.carry),"lost or duplicate gates")
    drivers=0.
    breaches=0
    rows=[]
    for k,j in sorted(sim.jobs.items()):
        raw=w.truth[k]
        old,fx,prod,unloaded,visible=env.carry.get(k,(False,0.,0.,None,None))
        require(j.visible is not None and j.gate<=j.started<=j.unloaded<=j.visible,"cycle order")
        require(j.started%w.cfg.grid==0,"off-grid start")
        near(fx+prod+work[k],sum(raw[stage] for stage in ("setup","unload","checking","putaway")),"conservation")
        if k in gates:
            require(gates[k]==j.gate,"actual arrival")
        is_box=j.request.vehicle=="container"
        due=j.gate+w.cfg.deadline if is_box else None
        if is_box:
            near(j.picked,max(j.visible,j.unloaded+raw["lag"]),"empty release")
        else:
            near(j.departed,j.unloaded,"lorry departure")
            drivers+=max(0.,j.unloaded-max(w.start,j.gate))
        missed=bool(is_box and j.visible>due)
        require(j.breached==missed,"wrong deadline status")
        breaches+=int(missed and not old)
        rows.append(dict(request_id=k,vehicle=j.request.vehicle,cohort="new" if k in gates else
            "empty" if visible is not None else "carry",gate=j.gate,started=j.started,unloaded=j.unloaded,
            departed=j.departed,visible=j.visible,picked=j.picked,deadline=due,missed=missed,previously_charged=old,
            overdue_hours=max(0,j.visible-due)/60 if due else 0,
            queue_minutes=j.started-j.gate,turnaround=j.departed-j.gate,
            true_work_4w=sum(raw[s] for s in ("setup","unload","checking","putaway")),
            estimate_4w=j.request.fixed+j.request.work))
    near(drivers,sim.wait,"driver minutes")
    require(breaches==sim.breaches,"unique breach count")
    total=drivers+6*(reg+1.25*reserve)
    near(sum(d["reward"] for d in logs),-breaches-total/(total+env.k),"undiscounted return")
    near(sum(d["C6"] for d in logs),total,"operational cost")
    near(sum(d["breaches"] for d in logs),breaches,"breach charges")
    return rows


def avg(x):
    return sum(x)/len(x) if x else None


def metrics(env,rows):
    sim=env.sim
    arrived=[r for r in rows if r["cohort"]=="new"]
    boxes=[r for r in arrived if r["vehicle"]=="container"]
    lorries=[r["turnaround"] for r in arrived if r["vehicle"]=="lorry"]
    logs=env.logs[1::2]
    backlog,h,c,b=env.before_tail
    result=dict(arrivals=len(arrived),containers=len(boxes),lorries=len(lorries),
        carry=sum(r["cohort"]=="carry" for r in rows),pending=len(env.world.pending),
        breaches=sim.breaches,new_breaches=sum(r["missed"] for r in boxes),
        compliance=avg([not r["missed"] for r in boxes]),overdue_hours=sum(r["overdue_hours"] for r in boxes),
        same_day=avg([day_at(r["gate"])==day_at(r["visible"]) for r in arrived]),
        turnaround=avg(lorries),p90_lorry=float(np.percentile(lorries,90)) if lorries else None,
        queue=avg([r["queue_minutes"] for r in arrived]),driver_minutes=sim.wait,unfinished=backlog,
        utilisation=sim.busy/env.capacity,capacity_minutes=env.capacity,peak_yard=sim.peak,
        peak_outside=sim.outside_peak,staff_hours=env.actual,weighted=env.weighted,zero_staff_risk=env.risk,
        C3=sim.wait+3*env.weighted,C6=env.secondary,C12=sim.wait+12*env.weighted,
        reward=env.rewards,drain_hours=env.actual-h,drain_cost=env.secondary-c,drain_breaches=sim.breaches-b,
        drain_days=sum(x["drain"] for x in logs),missing=0,hard_violations=env.rejected)
    result.update({key:sum(r[key] for r in logs) for key in ("committed","absent","attending","offered","called","final")})
    return result
