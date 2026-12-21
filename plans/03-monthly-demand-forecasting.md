# 3 · Two monthly questions

| Target | Date used | Decision |
|---|---|---|
| Requests | Original requested service day, including refusals and cancellations | Customer and booking capacity planning |
| Arrivals | Physical gate time, including delayed loads | Workforce context |

Ten January requests can mean six January arrivals, two February arrivals, one cancellation and one rejection. Capture all ten as January demand. Keep actual arrivals in their respective months. Reference hours sum the public four-worker modes.

Issue once at the last operating close before a month. Include known customers with zero months and pool undisclosed identities in NEW. The issued panel uses known registrations, submissions, recorded changes, month, lags, recency, frequency, mix and advance bookings. Only earlier finalised months enter model fitting. At a December closing for January, full December labels are unavailable. The forecast stays fixed through January while actual month-to-date arrivals change.

Compare historical means, year-ago values and pooled CatBoost. The classifier predicts any activity and the multi-output regressor predicts counts, cartons, pallets and hours. Fit warehouse workload quantiles directly on training worlds. Report the labelled historical fallback for sparse history. Low likelihood is below one third and high is at least two thirds. Compare typical hours to prior monthly quartiles for busyness.

Only the arrival issue feeds staffing. The forecast rule subtracts observed month-to-date reference hours and divides the remainder by remaining open days. Take the greater of this and known day work, then add physical backlog once. The disabled rule reproduces booking-only staffing. [Review scores by target, cohort and customer history](../notebooks/03_monthly_forecasting.ipynb).
