from dataclasses import dataclass, replace
from heapq import heappop, heappush
from itertools import count
from math import inf
from typing import Protocol

from .domain import Booking, DAY_MINUTES, SLOT, Warehouse, ceil_slot, minute


MAX_ACTIONS = 9
FEATURES_PER_ACTION = 10
LEGACY_OBSERVATION_SIZE = 5 + MAX_ACTIONS * FEATURES_PER_ACTION
OBSERVATION_SIZE = LEGACY_OBSERVATION_SIZE + 4 + MAX_ACTIONS * 4
FEATURE_VERSION = 2
OBSERVATION_SIZES = {1: LEGACY_OBSERVATION_SIZE, FEATURE_VERSION: OBSERVATION_SIZE}
DEFER_COST = 720
SEARCH_LIMIT = 2000


class Policy(Protocol):
    name: str

    def choose(self, observation: list[float]) -> int: ...


@dataclass(frozen=True)
class Task:
    booking: Booking
    ready: int
    deadline: int
    service: int
    prep: int
    carried_days: int = 0

    def cost(self, start: int) -> int:
        late_weight = 6 if self.booking.urgent else 3
        return max(0, start - self.ready) + late_weight * max(0, start - self.deadline)

    @property
    def defer_cost(self) -> int:
        return DEFER_COST + (360 if self.booking.urgent else 0)


@dataclass(frozen=True)
class Assignment:
    booking_id: str
    dock: str
    crew: str
    crew_start: int
    start: int
    end: int
    buffer_until: int
    late: bool
    locked: bool = False


@dataclass(frozen=True)
class Deferred:
    booking_id: str
    reason: str


@dataclass(frozen=True)
class Action:
    task: Task
    assignment: Assignment | None
    cost: int


@dataclass(frozen=True)
class State:
    pending: tuple[str, ...]
    assigned: tuple[Assignment, ...]
    deferred: tuple[Deferred, ...] = ()
    cost: int = 0
    choices: tuple[Action, ...] = ()


@dataclass
class Plan:
    assignments: list[Assignment]
    deferred: list[Deferred]
    score: int
    policy: str
    search_complete: bool | None = None
    expanded: int = 0
    fallbacks: int = 0


def overlaps(start: int, end: int, intervals: list[tuple[int, int]]) -> bool:
    return any(start < other_end and other_start < end for other_start, other_end in intervals)


class SchedulingProblem:
    def __init__(self, bookings: list[Booking], warehouse: Warehouse, *, as_of: int | None = None,
                 retained: tuple[Assignment, ...] = (), carried: dict[str, int] | None = None):
        self.warehouse = warehouse
        self.clock = as_of if as_of is not None else minute(warehouse.shift_start)
        self.shift_start = max(minute(warehouse.shift_start), self.clock)
        self.shift_end = minute(warehouse.shift_end)
        self.buffer = warehouse.buffer_minutes
        self.dock_ids = sorted(dock.id for dock in warehouse.docks)
        self.crew_ids = sorted(warehouse.crews)
        self.compatible = {vehicle: sorted(dock.id for dock in warehouse.docks if vehicle in dock.vehicles)
                           for vehicle in ("truck", "container")}
        self.blocks = {}
        for block in warehouse.unavailable:
            key = (block.resource_type, block.resource_id)
            self.blocks.setdefault(key, []).append((minute(block.start), minute(block.end)))
        self.tasks = {}
        carried = carried or {}
        for booking in bookings:
            ready = minute(warehouse.arrivals.get(booking.id, booking.eta))
            self.tasks[booking.id] = Task(booking, ready, booking.deadline, booking.service,
                                          booking.preparation, carried.get(booking.id, 0))

        assigned = list(retained)
        cost = 0
        occupied = {}
        for locked in warehouse.locked:
            task = self.tasks.get(locked.booking_id)
            if task is None:
                raise ValueError(f"Unknown locked booking {locked.booking_id!r} on this day")
            if locked.dock not in self.compatible[task.booking.vehicle]:
                raise ValueError(f"Locked dock is incompatible with booking {locked.booking_id!r}")
            start, end = minute(locked.start), minute(locked.end)
            crew_start = minute(locked.crew_start) if locked.crew_start else start
            held_until = end + self.buffer
            for resource, beginning in ((("dock", locked.dock), start), (("crew", locked.crew), crew_start)):
                intervals = occupied.setdefault(resource, [])
                if overlaps(beginning, held_until, intervals):
                    raise ValueError("Locked assignments conflict on a dock or crew, including buffer time")
                intervals.append((beginning, held_until))
            assigned.append(Assignment(locked.booking_id, locked.dock, locked.crew, crew_start, start, end,
                                       held_until, start > task.deadline, locked=True))
            cost += task.cost(start)
        locked_ids = {item.booking_id for item in assigned}
        pending = tuple(sorted(self.tasks.keys() - locked_ids, key=self.priority))
        self.initial = State(pending, tuple(assigned), cost=cost)

    def priority(self, identifier: str) -> tuple[bool, int, int, str]:
        task = self.tasks[identifier]
        return not task.booking.urgent, task.deadline, task.ready, identifier

    def intervals(self, state: State) -> dict:
        intervals = {key: list(times) for key, times in self.blocks.items()}
        for item in state.assigned:
            intervals.setdefault(("dock", item.dock), []).append((item.start, item.buffer_until))
            intervals.setdefault(("crew", item.crew), []).append((item.crew_start, item.buffer_until))
        return intervals

    def earliest(self, task: Task, dock: str, crew: str, intervals: dict) -> Assignment | None:
        start = ceil_slot(max(task.ready, self.shift_start + task.prep))
        dock_hold = intervals.get(("dock", dock), [])
        crew_hold = intervals.get(("crew", crew), [])
        while start + task.service + self.buffer <= self.shift_end:
            end = start + task.service
            buffer_until = end + self.buffer
            crew_start = start - task.prep
            if not overlaps(start, buffer_until, dock_hold) and not overlaps(crew_start, buffer_until, crew_hold):
                return Assignment(task.booking.id, dock, crew, crew_start, start, end,
                                  buffer_until, start > task.deadline)
            start += SLOT
        return None

    def actions(self, state: State) -> list[Action]:
        if not state.pending:
            return []
        intervals = self.intervals(state)
        placements = []
        for identifier in state.pending[:4]:
            task = self.tasks[identifier]
            options = []
            for dock in self.compatible[task.booking.vehicle]:
                for crew in self.crew_ids:
                    assignment = self.earliest(task, dock, crew, intervals)
                    if assignment is not None:
                        options.append(assignment)
            options.sort(key=lambda item: (item.start, item.dock, item.crew))
            placements.append([Action(task, item, task.cost(item.start)) for item in options[:2]])
        actions = [choices[rank] for rank in range(2) for choices in placements if len(choices) > rank]
        next_task = self.tasks[state.pending[0]]
        actions.append(Action(next_task, None, next_task.defer_cost))
        return actions

    def advance(self, state: State, action: Action) -> State:
        identifier = action.task.booking.id
        pending = tuple(item for item in state.pending if item != identifier)
        if action.assignment is None:
            row = Deferred(identifier, "No assignment selected within the buffered shift. Staff review required.")
            return replace(state, pending=pending, deferred=state.deferred + (row,), cost=state.cost + action.cost,
                           choices=state.choices + (action,))
        return replace(state, pending=pending, assigned=state.assigned + (action.assignment,),
                       cost=state.cost + action.cost, choices=state.choices + (action,))

    def lower_bound(self, state: State) -> int:
        result = state.cost
        for identifier in state.pending:
            task = self.tasks[identifier]
            start = ceil_slot(max(task.ready, self.shift_start + task.prep))
            if self.compatible[task.booking.vehicle] and self.crew_ids and start + task.service + self.buffer <= self.shift_end:
                result += min(task.defer_cost, task.cost(start))
            else:
                result += task.defer_cost
        return result

    def observation(self, state: State, actions: list[Action], version: int = FEATURE_VERSION) -> list[float]:
        features = [min(len(state.pending) / 8, 4), min(len(state.assigned) / 8, 4), len(self.dock_ids) / 8,
                    len(self.crew_ids) / 8, self.buffer / 120]
        for action in actions:
            task, item = action.task, action.assignment
            features.extend([
                1.0, float(item is not None), float(task.booking.vehicle == "container"),
                float(task.booking.direction == "outbound"), task.service / 480,
                task.deadline / DAY_MINUTES, item.start / DAY_MINUTES if item else 0,
                self.dock_ids.index(item.dock) / 8 if item else 0,
                self.crew_ids.index(item.crew) / 8 if item else 0,
                min(action.cost / DEFER_COST, 4),
            ])
        features.extend([0.0] * (LEGACY_OBSERVATION_SIZE - len(features)))
        if version == 1:
            return features
        day = self.tasks[state.pending[0]].booking.day if state.pending else None
        features.extend([
            self.clock / DAY_MINUTES, day.weekday() / 6 if day else 0,
            min(sum(self.tasks[key].booking.urgent for key in state.pending) / 8, 4),
            min(sum(self.tasks[key].carried_days > 0 for key in state.pending) / 8, 4),
        ])
        for action in actions:
            task = action.task
            features.extend([float(task.booking.urgent), task.prep / 480, task.ready / DAY_MINUTES,
                             min(task.carried_days / 3, 1)])
        features.extend([0.0] * (OBSERVATION_SIZE - len(features)))
        return features


def state_key(state: State) -> tuple:
    reservation = tuple(sorted((a.booking_id, a.dock, a.crew, a.crew_start, a.start, a.buffer_until)
                               for a in state.assigned))
    return state.pending, reservation


def astar(problem: SchedulingProblem, limit: int = SEARCH_LIMIT) -> tuple[State, bool, int]:
    initial = problem.initial
    best = initial
    while best.pending:
        best = problem.advance(best, problem.actions(best)[0])

    order = count()
    frontier = [(problem.lower_bound(initial), next(order), initial)]
    seen = {state_key(initial): initial.cost}
    expanded = 0
    while frontier and frontier[0][0] < best.cost and expanded < limit:
        _, _, state = heappop(frontier)
        if state.cost > seen[state_key(state)]:
            continue
        expanded += 1
        for action in problem.actions(state):
            successor = problem.advance(state, action)
            if not successor.pending:
                if successor.cost < best.cost:
                    best = successor
                continue
            bound = problem.lower_bound(successor)
            if bound >= best.cost:
                continue
            key = state_key(successor)
            if successor.cost < seen.get(key, inf):
                seen[key] = successor.cost
                heappush(frontier, (bound, next(order), successor))
    return best, not frontier or frontier[0][0] >= best.cost, expanded


def plan_day(bookings: list[Booking], warehouse: Warehouse, policy: Policy | None = None) -> Plan:
    problem = SchedulingProblem(bookings, warehouse)
    if policy is None:
        state, complete, expanded = astar(problem)
        return Plan(sorted(state.assigned, key=lambda row: (row.start, row.dock)), list(state.deferred),
                    state.cost, "astar", search_complete=complete, expanded=expanded)
    state = problem.initial
    fallbacks = 0
    while state.pending:
        actions = problem.actions(state)
        try:
            version = getattr(policy, "feature_version", FEATURE_VERSION)
            selection = policy.choose(problem.observation(state, actions, version))
            if type(selection) is not int or not 0 <= selection < len(actions):
                raise ValueError("Policy selected an invalid action")
        except Exception:
            selection = 0
            fallbacks += 1
        state = problem.advance(state, actions[selection])
    return Plan(sorted(state.assigned, key=lambda row: (row.start, row.dock)), list(state.deferred),
                state.cost, policy.name, fallbacks=fallbacks)
