# Run the integrated PrideLogix calendar

Install the web requirements in Python 3.12 and run from the repository root.

```powershell
python -m pip install -r requirements-web.txt
$env:PRIDELOGIX_DB = 'D:\data\pridelogix-local.sqlite'
python -B -m pridelogix serve --host 127.0.0.1 --port 8000
```

Open [the local calendar](http://127.0.0.1:8000/). Open a daily view to save the shift roster, create a request, review it, and confirm it for a date. Record gate arrival in the Bookings tab. The **Next vehicle to call** panel recommends a vehicle, compatible bay and worker count. Review and approve the crew, then record the physical unloading start and closeout separately. The calendar shows the committed booking and release buffer. The weekly view opens each day's schedule. Manager actions persist across reloads.

The application starts with an empty calendar on a fresh database. Explicit demo seeding remains available through `python -B -m pridelogix seed-bay-demo --url http://127.0.0.1:8000 --date YYYY-MM-DD`. The [manager API and database runbook](pridelogix-manager-backend.md) covers contracts, migration, backup and rollback.

## Staffing research

Read the [V4 guide](../plans/README.md). The local staffing panel records a manager-approved commitment and a reserve call. Physical events and overnight segments belong to the original booking. These decisions do not automatically update the roster. Historical comparisons are available in the [external recovery snapshot](v4-verification.md).
