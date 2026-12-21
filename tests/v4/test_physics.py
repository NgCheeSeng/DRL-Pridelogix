import unittest
from datetime import date, timedelta

from model.staffing_v4.config import W, minute, hours
from model.staffing_v4.data.projection import Request
from model.staffing_v4.simulation.warehouse import Warehouse
from model.staffing_v4.simulation.dispatch import select, priority

MON=date(2026,1,5)


def fixture(day, spec):
    requests, truth, gates = {}, {}, []
    for key,vehicle,at,setup,unload,check,putaway,lag in spec:
        gate=minute(day,at)
        requests[key]=Request(key,"C",gate-1440,day,vehicle,"20ft" if vehicle=="container" else "truck_lorry",
                              "palletised","pallets",1,10,50,at)
        truth[key]=dict(setup=setup,unload=unload,checking=check,putaway=putaway,lag=lag)
        gates.append((gate,key,gate))
    return Warehouse(requests,truth,sorted(gates),minute(day),trace=True)


class Physics(unittest.TestCase):
    def test_s01_driver(self):
        sim=fixture(MON,[("L","lorry",547,10,47,15,15,0)])
        sim.shift(MON,4)
        j=sim.jobs["L"]
        self.assertEqual((j.started-j.gate,j.departed-j.gate,j.visible-j.departed),(8,65,30))
        self.assertEqual(sim.wait,65)
        self.assertEqual(j.started,minute(MON,555))

    def test_s02_closed_deadline(self):
        fri=MON+timedelta(days=4)
        sim=fixture(fri,[("C","container",900,15,240,60,30,60)])
        sim.shift(fri,4)
        sim.shift(fri+timedelta(days=1),0)
        sim.advance(minute(fri,900+2880))
        self.assertEqual(sim.breaches,0)
        sim.shift(fri+timedelta(days=3),4)
        self.assertEqual(sim.breaches,1)
        self.assertIsNotNone(sim.jobs["C"].visible)
        sim.advance(minute(fri,7*1440))
        self.assertEqual(sim.breaches,1)

    def test_s02_exact(self):
        sim=fixture(MON,[("C","container",480,15,540,15,30,60)])
        sim.shift(MON,0)
        sim.shift(MON+timedelta(days=1),4)
        sim.advance(minute(MON,480+2880))
        self.assertEqual(sim.breaches,0)
        late=fixture(MON,[("C","container",600,15,650,20,35,60)])
        late.shift(MON,0)
        late.shift(MON+timedelta(days=1),4)
        late.shift(MON+timedelta(days=2),4)
        self.assertEqual(late.jobs["C"].visible,late.jobs["C"].deadline)
        self.assertEqual(late.breaches,0)

    def test_s03_outside_fifo(self):
        sim=fixture(MON,[(k,"container",480,5,10,5,10,120) for k in "ABCDE"])
        sim.advance(minute(MON,480))
        self.assertEqual(list(sim.outside),["D","E"])
        sim.shift(MON,4)
        self.assertEqual(sim.peak,3)
        self.assertEqual(sim.jobs["D"].departed,sim.jobs["A"].picked)
        self.assertEqual(sim.jobs["D"].deadline,minute(MON,480+2880))
        self.assertLess(sim.jobs["D"].departed,sim.jobs["E"].departed)
        self.assertEqual(len([r for r in sim.events if r["kind"]=="pickup"]),5)

    def test_s04_speed_no_restart(self):
        sim=fixture(MON,[("A","container",1050,15,60,15,15,120),
                         ("B","lorry",1079,5,40,10,10,0)])
        sim.shift(MON,4)
        j=sim.jobs["A"]
        self.assertEqual((j.done_fixed,j.done_work),(15,15))
        self.assertIn("B",sim.waiting)
        sim.shift(MON+timedelta(days=1),0)
        self.assertEqual((j.done_fixed,j.done_work),(15,15))
        sim.shift(MON+timedelta(days=2),6)
        self.assertAlmostEqual(j.visible-minute(MON,3360),75*(4/6)**.65,5)
        self.assertEqual(j.done_fixed,15)
        self.assertLess(j.visible,sim.jobs["B"].started)
        self.assertEqual(sim.wait,sim.jobs["B"].departed-sim.jobs["B"].gate)

    def test_s05_rules_and_no_lookahead(self):
        sim=fixture(MON,[("B","lorry",490,5,30,10,5,0),("A","container",480,15,100,15,15,60)])
        sim.advance(minute(MON,495))
        self.assertEqual(select(sim.waiting,sim.now,4,W,"fcfs")[0],"A")
        self.assertEqual(select(sim.waiting,sim.now,4,W,"priority")[0],"B")
        j=sim.jobs["A"]
        j.deadline=sim.now+95
        before=priority(j,sim.now,4,W)
        j.remaining[1]*=20
        self.assertEqual(before,priority(j,sim.now,4,W))
        self.assertEqual(before["risk"],120)
        self.assertEqual(priority(j,j.deadline,4,W)["risk"],240)
        self.assertEqual(select(sim.waiting,sim.now,4,W,"priority")[0],"A")

    def test_r01_two_drivers_overnight(self):
        sim=fixture(MON,[(k,"lorry",960,5,30,10,5,0) for k in "AB"])
        sim.shift(MON,0)
        self.assertEqual(sim.wait,240)
        sim.shift(MON+timedelta(days=1),4)
        self.assertEqual(sim.wait,sum(j.departed-j.gate for j in sim.jobs.values()))
