from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from datetime import date
from heapq import heappop, heappush
from itertools import count
from math import ceil
from random import Random

from .simulator import (BUFFER, DOCKS, LIMITS, OPEN, TEAM_LIMITS, YARD_CAPACITY, CalendarLedger,
                        Config, Occupancy, Request, calendar_day, day_stream, duration, occupancy_at,
                        priority, reference_workers, shift, stamp, week)


ORDER = {name: index for index, name in enumerate((
    "complete", "release", "open", "shortage", "eta", "arrival", "request", "review",
    "retry", "expiry", "close", "tick", "end",
))}
HOLD = 8


@dataclass(slots=True)
class Booking:
    request: Request
    status: str = "new"
    day: date | None = None
    expected: int | None = None
    arrival: int | None = None
    attempt: int = 0


@dataclass(frozen=True, slots=True)
class Action:
    kind: str
    job_id: str | None = None
    dock: str | None = None
    workers: int = 0
    start: int | None = None
    estimates: Occupancy | None = None
    priority: int = 0
    rank: int = 0
    target: date | None = None
    forecast_load: float = 0.0


@dataclass(frozen=True, slots=True)
class Reservation:
    job_id: str
    workers: int
    release: int
    stop: int
    estimated_release: int


def slots(lower: int, upper: int):
    return range(((lower + 14) // 15) * 15, upper, 15)


class Dispatch:
    """A seeded event clock with a fixed booking rule and an online dispatch interface."""

    def __init__(self, seed: int, config: Config, scenario=None, *, confirmed=False, trace=False, docks=None):
        self.docks = DOCKS if docks is None else docks
        self.seed = seed
        self.config = config
        self.confirmed_fixture = confirmed
        self.keep_trace = trace
        self.trace = []
        self.ledger = CalendarLedger(keep_log=trace)
        self._ledger_jobs = []
        self._ledger_workers = None
        self._ledger_closing = False
        self.now = stamp(config.start, 0)
        self.events = []
        self.serial = count()
        self.records = {}
        self.confirmed = defaultdict(dict)
        self.rosters = {}
        self.ready = {}
        self.yard = set()
        self.outside = deque()
        self.active = {}
        self.duration_cache = {}
        self.forecast_cache = {}
        self.metrics = Counter()
        self.waits = []
        self.cost = 0
        self.closed = True
        self.shortage = 0
        self.terminated = False
        self.phase = "dispatch"
        self.actions = {}
        operating_days = day_stream(seed, config) if scenario is None else scenario
        for day in operating_days:
            self.metrics["operating_days"] += 1
            self.metrics["peak_days"] += day.peak
            self.push(stamp(day.date, OPEN), "open", day.workers)
            if day.shortage:
                self.push(stamp(day.date, 600), "shortage", 1)
                self.push(stamp(day.date, 840), "shortage", 0)
            self.push(stamp(day.date, shift(day.date)[1]), "close")
            for job in day.requests:
                self.push(job.released, "request", job)
        self.push(stamp(config.end, 0), "end")

    @property
    def day(self):
        return calendar_day(self.now)

    @property
    def allocated(self):
        return sum(item.workers for item in self.active.values())

    @property
    def free_workers(self):
        # Staff can leave once idle. A shortage never interrupts an active team's reservation.
        return max(0, self.rosters.get(self.day, 6) - self.shortage - self.allocated)

    def push(self, at, event, value=None):
        heappush(self.events, (at, ORDER[event], next(self.serial), event, value))

    def estimates(self, job: Request, workers: int) -> Occupancy:
        key = (job.id, workers)
        if key not in self.duration_cache:
            self.duration_cache[key] = duration(job, workers)
        return self.duration_cache[key]

    def advance_clock(self, target):
        if target < self.now:
            raise RuntimeError("Simulation clock ran backwards")
        wait = (target - self.now) * (len(self.ready) + len(self.outside))
        self.metrics["vehicle_wait_minutes"] += wait
        self.cost += wait
        if self.shortage:
            idle = max(0, self.rosters.get(self.day, 6) - self.allocated)
            self.metrics["deferred_shortage_worker_minutes"] += (target - self.now) * max(0, self.shortage - idle)
        if target != self.now:
            self.flush_calendar()
        self.now = target

    def flush_calendar(self):
        if self._ledger_jobs or self._ledger_workers is not None or self._ledger_closing:
            checks = {}
            if self.keep_trace and self._ledger_workers is not None:
                targets = {self.day}
                if self.day.weekday() == 0:
                    targets.update(day for day in self.ledger.drafts if week(day) == week(self.day))
                for day in sorted(targets):
                    if committed := self.confirmed.get(day):
                        waiting = [item for item in committed.values() if item.status in {"confirmed", "ready", "outside"}]
                        last = max(waiting, key=lambda item: (item.expected, item.request.id), default=None)
                        checks[day] = last is None or self.forecast(
                            last.request, day, revised=True, check_existing=True
                        ) is not None
            self.ledger.apply(self.now, self._ledger_jobs, workers=self._ledger_workers,
                              closing=self._ledger_closing, revalidated=checks)
            self._ledger_jobs.clear()
            self._ledger_workers = None
            self._ledger_closing = False

    def count_confirmed(self, day, vehicle):
        return sum(record.request.vehicle == vehicle for record in self.confirmed.get(day, {}).values())

    def close_booking(self, record, *, completed=False):
        if record.status in {"completed", "missed"}:
            return
        self.ready.pop(record.request.id, None)
        self.yard.discard(record.request.id)
        record.status = "completed" if completed else "missed"
        self.metrics[record.status] += 1
        self.metrics[f"urgent_{record.status}"] += record.request.urgent
        if not completed:
            self.cost += 1080 if record.request.urgent else 540

    def confirm(self, record, day, eta):
        if record.day is not None:
            self.confirmed[record.day].pop(record.request.id, None)
        record.day = day
        record.status = "confirmed"
        record.arrival = None
        record.attempt += 1
        expected = max(self.now, stamp(day, eta))
        record.expected = expected
        self.confirmed[day][record.request.id] = record
        self._ledger_jobs.append(replace(record.request, day=day, eta=expected % 1440))
        self.metrics["confirmed"] += 1

        rng = Random(record.request.load_seed ^ (record.attempt - 1))
        delay = rng.choice((15, 30, 60, 90)) if rng.random() < self.config.eta_delay_rate else 0
        if delay and expected + delay <= stamp(day, shift(day)[1]):
            self.push(max(self.now, expected - 15), "eta", (record.request.id, record.attempt, expected + delay))
        self.push(expected + delay, "arrival", (record.request.id, record.attempt))

    def forecast(self, job, day, *, revised=False, check_existing=False):
        """Greedy P90 feasibility against bookings already committed to the date."""
        if day < self.day or day >= self.config.end or shift(day) is None:
            return None
        if not check_existing and job.id in self.confirmed.get(day, {}):
            return None
        current = revised and day == self.day
        roster = self.rosters.get(day, 6) - (self.shortage if current else 0)
        hours = shift(day)
        end = hours[1]
        both = self.confirmed.get(day, {})
        if check_existing:
            both = {identifier: item for identifier, item in both.items() if identifier != job.id}
        held = tuple(self.active.items()) if current else ()
        snapshot = tuple((key, item.expected, item.status if current else "") for key, item in both.items())
        cache_key = (job.id, day, self.now if day == self.day else 0, roster, revised, snapshot, held)
        if cache_key in self.forecast_cache:
            return self.forecast_cache[cache_key]
        work = [0] * 96
        occupied = {dock: [False] * 96 for dock in self.docks}
        for dock, reservation in held:
            start = self.now % 1440
            finish = max(start + 15, reservation.estimated_release - stamp(day, 0))
            for index in range(start // 15, min(96, (finish + 14) // 15)):
                work[index] += reservation.workers
                occupied[dock][index] = True
        assignments = [(item.request, max(item.expected % 1440, self.now % 1440) if current else item.expected % 1440)
                       for item in both.values()
                       if not current or item.status in {"confirmed", "ready", "outside"}]
        eta = min(job.eta, end - 15)
        assignments.sort(key=lambda pair: (pair[1], pair[0].id))
        assignments.append((job, max(eta, self.now % 1440) if day == self.day else eta))
        result = None
        for pending, ready in assignments:
            feasible = []
            minimum, maximum = TEAM_LIMITS[pending.vehicle]
            for workers in range(minimum, min(maximum, roster) + 1):
                estimates = self.estimates(pending, workers)
                hold = estimates.p90 + BUFFER
                for dock, vehicles in self.docks.items():
                    if pending.vehicle not in vehicles:
                        continue
                    for start in slots(max(OPEN, ready), end - hold + 1):
                        left, right = start // 15, (start + hold) // 15
                        if any(occupied[dock][left:right]) or max(work[left:right]) + workers > roster:
                            continue
                        feasible.append((start + hold, workers, dock, start, estimates))
                        break
            if not feasible:
                self.forecast_cache[cache_key] = None
                return None
            finish, workers, dock, start, estimates = min(feasible)
            left, right = start // 15, finish // 15
            for index in range(left, right):
                work[index] += workers
                occupied[dock][index] = True
            if pending.id == job.id:
                load = sum(work) / (roster * (end - OPEN) / 15)
                result = Action("accept", job.id, dock, workers, stamp(day, start), estimates,
                                priority(job, self.now if day == self.day else stamp(day, OPEN), day=day,
                                         reference_p90=self.estimates(job, reference_workers(job)).p90).total,
                                target=day, forecast_load=load)
        self.forecast_cache[cache_key] = result
        return result

    def intake(self, request):
        if request.id in self.records:
            return
        record = Booking(request)
        self.records[request.id] = record
        self.metrics["received"] += 1
        self.metrics["urgent_received"] += request.urgent
        self.metrics["future_week_requests"] += (request.day.toordinal() - request.day.weekday()
                                                 > self.day.toordinal() - self.day.weekday())
        self.admit(record)

    def admit(self, record):
        request = record.request
        if self.confirmed_fixture:
            self.confirm(record, request.day, request.eta)
        elif self.count_confirmed(request.day, request.vehicle) < LIMITS[request.vehicle]:
            option = self.forecast(request, request.day)
            if option:
                self.confirm(record, request.day, request.eta)
            else:
                self.close_booking(record)
        else:
            self.close_booking(record)

    def _arrival(self, record):
        if self.closed or record.day != self.day or self.now >= stamp(self.day, shift(self.day)[1]):
            self.unserved(record)
            return
        record.arrival = self.now
        self.metrics["arrivals"] += 1
        if record.request.vehicle == "container":
            if len(self.yard) == YARD_CAPACITY:
                record.status = "outside"
                self.outside.append(record)
                self.metrics["peak_outside"] = max(self.metrics["peak_outside"], len(self.outside))
                return
            self.yard.add(record.request.id)
            self.metrics["peak_yard"] = max(self.metrics["peak_yard"], len(self.yard))
        record.status = "ready"
        self.ready[record.request.id] = record

    def unserved(self, record):
        self.close_booking(record)

    def _finish(self, identifier):
        record = self.records[identifier]
        self.close_booking(record, completed=True)
        if not self.closed and len(self.yard) < YARD_CAPACITY and self.outside:
            waiting = self.outside.popleft()
            waiting.status = "ready"
            self.yard.add(waiting.request.id)
            self.ready[waiting.request.id] = waiting

    def _close(self):
        self.closed = True
        self._ledger_closing = True
        for record in [*self.ready.values(), *self.outside, *self.confirmed[self.day].values()]:
            if record.status in {"ready", "outside", "confirmed"}:
                self.unserved(record)
        self.outside.clear()
        self.metrics["closing_overruns"] += sum(item.stop > self.now for item in self.active.values())

    def handle(self, event, data):
        if event == "open":
            self.rosters[self.day] = data
            self._ledger_workers = data
            self.closed = False
            self.shortage = 0
        elif event == "close":
            self._close()
        elif event == "request":
            self.intake(data)
        elif event == "shortage":
            self.shortage = data
            self.metrics["shortages"] += bool(data)
        elif event in {"arrival", "eta"}:
            identifier, attempt, *rest = data
            record = self.records[identifier]
            if record.status == "confirmed" and record.attempt == attempt:
                if event == "eta":
                    record.expected = rest[0]
                    self.metrics["eta_updates"] += 1
                else:
                    self._arrival(record)
        elif event == "release":
            del self.active[data]
        elif event == "complete":
            self._finish(data)
        elif event == "end":
            for record in self.records.values():
                if record.status != "active":
                    self.close_booking(record)
            if not self.active:
                self.terminated = True

    def score(self, record):
        job = record.request
        carry = 0
        day = job.day
        while day < self.day and carry < 2:
            day = date.fromordinal(day.toordinal() + 1)
            carry += shift(day) is not None
        return priority(job, self.now, record.arrival, carry, day=self.day,
                        reference_p90=self.estimates(job, reference_workers(job)).p90)

    def dispatch_actions(self):
        if self.closed or not self.ready or len(self.active) == len(self.docks):
            return {}
        free = self.free_workers
        if free < 2:
            return {}
        closing = stamp(self.day, shift(self.day)[1])
        scored = [(record, self.score(record).total) for record in self.ready.values()]
        scored.sort(key=lambda item: (-item[1], item[0].arrival, item[0].request.released, item[0].request.id))
        actions = {}
        rank = 0
        for record, score in scored:
            job = record.request
            minimum, maximum = TEAM_LIMITS[job.vehicle]
            options = []
            start = ((self.now + 14) // 15) * 15
            if start != self.now:
                self.push(start, "tick")
                return {}
            for workers in range(minimum, min(maximum, free) + 1):
                estimates = self.estimates(job, workers)
                if start + estimates.p90 + BUFFER <= closing:
                    options.extend((estimates.p90, workers, dock, estimates) for dock, vehicles in self.docks.items()
                                   if dock not in self.active and job.vehicle in vehicles)
            if options:
                rank += 1
                for _, workers, dock, estimates in sorted(options)[:2]:
                    actions[len(actions)] = Action("assign", job.id, dock, workers, start, estimates, score, rank,
                                                    target=self.day)
                if rank == 4:
                    break
        if actions:
            actions[HOLD] = Action("hold")
        return actions

    def choose_actions(self):
        self.phase = "dispatch"
        return self.dispatch_actions()

    def seek(self):
        if self.actions:
            return list(self.actions.values())
        while not self.terminated:
            while self.events and self.events[0][0] == self.now:
                _, _, _, event, data = heappop(self.events)
                self.handle(event, data)
            if self.terminated:
                break
            self.actions = self.choose_actions()
            if self.actions:
                return list(self.actions.values())
            if not self.events:
                self.terminated = True
                break
            self.advance_clock(self.events[0][0])
        self.flush_calendar()
        return []

    def _assign(self, option):
        record = self.ready.pop(option.job_id)
        if not (not self.closed and option.dock not in self.active and option.workers <= self.free_workers
                and record.request.vehicle in self.docks[option.dock] and option.start == self.now):
            self.metrics["violations"] += 1
            raise RuntimeError("Dispatch exceeded current resource availability")
        record.status = "active"
        quantile = Random(record.request.load_seed ^ 0x5F1EAD).random()
        stop = self.now + occupancy_at(record.request, option.workers, quantile)
        self.active[option.dock] = Reservation(option.job_id, option.workers, stop + BUFFER, stop,
                                                 self.now + option.estimates.p90 + BUFFER)
        wait = self.now - record.arrival
        self.waits.append(wait)
        self.metrics["started"] += 1
        if record.request.preference and ((self.now % 1440 < 720) != (record.request.preference == "morning")):
            self.metrics["outside_preference"] += 1
            self.cost += 15
        if self.keep_trace:
            self.trace.append({"job_id": option.job_id, "start": self.now, "dock": option.dock,
                               "workers": option.workers, "workers_in_use": self.allocated,
                               "roster": self.rosters.get(self.day, 6), "wait": wait,
                               "priority": option.priority, "rank": option.rank,
                               "p10": option.estimates.p10, "p50": option.estimates.p50, "p90": option.estimates.p90,
                               "actual_stop": stop, "buffer_until": stop + BUFFER,
                               "priority_urgency": 40 if record.request.urgent else 0,
                               "priority_waiting": min(30, wait // 5),
                               "priority_start_risk": self.score(record).start_risk,
                               "priority_carry": self.score(record).carry,
                               "available": tuple(action.job_id for action in self.actions.values() if action.job_id)})
        self.push(stop, "complete", option.job_id)
        self.push(stop + BUFFER, "release", option.dock)

    def act(self, option):
        if option not in self.actions.values():
            raise ValueError("Choose a feasible action")
        if option.kind == "assign":
            self._assign(option)
        elif option.kind == "hold":
            target = min(self.now + 15, self.events[0][0])
            self.advance_clock(target)
        else:
            raise ValueError("Unsupported dispatch action")
        self.actions = {}
        self.metrics["decisions"] += 1

    def report(self):
        waits = sorted(self.waits)
        result = {**self.metrics, "cost": self.cost,
                  "p90_wait": waits[ceil(0.90 * len(waits)) - 1] if waits else 0,
                  "mean_wait": sum(waits) / len(waits) if waits else 0,
                  "completion_rate": self.metrics["completed"] / max(1, self.metrics["received"]),
                  "urgent_completion_rate": self.metrics["urgent_completed"] / max(1, self.metrics["urgent_received"])}
        for key in ("received", "completed", "missed", "urgent_received", "urgent_completed", "peak_yard",
                    "peak_outside", "vehicle_wait_minutes", "violations", "decisions"):
            result.setdefault(key, 0)
        return result


def scripted(dispatch):
    while options := dispatch.seek():
        dispatch.act(options[0])
    return dispatch.report()
