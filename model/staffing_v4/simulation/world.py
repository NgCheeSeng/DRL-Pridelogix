"""Public daily booking projections, workforce disclosures and private simulation fixtures."""
from dataclasses import dataclass
from datetime import date
from copy import deepcopy
from ..config import W, F, T, days, hours, month, neighbor, index, day_at, instant, minute, issue_at
from ..data.projection import Ledger
from .warehouse import Warehouse


@dataclass(frozen=True)
class Supply:
    cap: int
    absent: int
    offered: int


class World:
    def __init__(self,tables,issues,seed,split,cfg=W,rule="priority",shock="",limit=None):
        ledger=Ledger(tables)
        self.cfg,self.seed,self.split,self.rule=cfg,seed,split,rule
        self.days=tuple(d for d in days(month(12),month(24)) if hours(d,cfg))[:limit]
        first=self.days[0]
        self.start=hours(neighbor(first,-1,cfg),cfg)[1]
        self.end=hours(self.days[-1],cfg)[1]
        self.warm=month(11)
        self.orders=ledger.orders
        self.truth={r["request_id"]:r for r in tables["simulator_truth"]}
        self.gates=tuple(e for e in ledger.gates if minute(self.warm)<=e[0]<=self.end)
        self.supply={}
        for d,r in ledger.supply.items():
            if not hours(d,cfg):
                continue
            if instant(r["disclosed_at"])>hours(d,cfg)[0]:
                raise ValueError("Missing morning supply")
            self.supply[d]=Supply(r["cap"],3 if shock=="absences" else r["absences"],
                                  0 if shock=="no_reserves" else r["offered"])
        self.known={}
        cutoffs={}
        for d in self.days:
            cutoffs[hours(neighbor(d,-1,cfg),cfg)[1]]=d
            cutoffs[hours(d,cfg)[0]]=d
        for v in ledger.snapshots([*cutoffs,self.end]):
            if v.cutoff==self.end:
                self.pending=[dict(id=r.id,service=str(r.service),eta=r.eta)
                              for r in v.requests.values() if r.confirmed]
                continue
            d=cutoffs[v.cutoff]
            published=instant(ledger.supply[d]["published_at"])
            if published>v.cutoff:
                raise ValueError("Cap unpublished at close")
            m=index(d)
            more=neighbor(neighbor(d,1,cfg),1,cfg)
            cnt=[0.]*9
            mtd=0.
            booked=[]
            for r in v.requests.values():
                if r.gate is not None:
                    if index(day_at(r.gate))==m:
                        mtd+=(r.fixed+r.work)/60
                elif r.confirmed and r.service<=more:
                    off=0 if r.service==d else 3 if r.service>d else 6
                    cnt[off+int(r.vehicle=="lorry")]+=1
                    cnt[off+2]+=(r.fixed+r.work)/60
                    if off==0:
                        booked.append(r)
            fixed=sum(r.fixed for r in booked)
            work=sum(r.work for r in booked)
            issue=issues.get(m)
            if issue and (instant(issue["cutoff"])>v.cutoff or issue["target"]!="arrival"):
                issue=None
            left=sum(bool(hours(dt,cfg)) for dt in days(d,month(m+1)))
            fc=(issue["containers"],issue["lorries"],issue["p50"],issue["p90"],mtd,left,
                int(issue["regime"]=="busy"),int(issue["regime"]=="quiet")) if issue else (0.,)*8
            self.known[v.cutoff]=(tuple(cnt),fixed,work,fc,tuple(r.id for r in booked))
        # Common December history. Keep active and parked jobs, removing only fully released jobs.
        sim=Warehouse(self.orders,self.truth,self.gates,minute(self.warm),cfg,rule)
        for d in days(self.warm,first):
            if not hours(d,cfg):
                continue
            a=self.supply[d]
            present=max(0,min(4,a.cap)-a.absent)
            sim.shift(d,present+min(a.offered,a.cap-present,4-present))
        sim.jobs={k:j for k,j in sim.jobs.items() if k in sim.open or k in sim.parked}
        sim.reset_charges()
        self.initial=sim

    def start_sim(self,trace):
        base=self.initial
        sim=deepcopy(base,{id(x):x for x in (base.truth,base.orders,base.gates,base.cfg)})
        sim.trace=trace
        return sim
