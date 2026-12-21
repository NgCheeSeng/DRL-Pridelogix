import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from website_deployment.database import backup, initialize, replace_from
from website_deployment.demo import demo_week, seed_bay_demo
from website_deployment.store import ScheduleStore
from website_deployment.web import local_day


def seed_demo(url: str, first_day: date):
    def send(path, method, payload):
        request = Request(url.rstrip("/") + path, data=payload.encode(), method=method,
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    count = 0
    for day, bookings, conditions in demo_week(first_day):
        for booking in bookings:
            count += send("/api/bookings", "POST", booking.model_dump_json())["created"]
        send(f"/api/warehouse/{day}", "PUT", conditions.model_dump_json())
    print(f"Created {count} demo bookings starting {first_day}")


def seed_demo_bay(url: str, first_day: date):
    def send(method, path, payload=None, key=None):
        headers = {"Content-Type": "application/json", "Idempotency-Key": key} if key else {}
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(url.rstrip("/") + path, data=data, method=method, headers=headers)
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    count = seed_bay_demo(send, first_day)
    print(f"Created {count} bay demo requests starting {first_day}")


def database_command(args):
    if args.database_command == "backup":
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        return backup(args.source, args.directory / f"{args.source.stem}-{timestamp}.sqlite")

    def migrate(path):
        store = ScheduleStore(path, initialize_database=False)
        initialize(path, allow_populated=True, rebuild=store.rebuild)

    return replace_from(args.source, args.target, prepare=migrate if args.database_command == "migrate" else None,
                        before_replace=args.safety_backup, replace_existing=args.replace_existing)


def main():
    parser = argparse.ArgumentParser(prog="python -m pridelogix")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    seed = commands.add_parser("seed-demo")
    seed.add_argument("--url", default="http://127.0.0.1:8000")
    seed.add_argument("--date", type=date.fromisoformat, default=local_day())
    bay_seed = commands.add_parser("seed-bay-demo", help="Explicitly seed four low-traffic days for one unloading bay")
    bay_seed.add_argument("--url", default="http://127.0.0.1:8000")
    bay_seed.add_argument("--date", type=date.fromisoformat, default=local_day())
    database = commands.add_parser("database", help="Stage and verify SQLite backup, migration and recovery")
    operations = database.add_subparsers(dest="database_command", required=True)
    create_backup = operations.add_parser("backup")
    create_backup.add_argument("source", type=Path)
    create_backup.add_argument("directory", type=Path)
    for command in ("migrate", "restore", "rollback"):
        operation = operations.add_parser(command)
        operation.add_argument("source", type=Path)
        operation.add_argument("target", type=Path)
        operation.add_argument("--replace-existing", action="store_true", help="Explicitly replace a quiesced database")
        operation.add_argument("--safety-backup", type=Path, help="New backup file for the previous target")
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("website_deployment.web:create_app", factory=True, host=args.host, port=args.port)
    elif args.command == "seed-demo":
        seed_demo(args.url, args.date)
    elif args.command == "seed-bay-demo":
        try:
            seed_demo_bay(args.url, args.date)
        except ValueError as error:
            parser.exit(1, f"{error}\n")
    else:
        from sqlite3 import Error

        try:
            print(database_command(args))
        except (OSError, ValueError, Error) as error:
            parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
