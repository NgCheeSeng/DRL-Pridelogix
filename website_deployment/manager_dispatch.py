from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo

from pridelogix.domain import SLOT, ceil_slot, minute
from pridelogix.manager import vehicle_type
from pridelogix.resources import free_docks, free_workers
from pridelogix.scheduler import overlaps


LOCAL_TZ = ZoneInfo("Asia/Kuala_Lumpur")
POLICY = "deterministic-v1"
DAY_END = 24 * 60 * 60


def at(day, seconds):
    return datetime.combine(date.fromisoformat(day), time(), LOCAL_TZ) + timedelta(seconds=seconds)


def seconds(value):
    return minute(value) * 60


def since_midnight(value):
    local = value.astimezone(LOCAL_TZ)
    return (local - datetime.combine(local.date(), time(), LOCAL_TZ)).total_seconds()


@dataclass(frozen=True)
class Claim:
    booking_id: str
    kind: str
    dock_id: str
    worker_ids: tuple[str, ...]
    start: float
    end: float
    release: float

    def public(self, day):
        return {"booking_id": self.booking_id, "kind": self.kind, "dock_id": self.dock_id,
                "worker_ids": list(self.worker_ids), "crew_size": len(self.worker_ids),
                "starts_at": at(day, self.start).isoformat(), "ends_at": at(day, self.end).isoformat(),
                "releases_at": at(day, self.release).isoformat()}


def estimate(booking, load, count):
    container = booking.vehicle == "container"
    reference = 4 if container else 3
    size = {"small": 0.85 if container else 0.8, "medium": 1, "large": 1.1 if container else 1.2}
    factors = {
        "size": size.get(load.get("size"), 1),
        "cargo": 1.25 if load.get("cargo") == "loose" else 1,
        "sku": 1.1 if load.get("sku_count", 1) >= 10 else 1,
        "handling": 1.15 if load.get("special_handling") else 1,
        "crew": round((reference / count) ** 0.65, 6),
    }
    unload = booking.service
    for factor in factors.values():
        unload *= factor
    setup = (15 if container else 10) if booking.direction == "inbound" else booking.preparation
    closeout = 15 if container else 10
    unloading = ceil(unload)
    return {"setup_minutes": setup, "unloading_minutes": unloading, "closeout_minutes": closeout,
            "service_minutes": ceil_slot(setup + unloading + closeout), "factors": factors,
            "base_unloading_minutes": booking.service}


def crew_counts(booking, *, inbound_headcount=None):
    minimum, ordinary_maximum = (3, 6) if booking.vehicle == "container" else (2, 4)
    maximum = inbound_headcount if booking.direction == "inbound" and inbound_headcount is not None else ordinary_maximum
    return range(minimum, maximum + 1)


def fits(roster, booking, candidate, blockers, *, check_crew=True):
    if not roster or not (roster["start"] <= candidate.start < candidate.end <= candidate.release <= roster["end"]):
        return False
    workers = set(candidate.worker_ids)
    if len(workers) != len(candidate.worker_ids) or not workers <= set(roster["worker_ids"]):
        return False
    sizes = crew_counts(booking, inbound_headcount=len(roster["worker_ids"]))
    if (check_crew and len(workers) not in sizes) or not workers <= set(qualified_workers(roster, booking)):
        return False
    position = next((dock for dock in roster["docks"] if dock["id"] == candidate.dock_id), None)
    if position is None or vehicle_type(booking.vehicle) not in position["vehicle_types"]:
        return False
    if overlaps(candidate.start, candidate.release, roster["dock_unavailable"].get(candidate.dock_id, [])):
        return False
    if any(overlaps(candidate.start, candidate.release, roster["unavailable"].get(worker, [])) for worker in workers):
        return False
    for other in blockers:
        if (candidate.dock_id == other.dock_id or workers.intersection(other.worker_ids)) and overlaps(
            candidate.start, candidate.release, [(other.start, other.release)]
        ):
            return False
    return True


def qualified_workers(roster, booking):
    vehicle = vehicle_type(booking.vehicle)
    qualifications = roster.get("qualifications", {})
    return [worker for worker in roster["worker_ids"]
            if vehicle in qualifications.get(worker, ("container", "lorry"))]


def available_workers(roster, booking, start, release, blockers):
    return free_workers(qualified_workers(roster, booking), roster["unavailable"], start, release,
                        ((other.worker_ids, other.start, other.release) for other in blockers))


def fastest_placement(options):
    return min(options, key=lambda item: (item[0].release, item[1]["unloading_minutes"], -len(item[0].worker_ids)))


def select_dispatch(options, deadline, *, expedite=False):
    """Choose a crew after the first feasible vehicle has been identified."""
    if expedite:
        return fastest_placement(options), "fastest_single_booking"
    within_window = [option for option in options if option[0].end <= deadline]
    if within_window:
        return min(within_window, key=lambda item: (len(item[0].worker_ids), item[0].release)), "smallest_crew_within_window"
    return min(options, key=lambda item: (item[0].release, len(item[0].worker_ids))), "earliest_estimated_release"


def dispatch_blocker(roster, booking, load, clock, blockers, *, protected, expedite):
    """Explain the first waiting vehicle's blocking constraint at this decision."""
    bays = {bay["id"] for bay in roster["docks"] if vehicle_type(booking.vehicle) in bay["vehicle_types"]}
    if not bays:
        return "no_compatible_bay"
    if protected:
        bays = {protected.dock_id}
    occupied = [claim for claim in blockers if claim.start <= clock < claim.release]
    open_bays = bays - {claim.dock_id for claim in occupied}
    if not open_bays:
        return "protected_appointment_conflict" if any(
            claim.kind == "protection" and claim.dock_id in bays for claim in occupied
        ) else "bay_busy"
    if not free_docks(open_bays, roster["dock_unavailable"], clock, clock + 1, ()):
        return "bay_unavailable"
    minimum = len(protected.worker_ids) if protected else crew_counts(booking).start
    workers = protected.worker_ids if protected else qualified_workers(roster, booking)
    free_now = {worker for worker in workers if not overlaps(clock, clock + 1, roster["unavailable"].get(worker, ()))}
    if len(workers) >= minimum > len(free_now):
        return "crew_break"
    committed = {worker for claim in occupied for worker in claim.worker_ids}
    if len(free_now - committed) < minimum:
        return "protected_appointment_conflict" if any(
            claim.kind == "protection" and free_now.intersection(claim.worker_ids) for claim in occupied
        ) else "insufficient_crew"

    def can_place(test_roster, claims):
        if not protected:
            return next(placements(test_roster, booking, load, clock, claims, kind="service", expedite=expedite), None)
        end = clock + 60 * estimate(booking, load, minimum)["service_minutes"]
        return fits(test_roster, booking, replace(protected, start=clock, end=end,
                    release=end + 60 * roster["buffer_minutes"]), claims)

    without_protection = [claim for claim in blockers if claim.kind != "protection"]
    if len(without_protection) < len(blockers) and can_place(roster, without_protection):
        return "protected_appointment_conflict"
    if can_place({**roster, "unavailable": {}}, blockers):
        return "crew_break"
    return "service_interval_unavailable"


def placements(roster, booking, load, start, blockers, *, kind, expedite=False):
    if not roster:
        return
    size_limit = len(roster["worker_ids"]) if expedite else None
    for count in crew_counts(booking, inbound_headcount=size_limit):
        duration = estimate(booking, load, count)
        end = start + 60 * duration["service_minutes"]
        release = end + 60 * roster["buffer_minutes"]
        if release > roster["end"]:
            continue
        available = available_workers(roster, booking, start, release, blockers)
        if len(available) < count:
            continue
        workers = available[:count]
        compatible = [dock["id"] for dock in sorted(roster["docks"], key=lambda item: (len(item["vehicle_types"]), item["id"]))
                      if vehicle_type(booking.vehicle) in dock["vehicle_types"]]
        docks = free_docks(compatible, roster["dock_unavailable"], start, release,
                           ((other.dock_id, other.start, other.release) for other in blockers))
        for dock in docks:
            candidate = Claim(booking.id, kind, dock, workers, start, end, release)
            if fits(roster, booking, candidate, blockers):
                yield candidate, duration


def appointment_start(roster, booking, earliest):
    earliest = max(roster["start"], seconds(booking.eta) - 60 * booking.preparation, earliest)
    step = SLOT * 60
    return ceil(earliest / step) * step


def appointment(roster, booking, load, earliest, blockers, *, expedite=False, prefer_release=False):
    first = appointment_start(roster, booking, earliest)
    tick = SLOT * 60
    for start in range(first, roster["end"], tick):
        options = list(placements(roster, booking, load, start, blockers, kind="appointment", expedite=expedite))
        if options:
            if expedite or prefer_release:
                return fastest_placement(options)[0]
            before_window = [item for item in options if item[0].end <= booking.deadline * 60]
            selected, _ = min(before_window or options,
                              key=lambda item: (len(item[0].worker_ids), item[0].release) if before_window
                              else (item[0].release, len(item[0].worker_ids)))
            return selected
    return None


def clock_text(seconds):
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours:02d}:{minutes:02d}"


def capacity_explanation(roster, booking, load, earliest, blockers):
    team = crew_counts(booking)
    headcount = len(qualified_workers(roster, booking))
    if headcount < team.start:
        if headcount < len(roster["worker_ids"]):
            return f"This vehicle needs at least {team.start} qualified workers. Only {headcount} qualify."
        return f"This vehicle needs at least {team.start} workers. Only {headcount} are rostered."
    compatible = [dock["id"] for dock in roster["docks"] if vehicle_type(booking.vehicle) in dock["vehicle_types"]]
    if not compatible:
        return "This shift has no dock compatible with the requested vehicle."
    first = appointment_start(roster, booking, earliest)
    close = roster["end"]
    if first >= close:
        return f"The earliest start is at or after the {clock_text(close)} shift close."
    crew = min(headcount, team.stop - 1)
    minimum_service = estimate(booking, load, crew)["service_minutes"]
    buffer = roster["buffer_minutes"]
    required = minimum_service + buffer

    # Measure the best uninterrupted compatible-dock window after the actual admission cutoff.
    step = SLOT * 60
    best = (0, first, compatible[0])
    for dock in compatible:
        intervals = [*roster["dock_unavailable"].get(dock, ()),
                     *((claim.start, claim.release) for claim in blockers if claim.dock_id == dock)]
        start = first
        for left, right in sorted(intervals):
            if left >= close:
                break
            if right <= start:
                continue
            if left - start > best[0]:
                best = left - start, start, dock
            start = max(start, ceil(right / step) * step)
        if close - start > best[0]:
            best = close - start, start, dock

    demand = f"This request needs at least {required} minutes with {crew} workers ({minimum_service} service + {buffer} buffer)."
    if best[0] < required * 60:
        duration, start, dock = best
        if not duration:
            return f"{demand} No compatible dock time remains after {clock_text(first)}."
        return (f"{demand} The longest remaining dock window is {int(duration // 60)} minutes at "
                f"Dock {dock}, {clock_text(start)}–{clock_text(start + duration)}.")
    return (f"{demand} No compatible dock and eligible crew are free together for the full interval. "
            "Check worker availability, breaks and existing crew reservations.")


def live_blockers(claims, active, roster, *, current=False, now=0):
    result = []
    for claim in claims:
        if claim.kind != "service":
            if claim.booking_id not in active:
                result.append(claim)
        else:
            is_active = claim.booking_id in active
            if is_active and (current or now >= claim.release):
                claim = replace(claim, release=max(claim.release, roster["end"], now + 1))
            result.append(claim)
    return result
