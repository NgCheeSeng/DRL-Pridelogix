"""Only disclosed fields enter the common information set. Times are MYT minutes."""
from dataclasses import dataclass, replace
from datetime import date
from bisect import bisect_right

from pridelogix.inbound import estimate
from ..config import instant, day_at, index


@dataclass(frozen=True, slots=True)
class Request:
    id: str
    customer: str | None
    submitted: int
    requested: date
    vehicle: str
    size: str
    cargo: str
    unit: str
    quantity: int
    fixed: float
    work: float
    eta: int
    status: str = "submitted"
    service: date | None = None
    gate: int | None = None

    @property
    def confirmed(self):
        return self.status in ("confirmed","postponed") and self.gate is None


@dataclass(frozen=True)
class View:
    cutoff: int
    customers: frozenset
    requests: dict


class Ledger:
    def __init__(self, tables):
        self.people={c["id"]:instant(c["created_at"]) for c in tables["customers"]}
        self.orders={}
        events=[]
        for row in tables["requests"]:
            key=row["id"]
            req=Request(key,row["customer_id"],instant(row["submitted_at"]),date.fromisoformat(row["requested_day"]),
                row["vehicle"],row["size"],row["cargo"],row["unit"],row["quantity"],
                *estimate(row["size"],row["cargo"]),row["eta"])
            self.orders[key]=req
            events.append((req.submitted,0,key,"",{}))
        for r in tables["request_events"]:
            if r["kind"]!="submitted":
                events.append((max(instant(r["effective_at"]),instant(r["recorded_at"])),1,r["request_id"],r["id"],r))
        self.gates=[]
        for g in tables["arrivals"]:
            gate=instant(g["occurred_at"])
            reveal=max(gate,instant(g["recorded_at"]))
            events.append((reveal,2,g["request_id"],"",gate))
            self.gates.append((gate,g["request_id"],reveal))
        self.gates.sort()
        self.events=sorted(events)
        self.times=[e[0] for e in self.events]
        self.supply={date.fromisoformat(d["day"]):d for d in tables["workforce"]}

    def as_of(self,cutoff):
        return next(self.snapshots([cutoff]))

    def snapshots(self,cutoffs):
        # One ordered pass. Mutate a private working set, copy only public state.
        state={}
        start=0
        for cutoff in sorted(set(cutoffs)):
            end=bisect_right(self.times,cutoff)
            for _,kind,key,_,r in self.events[start:end]:
                self.apply(state,kind,key,r)
            start=end
            yield View(cutoff,frozenset(c for c,t in self.people.items() if t<=cutoff) |
                       frozenset(o.customer for o in state.values() if o.customer),state.copy())

    def apply(self,state,kind,key,r):
        if kind==0:
            state[key]=self.orders[key]
        elif kind==2:
            state[key]=replace(state[key],gate=r)
        elif r["kind"]=="eta":
            state[key]=replace(state[key],eta=r["eta"])
        else:
            state[key]=replace(state[key],status=r["kind"],
                               service=date.fromisoformat(r["service_day"]) if r["service_day"] else None)
