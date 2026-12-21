"""Shared public four-worker estimates and manager limits. No learning dependencies."""
from functools import lru_cache

DURATIONS = {
    ("20ft", "loose"): (150, 225, 300),
    ("40ft", "loose"): (270, 390, 510),
    ("40ft_high_cube", "loose"): (300, 435, 570),
    ("truck_lorry", "palletised"): (45, 60, 90),
    ("truck_lorry", "loose"): (75, 105, 150),
    **{(size, "palletised"): (60, 105, 150) for size in ("20ft", "40ft", "40ft_high_cube")},
}


def distribution_for(size, cargo):
    return DURATIONS.get((size, cargo), DURATIONS["40ft", "loose"])


def partition_full_cycle(minutes, vehicle):
    fixed = min(15 if vehicle == "container" else 10, minutes * .15)
    work = minutes - fixed
    return fixed, work * .72, work * .14, work * .14


@lru_cache
def estimate(size, cargo):
    total = distribution_for(size, cargo)[1]
    fixed = partition_full_cycle(total, "lorry" if size == "truck_lorry" else "container")[0]
    return fixed, total - fixed


def legal_limit(cap, attending=None, offered=0):
    return cap if attending is None else min(offered, cap - attending)


def target_crew(cap, minutes, fixed, work, alpha=.65):
    if fixed + work <= 0:
        return 0
    return next((n for n in range(1, cap + 1)
                 if fixed + work * (4 / n) ** alpha <= minutes * .90), cap)
