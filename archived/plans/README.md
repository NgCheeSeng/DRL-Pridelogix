# PrideLogix research and implementation plans

## V4.2 · Offline inbound booking and staffing

11. [Agreed behaviour and worked examples](11-v4.2-booking-and-staffing.md)
12. [Six-stage implementation plan, verification and acceptance criteria](12-v4.2-implementation-plan.md)

Start with these two documents for V4.2. They cover the shared local booking calendar, automatic staffing, manager controls and Windows handoff. The earlier plans below preserve the research baseline. V5 and simultaneous unloading remain deferred.

## V4 · Predictive inbound manpower scheduling

The manager commits regular workers at the previous operating close. At opening they learn who attended and can call a limited number of reserves. The experiment asks whether a month-level forecast improves this decision.

1. [Storage and synthetic history](01-database-and-synthetic-history.md)
2. [One-bay warehouse](02-warehouse-environment.md)
3. [Monthly forecasts](03-monthly-demand-forecasting.md)
4. [Staffing and costs](04-drl-manpower-scheduling.md)
5. [Experiment results and verification](05-training-and-verification.md)
6. [The Warehouse Game](06-warehouse-for-kids.md)
7. [Decisions and limitations](07-research-decisions.md)
8. [Original implementation handoff](08-v4-implementation-plan.md)

## V4.1 supervised trial

9. [Implementation plan for PPO+ staffing and manager-led inbound work](09-v4.1-implementation-plan.md)
10. [Realistic scenario dataset specification for the teammate](10-v4.1-scenario-dataset.md)

Run the supervised trial on isolated synthetic data and review the results before considering V5.

On five fresh synthetic worlds, maximum available staffing had the fewest deadline breaches. The forecast rule used about half as many staff-hours and had the lowest secondary cost. The learned policies showed no consistent benefit from adding the monthly forecast.

The handoff describes the pre-upgrade checkout. Use the [current runbook](../README.md) to reproduce results and the [recovery record](../docs/v4-verification.md) for archived studies.
