"""Write a normalised trace and an independently comparable signature per rollout."""
import csv
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path

from ..config import canonical, digest, sha, read, T, hours, neighbor, stamp, MYT
from .audit import require


def checksum_map(folder):
    return {p.relative_to(folder).as_posix():sha(p) for p in sorted(folder.rglob("*"))
            if p.is_file() and p!=folder/"SHA256SUMS.txt"}


def seal(folder):
    hashes=checksum_map(folder)
    with (folder/"SHA256SUMS.txt").open("x",encoding="utf-8") as f:
        for name,h in hashes.items():
            f.write(f"{h}  {name}\n")
    print("Evidence files",len(hashes),flush=True)


def check_seal(folder):
    hashes={}
    for line in (folder/"SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        h,name=line.split("  ",1)
        hashes[name]=h
    require(hashes and hashes==checksum_map(folder),"unexpected, altered or missing evidence")
    return len(hashes)


def signature(env,outcomes,metrics):
    return dict(decisions=digest(env.logs),events=digest(env.sim.events),
                outcomes=digest(outcomes),metrics=digest(metrics),pending=digest(env.world.pending))


def week(env,tag):
    w=env.world
    monday=T.week
    start=hours(neighbor(monday,-1),w.cfg)[1]
    end=hours(monday+timedelta(days=7),w.cfg)[0]
    decisions=[dict(r,local=stamp(r["at"],MYT),legal=list(range(r["limit"]+1)))
               for r in env.logs if start<=r["at"]<end]
    events=[dict(r,local=stamp(r["at"],MYT)) for r in env.sim.events if start<=r["at"]<=end]
    return dict(**tag,week=str(monday),timezone="Asia/Kuala_Lumpur",
                note="Includes next Saturday commitment and events through Monday opening. Service truth is retrospective.",
                decisions=decisions,events=events)


class Records(ExitStack):
    def __init__(self,out):
        super().__init__()
        self.out=out
        self.writers={}

    def add(self,name,tag,i,row):
        if name not in self.writers:
            f=self.enter_context((self.out/(name+".csv")).open("x",encoding="utf-8",newline=""))
            writer=csv.DictWriter(f,fieldnames=["run",*tag,"local_id",*row],lineterminator="\n")
            writer.writeheader()
            self.writers[name]=writer
        self.writers[name].writerow(dict(run=self.out.name,**tag,local_id=i,**row))

    def append(self,env,tag,outcomes):
        for i,r in enumerate(env.logs):
            decision={k:v for k,v in r.items() if k not in ("snapshot","booked")}
            decision.update(public=canonical(r["snapshot"]),bookings=canonical(r["booked"]))
            self.add("decision_log",tag,i,decision)
            self.add("cost_ledger",tag,i,{k:r[k] for k in
               ("day","phase","at","end","drivers","weighted","staff_hours","breaches","C6","reward","drain")})
        for i,r in enumerate(env.sim.events):
            self.add("service_events",tag,i,dict(at=r["at"],kind=r["kind"],request_id=r["request_id"],
                details=canonical({k:v for k,v in r.items() if k not in ("at","kind","request_id")})))
        for i,r in enumerate(outcomes):
            self.add("vehicle_outcomes",tag,i,r)
        for i,r in enumerate(env.world.pending):
            self.add("pending",tag,i,r)
