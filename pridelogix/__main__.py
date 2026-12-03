import argparse
import json
from datetime import date
from urllib.request import Request, urlopen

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
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("website_deployment.web:create_app", factory=True, host=args.host, port=args.port)
    elif args.command == "seed-demo":
        seed_demo(args.url, args.date)


if __name__ == "__main__":
    main()
