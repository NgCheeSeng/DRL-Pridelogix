import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { CalendarClock, ChevronLeft, ChevronRight, History, Pin, RotateCcw, Save, UserCheck, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui";
import { api } from "../../lib/api";
import { addDays, formatDayLong, humanize, mytDateTime, weekRangeLabel } from "../../lib/format";
import type { ShiftWorkResponse, WeeklyRosterDay, WeeklyRosterResponse } from "../../lib/schemas";
import { useManagerAction, type Notify } from "./useManagerAction";

type Props = {
  selectedDay: string;
  businessDay: string;
  onSelectDay: (day: string | null) => void;
  shiftQuery: UseQueryResult<ShiftWorkResponse>;
  notify: Notify;
};

const MAX_CREW = 32;

/** "7" → 7; rejects blanks, decimals and values outside 0..32. */
function toCount(raw: string): number | null {
  if (!/^\d{1,2}$/.test(raw.trim())) return null;
  const n = Number(raw);
  return n >= 0 && n <= MAX_CREW ? n : null;
}

function CountInput({
  id,
  label,
  value,
  onChange,
  hint,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  hint?: string;
}) {
  const invalid = value !== "" && toCount(value) === null;
  return (
    <div className="field count-field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        inputMode="numeric"
        min={0}
        max={MAX_CREW}
        step={1}
        className="tabular"
        value={value}
        aria-invalid={invalid || undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {invalid ? <span className="field-err">0–{MAX_CREW}</span> : hint ? <span className="field-hint">{hint}</span> : null}
    </div>
  );
}

export function RosterPanel({ selectedDay, businessDay, onSelectDay, shiftQuery, notify }: Props) {
  const weekly = useQuery({ queryKey: ["weekly-roster"], queryFn: api.getWeeklyRoster });
  const shift = shiftQuery.data?.day === selectedDay ? shiftQuery.data : undefined;
  const latest = shift?.staffing_decisions.at(-1);

  if (!selectedDay) {
    return (
      <section className="panel">
        <LoadingBlock rows={2} height={60} label="Waiting for the local backend clock…" />
      </section>
    );
  }

  return (
    <>
      <div className="day-toolbar">
        <span className="day-toolbar-label">Selected day</span>
        <div className="day-toolbar-picker">
          <button type="button" className="icon-btn bordered" aria-label="Previous day" onClick={() => onSelectDay(addDays(selectedDay, -1))}>
            <ChevronLeft size={15} aria-hidden="true" />
          </button>
          <input
            type="date"
            aria-label="Select service date"
            className="tabular date-input"
            value={selectedDay}
            onChange={(e) => e.target.value && onSelectDay(e.target.value)}
          />
          <button type="button" className="icon-btn bordered" aria-label="Next day" onClick={() => onSelectDay(addDays(selectedDay, 1))}>
            <ChevronRight size={15} aria-hidden="true" />
          </button>
          {selectedDay !== businessDay && (
            <button type="button" className="btn sm subtle" onClick={() => onSelectDay(null)}>
              Today
            </button>
          )}
        </div>
        <span className="day-toolbar-name tabular">{formatDayLong(selectedDay)}</span>
        {shift && (
          <span className="day-toolbar-chips">
            <span className="badge neutral tabular">
              Roster {shift.roster.headcount} · {humanize(shift.roster.source)}
            </span>
            <span className={`badge ${latest ? "info" : "neutral"} tabular`}>
              {latest ? `Applied ${latest.final ?? latest.applied} · ${latest.policy}` : "Staffing pending"}
            </span>
          </span>
        )}
      </div>

      <div className="roster-grid">
        <section className="panel roster-card" aria-labelledby="fixed-roster-title">
          <div className="card-head">
            <span className="card-icon" aria-hidden="true">
              <CalendarClock size={16} />
            </span>
            <div>
              <h2 id="fixed-roster-title">Next week fixed crew</h2>
              <p>
                {weekly.data
                  ? `Applies Mon–Sat ${weekRangeLabel(weekly.data.next_week_start)} · Sunday stays closed.`
                  : "Fixed Mon–Sat headcounts and reserve pool for next week."}
              </p>
            </div>
          </div>

          {weekly.isPending ? (
            <LoadingBlock rows={2} height={40} />
          ) : weekly.isError ? (
            <ErrorState title="Weekly roster unavailable." error={weekly.error} onRetry={() => void weekly.refetch()} />
          ) : (
            <NextWeekForm
              key={`${weekly.data.next_week_start}-${weekly.data.next_week_reserve_pool}`}
              data={weekly.data}
              notify={notify}
            />
          )}

          <hr className="card-divider" />

          {shift ? (
            <DayOverrideForm key={`${selectedDay}-${shift.revision}`} day={selectedDay} shift={shift} notify={notify} />
          ) : shiftQuery.isError ? (
            <ErrorState title="Shift unavailable for this day." error={shiftQuery.error} onRetry={() => void shiftQuery.refetch()} />
          ) : (
            <LoadingBlock rows={1} height={40} />
          )}

          {weekly.data && <WeeklyDefaults key={JSON.stringify(weekly.data.days)} days={weekly.data.days} notify={notify} />}
        </section>

        <section className="panel roster-card" aria-labelledby="attendance-title">
          <div className="card-head">
            <span className="card-icon" aria-hidden="true">
              <UserCheck size={16} />
            </span>
            <div>
              <h2 id="attendance-title">Attendance · {formatDayLong(selectedDay)}</h2>
              <p>Enter headcounts only — absences are derived automatically and the shift plan recalculates.</p>
            </div>
          </div>

          {shift ? (
            <AttendanceForms
              key={`${selectedDay}-${shift.revision}-${shift.attendance.regular_present}-${shift.attendance.reserves_offered}`}
              day={selectedDay}
              shift={shift}
              notify={notify}
            />
          ) : shiftQuery.isError ? (
            <ErrorState title="Shift unavailable for this day." error={shiftQuery.error} onRetry={() => void shiftQuery.refetch()} />
          ) : (
            <LoadingBlock rows={2} height={44} />
          )}
        </section>
      </div>

      <section className="panel" aria-labelledby="decision-title">
        <div className="panel-header compact">
          <div>
            <h2 id="decision-title">
              <History size={16} aria-hidden="true" className="h-icon" />
              Staffing decision history
            </h2>
            <p>Every automatic and manual staffing revision for {formatDayLong(selectedDay)}.</p>
          </div>
        </div>
        {!shift ? (
          shiftQuery.isError ? (
            <ErrorState error={shiftQuery.error} onRetry={() => void shiftQuery.refetch()} />
          ) : (
            <LoadingBlock rows={2} height={32} />
          )
        ) : shift.staffing_decisions.length === 0 ? (
          <EmptyState icon={History} title="No staffing decisions recorded for this day yet.">
            PPO+ / CP-SAT decisions appear here once the staffing boundary is reached or a manager pins an override.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data-table dense tabular">
              <thead>
                <tr>
                  <th>Rev</th>
                  <th>Phase</th>
                  <th>Policy</th>
                  <th className="num">Cap</th>
                  <th className="num">PPO+ Rec</th>
                  <th className="num">Applied</th>
                  <th className="num">Present</th>
                  <th>Reason</th>
                  <th>Recorded · MYT</th>
                </tr>
              </thead>
              <tbody>
                {[...shift.staffing_decisions].reverse().map((d) => (
                  <tr key={`${d.phase}-${d.revision}-${d.recorded_at}`}>
                    <td>{d.revision}</td>
                    <td>{humanize(d.phase)}</td>
                    <td>
                      <span className={`badge ${d.policy === "PPO+" ? "ok" : d.policy.toLowerCase().includes("manager") ? "warn" : "info"}`}>
                        {d.policy}
                      </span>
                    </td>
                    <td className="num">{d.cap}</td>
                    <td className="num">{d.recommended ?? "—"}</td>
                    <td className="num">
                      <strong>{d.final ?? d.applied}</strong>
                    </td>
                    <td className="num" title={d.absent != null ? `${d.absent} absent · ${d.offered ?? 0} reserves offered` : undefined}>
                      {d.absent != null ? Math.max(0, d.cap - d.absent) : "—"}
                    </td>
                    <td className="reason-cell">{d.reason || "—"}</td>
                    <td className="nowrap">{mytDateTime(d.recorded_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function NextWeekForm({ data, notify }: { data: WeeklyRosterResponse; notify: Notify }) {
  const { mutate: run, isPending } = useManagerAction(notify);
  const [monFri, setMonFri] = useState(String(data.days[0]?.headcount ?? 7));
  const [sat, setSat] = useState(String(data.days[5]?.headcount ?? 5));
  const [reserve, setReserve] = useState(String(data.next_week_reserve_pool ?? 0));
  const values = [toCount(monFri), toCount(sat), toCount(reserve)];
  const valid = values.every((v) => v !== null);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!valid) return;
    const [mf, st, rp] = values as number[];
    run(async () => {
      const res = await api.putWeekRoster(data.next_week_start, {
        mon_fri_headcount: mf,
        saturday_headcount: st,
        reserve_pool: rp,
        reason: "Next week fixed roster",
      });
      const risks = res.at_risk_bookings.length;
      const promoted = res.promoted_waitlist.length;
      const extras = [
        promoted ? `${promoted} waitlisted order(s) promoted` : null,
        risks ? `${risks} order(s) flagged at risk` : null,
      ].filter(Boolean);
      return {
        warning: risks > 0,
        change: "week-roster",
        text: `Saved next week roster: ${mf} Mon–Fri · ${st} Sat · ${rp} reserve.${extras.length ? ` ${extras.join(" · ")}.` : ""}`,
      };
    });
  }

  return (
    <form className="inline-form" onSubmit={submit}>
      <CountInput id="nw-monfri" label="Mon–Fri fixed crew" value={monFri} onChange={setMonFri} />
      <CountInput id="nw-sat" label="Saturday crew" value={sat} onChange={setSat} />
      <CountInput id="nw-reserve" label="Next week reserve pool" value={reserve} onChange={setReserve} />
      <button type="submit" className="btn primary" disabled={isPending || !valid}>
        <Save size={14} aria-hidden="true" />
        Save Next Week Roster
      </button>
    </form>
  );
}

function DayOverrideForm({ day, shift, notify }: { day: string; shift: ShiftWorkResponse; notify: Notify }) {
  const { mutate: run, isPending } = useManagerAction(notify);
  const [count, setCount] = useState(String(shift.roster.headcount));
  const [reason, setReason] = useState("");
  const parsed = toCount(count);
  const isOverride = shift.roster.source.includes("override");

  function submit(e: FormEvent) {
    e.preventDefault();
    if (parsed === null) return;
    run(async () => {
      const result = await api.putRosterOverride(day, parsed, reason.trim() || "Date override", shift.revision);
      const risks = result.at_risk_bookings.length;
      const summary =
        parsed === 0
          ? `Closed bookings for ${formatDayLong(day)} (0 workers).`
          : `Saved ${parsed}-worker override for ${formatDayLong(day)}.`;
      setReason("");
      return {
        warning: risks > 0,
        text: risks ? `${summary} ${risks} confirmed order(s) flagged at risk — review in Shift Work.` : summary,
        change: "roster-override",
      };
    });
  }

  const restore = () =>
    run(async () => {
      const result = await api.deleteRosterOverride(day);
      return { text: `Restored default roster for ${formatDayLong(day)} (${result.headcount} workers).`, change: "roster" };
    });

  return (
    <div className="sub-block">
      <div className="sub-head">
        <div className="sub-head-copy">
          <h3>Single-day override</h3>
          <span className="field-hint">Enter 0 workers to close bookings for this date.</span>
        </div>
        <span className={`badge ${isOverride ? "warn" : "neutral"} tabular`}>
          {formatDayLong(day)} · {humanize(shift.roster.source)}
        </span>
      </div>
      <form className="inline-form" onSubmit={submit}>
        <CountInput id="ov-count" label="Workers on this day" value={count} onChange={setCount} />
        <div className="field grow">
          <label htmlFor="ov-reason">Reason</label>
          <input
            id="ov-reason"
            type="text"
            maxLength={300}
            value={reason}
            placeholder="e.g. Staff leave or training"
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="form-actions">
          <button type="submit" className="btn" disabled={isPending || parsed === null}>
            Save override
          </button>
          <button type="button" className="btn subtle" disabled={isPending || !isOverride} onClick={restore} title="Remove the date override">
            <RotateCcw size={13} aria-hidden="true" />
            Restore default
          </button>
        </div>
      </form>
    </div>
  );
}

function WeeklyDefaults({ days, notify }: { days: WeeklyRosterDay[]; notify: Notify }) {
  const { mutate: run, isPending } = useManagerAction(notify);
  const [draft, setDraft] = useState<WeeklyRosterDay[]>(days);
  const dirty = JSON.stringify(draft) !== JSON.stringify(days);

  const update = (idx: number, patch: Partial<WeeklyRosterDay>) =>
    setDraft((prev) => prev.map((d, i) => (i === idx ? { ...d, ...patch } : d)));

  const save = () =>
    run(async () => {
      await api.putWeeklyRoster(
        draft.map(({ weekday, headcount, shift_start, shift_end, closed }) => ({ weekday, headcount, shift_start, shift_end, closed }))
      );
      return { text: "Saved weekly roster defaults.", change: "weekly-roster" };
    });

  return (
    <details className="fold">
      <summary>
        <span>
          <Users size={14} aria-hidden="true" />
          Weekly defaults
        </span>
        <span className="fold-hint tabular">
          {days.map((d) => (d.closed ? "–" : d.headcount)).join(" · ")}
        </span>
      </summary>
      <p className="field-hint">Used for any future date without a fixed-week or single-day override.</p>
      <div className="weekday-grid">
        {draft.map((d, idx) => (
          <div key={d.weekday} className={`weekday-cell${d.closed ? " closed" : ""}`}>
            <span className="weekday-name">{(d.label ?? `Day ${d.weekday}`).slice(0, 3)}</span>
            <input
              type="number"
              min={0}
              max={MAX_CREW}
              className="tabular"
              aria-label={`${d.label ?? d.weekday} default workers`}
              disabled={d.closed}
              value={d.headcount}
              onChange={(e) => update(idx, { headcount: Math.max(0, Math.min(MAX_CREW, Number(e.target.value) || 0)) })}
            />
            <label className="mini-check">
              <input
                type="checkbox"
                checked={!d.closed}
                onChange={(e) =>
                  update(idx, { closed: !e.target.checked, headcount: e.target.checked ? Math.max(2, d.headcount) : 0 })
                }
              />
              Open
            </label>
          </div>
        ))}
      </div>
      <div className="form-actions end">
        {dirty && (
          <button type="button" className="btn sm subtle" onClick={() => setDraft(days)}>
            Discard
          </button>
        )}
        <button type="button" className="btn sm primary" disabled={isPending || !dirty} onClick={save}>
          Save weekly defaults
        </button>
      </div>
    </details>
  );
}

function AttendanceForms({ day, shift, notify }: { day: string; shift: ShiftWorkResponse; notify: Notify }) {
  const { mutate: run, isPending } = useManagerAction(notify);
  const latest = shift.staffing_decisions.at(-1);
  const recorded = shift.attendance.regular_present + shift.attendance.regular_absent > 0;
  const [present, setPresent] = useState(
    String(recorded ? shift.attendance.regular_present : latest ? (latest.final ?? latest.applied) : shift.roster.headcount)
  );
  const [reserves, setReserves] = useState(String(shift.attendance.reserves_offered));
  const [pinCount, setPinCount] = useState(String(latest ? (latest.final ?? latest.applied) : shift.roster.headcount));
  const [pinReason, setPinReason] = useState("");
  const p = toCount(present);
  const r = toCount(reserves);
  const pin = toCount(pinCount);

  function submitAttendance(e: FormEvent) {
    e.preventDefault();
    if (p === null || r === null) return;
    run(async () => {
      const res = await api.recordAttendance(day, { workers_present: p, reserves_offered: r, reason: "Manager attendance count" });
      return {
        change: "attendance",
        text: `Recorded ${res.workers_present} present (${res.regular_absent} absent derived) and ${res.reserves_offered} reserves for ${formatDayLong(day)} — shift plan recalculated.`,
      };
    });
  }

  function submitPin(e: FormEvent) {
    e.preventDefault();
    if (pin === null || !pinReason.trim()) return;
    run(async () => {
      await api.applyStaffingOverride(day, { approved_workers: pin, reason: pinReason.trim(), expected_revision: shift.revision });
      setPinReason("");
      return { change: "staffing-override", text: `Pinned ${pin}-worker staffing override for ${formatDayLong(day)}.` };
    });
  }

  return (
    <>
      <div className="attendance-status">
        <span>
          <span className="text-muted">Rostered:</span>{" "}
          <strong className="tabular">{shift.roster.headcount}</strong>
        </span>
        <span>
          <span className="text-muted">Recorded:</span>{" "}
          <strong className="tabular">
            {recorded ? `${shift.attendance.regular_present} present · ${shift.attendance.regular_absent} absent` : "Not yet"}
          </strong>
        </span>
        <span>
          <span className="text-muted">Reserves offered:</span>{" "}
          <strong className="tabular">{shift.attendance.reserves_offered}</strong>
        </span>
      </div>
      <form className="inline-form" onSubmit={submitAttendance}>
        <CountInput id="att-present" label="Workers Present" value={present} onChange={setPresent} />
        <CountInput id="att-reserves" label="Reserves Available" value={reserves} onChange={setReserves} />
        <button type="submit" className="btn primary" disabled={isPending || p === null || r === null}>
          <UserCheck size={14} aria-hidden="true" />
          Record Attendance &amp; Recalculate
        </button>
      </form>

      <hr className="card-divider" />

      <div className="sub-block">
        <div className="sub-head">
          <h3>
            <Pin size={13} aria-hidden="true" className="h-icon" />
            Pinned staffing override
          </h3>
          <span className="field-hint">Holds a manager headcount over the automatic plan.</span>
        </div>
        <form className="inline-form" onSubmit={submitPin}>
          <CountInput id="pin-count" label="Pinned workers" value={pinCount} onChange={setPinCount} />
          <div className="field grow">
            <label htmlFor="pin-reason">Reason *</label>
            <input
              id="pin-reason"
              type="text"
              required
              maxLength={300}
              value={pinReason}
              placeholder="Required reason for pinning"
              onChange={(e) => setPinReason(e.target.value)}
            />
          </div>
          <button type="submit" className="btn" disabled={isPending || pin === null || !pinReason.trim()}>
            <Pin size={13} aria-hidden="true" />
            Pin override
          </button>
        </form>
      </div>
    </>
  );
}
