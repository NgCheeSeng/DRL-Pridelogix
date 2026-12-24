"""Shared targets for matched legal two-phase controls."""
from pridelogix.inbound import target_crew

RULES=("Random","Fixed-4","Maximum","Booking","Forecast")
LEARNERS={"ppo":"MaskablePPO","dqn":"MaskableDoubleDQN"}


def choose(name,env,rng):
    p=env.public
    if name=="Random":
        return int(rng.integers(env.limit+1))
    if name=="Fixed-4":
        target=4
    elif name=="Maximum":
        target=p["cap"]
    elif name in ("Booking","Forecast"):
        fixed,work=p["est_fixed"],p["est_work"]
        if name=="Forecast" and p["remaining_days"]:
            remaining=60*max(0,p["monthly_p50"]-p["month_to_date"])/p["remaining_days"]
            work=max(work,remaining-fixed)
        target=target_crew(p["cap"],60*p["hours"],fixed+p["backlog_fixed"],work+p["backlog_work"],env.world.cfg.alpha)
    else:
        raise KeyError(name)
    return min(env.limit,max(0,target-p["attending"]))
