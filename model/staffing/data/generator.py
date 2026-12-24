"""Keyed synthetic exogenous history. The booking queue is independent of every agent."""
from collections import Counter
from datetime import timedelta

import numpy as np
from pridelogix.inbound import distribution_for, partition_full_cycle
from ..config import W, days, hours, minute, month, neighbor, stamp, day_at

STREAMS = dict(customers=1, booking=2, gate=3, workload=4, collection=5, cap=6, disruption=7, reserves=8)


def generate(seed, cfg, scale=1.0):
    def rng(stream, key):
        return np.random.default_rng([seed, STREAMS[stream], key])

    profiles, raw, truth, events, arrivals, workforce = [], [], [], [], [], []
    for c in range(cfg.customers + cfg.entrants):
        gen = rng("customers", c)
        cid = f"C{c+1:03}"
        start = 0 if c < cfg.customers else int(gen.integers(12,19))
        rate = cfg.rates[c%4]*gen.uniform(.75,1.30)
        created = minute(month(start), -15*1440 if not start else 0)
        profiles.append(dict(id=cid, created_at=stamp(created), segment=str(c%4)))
        for i in range(start,24):
            available = [d for d in days(month(i),month(i+1)) if hours(d)]
            draws = gen.poisson(rate * cfg.season[i%12] * scale)
            for k in range(draws):
                day = available[int(gen.integers(len(available)))]
                submit = max(created, minute(day, int(gen.integers(480,1000))-1440*int(gen.integers(1,15))))
                vehicle = "container" if gen.random() < (.72,.40,.56,.32)[c%4] else "lorry"
                box = vehicle == "container"
                for j in range(1+int(gen.random()<.18)):
                    key = ((c*24+i)*10000+k)*2+j
                    size = str(gen.choice(["20ft","40ft","40ft_high_cube"],p=[.47,.42,.11])) if box else "truck_lorry"
                    cargo = "loose" if gen.random() < (.83 if box else .09) else "palletised"
                    qty = int(gen.integers(250,1501) if cargo=="loose" else gen.integers(3,27))
                    raw.append(dict(id=f"R{key:07}",customer_id=cid, submitted_at=stamp(submit),
                                    requested_day=day.isoformat(),vehicle=vehicle,size=size,cargo=cargo,
                                    quantity=qty,unit="cartons" if cargo=="loose" else "pallets",
                                    urgent=int(gen.random()<.10), eta=int(gen.integers(480,840))))
                    duration = rng("workload",key).triangular(*distribution_for(size,cargo))
                    fixed, unload, check, putaway = partition_full_cycle(duration,vehicle)
                    truth.append(dict(request_id=raw[-1]["id"],setup=fixed, unload=unload, checking=check,
                                      putaway=putaway, lag=int(rng("collection",key).integers(W.pickup[0],W.pickup[1]+1))))
    from datetime import date
    from ..config import instant
    import heapq
    released, booked = [], Counter()
    for r in sorted(raw, key=lambda x:(x["submitted_at"],x["id"])):
        rid = r["id"]
        key = int(rid[1:])
        g, ag = rng("booking",key), rng("gate",key)
        d = date.fromisoformat(r["requested_day"])
        submit = instant(r["submitted_at"])
        def event(kind, when, service=None, eta=None, delay=0):
            events.append(dict(id=f"{rid}-{len(events):06}",request_id=rid,kind=kind,
                               service_day=service.isoformat() if service else None, eta=eta,
                               effective_at=stamp(when),recorded_at=stamp(when+delay)))
        event("submitted",submit,d,r["eta"])
        decision = submit + 1
        while released and released[0][0] <= decision:
            booked[heapq.heappop(released)[1]] -= 1
        vehicle = r["vehicle"]
        cap = 3 if vehicle=="container" else 5
        target = d
        if booked[d,vehicle]>=cap:
            if g.random()<.55:
                target = neighbor(d)
            if booked[target,vehicle]>=cap:
                event("waitlisted" if g.random()<.55 else "rejected",decision)
                continue
        booked[target,vehicle]+=1
        event("confirmed" if target==d else "postponed",decision,target,r["eta"])
        eta = minute(target,r["eta"])
        if g.random()<cfg.cancel:
            cancel = int(g.integers(decision+1,eta))
            event("cancelled",cancel,target)
            heapq.heappush(released,(cancel,(target,vehicle)))
            continue
        delay = int(ag.integers(-45,122))
        if ag.random()<cfg.customs:
            delay += int(ag.integers(2,6))*1440
        gate = max(hours(target)[0],eta+delay)
        if delay>60:
            event("eta",eta-30,target,gate,delay=10)
        arrivals.append(dict(request_id=rid, occurred_at=stamp(gate),recorded_at=stamp(gate)))
    for d in days(month(0),month(28)):
        if not hours(d):
            continue
        key=d.toordinal()
        g=rng("cap",key)
        cap=int(g.integers(4,7) if g.random()<.15 else g.integers(7,11))
        dis=rng("disruption",key)
        absent=int(dis.integers(1,4)) if dis.random()<cfg.disruption else 0
        workforce.append(dict(day=d.isoformat(),cap=min(cap,W.max_headcount),
            published_at=stamp(hours(neighbor(d,-1))[1]-1),disrupted=int(absent>0),absences=absent,
            offered=int(rng("reserves",key).choice(5,p=cfg.reserve)),disclosed_at=stamp(hours(d)[0])))
    return dict(customers=profiles,requests=raw,request_events=events,arrivals=arrivals,
                workforce=workforce,simulator_truth=truth)
