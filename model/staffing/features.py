"""Public observation schemas and fixed physical scales for hot-pluggable DRL staffing policies.

Supports both:
- `v4.two-phase.1` (43 features, direct legal mask `0..limit`)
- `pridelogix.staffing.two-phase.2` (45 features adding `min_bound` & `reserve_pool`, offset mask `low+0..limit`)
"""
import numpy as np

from .config import CONTRACT

CONTRACT_V1 = CONTRACT  # "v4.two-phase.1"
CONTRACT_V2 = "pridelogix.staffing.two-phase.2"

PUBLIC = (
    "phase cap limit hours weekday month committed disclosed attending absent offered "
    "today_containers today_lorries today_hours next_containers next_lorries next_hours "
    "delayed_containers delayed_lorries delayed_hours backlog_fixed backlog_work yard outside "
    "due24 due48 overdue oldest_lorry active setup_done work_done est_fixed est_work oldest_slack accrued"
).split()
FORECAST = (
    "monthly_containers monthly_lorries monthly_p50 monthly_p90 month_to_date remaining_days busy quiet"
).split()

# v4.two-phase.1 (43 features)
OBS_NAMES = PUBLIC + FORECAST
LIMIT = OBS_NAMES.index("limit")
SCALES = np.array(
    [1, 10, 10, 10, 5, 12, 10, 1, 10, 3, 4]
    + [3, 5, 15] * 3
    + [60, 600, 3, 3, 3, 3, 3, 1440, 1, 15, 400, 60, 600, 2880, 1]
    + [50, 50, 200, 200, 200, 30, 1, 1],
    dtype=np.float32,
)
assert len(SCALES) == len(OBS_NAMES)

# pridelogix.staffing.two-phase.2 (45 features)
OBS_NAMES_V2 = [*PUBLIC, "min_bound", "reserve_pool", *FORECAST]
SCALES_V2 = np.concatenate(
    [
        SCALES[: len(PUBLIC)],
        np.array([10.0, 10.0], dtype=np.float32),
        SCALES[len(PUBLIC) :],
    ]
).astype(np.float32)
assert len(SCALES_V2) == len(OBS_NAMES_V2)

SUPPORTED_CONTRACTS = {
    CONTRACT_V1: {
        "id": CONTRACT_V1,
        "features": OBS_NAMES,
        "scales": SCALES,
        "mask": "0..limit",
    },
    CONTRACT_V2: {
        "id": CONTRACT_V2,
        "features": OBS_NAMES_V2,
        "scales": SCALES_V2,
        "mask": "low+0..limit",
    },
}

__all__ = [
    "CONTRACT",
    "CONTRACT_V1",
    "CONTRACT_V2",
    "FORECAST",
    "LIMIT",
    "OBS_NAMES",
    "OBS_NAMES_V2",
    "PUBLIC",
    "SCALES",
    "SCALES_V2",
    "SUPPORTED_CONTRACTS",
]
