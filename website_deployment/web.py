import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from pridelogix.domain import Booking, Input, Warehouse
from .store import BookingConflict, ScheduleStore


LOCAL_TZ = ZoneInfo("Asia/Kuala_Lumpur")
STATIC = Path(__file__).parent / "static"
TRAINING = Path(__file__).resolve().parent.parent / "model_training"
logger = logging.getLogger(__name__)


def local_day() -> date:
    return datetime.now(LOCAL_TZ).date()


class Activation(Input):
    name: str = Field(min_length=1, max_length=64)


def create_app(db: Path | None = None, models: Path | None = None, *, daily_refresh=True):
    store = ScheduleStore(db or Path(os.environ.get("PRIDELOGIX_DB", "data/schedule.db")),
                          models or Path(os.environ.get("PRIDELOGIX_MODELS", str(TRAINING / "models"))))

    async def refresh_each_day():
        refreshed = None
        while True:
            today = local_day()
            if refreshed != today:
                try:
                    await asyncio.to_thread(store.refresh_all, today)
                    refreshed = today
                except Exception:
                    logger.exception("Daily schedule refresh failed and will be retried")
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
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/training", response_class=FileResponse)
    def training_description():
        description = TRAINING / "description.json"
        if not description.is_file():
            raise HTTPException(404, "The model training description has not been exported")
        return FileResponse(description, media_type="application/json")

    @app.post("/api/bookings", status_code=201)
    def add_booking(booking: Booking, response: Response):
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
        try:
            return store.update_warehouse(day, warehouse)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/calendar")
    def calendar(view: Literal["daily", "weekly"] = "daily", target: date | None = Query(None, alias="date")):
        chosen = target or local_day()
        return {"date": chosen, "view": view, "timezone": str(LOCAL_TZ), "days": store.calendar(chosen, view == "weekly")}

    @app.get("/api/policy")
    def get_policy():
        return store.policy_status()

    @app.post("/api/policy")
    def activate_policy(activation: Activation):
        try:
            store.activate(activation.name, local_day())
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return store.policy_status()

    return app
