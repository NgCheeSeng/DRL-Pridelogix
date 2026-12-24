# SQLite backup and recovery rehearsal

Historical record. Paths under `snapshot/` refer to the [verified external archive](../../v4-verification.md).

## Recorded evidence

On 14 December 2026 at 12:42 UTC, SQLite 3.45.3 backed up and restored a synthetic database for the Windows checkout’s existing three-table schema. The source, backup and restore contained two bookings, one warehouse row and one schedule, with identical schemas and ordered rows. Integrity checks returned ok, and foreign-key checks returned zero violations. Booking references, a locked assignment and the daily and weekly calendar projections matched. A separate fresh store contained zero business rows.

The timestamped rehearsal backup used disposable process temp storage outside Git. Its recorded SHA-256 was `4b161eb9e7ff613a9520b3ccf8ff2abcbfec261f47072f4aa9ed484c107b0ebc`.

## Reproduce on a disposable database

1. Use the Python 3.12 environment in the [plan index](../../../plans/README.md). Create four separate paths in a unique scratch directory for the source, timestamped backup, restore and fresh database. Initialize the source through [ScheduleStore](../../../website_deployment/store.py).
2. For 30 November 2026 create inbound container bookings `rehearsal-lock` and `rehearsal-other`, both with ETA 09:00, an arrival-window end of 10:00 and 60 minutes of service. Configure dock `D1`, crew `C1`, and recorded arrival 09:15 for `rehearsal-lock`. Protect that booking at `D1` with `C1` from 09:20 through 10:20.
3. After the source writes commit and their connections close, open a read-only source connection and use Python’s SQLite `Connection.backup` to copy it to the timestamped backup. Restore that backup via the same API to the separate restore path. Record the database files, UTC time, SQLite version and backup hash.
4. Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on source, backup and restore. Compare their schema definitions, booking IDs and ordered rows in all three tables. Check that every schedule assignment or deferral references a booking on its service date. Verify that the retained arrival map and lock reference the same booking and that the lock keeps its dock, crew, start and end.
5. Load both source and restored databases through ScheduleStore and compare daily and weekly data. Confirm the fresh store has zero rows in all three business tables and empty daily and weekly calendars. Leave the native path and Compose volume untouched.

The evidence should report matching schemas, payloads and projected calendars, zero integrity or reference errors, the preserved protected appointment and a separately verified empty store. Expand the rehearsal to roster, decisions, progress and audit records when those tables land. For any real populated cutover, use the durable backup, quiescing and WAL checks in Stage 4 (`snapshot/plans/archive/bay-dispatch-v2/04-database.md`).
