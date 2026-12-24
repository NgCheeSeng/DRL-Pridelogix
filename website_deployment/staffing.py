"""Append-only operational facts in the manager's existing idempotent transaction."""
import json
import os
from pathlib import Path
from datetime import date, datetime, timezone, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, BaseModel, ConfigDict, model_validator
from sqlalchemy import text

from pridelogix.inbound import estimate, target_crew
from pridelogix.pilot import MINIMUM, closing, monday, staffing_range, weighted_hours
from pridelogix.manager import Revision
from .database import digest, encode
from .manager_dispatch import LOCAL_TZ
from .manager_service import ManagerError, day_row


def utc(t):
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds")


def record_revision(sql, operation, scope, body, result, now):
    if operation not in {"intake", "decision", "reservation", "eta", "cancel", "yard"}:
        return
    key = result.get("request_id", scope)
    if not sql.scalar(text("SELECT id FROM manager_requests WHERE id=:id"), {"id": key}):
        return
    if operation == "intake":
        load = body.get("load", {})
        unit = "pallets" if load.get("pallets") else "cartons" if load.get("cartons") else None
        sql.execute(text("UPDATE manager_requests SET quantity_unit=:unit WHERE id=:id"), dict(id=key, unit=unit))
    if operation == "decision":
        sql.execute(text("""UPDATE manager_request_outcomes SET effective_at=:now,recorded_at=:now
                      WHERE id=(SELECT max(id) FROM manager_request_outcomes WHERE request_id=:id)"""),
                    dict(id=key, now=utc(now)))
    stamp = datetime.fromisoformat(body["occurred_at"]) if body.get("occurred_at") else now
    sql.execute(text("""INSERT INTO request_revisions(request_id,revision,kind,snapshot,effective_at,recorded_at)
        SELECT :id,coalesce(max(revision),0)+1,:kind,:data,:at,:known FROM request_revisions WHERE request_id=:id"""),
        dict(id=key, kind=operation, data=encode({"input": body, "result": result}), at=utc(stamp), known=utc(now)))


class YardEvent(Revision):
    event: Literal["unloading_finish", "checking_start", "putaway_finish", "stock_visible", "driver_departure",
                   "container_dropoff", "empty_collection", "segment"]
    occurred_at: AwareDatetime
    started_at: AwareDatetime | None = None
    workers: int | None = Field(None, ge=1)
    stage: Literal["setup", "unloading", "checking", "putaway"] | None = None


class Cancel(Revision):
    reason: str = Field(min_length=1, max_length=300)


def yard(sql, day, entity, now, body):
    booking, details = entity
    key = booking.id
    if booking.direction != "inbound" or body.occurred_at > now:
        raise ManagerError("invalid_event", "Use an actual inbound event at or before now", 422)
    values = dict(id=key, event=body.event, at=utc(body.occurred_at), known=utc(now))
    if body.event == "segment":
        if not (body.started_at and body.started_at < body.occurred_at and body.workers and body.stage):
            raise ManagerError("invalid_segment", "Supply a start, stage and positive attendance", 422)
        start, end = (d.astimezone(LOCAL_TZ) for d in (body.started_at, body.occurred_at))
        if (start.date() != end.date() or start.weekday() == 6 or start.hour < 8
                or end > start.replace(hour=16 if start.weekday() == 5 else 18, minute=0, second=0, microsecond=0)):
            raise ManagerError("cross_shift", "Record a separate segment inside each operating shift")
        values.update(start=utc(start), workers=body.workers, stage=body.stage, date=start.date().isoformat())
        # Only setup and unloading occupy the single bay. Distinct orders can use
        # separate staff for checking or put-away while another vehicle unloads.
        overlap = sql.execute(text("""SELECT booking_id,stage,start_at,end_at,workers FROM service_segments
            WHERE start_at<:at AND end_at>:start"""), values).mappings().all()
        dock = {"setup", "unloading"}
        if any(r["booking_id"] == key or (r["stage"] in dock and body.stage in dock) for r in overlap):
            raise ManagerError("overlap", "The order or unloading bay is occupied during this interval")
        supply = sql.scalar(text("""SELECT coalesce(actual_workers,available_workers)
            FROM shift_workforce WHERE day=:date"""), values)
        if overlap and supply is None:
            raise ManagerError("missing_roster", "Record the shift workforce before overlapping work")
        for instant in [values["start"], *(r["start_at"] for r in overlap)]:
            used = sum(r["workers"] for r in overlap if r["start_at"] <= instant < r["end_at"])
            if supply is not None and used + body.workers > supply:
                raise ManagerError("resource_unavailable", "Overlapping work exceeds the shift workforce")
        sql.execute(text("""INSERT INTO service_segments(booking_id,segment_no,shift_date,stage,start_at,end_at,workers,recorded_at)
            SELECT :id,coalesce(max(segment_no),0)+1,:date,:stage,:start,:at,:workers,:known
            FROM service_segments WHERE booking_id=:id"""), values)
    else:
        prior = {r["event"]: datetime.fromisoformat(r["occurred_at"]) for r in sql.execute(
            text("SELECT event,occurred_at FROM yard_events WHERE booking_id=:id"), values).mappings()}
        if body.event in prior:
            raise ManagerError("duplicate_event", "Event already recorded")
        if booking.vehicle != "container" and body.event in ("container_dropoff", "empty_collection"):
            raise ManagerError("invalid_event", "Only containers use parking")
        if body.event == "empty_collection" and ("unloading_finish" not in prior or prior["unloading_finish"]>body.occurred_at):
            raise ManagerError("invalid_sequence", "A container must be unloaded before empty collection")
        if body.event == "driver_departure" and booking.vehicle != "container":
            if "unloading_finish" not in prior or prior["unloading_finish"] > body.occurred_at:
                raise ManagerError("invalid_sequence", "Record unloading finish before driver departure")
        chain = ["container_dropoff", "unloading_finish", "checking_start", "putaway_finish", "stock_visible"]
        prior[body.event] = body.occurred_at
        times = [prior[k] for k in chain if k in prior]
        if times != sorted(times):
            raise ManagerError("invalid_sequence", "Check physical event times")
        sql.execute(text("""INSERT INTO yard_events(booking_id,event,occurred_at,written_at)
                     VALUES (:id,:event,:at,:known)"""), values)
    return values, ()


def cancel(service, identifier, body, key):
    def resolve(raw):
        from .manager_service import request_row
        req = request_row(raw, identifier)
        bk_id = req.get("booking_id") or identifier
        day = raw.execute("SELECT day FROM bookings WHERE id=?", (bk_id,)).fetchone()
        return day[0] if day else req["requested_day"], req

    def apply(sql, day, req, now):
        bk_id = req.get("booking_id") or identifier
        params = dict(id=identifier, bk_id=bk_id, now=utc(now), reason=body.reason, day=day)
        if (req["direction"] != "inbound" or req["status"] in ("cancelled", "declined")
                or sql.scalar(text("SELECT 1 FROM manager_events WHERE booking_id=:bk_id"), params)
                or sql.scalar(text("SELECT 1 FROM yard_events WHERE booking_id=:bk_id"), params)
                or sql.scalar(text("SELECT 1 FROM service_segments WHERE booking_id=:bk_id"), params)):
            raise ManagerError("invalid_transition", "Only pending inbound work may be cancelled")
        sql.execute(text("""INSERT INTO manager_request_outcomes
            (request_id,outcome,target_day,reason_code,reason,recorded_at,effective_at)
            VALUES (:id,'cancelled',:day,'manager_cancel',:reason,:now,:now)"""), params)
        sql.execute(text("DELETE FROM manager_claims WHERE booking_id=:bk_id"), params)
        sql.execute(text("UPDATE manager_requests SET revision=revision+1 WHERE id=:id"), params)
        raw_conn = sql.connection.driver_connection
        from pridelogix.backend.history.runtime import bump_change_version
        from pridelogix.backend.operations import promote_waitlist_for_day
        promoted = promote_waitlist_for_day(raw_conn, date.fromisoformat(day), now.astimezone(LOCAL_TZ))
        bump_change_version(raw_conn, now.astimezone(LOCAL_TZ), f"cancelled:{identifier}")
        return {"request_id": identifier, "status": "cancelled", "promoted_waitlist": promoted}, {req["requested_day"]}
    return service.command("cancel", identifier, body, key, resolve, apply, mapped=True)


class ReservePool(Revision):
    workers: int = Field(ge=0, le=32)


def weekly_pool(sql, start):
    # V6 already journals approved manager commands with their service date and revision.
    return sql.scalar(text("""SELECT json_extract(payload,'$.input.workers') FROM manager_audit
        WHERE day=:start AND operation='reserve_pool' ORDER BY revision DESC LIMIT 1"""),
        {"start": start.isoformat()})


def book_pool(service, start, body, key):
    day = start.isoformat()

    def apply(sql, _, entity, now):
        if start != monday(now.date()) + timedelta(days=7):
            raise ManagerError("wrong_week", "Choose the Monday of the following week")
        if weekly_pool(sql, start) is not None:
            raise ManagerError("pool_fixed", "This week's reserve pool has already been booked")
        return {"week_start": day, "workers": body.workers}, ()

    return service.command("reserve_pool", day, body, key, lambda _: (day, None), apply, mapped=True)


class Decision(Revision):
    phase: Literal["COMMIT", "REVISE"]
    approved: int = Field(ge=0)
    absent: int | None = Field(None, ge=0)
    offered: int | None = Field(None, ge=0)
    input_digest: str
    reason: str = Field("", max_length=500)


class Actuals(Revision):
    regular_present: int = Field(ge=0, le=32)
    reserves_present: int = Field(ge=0, le=32)
    reason: str = Field(min_length=1, max_length=500)


def correct_actuals(service, day, body, key):
    def apply(sql, _, entity, now):
        if day != now.date().isoformat() or not body.reason.strip():
            raise ManagerError("invalid_correction", "Correct today's attendance and give a reason", 422)
        opening = sql.execute(text("""SELECT committed, offered FROM staffing_decisions
            WHERE service_day=:day AND phase='REVISE'"""), {"day": day}).mappings().first()
        _, roster = day_row(sql.connection.driver_connection, day)
        if not opening or not roster:
            raise ManagerError("missing_opening", "Approve opening attendance before correcting it")
        final = body.regular_present + body.reserves_present
        pool = weekly_pool(sql, monday(now.date())) or 0
        if (body.regular_present > opening["committed"] or body.reserves_present > min(pool, opening["offered"] or 0)
                or final > roster["headcount"]):
            raise ManagerError("capacity_unavailable", "Check the commitment, weekly pool, reserves offered and daily capacity")
        busy = sql.scalar(text("""SELECT count(*) FROM manager_claim_workers w WHERE w.day=:day
            AND w.kind='service' AND NOT EXISTS (SELECT 1 FROM manager_events e
                WHERE e.booking_id=w.booking_id AND e.event='complete')"""), {"day": day})
        if busy > final:
            raise ManagerError("commitment_conflict", "Finish or reconcile active crew assignments first")
        sql.execute(text("""UPDATE shift_workforce SET actual_workers=:final,recorded_at=:now WHERE day=:day"""),
                    dict(day=day, final=final, now=utc(now)))
        return dict(final=final, shortage=final < MINIMUM, effective_at=utc(now)), ()

    return service.command("shift_actual", day, body, key, lambda _: (day, None), apply, mapped=True)


def forecast(sql, month, now):
    issue = sql.execute(text("""SELECT id,model,cutoff,source_digest FROM forecast_issues WHERE target_month=:month
        AND cutoff<=:now AND recorded_at<=:now ORDER BY cutoff DESC,recorded_at DESC LIMIT 1"""),
        dict(month=month, now=utc(now))).mappings().first()
    if not issue:
        return {"status": "missing", "values": []}
    rows = sql.execute(text("""SELECT target,scope,entity_key,prediction FROM forecast_values
                               WHERE issue_id=:id ORDER BY target,scope,entity_key"""), dict(id=issue["id"]))
    return dict(issue, status="available", values=[dict(r, prediction=json.loads(r["prediction"])) for r in rows.mappings()])


def review(sql, day, now, phase, absent=0, offered=0, rules=None):
    revision, roster = day_row(sql.connection.driver_connection, day)
    cap = roster["headcount"] if roster else 0
    past = [dict(r) for r in sql.execute(text("""SELECT * FROM staffing_decisions WHERE service_day=:day
            ORDER BY revision"""), dict(day=day)).mappings()]
    commit = next((r for r in reversed(past) if r["phase"] == "COMMIT"), None)
    corrections = [json.loads(x) for x in sql.scalars(text("""SELECT payload FROM manager_audit
        WHERE day=:day AND operation='shift_actual' ORDER BY revision"""), {"day": day})]
    issue = forecast(sql, day[:7], now)
    morning = phase == "REVISE"
    committed = commit["committed"] if commit else 0
    if morning and (not commit or commit["cap"] != cap or absent > committed):
        raise ManagerError("resolve_cap", "Check closing commitment, current cap and attendance")
    attending = committed - absent if morning else None
    service_day = date.fromisoformat(day)
    start = monday(service_day)
    pool = weekly_pool(sql, start)
    next_week = monday(now.date()) + timedelta(days=7)
    next_revision, _ = day_row(sql.connection.driver_connection, next_week.isoformat())
    minimum, limit, shortage = staffing_range(cap, attending, offered, pool or 0)
    closed = rules is not None and not rules.is_open(service_day)
    if closed:
        minimum, limit, shortage = 0, 0, False
    known = list(sql.execute(text("""SELECT b.id,b.day,r.vehicle_format,r.cargo_type,r.vehicle_type,
        (SELECT occurred_at FROM manager_events WHERE booking_id=b.id AND event='arrival') AS gate
        FROM manager_requests r JOIN bookings b ON b.id=r.booking_id WHERE b.day<=:day
        AND json_extract(r.payload,'$.direction')='inbound'
        AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=r.id AND o.outcome='cancelled')
        AND NOT EXISTS (SELECT 1 FROM yard_events y WHERE y.booking_id=b.id AND y.event='stock_visible')
        ORDER BY b.id"""), {"day": day}).mappings())
    known = [r for r in known if r["vehicle_type"] != "lorry" or not r["gate"]
             or closing(datetime.fromisoformat(r["gate"]).astimezone(LOCAL_TZ).date(), LOCAL_TZ) > now]
    fixed = work = 0
    for row in known:
        f, w = estimate(row["vehicle_format"] or ("truck_lorry" if row["vehicle_type"]=="lorry" else "40ft"),
                        row["cargo_type"])
        fixed += f
        work += w
    inputs = dict(day=day, phase=phase, revision=revision, cap=cap, reserve_pool=pool, known=[dict(r) for r in known],
                  forecast_id=issue.get("id"), committed=committed if morning else None,
                  absent=absent if morning else None, offered=offered if morning else None)
    key = digest(inputs)
    hours = 8 if service_day.weekday() == 5 else 10
    target = target_crew(cap, 60 * hours, fixed, work)
    suggestion = min(limit, max(minimum, target - (attending or 0)))
    source, status = "booking-only", "missing"
    folder = os.getenv("PRIDELOGIX_ADVICE")
    artifact = Path(folder, day+"-"+phase+".json") if folder else None
    if artifact and artifact.is_file():
        status = "stale"
        try:
            advice = json.loads(artifact.read_text(encoding="utf-8"))
            if (advice["contract"] == "v4.two-phase.1" and advice["input_digest"] == key
                    and isinstance(advice["policy"], str) and advice["policy"].strip()
                    and advice["policy"].strip().upper() != "PPO+"
                    and datetime.fromisoformat(advice["cutoff"]) <= now < datetime.fromisoformat(advice["expires"])
                    and type(advice["count"]) is int and minimum <= advice["count"] <= limit):
                suggestion, source, status = advice["count"], advice["policy"], "current"
        except (ValueError, TypeError, KeyError, OSError):
            pass
    detail = "Import the monthly warehouse arrival forecast to enable PPO+."
    arrivals = [v["prediction"] for v in issue["values"]
                if v["target"] == "arrival" and v["scope"] == "warehouse"]
    if arrivals and not closed and cap and rules is not None:
        detail = "The selected PPO+ model needs one arrival forecast and a capacity of 2–10."
        if len(arrivals) == 1 and MINIMUM <= cap <= 10:
            try:
                # The small web image has no training stack. Fall back honestly when absent.
                from model.staffing.policy import CHECKPOINT, suggest
                suggestion, observation = suggest(sql, inputs, arrivals[0], rules, now, minimum, limit)
                inputs.update(observation=observation, checkpoint_sha=CHECKPOINT)
                key = digest([key, CHECKPOINT, minimum, limit, suggestion])
                source, status, detail = "PPO+", "current", "Frozen V4 checkpoint under supervised V4.1 rules."
            except (ImportError, OSError, KeyError, ValueError, RuntimeError, TypeError):
                detail = "PPO+ checkpoint, dependencies or observation unavailable. Check the local pilot installation."
    return dict(revision=revision, inputs=inputs, input_digest=key, phase=phase, cap=cap, limit=limit,
                minimum=minimum, shortage=shortage, reserve_pool=pool, week_start=start.isoformat(),
                next_week=dict(start=next_week.isoformat(), revision=next_revision, pool=weekly_pool(sql, next_week)),
                hours=hours, closed=closed, primary_policy="PPO+", detail=detail, corrections=corrections,
                recommendation=suggestion, policy=source, status=status, forecast=issue, history=past,
                attending=attending, reason=f"{len(known)} open inbound bookings. Two workers minimum on open days.")


def approve(service, day, body, key):
    def apply(sql, date_key, _, now):
        revise = body.phase == "REVISE"
        if revise != (body.absent is not None and body.offered is not None) or (
                not revise and (body.absent is not None or body.offered is not None)):
            raise ManagerError("disclosure", "Supply attendance and reserves at opening only", 422)
        state = review(sql, day, now, body.phase, body.absent or 0, body.offered or 0, service.rules)
        if not service.rules.is_open(date.fromisoformat(day)):
            raise ManagerError("closed_day", "This warehouse day is closed")
        if not day_row(sql.connection.driver_connection, day)[1]:
            raise ManagerError("missing_roster", "Set the daily availability first")
        service_date=date.fromisoformat(day)
        morning=datetime.combine(service_date,datetime.min.time(),LOCAL_TZ).replace(hour=8)
        if (revise and (now<morning or now.date()!=service_date)) or (not revise and now>=morning):
            raise ManagerError("phase_closed", "Confirm before opening and record actual attendance on the service day")
        if any(r["phase"]=="REVISE" for r in state["history"]):
            raise ManagerError("finalised", "The opening decision has already been approved")
        if (state["input_digest"] != body.input_digest
                or not state["minimum"] <= body.approved <= state["limit"]):
            raise ManagerError("stale_recommendation", "Refresh the recommendation or check availability")
        if not revise and body.approved < MINIMUM:
            raise ManagerError("minimum_staff", "Set capacity for at least two regular workers")
        if (state["shortage"] or body.approved != state["recommendation"]) and not body.reason.strip():
            raise ManagerError("override_reason", "Record the reason for this override", 422)
        attending = state["attending"]
        params = dict(day=day, phase=body.phase, rev=body.expected_revision+1, now=utc(now), cap=state["cap"],
                      recommended=state["recommendation"], approved=body.approved,
                      committed=state["inputs"]["committed"] if revise else body.approved,
                      absent=body.absent, attending=attending, offered=body.offered,
                      called=body.approved if revise else None, final=attending+body.approved if revise else None,
                      forecast=state["forecast"].get("id"), digest=body.input_digest, policy=state["policy"],
                      reason=body.reason, inputs=encode(state["inputs"]))
        sql.execute(text("""INSERT INTO staffing_decisions(service_day,phase,revision,cutoff,recorded_at,
            cap,recommendation,approved,committed,absent,attending,offered,called,final,forecast_id,input_digest,
            policy,reason,inputs) VALUES (:day,:phase,:rev,:now,:now,:cap,:recommended,:approved,:committed,
            :absent,:attending,:offered,:called,:final,:forecast,:digest,:policy,:reason,:inputs)"""), params)
        sql.execute(text("""UPDATE shift_workforce SET recommended_workers=:recommended+coalesce(:attending,0),
            actual_workers=:final,policy_source=:policy,recorded_at=:now WHERE day=:day"""), params)
        if revise:
            params["weighted_hours"] = weighted_hours(state["hours"], attending, body.approved)
            params["shortage"] = state["shortage"]
        return params, ()
    return service.command("staffing", day, body, key, lambda _: (day,None), apply, mapped=True)

class Publish(Revision):
    """Import a separately produced, local monthly forecast after a manager review."""
    service_day: date
    source_digest: str


def issue_inputs(sql,month,now,rules):
    day=date.fromisoformat(month+"-01")-timedelta(days=1)
    while not rules.is_open(day):
        day-=timedelta(days=1)
    cutoff=datetime.combine(day,datetime.min.time(),LOCAL_TZ).replace(hour=16 if day.weekday()==5 else 18)
    params={"t":utc(cutoff)}
    # Only inbound facts recorded before publication enter the fingerprint.
    records=[dict(r) for r in sql.execute(text("""SELECT r.id,r.customer_id,r.requested_day,
        r.quantity,r.quantity_unit,r.vehicle_format,r.cargo_type,r.vehicle_type
        FROM manager_requests r WHERE json_extract(r.payload,'$.direction')='inbound'
        AND julianday(r.created_at)<=julianday(:t) ORDER BY r.id"""),params).mappings()]
    for query in (
        """SELECT h.request_id,h.revision,h.kind,h.recorded_at FROM request_revisions h
           JOIN manager_requests r ON h.request_id=r.id
           WHERE json_extract(r.payload,'$.direction')='inbound'
           AND h.recorded_at<=:t AND h.effective_at<=:t ORDER BY h.request_id,h.revision""",
        """SELECT e.booking_id,e.occurred_at,e.written_at FROM manager_events e JOIN bookings b ON e.booking_id=b.id
           WHERE e.event='arrival' AND json_extract(b.payload,'$.direction')='inbound'
           AND julianday(e.written_at)<=julianday(:t) AND julianday(e.occurred_at)<=julianday(:t) ORDER BY e.booking_id"""
    ):
        records.extend(dict(r) for r in sql.execute(text(query),params).mappings())
    return {"month":month,"cutoff":utc(cutoff),"source_digest":digest([month,records])}


def publish(service,month,body,key):
    import os
    from pathlib import Path
    day=body.service_day.isoformat()

    def apply(sql,_,entity,now):
        ref=issue_inputs(sql,month,now,service.rules)
        directory=os.environ.get("PRIDELOGIX_ADVICE")
        if not directory or not day.startswith(month) or ref["cutoff"]>utc(now):
            raise ManagerError("unavailable", "Check the issue month, publication cutoff and local artifact folder")
        try:
            data=json.loads((Path(directory)/(month+".forecast.json")).read_text(encoding="utf-8"))
            if (data.get("contract")!="v4.monthly.1" or body.source_digest!=ref["source_digest"]
                    or any(data[k]!=v for k,v in ref.items())):
                raise ManagerError("stale_recommendation","Rebuild the forecast against the current input digest")
            values=[Prediction.model_validate(v) for v in data["values"]]
            if ({v.target for v in values if v.scope=="warehouse"}!={"request","arrival"}
                    or len({(v.target,v.scope,v.entity_key) for v in values})!=len(values)
                    or not data["model"]):
                raise ValueError("Missing or duplicate values")
        except ManagerError:
            raise
        except (OSError,KeyError,ValueError,TypeError,AttributeError) as error:
            raise ManagerError("invalid_forecast","Invalid or missing local forecast artifact",422) from error
        identifier=digest(data)
        if sql.scalar(text("SELECT 1 FROM forecast_issues WHERE id=:id"),dict(id=identifier)):
            raise ManagerError("duplicate_issue","Issue already imported")
        sql.execute(text("""INSERT INTO forecast_issues(id,target_month,cutoff,model,source_digest,recorded_at)
                         VALUES (:id,:month,:cutoff,:model,:source_digest,:now)"""),
                    dict(ref,id=identifier,model=data["model"],now=utc(now)))
        sql.execute(text("""INSERT INTO forecast_values(issue_id,target,scope,entity_key,prediction)
                         VALUES (:id,:target,:scope,:entity_key,:prediction)"""),
                    [dict(id=identifier,target=v.target,scope=v.scope,entity_key=v.entity_key,
                          prediction=v.model_dump_json()) for v in values])
        return {"issue_id":identifier}, ()
    return service.command("publish",day,body,key,lambda _: (day,None),apply,mapped=True)


class Prediction(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    scope: Literal["customer","warehouse"]
    target: Literal["request","arrival"]
    entity_key: str
    probability: float=Field(ge=0,le=1)
    containers: float=Field(ge=0)
    lorries: float=Field(ge=0)
    cartons: float=Field(ge=0)
    pallets: float=Field(ge=0)
    hours: float=Field(ge=0)
    p10: float | None=Field(None,ge=0)
    p50: float | None=Field(None,ge=0)
    p90: float | None=Field(None,ge=0)
    regime: Literal["quiet","normal","busy"] | None=None

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.scope=="warehouse" and (None in (self.p10,self.p50,self.p90,self.regime)
                or not self.p10<=self.p50<=self.p90):
            raise ValueError("Invalid warehouse bounds")
        return self
