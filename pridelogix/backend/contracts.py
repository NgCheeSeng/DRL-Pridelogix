"""Validated customer and manager commands for inbound operations."""
from datetime import date
import re
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

VALID_FORMATS = {"container": {"20ft", "40ft", "40ft_high_cube"}, "lorry": {"truck_lorry"}}
EXPECTED_UNIT = {"loose": "cartons", "palletised": "pallets"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_MY_RE = re.compile(r"^\+60[0-9\-\s]{7,14}$")
VALID_SEGMENTS = ("retail", "manufacturing", "wholesale", "occasional", "general")


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerBookingRequest(Command):
    direction: Literal["inbound", "outbound"] = "inbound"
    requested_day: date
    vehicle_type: Literal["container", "lorry"]
    vehicle_format: Literal["20ft", "40ft", "40ft_high_cube", "truck_lorry"]
    cargo_type: Literal["palletised", "loose"]
    arrival_preference: Literal["not_sure", "morning", "afternoon"] = "not_sure"
    reference: str = Field(min_length=1, max_length=120)
    oms_declared: bool
    client_name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=1, max_length=32)
    email: str = Field(min_length=1, max_length=160)
    additional_emails: list[str] = Field(default_factory=list, max_length=5)
    haulier: str = Field("", max_length=120)
    lorry_plate: str = Field("", max_length=40)
    driver_name: str = Field("", max_length=120)
    sku_count: int | None = Field(None, ge=1, le=100000)
    mixed_load: Literal["yes", "no", "unknown"] = "unknown"
    special_handling: bool = False
    urgent: bool = False
    estimated_quantity: int | None = Field(None, ge=0)
    estimated_unit: Literal["cartons", "pallets"] | None = None
    notes: str = Field("", max_length=500)
    expected_revision: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def validate_inbound_rules(self):
        if self.direction != "inbound":
            raise ValueError("Only inbound unloading bookings are accepted")
        if not self.oms_declared:
            raise ValueError("Customer must declare that the inbound reference matches their OMS record")
        if not self.reference.strip():
            raise ValueError("Inbound order reference is required")
        if not self.client_name.strip():
            raise ValueError("Client (cargo owner) name is required")
        if self.vehicle_format not in VALID_FORMATS[self.vehicle_type]:
            raise ValueError(f"Vehicle format {self.vehicle_format!r} is incompatible with {self.vehicle_type!r}")
        exp_unit = EXPECTED_UNIT[self.cargo_type]
        if self.estimated_quantity is not None:
            if self.estimated_unit is None:
                self.estimated_unit = exp_unit
            elif self.estimated_unit != exp_unit:
                raise ValueError(f"{self.cargo_type} cargo requires unit {exp_unit!r}, got {self.estimated_unit!r}")
        elif self.estimated_unit is not None and self.estimated_unit != exp_unit:
            raise ValueError(f"{self.cargo_type} cargo cannot use unit {self.estimated_unit!r}")
        if not PHONE_MY_RE.fullmatch(self.phone.strip()) or not 9 <= sum(c.isdigit() for c in self.phone) <= 14:
            raise ValueError("Phone number must be a valid Malaysia +60 number")
        if not EMAIL_RE.fullmatch(self.email.strip()):
            raise ValueError("Confirmation email address is invalid")
        for addr in self.additional_emails:
            if not EMAIL_RE.match(addr.strip()):
                raise ValueError(f"Invalid additional recipient email: {addr!r}")
        return self


class WeeklyRosterEntry(Command):
    weekday: int = Field(ge=0, le=6)
    headcount: int = Field(ge=0, le=32)
    shift_start: str = "08:00"
    shift_end: str = "18:00"
    closed: bool = False


class WeeklyRosterUpdate(Command):
    days: list[WeeklyRosterEntry] = Field(min_length=1, max_length=7)


class NextWeekRosterUpdate(Command):
    """Set fixed headcount for an entire Mon-Sat week plus its weekly reserve pool."""
    mon_fri_headcount: int = Field(ge=0, le=32)
    saturday_headcount: int = Field(ge=0, le=32)
    reserve_pool: int = Field(0, ge=0, le=32)
    reason: str = Field("Weekly fixed roster", max_length=300)


class DateRosterOverride(Command):
    headcount: int = Field(ge=0, le=32)
    reason: str = Field("", max_length=300)
    expected_revision: int = Field(ge=0)


class DailyAttendanceUpdate(Command):
    """Accepts either simplified `workers_present` (single number) or explicit `regular_present`/`regular_absent`."""
    workers_present: int | None = Field(None, ge=0, le=32)
    regular_present: int | None = Field(None, ge=0, le=32)
    regular_absent: int | None = Field(None, ge=0, le=32)
    reserves_offered: int = Field(0, ge=0, le=32)
    reason: str = Field("", max_length=300)

    @model_validator(mode="after")
    def validate_counts(self):
        if self.workers_present is None and self.regular_present is None:
            raise ValueError("Supply workers_present (or regular_present)")
        return self


class StaffingOverrideCommand(Command):
    approved_workers: int = Field(ge=0, le=32)
    reason: str = Field(min_length=1, max_length=300)
    expected_revision: int = Field(ge=0)


class CompleteStageCommand(Command):
    expected_stage: Literal["unloading_finish", "stock_visible"]
    occurred_at: AwareDatetime | None = None
    actual_quantity: int | None = Field(None, ge=0)
    actual_unit: Literal["cartons", "pallets"] | None = None
    quantity_confirmed: bool = False
    expected_revision: int = Field(ge=0)


class RescheduleCommand(Command):
    new_day: date
    arrival_preference: Literal["morning", "afternoon"] = "morning"
    customer_agreed: bool
    reason: str = Field(min_length=1, max_length=300)
    expected_source_revision: int = Field(ge=0)
    expected_target_revision: int = Field(ge=0)

    @model_validator(mode="after")
    def require_agreement(self):
        if not self.customer_agreed:
            raise ValueError("Manager must confirm customer agreement before rescheduling")
        return self


class CustomerMatchDecision(Command):
    action: Literal["link_existing", "create_new", "mark_unresolved", "correct_link"]
    customer_id: str | None = None
    new_display_name: str | None = None
    segment: Literal["retail", "manufacturing", "wholesale", "occasional", "general"] = "general"
    approve_alias: bool = True
    reason: str = Field("", max_length=300)


class CustomerMatchGroupDecision(Command):
    normalized_name: str = Field(min_length=1, max_length=200)
    action: Literal["link_existing", "create_new", "mark_unresolved"]
    customer_id: str | None = None
    new_display_name: str | None = None
    segment: Literal["retail", "manufacturing", "wholesale", "occasional", "general"] = "general"
    approve_alias: bool = True
    reason: str = Field("", max_length=300)


class ClientProfileUpdate(Command):
    display_name: str | None = Field(None, min_length=1, max_length=200)
    segment: Literal["retail", "manufacturing", "wholesale", "occasional", "general"] | None = None
    group_name: str | None = Field(None, max_length=120)
    preferred_weekday: int | None = Field(None, ge=1, le=6)
    arrival_preference: Literal["morning", "afternoon", "not_sure"] | None = None
    typical_vehicle: Literal["container", "lorry"] | None = None
    typical_cargo: Literal["palletised", "loose"] | None = None
    lead_days: int | None = Field(None, ge=0, le=60)
    reason: str = Field("Manager profile update", max_length=300)


class ClientAliasCreate(Command):
    raw_name: str = Field(min_length=1, max_length=200)


class ClientMergeCommand(Command):
    target_customer_id: str = Field(min_length=1, max_length=64)
    source_customer_ids: list[str] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=1, max_length=300)


class ActivateModelCommand(Command):
    bundle_id: str = Field(min_length=1, max_length=120)
    selector: str | None = Field(None, max_length=120)


class RestoreBackupCommand(Command):
    filename: str = Field(min_length=1, max_length=255)
