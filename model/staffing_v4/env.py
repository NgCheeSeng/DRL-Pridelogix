"""Two decisions per operating day. Costs are integrated over successive clock intervals."""
import math
import numpy as np
from gymnasium import Env, spaces
from pridelogix.inbound import legal_limit
from .config import CONTRACT, W, T, hours, neighbor, stamp, MYT

PUBLIC=("phase cap limit hours weekday month committed disclosed attending absent offered "
        "today_containers today_lorries today_hours next_containers next_lorries next_hours "
        "delayed_containers delayed_lorries delayed_hours backlog_fixed backlog_work yard outside "
        "due24 due48 overdue oldest_lorry active setup_done work_done est_fixed est_work oldest_slack accrued").split()
FORECAST="monthly_containers monthly_lorries monthly_p50 monthly_p90 month_to_date remaining_days busy quiet".split()
OBS_NAMES=PUBLIC+FORECAST
LIMIT=OBS_NAMES.index("limit")
# Physical units with fixed scales. There are no estimates fitted on future worlds.
SCALES=np.array([1,10,10,10,5,12,10,1,10,3,4]+[3,5,15]*3+
                [60,600,3,3,3,3,3,1440,1,15,400,60,600,2880,1]+[50,50,200,200,200,30,1,1],dtype=np.float32)
assert len(SCALES)==len(OBS_NAMES)


def bill(h,regular,reserves):
    return h*(regular+reserves),h*(regular+T.reserve_weight*reserves)


def cost(drivers,weighted,weight=T.cost):
    return drivers+weight*weighted


def loss(b,c,k):
    return b+c/(c+k)


def rank(rows,seed):
    return tuple(sum(r[k] for r in rows) for k in ("hard_violations","breaches","C6","staff_hours"))+(seed,)


class InboundStaffingEnv(Env):
    metadata={"render_modes":[]}

    def __init__(self,worlds,k=1.,use_forecast=True,trace=False):
        self.worlds=tuple(worlds)
        self.use_forecast=use_forecast
        self.k=max(1.,k)
        self.trace=trace
        self.max_headcount=self.worlds[0].cfg.max_headcount
        self.action_space=spaces.Discrete(self.max_headcount+1)
        self.observation_space=spaces.Box(-np.inf,np.inf,shape=(len(OBS_NAMES),),dtype=np.float32)

    def valid_action_mask(self):
        return np.arange(self.max_headcount+1)<=self.limit

    def reset(self,*,seed=None,options=None):
        super().reset(seed=seed)
        idx=options["world"] if options else int(self.np_random.integers(len(self.worlds)))
        self.world=w=self.worlds[idx]
        self.sim=s=w.start_sim(self.trace)
        self.carry={k:(j.breached,j.done_fixed,j.done_work,j.unloaded,j.visible) for k,j in s.jobs.items()}
        self.i=self.phase=self.commit=self.regular=self.absent=self.offered=0
        self.actual=self.weighted=self.risk=self.rejected=self.capacity=0
        self.logs=[]
        self.rewards=0.
        self.before_tail=None
        return self.observe(),{}

    def observe(self):
        w,s=self.world,self.sim
        day=w.days[self.i]
        a=w.supply[day]
        opening,close=hours(day,w.cfg)
        self.limit=legal_limit(a.cap,self.regular if self.phase else None,self.offered)
        cnt,fixed,work,fc,ids=w.known[s.now]
        self.ids=ids
        if not self.use_forecast:
            fc=(0.,)*len(FORECAST)
        bf=bw=oldest=0.
        parked=outside=due=soon=late=0
        slack=w.cfg.deadline
        for key,j in s.open.items():
            if j.reveal>s.now:
                continue
            f,p=j.public_remaining()
            bf+=f
            bw+=p
            outside+=int(key in s.outside)
            if j.deadline:
                delta=j.deadline-s.now
                slack=min(slack,delta)
                late+=int(delta<0)
                due+=int(0<=delta<=1440)
                soon+=int(1440<delta<=2880)
            elif not j.departed:
                oldest=max(oldest,s.now-j.gate)
        job=s.open.get(s.active)
        parked=sum(s.jobs[k].reveal<=s.now for k in s.parked)
        values=(self.phase,a.cap,self.limit,(close-opening)/60,day.weekday(),day.month,self.commit,
                self.phase,self.regular,self.absent,self.offered,*cnt,bf,bw,parked,outside,due,soon,late,oldest,
                int(job is not None),job.done_fixed if job else 0,job.done_work if job else 0,fixed,work,slack,
                self.secondary/(self.secondary+self.k),*fc)
        self.public=dict(zip(OBS_NAMES,values,strict=True))
        return np.array(values,dtype=np.float32)/SCALES

    @property
    def secondary(self):
        return cost(self.sim.wait,self.weighted)

    def shift(self,day,called):
        n=self.regular+called
        op,cl=hours(day,self.world.cfg)
        physical,weighted=bill((cl-op)/60,self.regular,called)
        self.actual+=physical
        self.weighted+=weighted
        self.capacity+=cl-op
        self.sim.shift(day,n)
        self.risk+=int(n==0 and bool(self.sim.open))

    def charge(self,action,day,drain=False):
        s=self.sim
        start=s.now
        b,c,lh,wt,minutes,busy=s.breaches,self.secondary,self.actual,self.weighted,s.wait,s.busy
        phase="REVISE" if self.phase else "COMMIT"
        a=self.world.supply[day]
        lim=self.limit
        if self.phase==0:
            self.commit=action
            s.advance(hours(day,self.world.cfg)[0])
            self.absent=min(self.commit,a.absent)
            self.regular=self.commit-self.absent
            self.offered=a.offered
            self.phase=1
        else:
            self.shift(day,action)
            self.phase=0
        r=loss(b,c,self.k)-loss(s.breaches,self.secondary,self.k)
        self.rewards+=r
        if self.trace:
            revised=phase=="REVISE"
            self.logs.append(dict(day=day.isoformat(),at=start,end=s.now,phase=phase,cap=a.cap,limit=lim,
                action=action,committed=self.commit,absent=self.absent if revised else None,
                attending=self.regular if revised else None,offered=self.offered if revised else None,
                called=action if revised else None,final=self.regular+action if revised else None,
                staff_hours=self.actual-lh,weighted=self.weighted-wt,drivers=s.wait-minutes,breaches=s.breaches-b,
                busy=s.busy-busy,C6=self.secondary-c,reward=r,drain=drain,
                snapshot={} if drain else self.public,booked=[] if drain else self.ids))
        if not self.phase:
            self.commit=self.regular=self.absent=self.offered=0
        return r

    def drain(self):
        w,s=self.world,self.sim
        self.before_tail=(len(s.open),self.actual,self.secondary,s.breaches)
        day=w.days[-1]
        reward=0.
        while s.open:
            day=neighbor(day,1,w.cfg)
            a=w.supply.get(day)
            if a is None:
                raise RuntimeError("Incomplete drain: calendar or workforce exhausted")
            self.limit=legal_limit(a.cap)
            reward+=self.charge(min(4,a.cap),day,True)
            self.limit=legal_limit(a.cap,self.regular,self.offered)
            reward+=self.charge(min(4-self.regular,self.limit),day,True)
        if s.pickups:
            s.advance(max(t for t,_ in s.pickups))
        return reward

    def step(self,action):
        if self.i>=len(self.world.days):
            raise RuntimeError("Reset before stepping")
        rejected=not self.action_space.contains(action) or int(action)>self.limit
        if rejected:
            self.rejected+=1
            action=0  # checker samples the unmasked Discrete space
        r=self.charge(int(action),self.world.days[self.i])
        if not self.phase:
            self.i+=1
        done=self.i==len(self.world.days)
        info={"rejected":rejected}
        if done:
            r+=self.drain()
            if abs(self.rewards+loss(self.sim.breaches,self.secondary,self.k))>1e-6:
                raise ValueError("Reward reconciliation failed")
            info["episode_kpis"]=dict(episode_reward=self.rewards,containers_breached=self.sim.breaches,
                                      scheduled_staff_hours=self.actual)
            obs=np.zeros(len(OBS_NAMES),dtype=np.float32)
        else:
            obs=self.observe()
        return obs,float(r),done,False,info
