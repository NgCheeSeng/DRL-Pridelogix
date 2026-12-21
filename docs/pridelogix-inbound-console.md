# PrideLogix Inbound Operations simulation

Run from the PrideLogix checkout with Python 3.12. Point the app at a new local SQLite file. The manager interface is available on loopback.

~~~powershell
python -m pip install -r requirements-web.txt
$simulation = Join-Path $env:TEMP ('pridelogix-inbound-' + [guid]::NewGuid())
$env:PRIDELOGIX_DB = Join-Path $simulation 'demo.sqlite'
python -B -m pridelogix serve --host 127.0.0.1 --port 8002
~~~

Open [Inbound Operations](http://127.0.0.1:8002/). To populate an isolated instance, run the single-bay seeder from a second terminal before the first demo shift opens.

~~~powershell
python -B -m pridelogix seed-bay-demo --url http://127.0.0.1:8002 --date 2026-12-16
~~~

The December 16–19 fixture creates ten staggered requests. Nine are containers and one is a lorry. The shared unloading bay can confirm one afternoon container per day and the morning lorry on December 17. The five later container requests are waitlisted. The shift runs 10:00–18:00 with a 12:00–13:00 break. Ten workers can unload lorries, and six qualify for containers. The representative synthetic container needs 231 minutes of physical unloading with six workers. Setup, closeout and buffer consume additional bay time.

Repeat seeding with the same start date reuses the existing low-traffic requests. Use a new demo database if the earlier, busier fixture is already present.

## Manager workflow

- Use **Weekly** to scan bookings and open a shift. In **Daily**, use the unloading-bay lanes or **Bookings** to open a job. Timeline segments show setup, unloading, closeout, and release buffer. Booking details show the observed event times beside the planned durations.
- Save the shift roster and review a pending request. **Confirm and schedule** writes an appointment. Choose an alternate date explicitly to confirm a pending or waitlisted request on that date. The server checks both day revisions in one transaction.
- **Opening plan** shows the booked appointment, original crew plan, and latest proposal. A reported ETA changes the latest feasible proposal while the booked appointment retains its time. Protected, assigned, and started work retain their commitments. An unstaffed booking has a reason in **Needs review**.
- **Review alternatives** shows up to three same-day options that fit the current roster, bookings, and commitments. Every returned option leaves other bookings in place. The checkout has no atomic transaction for moving an already confirmed booking, so this dialog offers preview only. **Report ETA** and the existing protection and service actions write through their own audited routes.
- **Next vehicle to call** ranks arrived inbound bookings by urgency, gate arrival and booking deadline. It skips blocked vehicles and shows a reason when every waiting job is blocked. Use **Review assignment** to approve the proposed bay and worker count. Configure additional physical bays in **Edit roster** when crews can unload concurrently.
- **Assign crew** records approval and starts setup. **Start unloading** records the physical start separately. **Record completion** starts the release buffer. The bay and crew stay committed through the recorded release time.

The preview and ETA routes are GET /api/v1/bookings/{booking_id}/reschedule and PUT /api/v1/bookings/{booking_id}/eta. The latter follows the existing revision and idempotency rules. ETA observations share the warehouse projection and manager audit. The schema is unchanged.

## Simulation rules

The normal daily limit is three containers regardless of the number of docks. Manager inbound lorry confirmation uses actual simulated capacity. The legacy outbound limits and API remain in place. Morning and Afternoon are preferred arrival periods, and Not sure uses the full shift. An exact ETA is optional for inbound. The manager reviews same-day requests, and the day response exposes the next online working day. December 2026 figures are a dated reference fixture, separate from the simulated capacity for each shift.

Set PRIDELOGIX_SIMULATION_RULES to a JSON file to override container_cap, closed_weekdays (Monday is 0), closed_dates, or afternoon_from. Defaults include Sundays and 11 and 25 December 2026 as closures. Configure worker qualifications with the roster. Unlisted workers are assumed to qualify for both vehicle types in the simulation. Commercial surcharge guidance is outside this console.

The header uses a text-only name and provisional color. The prototype stores synthetic OMS references with a simulated check. A manager can open the simulated outbound notice for each recorded decision. The write routes assume a trusted local manager session. Start a view-only instance with PRIDELOGIX_SIMULATION_READ_ONLY=1. Production identity, audit attribution, OMS and outbound messaging integration remain deployment dependencies.

## Staffing research

Read the [V4 guide](../plans/README.md). The local staffing panel records a manager-approved commitment and a reserve call. Physical events and overnight segments belong to the original booking. These decisions do not automatically update the roster. Historical comparisons are available in the [external recovery snapshot](v4-verification.md).
