import argparse
import json
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

from .scenarios import demo_week
from .web import local_day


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


def main():
    parser = argparse.ArgumentParser(prog="python -m pridelogix")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    seed = commands.add_parser("seed-demo")
    seed.add_argument("--url", default="http://127.0.0.1:8000")
    seed.add_argument("--date", type=date.fromisoformat, default=local_day())
    for verb in ("train", "evaluate"):
        command = commands.add_parser(verb)
        command.add_argument("--models", type=Path, default=Path("models"))
        command.add_argument("--results", type=Path, default=Path("results"))
        command.add_argument("--seeds", type=int, nargs="+", default=[11, 12, 13, 14, 15])
        if verb == "train":
            command.add_argument("--steps", type=int, default=16000)
        else:
            command.add_argument("--days-per-seed", type=int, default=20)
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("pridelogix.web:create_app", factory=True, host=args.host, port=args.port)
    elif args.command == "seed-demo":
        seed_demo(args.url, args.date)
    elif args.command == "train":
        from .learning import train

        if args.steps < 1024:
            parser.error("Training requires at least 1024 steps")
        train(args.models, args.results, args.steps, args.seeds)
    elif args.command == "evaluate":
        from .learning import evaluate

        if args.days_per_seed < 1:
            parser.error("Evaluation requires at least one day per seed")
        evaluate(args.models, args.results, args.seeds, args.days_per_seed)


if __name__ == "__main__":
    main()
