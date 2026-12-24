import { AlertTriangle, CheckCircle2, Moon, Zap } from "lucide-react";
import { formatDayShort, vehicleCargoLabel } from "../../lib/format";
import type { WeekShiftDaySummary, WeekShiftOrderSummary, WeekShiftResponse } from "../../lib/schemas";

const MAX_CARDS = 4;

const STAGE_LABEL: Record<WeekShiftOrderSummary["stage"], string> = {
  expected: "Expected",
  arrived: "Arrived",
  checking_putaway: "Put-away",
  completed: "Done",
};

type Props = {
  week?: WeekShiftResponse;
  isPending: boolean;
  selectedDay: string;
  onSelectDay: (day: string) => void;
};

/** Side-effect-free Mon–Sat completeness calendar. Clicking a day only changes the selected detail view. */
export function WeekCalendarBoard({ week, isPending, selectedDay, onSelectDay }: Props) {
  if (isPending || !week) {
    return (
      <div className="week-grid" role="status" aria-label="Loading week">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="day-col skeleton-col">
            <div className="skeleton" style={{ height: 34 }} />
            <div className="skeleton" style={{ height: 8, marginTop: 12 }} />
            <div className="skeleton" style={{ height: 40, marginTop: 14 }} />
            <div className="skeleton" style={{ height: 40, marginTop: 8 }} />
          </div>
        ))}
        <div className="day-col sun-col skeleton-col" />
      </div>
    );
  }

  return (
    <div className="week-grid" role="group" aria-label={`Week of ${week.week_start}`}>
      {week.days.map((d) =>
        d.closed && d.weekday === "Sun" ? (
          <SundayStrip key={d.day} day={d} />
        ) : (
          <DayColumn key={d.day} day={d} selected={d.day === selectedDay} onSelect={() => onSelectDay(d.day)} />
        )
      )}
    </div>
  );
}

function SundayStrip({ day }: { day: WeekShiftDaySummary }) {
  return (
    <div className="day-col sun-col" aria-label={`${day.weekday} ${day.day} closed`}>
      <span className="sun-label">
        <Moon size={13} aria-hidden="true" />
        <span className="tabular">Sun {formatDayShort(day.day)}</span>
        <span>Closed</span>
      </span>
    </div>
  );
}

function dayStatus(d: WeekShiftDaySummary): { label: string; tone: string } | null {
  const c = d.completeness;
  if (d.closed) return { label: "Closed", tone: "neutral" };
  if (c.at_risk > 0) return { label: "At Risk", tone: "err" };
  if (c.total > 0 && c.completed === c.total) return { label: "All Done", tone: "ok" };
  return null;
}

function DayColumn({ day, selected, onSelect }: { day: WeekShiftDaySummary; selected: boolean; onSelect: () => void }) {
  const c = day.completeness;
  const status = dayStatus(day);
  const pct = (n: number) => (c.total > 0 ? `${(n / c.total) * 100}%` : "0%");
  const [dayNum, month] = formatDayShort(day.day).split(" ");
  const extra = day.orders.length - MAX_CARDS;

  return (
    <button
      type="button"
      className={`day-col${selected ? " selected" : ""}${day.is_today ? " today" : ""}${day.closed ? " closed" : ""}`}
      aria-pressed={selected}
      aria-label={`${day.weekday} ${day.day}: ${c.completed} of ${c.total} done${c.at_risk ? `, ${c.at_risk} at risk` : ""}`}
      onClick={onSelect}
    >
      <span className="day-head">
        <span className="day-date">
          <span className="day-wd">{day.weekday}</span>
          <span className="day-num tabular">{dayNum}</span>
          <span className="day-mo">{month}</span>
        </span>
        <span className="day-badges">
          {day.is_today && <span className="badge info">Today</span>}
          {status && (
            <span className={`badge ${status.tone}`}>
              {status.tone === "err" && <AlertTriangle size={11} aria-hidden="true" />}
              {status.tone === "ok" && <CheckCircle2 size={11} aria-hidden="true" />}
              {status.label}
            </span>
          )}
        </span>
      </span>

      {day.closed ? (
        <span className="day-closed-note">No inbound bookings — warehouse closed.</span>
      ) : (
        <>
          <span className="day-progress">
            <span className="progress-track" aria-hidden="true">
              <span className="seg done" style={{ width: pct(c.completed) }} />
              <span className="seg active" style={{ width: pct(c.active) }} />
            </span>
            <span className="progress-frac tabular">
              {c.total === 0 ? "No orders" : `${c.completed} / ${c.total} done`}
            </span>
          </span>

          <span className="stage-counters tabular">
            <span title="Expected (not yet arrived)">
              <i className="dot expected" aria-hidden="true" />
              {c.expected} Exp
            </span>
            <span title="Active (arrived / put-away)">
              <i className="dot active" aria-hidden="true" />
              {c.active} Act
            </span>
            <span title="Completed">
              <i className="dot done" aria-hidden="true" />
              {c.completed} Done
            </span>
          </span>

          <span className={`staff-chip tabular${day.applied_workers == null ? " pending" : ""}`}>
            {day.applied_workers == null
              ? `Pending · cap ${day.roster_headcount}`
              : `${day.applied_workers}/${day.roster_headcount} staff${day.policy ? ` · ${day.policy}` : ""}`}
          </span>

          <span className="day-orders">
            {day.orders.slice(0, MAX_CARDS).map((o) => (
              <span
                key={o.booking_id}
                className={`mini-card stage-${o.stage}${o.at_risk ? " at-risk" : ""}`}
                title={`${o.reference} · ${o.client_name} · ${STAGE_LABEL[o.stage]}`}
              >
                <span className="mini-top">
                  <span className="mini-ref tabular">{o.reference}</span>
                  {o.at_risk && <AlertTriangle size={12} className="mini-warn" aria-label="At risk" />}
                  {o.urgent && <Zap size={12} className="mini-urgent" aria-label="Urgent" />}
                </span>
                <span className="mini-bottom">
                  <span className="mini-pill">{vehicleCargoLabel(o.vehicle_format, o.cargo_type)}</span>
                  <span className="mini-stage">{STAGE_LABEL[o.stage]}</span>
                </span>
              </span>
            ))}
            {extra > 0 && <span className="mini-more tabular">+{extra} more</span>}
          </span>
        </>
      )}
    </button>
  );
}
