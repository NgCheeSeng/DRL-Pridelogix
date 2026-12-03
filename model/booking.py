from collections import deque
from dataclasses import replace
from random import Random

from .dispatch import Action, Dispatch
from .simulator import LIMITS, OPEN, next_day, shift, stamp


class BookingStudy(Dispatch):
    """Adds booking recommendations and seeded manager responses before dispatch."""

    def __init__(self, *args, **kwargs):
        self.backlog = deque()
        self.reviewed = set()
        self.exceptions = set()
        super().__init__(*args, **kwargs)

    def admit(self, record):
        self.backlog.append(record)
        expiry = next_day(record.request.day, 2)
        if expiry < self.config.end:
            self.push(stamp(expiry, shift(expiry)[1]), "expiry", record.request.id)

    def _next_wave(self):
        hours = shift(self.day)
        if hours:
            for minute in self.config.waves:
                if self.now < stamp(self.day, minute) < stamp(self.day, hours[1]):
                    return stamp(self.day, minute)
        return stamp(next_day(self.day), OPEN)

    def _in_default(self, job, day):
        return self.count_confirmed(day, job.vehicle) < LIMITS[job.vehicle]

    def _seen_review(self, job, kind, day):
        return (job.id, kind, day) in self.reviewed

    def _booking_options(self, record):
        job = record.request
        actions = {}
        if record.day is None:
            requested = self.forecast(job, job.day, revised=True)
            if requested:
                if self._in_default(job, job.day):
                    actions[0] = requested
                elif job.day not in self.exceptions and not self._seen_review(job, "exception", job.day):
                    actions[2] = replace(requested, kind="exception")
        for offset in (1, 2):
            target = next_day(job.day, offset)
            if self._in_default(job, target) and not self._seen_review(job, "alternate", target):
                option = self.forecast(job, target, revised=True)
                if option and record.day != target:
                    actions[1] = replace(option, kind="alternate")
                    break
        actions[3] = Action("waitlist", job.id, priority=40 if job.urgent else 0, target=job.day)
        return actions

    def choose_actions(self):
        while self.backlog and self.backlog[0].status not in {"new", "waiting"}:
            self.backlog.popleft()
        if self.backlog:
            self.phase = "booking"
            return self._booking_options(self.backlog[0])
        return super().choose_actions()

    def _waitlist(self, record):
        record.status = "waiting"
        retry_day = max(next_day(self.day), record.request.day)
        retry = stamp(retry_day, OPEN)
        expiry = next_day(record.request.day, 2)
        if retry < min(stamp(expiry, shift(expiry)[1]), stamp(self.config.end, 0)):
            self.push(retry, "retry", record.request.id)

    def unserved(self, record):
        self.ready.pop(record.request.id, None)
        self.yard.discard(record.request.id)
        record.arrival = None
        self._waitlist(record)
        self.metrics["needs_customer_change"] += 1

    def _approval(self, identifier, kind, day):
        record = self.records[identifier]
        if record.status != "review":
            return
        job = record.request
        self.metrics["review_resolved"] += 1
        rng = Random(f"{self.seed}:{identifier}:{kind}:{day.isoformat()}")
        draw = rng.random()
        approval, decline, _ = self.config.review_probabilities
        if draw >= approval:
            self.metrics["review_declined" if draw < approval + decline else "review_timeout"] += 1
            self._waitlist(record)
            return
        option = self.forecast(job, day, revised=True)
        ordinary = self._in_default(job, day)
        permitted = day not in self.exceptions if kind == "exception" else ordinary
        if option is None or not permitted:
            self.metrics["review_capacity_lost"] += 1
            self._waitlist(record)
            return
        if kind == "exception" and not ordinary:
            self.exceptions.add(day)
            self.metrics["approved_exceptions"] += 1
        self.metrics["review_approved"] += 1
        self.confirm(record, day, min(job.eta, shift(day)[1] - 15))

    def handle(self, event, data):
        if event == "review":
            self._approval(*data)
        elif event == "retry":
            record = self.records[data]
            if record.status == "waiting":
                self.backlog.append(record)
        elif event == "expiry":
            record = self.records[data]
            if record.status in {"new", "waiting", "review"}:
                self.metrics["review_resolved"] += record.status == "review"
                self.close_booking(record)
        else:
            super().handle(event, data)
            if event == "close":
                for record in self.confirmed[self.day].values():
                    if record.status == "waiting" and self.day >= next_day(record.request.day, 2):
                        self.close_booking(record)

    def act(self, option):
        if self.phase != "booking":
            return super().act(option)
        if option not in self.actions.values():
            raise ValueError("Choose an available booking recommendation")
        record = self.backlog.popleft()
        job = record.request
        if option.kind == "accept":
            self.confirm(record, option.target, job.eta)
        elif option.kind == "waitlist":
            self._waitlist(record)
            self.metrics["waitlisted"] += 1
        else:
            record.status = "review"
            self.reviewed.add((job.id, option.kind, option.target))
            self.metrics["review_requested"] += 1
            response = self._next_wave()
            self.push(response, "review", (job.id, option.kind, option.target))
        self.metrics["decisions"] += 1
        self.actions = {}
