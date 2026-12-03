# Offline inbound scheduling study

**Reduce inbound vehicle waiting while maintaining service coverage.** Verify the operating simulator first, then compare dispatch and booking decisions with A* and feasible random choices. Use the [stage index](plans/README.md) for acceptance evidence.

## Simulator

The simulator covers containers and lorries over January 2026 through December 2028. It uses a chronological event clock, Malaysia time, shared workers, and compatible docks. All booking, staffing, workload, and manager events are synthetic.

| Setting | Values |
| --- | --- |
| Operating hours | Mon–Fri 08:00–18:00, Sat 08:00–16:00, Sunday closed |
| Booking arrivals | Mean requests per wave of 2.4, 1.5, 1.2, and 0.9 at 08:00, 09:45, 12:00, and 14:00. Urgent requests can arrive between waves. |
| Demand variation | 12% annual growth, 1.25× in Nov–Dec, 6% peak-start probability, 65% peak persistence, and 2.4× demand during a peak |
| Urgency and arrival updates | 9% urgent normally and 22% during peaks. ETA delays are drawn on 30% of confirmations, with amendments of 15–90 minutes. |
| Staffing and docks | Six to ten workers per operating day, revealed at opening. Use six when a future roster is unpublished. Allocate 3–6 workers to a container or 2–4 to a lorry. Start with one mixed-use dock and one lorry-only dock. |
| Shortages and holding | On 6% of days one worker is scheduled off from 10:00 to 14:00. If all workers are assigned when the shortage starts, the first idle worker is released and the delay is logged. Hold at most four containers on site. Additional containers wait outside. |
| Calendar updates | Opening and closing refresh the schedule. Accepted current-week bookings are published immediately. Later-week bookings update a draft and audit log. Monday opening brings the draft forward. |

### Dock occupancy and priority

A 40 ft palletised container with four workers has triangular unloading times of **180 / 210 / 240 minutes**. A medium palletised lorry with three workers uses **45 / 60 / 90 minutes**. Container size multipliers are 0.85, 1.00, and 1.10 for 20 ft, 40 ft, and high-cube. Lorry size multipliers are 0.80, 1.00, and 1.20. Loose cargo adds 25%, mixed or at least ten SKUs adds 10%, and special handling adds 15%. Worker allocation scales unloading by `(reference workers / assigned workers)^0.65`. Add setup and closeout of 15 minutes each for containers or 10 minutes each for lorries. Round to 15-minute slots and reserve a separate 30-minute buffer.

Candidates show P10, P50, and P90 occupancies. P90 is used for booking and dispatch feasibility. The simulator samples the actual workload by booking ID and keeps future service completion times out of the policy observation.

The priority score sums **40 urgent points**, **one point for every five minutes of vehicle waiting up to 30**, **up to 20 points as the latest preferred start approaches**, and **five points per operating day carried forward up to 10**. The preference bands are 08:00–12:00 and 12:00–close. Job ranking narrows the feasible shortlist. The policy chooses an assignment from that shortlist.

### Booking decisions

The joint study offers the requested date, the earliest feasible alternate within two operating days, an exception review, or waitlist. The nominal cap is three containers and five lorries per date. A seeded simulated manager approves 70%, declines 20%, and times out 10% of reviewed proposals. Approved requests require a fresh capacity check. Above-default admission is limited to one combined exception per day. Changes to confirmed commitments are reviewed before rebooking. Waitlisted requests are reconsidered at the next relevant opening, with future requests waiting until their requested date.

## Policy interface

| Element | Shared contract |
| --- | --- |
| State | Calendar and clock, visible requests and load profiles, reported and observed arrivals, yard, outside queue, workers, docks, priority, approval state, active reservations, and booking outcomes |
| Observation | Version 3, 189 values. The 18 global fields include the decision phase, queue and resource counts, roster size and certainty, and closing time. Each of nine candidate slots has 19 fields including validity, action type, vehicle and cargo details, ETA, priority, proposed time and team, and the duration range. |
| Action | Discrete slots 0–8. Dispatch uses 0–7 for feasible assignments and 8 to hold. Booking uses 0–3 for the four recommendations. Invalid selections fall back safely and incur a 72-point learning penalty. |
| Reward | Negative simulated cost divided by 60. Cost is one per vehicle-minute waiting, 15 for missing the preferred period, and 540 for an unserved request or 1,080 when urgent. |

Both learners use the 64 × 64 CPU network, Adam learning rate 0.0005, and gamma 0.99. PPO uses 256-step rollouts, 64-item batches, five epochs, clip range 0.2, GAE 0.95, and entropy coefficient 0.01. DQN uses 40,000 replay entries, 64-item batches, starts updates after 1,024 decisions, trains every four decisions, and updates the target every 768 decisions. Its epsilon decreases from 1.00 to 0.06 over 40% of training.

## Reproduce and inspect

Run the commands from the [repository README](../README.md). Training runs dispatch-only then joint, at five seeds per algorithm. The budget starts at 100,352 decisions per run and extends in bounded increments if needed to complete two full streams. Evaluation nominates checkpoints on three validation streams. Five matched held-out streams compare the selected checkpoints with A* and feasible random. Use P90 arrival-to-start waiting with overall and urgent completion as promotion gates.

The simulator writes a three-year summary and monthly totals, plus excerpts from the Malaysia-time calendar audit and dispatch trace. The selected joint PPO and DQN archives are accompanied by versioned JSON manifests and SHA-256 checksums. Full training-run weights live under `results/training/inbound/`. The final copies under `models/inbound/` are for future offline or shadow testing. They stay outside the calendar image and configuration.
