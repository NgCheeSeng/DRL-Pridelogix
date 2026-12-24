import json
import sqlite3
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import text

from pridelogix.domain import Booking, LIMITS, minute
from pridelogix.manager import GateArrival, legacy_vehicle, vehicle_type
from pridelogix.pilot import MINIMUM, due_at, lorry_outcome
from pridelogix.scheduler import overlaps
from .crew_plan import before_opening_preview, recorded_plans, reschedule_preview, sync_crew_plan
from .database import digest, encode, request_metadata_from_payload
from .manager_dispatch import (
    DAY_END, LOCAL_TZ, POLICY, Claim, appointment, at, available_workers, capacity_explanation, clock_text, estimate,
    dispatch_blocker, fits, live_blockers, placements, seconds, select_dispatch, since_midnight,
)

from .simulation_rules import SimulationRules


class ManagerError(ValueError):
    def __init__(self, code, message, status=409, **details):
        super().__init__(message)
        self.status = status
        self.detail = {"reason_code": code, "message": message, **details}


NEXT = {"confirmed": "arrival", "arrived": "assign", "preparing": "start", "in_progress": "complete"}
PROGRESS = {"arrival": "arrived", "assign": "preparing", "start": "in_progress", "complete": "completed"}


def day_row(connection, day):
    row = connection.execute("SELECT revision, roster FROM manager_days WHERE day = ?", (day,)).fetchone()
    return (row[0], json.loads(row[1]) if row[1] else None) if row else (0, None)


def claim_rows(connection, day):
    workers = defaultdict(list)
    for booking, kind, worker in connection.execute(
        "SELECT booking_id, kind, worker_id FROM manager_claim_workers WHERE day = ? ORDER BY worker_id", (day,)
    ):
        workers[booking, kind].append(worker)
    return [
        Claim(booking, kind, dock, tuple(workers[booking, kind]), start, end, release)
        for booking, kind, dock, start, end, release in connection.execute(
            """SELECT booking_id,kind,dock_id,starts,ends,releases
               FROM manager_claims WHERE day = ? ORDER BY starts, booking_id, kind""", (day,)
        )
    ]


def save_claim(connection, day, claim):
    remove_claim(connection, day, claim.booking_id, claim.kind)
    connection.execute("INSERT INTO manager_claims VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (claim.booking_id, day, claim.kind, claim.dock_id,
                        claim.start, claim.end, claim.release, len(claim.worker_ids)))
    connection.executemany("INSERT INTO manager_claim_workers VALUES (?, ?, ?, ?)",
                           ((claim.booking_id, day, claim.kind, worker) for worker in claim.worker_ids))


def remove_claim(connection, day, booking, kind):
    connection.execute("DELETE FROM manager_claims WHERE booking_id = ? AND day = ? AND kind = ?",
                       (booking, day, kind))


def progress(connection, day):
    result = defaultdict(dict)
    for booking, event, occurred, written, payload in connection.execute(
        """SELECT e.booking_id,e.event,e.occurred_at,e.written_at,e.payload FROM manager_events e
           JOIN bookings b ON e.booking_id=b.id WHERE b.day=? ORDER BY e.id""", (day,)
    ):
        result[booking][event] = {"occurred_at": occurred, "written_at": written, **json.loads(payload)}
    return result


def state(events):
    return PROGRESS[next(reversed(events))] if events else "confirmed"


def request_row(connection, key):
    row = connection.execute(
        "SELECT id,requested_day,status,revision,created_at,payload,booking_id,customer_id FROM manager_requests WHERE id=?",
        (key,)
    ).fetchone()
    if row is None:
        raise ManagerError("not_found", "Request was not found", 404)
    key, day, status, revision, created, payload, booking, customer_id = row
    latest = connection.execute(
        """SELECT action,reason_code,reason,decided_at FROM manager_decisions
           WHERE request_id=? ORDER BY id DESC LIMIT 1""", (key,)
    ).fetchone()
    if connection.execute("SELECT 1 FROM manager_request_outcomes WHERE request_id=? AND outcome='cancelled'", (key,)).fetchone():
        status = "cancelled"
    notice = None
    if latest:
        title = {"confirm": "Booking confirmed", "waitlist": "Request waitlisted", "decline": "Request declined"}
        notice = {"status": "simulated", "summary": title[latest[0]], "body": latest[2]}
    return {**json.loads(payload), "request_id": key, "requested_day": day, "status": status,
            "customer_id": customer_id, "notice_preview": notice,
            "request_revision": revision, "created_at": created, "booking_id": booking,
            "decision": dict(zip(("action", "reason_code", "reason", "decided_at"), latest)) if latest else None}


def booking_row(connection, identifier):
    row = connection.execute(
        "SELECT b.payload, r.payload FROM bookings b LEFT JOIN manager_requests r ON r.booking_id=b.id WHERE b.id=?",
        (identifier,)
    ).fetchone()
    if row is None:
        raise ManagerError("not_found", "Booking was not found", 404)
    return Booking.model_validate_json(row[0]), json.loads(row[1]) if row[1] else {}


def effective(claims):
    chosen = {}
    for claim in claims:
        if claim.booking_id not in chosen or ("appointment", "protection", "service").index(claim.kind) > (
            "appointment", "protection", "service"
        ).index(chosen[claim.booking_id].kind):
            chosen[claim.booking_id] = claim
    return list(chosen.values())


def history(connection, day, revision, operation, written, payload):
    connection.execute("INSERT INTO manager_audit(day,revision,operation,actor,written_at,payload) VALUES (?,?,?,?,?,?)",
                       (day, revision, operation, "local-manager", written, encode(payload)))
    _, roster = day_row(connection, day)
    claims = [claim.public(day) for claim in effective(claim_rows(connection, day))]
    schedule = connection.execute("SELECT payload FROM schedules WHERE day=?", (day,)).fetchone()
    calendar = json.loads(schedule[0]) if schedule else {"assignments": [], "deferred": []}
    known = {claim["booking_id"] for claim in claims}
    bookings = [json.loads(payload) for (payload,) in connection.execute(
        "SELECT payload FROM bookings WHERE day=? AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled') ORDER BY id", (day,)
    )]
    condition = connection.execute("SELECT payload FROM warehouse WHERE day=?", (day,)).fetchone()
    inputs = {"roster": roster, "bookings": bookings, "commitments": claims,
              "reported_arrivals": json.loads(condition[0]).get("arrivals", {}) if condition else {},
              "legacy_assignments": [row for row in calendar["assignments"] if row["booking_id"] not in known],
              "deferred": calendar["deferred"]}
    connection.execute("INSERT INTO manager_inputs VALUES (?,?,?,?)", (day, revision, written, encode(inputs)))
    sync_crew_plan(connection, day, datetime.fromisoformat(written), operation, payload)


def advance(connection, day):
    connection.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (day,))
    return connection.execute(
        "UPDATE manager_days SET revision=revision+1 WHERE day=? RETURNING revision", (day,)
    ).fetchone()[0]


def opening(connection, day, now):
    capture_calendar_opening(connection, day, now)
    sync_crew_plan(connection, day, now)


def capture_calendar_opening(connection, day, now):
    if connection.execute("SELECT 1 FROM manager_openings WHERE day=?", (day,)).fetchone():
        return
    _, current = day_row(connection, day)
    if not current:
        return
    rows = connection.execute(
        "SELECT revision,observed_at,payload FROM manager_inputs WHERE day=? ORDER BY revision", (day,)
    ).fetchall()
    configured = [(revision, when, data) for revision, when, payload in rows
                  if (data := json.loads(payload))["roster"]]
    if not configured:
        return
    # Use the roster visible at the opening instant, including any pre-opening shift edit.
    cutoff = at(day, configured[0][2]["roster"]["start"])
    for _, observed_at, data in configured[1:]:
        observed = datetime.fromisoformat(observed_at)
        if observed > cutoff:
            break
        cutoff = max(observed, at(day, data["roster"]["start"]))
    if now < cutoff:
        return
    inputs = [(revision, json.loads(payload)) for revision, observed, payload in rows
              if datetime.fromisoformat(observed) <= cutoff]
    revision, data = inputs[-1] if inputs else (0, {})
    unresolved = connection.execute(
        """SELECT 1 FROM manager_requests r JOIN bookings b ON b.id=r.booking_id
           WHERE b.day=? AND r.created_at IS NULL LIMIT 1""", (day,)
    ).fetchone()
    faults = []
    if not data.get("roster"):
        faults.append("roster_missing_at_cutoff")
    if unresolved:
        faults.append("legacy_inputs_unverified")
    material = {"day": day, "cutoff_at": cutoff.isoformat(), "input_revision": revision, "inputs": data}
    signature = digest(material)
    plan = {**material, "opening_plan_id": signature, "input_digest": signature, "captured_at": now.isoformat(),
            "status": "incomplete" if faults else "complete", "incomplete_reasons": faults,
            "rows": data.get("commitments", []) + data.get("legacy_assignments", []),
            "deferred": data.get("deferred", [])}
    connection.execute("INSERT INTO manager_openings VALUES (?,?,?)", (day, signature, encode(plan)))


def unresolved_locks(connection, day):
    return [json.loads(payload) for (payload,) in connection.execute(
        "SELECT payload FROM manager_legacy_locks WHERE day=? AND resolved=0 ORDER BY booking_id", (day,)
    )]


def dispatch_queue(bookings, events, now):
    return sorted(
        (booking for key, booking in bookings.items() if booking.direction == "inbound"
         and state(events[key]) == "arrived"
         and datetime.fromisoformat(events[key]["arrival"]["occurred_at"]) <= now),
        key=lambda booking: (not booking.urgent, events[booking.id]["arrival"]["occurred_at"],
                             booking.deadline, booking.id),
    )


def claims_and_events(connection, day, roster, now, *, current=False):
    inbound = {key for (key,) in connection.execute(
        "SELECT id FROM bookings WHERE day=? AND json_extract(payload,'$.direction')='inbound' AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled')", (day,)
    )} if current else set()
    all_claims = claim_rows(connection, day)
    events = progress(connection, day)
    active = {key for key, rows in events.items() if state(rows) in {"preparing", "in_progress"}}
    effective_claims = [claim for claim in effective(all_claims)
                        if claim.kind != "appointment" or claim.booking_id not in inbound]
    blockers = live_blockers(effective_claims, active, roster, current=current, now=now)
    # Legacy jobs retain their A* plan. Assignments with no named worker mapping conservatively
    # hold the complete individual roster while they occupy a legacy lane.
    data = connection.execute("SELECT payload FROM schedules WHERE day=?", (day,)).fetchone()
    if data:
        own = {claim.booking_id for claim in all_claims}
        for row in json.loads(data[0])["assignments"]:
            if row["booking_id"] not in own and (row.get("locked") or row["booking_id"] not in inbound):
                blockers.append(Claim(row["booking_id"], "legacy", row["dock"],
                                      tuple(roster["legacy_crews"].get(row["crew"], roster["worker_ids"])),
                                      row["crew_start"] * 60, row["end"] * 60, row["buffer_until"] * 60))
    return blockers, events


class ManagerService:
    def __init__(self, store, clock, *, study_report=None):
        self.rules = SimulationRules.configured()
        self.store = store
        self.clock = clock
        self.study_report = study_report

    def offline_study(self):
        if not self.study_report:
            return {"status": "unconfigured", "qualifying_algorithms": []}
        try:
            payload = json.loads(self.study_report.read_text(encoding="utf-8"))
            comparison = payload["comparisons"]
            thresholds = [name for name in ("ppo", "dqn") if any(
                key.startswith(name + "-") and result.get("qualifies") is True
                for key, result in comparison.items()
            )]
            if sorted(payload["qualifying_algorithms"]) != sorted(thresholds):
                raise ValueError("Inconsistent offline promotion evidence")
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {"status": "unavailable", "qualifying_algorithms": []}
        return {"status": "evaluated", "qualifying_algorithms": thresholds}

    def now(self):
        return self.clock().astimezone(LOCAL_TZ)

    @staticmethod
    def check_revision(connection, day, expected):
        revision, _ = day_row(connection, day)
        if revision != expected:
            raise ManagerError("stale_revision", "Refresh this day before retrying the action",
                               day=day, revision=revision)

    def command(self, operation, scope_id, body, key, resolve, apply, *, mapped=False):
        scope = f"{operation}:{scope_id}"
        normalized = body.model_dump(mode="json")
        for field in ("arrival_preference", "vehicle_format", "qualifications", "crew_size", "customer_id"):
            if field in normalized and normalized[field] is None:
                del normalized[field]
        if "worker_ids" in normalized and normalized["worker_ids"] is not None:
            normalized["worker_ids"] = sorted(normalized["worker_ids"])
        if normalized.get("occurred_at"):
            normalized["occurred_at"] = body.occurred_at.astimezone(LOCAL_TZ).isoformat()
        fingerprint = digest(normalized)
        try:
            with self.store.engine.begin() as sql:
                connection = sql.connection.driver_connection
                connection.execute("BEGIN IMMEDIATE")
                previous = connection.execute("SELECT fingerprint,response FROM manager_retries WHERE scope=? AND key=?",
                                              (scope, key)).fetchone()
                if previous is not None:
                    if previous[0] != fingerprint:
                        raise ManagerError("idempotency_key_reused", "This key already has a different payload")
                    return json.loads(previous[1])
                day, entity = resolve(connection)
                self.check_revision(connection, day, body.expected_revision)
                now = self.now()
                if operation in {"yard","reservation","event","eta"} and sql.scalar(
                        text("SELECT 1 FROM manager_request_outcomes WHERE request_id=:id AND outcome='cancelled'"),
                        {"id":scope_id}):
                    raise ManagerError("invalid_transition","Booking cancelled")
                opening(connection, day, now)
                result, affected = apply(sql if mapped else connection, day, entity, now)
                from .staffing import record_revision
                record_revision(sql, operation, scope_id, normalized, result, now)
                revisions = {}
                for changed in sorted({day, *affected}):
                    revisions[changed] = advance(connection, changed)
                    self.store.build_schedule(connection, changed, self.store.conditions(connection, changed))
                    history(connection, changed, revisions[changed], operation, now.isoformat(),
                            {"input": normalized, "result": result, "scope_id": scope_id})
                result = {**result, "day": day, "revision": revisions[day], "affected_revisions": revisions}
                connection.execute("INSERT INTO manager_retries VALUES (?,?,?,?)", (scope, key, fingerprint, encode(result)))
                opening(connection, day, now)
                return result
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", 0) & 0xff in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise ManagerError("database_busy", "Database is busy. Retry the same action with its original key.", 503) from error
            raise

    @staticmethod
    def booking_scope(connection, identifier):
        booking, details = booking_row(connection, identifier)
        return booking.day.isoformat(), (booking, details)

    @staticmethod
    def require_roster(connection, day):
        _, roster = day_row(connection, day)
        if not roster or unresolved_locks(connection, day):
            raise ManagerError("hold_required", "Configure a roster and resolve legacy protected crews for this day")
        return roster


    def put_roster(self, day, body, key):
        def apply(connection, day, _, now):
            site = self.store.conditions(connection, day)
            _, previous = day_row(connection, day)
            docks = (
                [dock.model_dump() for dock in body.docks] if body.docks is not None else
                previous["docks"] if previous else
                [{"id": dock.id, "vehicle_types": [vehicle_type(v) for v in dock.vehicles]} for dock in site.docks]
            )
            shift = body.shift.model_dump() if body.shift else (
                previous["shift"] if previous else {"start": site.shift_start, "end": site.shift_end}
            )
            block_times = defaultdict(list)
            for block in site.unavailable:
                if block.resource_type == "dock":
                    block_times[block.resource_id].append((seconds(block.start), seconds(block.end)))
            roster = {"status": "configured", "headcount": body.headcount, "worker_ids": body.workers(),
                      "unavailable": {worker: [(seconds(block.start), seconds(block.end)) for block in blocks]
                                      for worker, blocks in body.unavailable.items()},
                      "qualifications": {
                          worker: types for worker, types in (
                              body.qualifications if body.qualifications is not None
                              else (previous or {}).get("qualifications", {})
                          ).items() if worker in body.workers()
                      },
                      "shift": shift, "start": seconds(shift["start"]), "end": seconds(shift["end"]),
                      "docks": docks, "dock_unavailable": dict(block_times), "buffer_minutes": site.buffer_minutes,
                      "staging_capacity": body.staging_capacity, "arrival_grace_minutes": body.arrival_grace_minutes,
                      "legacy_crews": body.legacy_crews}
            clock = since_midnight(now) if now.date().isoformat() == day else (DAY_END if day < now.date().isoformat() else 0)
            rows = claim_rows(connection, day)
            events = progress(connection, day)
            chosen = effective(rows)
            current_and_protected = chosen + [claim for claim in rows if claim.kind == "protection" and claim not in chosen]
            for claim in current_and_protected:
                events_for_booking = events[claim.booking_id]
                if claim.kind != "protection" and claim.release <= clock and state(events_for_booking) not in (
                    "preparing", "in_progress"
                ):
                    continue
                booking, _ = booking_row(connection, claim.booking_id)
                if claim.kind == "appointment" and booking.direction == "inbound":
                    continue
                if not fits(roster, booking, claim, [], check_crew=False):
                    raise ManagerError(
                        "commitment_conflict",
                        f"{booking.customer or booking.id} holds Dock {claim.dock_id} and "
                        f"{', '.join(claim.worker_ids)} until {clock_text(claim.release)}.",
                    )
                if claim.kind == "service" and state(events_for_booking) in {"preparing", "in_progress"} and clock > claim.end:
                    current = replace(claim, end=clock, release=clock + roster["buffer_minutes"] * 60)
                    if not fits(roster, booking, current, [], check_crew=False):
                        worker_list = ", ".join(claim.worker_ids)
                        raise ManagerError("commitment_conflict",
                                           f"{booking.customer or booking.id} is still using Dock {claim.dock_id} and {worker_list}.")
            if self.rules.is_open(date.fromisoformat(day)) and body.headcount < MINIMUM:
                raise ManagerError("minimum_staff", "An open day needs at least two workers on the roster")
            recorded = connection.execute("SELECT actual_workers FROM shift_workforce WHERE day=?", (day,)).fetchone()
            if recorded and (recorded[0] or 0) > body.headcount:
                raise ManagerError("commitment_conflict", "Correct attendance before lowering the daily limit")
            # Inactive resource identities remain available as historical foreign-key targets.
            connection.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (day,))
            connection.executemany("INSERT OR IGNORE INTO manager_workers VALUES (?,?)",
                                   ((day, worker) for worker in roster["worker_ids"]))
            connection.executemany("INSERT OR IGNORE INTO manager_docks VALUES (?,?)",
                                   ((day, dock["id"]) for dock in docks))
            connection.execute("UPDATE manager_days SET roster=? WHERE day=?", (encode(roster), day))
            connection.execute(
                """INSERT INTO shift_workforce(day, available_workers, actual_workers, policy_source, recorded_at)
                   VALUES (?, ?, NULL, 'manager_roster', ?)
                   ON CONFLICT(day) DO UPDATE SET
                       available_workers = excluded.available_workers,
                       recorded_at = excluded.recorded_at""",
                (day, body.headcount, now.isoformat()),
            )
            mapped_locks = []
            for lock in unresolved_locks(connection, day):
                if lock["dock"] not in {dock["id"] for dock in docks}:
                    raise ManagerError("commitment_conflict", "The roster would remove a legacy protected dock")
                workers = roster["legacy_crews"].get(lock["crew"])
                if not workers:
                    continue
                booking, _ = booking_row(connection, lock["booking_id"])
                end = seconds(lock["end"])
                claim = Claim(booking.id, "protection", lock["dock"], tuple(sorted(workers)),
                              seconds(lock["crew_start"] or lock["start"]), end, end + roster["buffer_minutes"] * 60)
                if len(workers) > 6 or not fits(roster, booking, claim, chosen, check_crew=False):
                    raise ManagerError("commitment_conflict", "The specified legacy crew mapping is infeasible")
                save_claim(connection, day, claim)
                chosen.append(claim)
                mapped_locks.append(lock)
                connection.execute("UPDATE manager_legacy_locks SET resolved=1 WHERE booking_id=?", (booking.id,))
            return {"roster": roster, "mapped_legacy_locks": mapped_locks}, ()

        return self.command("roster", day, body, key, lambda _: (day, None), apply)

    def intake(self, body, key):
        day = body.requested_day.isoformat()

        def apply(connection, day, _, now):
            identifier = uuid4().hex
            connection.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (day,))
            payload = body.model_dump(mode="json", exclude={"expected_revision"})
            payload["oms_verification"] = "simulated" if body.reference else "not_provided"
            customer_id, vtype, vformat, cargo, quantity, urgent = request_metadata_from_payload(payload)
            if customer_id is not None:
                connection.execute(
                    "INSERT OR IGNORE INTO customers(id, created_at, segment, metadata) VALUES (?, ?, 'general', '{}')",
                    (customer_id, now.isoformat()),
                )
            connection.execute(
                """INSERT INTO manager_requests(
                       id, requested_day, status, revision, created_at, payload, booking_id,
                       customer_id, vehicle_type, vehicle_format, cargo_type, quantity, urgent
                   ) VALUES (?, ?, 'pending', 1, ?, ?, NULL, ?, ?, ?, ?, ?, ?)""",
                (identifier, day, now.isoformat(), encode(payload),
                 customer_id, vtype, vformat, cargo, quantity, urgent),
            )
            return request_row(connection, identifier), ()

        return self.command("intake", day, body, key, lambda _: (day, None), apply)

    @staticmethod
    def require_open_request(request):
        if request["status"] not in {"pending", "waitlisted"}:
            raise ManagerError("invalid_transition", "The request decision is already final")

    def proposed_appointment(self, connection, request, target, now):
        today = now.date().isoformat()
        if target < today:
            raise ManagerError("capacity_unavailable", "The service day has passed")
        _, roster = day_row(connection, target)
        if not roster:
            raise ManagerError("hold_required", "Set up the roster for this date before confirming")
        self.require_roster(connection, target)
        inbound = request["direction"] == "inbound"
        if inbound and not self.rules.is_open(date.fromisoformat(target)):
            raise ManagerError("closed_day", "The simulation working calendar marks this date closed")
        clock = since_midnight(now) if target == today else 0
        load = request["load"]
        eta, end = self.rules.window(roster["shift"], request) if inbound else (request["eta"], request["arrival_until"])
        if end and seconds(eta) >= seconds(end) and not request.get("arrival_until"):
            raise ManagerError("capacity_unavailable", "The arrival preference falls outside the working shift")
        booking = Booking(id=request["request_id"], day=target, direction=request["direction"],
                          vehicle=legacy_vehicle(request["vehicle_type"]), eta=eta,
                          arrival_until=end, urgent=request["urgent"],
                          customer=request["reference"],
                          workload={field: load[field] for field in ("pallets", "cartons", "notes")})
        count = connection.execute("SELECT COUNT(*) FROM bookings WHERE day=? AND vehicle=? AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled')",
                                   (target, booking.vehicle)).fetchone()[0]
        if booking.vehicle == "container" and count >= self.rules.container_cap:
            raise ManagerError("capacity_unavailable",
                               f"The daily container booking cap ({self.rules.container_cap}) is full")
        if booking.direction == "outbound" and booking.vehicle == "truck" and count >= LIMITS["truck"]:
            raise ManagerError("capacity_unavailable", "The outbound lorry pool is full for the service day")
        blockers, _ = claims_and_events(connection, target, roster, clock)
        claim = appointment(roster, booking, load, clock, blockers)
        if claim is None:
            raise ManagerError("capacity_unavailable", capacity_explanation(roster, booking, load, clock, blockers))
        return booking, claim

    def request_availability(self, identifier, day):
        with self.store.connection() as connection:
            request = request_row(connection, identifier)
            source = request["requested_day"]
            target = day or source
            revision, roster = day_row(connection, target)
            state = {"requested_day": source, "target_day": target, "target_revision": revision,
                     "roster_headcount": roster["headcount"] if roster else None}
            try:
                self.require_open_request(request)
                _, claim = self.proposed_appointment(connection, request, target, self.now())
            except ManagerError as error:
                return {**state, "available": False, **error.detail}
            return {**state, "available": True, "appointment": claim.public(target)}

    def decide(self, identifier, body, key):
        def resolve(connection):
            request = request_row(connection, identifier)
            return request["requested_day"], request

        def apply(connection, day, request, now):
            self.require_open_request(request)
            target = body.target_day.isoformat() if body.target_day else day
            booking_id = None
            if body.action == "confirm":
                if target != day:
                    if body.expected_target_revision is None:
                        raise ManagerError("target_revision_required", "Supply expected_target_revision for an alternate day", 422)
                    self.check_revision(connection, target, body.expected_target_revision)
                    opening(connection, target, now)
                elif body.expected_target_revision is not None:
                    self.check_revision(connection, target, body.expected_target_revision)
                booking, claim = self.proposed_appointment(connection, request, target, now)
                connection.execute("INSERT INTO bookings VALUES (?,?,?,?)",
                                   (booking.id, target, booking.vehicle, booking.model_dump_json()))
                save_claim(connection, target, claim)
                booking_id = booking.id
            status = {"confirm": "confirmed", "waitlist": "waitlisted", "decline": "declined"}[body.action]
            connection.execute("UPDATE manager_requests SET status=?,booking_id=?,revision=revision+1 WHERE id=?",
                               (status, booking_id, identifier))
            connection.execute(
                "INSERT INTO manager_decisions(request_id,action,reason_code,reason,decided_at) VALUES (?,?,?,?,?)",
                (identifier, body.action, body.reason_code or status, body.reason, now.isoformat())
            )
            outcome = {"confirm": "confirmed", "waitlist": "waitlisted", "decline": "rejected"}[body.action]
            if body.action == "confirm" and target != day:
                outcome = "postponed"
            connection.execute(
                """INSERT INTO manager_request_outcomes(
                       request_id, outcome, target_day, reason_code, reason, recorded_at
                   ) VALUES (?, ?, ?, ?, ?, ?)""",
                (identifier, outcome, target if booking_id else None,
                 body.reason_code or status, body.reason, now.isoformat()),
            )
            return {**request_row(connection, identifier), "service_day": target if booking_id else None,
                    "appointment": claim.public(target) if booking_id else None}, (target,)

        return self.command("decision", identifier, body, key, resolve, apply)

    def reserve(self, identifier, body, key):
        def apply(connection, day, entity, now):
            booking, details = entity
            roster = self.require_roster(connection, day)
            records = {claim.kind: claim for claim in claim_rows(connection, day) if claim.booking_id == identifier}
            before = records.get("protection")
            if (body.action == "protect") == (before is not None):
                raise ManagerError("invalid_transition", "The appointment protection is already in a different state")
            if "service" in records and body.action != "release":
                raise ManagerError("invalid_transition", "Protection cannot change assigned resources")
            if body.action == "release":
                remove_claim(connection, day, identifier, "protection")
                return {"booking_id": identifier, "reservation": None, "previous": before.public(day)}, ()
            current_day = now.date().isoformat()
            clock = since_midnight(now) if day == current_day else (DAY_END if day < current_day else 0)
            blockers, _ = claims_and_events(connection, day, roster, clock)
            others = [claim for claim in blockers if claim.booking_id != identifier]
            if body.worker_ids is None and body.crew_size is None:
                claim = records.get("appointment")
                if not claim:
                    raise ManagerError("hold_required", "Supply an interval, dock and workers for this booking")
                candidate = replace(claim, kind="protection")
            else:
                start, end = seconds(body.start), seconds(body.end)
                release = end + 60 * roster["buffer_minutes"]
                if body.crew_size is not None:
                    available = available_workers(roster, booking, start, release, others)
                    if len(available) < body.crew_size:
                        raise ManagerError("commitment_conflict", "Too few qualified workers are free for the protected interval")
                    preferred = before.worker_ids if before else ()
                    ordered = sorted(available, key=lambda worker: (worker not in preferred, worker))
                    workers = tuple(sorted(ordered[:body.crew_size]))
                else:
                    workers = tuple(sorted(body.worker_ids))
                candidate = Claim(identifier, "protection", body.dock_id, workers, start, end, release)
            elapsed = 60 * estimate(booking, details.get("load", {}), len(candidate.worker_ids))["service_minutes"]
            if candidate.start < clock or candidate.end - candidate.start < elapsed or not fits(
                roster, booking, candidate, others
            ):
                raise ManagerError("commitment_conflict", "The protected interval, workers or dock are infeasible")
            save_claim(connection, day, candidate)
            save_claim(connection, day, replace(candidate, kind="appointment"))
            return {"booking_id": identifier, "reservation": candidate.public(day),
                    "previous": before.public(day) if before else None}, ()

        return self.command("reservation", identifier, body, key,
                            lambda connection: self.booking_scope(connection, identifier), apply)


    def report_eta(self, identifier, body, key):
        def apply(connection, day, entity, now):
            booking, _ = entity
            if booking.direction != "inbound" or state(progress(connection, day)[identifier]) != "confirmed":
                raise ManagerError("invalid_transition", "Record a reported ETA before the inbound gate arrival")
            if day < now.date().isoformat():
                raise ManagerError("invalid_transition", "The service day has passed")
            site = self.store.conditions(connection, day)
            site.arrivals[identifier] = body.eta
            connection.execute(
                "INSERT INTO warehouse(day,payload) VALUES (?,?) ON CONFLICT(day) DO UPDATE SET payload=excluded.payload",
                (day, site.model_dump_json()),
            )
            return {"booking_id": identifier, "reported_eta": body.eta}, ()

        return self.command("eta", identifier, body, key,
                            lambda connection: self.booking_scope(connection, identifier), apply)

    def reschedule(self, identifier):
        with self.store.connection() as connection:
            day, (booking, details) = self.booking_scope(connection, identifier)
            if booking.direction != "inbound":
                raise ManagerError("invalid_transition", "Reschedule review applies to inbound work")
            revision, roster = day_row(connection, day)
            return {"day": day, "revision": revision, **reschedule_preview(
                connection, day, booking, details, roster, self.store.conditions(connection, day), self.now()
            )}

    def recommend(self, connection, day, now):
        revision, roster = day_row(connection, day)
        common = {"day": day, "revision": revision, "policy": POLICY, "policy_source": "deterministic",
                  "shadow_status": "disabled"}

        def wait(reason, next_time=None, *, queue_size=0, blocked_booking_id=None):
            return {**common, "action": "wait", "reason_code": reason, "queue_size": queue_size,
                    "blocked_booking_id": blocked_booking_id,
                    "next_decision_at": at(day, next_time).isoformat() if next_time is not None else None}

        if not roster:
            return wait("roster_required")
        if unresolved_locks(connection, day):
            return wait("hold_required")
        clock = since_midnight(now)
        if day > now.date().isoformat() or (day == now.date().isoformat() and clock < roster["start"]):
            return wait("shift_not_open", roster["start"])
        if day != now.date().isoformat() or clock >= roster["end"]:
            return wait("shift_closed")
        blockers, events = claims_and_events(connection, day, roster, clock, current=True)
        jobs = {identifier: booking_row(connection, identifier) for identifier in events}
        queue = dispatch_queue({key: value[0] for key, value in jobs.items()}, events, now)
        if not queue:
            return wait("no_arrived_booking")
        attendance = connection.execute("SELECT actual_workers FROM shift_workforce WHERE day=?", (day,)).fetchone()
        present = attendance[0] if attendance else None
        if present is not None and any(state(events[key]) in {"preparing", "in_progress"}
                                       and job.direction == "inbound" for key, (job, _) in jobs.items()):
            return wait("bay_busy", queue_size=len(queue))
        outstanding = sum(
            state(events.get(identifier, {})) in {"confirmed", "arrived"}
            for (identifier,) in connection.execute(
                "SELECT id FROM bookings WHERE day=? AND json_extract(payload,'$.direction')='inbound' AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled')", (day,))
        )
        next_times = [resource.release for resource in blockers if clock < resource.release < roster["end"]]
        for unavailable in (roster["unavailable"], roster["dock_unavailable"]):
            next_times.extend(end for blocks in unavailable.values() for _, end in blocks if clock < end < roster["end"])
        first_blocker = None
        for index, booking in enumerate(queue):
            own = next((claim for claim in blockers if claim.booking_id == booking.id and claim.kind == "protection"), None)
            if own and clock < own.start:
                next_times.append(own.start)
                first_blocker = first_blocker or "protected_appointment_pending"
                continue
            others = [claim for claim in blockers if claim.booking_id != booking.id]
            load = jobs[booking.id][1].get("load", {})
            expedite = not own and booking.direction == "inbound" and outstanding == 1
            if own:
                estimated = estimate(booking, load, len(own.worker_ids))
                end = clock + 60 * estimated["service_minutes"]
                candidate = replace(own, kind="service", start=clock, end=end,
                                    release=end + 60 * roster["buffer_minutes"])
                options = [(candidate, estimated)] if fits(roster, booking, candidate, others) else []
            else:
                options = list(placements(roster, booking, load, clock, others, kind="service", expedite=expedite))
            if present is not None and options:
                options = [option for option in options if len(option[0].worker_ids) <= present]
                if not options:
                    first_blocker = first_blocker or "insufficient_crew"
                    continue
            if not options:
                first_blocker = first_blocker or dispatch_blocker(
                    roster, booking, load, clock, others, protected=own, expedite=expedite)
                continue
            (selected, duration), reason = select_dispatch(options, booking.deadline * 60, expedite=expedite)
            identity = digest([day, revision, booking.id, selected.dock_id, selected.worker_ids])
            return {**common, **selected.public(day), "action": "assign", "recommendation_id": identity,
                    "reason_code": "protected_appointment" if own else reason,
                    "queue_size": len(queue), "skipped_count": index,
                    "priority": {"urgent": booking.urgent, "gate_wait_minutes": round(
                        (clock - since_midnight(datetime.fromisoformat(events[booking.id]["arrival"]["occurred_at"]))) / 60, 2
                    ), "preferred_window_end": at(day, booking.deadline * 60).isoformat(),
                                 "explanation": "Urgency first, then earliest recorded gate arrival and window end."},
                    "estimated_duration": duration, "feasible_crew_sizes": sorted(
                        {len(candidate.worker_ids) for candidate, _ in options}),
                    "next_availability_at": at(day, selected.release).isoformat()}
        return wait(first_blocker, min(next_times, default=None), queue_size=len(queue),
                    blocked_booking_id=queue[0].id)

    def event(self, identifier, body, key):
        def apply(connection, day, entity, now):
            booking, details = entity
            quick = isinstance(body, GateArrival)
            if quick and (booking.direction != "inbound" or not self.rules.is_open(now.date())):
                raise ManagerError("invalid_gate", "Use an inbound booking on an open day", 422)
            occurred = now if quick else body.occurred_at.astimezone(LOCAL_TZ)
            if occurred.date().isoformat() != day or occurred > now:
                raise ManagerError("invalid_observation_time", "Record an actual time on the committed day, at or before now", 422)
            if body.event == "arrival":
                now_utc = now.astimezone(timezone.utc).isoformat(timespec="microseconds")
                future_rows = connection.execute(
                    """SELECT id, event, occurred_at, written_at, payload FROM manager_events
                       WHERE booking_id = ? AND (julianday(occurred_at) > julianday(?) OR julianday(written_at) > julianday(?))""",
                    (identifier, now_utc, now_utc),
                ).fetchall()
                if future_rows:
                    req_row = connection.execute(
                        "SELECT id FROM manager_requests WHERE booking_id = ? LIMIT 1",
                        (identifier,),
                    ).fetchone()
                    if req_row:
                        connection.execute(
                            """INSERT INTO request_revisions(request_id, revision, kind, snapshot, effective_at, recorded_at)
                               SELECT ?, COALESCE(MAX(revision), 0) + 1, 'historical_arrival_archived', ?, ?, ?
                               FROM request_revisions WHERE request_id = ?""",
                            (
                                req_row[0],
                                encode([
                                    {
                                        "event": r[1],
                                        "historical_occurred_at": r[2],
                                        "historical_written_at": r[3],
                                        "payload": r[4],
                                    }
                                    for r in future_rows
                                ]),
                                now_utc,
                                now_utc,
                                req_row[0],
                            ),
                        )
                    connection.execute(
                        """DELETE FROM manager_events
                           WHERE booking_id = ? AND (julianday(occurred_at) > julianday(?) OR julianday(written_at) > julianday(?))""",
                        (identifier, now_utc, now_utc),
                    )
            events = progress(connection, day)
            observed = events[identifier]
            if NEXT.get(state(observed)) != body.event:
                raise ManagerError("invalid_transition", "The service event is out of order")
            if observed and occurred <= datetime.fromisoformat(next(reversed(observed.values()))["occurred_at"]):
                raise ManagerError("invalid_observation_time", "Service event times must increase", 422)
            clock = since_midnight(occurred)
            metadata = {}
            if body.event == "arrival":
                sequence = connection.execute("SELECT COALESCE(MAX(id),0)+1 FROM manager_events").fetchone()[0]
                metadata["sequence"] = sequence
            else:
                roster = self.require_roster(connection, day)
                blockers, _ = claims_and_events(connection, day, roster, clock, current=True)
                own = [claim for claim in blockers if claim.booking_id == identifier]
                others = [claim for claim in blockers if claim.booking_id != identifier]
                load = details.get("load", {})
                if body.event == "assign":
                    proposal = self.recommend(connection, day, occurred)
                    if body.recommendation_id and proposal.get("recommendation_id") != body.recommendation_id:
                        raise ManagerError("stale_recommendation", "Refresh the recommendation before approving it",
                                           revision=day_row(connection, day)[0])
                    count = body.crew_size if body.crew_size is not None else len(body.worker_ids)
                    actual = connection.execute("SELECT actual_workers FROM shift_workforce WHERE day=?", (day,)).fetchone()
                    if booking.direction == "inbound" and actual and actual[0] is not None:
                        if count > actual[0]:
                            raise ManagerError("resource_unavailable", "The crew exceeds today's recorded attendance")
                        if any(claim.kind == "service" and state(events[claim.booking_id]) in {"preparing", "in_progress"}
                               and booking_row(connection, claim.booking_id)[0].direction == "inbound"
                               for claim in others):
                            raise ManagerError("bay_busy", "Finish the active inbound order before assigning another")
                    matches = (proposal.get("booking_id") == identifier and proposal.get("dock_id") == body.dock_id
                               and proposal.get("crew_size") == count and
                               (body.worker_ids is None or tuple(sorted(body.worker_ids)) == tuple(proposal["worker_ids"])))
                    if body.recommendation_id and not matches and not body.override_reason:
                        raise ManagerError("override_reason_required", "Provide a reason for changing the recommendation", 422)
                    estimate_data = estimate(booking, load, count)
                    end = clock + 60 * estimate_data["service_minutes"]
                    release = end + 60 * roster["buffer_minutes"]
                    protected = next((claim for claim in own if claim.kind == "protection"), None)
                    if body.worker_ids is not None:
                        workers = tuple(sorted(body.worker_ids))
                    elif protected:
                        workers = protected.worker_ids
                    elif matches:
                        workers = tuple(proposal["worker_ids"])
                    else:
                        workers = available_workers(roster, booking, clock, release, others)[:count]
                    if protected and (clock < protected.start or body.dock_id != protected.dock_id
                                      or count != len(protected.worker_ids) or workers != protected.worker_ids):
                        raise ManagerError("commitment_conflict", "The assignment conflicts with the protected appointment")
                    if len(workers) != count:
                        raise ManagerError("resource_unavailable", "Too few qualified workers are free for the full job and release buffer")
                    candidate = Claim(identifier, "service", body.dock_id, workers, clock, end, release)
                    source = "deterministic" if body.recommendation_id and matches else "manual"
                    metadata.update({"decision_proposal": proposal, "estimate": estimate_data, "policy_source": source,
                                     "override_reason": body.override_reason, "recommendation_id": body.recommendation_id})
                else:
                    service = next(claim for claim in claim_rows(connection, day)
                                   if claim.booking_id == identifier and claim.kind == "service")
                    if body.event == "start":
                        estimate_data = observed["assign"]["estimate"]
                        delay_adjusted = clock + 60 * (estimate_data["unloading_minutes"] + estimate_data["closeout_minutes"])
                        end = max(service.end, delay_adjusted)
                        start_time = datetime.fromisoformat(observed["arrival"]["occurred_at"])
                        metadata["wait_minutes"] = (occurred - start_time).total_seconds() / 60
                    else:
                        end = clock
                    candidate = replace(service, end=end, release=end + 60 * roster["buffer_minutes"])
                if body.event == "complete":
                    if candidate.release > DAY_END:
                        raise ManagerError("resource_unavailable", "The recorded buffer must end within the operating date")
                    conflicts = [claim for claim in others if (
                        claim.dock_id == candidate.dock_id or set(claim.worker_ids).intersection(candidate.worker_ids)
                    ) and overlaps(candidate.start, candidate.release, [(claim.start, claim.release)])]
                    if any(claim.kind == "service" for claim in conflicts):
                        raise ManagerError("resource_unavailable", "The recorded service overlaps another actual assignment")
                    metadata["affected_commitments"] = sorted({claim.booking_id for claim in conflicts})
                    metadata["after_shift"] = candidate.end > roster["end"]
                elif not fits(roster, booking, candidate, others):
                    raise ManagerError("resource_unavailable", "The crew, dock, shift or buffer conflicts with another commitment")
                save_claim(connection, day, candidate)
                metadata["assignment"] = candidate.public(day)
            connection.execute(
                "INSERT INTO manager_events(booking_id,event,occurred_at,written_at,payload) VALUES (?,?,?,?,?)",
                (identifier, body.event, occurred.isoformat(), now.isoformat(), encode(metadata))
            )
            return {"booking_id": identifier, "status": PROGRESS[body.event],
                    "event": {"type": body.event, "occurred_at": occurred.isoformat(),
                              "written_at": now.isoformat(), **metadata}}, ()

        return self.command("event", identifier, body, key,
                            lambda connection: self.booking_scope(connection, identifier), apply)

    def snapshot(self, connection, day, now):
        revision, roster = day_row(connection, day)
        requests = [request_row(connection, key) for (key,) in connection.execute(
            "SELECT id FROM manager_requests WHERE requested_day=? ORDER BY created_at,id", (day,)
        )]
        ids = [identifier for (identifier,) in connection.execute("SELECT id FROM bookings WHERE day=? AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled') ORDER BY id", (day,))]
        records = {identifier: booking_row(connection, identifier) for identifier in ids}
        bookings = {identifier: record[0] for identifier, record in records.items()}
        site = self.store.conditions(connection, day)
        rows = claim_rows(connection, day)
        by_booking = defaultdict(dict)
        for claim in rows:
            by_booking[claim.booking_id][claim.kind] = claim.public(day)
        events = progress(connection, day)
        unloaded = {row[0]: datetime.fromisoformat(row[1]).astimezone(LOCAL_TZ) for row in connection.execute(
            """SELECT y.booking_id, y.occurred_at FROM yard_events y JOIN bookings b ON b.id=y.booking_id
               WHERE b.day=? AND y.event='unloading_finish'""", (day,))}

        def service_times(key, booking):
            arrival = events[key].get("arrival")
            if not arrival or booking.direction != "inbound":
                return {}
            gate = datetime.fromisoformat(arrival["occurred_at"]).astimezone(LOCAL_TZ)
            timing = {"service_due_at": due_at(gate, booking.vehicle, self.rules).isoformat()}
            if booking.vehicle == "truck":
                timing["lorry_score"] = lorry_outcome(gate, unloaded.get(key), now)
            return timing

        timing = {key: service_times(key, booking) for key, booking in bookings.items()}
        queue = [job for job in dispatch_queue(bookings, events, now)
                 if not timing[job.id].get("lorry_score", {}).get("assumed")]
        attendance = connection.execute("SELECT actual_workers FROM shift_workforce WHERE day=?", (day,)).fetchone()
        legacy = unresolved_locks(connection, day)
        captured = connection.execute("SELECT payload FROM manager_openings WHERE day=?", (day,)).fetchone()
        clock = since_midnight(now)
        live = []
        if roster and day == now.date().isoformat():
            blockers, _ = claims_and_events(connection, day, roster, clock, current=True)
            live = [claim for claim in blockers if claim.start <= clock < claim.release]
        resources = {"assigned_worker_ids": sorted({worker for claim in live for worker in claim.worker_ids}),
                     "occupied_dock_ids": sorted({claim.dock_id for claim in live}), "available_worker_ids": [],
                     "available_dock_ids": [],
                     "crew_by_bay": {claim.dock_id: len(claim.worker_ids) for claim in live}}
        if roster and not legacy and day == now.date().isoformat() and roster["start"] <= clock < roster["end"]:
            resources["available_worker_ids"] = [
                worker for worker in roster["worker_ids"] if worker not in resources["assigned_worker_ids"]
                and not any(start <= clock < end for start, end in roster["unavailable"].get(worker, ()))
            ]
            resources["available_dock_ids"] = [
                dock["id"] for dock in roster["docks"] if dock["id"] not in resources["occupied_dock_ids"]
                and not any(start <= clock < end for start, end in roster["dock_unavailable"].get(dock["id"], ()))
            ]
        legacy_by_booking = {row["booking_id"]: row for row in legacy}
        protection_state = {key: "mapping_required" for key in legacy_by_booking}
        protection_state.update({claim.booking_id: "protected" for claim in rows if claim.kind == "protection"})
        policy = self.rules.status(day, now.date(), sum(booking.vehicle == "container" for booking in bookings.values()))
        crew_plans = recorded_plans(connection, day)
        return {"day": day, "timezone": str(LOCAL_TZ), "revision": revision,
                "as_of": now.isoformat(), "admission": policy,
                "crew_plan": {"opening": crew_plans[0], "latest": crew_plans[-1], "revisions": crew_plans[1:]}
                if crew_plans else None,
                "crew_plan_preview": before_opening_preview(connection, day, roster, now, revision)
                if not crew_plans else None,
                "roster": roster or {"status": "manager_input_required"}, "resources": resources,
                "actual_workers": attendance[0] if attendance else None,
                "dispatch_queue": [booking.id for booking in queue],
                "requests": requests, "waitlist": [request for request in requests if request["status"] == "waitlisted"],
                "bookings": [
                    {**booking.model_dump(mode="json"), "booking_id": key, "vehicle_type": vehicle_type(booking.vehicle),
                     "status": state(events[key]), "events": events[key], **timing[key],
                     "arrival_preference": records[key][1].get("arrival_preference"),
                     "exact_eta": records[key][1].get("eta", booking.eta),
                     "reported_eta": site.arrivals.get(key),
                     "vehicle_format": records[key][1].get("vehicle_format"),
                     "load": records[key][1].get("load", {}),
                     "reservation": by_booking[key].get("protection") or legacy_by_booking.get(key),
                     "protection_status": protection_state.get(key),
                     "appointment": by_booking[key].get("appointment"), "assignment": by_booking[key].get("service")}
                    for key, booking in bookings.items()
                ],
                "opening_plan": json.loads(captured[0]) if captured else None, "unresolved_legacy_locks": legacy,
                "operational_assignments": [claim.public(day) for claim in rows if claim.kind == "service"],
                "dispatch_policy": POLICY, "shadow_status": "disabled", "offline_study": self.offline_study()}
