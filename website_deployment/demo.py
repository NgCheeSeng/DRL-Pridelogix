from datetime import date, timedelta

from pridelogix.demo_demand import QUIET_BAY_ARRIVALS
from pridelogix.domain import Booking, Warehouse


def demo_week(start: date):
    for offset in range(5):
        day = start + timedelta(days=offset)
        sample = [
            ("Merdeka Homeware", "inbound", "container", "08:30", "09:30", 105, None),
            ("Straits Retail", "outbound", "truck", "09:30", "10:30", 60, 45),
            ("Tanjung Supply", "inbound", "container", "11:15", "12:45", 120, None),
            ("Bayside Stores", "outbound", "truck", "13:00", "14:00", 60, 30),
            ("Meridian Goods", "outbound", "truck", "14:30", "15:30", 75, 30),
        ]
        bookings = [Booking(id=f"DEMO-{day:%y%m%d}-{index + 1:02d}", day=day, customer=customer,
                            direction=direction, vehicle=vehicle, eta=eta, arrival_until=due,
                            service_minutes=duration, prep_minutes=prep)
                    for index, (customer, direction, vehicle, eta, due, duration, prep) in enumerate(sample)
                    if offset == 0 or index != (offset + 1) % len(sample)]
        site = Warehouse(arrivals={bookings[1].id: "11:00"}) if offset == 2 else Warehouse()
        yield day, bookings, site


def seed_bay_demo(send, start):
    """Seed four low-traffic days with a 90:10 container-to-lorry request mix."""
    prefix = "BAY-DEMO-LIGHT-"
    shift = {"start": "10:00", "end": "18:00"}
    docks = [{"id": "D1", "vehicle_types": ["container", "lorry"]}]
    breaks = {f"W{number:02d}": [{"start": "12:00", "end": "13:00"}] for number in range(1, 11)}
    qualifications = {f"W{number:02d}": ["lorry"] for number in range(7, 11)}
    dates = [start + timedelta(days=offset) for offset in range(len(QUIET_BAY_ARRIVALS))]
    states = [send("GET", f"/api/v1/days/{day}") for day in dates]
    if any(request["reference"].startswith("BAY-DEMO-") and not request["reference"].startswith(prefix)
           for state in states for request in state["requests"]):
        raise ValueError("This database contains the earlier bay demo. Seed the low-traffic demo on a new database.")

    created = 0
    for day, slots, state in zip(dates, QUIET_BAY_ARRIVALS, states, strict=True):
        path = f"/api/v1/days/{day}"
        if state["roster"]["status"] != "configured":
            send("PUT", f"/api/v1/warehouses/{day}/roster",
                 {"headcount": 10, "generate_worker_ids": True, "shift": shift, "docks": docks,
                  "unavailable": breaks, "qualifications": qualifications, "expected_revision": state["revision"]},
                 f"bay-light-demo-{day}-roster")
            state = send("GET", path)
        roster = state["roster"]
        if (roster["shift"] != shift or roster["docks"] != docks or roster["headcount"] != 10
                or roster.get("qualifications") != qualifications
                or any(roster["unavailable"].get(worker) != [[12 * 3600, 13 * 3600]]
                       for worker in roster["worker_ids"])):
            raise ValueError(f"The roster on {day} differs from the bay demo. Use a separate demo database.")

        existing = {request["reference"]: request for request in state["requests"]}
        revision = state["revision"]
        for index, (arrival, vehicle) in enumerate(slots, 1):
            reference = f"{prefix}{day:%m%d}-{index:02d} {vehicle.title()}"
            cutoff = "12:00" if arrival < "12:00" else "18:00"
            request = existing.get(reference)
            key = f"bay-light-demo-{day}-{index}"
            if not request:
                load = (
                    {"pallets": 30, "size": "medium", "cargo": "loose"} if vehicle == "container"
                    else {"pallets": 1, "size": "small", "cargo": "palletised"}
                )
                request = send("POST", "/api/v1/requests",
                               {"requested_day": str(day), "reference": reference, "direction": "inbound",
                                "vehicle_type": vehicle, "eta": arrival, "arrival_until": cutoff,
                                "vehicle_format": "40ft" if vehicle == "container" else "truck_lorry",
                                "load": load, "expected_revision": revision}, key)
                created += 1
                revision = request["revision"]
            if request["status"] != "pending":
                continue
            request_url = f"/api/v1/requests/{request['request_id']}"
            availability = send("GET", f"{request_url}/availability?date={day}")
            fits_window = (
                availability["available"] and availability["appointment"]["starts_at"][11:16] < cutoff
            )
            decision = send("POST", f"{request_url}/decisions",
                            {"action": "confirm" if fits_window else "waitlist", "expected_revision": revision,
                             "reason": ("Synthetic single-bay booking" if fits_window else
                                        availability.get("message") or "Bay unavailable within the arrival window")},
                            f"{key}-decision")
            revision = decision["revision"]
    return created
