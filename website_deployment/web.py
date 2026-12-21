import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from pridelogix.domain import Booking, Input, Warehouse
from .manager_api import router_for
from .manager_dispatch import LOCAL_TZ
from .manager_service import ManagerService
from .store import BookingConflict, ScheduleStore


STATIC = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


def local_day() -> date:
    return datetime.now(LOCAL_TZ).date()


class Activation(Input):
    name: str = Field(min_length=1, max_length=64)


def database_path(db=None):
    if db is not None or os.environ.get("PRIDELOGIX_DB"):
        return Path(db if db is not None else os.environ["PRIDELOGIX_DB"]).resolve()
    old = Path("data/schedule.db").resolve()
    new = Path("data/operational/schedule.db").resolve()
    if old.exists() and new.exists():
        raise ValueError("Two databases exist. Set PRIDELOGIX_DB explicitly")
    return old if old.exists() else new


def create_app(db: Path | None = None, *, daily_refresh=True, clock=None):
    store = ScheduleStore(database_path(db), clock=clock)
    report = os.environ.get("PRIDELOGIX_STUDY_REPORT")
    manager = ManagerService(store, store.clock, study_report=Path(report) if report else None)

    async def refresh_each_day():
        refreshed = None
        while True:
            today = manager.now().date()
            try:
                if refreshed != today:
                    await asyncio.to_thread(store.refresh_all, today)
                    refreshed = today
                else:
                    await asyncio.to_thread(store.capture_openings)
            except Exception:
                logger.exception("Schedule refresh failed and will be retried")
            await asyncio.sleep(30)

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(refresh_each_day()) if daily_refresh else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Pridelogix Warehouse Scheduling", lifespan=lifespan)
    app.state.store = store
    writes_enabled = os.environ.get("PRIDELOGIX_SIMULATION_READ_ONLY") != "1"
    app.include_router(router_for(manager, writes_enabled=writes_enabled))

    def require_writes():
        if not writes_enabled:
            raise HTTPException(403, "This simulation is read-only.")

    @app.exception_handler(RequestValidationError)
    async def request_validation(request, error):
        if not request.url.path.startswith("/api/v1/"):
            return await request_validation_exception_handler(request, error)
        fields = [{name: field[name] for name in ("loc", "type", "msg")} for field in error.errors()]
        return JSONResponse(status_code=422, content={"detail": {
            "reason_code": "validation_error", "message": "Check the request fields", "fields": fields,
        }})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/bookings", status_code=201)
    def add_booking(booking: Booking, response: Response):
        require_writes()
        try:
            created = store.add_booking(booking)
        except BookingConflict as error:
            raise HTTPException(409, str(error)) from error
        if not created:
            response.status_code = 200
        return {"id": booking.id, "day": booking.day, "created": created}

    @app.get("/api/warehouse/{day}")
    def get_warehouse(day: date):
        with store.connection() as connection:
            return store.conditions(connection, day.isoformat())

    @app.put("/api/warehouse/{day}")
    def update_warehouse(day: date, warehouse: Warehouse):
        require_writes()
        try:
            return store.update_warehouse(day, warehouse)
        except BookingConflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/calendar")
    def calendar(view: Literal["daily", "weekly"] = "daily", target: date | None = Query(None, alias="date")):
        chosen = target or manager.now().date()
        return {"date": chosen, "view": view, "timezone": str(LOCAL_TZ), "days": store.calendar(chosen, view == "weekly")}

    @app.get("/api/policy")
    def get_policy():
        return {"active": "astar", "available": ["astar"], "warning": None}

    @app.post("/api/policy")
    def activate_policy(activation: Activation):
        if activation.name != "astar":
            raise HTTPException(422, "The demonstration uses A*")
        return get_policy()

    return app
