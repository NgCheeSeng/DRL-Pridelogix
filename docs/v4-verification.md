# V4 implementation record

## Stage 0 · Recovery and library decisions

Before changing the checkout, the independent Python 3.12.6 environment passed pip check and 103 tests. The existing V3 verifier matched 30 rows and 36 replay days per condition. The original V4 verifier checked 59 digests and two selected forecast-enabled checkpoints against breach counts and staff-hours. It did not verify every decision. Six pre-change probes failed as expected (future work, a delayed gate, missing phase, private workload in dispatch, missing history schema, unbilled drivers). Local logs and the reproducer are in results/stage0.

Private archive D:\Projects\DRL-Pridelogix-archives\20261220T135642Z-e6d636c contains manifest.json, snapshot/, dependency freeze and inventory at e6d636c, including untracked work. All 389 research and supporting files (33,361,173 bytes) matched source and empty restoration by SHA-256. The original V4 code and evidence are under snapshot/model. No V3.1 variant was found. No live data, environments or credentials were copied. Restore snapshot into an empty directory, compare each relative path to manifest.json and install baseline-packages.txt with Python 3.12. Both checks below passed in the restored tree, including the 1,299-row V3 ledger.

```powershell
python -B -m model.scheduling_experiment --verify model/results/training/container-dispatch-v3/full-20261217
python -B -m model.staffing_v4.experiment --verify model/results/training/inbound-staffing-v4/full-20261220
```

The standalone replay and old notebook import the earlier research package. The native CLI, Docker app, manager, resource and scheduler modules have no legacy research imports. The nine research-only test modules moved with their archived sources. The active suite retains the console, stage1 web, database and manager tests. V4 coverage moved by domain into `tests/v4`, including unknown identities. Historical V4 output remains separate from new runs.

## Engineering choices before coding

Reviewed all requirements, CLI, model trainers, web contracts and migrations. Python 3.12 local package metadata and upstream releases checked. [SQLAlchemy](https://pypi.org/project/SQLAlchemy/) 2.0.59 and [Alembic](https://pypi.org/project/alembic/) 1.20.1 are maintained MIT packages with 3.12 support. Use Core mappings and Alembic SQLite batch mode to extend v5, retaining SQLite backup, existing transaction ownership and FastAPI/Pydantic. These add a small web dependency set including Mako and greenlet. An ORM session per legacy statement would duplicate transaction control. Reuse the existing structured manager form helpers for small extensions. No new calendar or frontend state framework.

Reuse Gymnasium 1.1.1 and MIT SB3 with [sb3-contrib](https://pypi.org/project/sb3-contrib/) 2.6.0, CPU Torch, existing Double DQN adapter, native replay buffers and masks. Use [CatBoost](https://pypi.org/project/catboost/) 1.2.10 (Apache-2.0) and existing NumPy, pandas and scikit-learn. Avoid extra deep-learning frameworks. [nbclient](https://pypi.org/project/nbclient/) 0.11.0 and [ipykernel](https://pypi.org/project/ipykernel/) 7.4.0 (BSD-3-Clause) provide maintained 3.12 notebook execution in development only. Only the warehouse clock, causal projections, research metrics, small deterministic rules and masked action adapters require custom domain code. No additional solver or trainer.

## What changed after recovery

The initial branch was `feat/inbound-model-stages`, one commit ahead, at `e6d636ce47dadf2a0c1cdaeaf75f2b5b1f6162da`. The checkout already contained substantial tracked and untracked work. `results/stage0/status.txt`, `untracked.txt`, `ignored-model.txt`, `head.txt`, `manifest.json` and `retired.csv` record the starting state and removal list. The manifest classifies 222 archive, 96 preserve-original, 49 migrate and 22 retain files. All 232 removals matched the original, restored and external hashes before removal. That includes 222 legacy files and ten replaced V4 files. The final check found all 389 external files intact and none of the 232 retired paths active. The separate legacy sibling and original V4 results, including 20 local checkpoints, remain untouched.

To recover the old code, use a new directory with sufficient space. Run the following first, then run the two historical verifiers from the restored directory with the archived package versions. Do not overlay the active tree.

```powershell
$archive = 'D:\Projects\DRL-Pridelogix-archives\20261220T135642Z-e6d636c'
$restore = Join-Path $env:TEMP ('pride-restore-' + [guid]::NewGuid())
$inventory = Join-Path $archive 'manifest.json'
if ((Get-FileHash -LiteralPath $inventory).Hash -ne '46a604c5264cfde515e317aa24064d1c5d40edf9d9956b857846c6775aadfd17') { throw 'Inventory mismatch' }
Copy-Item -LiteralPath (Join-Path $archive 'snapshot') -Destination $restore -Recurse -ErrorAction Stop
$items = Get-Content -Raw -LiteralPath $inventory | ConvertFrom-Json
foreach ($row in $items) {
    $copy = Get-Item -LiteralPath (Join-Path $restore $row.path) -ErrorAction Stop
    if ($copy.Length -ne $row.bytes -or (Get-FileHash -LiteralPath $copy.FullName).Hash -ne $row.sha256) { throw $row.path }
}
Set-Location -LiteralPath $restore
```

## Stages 1–5 · Data, forecasting and the physical clock

- Operational checks used temporary files. Existing legacy bootstrap, populated v5 copies, v6 upgrade, repeated startup, backup, restored snapshot equality, rollback, future schema rejection, concurrency, conflict, retry and read-only tests passed. No live SQLite file was reset, migrated, seeded or replaced. The Docker database path remains unchanged. [Manager controls and export](pridelogix-manager-backend.md) document the intake and approval workflow.
- The 23 frozen synthetic worlds contain 26,801 requests, 65,102 request events, 24,906 gates, 26,801 workload draws and 16,767 workforce records across all history, tail, research and smoke files. There are 12,582 loose and 2,653 palletised containers, plus 10,527 palletised and 1,039 loose lorries. These are generated counts, including separate overload draws. They are not the annual scoring denominators. Every SQLite and CSV pair reconciled. Rebuilding a world preserved canonical records. Corrupting its temporary CSV copy blocked loading.
- Both forecasts use disclosure time. January 14301 remained unchanged when advance-booking workload was doubled. Other fixtures changed later gates, absences, reserves, cancellations, ETA edits and future customer knowledge. Ten requests counted as ten in January while six physical arrivals counted in January and two in February. Compare each scoring month's expected hours with the corresponding realised reference workload. Actual private work is available only for retrospective inspection.
- A 09:07 gate, 09:15 start and 10:12 unloading finish produced eight queue minutes and 65 driver minutes. The Saturday/Sunday clock, exact deadline, outside queue, delayed pickup, overnight stage carry, crew changes and zero staffing passed. Six committed, two absent, three offered and two called gave six working, 60 physical hours, 65 weighted hours and 455 cost units with that lorry.
- The independent audit recomputed phase legality, capacity, labour, driver time, physical progress, parking and unique deadline charges from raw schedules and logged segments. Every scored vehicle reached an outcome. The drain is paid, and the exhausted-supply test blocks an incomplete run. The comparison counts missing outcomes and illegal policy actions separately. Both totalled zero.

## Stages 6–7 · Checks and reproducibility

[Actual study tables](../plans/05-training-and-verification.md) contain the baseline win, forecast ablations, dispatch control, stress tests and sensitivity results. CPU was an AMD Ryzen 5 5600H with 12 logical processors. The platform processor string was empty in the protocol. The Windows processor entry supplied the name. Python 3.12.6 ran four isolated training processes with one Torch thread each. Library versions, schedules, training inputs and selection rules are in each `protocol.json`. Model candidates and winners are in `manifest.json`.

| Verification | Observed result |
|---|---|
| Historical baseline | 103 passed before the refactor. Six separate old-defect probes failed as expected. Recovery passed. |
| Dependency and storage | Pip check clean. 23 frozen worlds verified. All operational tests used disposable copies. |
| V4 focused suite | 28 passed, including both forecast settings, Gymnasium checker, random exploration, deterministic masking and incompatible checkpoint rejection. |
| Full active suite | 72 passed. A clean temporary tree with only the active packages, configs, tests and notebooks also passed all 72 with `PYTHONPATH` removed. Both app and environment imports resolved there. |
| Quick training and fresh replay | Four candidates at 960 steps each. 32 sealed files, four selected models, 15 matching traces. Smoke data excluded from all research statistics. |
| Full training and fresh replay | 20 candidates at 96,000 steps each. 81 sealed files, four winners reloaded on CPU, 20 checkpoint hashes checked and 635 matching traces. Final replay passed after the closure check was tightened. |
| Weekly evidence | 14 matched views, seven policies by two conditions with 13 decisions apiece. Includes the preceding Saturday, six operating shifts and the next commitment. |
| Notebook execution | All five quick views and all five full views completed in fresh kernels. The sealed evidence and input hashes remained unchanged. |
| Browser and static code | Four JavaScript modules passed Node syntax checks. On a disposable database the browser recorded an override of four against a six-person cap, displayed two attendees after two absences and rejected early opening approval with HTTP 409. Successful opening, stale artifacts, read-only writes, imports, cancellations and yard recording were verified through FastAPI tests. |
| Repository hygiene | Git diff whitespace check passed with Windows line ending warnings. Separate scans checked local Markdown targets, active imports, notebook outputs, untracked paths, ignored datasets and large private artifacts. |

### Coverage mapping

The old and new totals differ because the research contracts changed. The 44 app regressions remain in `test_manager_api`, `test_database`, `test_inbound_console` and `test_stage1`. Nine research-only modules with 42 checks moved with the historical snapshot. These are `test_container_dispatch`, `test_dispatch_study`, `test_inbound_baselines`, `test_inbound_booking`, `test_inbound_dispatch`, `test_inbound_learning`, `test_inbound_simulator`, `test_manpower_env` and `test_scheduling_training`. The four earlier V4 modules had 17 tests. Their active assertions were adapted to the two-phase contract and expanded into 28 tests.

| Matrix | Earlier V4 concern | Active evidence |
|---|---|---|
| A01–A02 | Research dependencies | Restored verifiers, clean imports and the isolated 72-test run |
| D01–D02, U01 | Database and history | [History](../tests/v4/test_history.py), [manager workflow](../tests/v4/test_workflow.py), [database](../tests/test_database.py) and [manager API](../tests/test_manager_api.py) |
| D03, W01–W02, R01–R02, M01 | DRL staffing and simulation | [Core contracts](../tests/v4/test_core.py) and [agent masks](../model/staffing_v4/agents.py) |
| F01–F03, W03 | Forecasting and boundary disclosures | [Causal tests](../tests/v4/test_forecast.py) and closure stress regression in core |
| S01–S05, R01 | Simulator | [Physical fixtures](../tests/v4/test_physics.py) |
| M02–M03 | Reload, matched traces and accounting | [Evaluation](../model/staffing_v4/evaluation/study.py) and [independent audit](../model/staffing_v4/evaluation/audit.py) |
| U02 | Saved views | [Isolated notebook executor](../notebooks/verify.py) |

### Commands used for the V4 run

Run from the checkout with the project virtual environment. Output paths below identify the already completed runs. Use fresh names for another build or training run. The verification commands can be repeated in place. The [root runbook](../README.md) shows the combined train-and-evaluate command.

```powershell
$python = '.\.venv\Scripts\python.exe'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$data = 'data/synthetic/v4-a'
$run = 'results/inbound-staffing-v4'
& $python -B -m pip check
& $python -B -m model.staffing_v4.data build --config config/synthetic.toml --output $data
& $python -B -m model.staffing_v4.data verify --dataset $data
& $python -B -u -m model.staffing_v4.experiment --mode quick --dataset $data --workers 4 --output "$run/quick-a" --train-only
& $python -B -u -m model.staffing_v4.experiment --evaluate "$run/quick-a"
& $python -B -u -m model.staffing_v4.experiment --verify "$run/quick-a"
& $python -B -u -m notebooks.verify "$run/quick-a"
& $python -B -u -m model.staffing_v4.experiment --mode full --dataset $data --workers 4 --output "$run/full-a" --train-only
& $python -B -u -m model.staffing_v4.experiment --evaluate "$run/full-a"
& $python -B -u -m model.staffing_v4.experiment --verify "$run/full-a"
& $python -B -u -m notebooks.verify "$run/full-a"
& $python -B -m unittest discover -s tests/v4 -p 'test_*.py' -v
& $python -B -m unittest discover -s tests -v
& $python -B results/verify-clean.py
& $python -B results/verify-source.py
Get-ChildItem website_deployment/static -Filter '*.js' | ForEach-Object {
    Get-Content -Encoding utf8 -Raw -LiteralPath $_.FullName | node --input-type=module --check
    if ($LASTEXITCODE) { throw $_.Name }
}
git diff --check
git status --short --branch
```

The two scripts directly under `results/` are local verification helpers. The clean check stages `config`, `pridelogix`, `website_deployment`, `tests`, `notebooks`, `model/__init__.py` and `model/staffing_v4` in an empty temporary directory. It repeats the app imports and full unittest command there, without any ignored run directory. The source check uses tracked plus nonignored untracked paths, verifies local links, trailing space, empty notebook outputs and legacy imports, and writes the final source inventory. These helpers and transient logs are outside the sealed runs. Look for `results/{focused-final,regression-final,clean-copy,data-verify,notebooks-final,full-a-verify-final,quick-a-verify-final}.log` and `results/final-status.txt`. A clean clone needs to regenerate synthetic worlds and train, or have the matching local artifacts at the paths in the protocol.

### Chain of evidence

| File | SHA-256 of file bytes |
|---|---|
| `data/synthetic/v4-a/bundle.json` | `a771f06fea2553d1d8bc788a68197d5bd14f34747ff4930566382e5e43b027ea` |
| `quick-a/SHA256SUMS.txt` | `c1dd5b21c8608ad8e0791cf79484a3a25b447d91cd740f0eaa718d4436fa8208` |
| `full-a/SHA256SUMS.txt` | `27062c5cfbc38657de2c3fb9ce5d87bf361757e17720cfa6c1a83d57776e8fcb` |
| `full-a/manifest.json` | `ef5336ec9c6d5d93aa214bf0685258d368258da423d5dfcd402025997f9b8289` |
| `results/final-source.json` | `d63126c77e9977f045f981111520aeb434dbe63058129b859302a647aa7c9d6a` |

The training protocol captured the source tree at training time. Its list includes six unused historical modules subsequently retired. The scoring, export and independent audit modules under `evaluation/` were completed separately. The final inventory includes all three and the stricter calendar check in `simulation/world.py`. The training code, features, selected models, normal-day observations and frozen inputs did not change. Fresh-process replay matched the full original decision, event, outcome, pending, forecast and metric signatures after the corrections. No model was retuned on the held-out results. Historical restoration used an empty scratch copy. Its 389 files were checked again against the external manifest and released after the checks.

### Failures, corrections and limits

1. The original six red probes covered future productive work, delayed disclosure of gates, absent phase state, hidden dispatch inputs, missing history tables and unpaid driver time. Their reproducer and initial failures are in `results/stage0/red.py` and `defects.txt`. The split package initially had a stale import. Active imports now pass in isolation.
2. The first full regression after migration reported three errors. A legacy schedule rebuild referenced cancellation history too early. A downgrade fixture retained the newer Alembic stamp. The rebuild now follows migration. The fixture removes the new stamp and columns on its disposable copy. All 13 affected database checks and the later full suite passed.
3. A physical-time check accumulated about 0.00000185 minutes of subtraction error from large timestamps. The audit compares elapsed time per segment with its logged reference delta and independently sums reference work divided by effective speed. The absolute tolerance stays at 0.000001.
4. A closure regression exposed a cap that would be published too late on the ordinary calendar. The stress scenario now explicitly applies the synthetic publication rule one minute before Thursday's close for Monday 16 March, with Friday and Saturday closed. It keeps the same cap and supply draws. The simulator rejects genuinely late publication on every calendar. This scenario assumes planned closures. All 635 reported trajectories remained identical.
5. The sandbox initially blocked package installation and the browser's loopback connection. The approved retries used the project environment and a disposable local test server. An initial notebook run reached the last output but failed during Windows kernel shutdown. The Windows selector event loop resolved the problem. Subsequent runs exited successfully. Gymnasium warned about unbounded Box limits. Observed features were finite. Local kernels warned about unencrypted loopback transport. They were used only for the isolated synthetic study.
6. The prototype supports local advisory files and manual approval. It does not automate production prediction or connect to a customer OMS. No operational cutover, Docker deployment, payroll estimate, field trial or V5 multi-bay work was performed. Confirm the calendar interpretation, speed curves, driver costs, actual collection, disruptions and reserve supply with PrideLogix before operational use.
