import csv
import json
import os
import tempfile
import unittest
from contextlib import chdir, closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from website_deployment.database import initialize, connect, backup, snapshot, replace_from
from website_deployment.history_export import export_inbound, read_request_history
from website_deployment.web import create_app, database_path

DAY="2026-01-05"
BASE="/api/v1"
STAFF=f"/warehouses/{DAY}/staffing-decisions"


class Manager(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.root/"ops.db"
        self.enterContext(patch.dict(os.environ,PRIDELOGIX_ADVICE=str(self.root)))
        self.clock("2026-01-03T16:00")
        self.client=self.enterContext(TestClient(create_app(self.db,daily_refresh=False,clock=lambda:self.now)))
        self.n=0

    def clock(self,when):
        self.now=datetime.fromisoformat(when+"+08:00")

    def day(self,d=DAY):
        return self.client.get(BASE+"/days/"+d).json()

    def post(self,url,data,d=DAY,code=200,method="POST",token=None):
        self.n+=1
        data={"expected_revision":self.day(d)["revision"],**data}
        r=self.client.request(method,BASE+url,json=data,headers={"Idempotency-Key":token or f"k{self.n}"})
        self.assertEqual(r.status_code,code,r.text)
        return r.json()

    def roster(self,d=DAY):
        self.post(f"/warehouses/{d}/roster",dict(headcount=8,generate_worker_ids=True),d,method="PUT")

    def request(self,v="container",d=DAY):
        return self.post("/requests",dict(requested_day=d,eta="08:00",direction="inbound",customer_id="C1",
                             vehicle_type=v,reference=f"ref-{self.n}"),d,201)["request_id"]

    def confirm(self,k,**kw):
        return self.post(f"/requests/{k}/decisions",dict(action="confirm",reason="test",**kw))

    def get(self,query=""):
        r=self.client.get(BASE+STAFF+query)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def test_commit_retry_revision_approval(self):
        self.roster()
        self.post(f"/warehouses/{DAY}/reserve-pool", dict(workers=3))
        state=self.get()
        self.assertEqual(state["status"],"missing")
        artifact=self.root/(DAY+"-COMMIT.json")
        data=dict(count=5,input_digest=state["input_digest"],contract="v4.two-phase.1",
                  policy="fixture",cutoff=self.now.isoformat(),expires="2026-01-05T08:00:00+08:00")
        artifact.write_text(json.dumps(data))
        state=self.get()
        self.assertEqual(state["status"],"current")
        request=self.request()
        self.assertEqual(self.get()["status"],"stale")
        self.post(STAFF,dict(phase="COMMIT",approved=6,reason="test",input_digest=state["input_digest"]),code=409)
        state=self.get()
        body=dict(phase="COMMIT",approved=6,input_digest=state["input_digest"],expected_revision=state["revision"],
                  reason="special shipment")
        saved=self.post(STAFF,body,token="retry")
        self.assertEqual(saved,self.post(STAFF,body,token="retry"))
        with closing(connect(self.db)) as c:
            self.assertIsNone(c.execute("SELECT actual_workers FROM shift_workforce").fetchone()[0])
        self.clock("2026-01-05T08:00")
        m=self.get("?phase=REVISE&absent=2&offered=3")
        self.assertEqual((m["limit"],m["attending"]),(3,4))
        body=dict(phase="REVISE",absent=2,offered=3,approved=4,reason="backlog",input_digest=m["input_digest"])
        self.post(STAFF,body,code=409)
        result=self.post(STAFF,{**body,"approved":2})
        self.assertEqual(result["final"],6)
        self.assertEqual(self.day()["roster"]["headcount"],8)
        self.assertEqual(len(self.get()["history"]),2)
        with patch.dict(os.environ,PRIDELOGIX_SIMULATION_READ_ONLY="1"):
            with TestClient(create_app(self.db,daily_refresh=False,clock=lambda:self.now)) as c:
                r=c.post(BASE+STAFF,json={**body,"expected_revision":5},headers={"Idempotency-Key":"x"})
                self.assertEqual(r.status_code,403)

    def test_issue_publish_and_display(self):
        self.roster()
        path="/forecasts/2026-01"
        src=self.client.get(BASE+path).json()["source"]
        issue=dict(src,contract="v4.monthly.1",model="offline_fixture",values=[
            dict(target=t,scope="warehouse",entity_key="ALL",containers=12,lorries=4,cartons=10,pallets=20,
                 hours=120,probability=.8,p10=80,p50=112,p90=140,regime="busy") for t in ("request","arrival")])
        (self.root/"2026-01.forecast.json").write_text(json.dumps(issue))
        self.post(path,dict(service_day=DAY,source_digest=src["source_digest"]))
        self.assertEqual(len(self.get()["forecast"]["values"]),2)

    def test_yard_timeline(self):
        self.roster()
        key=self.request("lorry")
        self.confirm(key)
        self.clock("2026-01-05T11:00")
        path=f"/bookings/{key}/yard-events"
        for event,when in [("unloading_finish","10:12"),("driver_departure","10:12"),("stock_visible","10:45")]:
            self.post(path,dict(event=event,occurred_at=DAY+"T"+when+":00+08:00"))
        self.post(path,dict(event="driver_departure",occurred_at=self.now.isoformat()),code=409)
        self.clock("2026-01-03T16:00")
        second=self.request()
        self.confirm(second)
        self.clock("2026-01-06T11:00")
        path=f"/bookings/{second}/yard-events"
        for day,a,b in [(DAY,"16:00","18:00"),("2026-01-06","08:00","10:15")]:
            self.post(path,dict(event="segment",stage="unloading",workers=4,
                started_at=f"{day}T{a}:00+08:00",occurred_at=f"{day}T{b}:00+08:00"))
        with closing(connect(self.db)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM service_segments").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM customers").fetchone()[0],1)
        self.post(f"/requests/{second}/cancel",dict(reason="already started"),code=409)
        counts=export_inbound(self.db,self.root/"export")
        self.assertEqual((counts["segments"], counts["yard_events"]), (2,3))

    def test_postponement_and_cancellation(self):
        self.roster()
        self.roster("2026-01-06")
        key=self.request()
        self.confirm(key,target_day="2026-01-06",expected_target_revision=self.day("2026-01-06")["revision"])
        self.post(f"/requests/{key}/cancel",dict(reason="cancelled by client"),d="2026-01-06")
        self.assertEqual(self.day()["requests"][0]["status"],"cancelled")
        self.assertFalse(self.day("2026-01-06")["bookings"])
        with closing(connect(self.db)) as c:
            self.assertEqual([r[0] for r in c.execute("SELECT outcome FROM manager_request_outcomes ORDER BY id")],
                             ["postponed","cancelled"])

    def test_real_v5_backup_and_rollback(self):
        path=self.root/"v5.db"
        with patch("website_deployment.database.migrate"):
            initialize(path)
        with closing(connect(path)) as c,c:
            c.execute("INSERT INTO manager_days(day) VALUES (?)",(DAY,))
            c.execute("INSERT INTO customers(id,created_at) VALUES ('C',?)",(self.now.isoformat(),))
        copy=backup(path,self.root/"safe.db")
        with closing(connect(copy)) as c:
            old=snapshot(c)
        initialize(path)
        initialize(path)
        with closing(connect(path)) as c:
            self.assertEqual(c.execute("SELECT id FROM customers").fetchone()[0],"C")
            self.assertEqual(c.execute("SELECT version_num FROM alembic_version").fetchone()[0],"v6")
        target=self.root/"rollback.db"
        replace_from(copy,target)
        with closing(connect(target)) as c:
            self.assertEqual(snapshot(c),old)

    def test_private_snapshot(self):
        self.roster()
        first, second = self.request(), self.request()
        self.confirm(first)
        self.post(f"/requests/{second}/cancel", dict(reason="private note"))
        self.assertEqual(sum(r["status"]=="cancelled" for r in read_request_history(self.db)), 1)
        target = self.root / "snapshot"
        counts = export_inbound(self.db, target)
        self.assertEqual((counts["requests"], counts["outcomes"]), (2, 2))
        with (target/"requests.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["customer_id"], rows[1]["customer_id"])
        self.assertNotEqual(rows[0]["request_id"], rows[1]["request_id"])
        with (target/"outcomes.csv").open(encoding="utf-8") as f:
            events = list(csv.DictReader(f))
        self.assertEqual([e["outcome"] for e in events], ["confirmed", "cancelled"])
        self.assertEqual({e["request_id"] for e in events}, {r["request_id"] for r in rows})
        raw = "".join(p.read_text(encoding="utf-8") for p in target.glob("*.csv"))
        for private in (first,second,"private note","ref-","C1"):
            self.assertNotIn(private,raw)
        with self.assertRaises(FileExistsError):
            export_inbound(self.db,target)

    def test_no_implicit_db_replacement(self):
        with chdir(self.root), patch.dict(os.environ, PRIDELOGIX_DB=""):
            old = self.root/"data/schedule.db"
            new = self.root/"data/operational/schedule.db"
            self.assertEqual(database_path(),new)
            new.parent.mkdir(parents=True)
            old.touch()
            self.assertEqual(database_path(),old)
            new.touch()
            with self.assertRaises(ValueError):
                database_path()
            with patch.dict(os.environ, PRIDELOGIX_DB=str(old)):
                self.assertEqual(database_path(),old)
                self.assertEqual(database_path(new),new)
