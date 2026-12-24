import { keepPreviousData, useQuery, type UseQueryResult } from "@tanstack/react-query";
import {
  AlertTriangle,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Inbox,
  ShieldAlert,
  UserCheck,
  Users,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { EmptyState, ErrorState, Kpi, LoadingBlock } from "../../components/ui";
import { api, makeIdempotencyKey } from "../../lib/api";
import {
  addDays,
  formatDayLong,
  formatDayShort,
  humanize,
  mondayOf,
  mytTime,
  vehicleCargoLabel,
  weekRangeLabel,
} from "../../lib/format";
import type { ShiftOrder, ShiftWorkResponse } from "../../lib/schemas";
import { OrderDialog, type Dialog } from "./OrderDialog";
import { useManagerAction, type Notify } from "./useManagerAction";
import { WeekCalendarBoard } from "./WeekCalendarBoard";

type Props = {
  selectedDay: string;
  businessDay: string;
  onSelectDay: (day: string | null) => void;
  shiftQuery: UseQueryResult<ShiftWorkResponse>;
  notify: Notify;
};

export function ShiftPanel({ selectedDay, businessDay, onSelectDay, shiftQuery, notify }: Props) {
  const weekStart = selectedDay ? mondayOf(selectedDay) : "";
  const thisWeek = businessDay ? mondayOf(businessDay) : "";
  const weekQuery = useQuery({
    queryKey: ["shift-week", weekStart],
    queryFn: () => api.getShiftWeek(weekStart),
    enabled: !!weekStart,
    placeholderData: keepPreviousData,
  });

  if (!selectedDay) {
    return (
      <section className="panel">
        <LoadingBlock rows={3} height={60} label="Waiting for the local backend clock…" />
      </section>
    );
  }

  return (
    <>
      <section className="panel week-panel" aria-labelledby="week-title">
        <div className="panel-header">
          <div>
            <h2 id="week-title">Weekly completeness</h2>
            <p>Select a day to open its operations deck below. Browsing the calendar never changes data.</p>
          </div>
          <div className="week-nav">
            <button type="button" className="btn sm" onClick={() => onSelectDay(addDays(selectedDay, -7))}>
              <ChevronLeft size={15} aria-hidden="true" />
              Prev week
            </button>
            <span className="week-label tabular" aria-live="polite">
              {weekRangeLabel(weekStart)}
            </span>
            <button type="button" className="btn sm" onClick={() => onSelectDay(addDays(selectedDay, 7))}>
              Next week
              <ChevronRight size={15} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="btn sm subtle"
              disabled={weekStart === thisWeek && selectedDay === businessDay}
              onClick={() => onSelectDay(null)}
            >
              <CalendarDays size={14} aria-hidden="true" />
              This week
            </button>
          </div>
        </div>

        {weekQuery.isError && !weekQuery.data ? (
          <ErrorState title="Weekly calendar unavailable." error={weekQuery.error} onRetry={() => void weekQuery.refetch()} />
        ) : (
          <div className={weekQuery.isPlaceholderData ? "is-refreshing" : undefined}>
            <WeekCalendarBoard
              week={weekQuery.data}
              isPending={weekQuery.isPending}
              selectedDay={selectedDay}
              onSelectDay={onSelectDay}
            />
          </div>
        )}

        <div className="stage-legend" aria-hidden="true">
          <span><i className="legend-bar expected" />Expected</span>
          <span><i className="legend-bar arrived" />Arrived</span>
          <span><i className="legend-bar checking_putaway" />Check &amp; put-away</span>
          <span><i className="legend-bar completed" />Completed</span>
          <span><i className="legend-bar at-risk" />At risk</span>
        </div>
      </section>

      <DayDeck selectedDay={selectedDay} businessDay={businessDay} shiftQuery={shiftQuery} notify={notify} />
    </>
  );
}

function DayDeck({
  selectedDay,
  businessDay,
  shiftQuery,
  notify,
}: {
  selectedDay: string;
  businessDay: string;
  shiftQuery: UseQueryResult<ShiftWorkResponse>;
  notify: Notify;
}) {
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const { mutate: run, isPending } = useManagerAction(notify);
  const shift = shiftQuery.data?.day === selectedDay ? shiftQuery.data : undefined;
  const latest = shift?.staffing_decisions.at(-1);

  function handleArrived(order: ShiftOrder) {
    if (!shift) return;
    run(async () => {
      await api.recordArrival(order.booking_id, shift.revision, makeIdempotencyKey("arr"));
      return { change: "arrival", text: `Recorded gate arrival for ${order.reference}.` };
    });
  }

  function openReschedule(order: ShiftOrder) {
    run(async () => {
      const { source_revision, alternatives } = await api.getRescheduleOptions(order.booking_id);
      setDialog({ type: "reschedule", order, revision: source_revision, alternatives });
      return {};
    });
  }

  const attendanceRecorded = !!shift && shift.attendance.regular_present + shift.attendance.regular_absent > 0;

  return (
    <section className="panel day-deck" aria-labelledby="deck-title">
      <div className="panel-header">
        <div>
          <h2 id="deck-title" className="tabular">
            {formatDayLong(selectedDay)}
            {selectedDay === businessDay && <span className="badge info">Today</span>}
          </h2>
          <p>Selected day operations deck · live milestones and permitted manager actions.</p>
        </div>
        {shift && (
          <div className="deck-meta">
            {shift.at_risk_count > 0 && (
              <span className="badge err">
                <ShieldAlert size={13} aria-hidden="true" />
                {shift.at_risk_count} at risk
              </span>
            )}
            <span className="badge neutral tabular">Rev {shift.revision}</span>
          </div>
        )}
      </div>

      {shiftQuery.isPending || (!shift && shiftQuery.isFetching) ? (
        <LoadingBlock rows={3} height={64} label="Loading shift…" />
      ) : shiftQuery.isError || !shift ? (
        <ErrorState title="Shift data unavailable." error={shiftQuery.error} onRetry={() => void shiftQuery.refetch()} />
      ) : (
        <>
          <div className="kpi-strip">
            <Kpi
              icon={Users}
              label="Rostered"
              value={`${shift.roster.headcount} workers`}
              sub={`${humanize(shift.roster.source)}${shift.roster.reserve_pool ? ` · ${shift.roster.reserve_pool} reserve pool` : ""}`}
            />
            <Kpi
              icon={ClipboardList}
              label="Applied Staffing"
              value={latest ? `${latest.final ?? latest.applied} workers` : "Pending"}
              sub={latest ? `${latest.policy} · ${humanize(latest.phase)}` : "Awaiting staffing boundary"}
              tone={latest ? "info" : undefined}
            />
            <Kpi
              icon={UserCheck}
              label="Workers Present"
              value={attendanceRecorded ? shift.attendance.regular_present : "—"}
              sub={
                attendanceRecorded
                  ? `${shift.attendance.regular_absent} absent · ${shift.attendance.reserves_offered} reserves`
                  : "Not recorded yet"
              }
            />
            <Kpi
              icon={Inbox}
              label="Inbound Orders / At-Risk"
              value={
                <>
                  {shift.orders.length}
                  <span className="kpi-divider">/</span>
                  <span className={shift.at_risk_count > 0 ? "text-err" : "text-muted"}>{shift.at_risk_count}</span>
                </>
              }
              sub={`${shift.orders.filter((o) => o.stage === "completed").length} completed`}
              tone={shift.at_risk_count > 0 ? "err" : undefined}
            />
          </div>

          {shift.opening_status?.status === "provisional_attendance_pending" && (
            <div className="banner warn">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>
                <strong>Attendance pending:</strong> record today&apos;s workers present in{" "}
                <em>Roster &amp; Staffing</em> to finalise the automatic reserve decision.
              </span>
            </div>
          )}

          {shift.orders.length === 0 ? (
            <EmptyState icon={Inbox} title={`No inbound orders on ${formatDayShort(selectedDay)}.`}>
              Customers can book open future dates; managers can add one via <strong>Manual Booking</strong>.
            </EmptyState>
          ) : (
            <div className="op-list" data-testid="shift-orders-list">
              {shift.orders.map((order) => (
                <OrderCard
                  key={order.booking_id}
                  order={order}
                  busy={isPending}
                  onArrived={() => handleArrived(order)}
                  onComplete={() => setDialog({ type: "complete", order, revision: shift.revision })}
                  onReschedule={() => openReschedule(order)}
                  onCancel={() => setDialog({ type: "cancel", order, revision: shift.revision })}
                />
              ))}
            </div>
          )}
        </>
      )}

      {dialog && (
        <OrderDialog dialog={dialog} selectedDay={selectedDay} notify={notify} close={() => setDialog(null)} />
      )}
    </section>
  );
}

const STAGE_BADGE: Record<ShiftOrder["stage"], { label: string; tone: string }> = {
  expected: { label: "Expected", tone: "info" },
  arrived: { label: "Arrived", tone: "warn" },
  checking_putaway: { label: "Check & put-away", tone: "warn" },
  completed: { label: "Completed", tone: "ok" },
};

function stepsFor(order: ShiftOrder): Array<{ id: ShiftOrder["stage"]; label: string }> {
  const base: Array<{ id: ShiftOrder["stage"]; label: string }> = [
    { id: "expected", label: "Expected" },
    { id: "arrived", label: "Arrived" },
  ];
  if (order.vehicle_type === "container") base.push({ id: "checking_putaway", label: "Put-away" });
  base.push({ id: "completed", label: "Completed" });
  return base;
}

function StageStepper({ order }: { order: ShiftOrder }) {
  const steps = stepsFor(order);
  const current = Math.max(0, steps.findIndex((s) => s.id === order.stage));
  return (
    <ol className="stepper" aria-label={`Stage: ${STAGE_BADGE[order.stage].label}`}>
      {steps.map((s, i) => (
        <li key={s.id} className={i < current ? "done" : i === current ? "current" : undefined}>
          <span className="step-dot" aria-hidden="true" />
          <span className="step-label">{s.label}</span>
        </li>
      ))}
    </ol>
  );
}

function Quantity({ order }: { order: ShiftOrder }) {
  const est = order.estimated_quantity;
  const act = order.actual_quantity;
  const unit = order.actual_unit ?? order.estimated_unit ?? (order.cargo_type === "palletised" ? "pallets" : "cartons");
  if (est == null && act == null) return <span className="text-muted">Unknown</span>;
  const diff = est != null && act != null ? act - est : null;
  return (
    <span className="qty tabular">
      <span>{est != null ? est : "—"} est.</span>
      <span className="qty-sep">→</span>
      <strong>{act != null ? act : "—"}</strong>
      <span className="text-muted"> {unit}</span>
      {diff != null && diff !== 0 && (
        <span className={`variance ${Math.abs(diff) / Math.max(est ?? 1, 1) > 0.1 ? "warn" : "ok"}`}>
          {diff > 0 ? "+" : ""}
          {diff}
        </span>
      )}
    </span>
  );
}

function OrderCard({
  order,
  busy,
  onArrived,
  onComplete,
  onReschedule,
  onCancel,
}: {
  order: ShiftOrder;
  busy: boolean;
  onArrived: () => void;
  onComplete: () => void;
  onReschedule: () => void;
  onCancel: () => void;
}) {
  const badge = STAGE_BADGE[order.stage];
  const completeLabel =
    order.next_complete_stage === "stock_visible" ? "Completed · Stock visible" : "Completed · Unloading";
  const allowed = order.permitted_actions;

  return (
    <article
      className={`op-card stage-${order.stage}${order.at_risk ? " at-risk" : ""}`}
      data-booking-id={order.booking_id}
    >
      <div className="op-main">
        <div className="op-title">
          <strong className="tabular">{order.reference || order.booking_id}</strong>
          <span className="mono-tag">{order.booking_id}</span>
          <span className={`badge ${order.at_risk && order.stage !== "completed" ? "err" : badge.tone}`}>{badge.label}</span>
          {order.urgent && (
            <span className="badge err">
              <Zap size={11} aria-hidden="true" />
              Urgent
            </span>
          )}
        </div>
        <div className="op-sub">
          <span className="op-client">{order.client_name || "Unidentified client"}</span>
          <span className="mini-pill">{vehicleCargoLabel(order.vehicle_format, order.cargo_type)}</span>
          <span className="tabular">
            {humanize(order.arrival_preference)} window{order.eta ? ` · ETA ${mytTime(order.eta)} MYT` : ""}
          </span>
        </div>

        <StageStepper order={order} />

        <div className="op-grid">
          <div className="op-field">
            <span className="op-field-label">Est. vs actual qty</span>
            <Quantity order={order} />
          </div>
          <div className="op-field">
            <span className="op-field-label">Milestones · MYT</span>
            <span className="milestones tabular">
              <span>Gate {mytTime(order.arrived_at)}</span>
              <span>Unloaded {mytTime(order.unloading_finished_at)}</span>
              {order.vehicle_type === "container" && <span>Stock {mytTime(order.stock_visible_at)}</span>}
            </span>
          </div>
          <div className="op-field">
            <span className="op-field-label">CP-SAT stage estimate · MYT</span>
            {order.roster_estimate.length === 0 ? (
              <span className="text-muted">No live estimate</span>
            ) : (
              <span className="timeline tabular">
                {order.roster_estimate.map((step) => (
                  <span key={step.stage} className={`tl-chip ${step.stage}`}>
                    <strong>{step.stage === "unloading" ? "Unload" : "Check/Put-away"}</strong>
                    {mytTime(step.start_at)}–{mytTime(step.finish_at)}
                    <span className="text-muted"> · {step.workers}w</span>
                  </span>
                ))}
              </span>
            )}
          </div>
        </div>

        {order.at_risk && (
          <div className="banner warn op-risk">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>
              <strong>At risk:</strong> {order.at_risk.reason}
              {order.at_risk.earliest_alternative
                ? ` Suggested next slot: ${formatDayLong(order.at_risk.earliest_alternative.day)} (${order.at_risk.earliest_alternative.arrival_preference}).`
                : " No automatic alternative found — review manually."}
            </span>
          </div>
        )}
      </div>

      {/* Strictly the 4 permitted manager order actions only */}
      <div className="op-actions">
        {allowed.includes("arrived") && (
          <button type="button" className="btn sm primary" disabled={busy} onClick={onArrived}>
            Arrived
          </button>
        )}
        {allowed.includes("completed") && (
          <button type="button" className="btn sm primary" disabled={busy} onClick={onComplete}>
            {completeLabel}
          </button>
        )}
        {allowed.includes("reschedule") && (
          <button type="button" className="btn sm" disabled={busy} onClick={onReschedule}>
            Reschedule
          </button>
        )}
        {allowed.includes("cancelled") && (
          <button type="button" className="btn sm danger" disabled={busy} onClick={onCancel}>
            Cancelled
          </button>
        )}
        {allowed.length === 0 && <span className="text-muted op-no-actions">No actions available</span>}
      </div>
    </article>
  );
}
