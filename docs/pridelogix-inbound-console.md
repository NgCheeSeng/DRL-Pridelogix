# PrideLogix inbound console demo

The warehouse workspace runs in the separate Windows application. Download the standalone package from the [Pridelogix-App README](https://github.com/NgCheeSeng/Pridelogix-App#readme) and keep the extracted executable and its support files together.

## Open a demo workspace

From the extracted app folder, open PowerShell and start with a fresh profile for synthetic records.

```powershell
$demoProfile = Join-Path $env:TEMP ('PrideLogix-Demo-' + [guid]::NewGuid().ToString('N'))
& '.\PrideLogix.exe' --data-dir $demoProfile
```

1. In **Operations Settings**, open **Import operations log (.sqlite)**.
2. From this research checkout, select `data/importable_sqlite/train_01_normal_24101.sqlite` for routine inbound operations or `demo_delay_storm_24401.sqlite` for bunched arrivals and carry-over.
3. In **Shift Work**, select a synthetic service date in the imported history. The simulator exports January 2025 through December 2026.
4. Use **Roster & Staffing** and **Advance Planning** to review the roster cap, the staffing recommendation, and the next-month workload advisory.
5. Exit the demo through **Operations Settings** when finished.

Generate the SQLite histories with the [research Quickstart](../README.md#3-quickstart--one-command-reproducible-evaluation). The same histories feed the rolling conformal forecast backtests described in the [integration guide](pridelogix-integration.md).

The [partner guide](https://github.com/NgCheeSeng/Pridelogix-App/blob/main/pridelogix/backend/packaging/PARTNER_GUIDE.md) covers manual booking, status changes, model switching, and backups.
