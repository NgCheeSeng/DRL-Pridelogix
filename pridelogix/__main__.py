import argparse
import json
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

from model_training.settings import SEEDS, STEPS
from website_deployment.demo import demo_week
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


def main():
    parser = argparse.ArgumentParser(prog="python -m pridelogix")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    seed = commands.add_parser("seed-demo")
    seed.add_argument("--url", default="http://127.0.0.1:8000")
    seed.add_argument("--date", type=date.fromisoformat, default=local_day())
    for verb in ("train", "evaluate", "evaluate-legacy", "describe"):
        command = commands.add_parser(verb)
        default_results = Path("model_training/results")
        if verb != "evaluate-legacy":
            default_results /= "multiyear"
            command.add_argument("--years", type=int, choices=range(1, 21), default=3)
        command.add_argument("--results", type=Path, default=default_results)
        if verb != "describe":
            command.add_argument("--models", type=Path, default=Path("model_training/models"))
            command.add_argument("--seeds", type=int, nargs="+", default=SEEDS)
        if verb == "train":
            command.add_argument("--steps", type=int, default=STEPS)
        elif verb == "evaluate-legacy":
            command.add_argument("--days-per-seed", type=int, default=20)
        elif verb == "describe":
            command.add_argument("--seed", type=int, default=42)
            command.add_argument("--output", type=Path, default=Path("model_training/description.json"))
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("website_deployment.web:create_app", factory=True, host=args.host, port=args.port)
    elif args.command == "seed-demo":
        seed_demo(args.url, args.date)
    elif args.command == "train":
        from model_training.experiment import train
        from model_training.stream import DemandConfig

        if args.steps < 1024:
            parser.error("Training requires at least 1024 steps")
        train(args.models, args.results, args.steps, DemandConfig(years=args.years), args.seeds)
    elif args.command == "evaluate":
        from model_training.experiment import evaluate
        from model_training.stream import DemandConfig

        evaluate(args.models, args.results, DemandConfig(years=args.years), args.seeds)
    elif args.command == "evaluate-legacy":
        from model_training.legacy import evaluate

        if args.days_per_seed < 1:
            parser.error("Evaluation requires at least one day per seed")
        evaluate(args.models, args.results, args.seeds, args.days_per_seed)
    elif args.command == "describe":
        from model_training.describe import describe
        from model_training.stream import DemandConfig

        describe(args.output, args.results, DemandConfig(years=args.years), args.seed)


if __name__ == "__main__":
    main()
