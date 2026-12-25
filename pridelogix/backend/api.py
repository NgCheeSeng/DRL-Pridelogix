"""FastAPI router for unified inbound booking, availability, real-time sync, roster overrides,
two-stage completion, cross-day rescheduling, manager outlook, and customer match reviews."""
from __future__ import annotations

from datetime import date
from functools import partial
from pathlib import Path
from typing import Annotated, Callable, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from pridelogix.backend.clock_engine import drain_due_events
from pridelogix.backend.history.runtime import read_runtime_status
from pridelogix.backend.crew_scheduler import make_outlook_feasibility_callback
from pridelogix.backend.forecasting import manager_outlook, publish_causal_monthly_forecasts
from .capacity import get_month_availability
from .completion import complete_booking_stage
from .contracts import (
    ActivateModelCommand,
    ClientAliasCreate,
    ClientMergeCommand,
    ClientProfileUpdate,
    Command,
    CompleteStageCommand,
    CustomerBookingRequest,
    CustomerMatchDecision,
    CustomerMatchGroupDecision,
    DailyAttendanceUpdate,
    DateRosterOverride,
    NextWeekRosterUpdate,
    RescheduleCommand,
    RestoreBackupCommand,
    StaffingOverrideCommand,
    WeeklyRosterUpdate,
)
from .customers import (
    add_client_alias,
    delete_client_alias,
    get_client_detail,
    list_clients,
    list_customer_matches,
    merge_clients,
    resolve_customer_match,
    resolve_customer_match_group,
    update_client_profile,
)
from .operations import submit_customer_booking
from .reschedule import commit_reschedule, preview_reschedule_options
from .roster import (
    apply_staffing_override,
    change_roster_override,
    get_weekly_roster,
    record_daily_attendance,
    set_week_fixed_roster,
    set_weekly_roster,
)
from .shifts import shift_work_projection, week_shift_projection
from pridelogix.backend.system_service import (
    activate_model,
    create_local_backup,
    delete_model_bundle,
    ensure_blank_template,
    get_system_status,
    import_history_bytes,
    import_history_file,
    install_model_bundle_bytes,
    list_installed_models,
    list_local_backups,
    resolve_local_backup_path,
    restore_database_from_bytes,
    restore_database_from_file,
)
from website_deployment.manager_service import ManagerService


class ImportHistoryPathRequest(Command):
    source_path: str = Field(min_length=1)


def _history_response(importer: Callable[[], dict]) -> dict:
    try:
        result = importer()
    except (ValueError, OSError) as error:
        raise HTTPException(422, {"reason_code": "invalid_history", "message": str(error)}) from error
    if result["status"] == "invalid":
        raise HTTPException(422, {
            "reason_code": "invalid_history",
            "message": result.get("hint") or "History source failed validation",
            "validation": result["validation"],
        })
    return result


RetryKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
]

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_loopback_origin(request: Request) -> None:
    """Reject unexpected cross-origin browser requests on the local loopback API."""
    origin = request.headers.get("origin")
    if not origin:
        return
    parsed = urlparse(origin)
    if (parsed.hostname not in ALLOWED_LOOPBACK_HOSTS or parsed.scheme != request.url.scheme
            or parsed.netloc.lower() != request.url.netloc.lower()):
        raise HTTPException(
            403,
            {"reason_code": "forbidden_origin", "message": f"Cross-origin requests from {origin!r} are blocked on local loopback."},
        )


def operations_router(
    service: ManagerService,
    *,
    writes_enabled: bool = True,
    instance_id: str | None = None,
    shutdown_hook: Callable[[], None] | None = None,
) -> APIRouter:
    db_path = service.store.db

    def require_writable(request: Request) -> None:
        if not writes_enabled and request.method not in {"GET", "HEAD", "OPTIONS"}:
            raise HTTPException(403, {"reason_code": "permission_denied", "message": "This simulation is read-only."})

    router = APIRouter(prefix="/api/v1", tags=["Operations"], dependencies=[Depends(require_writable)])

    @router.get("/availability")
    def availability(
        month: str = Query(..., pattern=r"^[1-9]\d{3}-(?:0[1-9]|1[0-2])$"),
        vehicle_type: Literal["container", "lorry"] = "container",
        vehicle_format: Literal["20ft", "40ft", "40ft_high_cube", "truck_lorry"] = "40ft",
        cargo_type: Literal["palletised", "loose"] = "loose",
        arrival_preference: Literal["not_sure", "morning", "afternoon"] = "not_sure",
    ):
        return get_month_availability(
            db_path,
            service.now(),
            month=month,
            vehicle_type=vehicle_type,
            vehicle_format=vehicle_format,
            cargo_type=cargo_type,
            arrival_preference=arrival_preference,
        )

    @router.post("/bookings", status_code=201)
    def create_booking(body: CustomerBookingRequest, key: RetryKey):
        return submit_customer_booking(db_path, body, key, service.now())

    @router.get("/changes")
    def changes():
        return read_runtime_status(db_path, service.now())

    @router.post("/clock/refresh")
    def refresh_clock():
        return drain_due_events(db_path, service.now())

    @router.get("/shifts/week")
    def get_shift_week(start: date | None = Query(None)):
        return week_shift_projection(db_path, start or service.now().date(), service.now())

    @router.get("/shifts/{day}")
    def get_shift(day: date):
        return shift_work_projection(db_path, day, service.now())

    @router.get("/roster/weekly")
    def read_weekly_roster():
        return get_weekly_roster(db_path, service.now())

    @router.put("/roster/weekly")
    def put_weekly_roster(body: WeeklyRosterUpdate):
        return set_weekly_roster(db_path, body, service.now())

    @router.put("/roster/week/{week_start}")
    def put_week_fixed_roster(week_start: date, body: NextWeekRosterUpdate):
        return set_week_fixed_roster(db_path, week_start, body, service.now())

    @router.post("/warehouses/{day}/attendance")
    def post_attendance(day: date, body: DailyAttendanceUpdate):
        return record_daily_attendance(db_path, day, body, service.now())

    @router.post("/warehouses/{day}/staffing-override")
    def post_staffing_override(day: date, body: StaffingOverrideCommand):
        return apply_staffing_override(db_path, day, body, service.now())

    @router.put("/warehouses/{day}/roster-override")
    def put_override(day: date, body: DateRosterOverride):
        return change_roster_override(db_path, day, body, service.now())

    @router.delete("/warehouses/{day}/roster-override")
    @router.delete("/warehouses/{day}/roster")
    def del_override(day: date):
        return change_roster_override(db_path, day, None, service.now())

    @router.post("/bookings/{booking_id}/complete")
    def complete_stage(booking_id: str, body: CompleteStageCommand, key: RetryKey):
        return complete_booking_stage(db_path, booking_id, body, key, service.now())

    @router.get("/bookings/{booking_id}/reschedule-options")
    def reschedule_options(booking_id: str):
        return preview_reschedule_options(db_path, booking_id, service.now())

    @router.post("/bookings/{booking_id}/reschedule")
    def apply_reschedule(booking_id: str, body: RescheduleCommand, key: RetryKey):
        return commit_reschedule(db_path, booking_id, body, key, service.now())

    @router.get("/outlook")
    def outlook():
        cb = make_outlook_feasibility_callback()
        return manager_outlook(db_path, service.now(), feasibility_fn=cb, persist=False)

    @router.get("/clients")
    def clients_list():
        return list_clients(db_path, service.now())

    @router.post("/clients/merge")
    def clients_merge(body: ClientMergeCommand):
        return merge_clients(db_path, body, service.now())

    @router.get("/clients/{customer_id}")
    def client_detail(customer_id: str):
        return get_client_detail(db_path, customer_id, service.now())

    @router.patch("/clients/{customer_id}")
    def client_update(customer_id: str, body: ClientProfileUpdate):
        return update_client_profile(db_path, customer_id, body, service.now())

    @router.post("/clients/{customer_id}/aliases", status_code=201)
    def client_alias_add(customer_id: str, body: ClientAliasCreate):
        return add_client_alias(db_path, customer_id, body, service.now())

    @router.delete("/clients/{customer_id}/aliases/{alias_id}")
    def client_alias_delete(customer_id: str, alias_id: int):
        return delete_client_alias(db_path, customer_id, alias_id, service.now())

    @router.get("/customer-matches")
    def customer_matches():
        return list_customer_matches(db_path)

    @router.post("/customer-matches/resolve-group")
    def decide_customer_match_group(body: CustomerMatchGroupDecision):
        return resolve_customer_match_group(db_path, body, service.now())

    @router.post("/customer-matches/{review_id}")
    def decide_customer_match(review_id: str, body: CustomerMatchDecision):
        return resolve_customer_match(db_path, review_id, body, service.now())

    @router.get("/system/identity")
    def system_identity():
        return {"app_name": "PrideLogix", "instance_id": instance_id, "db_path": str(db_path.resolve())}

    @router.get("/system/status")
    def system_status():
        return get_system_status(
            db_path,
            service.now(),
            writes_enabled=writes_enabled,
            instance_id=instance_id,
            can_shutdown=shutdown_hook is not None,
        )

    @router.post("/system/backup")
    def system_backup():
        return create_local_backup(db_path)

    @router.get("/system/backups")
    def system_backups():
        return list_local_backups(db_path)

    @router.post("/system/backups/restore")
    async def system_backup_restore(body: RestoreBackupCommand):
        def _restore():
            try:
                source = resolve_local_backup_path(db_path, body.filename)
                return restore_database_from_file(db_path, source, service.now(), source_label=source.name)
            except (ValueError, OSError) as error:
                raise HTTPException(422, {"reason_code": "invalid_backup", "message": str(error)}) from error

        return await run_in_threadpool(_restore)

    @router.post("/system/backups/restore-upload")
    async def system_backup_restore_upload(request: Request):
        filename = request.headers.get("x-filename", "backup.sqlite")
        data = await request.body()
        if not data:
            raise HTTPException(422, {"reason_code": "empty_upload", "message": "No SQLite backup bytes received."})

        def _restore_upload():
            try:
                return restore_database_from_bytes(db_path, filename, data, service.now())
            except (ValueError, OSError) as error:
                raise HTTPException(422, {"reason_code": "invalid_backup", "message": str(error)}) from error

        return await run_in_threadpool(_restore_upload)

    @router.get("/system/backups/{filename}/download")
    def system_backup_download(filename: str):
        try:
            target = resolve_local_backup_path(db_path, filename)
        except ValueError as error:
            raise HTTPException(404, {"reason_code": "backup_not_found", "message": str(error)}) from error
        return FileResponse(
            target,
            media_type="application/vnd.sqlite3",
            filename=target.name,
        )

    @router.post("/system/import-history")
    def system_import_path(body: ImportHistoryPathRequest):
        return _history_response(partial(import_history_file, db_path, Path(body.source_path), service.now()))

    @router.post("/system/import-history-upload")
    async def system_import_upload(request: Request):
        filename = request.headers.get("x-filename", "history.sqlite")
        data = await request.body()
        if not data:
            raise HTTPException(422, {"reason_code": "empty_upload", "message": "No SQLite file bytes received"})
        upload = partial(import_history_bytes, db_path, filename, data, service.now())
        return await run_in_threadpool(_history_response, upload)

    @router.get("/system/template")
    def system_template():
        tpl = ensure_blank_template(db_path)
        return FileResponse(
            tpl,
            media_type="application/vnd.sqlite3",
            filename="PrideLogix-operations-log-template.sqlite",
        )

    @router.post("/system/refresh-forecast")
    def system_refresh_forecast():
        published = publish_causal_monthly_forecasts(db_path, service.now(), months_ahead=2)
        refreshed = drain_due_events(db_path, service.now())
        return {
            "published": published,
            "actions_taken": refreshed["actions_taken"],
            "change_version": refreshed["status"]["change_version"],
        }

    @router.get("/system/models")
    def system_models():
        return list_installed_models(db_path)

    @router.post("/system/models/upload", status_code=201)
    async def system_models_upload(request: Request):
        filename = request.headers.get("x-filename", "model.zip")
        data = await request.body()
        if not data:
            raise HTTPException(422, {"reason_code": "empty_upload", "message": "No model archive bytes received."})

        def _install():
            try:
                return install_model_bundle_bytes(db_path, filename, data, service.now())
            except (ValueError, OSError) as error:
                raise HTTPException(422, {"reason_code": "invalid_model_bundle", "message": str(error)}) from error

        return await run_in_threadpool(_install)

    @router.post("/system/models/activate")
    async def system_models_activate(body: ActivateModelCommand):
        def _activate():
            try:
                return activate_model(db_path, body.bundle_id, body.selector, service.now())
            except (ValueError, OSError) as error:
                raise HTTPException(422, {"reason_code": "invalid_model_activation", "message": str(error)}) from error

        return await run_in_threadpool(_activate)

    @router.delete("/system/models/{bundle_id}")
    def system_models_delete(bundle_id: str):
        try:
            return delete_model_bundle(db_path, bundle_id, service.now())
        except ValueError as error:
            raise HTTPException(422, {"reason_code": "invalid_model_delete", "message": str(error)}) from error

    @router.post("/system/shutdown")
    def system_shutdown():
        if shutdown_hook is None:
            raise HTTPException(409, {"reason_code": "unsupported", "message": "Shutdown is only available in desktop packaged mode."})
        shutdown_hook()
        return {"status": "shutting_down"}

    return router
