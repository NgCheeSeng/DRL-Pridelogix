from datetime import date
from random import Random

from pridelogix.domain import Block, Booking, Warehouse


def clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def synthetic_day(seed: int, *, stress: bool = False) -> tuple[list[Booking], Warehouse]:
    rng = Random(seed)
    date_key = date(2026, 1, 5)
    arrivals = {}
    bookings = []
    for vehicle, size in (("container", rng.randint(2, 3)), ("truck", rng.randint(3, 5))):
        for index in range(size):
            identifier = f"{vehicle}-{index}"
            outbound = rng.random() < (0.18 if vehicle == "container" else 0.65)
            eta = rng.randrange(8 * 60 + 15, 14 * 60, 15)
            due = eta + rng.choice([30, 45, 60, 90])
            if vehicle == "container" and not outbound:
                duration = rng.choice([75, 180, 195, 210, 225, 240])
            else:
                duration = rng.choice([45, 60, 75, 90])
            bookings.append(Booking(id=identifier, day=date_key, direction="outbound" if outbound else "inbound",
                                    vehicle=vehicle, eta=clock(eta), arrival_until=clock(due), service_minutes=duration,
                                    prep_minutes=rng.choice([30, 45, 60]) if outbound else None))
            if rng.random() < (0.55 if stress else 0.18):
                arrivals[identifier] = clock(eta + rng.choice([30, 60, 90, 120] if stress else [15, 30, 60]))
    unavailable = [Block(resource_type="crew", resource_id="C2", start="10:00", end="13:30")] if stress else []
    return bookings, Warehouse(arrivals=arrivals, unavailable=unavailable)
