# PrideLogix · Inbound staffing research

How many people should the manager commit at closing, and how many reserves should they call at 08:00? V4 studies that decision on one inbound bay. A container should reach stock visibility within 48 elapsed hours of its gate arrival. Lorry drivers leave when unloading ends.

[Study and results](plans/README.md) · [Play the warehouse game](plans/06-warehouse-for-kids.md) · [Manager workspace](docs/pridelogix-integration.md) · [Verification and recovery](docs/v4-verification.md)

## Reproduce on Windows

Use Python 3.12. The project separates local data, experimental evidence and the manager database. Supply a fresh directory for each dataset or run. The full experiment trains 20 candidates and can take considerable CPU time.

```powershell
py -3.12 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r requirements-dev.txt
& $python -m pip check
& $python -B -m unittest discover -s tests -v
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$data = "data/synthetic/v4-$stamp"
$run = "results/inbound-staffing-v4/$stamp"
& $python -B -m model.staffing_v4.data build --config config/synthetic.toml --output $data
& $python -B -m model.staffing_v4.data verify --dataset $data
& $python -B -m model.staffing_v4.experiment --mode quick --dataset $data --output "$run-quick"
& $python -B -m model.staffing_v4.experiment --verify "$run-quick"
& $python -B -m model.staffing_v4.experiment --mode full --dataset $data --workers 4 --output $run
& $python -B -m model.staffing_v4.experiment --verify $run
& $python -B -m notebooks.verify $run
```

Stop on a nonzero exit. Notebook views take a verified run via `PRIDELOGIX_RUN`. Keep the dataset and result bundle together. The protocol records the original absolute dataset path. Never publish operational exports or private model files.

## Manager prototype

Use an explicit new demonstration path, for example `$env:PRIDELOGIX_DB = 'data/operational/demo.db'`, then run `python -B -m pridelogix serve --host 127.0.0.1`. The manager approves any staffing choice. Offline policies cannot edit the roster. The application uses its existing deterministic appointment planner. The research environment evaluates one inbound bay. No deployment or three-bay study is included.
