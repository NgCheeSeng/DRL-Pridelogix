"""CLI entry point for PrideLogix history exchange template, fixtures, validation, and import."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .fixture import create_sample_fixture
from .importer import import_history
from .template import create_blank_template
from .validator import validate_history_source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pridelogix.backend.history")
    sub = parser.add_subparsers(dest="command", required=True)

    p_tpl = sub.add_parser("template", help="Create a blank SQLite exchange template")
    p_tpl.add_argument("--out", type=Path, required=True)
    p_tpl.add_argument("--overwrite", action="store_true")

    p_fix = sub.add_parser("fixture", help="Generate a deterministic synthetic history fixture")
    p_fix.add_argument("--seed", type=int, default=4201)
    p_fix.add_argument("--months", type=int, default=25)
    p_fix.add_argument("--out", type=Path, required=True)
    p_fix.add_argument("--overwrite", action="store_true")

    p_val = sub.add_parser("validate", help="Validate a history SQLite source read-only")
    p_val.add_argument("--source", type=Path, required=True)
    p_val.add_argument("--report", type=Path, default=None)

    p_imp = sub.add_parser("import", help="Atomically import a validated history into a target DB")
    p_imp.add_argument("--source", type=Path, required=True)
    p_imp.add_argument("--db", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "template":
        res = create_blank_template(args.out, overwrite=args.overwrite)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    if args.command == "fixture":
        res = create_sample_fixture(args.out, seed=args.seed, months=args.months, overwrite=args.overwrite)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    if args.command == "validate":
        res = validate_history_source(args.source, report_path=args.report)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0 if res["valid"] else 1
    if args.command == "import":
        res = import_history(args.source, args.db)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
