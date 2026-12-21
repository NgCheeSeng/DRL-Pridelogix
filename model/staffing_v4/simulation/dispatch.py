"""Scheduling uses public modal time, never simulator residuals."""
from ..config import day_at, hours, days


def operating_minutes_between(a,b,cfg):
    return sum(max(0,min(b,h[1])-max(a,h[0])) for d in days(day_at(a),day_at(b+1440))
               if (h:=hours(d,cfg)))


def priority(job,t,n,cfg):
    r=job.request
    wait=int(t-job.gate)
    bonus=cfg.lorry_bonus if not job.deadline else 0
    risk=0
    estimate=r.fixed+r.work*(4/n)**cfg.alpha
    if job.deadline:
        if t>=job.deadline:
            risk=cfg.overdue_bonus
        elif operating_minutes_between(t,job.deadline,cfg)-estimate<cfg.risk_minutes:
            risk=cfg.risk_bonus
    return dict(wait=wait,lorry=bonus,risk=risk,total=wait+bonus+risk,estimate=estimate)


def select(queue,t,n,cfg,rule):
    scores={k:priority(j,t,n,cfg) for k,j in queue.items()}
    def key(k):
        job=queue[k]
        return (-scores[k]["total"] if rule=="priority" else 0,job.gate,job.request.submitted,k)
    return min(queue,key=key),scores
