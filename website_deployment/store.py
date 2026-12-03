import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from pridelogix.domain import Booking, LIMITS, Warehouse, minute
from pridelogix.scheduler import plan_day


class BookingConflict(ValueError):
    pass


class ScheduleStore:
    def __init__(self, db: Path):
        self.db = db
        self.mutex = RLock()
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS bookings (
                    id TEXT PRIMARY KEY, day TEXT NOT NULL, vehicle TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS bookings_day ON bookings(day, vehicle);
                CREATE TABLE IF NOT EXISTS warehouse (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS schedules (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
            """)
        with self.connection(write=True) as connection:
            old_dates = connection.execute(
                "SELECT day FROM schedules WHERE json_extract(payload, '$.policy') <> 'astar'"
            ).fetchall()
            for (day,) in old_dates:
                self.build_schedule(connection, day, self.conditions(connection, day))

    @contextmanager
    def connection(self, write: bool = False):
        connection = sqlite3.connect(self.db, timeout=20)
        try:
            with connection:
                if write:
                    connection.execute("BEGIN IMMEDIATE")
                yield connection
        finally:
            connection.close()

    @staticmethod
    def conditions(connection, day: str) -> Warehouse:
        row = connection.execute("SELECT payload FROM warehouse WHERE day = ?", (day,)).fetchone()
        return Warehouse.model_validate_json(row[0]) if row else Warehouse()

    @staticmethod
    def build_schedule(connection, day: str, site: Warehouse):
        rows = connection.execute("SELECT payload FROM bookings WHERE day = ? ORDER BY id", (day,)).fetchall()
        bookings = [Booking.model_validate_json(row[0]) for row in rows]
        by_id = {booking.id: booking for booking in bookings}
        result = asdict(plan_day(bookings, site))
        for event in (*result["assignments"], *result["deferred"]):
            booking = by_id[event["booking_id"]]
            event.update(direction=booking.direction, vehicle=booking.vehicle, customer=booking.customer, urgent=booking.urgent,
                         requested_eta=booking.eta, latest_eta=site.arrivals.get(booking.id, booking.eta),
                         deadline=booking.deadline)
        result.update(day=day, shift_start=minute(site.shift_start), shift_end=minute(site.shift_end),
                      buffer_minutes=site.buffer_minutes, docks=[dock.id for dock in site.docks], crews=site.crews,
                      updated_at=datetime.now(timezone.utc).isoformat())
        connection.execute("INSERT INTO schedules(day, payload) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET payload = excluded.payload",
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
            confirmed = connection.execute("SELECT COUNT(*) FROM bookings WHERE day = ? AND vehicle = ?",
                                           (day, booking.vehicle)).fetchone()[0]
            if confirmed >= LIMITS[booking.vehicle]:
                raise BookingConflict(f"The {booking.vehicle} pool is full for {day}")
            connection.execute("INSERT INTO bookings VALUES (?, ?, ?, ?)", (booking.id, day, booking.vehicle, payload))
            self.build_schedule(connection, day, self.conditions(connection, day))
        return True

    def update_warehouse(self, day: date, site: Warehouse) -> dict:
        key = day.isoformat()
        with self.mutex, self.connection(write=True) as connection:
            result = self.build_schedule(connection, key, site)
            connection.execute("INSERT INTO warehouse(day, payload) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET payload = excluded.payload",
                               (key, site.model_dump_json()))
        return result

    def refresh_all(self, start: date | None = None):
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
        return [json.loads(rows[day]) if day in rows else {"day": day, "assignments": [], "deferred": [],
                "buffer_minutes": 30, "shift_start": 480, "shift_end": 1020} for day in days]
