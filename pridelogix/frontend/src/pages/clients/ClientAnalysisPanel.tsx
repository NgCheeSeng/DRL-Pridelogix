import type { UseQueryResult } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Building2,
  Package,
  Search,
  TrendingUp,
  UserCheck,
} from "lucide-react";
import { useMemo, useState } from "react";
import { EmptyState, ErrorState, Kpi, LoadingBlock, SegmentPill } from "../../components/ui";
import { fmtHours, formatMonth, humanize } from "../../lib/format";
import { CLIENT_SEGMENTS, type ClientSummary, type ClientsListResponse } from "../../lib/schemas";

interface ClientAnalysisPanelProps {
  clientsQuery: UseQueryResult<ClientsListResponse>;
  onInspectClient: (customerId: string) => void;
  onOpenIdentityReview: () => void;
}

function hasWindowMismatch(client: ClientSummary): boolean {
  const stated = client.stated_preference.arrival_preference;
  const observed = client.observed_pattern.dominant_arrival_window;
  return (
    (stated === "morning" && observed === "afternoon") ||
    (stated === "afternoon" && observed === "morning")
  );
}

export function ClientAnalysisPanel({
  clientsQuery,
  onInspectClient,
  onOpenIdentityReview,
}: ClientAnalysisPanelProps) {
  const [search, setSearch] = useState("");
  const [segment, setSegment] = useState<string>("all");

  const data = clientsQuery.data;
  const clients = data?.clients ?? [];

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return clients.filter((c) => {
      if (segment !== "all" && c.segment !== segment) return false;
      if (!q) return true;
      return (
        c.display_name.toLowerCase().includes(q) ||
        c.customer_id.toLowerCase().includes(q) ||
        (c.group_name ?? "").toLowerCase().includes(q)
      );
    });
  }, [clients, search, segment]);

  const ranked = useMemo(() => {
    return [...filtered].sort(
      (a, b) =>
        b.expected_workload_hours - a.expected_workload_hours ||
        b.avg_monthly_hours - a.avg_monthly_hours ||
        b.total_orders_24m - a.total_orders_24m ||
        a.display_name.localeCompare(b.display_name)
    );
  }, [filtered]);

  if (clientsQuery.isPending) {
    return (
      <section className="panel">
        <LoadingBlock rows={4} height={54} label="Loading client analytics…" />
      </section>
    );
  }

  if (clientsQuery.isError || !data) {
    return (
      <section className="panel">
        <ErrorState
          title="Could not load client analysis."
          error={clientsQuery.error}
          onRetry={() => void clientsQuery.refetch()}
        />
      </section>
    );
  }

  const totalExpectedContainers = clients.reduce((s, c) => s + c.expected_containers, 0);
  const totalExpectedLorries = clients.reduce((s, c) => s + c.expected_lorries, 0);
  const totalExpectedOrders = totalExpectedContainers + totalExpectedLorries;

  const topDriver = [...clients].sort(
    (a, b) =>
      b.expected_workload_hours - a.expected_workload_hours ||
      b.avg_monthly_hours - a.avg_monthly_hours
  )[0];

  const topEight = [...clients]
    .filter((c) => c.expected_workload_hours > 0 || c.avg_monthly_hours > 0)
    .sort(
      (a, b) =>
        Math.max(b.expected_workload_hours, b.avg_monthly_hours) -
        Math.max(a.expected_workload_hours, a.avg_monthly_hours)
    )
    .slice(0, 8);

  const pendingGroups = data.pending_unmatched_groups;

  return (
    <>
      <div className="kpi-strip">
        <Kpi
          icon={Building2}
          label="Registered Clients"
          value={clients.length}
          sub={
            data.unidentified_orders_24m > 0
              ? `${data.unidentified_orders_24m} unidentified order(s) in 24m`
              : "All 24m orders linked to client IDs"
          }
        />
        <Kpi
          icon={Package}
          label={`Next-Month Forecast (${formatMonth(data.target_month)})`}
          value={`${totalExpectedOrders.toFixed(1)} orders`}
          sub={`${totalExpectedContainers.toFixed(1)} containers · ${totalExpectedLorries.toFixed(1)} lorries`}
          tone="info"
        />
        <Kpi
          icon={TrendingUp}
          label="Top Workload Driver"
          value={topDriver ? topDriver.display_name : "—"}
          sub={
            topDriver
              ? `${fmtHours(topDriver.expected_workload_hours)} est. next mo · ${fmtHours(topDriver.avg_monthly_hours)}/mo avg`
              : "No recorded client volume yet"
          }
        />
        <Kpi
          icon={UserCheck}
          label="Pending Identity Review"
          value={pendingGroups}
          sub={pendingGroups > 0 ? "Grouped company names awaiting link" : "Queue clear"}
          tone={pendingGroups > 0 ? "warn" : "ok"}
          onClick={onOpenIdentityReview}
          actionLabel="Open Identity Review"
        />
      </div>

      {/* Top Clients Workload Share Chart */}
      <section className="panel" aria-labelledby="top-clients-title">
        <div className="panel-header compact">
          <div>
            <h2 id="top-clients-title">
              <BarChart3 size={16} aria-hidden="true" className="h-icon" />
              Top clients by monthly workload share
            </h2>
            <p>
              Comparing next-month forecasted hours ({formatMonth(data.target_month)}) against 24-month average
              monthly hours. Click any bar to inspect and edit.
            </p>
          </div>
          <div className="chart-legend">
            <span>
              <i className="chart-swatch fc" />
              Next-month forecast
            </span>
            <span>
              <i className="chart-swatch hist" />
              24m monthly avg
            </span>
          </div>
        </div>

        {topEight.length === 0 ? (
          <EmptyState icon={BarChart3} title="No historical client workload recorded yet.">
            Import a warehouse operations log in Operations Settings to visualize client workload shares.
          </EmptyState>
        ) : (
          <TopClientsBarChart clients={topEight} onSelect={onInspectClient} />
        )}
      </section>

      {/* Client Portfolio & Forecast Table */}
      <section className="panel" aria-labelledby="portfolio-title">
        <div className="panel-header">
          <div>
            <h2 id="portfolio-title">Client portfolio &amp; arrival patterns</h2>
            <p>
              Ranked by projected workload for {formatMonth(data.target_month)}. Amber flags mark clients whose
              actual gate arrival habit contradicts their stated preference.
            </p>
          </div>
          <div className="filter-bar">
            <div className="search-box">
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                aria-label="Filter clients by name, ID, or group"
                placeholder="Search client, ID, or group…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select
              aria-label="Filter by segment"
              value={segment}
              onChange={(e) => setSegment(e.target.value)}
            >
              <option value="all">All segments</option>
              {CLIENT_SEGMENTS.map((seg) => (
                <option key={seg} value={seg}>
                  {humanize(seg)}
                </option>
              ))}
            </select>
          </div>
        </div>

        {ranked.length === 0 ? (
          <EmptyState icon={Building2} title="No matching clients found.">
            {clients.length === 0
              ? "Import an operations log or resolve unmatched incoming names to populate your client directory."
              : "Adjust the search term or segment filter."}
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data-table tabular">
              <thead>
                <tr>
                  <th>Client</th>
                  <th>Segment</th>
                  <th className="num">24m orders</th>
                  <th className="num">Avg hrs/mo</th>
                  <th>Next-month forecast</th>
                  <th>Stated vs. observed window</th>
                  <th>Likelihood</th>
                  <th className="num">Action</th>
                </tr>
              </thead>
              <tbody>
                {ranked.map((c) => {
                  const mismatch = hasWindowMismatch(c);
                  return (
                    <tr key={c.customer_id}>
                      <td>
                        <div className="client-cell-name">
                          <strong>{c.display_name}</strong>
                          <span className="mono-tag">{c.customer_id}</span>
                          {c.group_name && <span className="mini-pill">{c.group_name}</span>}
                        </div>
                      </td>
                      <td>
                        <SegmentPill segment={c.segment} />
                      </td>
                      <td className="num">
                        <strong>{c.total_orders_24m}</strong>
                        <div className="cell-sub">{c.history_months}m history</div>
                      </td>
                      <td className="num">{fmtHours(c.avg_monthly_hours)}</td>
                      <td className="nowrap">
                        <strong>
                          {c.expected_containers.toFixed(1)} ctnr · {c.expected_lorries.toFixed(1)} lorry
                        </strong>
                        <div className="cell-sub">{fmtHours(c.expected_workload_hours)} est.</div>
                      </td>
                      <td>
                        <div className="window-cmp">
                          <span>
                            {humanize(c.stated_preference.arrival_preference)} /{" "}
                            {c.observed_pattern.dominant_arrival_window === "insufficient_history"
                              ? "No history"
                              : humanize(c.observed_pattern.dominant_arrival_window)}
                          </span>
                          {mismatch && (
                            <span
                              className="badge warn"
                              title="Observed gate arrival window differs from stated booking preference"
                            >
                              <AlertTriangle size={11} aria-hidden="true" />
                              Mismatch
                            </span>
                          )}
                        </div>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            c.delivery_likelihood === "high"
                              ? "ok"
                              : c.delivery_likelihood === "medium"
                              ? "info"
                              : "neutral"
                          }`}
                        >
                          {humanize(c.delivery_likelihood)}
                        </span>
                      </td>
                      <td className="num">
                        <button
                          type="button"
                          className="btn sm"
                          onClick={() => onInspectClient(c.customer_id)}
                        >
                          Inspect &amp; Edit
                          <ArrowRight size={13} aria-hidden="true" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function TopClientsBarChart({
  clients,
  onSelect,
}: {
  clients: ClientSummary[];
  onSelect: (id: string) => void;
}) {
  const maxVal = Math.max(
    1,
    ...clients.map((c) => Math.max(c.expected_workload_hours, c.avg_monthly_hours))
  );

  return (
    <div className="hbar-list" role="list" aria-label="Top clients by monthly workload hours">
      {clients.map((c) => {
        const fcPct = Math.min(100, (c.expected_workload_hours / maxVal) * 100);
        const avgPct = Math.min(100, (c.avg_monthly_hours / maxVal) * 100);
        return (
          <button
            key={c.customer_id}
            type="button"
            className="hbar-row"
            onClick={() => onSelect(c.customer_id)}
            title={`Inspect ${c.display_name} (${c.customer_id})`}
          >
            <span className="hbar-label">
              <strong className="hbar-name">{c.display_name}</strong>
              <SegmentPill segment={c.segment} />
            </span>
            <span className="hbar-tracks" aria-hidden="true">
              <svg viewBox="0 0 400 22" preserveAspectRatio="none" className="hbar-svg">
                <rect x="0" y="2" width="400" height="8" rx="3" className="hbar-bg" />
                <rect x="0" y="2" width={Math.max(2, fcPct * 4)} height="8" rx="3" className="hbar-fill-fc" />
                <rect x="0" y="12" width="400" height="7" rx="3" className="hbar-bg" />
                <rect x="0" y="12" width={Math.max(2, avgPct * 4)} height="7" rx="3" className="hbar-fill-avg" />
              </svg>
            </span>
            <span className="hbar-vals tabular">
              <strong>{fmtHours(c.expected_workload_hours)}</strong>
              <span className="text-muted">avg {fmtHours(c.avg_monthly_hours)}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
