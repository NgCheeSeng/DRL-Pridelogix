import json
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from math import ceil
from pathlib import Path
from threading import RLock

from pridelogix.domain import Block, Booking, Dock, LIMITS, Warehouse, minute
from pridelogix.manager import legacy_vehicle
from pridelogix.scheduler import plan_day
from .database import engine, connect, initialize, legacy_request
from .manager_dispatch import LOCAL_TZ, at, estimate
from .manager_service import advance, booking_row, claim_rows, day_row, effective, history, opening, progress, state


class BookingConflict(ValueError):
    pass


def clock_string(minutes):
    return f"{minutes // 60:02}:{minutes % 60:02}"


class ScheduleStore:
    def __init__(self, db: Path, *, initialize_database=True, clock=None):
        self.db = db
        self.engine = engine(db)
        self.clock = clock or (lambda: datetime.now(LOCAL_TZ))
        self.mutex = RLock()
        if not initialize_database:
            return
        self.db.parent.mkdir(parents=True, exist_ok=True)
        initialize(self.db, rebuild=self.rebuild)

        with self.connection(write=True) as connection:
            old_dates = connection.execute(
                "SELECT day FROM schedules WHERE json_extract(payload, '$.policy') <> 'astar'"
            ).fetchall()
            for (day,) in old_dates:
                self.build_schedule(connection, day, self.conditions(connection, day))

    @contextmanager
    def connection(self, write: bool = False):
        connection = connect(self.db)
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection
        finally:
            connection.close()

    @staticmethod
    def conditions(connection, day: str) -> Warehouse:
        row = connection.execute("SELECT payload FROM warehouse WHERE day = ?", (day,)).fetchone()
        return Warehouse.model_validate_json(row[0]) if row else Warehouse()

    @staticmethod
    def legacy_locks(connection, day, site):
        resolved = {identifier for (identifier,) in connection.execute(
            "SELECT booking_id FROM manager_legacy_locks WHERE day=? AND resolved=1", (day,)
        )}
        return [lock for lock in site.locked if lock.booking_id not in resolved]

    def build_schedule(self, connection, day: str, site: Warehouse):
        rows = connection.execute("SELECT payload FROM bookings WHERE day = ? AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled') ORDER BY id", (day,)).fetchall()
        bookings = [Booking.model_validate_json(row[0]) for row in rows]
        by_id = {booking.id: booking for booking in bookings}
        revision, roster = day_row(connection, day)
        all_claims = claim_rows(connection, day)
        claims = effective(all_claims)
        protected = {claim.booking_id for claim in all_claims if claim.kind == 'protection'}
        own = {claim.booking_id for claim in claims}
        legacy_site = site
        events = progress(connection, day) if claims else {}
        if roster:
            docks = [Dock(id=position["id"], vehicles=[legacy_vehicle(v) for v in position["vehicle_types"]])
                     for position in roster["docks"]]
            dock_ids = {dock.id for dock in docks}
            blocked = [block for block in site.unavailable if block.resource_type == "crew" or block.resource_id in dock_ids]
            for claim in claims:
                release = claim.release
                if claim.kind == "service" and state(events.get(claim.booking_id)) in {"preparing", "in_progress"}:
                    now = self.clock().astimezone(LOCAL_TZ)
                    if now >= at(day, release):
                        release = max(release, roster["end"])
                end = min(1439, ceil(release / 60))
                start = int(claim.start // 60)
                if claim.dock_id in dock_ids and start < end:
                    interval = {"start": clock_string(start), "end": clock_string(end)}
                    blocked.append(Block(resource_type="dock", resource_id=claim.dock_id, **interval))
                    for crew in site.crews:
                        mapped = roster["legacy_crews"].get(crew, roster["worker_ids"])
                        if set(claim.worker_ids).intersection(mapped):
                            blocked.append(Block(resource_type="crew", resource_id=crew, **interval))
            legacy_site = site.model_copy(update={"shift_start": roster["shift"]["start"], "shift_end": roster["shift"]["end"],
                                                  "docks": docks, "unavailable": blocked,
                                                  "locked": self.legacy_locks(connection, day, site)})
        result = asdict(plan_day([booking for booking in bookings if booking.id not in own], legacy_site))
        for claim in claims:
            booking = by_id[claim.booking_id]
            trace = events.get(booking.id, {})
            estimated = trace.get("assign", {}).get("estimate") or estimate(
                booking, booking_row(connection, booking.id)[1].get("load", {}), len(claim.worker_ids)
            )
            unload_start = trace.get("start", {}).get("occurred_at")
            start = int(claim.start // 60)
            if unload_start:
                observed = datetime.fromisoformat(unload_start)
                start = observed.hour * 60 + observed.minute
            elif booking.direction == "outbound":
                start += estimated["setup_minutes"]
            result["assignments"].append({
                "booking_id": booking.id, "dock": claim.dock_id, "crew": ", ".join(claim.worker_ids),
                "crew_start": int(claim.start // 60), "start": start, "end": ceil(claim.end / 60),
                "buffer_until": ceil(claim.release / 60), "late": start > booking.deadline,
                "locked": booking.id in protected,
                "worker_ids": list(claim.worker_ids), "operational_status": state(trace),
                "resource_assignment": claim.public(day),
                "estimated_duration": estimated,
                "actual_unloading": unload_start is not None,
                "actual_completion": "complete" in trace,
            })
        result["assignments"].sort(key=lambda item: (item["start"], item["dock"], item["booking_id"]))
        for event in (*result["assignments"], *result["deferred"]):
            booking = by_id[event["booking_id"]]
            event.update(direction=booking.direction, vehicle=booking.vehicle, customer=booking.customer, urgent=booking.urgent,
                         requested_eta=booking.eta, latest_eta=site.arrivals.get(booking.id, booking.eta),
                         deadline=booking.deadline)
        result.update(day=day, shift_start=minute(legacy_site.shift_start), shift_end=minute(legacy_site.shift_end),
                      buffer_minutes=legacy_site.buffer_minutes, docks=[dock.id for dock in legacy_site.docks],
                      crews=roster["worker_ids"] if roster else legacy_site.crews,
                      updated_at=datetime.now(timezone.utc).isoformat())
        if revision or roster:
            result["revision"] = revision
        connection.execute("INSERT INTO schedules(day,payload) VALUES (?,?) ON CONFLICT(day) DO UPDATE SET payload=excluded.payload",
                           (day, json.dumps(result)))
        return result

    def add_booking(self, booking: Booking) -> bool:
        day = booking.day.isoformat()
        payload = booking.model_dump_json()
        with self.mutex, self.connection(write=True) as connection:
            previous = connection.execute("SELECT payload FROM bookings WHERE id = ?", (booking.id,)).fetchone()
            if previous:
                if Booking.model_validate_json(previous[0]) != booking:
                    raise BookingConflict("This booking ID already belongs to a different request")
                return False
            confirmed = connection.execute("SELECT COUNT(*) FROM bookings WHERE day = ? AND vehicle = ? AND NOT EXISTS (SELECT 1 FROM manager_request_outcomes o WHERE o.request_id=bookings.id AND o.outcome='cancelled')",
                                           (day, booking.vehicle)).fetchone()[0]
            if confirmed >= LIMITS[booking.vehicle]:
                raise BookingConflict(f"The {booking.vehicle} pool is full for {day}")
            now = self.clock().astimezone(LOCAL_TZ)
            opening(connection, day, now)
            connection.execute("INSERT INTO bookings VALUES (?, ?, ?, ?)", (booking.id, day, booking.vehicle, payload))
            legacy_request(connection, booking, now.isoformat())
            revision = advance(connection, day)
            self.build_schedule(connection, day, self.conditions(connection, day))
            history(connection, day, revision, "legacy_booking", now.isoformat(), {"booking_id": booking.id})
        return True

    def update_warehouse(self, day: date, site: Warehouse) -> dict:
        key = day.isoformat()
        with self.mutex, self.connection(write=True) as connection:
            previous = self.conditions(connection, key)
            _, roster = day_row(connection, key)
            if roster and site.model_dump(exclude={"arrivals"}) != previous.model_dump(exclude={"arrivals"}):
                raise BookingConflict("Change operational roster, resources and protection through the manager API")
            now = self.clock().astimezone(LOCAL_TZ)
            opening(connection, key, now)
            cached = connection.execute("SELECT payload FROM schedules WHERE day=?", (key,)).fetchone()
            stored = connection.execute("SELECT 1 FROM warehouse WHERE day=?", (key,)).fetchone()
            if cached and stored and site == previous:
                return json.loads(cached[0])
            if not roster:
                connection.execute("DELETE FROM manager_legacy_locks WHERE day=?", (key,))
                for lock in site.locked:
                    if not connection.execute("SELECT 1 FROM bookings WHERE id=? AND day=?", (lock.booking_id, key)).fetchone():
                        raise ValueError(f"Unknown locked booking {lock.booking_id}")
                    connection.execute("INSERT INTO manager_legacy_locks VALUES (?,?,?,0)",
                                       (lock.booking_id, key, lock.model_dump_json()))
            connection.execute("INSERT INTO warehouse(day,payload) VALUES (?,?) ON CONFLICT(day) DO UPDATE SET payload=excluded.payload",
                               (key, site.model_dump_json()))
            revision = advance(connection, key)
            result = self.build_schedule(connection, key, site)
            history(connection, key, revision, "legacy_warehouse", now.isoformat(), {"arrivals": site.arrivals})
            return result

    def capture_openings(self):
        with self.connection(write=True) as connection:
            now = self.clock().astimezone(LOCAL_TZ)
            today = now.date().isoformat()
            days = connection.execute(
                """SELECT d.day FROM manager_days d LEFT JOIN manager_openings o ON o.day=d.day
                   LEFT JOIN manager_crew_plans p ON p.day=d.day AND p.revision=0
                   WHERE d.day<=? AND (d.day=? OR p.day IS NULL OR (o.day IS NULL AND d.roster IS NOT NULL))""",
                (today, today),
            ).fetchall()
            for (day,) in days:
                opening(connection, day, now)

    def refresh_all(self, start: date | None = None):
        self.capture_openings()
        with self.mutex, self.connection(write=True) as connection:
            self.rebuild(connection, start)

    def rebuild(self, connection, start=None):
        days = connection.execute("SELECT day FROM (SELECT day FROM bookings UNION SELECT day FROM warehouse) WHERE day >= ?",
                                  (start.isoformat() if start else "",)).fetchall()
        for (day,) in days:
            self.build_schedule(connection, day, self.conditions(connection, day))

    def calendar(self, target: date, weekly: bool) -> list[dict]:
        start = target - timedelta(days=target.weekday()) if weekly else target
        days = [(start + timedelta(days=delta)).isoformat() for delta in range(7 if weekly else 1)]
        with self.connection() as connection:
            rows = dict(connection.execute("SELECT day, payload FROM schedules WHERE day BETWEEN ? AND ?", (days[0], days[-1])))
            settings = {day: (revision, json.loads(roster) if roster else None)
                        for day, revision, roster in connection.execute(
                            "SELECT day,revision,roster FROM manager_days WHERE day BETWEEN ? AND ?", (days[0], days[-1])
                        )}
        result = []
        for day in days:
            entry = json.loads(rows[day]) if day in rows else {
                "day": day, "assignments": [], "deferred": [], "buffer_minutes": 30, "shift_start": 480, "shift_end": 1020
            }
            if day in settings:
                entry["revision"] = settings[day][0]
            roster = settings.get(day, (None, None))[1]
            mapped = roster["legacy_crews"] if roster else {}
            for assignment in entry["assignments"]:
                members = assignment.get("worker_ids") or mapped.get(assignment.get("crew"))
                assignment["crew_count"] = 1
                assignment["worker_count"] = len(members) if members else None
                if members:
                    assignment["worker_ids"] = members
            result.append(entry)
        return result
