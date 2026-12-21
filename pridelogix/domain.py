from datetime import date, time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Vehicle = Literal["container", "truck"]
Clock = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Identifier = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]
Duration = Annotated[int, Field(ge=15, le=480)]
SLOT = 15
DAY_MINUTES = 24 * 60
LIMITS = {"container": 3, "truck": 5}


def minute(value: str) -> int:
    clock = time.fromisoformat(value)
    return clock.hour * 60 + clock.minute


def ceil_slot(value: int) -> int:
    return ((value + SLOT - 1) // SLOT) * SLOT


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Workload(Input):
    pallets: int | None = Field(default=None, gt=0, le=1_000)
    cartons: int | None = Field(default=None, gt=0, le=20_000)
    notes: str = Field(default="", max_length=500)


class Booking(Input):
    id: Identifier
    day: date
    direction: Literal["inbound", "outbound"]
    vehicle: Vehicle
    urgent: bool = False
    eta: Clock
    arrival_until: Clock | None = None
    service_minutes: Duration | None = None
    prep_minutes: Duration | None = None
    customer: str = Field(default="", max_length=160)
    workload: Workload = Field(default_factory=Workload)

    @model_validator(mode="after")
    def check_window(self):
        if self.arrival_until and minute(self.arrival_until) < minute(self.eta):
            raise ValueError("Arrival window ends before its start")
        if self.direction == "inbound" and self.prep_minutes is not None:
            raise ValueError("Preparation time applies to outbound bookings")
        return self

    @property
    def deadline(self) -> int:
        return minute(self.arrival_until) if self.arrival_until else min(minute(self.eta) + 60, DAY_MINUTES)

    @property
    def service(self) -> int:
        if self.service_minutes is not None:
            return ceil_slot(self.service_minutes)
        if self.direction == "outbound":
            return 90 if self.vehicle == "container" else 60
        if self.workload.pallets is not None:
            return ceil_slot(max(45, min(240, 30 + 8 * self.workload.pallets)))
        if self.workload.cartons is not None:
            return ceil_slot(max(45, min(240, 30 + self.workload.cartons // 2)))
        return 240 if self.vehicle == "container" else 90

    @property
    def preparation(self) -> int:
        if self.direction == "inbound":
            return 0
        if self.prep_minutes is not None:
            return ceil_slot(self.prep_minutes)
        return 45


class Dock(Input):
    id: Identifier
    vehicles: list[Vehicle] = Field(default_factory=lambda: ["container", "truck"], min_length=1, max_length=2)


class Block(Input):
    resource_type: Literal["dock", "crew"]
    resource_id: Identifier
    start: Clock
    end: Clock

    @model_validator(mode="after")
    def check_times(self):
        if minute(self.start) >= minute(self.end):
            raise ValueError("An unavailable period must end after it starts")
        return self


class LockedAssignment(Input):
    booking_id: Identifier
    dock: Identifier
    crew: Identifier
    start: Clock
    end: Clock
    crew_start: Clock | None = None

    @model_validator(mode="after")
    def check_times(self):
        if minute(self.start) >= minute(self.end):
            raise ValueError("A locked assignment must end after it starts")
        if self.crew_start and minute(self.crew_start) > minute(self.start):
            raise ValueError("Crew preparation must start before dock service")
        return self


class Warehouse(Input):
    shift_start: Clock = "08:00"
    shift_end: Clock = "17:00"
    buffer_minutes: int = Field(default=30, ge=15, le=120, multiple_of=15)
    docks: list[Dock] = Field(default_factory=lambda: [Dock(id="D1"), Dock(id="D2", vehicles=["truck"])], max_length=8)
    crews: list[Identifier] = Field(default_factory=lambda: ["C1", "C2"], max_length=8)
    unavailable: list[Block] = Field(default_factory=list, max_length=64)
    arrivals: dict[Identifier, Clock] = Field(default_factory=dict, max_length=32)
    locked: list[LockedAssignment] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def check_resources(self):
        if minute(self.shift_end) <= minute(self.shift_start):
            raise ValueError("Shift end must be later than shift start")
        docks = {dock.id for dock in self.docks}
        crews = set(self.crews)
        if len(docks) != len(self.docks) or len(crews) != len(self.crews):
            raise ValueError("Resource identifiers must be unique within their type")
        if len({item.booking_id for item in self.locked}) != len(self.locked):
            raise ValueError("A booking can have only one locked assignment")
        for block in self.unavailable:
            resources = docks if block.resource_type == "dock" else crews
            if block.resource_id not in resources:
                raise ValueError(f"Unavailable resource {block.resource_id!r} is not configured")
        for item in self.locked:
            if item.dock not in docks or item.crew not in crews:
                raise ValueError("Locked assignments must reference configured resources")
            if minute(item.end) + self.buffer_minutes > DAY_MINUTES:
                raise ValueError("Locked assignments and their buffers must fit within one calendar day")
        return self
