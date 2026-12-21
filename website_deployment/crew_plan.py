"""Versioned, advisory inbound crew plans. Actual assignments live in manager_claims."""
import json
from dataclasses import dataclass
from datetime import datetime

from pridelogix.domain import Booking, SLOT

from .database import digest, encode
from .manager_dispatch import (
    DAY_END, Claim, appointment, appointment_start, at, capacity_explanation, estimate, fits, live_blockers,
    placements, seconds, since_midnight,
)


POLICY = "optimized-manpower-v3"
PREVIOUS_POLICIES = {"fixed-manpower-v1", "fixed-manpower-v2"}
TRIGGERS = {
    "roster": "staffing_change", "decision": "booking_confirmation",
    "reservation": "protection_change", "legacy_booking": "booking_confirmation", "eta": "reported_eta_change",
    "legacy_warehouse": "reported_eta_change",
}


@dataclass(frozen=True)
class InboundSlot:
    booking: Booking
    load: dict
    earliest: float


def decode_claim(row):
    return Claim(row["booking_id"], row["kind"], row["dock_id"], tuple(row["worker_ids"]),
                 *(since_midnight(datetime.fromisoformat(row[key]))
                   for key in ("starts_at", "ends_at", "releases_at")))


def allocate_shift(roster, slots, occupied, earliest, *, expedite_single, optimize=True, placement=appointment):
    def proposal(*, prefer_release=False, expedite=False):
        busy = list(occupied)
        result = {}
        for slot in slots:
            booking = slot.booking
            claim = placement(roster, booking, slot.load, max(slot.earliest, earliest), busy,
                              expedite=expedite, prefer_release=prefer_release)
            if claim:
                busy.append(claim)
                result[booking.id] = claim
        return result

    if expedite_single:
        return proposal(expedite=True)
    initial = proposal()
    if not optimize or not slots:
        return initial

    def cost(plan):
        urgent_misses = 0
        elapsed = labor = 0
        for slot in slots:
            claim = plan.get(slot.booking.id)
            if claim:
                elapsed += claim.end - slot.earliest
                labor += (claim.release - claim.start) * len(claim.worker_ids)
            else:
                urgent_misses += slot.booking.urgent
        return urgent_misses, len(slots) - len(plan), elapsed, labor

    # The usual staffing rule is always a candidate. The other passes try faster release
    # with ordinary crews, then with the full eligible roster. Hard commitments are shared.
    return min((initial, proposal(prefer_release=True), proposal(expedite=True)), key=cost)


def plan_rows(day, roster, slots, commitments, unresolved, earliest, previous=(), changed_booking=None,
              *, optimize=True):
    locked = {claim.booking_id: claim for claim in commitments}
    occupied = list(commitments)
    proposals = {row["booking_id"]: decode_claim(row["placement"])
                 for row in previous if row["status"] == "proposed" and row["booking_id"] != changed_booking}
    ordered = sorted(slots, key=lambda slot: (not slot.booking.urgent, slot.earliest, slot.booking.id))
    unstarted = [key for key in (slot.booking.id for slot in ordered)
                 if key not in locked or locked[key].kind != "service"]
    expedite = len(unstarted) == 1
    retained = {}
    for slot in ordered if not expedite else ():
        key = slot.booking.id
        old = proposals.get(key)
        if old and key not in locked and key not in unresolved and old.start >= max(earliest, slot.earliest):
            if fits(roster, slot.booking, old, occupied):
                retained[key] = old
                occupied.append(old)
    flexible = [slot for slot in ordered
                if slot.booking.id not in locked and slot.booking.id not in unresolved
                and slot.booking.id not in retained]
    planned = allocate_shift(roster, flexible, occupied, earliest, expedite_single=expedite,
                             optimize=optimize) if roster else {}
    result = []
    for slot in ordered:
        key = slot.booking.id
        claim = locked.get(key) if key not in unresolved else None
        if claim:
            reason = "manager_assignment" if claim.kind == "service" else "protected_appointment"
        elif not roster:
            reason = "roster_required"
        elif key in unresolved:
            reason = "unmapped_protected_crew"
        elif key in retained:
            reason, claim = "feasible", retained[key]
        else:
            claim = planned.get(key)
            reason = "no_crew_and_dock_window"
            if claim:
                reason = "fastest_single_booking" if expedite else "feasible"
        result.append({
            "booking_id": key,
            "status": ("assigned" if claim.kind == "service" else "protected" if claim.kind == "protection"
                       else "proposed") if claim else "unplaced",
            "reason_code": reason,
            "placement": {
                **claim.public(day),
                "estimated_duration": estimate(slot.booking, slot.load, len(claim.worker_ids)),
            } if claim and claim.worker_ids else None,
        })
    return sorted(result, key=lambda row: row["booking_id"])


def recorded_plans(connection, day):
    records = connection.execute(
        "SELECT payload FROM manager_crew_plans WHERE day=? ORDER BY revision", (day,)
    )
    return [json.loads(payload) for (payload,) in records]


def plan_input(connection, day, data, observed_at):
    bookings = [Booking.model_validate(entry) for entry in data.get("bookings", [])]
    outbound = {booking.id for booking in bookings if booking.direction == "outbound"}
    declared = data.get("reported_arrivals", {})
    roster = data.get("roster")
    event_rows = connection.execute(
        """SELECT e.booking_id,e.event,e.occurred_at,e.written_at FROM manager_events e
           JOIN bookings b ON b.id=e.booking_id WHERE b.day=? ORDER BY e.id""", (day,)
    )
    actual = {}
    last = {}
    for key, event, occurred, written in event_rows:
        if datetime.fromisoformat(written) <= observed_at:
            last[key] = event
            if event == "arrival":
                actual[key] = since_midnight(datetime.fromisoformat(occurred))
    intake = {key: json.loads(payload).get("load", {}) for key, payload in connection.execute(
        """SELECT r.booking_id,r.payload FROM manager_requests r JOIN bookings b ON b.id=r.booking_id
           WHERE b.day=?""", (day,)
    )}
    slots = [InboundSlot(booking, intake.get(booking.id, {}),
                         actual.get(booking.id, seconds(declared.get(booking.id, booking.eta))))
             for booking in bookings if booking.direction == "inbound"]
    claims = [decode_claim(row) for row in data.get("commitments", [])
              if row["kind"] != "appointment" or row["booking_id"] in outbound]
    # Legacy outbound and unresolved named protections keep their existing dock footprint.
    unresolved = [row for row in data.get("legacy_assignments", ()) if row.get("locked")]
    hard = {claim.booking_id for claim in claims}
    for row in data.get("legacy_assignments", ()):
        if row["booking_id"] not in hard and (row.get("locked") or row["booking_id"] in outbound):
            workers = tuple(roster["legacy_crews"].get(row["crew"], roster["worker_ids"])) if roster else ()
            claims.append(Claim(row["booking_id"], "legacy", row["dock"], workers,
                                row["crew_start"] * 60, row["end"] * 60, row["buffer_until"] * 60))
    names = {row["booking_id"] for row in unresolved}
    # Unmapped reservations are blockers for other bookings, but cannot assert a concrete crew for themselves.
    if roster:
        current = since_midnight(observed_at) if observed_at.date().isoformat() == day else DAY_END
        active = {key for key, event in last.items() if event in {"assign", "start"}}
        claims = live_blockers(claims, active, roster, now=current)
    return roster, slots, claims, names


def operating_clock(day, observed_at):
    today = observed_at.date().isoformat()
    return since_midnight(observed_at) if today == day else (0 if day > today else DAY_END)


def revision_rows(connection, day, data, observed_at, previous=(), changed_booking=None):
    roster, slots, commitments, unresolved = plan_input(connection, day, data, observed_at)
    return plan_rows(day, roster, slots, commitments, unresolved, operating_clock(day, observed_at),
                     previous, changed_booking)


def before_opening_preview(connection, day, roster, now, revision):
    if not roster or now >= at(day, roster["start"]):
        return None
    saved = connection.execute(
        "SELECT payload FROM manager_inputs WHERE day=? ORDER BY revision DESC LIMIT 1", (day,)
    ).fetchone()
    if not saved:
        return None
    rows = revision_rows(connection, day, json.loads(saved[0]), now)
    return {"opening": None, "latest": {"rows": rows, "policy": POLICY, "revision": revision},
            "revisions": [], "preview": True}


def reschedule_preview(connection, day, booking, details, roster, site, now):
    clock = operating_clock(day, now)
    history = recorded_plans(connection, day)
    latest = history[-1] if history else None
    response = {"options": [], "commit_supported": False, "policy_source": POLICY}
    if not roster:
        return {**response, "message": "Save a roster to review feasible alternatives."}
    saved = connection.execute(
        "SELECT payload FROM manager_inputs WHERE day=? ORDER BY revision DESC LIMIT 1", (day,)
    ).fetchone()
    _, slots, hard, unresolved = plan_input(connection, day, json.loads(saved[0]) if saved else {}, now)
    if latest is None and now < at(day, roster["start"]):
        latest = {"rows": plan_rows(day, roster, slots, hard, unresolved, clock)}
    row = next((item for item in latest["rows"] if item["booking_id"] == booking.id), None) if latest else None
    if booking.id in unresolved or any(claim.booking_id == booking.id for claim in hard):
        return {**response, "message": "This booking has a protected appointment or an approved assignment. Its commitment stays in place."}
    others = [*hard]
    if latest:
        others.extend(decode_claim(peer["placement"]) for peer in latest["rows"]
                      if peer["booking_id"] != booking.id and peer["status"] == "proposed")
    slot = next((slot for slot in slots if slot.booking.id == booking.id), None)
    earliest = max(clock, slot.earliest if slot else seconds(site.arrivals.get(booking.id, booking.eta)))
    current = decode_claim(row["placement"]) if row and row["placement"] else None
    load = details.get("load", {})
    for start in range(appointment_start(roster, booking, earliest), roster["end"], SLOT * 60):
        for claim, duration in placements(roster, booking, load, start, others, kind="appointment",
                                          expedite=len(slots) == 1):
            if current and (claim.start, claim.dock_id, claim.worker_ids) == (current.start, current.dock_id, current.worker_ids):
                continue
            response["options"].append({
                **claim.public(day), "estimated_duration": duration,
                "start_delta_minutes": round((claim.start - current.start) / 60) if current else None,
                "affected_booking_ids": [],
            })
            if len(response["options"]) == 3:
                break
        if len(response["options"]) == 3:
            break
    if not response["options"]:
        message = capacity_explanation(roster, booking, load, earliest, others)
        if current and fits(roster, booking, current, others):
            message = "The current proposal is feasible. No other option preserves the rest of this shift."
        return {**response, "message": message}
    return {**response, "message": "These options keep the service date and other bookings in place. Booking move approval is unavailable in this simulation."}


def sync_crew_plan(connection, day, now, operation=None, payload=None):
    cached = connection.execute(
        "SELECT payload FROM manager_crew_plans WHERE day=? ORDER BY revision DESC LIMIT 1", (day,)
    ).fetchone()
    previous = json.loads(cached[0]) if cached else None
    upgrade = (previous and previous["policy"] in PREVIOUS_POLICIES
               and now.date().isoformat() == day)
    if previous and operation is None and not upgrade:
        return
    history = [(revision, datetime.fromisoformat(written), json.loads(data))
               for revision, written, data in connection.execute(
                   "SELECT revision,observed_at,payload FROM manager_inputs WHERE day=? ORDER BY revision", (day,)
               )]
    if not history:
        return
    if previous is None:
        opening = connection.execute("SELECT payload FROM manager_openings WHERE day=?", (day,)).fetchone()
        old = json.loads(opening[0]) if opening else None
        default = at(day, 8 * 3600)
        cutoff = datetime.fromisoformat(old["cutoff_at"]) if old else default
        if not old:
            for _, written, data in history:
                if written <= cutoff and data.get("roster"):
                    cutoff = max(written, at(day, data["roster"]["start"]))
        if now < cutoff:
            return
        source, _, data = next((item for item in reversed(history) if item[1] <= cutoff), (0, None, {}))
        rows = revision_rows(connection, day, data, cutoff)
        identity = digest({"day": day, "cutoff": cutoff.isoformat(), "source": source, "rows": rows, "policy": POLICY})
        base = {"id": identity, "revision": 0, "previous_revision": None, "policy": POLICY,
                "cutoff_at": cutoff.isoformat(), "captured_at": now.isoformat(), "source_revision": source,
                "trigger": {"code": "shift_opening"}, "rows": rows, "changes": [],
                "coverage": "recorded_inputs" if data.get("roster") else "roster_missing_at_cutoff"}
        insert_plan(connection, day, base)
        previous = base

    trigger = TRIGGERS.get(operation)
    if operation == "event":
        kind = (payload or {}).get("input", {}).get("event")
        trigger = {"arrival": "gate_arrival", "assign": "crew_approved", "start": "unloading_started",
                   "complete": "closeout_recorded"}.get(kind)
    if upgrade:
        trigger = "crew_sizing_policy_update"
    if not trigger and history[-1][0] > previous["source_revision"] and operation is None:
        trigger = "observations_after_cutoff"
    source, _, data = history[-1]
    if not trigger or (not upgrade and previous["source_revision"] >= source):
        return
    observed_at = now if upgrade else history[-1][1]
    context = payload or {}
    event = context.get("input", {})
    scope = context.get("scope_id") if operation in {"eta", "event", "reservation"} else None
    rows = revision_rows(connection, day, data, observed_at, previous["rows"], scope)
    prior = {row["booking_id"]: row for row in previous["rows"]}
    changes = [{"booking_id": row["booking_id"], "from": prior.get(row["booking_id"]), "to": row,
                "reason_code": trigger} for row in rows if prior.get(row["booking_id"]) != row]
    if changes or upgrade:
        origin = {"code": trigger, "observed_at": event.get("occurred_at", observed_at.isoformat()),
                  "recorded_at": observed_at.isoformat(), "source": "manager" if context.get("scope_id") else "calendar"}
        if scope:
            origin["booking_id"] = scope
        if operation == "eta":
            origin["note"] = event.get("reason")
        insert_plan(connection, day, {**previous, "policy": POLICY if upgrade else previous["policy"],
                    "revision": previous["revision"] + 1,
                    "previous_revision": previous["revision"], "source_revision": source,
                     "captured_at": now.isoformat(), "trigger": origin,
                    "rows": rows, "changes": changes})


def insert_plan(connection, day, plan):
    connection.execute(
        "INSERT INTO manager_crew_plans(day,revision,previous_revision,payload) VALUES (?,?,?,?)",
        (day, plan["revision"], plan["previous_revision"], encode(plan)),
    )
