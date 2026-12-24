# 4 · Two staffing decisions

Each 2026 operating day has two integer actions. A single policy sees the phase, legal limit, calendar, backlog, visible progress, deadline buckets, waiting lorries, parking, known bookings and changes. The optional monthly block includes expected arrivals, workload, busyness, observed work and remaining days. Scaling uses fixed physical units. The full feature order and mask are in the run protocol.

| Phase | Choice | Limit |
|---|---|---|
| Previous operating close | Commit regular workers | Published daily availability |
| 08:00 revision | Call additional reserves | Smaller of offered reserves and capacity left after attendance |

The research network supports ten workers. A disruption removes up to three committed workers. Reserves from zero through four have probabilities 20%, 35%, 30%, 10%, 5%. Attendance cannot be dismissed. No weekly cap applies. Outside legal masks the checker falls back to zero and flags a violation. Real rollouts reject any such choice.

A weekday with six commitments, two absences and two reserves costs 60 physical hours and 65 weighted hours. Absences cost zero. Reserves cost 1.25 times regular time. Count every lorry minute from gate through unloading, including nights. At 65 driver minutes the primary cost is 65 + 6 × 65 = 455. Sensitivity uses 3 and 12 on the same actions.

B counts unique containers finishing after 48 elapsed hours. C is cumulative primary cost. Each reward is the negative change in `B + C/(C+K)` with discount one. K is the median training-world fixed-four cost, floored at one. This keeps any one additional breach more expensive than all other savings within a trajectory. Validation ranks violations, breaches, raw cost, physical hours and finally optimiser seed.

December warm-up keeps the same initial yard, work and charged breaches across policies. The scoring year runs continuously. At cutoff, retain pending bookings and finish all arrived work with a paid fixed-four recovery rule. Report recovery separately. [Inspect training and validation](../notebooks/04_drl_training.ipynb).
