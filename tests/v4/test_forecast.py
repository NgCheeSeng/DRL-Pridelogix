import unittest
from copy import deepcopy
from datetime import date

from model.staffing_v4.config import *
from model.staffing_v4.data.generator import generate
from model.staffing_v4.data.projection import Ledger
from model.staffing_v4.forecasting.panel import panel
from model.staffing_v4.forecasting.models import predict,train_panels
from model.staffing_v4.simulation.world import World
from model.staffing_v4.env import InboundStaffingEnv
from model.staffing_v4.baselines import choose
import numpy as np


class Causality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=config("synthetic",Synthetic)
        cls.raw=generate(14301,cls.cfg)

    def test_f01_january_14301(self):
        a=deepcopy(self.raw)
        b=deepcopy(a)
        keys={r["id"] for r in b["requests"] if r["requested_day"].startswith("2026-01")
              and instant(r["submitted_at"])<=issue_at(12)}
        self.assertTrue(keys)
        for r in b["simulator_truth"]:
            if r["request_id"] in keys:
                r["unload"]*=2
        training=panel(Ledger(generate(16001,self.cfg)),16001)
        models=train_panels([training])
        results=[]
        for raw in (a,b):
            p=panel(Ledger(raw),14301)
            fc,_=predict(p,models)
            env=InboundStaffingEnv([World(raw,fc,14301,"probe")])
            obs,_=env.reset()
            results.append((fc[12],obs.tolist(),env.valid_action_mask().tolist(),choose("Forecast",env,None)))
        self.assertEqual(*results)

    def test_f02_dual_targets(self):
        start=minute(month(12),-200)
        keys=[str(i) for i in range(10)]
        orders=[dict(id=k,customer_id="C" if k!="0" else None,submitted_at=stamp(start),
                     requested_day="2026-01-10",vehicle="container",size="20ft",cargo="loose",
                     quantity=12,unit="cartons",eta=500) for k in keys]
        t=dict(customers=[dict(id="C",created_at=stamp(start)),dict(id="F",created_at=stamp(minute(month(13))))],
               requests=orders,request_events=[dict(id=k,request_id=k,kind="cancelled" if k=="8" else "rejected",
                    service_day=None,effective_at=stamp(start+1),recorded_at=stamp(start+2)) for k in ("8","9")],
               arrivals=[dict(request_id=k,occurred_at=stamp(minute(month(12+int(i>=6)),500)),
                              recorded_at=stamp(minute(month(12+int(i>=6)),500))) for i,k in enumerate(keys[:8])],
               workforce=[])
        p=panel(Ledger(t),0)
        rows=p[p.entity=="ALL"].set_index(["target","month"])
        self.assertEqual([rows.loc[x].y_containers for x in [("request",12),("arrival",12),("arrival",13)]],[10,6,2])
        self.assertEqual(rows.loc[("request",13)].y_any,0)
        self.assertNotIn("F",set(p[p.month==12].entity))
        self.assertEqual(rows.loc[("request",12)].y_cartons,120)

    def test_f03_w03(self):
        t=deepcopy(self.raw)
        cutoff=issue_at(13)
        self.assertEqual(day_at(cutoff),date(2026,1,31))
        key=next(r.id for r in Ledger(t).as_of(cutoff).requests.values() if r.confirmed and r.service>=month(13))
        opening=hours(date(2026,2,2))[0]
        before=Ledger(t).as_of(cutoff)
        for kind in ("eta","cancelled"):
            t["request_events"].append(dict(request_id=key,id="x"+kind,kind=kind,eta=720,
                service_day="2026-02-02",effective_at=stamp(cutoff-1),recorded_at=stamp(cutoff+800)))
        self.assertEqual(before,Ledger(t).as_of(cutoff))
        self.assertEqual(Ledger(t).as_of(opening).requests[key].status,"cancelled")

    def test_f01_later_gate_and_supply(self):
        alt=deepcopy(self.raw)
        end=hours(month(12))[1]
        later=next(r for r in alt["arrivals"] if instant(r["occurred_at"])>end)
        later.update(occurred_at=stamp(end+50000),recorded_at=stamp(end+50000))
        d=next(r for r in alt["workforce"] if r["day"]=="2026-01-01")
        d.update(absences=3,offered=4)
        outputs=[]
        for raw in (self.raw,alt):
            env=InboundStaffingEnv([World(raw,{},14301,"probe")])
            outputs.append((env.reset()[0].tolist(),env.valid_action_mask().tolist(),choose("Booking",env,None)))
        self.assertEqual(*outputs)
