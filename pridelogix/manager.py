from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from .domain import Clock, Identifier, Input, Workload, minute


VehicleType = Literal["container", "lorry"]
VehicleFormat = Literal["20ft", "40ft", "40ft_high_cube", "truck_lorry"]
WorkerIds = Annotated[list[Identifier], Field(min_length=1, max_length=32)]
CrewSize = Annotated[int, Field(ge=1, le=32)]


class Revision(Input):
    expected_revision: int = Field(ge=0)


class Window(Input):
    start: Clock
    end: Clock

    @model_validator(mode="after")
    def ordered(self):
        if minute(self.start) >= minute(self.end):
            raise ValueError("The window must end after it starts")
        return self


class Position(Input):
    id: Identifier
    vehicle_types: list[VehicleType] = Field(min_length=1, max_length=2)


class Roster(Revision):
    headcount: int = Field(ge=1, le=32)
    worker_ids: WorkerIds | None = None
    generate_worker_ids: bool = False
    unavailable: dict[Identifier, list[Window]] = Field(default_factory=dict, max_length=32)
    qualifications: dict[Identifier, list[VehicleType]] | None = None
    shift: Window | None = None
    docks: list[Position] | None = Field(default=None, min_length=1, max_length=8)
    staging_capacity: int = Field(default=4, ge=1, le=32)
    arrival_grace_minutes: int = Field(default=15, ge=0, le=120)
    legacy_crews: dict[Identifier, WorkerIds] = Field(default_factory=dict)

    @model_validator(mode="after")
    def roster_matches_headcount(self):
        if (self.worker_ids is None) == (not self.generate_worker_ids):
            raise ValueError("Supply worker_ids or explicitly request generated worker IDs")
        workers = self.workers()
        if len(set(workers)) != self.headcount or len(workers) != self.headcount:
            raise ValueError("Headcount must match the number of distinct workers")
        references = set(self.unavailable) | set(self.qualifications or {})
        for crew in self.legacy_crews.values():
            if len(set(crew)) != len(crew):
                raise ValueError("A legacy crew must contain distinct workers")
            references.update(crew)
        if references - set(workers):
            raise ValueError("Availability and crew mappings must reference roster workers")
        if self.docks is not None and len({dock.id for dock in self.docks}) != len(self.docks):
            raise ValueError("Dock identifiers must be distinct")
        return self

    def workers(self):
        return sorted(self.worker_ids or [f"W{index:02d}" for index in range(1, self.headcount + 1)])


class Load(Workload):
    size: Literal["small", "medium", "large"] | None = None
    cargo: Literal["palletised", "loose"] = "palletised"
    sku_count: int = Field(default=1, ge=1, le=1000)
    special_handling: bool = False


class Intake(Revision):
    requested_day: date
    direction: Literal["inbound", "outbound"]
    vehicle_type: VehicleType
    eta: Clock | None = None
    arrival_until: Clock | None = None
    arrival_preference: Literal["not_sure", "morning", "afternoon"] | None = None
    vehicle_format: VehicleFormat | None = None
    urgent: bool = False
    customer_id: Identifier | None = None
    reference: str = Field(default="", max_length=160)
    load: Load = Field(default_factory=Load)

    @model_validator(mode="after")
    def window_order(self):
        if self.vehicle_format and (self.vehicle_format == "truck_lorry") != (self.vehicle_type == "lorry"):
            raise ValueError("Vehicle format must match the vehicle type")
        if not self.eta and (self.direction == "outbound" or self.arrival_preference is None or self.arrival_until):
            raise ValueError("Supply an exact ETA or select an inbound arrival preference")
        if self.arrival_until and self.eta and minute(self.arrival_until) < minute(self.eta):
            raise ValueError("Arrival window ends before its start")
        return self


class Decision(Revision):
    action: Literal["confirm", "waitlist", "decline"]
    reason: str = Field(min_length=1, max_length=500)
    reason_code: Identifier | None = None
    target_day: date | None = None
    expected_target_revision: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def target_is_confirmation(self):
        if self.action != "confirm" and (self.target_day is not None or self.expected_target_revision is not None):
            raise ValueError("An alternate day applies only to confirmation")
        if self.expected_target_revision is not None and self.target_day is None:
            raise ValueError("A target revision requires a target day")
        return self


class ReportedEta(Revision):
    eta: Clock
    reason: str = Field(min_length=1, max_length=500)


class Reservation(Revision):
    action: Literal["protect", "amend", "release"]
    reason: str = Field(min_length=1, max_length=500)
    start: Clock | None = None
    end: Clock | None = None
    dock_id: Identifier | None = None
    worker_ids: WorkerIds | None = None
    crew_size: CrewSize | None = None

    @model_validator(mode="after")
    def resources(self):
        if self.worker_ids is not None and self.crew_size is not None:
            raise ValueError("Supply either a worker count or worker IDs")
        crew = self.worker_ids is not None or self.crew_size is not None
        specified = [self.start is not None, self.end is not None, self.dock_id is not None, crew]
        if self.action == "release" and any(specified):
            raise ValueError("A release does not take resource fields")
        if any(specified) and not all(specified):
            raise ValueError("Supply the complete reservation interval, dock and workers")
        if self.action == "amend" and not all(specified):
            raise ValueError("An amendment requires resource fields")
        if self.start and self.end and minute(self.start) >= minute(self.end):
            raise ValueError("The reservation must end after it starts")
        return self


class GateArrival(Revision):
    """Use the warehouse clock inside the idempotent write transaction."""
    event: Literal["arrival"] = "arrival"


class ServiceEvent(Revision):
    event: Literal["arrival", "assign", "start", "complete"]
    occurred_at: AwareDatetime
    worker_ids: WorkerIds | None = None
    crew_size: CrewSize | None = None
    dock_id: Identifier | None = None
    recommendation_id: str | None = Field(default=None, max_length=128)
    override_reason: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def assignment_fields(self):
        if self.event == "assign":
            if not self.dock_id or (self.worker_ids is None) == (self.crew_size is None):
                raise ValueError("An assignment requires a dock and either a worker count or worker IDs")
        elif any((self.worker_ids, self.crew_size, self.dock_id, self.recommendation_id, self.override_reason)):
            raise ValueError("Resource and recommendation fields apply only to assignment")
        return self


def vehicle_type(legacy_vehicle):
    return "lorry" if legacy_vehicle == "truck" else legacy_vehicle


def legacy_vehicle(canonical_vehicle):
    return "truck" if canonical_vehicle == "lorry" else canonical_vehicle
