import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from pridelogix.backend.api import check_loopback_origin, operations_router
from pridelogix.backend.clock_engine import drain_due_events
from pridelogix.backend.paths import frontend_dist_dir
from pridelogix.domain import Booking, Input, Warehouse
from .manager_api import router_for
from .manager_dispatch import LOCAL_TZ
from .manager_service import ManagerError, ManagerService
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
    from pridelogix.backend.paths import ensure_database_layout
    return ensure_database_layout()["db"]


def create_app(db: Path | None = None, *, daily_refresh=True, clock=None, instance_id=None, shutdown_hook=None):
    store = ScheduleStore(database_path(db), clock=clock)
    writes_enabled = os.environ.get("PRIDELOGIX_SIMULATION_READ_ONLY") != "1"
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
                await asyncio.to_thread(drain_due_events, store.db, manager.now())
            except Exception:
                logger.exception("Schedule refresh failed and will be retried")
            await asyncio.sleep(30)

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(refresh_each_day()) if daily_refresh and writes_enabled else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Pridelogix Warehouse Scheduling", lifespan=lifespan)
    app.state.store = store

    @app.middleware("http")
    async def loopback_origin_guard(request: Request, call_next):
        if request.url.path.startswith("/api/v1/"):
            try:
                check_loopback_origin(request)
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)

    app.include_router(router_for(manager, writes_enabled=writes_enabled))
    app.include_router(
        operations_router(
            manager,
            writes_enabled=writes_enabled,
            instance_id=instance_id,
            shutdown_hook=shutdown_hook,
        )
    )

    def require_writes():
        if not writes_enabled:
            raise HTTPException(403, "This simulation is read-only.")

    @app.exception_handler(ManagerError)
    async def manager_error(request, error):
        headers = {"Retry-After": "1"} if error.status == 503 else None
        return JSONResponse(status_code=error.status, content={"detail": error.detail}, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def request_validation(request, error):
        if not request.url.path.startswith("/api/v1/"):
            return await request_validation_exception_handler(request, error)
        fields = [{name: field[name] for name in ("loc", "type", "msg")} for field in error.errors()]
        return JSONResponse(status_code=422, content={"detail": {
            "reason_code": "validation_error", "message": "Check the request fields", "fields": fields,
        }})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    dist_dir = frontend_dist_dir()
    if (dist_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist_dir / "assets"), name="frontend_assets")

    def _serve_frontend():
        spa_index = dist_dir / "index.html"
        if spa_index.is_file():
            return FileResponse(spa_index)
        return FileResponse(STATIC / "index.html")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return _serve_frontend()

    @app.get("/clients", include_in_schema=False)
    def clients_page():
        return _serve_frontend()

    @app.get("/settings", include_in_schema=False)
    def settings_page():
        return _serve_frontend()

    @app.get("/booking", include_in_schema=False)
    def booking_page():
        return _serve_frontend()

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
