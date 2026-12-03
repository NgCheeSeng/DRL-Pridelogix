from dataclasses import dataclass, replace
from heapq import heappop, heappush
from itertools import count
from math import inf

from .domain import Booking, SLOT, Warehouse, ceil_slot, minute


DEFER_COST = 720
SEARCH_LIMIT = 2000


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


def plan_day(bookings: list[Booking], warehouse: Warehouse) -> Plan:
    state, complete, expanded = astar(SchedulingProblem(bookings, warehouse))
    return Plan(sorted(state.assigned, key=lambda row: (row.start, row.dock)), list(state.deferred),
                state.cost, "astar", search_complete=complete, expanded=expanded)
