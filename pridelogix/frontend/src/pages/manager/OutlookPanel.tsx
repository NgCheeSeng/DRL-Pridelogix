import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CalendarRange,
  CheckCircle2,
  Container,
  Gauge,
  Info,
  ShieldAlert,
  Sparkles,
  TrendingUp,
  Truck,
} from "lucide-react";
import { EmptyState, ErrorState, Kpi, LoadingBlock, type Tone } from "../../components/ui";
import { api } from "../../lib/api";
import { fmtHours, formatDayShort, formatMonth, formatMonthShort, humanize } from "../../lib/format";
import type { Navigate } from "../../lib/routes";
import type { CrewAdvisory, MonthlyHistoryPoint, OutlookDay } from "../../lib/schemas";

interface OutlookPanelProps {
  onNavigate: Navigate;
}

function deltaTone(d: OutlookDay): Tone {
  if (d.closed) return "neutral";
  if (d.safeguard_intervened) return "warn";
  if (!d.policy_source || d.policy_source === "booking-only" || d.policy_source === "closed") return "neutral";
  if ((d.policy_delta_vs_cap ?? 0) < 0) return "ok";
  if ((d.policy_delta_vs_min ?? 0) > 0) return "info";
  return "neutral";
}

function advisoryTone(level: CrewAdvisory["level"]): "ok" | "warn" | "err" {
  if (level === "expand") return "err";
  if (level === "watch") return "warn";
  return "ok";
}

function rangeSubtitle(start?: string | null, end?: string | null): string {
  if (!start || !end) return "No remaining open days this week";
  if (start === end) return formatDayShort(start);
  return `${formatDayShort(start)} – ${formatDayShort(end)}`;
}

export function OutlookPanel({ onNavigate }: OutlookPanelProps) {
  const outlookQuery = useQuery({ queryKey: ["outlook"], queryFn: api.getOutlook });
  const data = outlookQuery.data;
  const pol = data?.policy_prediction_summary;
  const policyShort = pol?.policy_short_name || "PPO+";
  const highlights = data?.policy_plan_highlights;

  const thisWeekDays = data?.this_week_remaining ?? [];
  const nextWeekDays = data?.next_week ?? data?.next_seven_days.days ?? [];
  const maxWorkload = Math.max(
    1,
    ...thisWeekDays.map((d) => d.expected_workload_hours),
    ...nextWeekDays.map((d) => d.expected_workload_hours)
  );

  return (
    <>
      {/* Panel 1: This Week Remaining & Full Next Week — DRL Staffing Plan */}
      <section className="panel" aria-labelledby="two-week-title">
        <div className="panel-header">
          <div>
            <h2 id="two-week-title">This week remaining &amp; next week · {policyShort} staffing plan</h2>
            <p>
              {data
                ? `Compares ${pol?.policy_label || policyShort} advance crew recommendations against static roster caps and CP-SAT minimums (${data.next_seven_days.history_months} month(s) of history).`
                : "Loading two-week DRL staffing plan and workload breakdown…"}
            </p>
          </div>
          {pol && (
            <span className={`badge ${pol.policy_active ? "ok" : "info"}`}>
              <Sparkles size={13} aria-hidden="true" />
              {pol.policy_active ? `${policyShort} policy active` : "Awaiting operations log"}
            </span>
          )}
        </div>

        {pol && !pol.has_operations_log && (
          <div className="banner info state-banner" role="status">
            <Info size={18} aria-hidden="true" />
            <div className="state-copy">
              <strong>Operations log required for {policyShort} predictions.</strong>
              <span>
                Import a validated warehouse operations log (<code>.sqlite</code>) in Operations Settings to
                activate {policyShort} staffing differentiation and 24-month crew advisories.
              </span>
            </div>
            <button type="button" className="btn sm primary" onClick={() => onNavigate("/settings")}>
              Open Operations Settings
              <ArrowRight size={14} aria-hidden="true" />
            </button>
          </div>
        )}

        {outlookQuery.isPending ? (
          <LoadingBlock rows={4} height={44} label="Loading two-week staffing plan…" />
        ) : outlookQuery.isError || !data ? (
          <ErrorState
            title="Advance staffing plan unavailable."
            error={outlookQuery.error}
            onRetry={() => void outlookQuery.refetch()}
          />
        ) : (
          <>
            {highlights && (
              <div className={`insight-strip ${pol?.policy_active ? "active" : "idle"}`}>
                <div className="insight-main">
                  <Sparkles size={16} aria-hidden="true" className="insight-icon" />
                  <p className="insight-text">{highlights.summary_text}</p>
                </div>
                <div className="insight-pills tabular">
                  <span className="insight-pill">
                    <strong>{highlights.open_days_planned}</strong> open days
                  </span>
                  <span className={`insight-pill${highlights.staff_saved_vs_cap > 0 ? " ok" : ""}`}>
                    <strong>{highlights.staff_saved_vs_cap}</strong> shifts trimmed vs cap
                  </span>
                  <span className={`insight-pill${highlights.proactive_days_vs_min > 0 ? " info" : ""}`}>
                    <strong>{highlights.proactive_days_vs_min}</strong> proactive buffer days
                  </span>
                  <span className={`insight-pill${highlights.reserve_trigger_days > 0 ? " warn" : ""}`}>
                    <strong>{highlights.reserve_trigger_days}</strong> reserve-backup days
                  </span>
                  {(highlights.shortfall_days > 0 || highlights.bay_conflict_days > 0) && (
                    <span className="insight-pill err">
                      <strong>{highlights.shortfall_days + highlights.bay_conflict_days}</strong> capacity alerts
                    </span>
                  )}
                </div>
              </div>
            )}

            <div className="plan-legend" aria-hidden="true">
              <span className="plan-legend-group">
                <span>
                  <i className="mix-swatch confirmed" />
                  Confirmed
                </span>
                <span>
                  <i className="mix-swatch additions" />
                  Expected unbooked
                </span>
                <span>
                  <i className="mix-swatch backlog" />
                  Carried backlog
                </span>
              </span>
              <span className="plan-legend-hint">
                Policy Δ shows {policyShort} applied crew relative to static roster cap &amp; CP-SAT minimum.
              </span>
            </div>

            <div className="table-wrap">
              <table className="data-table plan-table tabular">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Workload mix</th>
                    <th className="num">Roster cap</th>
                    <th className="num">CP-SAT min</th>
                    <th>{policyShort} plan</th>
                    <th>Policy Δ</th>
                    <th>Status</th>
                    <th>Driver</th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="group-row">
                    <td colSpan={8}>
                      <div className="group-row-inner">
                        <span className="group-title">
                          <CalendarRange size={14} aria-hidden="true" />
                          This Week — Remaining Open Days
                        </span>
                        <span className="group-range">
                          {rangeSubtitle(data.this_week_range?.start, data.this_week_range?.end)}
                        </span>
                      </div>
                    </td>
                  </tr>
                  {thisWeekDays.length === 0 ? (
                    <tr className="group-empty-row">
                      <td colSpan={8}>
                        No remaining open days in the current week — review the full next-week plan below.
                      </td>
                    </tr>
                  ) : (
                    thisWeekDays.map((d) => <PlanDayRow key={d.day} day={d} maxWorkload={maxWorkload} />)
                  )}

                  <tr className="group-row">
                    <td colSpan={8}>
                      <div className="group-row-inner">
                        <span className="group-title">
                          <CalendarRange size={14} aria-hidden="true" />
                          Next Week — Full Mon–Sat Plan
                        </span>
                        <span className="group-range">
                          {rangeSubtitle(data.next_week_range?.start, data.next_week_range?.end)}
                        </span>
                      </div>
                    </td>
                  </tr>
                  {nextWeekDays.map((d) => (
                    <PlanDayRow key={d.day} day={d} maxWorkload={maxWorkload} />
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>

      {/* Panel 2: Next Month Workload Advisory (24-Month History Synthesis — Warehouse Only) */}
      {data && (
        <section className="panel" aria-labelledby="month-advisory-title">
          <div className="panel-header">
            <div>
              <h2 id="month-advisory-title">
                Next month workload advisory — {formatMonth(data.next_month.target_month)}
              </h2>
              <p>
                Warehouse-level demand forecast and crew capacity guidance synthesized from{" "}
                {data.next_month.history_months} prior month(s) of operations history ({data.next_month.open_days} open
                days).
              </p>
            </div>
            <span
              className={`badge ${
                data.next_month.warehouse.regime === "busy"
                  ? "warn"
                  : data.next_month.warehouse.regime === "quiet"
                  ? "ok"
                  : "info"
              }`}
            >
              Regime: {humanize(data.next_month.warehouse.regime)}
            </span>
          </div>

          {data.next_month.crew_advisory && (
            <AdvisoryBanner advisory={data.next_month.crew_advisory} />
          )}

          <div className="kpi-strip">
            <Kpi
              icon={Container}
              label="Expected Containers"
              value={data.next_month.warehouse.expected_containers.toFixed(1)}
              sub={`${Math.round(data.next_month.warehouse.expected_pallets).toLocaleString()} est. pallets`}
            />
            <Kpi
              icon={Truck}
              label="Expected Lorries"
              value={data.next_month.warehouse.expected_lorries.toFixed(1)}
              sub={`${Math.round(data.next_month.warehouse.expected_cartons).toLocaleString()} est. cartons`}
            />
            <Kpi
              icon={TrendingUp}
              label="Workload Range (P10 / P50 / P90)"
              value={`${data.next_month.warehouse.p10_hours.toFixed(0)} / ${data.next_month.warehouse.p50_hours.toFixed(0)} / ${data.next_month.warehouse.p90_hours.toFixed(0)} h`}
              sub={
                data.next_month.crew_advisory
                  ? `vs ${data.next_month.crew_advisory.standard_capacity_hours.toFixed(0)} h standard capacity (${data.next_month.crew_advisory.utilization_pct.toFixed(1)}% P50)`
                  : `Avg ${data.next_month.warehouse.avg_daily_reference_hours.toFixed(1)} h / open day`
              }
              tone="info"
            />
            <Kpi
              icon={Gauge}
              label="Demand Regime"
              value={humanize(data.next_month.warehouse.regime)}
              sub={`Staffing pressure: ${humanize(data.next_month.warehouse.staffing_pressure)}`}
              tone={
                data.next_month.warehouse.regime === "busy"
                  ? "warn"
                  : data.next_month.warehouse.regime === "quiet"
                  ? "ok"
                  : "neutral"
              }
            />
          </div>

          <MonthlyWorkloadChart
            history={data.monthly_history_24m ?? []}
            targetMonth={data.next_month.target_month}
            p10={data.next_month.warehouse.p10_hours}
            p50={data.next_month.warehouse.p50_hours}
            p90={data.next_month.warehouse.p90_hours}
            standardCapacity={data.next_month.crew_advisory?.standard_capacity_hours ?? 0}
            utilizationPct={data.next_month.crew_advisory?.utilization_pct ?? 0}
          />
        </section>
      )}
    </>
  );
}

function PlanDayRow({ day: d, maxWorkload }: { day: OutlookDay; maxWorkload: number }) {
  if (d.closed) {
    return (
      <tr className="row-closed">
        <td className="nowrap">
          <strong>{formatDayShort(d.day)}</strong> <span className="text-muted">({d.weekday})</span>
        </td>
        <td className="text-muted">—</td>
        <td className="num text-muted">0</td>
        <td className="num text-muted">0</td>
        <td className="text-muted">—</td>
        <td>
          <span className="badge neutral">Closed</span>
        </td>
        <td>
          <span className="badge neutral">Closed</span>
        </td>
        <td className="text-muted">{d.peak_reason || "Closed day"}</td>
      </tr>
    );
  }

  const confH = Math.max(0, d.confirmed_workload_hours ?? 0);
  const backH = Math.max(0, d.carried_workload_hours ?? 0);
  const addH = Math.max(
    0,
    d.expected_additions_hours ?? Math.max(0, d.expected_workload_hours - confH - backH)
  );
  const pct = (h: number) => `${Math.min(100, (h / maxWorkload) * 100)}%`;
  const applied = d.ppo_applied_workers ?? d.workers_needed;
  const tone = deltaTone(d);

  return (
    <tr className={d.bay_conflict || d.shortfall > 0 ? "row-alert" : undefined}>
      <td className="nowrap">
        <strong>{formatDayShort(d.day)}</strong> <span className="text-muted">({d.weekday})</span>
        <div className="cell-sub">{d.day}</div>
      </td>
      <td className="mix-cell">
        <div className="mix-top">
          <strong>{fmtHours(d.expected_workload_hours)}</strong>
          <span className="mix-counts">
            {d.confirmed_bookings} conf
            {d.expected_additions >= 0.05 ? ` · +${d.expected_additions.toFixed(1)} exp` : ""}
            {d.carried_backlog_orders > 0 ? ` · ${d.carried_backlog_orders} carried` : ""}
          </span>
        </div>
        <div className="mix-track" aria-hidden="true">
          {confH > 0 && <span className="mix-seg confirmed" style={{ width: pct(confH) }} />}
          {addH > 0 && <span className="mix-seg additions" style={{ width: pct(addH) }} />}
          {backH > 0 && <span className="mix-seg backlog" style={{ width: pct(backH) }} />}
        </div>
      </td>
      <td className="num">
        <strong>{d.roster_cap}</strong>
        <div className="cell-sub">{humanize(d.roster_source)}</div>
      </td>
      <td className="num">{d.workers_needed}</td>
      <td className="nowrap">
        <div className="ppo-plan-cell">
          <strong className="ppo-num">{applied}</strong>
          <span
            className={`badge ${
              d.policy_source && d.policy_source !== "booking-only" && d.policy_source !== "closed"
                ? "ok"
                : "neutral"
            }`}
          >
            {d.policy_source ?? "booking-only"}
          </span>
        </div>
        {(d.ppo_reserve_if_1_absent ?? 0) > 0 && (
          <div className="cell-sub">+{d.ppo_reserve_if_1_absent} res if 1 absent</div>
        )}
      </td>
      <td className="nowrap">
        <span className={`badge ${tone}`}>{d.policy_diff_label ?? "Booking baseline"}</span>
      </td>
      <td className="nowrap">
        {d.bay_conflict ? (
          <span className="badge err">
            <ShieldAlert size={11} aria-hidden="true" />
            Bay conflict
          </span>
        ) : d.shortfall > 0 ? (
          <span className="badge warn">+{d.shortfall} shortfall</span>
        ) : (
          <span className="badge ok">Covered</span>
        )}
      </td>
      <td className="driver-cell">{d.peak_reason}</td>
    </tr>
  );
}

function AdvisoryBanner({ advisory }: { advisory: CrewAdvisory }) {
  const tone = advisoryTone(advisory.level);
  const Icon = advisory.level === "normal" ? CheckCircle2 : AlertTriangle;
  return (
    <div className={`banner ${tone} advisory-banner`} role="status">
      <Icon size={19} aria-hidden="true" />
      <div className="advisory-copy">
        <div className="advisory-head">
          <strong>{advisory.headline}</strong>
          {advisory.suggested_extra_crew > 0 && (
            <span className={`badge ${tone}`}>+{advisory.suggested_extra_crew} extra crew / reserve suggested</span>
          )}
        </div>
        <p>{advisory.rationale}</p>
      </div>
    </div>
  );
}

function MonthlyWorkloadChart({
  history,
  targetMonth,
  p10,
  p50,
  p90,
  standardCapacity,
  utilizationPct,
}: {
  history: MonthlyHistoryPoint[];
  targetMonth: string;
  p10: number;
  p50: number;
  p90: number;
  standardCapacity: number;
  utilizationPct: number;
}) {
  if (history.length === 0 && p50 <= 0) {
    return (
      <EmptyState icon={TrendingUp} title="No monthly historical workload series yet.">
        Once an operations log is imported, up to 24 prior completed months will plot here against next month&apos;s
        forecast band.
      </EmptyState>
    );
  }

  const W = 880;
  const H = 228;
  const padL = 46;
  const padR = 24;
  const padT = 22;
  const padB = 34;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;

  const maxData = Math.max(10, p90, p50, ...history.map((h) => h.workload_hours));
  const showCapLineOnScale = standardCapacity > 0 && standardCapacity <= maxData * 1.85;
  const rawMax = showCapLineOnScale ? Math.max(maxData, standardCapacity) : maxData;
  const yMax = Math.ceil((rawMax * 1.16) / 10) * 10;

  const totalBars = history.length + 1;
  const slotW = innerW / Math.max(1, totalBars);
  const barW = Math.max(10, Math.min(28, slotW * 0.64));
  const yFor = (val: number) => padT + innerH - (Math.max(0, val) / yMax) * innerH;

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(yMax * f));
  const labelStep = totalBars > 18 ? 3 : totalBars > 10 ? 2 : 1;

  const forecastX = padL + history.length * slotW + (slotW - barW) / 2;
  const forecastCx = forecastX + barW / 2;
  const p50Y = yFor(p50);
  const p90Y = yFor(p90);
  const p10Y = yFor(p10);

  return (
    <figure className="chart-card">
      <div className="chart-head">
        <div>
          <h3>24-month historical workload vs. {formatMonth(targetMonth)} forecast</h3>
          <p>Reference unloading &amp; check/put-away hours per month.</p>
        </div>
        <div className="chart-legend">
          <span>
            <i className="chart-swatch hist" />
            Prior months ({history.length})
          </span>
          <span>
            <i className="chart-swatch fc" />
            {formatMonth(targetMonth)} P50 + P10–P90 band
          </span>
          {standardCapacity > 0 && (
            <span className="chart-cap-tag tabular">
              <i className="chart-swatch cap" />
              Std capacity: {standardCapacity.toFixed(0)} h ({utilizationPct.toFixed(1)}% P50)
            </span>
          )}
        </div>
      </div>

      <div className="chart-svg-wrap">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="workload-svg"
          role="img"
          aria-label={`Bar chart comparing ${history.length} prior months of warehouse workload hours against ${formatMonth(targetMonth)} forecast P50 of ${p50.toFixed(1)} hours`}
        >
          {/* Horizontal gridlines + Y ticks */}
          {ticks.map((t) => {
            const y = yFor(t);
            return (
              <g key={t}>
                <line x1={padL} x2={W - padR} y1={y} y2={y} className="svg-grid" />
                <text x={padL - 8} y={y + 4} textAnchor="end" className="svg-tick">
                  {t}h
                </text>
              </g>
            );
          })}

          {/* Standard capacity reference line (when on scale) */}
          {showCapLineOnScale && (
            <g>
              <line
                x1={padL}
                x2={W - padR}
                y1={yFor(standardCapacity)}
                y2={yFor(standardCapacity)}
                className="svg-cap-line"
              />
              <text x={W - padR} y={yFor(standardCapacity) - 5} textAnchor="end" className="svg-cap-label">
                Std cap {standardCapacity.toFixed(0)}h
              </text>
            </g>
          )}

          {/* Historical bars */}
          {history.map((pt, idx) => {
            const x = padL + idx * slotW + (slotW - barW) / 2;
            const y = yFor(pt.workload_hours);
            const h = Math.max(1, padT + innerH - y);
            const showLabel = idx === 0 || idx === history.length - 1 || idx % labelStep === 0;
            return (
              <g key={pt.month} className="svg-bar-group">
                <rect x={x} y={y} width={barW} height={h} rx={3} className="svg-bar-hist">
                  <title>
                    {`${formatMonth(pt.month)}: ${pt.workload_hours.toFixed(1)} h (${pt.containers} containers, ${pt.lorries} lorries)`}
                  </title>
                </rect>
                {showLabel && (
                  <text x={x + barW / 2} y={H - 12} textAnchor="middle" className="svg-axis">
                    {formatMonthShort(pt.month)}
                    {pt.month.endsWith("-01") || idx === 0 ? ` '${pt.month.slice(2, 4)}` : ""}
                  </text>
                )}
              </g>
            );
          })}

          {/* Forecast bar + P10-P90 uncertainty whisker */}
          <g>
            <rect
              x={forecastX}
              y={p50Y}
              width={barW}
              height={Math.max(2, padT + innerH - p50Y)}
              rx={3}
              className="svg-bar-fc"
            >
              <title>
                {`${formatMonth(targetMonth)} forecast: P50 ${p50.toFixed(1)} h (P10 ${p10.toFixed(1)} h – P90 ${p90.toFixed(1)} h)`}
              </title>
            </rect>
            {/* P10-P90 whisker */}
            <line x1={forecastCx} x2={forecastCx} y1={p90Y} y2={p10Y} className="svg-whisker" />
            <line x1={forecastCx - 6} x2={forecastCx + 6} y1={p90Y} y2={p90Y} className="svg-whisker" />
            <line x1={forecastCx - 6} x2={forecastCx + 6} y1={p10Y} y2={p10Y} className="svg-whisker" />
            <text x={forecastCx} y={Math.max(12, p90Y - 6)} textAnchor="middle" className="svg-fc-val">
              {p50.toFixed(0)}h
            </text>
            <text x={forecastCx} y={H - 12} textAnchor="middle" className="svg-axis fc">
              {formatMonthShort(targetMonth)}*
            </text>
          </g>
        </svg>
      </div>
    </figure>
  );
}
