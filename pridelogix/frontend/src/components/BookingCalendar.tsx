import type { UseQueryResult } from "@tanstack/react-query";
import { AlertTriangle, CalendarDays, ChevronLeft, ChevronRight, PhoneCall, RefreshCw } from "lucide-react";
import type { ArrivalPreference, AvailabilityDay, MonthAvailabilityResponse, VehicleType } from "../lib/schemas";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTH_NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

function monthLabel(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return `${MONTH_NAMES[(m - 1 + 12) % 12]} ${y}`;
}

function leadingEmptyCells(month: string): number {
  const [y, m] = month.split("-").map(Number);
  const jsDay = new Date(Date.UTC(y, m - 1, 1)).getUTCDay(); // 0=Sun..6=Sat
  return (jsDay + 6) % 7; // Monday-first: 0=Mon..6=Sun
}

type Props = {
  viewMonth: string;
  onMonth: (month: string) => void;
  arrivalPreference: ArrivalPreference;
  setArrivalPreference: (preference: ArrivalPreference) => void;
  vehicleType: VehicleType;
  selectedDay: string;
  handleSelectDay: (day: AvailabilityDay) => void;
  availabilityQuery: UseQueryResult<MonthAvailabilityResponse>;
  calendarUnlocked: boolean;
  error?: string;
};

export function BookingCalendar({
  viewMonth, onMonth, arrivalPreference, setArrivalPreference, vehicleType,
  selectedDay, handleSelectDay, availabilityQuery, calendarUnlocked, error,
}: Props) {
  const selectedDayInfo = availabilityQuery.data?.days.find((day) => day.day === selectedDay);
  return (
    <section className="panel" aria-labelledby="step2-title">
      <div className="step-heading">
        <span className="step-num">2</span>
        <h2 id="step2-title">Pick a day</h2>
      </div>

      {!calendarUnlocked ? (
        <div className="banner info" style={{ marginBottom: 0 }}>
          <CalendarDays size={18} aria-hidden="true" />
          <span>Select both cargo type and vehicle type above to check live open dates.</span>
        </div>
      ) : (
        <>
          <div className="cal-toolbar">
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <button
                type="button"
                className="btn sm"
                aria-label="Previous month"
                onClick={() => onMonth(shiftMonth(viewMonth, -1))}
              >
                <ChevronLeft size={16} aria-hidden="true" />
                Prev
              </button>
              <span className="cal-month-title tabular">{monthLabel(viewMonth)}</span>
              <button
                type="button"
                className="btn sm"
                aria-label="Next month"
                onClick={() => onMonth(shiftMonth(viewMonth, 1))}
              >
                Next
                <ChevronRight size={16} aria-hidden="true" />
              </button>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <span className="badge info tabular">
                Limit: {availabilityQuery.data?.daily_limit ?? (vehicleType === "lorry" ? 5 : 3)}{" "}
                {vehicleType === "lorry" ? "lorries" : "containers"}/day
              </span>
              <label style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                Window:{" "}
                <select
                  aria-label="Arrival preference for calendar check"
                  value={arrivalPreference}
                  onChange={(e) => setArrivalPreference(e.target.value as ArrivalPreference)}
                  style={{ minHeight: 32, padding: "0 8px", marginLeft: 4 }}
                >
                  <option value="not_sure">Not sure</option>
                  <option value="morning">Morning</option>
                  <option value="afternoon">Afternoon</option>
                </select>
              </label>
            </div>
          </div>

          {availabilityQuery.isPending ? (
            <div style={{ display: "grid", gap: 8, padding: "12px 0" }}>
              <div className="skeleton" style={{ height: 42 }} />
              <div className="skeleton" style={{ height: 42 }} />
              <div className="skeleton" style={{ height: 42 }} />
            </div>
          ) : availabilityQuery.isError ? (
            <div className="banner err" role="alert">
              <AlertTriangle size={18} aria-hidden="true" />
              <div>
                {availabilityQuery.error.message}{" "}
                <button
                  type="button"
                  className="btn sm"
                  style={{ marginLeft: 8 }}
                  onClick={() => void availabilityQuery.refetch()}
                >
                  <RefreshCw size={13} aria-hidden="true" />
                  Retry
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="cal-weekdays" aria-hidden="true">
                {WEEKDAYS.map((w) => (
                  <span key={w}>{w}</span>
                ))}
              </div>
              <div className="cal-grid" role="grid" aria-label={`Availability for ${monthLabel(viewMonth)}`}>
                {Array.from({ length: leadingEmptyCells(viewMonth) }).map((_, i) => (
                  <div key={`pad-${i}`} className="cal-cell empty" aria-hidden="true" />
                ))}
                {availabilityQuery.data.days.map((d) => {
                  const isSel = selectedDay === d.day;
                  const isAvail = d.state === "available";
                  const isLast = isAvail && d.places_left === 1;
                  const dayNum = Number(d.day.slice(8, 10));
                  const tag =
                    d.state === "closed"
                      ? "Closed"
                      : d.state === "past"
                        ? "Past"
                        : d.state === "today"
                          ? "Today"
                          : d.state === "full"
                            ? "Full"
                            : d.state === "unverified"
                              ? "Unavailable"
                              : `${d.places_left} left`;
                  const cls = [
                    "cal-cell",
                    isSel
                      ? "selected"
                      : isLast
                        ? "last-place"
                        : d.state === "available"
                          ? "available"
                          : d.state,
                  ].join(" ");
                  return (
                    <button
                      key={d.day}
                      type="button"
                      className={cls}
                      disabled={!isAvail}
                      data-date={d.day}
                      data-state={d.state}
                      aria-pressed={isSel}
                      aria-label={`${d.day}, ${tag}${isAvail ? `, ${d.notice_surcharge_pct}% notice handling guidance` : ""}`}
                      onClick={() => handleSelectDay(d)}
                    >
                      <span className="day-num">{dayNum}</span>
                      <span className="day-tag">{tag}</span>
                    </button>
                  );
                })}
              </div>

              <div className="cal-legend">
                <span className="legend-item">
                  <span className="swatch available" /> Available
                </span>
                <span className="legend-item">
                  <span className="swatch last" /> 1 left
                </span>
                <span className="legend-item">
                  <span className="swatch full" /> Full
                </span>
                <span className="legend-item">
                  <span className="swatch closed" /> Closed / Today / Past
                </span>
              </div>

              <div className="banner warn" style={{ marginTop: 12, marginBottom: 0 }}>
                <PhoneCall size={17} aria-hidden="true" />
                <div>
                  <strong>Short-notice handling guidance:</strong> 50% (same or 1 open day),
                  30% (2 open days), 20% (3 open days), 10% (4 open days), 0% (5+ open days).
                  Online bookings start from tomorrow in Malaysia time; call the warehouse
                  desk for urgent same-day slots.
                  {selectedDayInfo && (
                    <div style={{ marginTop: 4 }} className="tabular">
                      Selected <strong>{selectedDayInfo.day}</strong> · Guidance rate:{" "}
                      <strong>{selectedDayInfo.notice_surcharge_pct}%</strong>
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </>
      )}
      {error && <div className="field-err" style={{ marginTop: 8 }}>{error}</div>}
    </section>
  );
}
