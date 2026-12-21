from datetime import date
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query

from pridelogix.manager import Decision, GateArrival, Intake, ReportedEta, Reservation, Roster, ServiceEvent
from . import staffing
from .manager_service import ManagerError, ManagerService


RetryKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128,
                                pattern=r"^[A-Za-z0-9._:-]+$")]


def router_for(service: ManagerService, *, writes_enabled=True):
    router = APIRouter(prefix="/api/v1", tags=["Manager"], responses={
        404: {"description": "Unknown booking or request"},
        409: {"description": "Conflict with a revision, workflow state, or resource commitment"},
        503: {"description": "Retryable SQLite contention"},
    })

    def run(command, *args):
        if not writes_enabled:
            raise HTTPException(403, {"reason_code": "permission_denied", "message": "This simulation is read-only."})
        try:
            return command(*args)
        except ManagerError as error:
            headers = {"Retry-After": "1"} if error.status == 503 else None
            raise HTTPException(error.status, error.detail, headers=headers) from error

    @router.get("/days/{day}")
    def get_day(day: date):
        with service.store.connection() as connection:
            return service.snapshot(connection, day.isoformat(), service.now())

    @router.put("/warehouses/{day}/roster")
    def roster(day: date, body: Roster, key: RetryKey):
        return run(service.put_roster, day.isoformat(), body, key)

    @router.post("/requests", status_code=201)
    def intake(body: Intake, key: RetryKey):
        return run(service.intake, body, key)

    @router.get("/requests/{request_id}/availability")
    def request_availability(request_id: str, day: Annotated[date | None, Query(alias="date")] = None):
        return run(service.request_availability, request_id, day.isoformat() if day else None)

    @router.post("/requests/{request_id}/decisions")
    def decision(request_id: str, body: Decision, key: RetryKey):
        return run(service.decide, request_id, body, key)

    @router.post("/bookings/{booking_id}/reservation")
    def reservation(booking_id: str, body: Reservation, key: RetryKey):
        return run(service.reserve, booking_id, body, key)

    @router.get("/bookings/{booking_id}/reschedule")
    def reschedule(booking_id: str):
        try:
            return service.reschedule(booking_id)
        except ManagerError as error:
            raise HTTPException(error.status, error.detail) from error

    @router.put("/bookings/{booking_id}/eta")
    def eta(booking_id: str, body: ReportedEta, key: RetryKey):
        return run(service.report_eta, booking_id, body, key)

    @router.post("/bookings/{booking_id}/events")
    def event(booking_id: str, body: ServiceEvent, key: RetryKey):
        return run(service.event, booking_id, body, key)

    @router.post("/bookings/{booking_id}/arrival-now")
    def arrival_now(booking_id: str, body: GateArrival, key: RetryKey):
        return run(service.event, booking_id, body, key)

    @router.post("/warehouses/{week_start}/reserve-pool")
    def reserve_pool(week_start: date, body: staffing.ReservePool, key: RetryKey):
        return run(staffing.book_pool, service, week_start, body, key)

    @router.post("/warehouses/{day}/actuals")
    def correct_actuals(day: date, body: staffing.Actuals, key: RetryKey):
        return run(staffing.correct_actuals, service, day.isoformat(), body, key)

    @router.get("/dispatch/recommendation")
    def recommendation(day: Annotated[date, Query(alias="date")]):
        with service.store.connection() as connection:
            return service.recommend(connection, day.isoformat(), service.now())

    @router.post("/requests/{request_id}/cancel")
    def cancel(request_id: str, body: staffing.Cancel, key: RetryKey):
        return run(staffing.cancel, service, request_id, body, key)

    @router.post("/bookings/{booking_id}/yard-events")
    def yard(booking_id: str, body: staffing.YardEvent, key: RetryKey):
        return run(lambda: service.command("yard", booking_id, body, key,
                   lambda raw: service.booking_scope(raw, booking_id),
                   lambda *args: staffing.yard(*args, body), mapped=True))

    @router.get("/forecasts/{month}")
    def issue(month: str):
        with service.store.engine.connect() as sql:
            try:
                source = staffing.issue_inputs(sql,month,service.now(),service.rules)
            except ValueError as exc:
                raise HTTPException(422, "Use YYYY-MM") from exc
            return dict(staffing.forecast(sql, month, service.now()), source=source)

    @router.post("/forecasts/{month}")
    def publish(month: str, body: staffing.Publish, key: RetryKey):
        if body.service_day.strftime("%Y-%m")!=month:
            raise HTTPException(422,"Mismatched month")
        return run(staffing.publish, service, month, body, key)

    @router.get("/warehouses/{day}/staffing-decisions")
    def review(day: date, phase: str = Query("COMMIT", pattern="^(COMMIT|REVISE)$"),
               absent: int = Query(0, ge=0), offered: int = Query(0, ge=0)):
        with service.store.engine.connect() as sql:
            try:
                return staffing.review(sql, day.isoformat(), service.now(), phase, absent, offered, service.rules)
            except ManagerError as exc:
                raise HTTPException(exc.status, exc.detail) from exc

    @router.post("/warehouses/{day}/staffing-decisions")
    def approve(day: date, body: staffing.Decision, key: RetryKey):
        return run(staffing.approve, service, day.isoformat(), body, key)

    return router
