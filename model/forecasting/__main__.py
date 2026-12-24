"""CLI for causal monthly demand/arrival forecasting backtest and verification."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .models import run_backtest, verify_backtest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m model.forecasting")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bt = sub.add_parser("backtest", help="Run causal chronological backtest on a history SQLite file")
    p_bt.add_argument("--source", type=Path, required=True)
    p_bt.add_argument("--mode", choices=("smoke", "full"), default="smoke")
    p_bt.add_argument("--out", type=Path, required=True)

    p_ver = sub.add_parser("verify", help="Verify checksums, quantile ordering, and privacy of a backtest run")
    p_ver.add_argument("--run", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "backtest":
        res = run_backtest(args.source, args.out, mode=args.mode)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    res = verify_backtest(args.run)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
