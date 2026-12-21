"""Domain event clock. New admissions stop at the scoring cutoff, then the same clock drains."""
from collections import deque
from dataclasses import dataclass
import heapq
from math import ceil

from ..config import W, hours
from .dispatch import select

STAGES=("setup","unload","checking","putaway")


@dataclass
class Job:
    request: object
    gate: int
    reveal: int
    deadline: int | None
    remaining: list
    lag: int
    stage: int = 0
    done_fixed: float = 0
    done_work: float = 0
    started: float | None = None
    unloaded: float | None = None
    departed: float | None = None
    visible: float | None = None
    picked: float | None = None
    breached: bool = False

    def public_remaining(self):
        fixed=max(0,self.request.fixed-self.done_fixed) if self.stage==0 else 0.
        return fixed,max(1.,self.request.work-self.done_work)


class Warehouse:
    def __init__(self,orders,truth,gates,now,cfg=W,rule="priority",trace=False):
        self.orders=orders
        self.truth=truth
        self.gates=gates
        self.i=0
        self.now=now
        self.cfg=cfg
        self.rule=rule
        self.trace=trace
        self.events=[]
        self.jobs={}
        self.open={}
        self.parked=set()
        self.outside=deque()
        self.pickups=[]
        self.waiting={}
        self.active=None
        self.reset_charges()

    def reset_charges(self):
        self.drivers=sum(1 for j in self.open.values() if not j.deadline and j.departed is None)
        self.wait=0.
        self.breaches=0
        self.busy=0.
        self.peak=len(self.parked)
        self.outside_peak=len(self.outside)
        self.events=[]

    def log(self,t,kind,rid,**fields):
        if self.trace:
            self.events.append(dict(at=t,kind=kind,request_id=rid,**fields))

    def admit(self,t):
        while self.outside and len(self.parked)<self.cfg.yard:
            rid=self.outside.popleft()
            j=self.open[rid]
            self.parked.add(rid)
            self.peak=max(self.peak,len(self.parked))
            j.departed=t
            self.waiting[rid]=j
            self.log(t,"dropoff",rid)

    def elapse(self,t):
        if t<self.now-1e-6:
            raise ValueError("Clock reversal")
        self.wait+=self.drivers*(t-self.now)
        self.now=t
        for k,j in self.open.items():
            if j.deadline and not j.breached and t>j.deadline:
                j.breached=True
                self.breaches+=1
                self.log(j.deadline,"breach",k)

    def advance(self,t,include=True):
        while True:
            ng=self.gates[self.i][0] if self.i<len(self.gates) else float("inf")
            npick=self.pickups[0][0] if self.pickups else float("inf")
            at=min(ng,npick)
            if at>t or (not include and at==t):
                break
            self.elapse(at)
            if npick<=ng:
                _,k=heapq.heappop(self.pickups)
                self.jobs[k].picked=at
                self.parked.remove(k)
                self.log(at,"pickup",k)
                self.admit(at)
            else:
                _,k,known=self.gates[self.i]
                self.i+=1
                r=self.orders[k]
                x=self.truth[k]
                deadline=at+self.cfg.deadline if r.vehicle=="container" else None
                j=Job(r,at,known,deadline,[x[a] for a in STAGES],x["lag"])
                self.jobs[k]=self.open[k]=j
                self.log(at,"gate",k,known=known)
                if deadline:
                    self.outside.append(k)
                    self.admit(at)
                    self.outside_peak=max(self.outside_peak,len(self.outside))
                else:
                    self.drivers+=1
                    self.waiting[k]=j
        self.elapse(t)

    def work(self,close,n):
        j=self.open[self.active]
        k=self.active
        while self.now<close and j.stage<4:
            s=j.stage
            rate=1 if s==0 else (n/4)**self.cfg.alpha
            start=self.now
            length=min(close-start,j.remaining[s]/rate)
            end=min(close,start+length)
            self.advance(end,False)
            delta=min(j.remaining[s],length*rate)
            j.remaining[s]-=delta
            if s==0:
                j.done_fixed+=delta
            else:
                j.done_work+=delta
            self.busy+=length
            self.log(end,"segment",k,stage=STAGES[s],start=start,workers=n,reference=delta)
            if j.remaining[s]<1e-7:
                j.stage+=1
                if j.stage==2:
                    j.unloaded=end
                    self.log(end,"unloading_finish",k)
                    if not j.deadline:
                        j.departed=end
                        self.drivers-=1
                        self.log(end,"driver_departure",k)
                if j.stage==4:
                    j.visible=end
                    self.log(end,"stock_visible",k)
                    if j.deadline:
                        heapq.heappush(self.pickups,(max(end,j.unloaded+j.lag),k))
                    del self.open[k]
                    self.active=None
            self.advance(end)

    def shift(self,day,n):
        start,close=hours(day,self.cfg)
        self.advance(start)
        if n:
            while self.now<close:
                if self.active is None:
                    next_t=start+ceil((self.now-start)/self.cfg.grid)*self.cfg.grid
                    if not self.waiting:
                        at=min(self.gates[self.i][0] if self.i<len(self.gates) else close,
                               self.pickups[0][0] if self.pickups else close,close)
                        next_t=max(next_t,start+ceil((at-start)/self.cfg.grid)*self.cfg.grid)
                    if next_t>=close:
                        break
                    self.advance(next_t)
                    queue={k:v for k,v in self.waiting.items() if v.reveal<=self.now}
                    if not queue:
                        self.advance(min(close,self.now+self.cfg.grid))
                        continue
                    k,scores=select(queue,self.now,n,self.cfg,self.rule)
                    self.active=k
                    self.waiting.pop(k).started=self.now
                    self.log(self.now,"start",k,choices=scores)
                self.work(close,n)
        self.advance(close)
