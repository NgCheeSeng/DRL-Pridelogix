"""Generate cutoff-safe samples. Unknown customers form a single anonymous pool."""
from collections import defaultdict

import numpy as np
import pandas as pd

from ..config import F, issue_at, month, index, day_at, minute
from ..data.projection import Ledger

METRICS = ["containers","lorries","pallets","cartons","hours"]
NUM = ["any",*METRICS]


def totals(view, target, cohort):
    buckets=defaultdict(lambda:np.zeros(5))
    for r in view.requests.values():
        if target=="arrival" and r.gate is None:
            continue
        m=index(r.requested if target=="request" else day_at(r.gate))
        for key in ("ALL",r.customer if r.customer in cohort else "NEW"):
            a=buckets[key,m]
            a[0 if r.vehicle=="container" else 1]+=1
            a[2 if r.unit=="pallets" else 3]+=r.quantity
            a[4]+=(r.fixed+r.work)/60
    return buckets


def panel(ledger: Ledger, seed, cfg=None):
    issues={m:issue_at(m,cfg) if cfg else issue_at(m) for m in range(24)}
    # Outcome rows are joined only as labels. At issuance the previous month is still open.
    final=ledger.as_of(minute(month(28)))
    rows=[]
    for m,view in enumerate(ledger.snapshots(issues.values())):
        known=view.customers
        for target in F.targets:
            past=totals(view,target,known)
            actual=totals(final,target,known)
            adv=defaultdict(lambda:np.zeros(3))
            for r in view.requests.values():
                if not (index(r.requested)==m if target=="request" else r.confirmed and index(r.service)==m):
                    continue
                for key in ("ALL",r.customer or "NEW"):
                    a=adv[key]
                    a[int(r.vehicle=="lorry")]+=1
                    a[2]+=(r.fixed+r.work)/60
            for key in ["ALL","NEW",*sorted(known)]:
                first=min([index(day_at(ledger.people[key])) if key in ledger.people else 0,m])
                history=[past[key,j] for j in range(max(0,first),m)]
                positive=[j for j,a in enumerate(history) if a[0]+a[1]]
                prev=history[-1] if history else np.zeros(5)
                avg=np.mean(history[-3:],axis=0) if history else np.zeros(5)
                same=past[key,m-12] if m>=12 else np.zeros(5)
                obs=actual[key,m]
                result=dict(seed=seed,target=target,entity=key,month=m,cutoff=view.cutoff,
                    segment="warehouse" if key=="ALL" else "cold" if key=="NEW" or len(history)<F.min_history else "established",
                    x_month=m%12+1,x_age=len(history),x_pool=int(key=="NEW"),
                    x_frequency=len(positive)/max(1,len(history)),x_recency=len(history)-positive[-1] if positive else 25,
                    x_advance_containers=adv[key][0],x_advance_lorries=adv[key][1],x_advance_hours=adv[key][2],
                    x_pallet_share=prev[2]/max(1,prev[0]+prev[1]),
                    y_any=int(obs[0]+obs[1]>0))
                for name,values in (("x_lag",prev),("x_avg",avg),("x_year",same),("y",obs)):
                    result.update({name+"_"+k:v for k,v in zip(METRICS,values)})
                rows.append(result)
    return pd.DataFrame(rows)
