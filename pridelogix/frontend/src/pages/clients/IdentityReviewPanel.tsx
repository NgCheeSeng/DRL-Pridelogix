import type { UseQueryResult } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  History,
  Link2,
  UserPlus,
} from "lucide-react";
import { useState } from "react";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui";
import { api } from "../../lib/api";
import { humanize, mytDateTime, plural } from "../../lib/format";
import {
  CLIENT_SEGMENTS,
  type ClientSegment,
  type CustomerMatchGroup,
  type CustomerMatchResponse,
} from "../../lib/schemas";
import { useManagerAction, type Notify } from "../manager/useManagerAction";

interface IdentityReviewPanelProps {
  matchesQuery: UseQueryResult<CustomerMatchResponse>;
  notify: Notify;
  onOpenClient: (customerId: string) => void;
}

export function IdentityReviewPanel({
  matchesQuery,
  notify,
  onOpenClient,
}: IdentityReviewPanelProps) {
  if (matchesQuery.isPending) {
    return (
      <section className="panel">
        <LoadingBlock rows={3} height={72} label="Loading identity review queue…" />
      </section>
    );
  }

  if (matchesQuery.isError || !matchesQuery.data) {
    return (
      <section className="panel">
        <ErrorState
          title="Could not load customer identity review queue."
          error={matchesQuery.error}
          onRetry={() => void matchesQuery.refetch()}
        />
      </section>
    );
  }

  const { grouped_pending, customers, reviews } = matchesQuery.data;
  const resolvedHistory = reviews.filter(
    (r) => r.status === "linked" || r.status === "new_customer"
  );
  const customerNameById = new Map(customers.map((c) => [c.customer_id, c.display_name]));

  return (
    <>
      <section className="panel" aria-labelledby="id-queue-title">
        <div className="panel-header">
          <div>
            <h2 id="id-queue-title">Unmatched company names</h2>
            <p>
              Incoming bookings whose entered company name does not match an approved alias are grouped
              automatically. Resolving a group updates all affected orders atomically without creating duplicate IDs.
            </p>
          </div>
          <span className={`badge ${grouped_pending.length > 0 ? "warn" : "ok"} tabular`}>
            {grouped_pending.length === 0
              ? "Queue clear"
              : `${plural(grouped_pending.length, "group")} pending`}
          </span>
        </div>

        {grouped_pending.length === 0 ? (
          <EmptyState
            icon={CheckCircle2}
            tone="ok"
            title="All incoming company names are linked or reviewed."
          >
            New bookings with unrecognized company names will appear here automatically without blocking gate
            confirmations.
          </EmptyState>
        ) : (
          <div className="review-group-list">
            {grouped_pending.map((group) => (
              <MatchGroupCard
                key={group.normalized_name}
                group={group}
                customers={customers}
                notify={notify}
              />
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <details className="fold">
          <summary>
            <span>
              <History size={15} aria-hidden="true" />
              Resolved identity history
            </span>
            <span className="fold-hint tabular">{plural(resolvedHistory.length, "record")}</span>
          </summary>

          {resolvedHistory.length === 0 ? (
            <p className="field-hint" style={{ marginTop: 10 }}>
              No resolved identity matches recorded yet.
            </p>
          ) : (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="data-table dense tabular">
                <thead>
                  <tr>
                    <th>Entered name</th>
                    <th>Request</th>
                    <th>Status</th>
                    <th>Assigned client</th>
                    <th>Reviewed · MYT</th>
                    <th>Reason</th>
                    <th className="num">Lookup</th>
                  </tr>
                </thead>
                <tbody>
                  {resolvedHistory.slice(0, 60).map((r) => (
                    <tr key={r.id}>
                      <td>
                        <strong>{r.entered_name}</strong>
                      </td>
                      <td>
                        <span className="mono-tag">{r.request_id}</span>
                        {r.service_day && <div className="cell-sub">{r.service_day}</div>}
                      </td>
                      <td>
                        <span className={`badge ${r.status === "new_customer" ? "info" : "ok"}`}>
                          {r.status === "new_customer" ? "New ID created" : "Linked"}
                        </span>
                      </td>
                      <td>
                        {r.resolved_customer_id ? (
                          <span>
                            <strong>
                              {customerNameById.get(r.resolved_customer_id) ?? r.resolved_customer_id}
                            </strong>{" "}
                            <span className="mono-tag">{r.resolved_customer_id}</span>
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="nowrap">{mytDateTime(r.reviewed_at)}</td>
                      <td className="reason-cell">{r.reason || "—"}</td>
                      <td className="num">
                        {r.resolved_customer_id && (
                          <button
                            type="button"
                            className="btn sm subtle"
                            onClick={() => onOpenClient(r.resolved_customer_id!)}
                          >
                            Open Client
                            <ArrowRight size={13} aria-hidden="true" />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </details>
      </section>
    </>
  );
}

function MatchGroupCard({
  group,
  customers,
  notify,
}: {
  group: CustomerMatchGroup;
  customers: CustomerMatchResponse["customers"];
  notify: Notify;
}) {
  const [expanded, setExpanded] = useState(false);
  const [selectedCustomerId, setSelectedCustomerId] = useState("");
  const [approveAlias, setApproveAlias] = useState(true);
  const [newDisplayName, setNewDisplayName] = useState(group.entered_name);
  const [segment, setSegment] = useState<ClientSegment>("general");
  const [reason, setReason] = useState("");
  const { mutate: run, isPending } = useManagerAction(notify);

  const linkAll = () => {
    if (!selectedCustomerId) return;
    run(async () => {
      const res = await api.resolveCustomerMatchGroup({
        normalized_name: group.normalized_name,
        action: "link_existing",
        customer_id: selectedCustomerId,
        approve_alias: approveAlias,
        reason: reason.trim() || "Linked via Identity Review",
      });
      return {
        change: `match-group:${group.normalized_name}`,
        text: `Linked ${plural(res.resolved_count, "order")} for "${group.entered_name}" to ${res.resolved_customer_id}${res.approved_alias ? " and approved alias" : ""}.`,
      };
    });
  };

  const createSingleNew = () => {
    const cleanName = newDisplayName.trim() || group.entered_name;
    run(async () => {
      const res = await api.resolveCustomerMatchGroup({
        normalized_name: group.normalized_name,
        action: "create_new",
        new_display_name: cleanName,
        segment,
        approve_alias: approveAlias,
        reason: reason.trim() || "Created client via Identity Review",
      });
      return {
        change: `match-group:${group.normalized_name}`,
        text: res.reused_existing
          ? `Matched existing client ${res.resolved_customer_id} and linked ${plural(res.resolved_count, "order")} (no duplicate created).`
          : `Created 1 new client ID (${res.resolved_customer_id}) for "${cleanName}" and linked ${plural(res.resolved_count, "order")}.`,
      };
    });
  };

  const markUnresolved = () => {
    run(async () => {
      const res = await api.resolveCustomerMatchGroup({
        normalized_name: group.normalized_name,
        action: "mark_unresolved",
        approve_alias: false,
        reason: reason.trim() || "Left unresolved by manager",
      });
      return {
        warning: true,
        change: `match-group:${group.normalized_name}`,
        text: `Kept ${plural(res.resolved_count, "order")} for "${group.entered_name}" marked unresolved.`,
      };
    });
  };

  return (
    <article className="review-group-card">
      <div className="review-group-head">
        <div className="review-group-title">
          <h3>{group.entered_name}</h3>
          <span className="badge info tabular">{plural(group.request_count, "order")}</span>
          <span className={`badge ${group.status === "pending" ? "warn" : "neutral"}`}>
            {group.status === "pending" ? "Pending review" : "Unresolved"}
          </span>
        </div>
        <button
          type="button"
          className="btn sm subtle"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
          {expanded ? "Hide affected orders" : `Show ${group.sample_requests.length} affected order(s)`}
        </button>
      </div>

      {expanded && (
        <div className="sample-orders">
          {group.sample_requests.map((req) => (
            <span key={req.request_id} className="sample-order-chip tabular">
              <span className="mono-tag">{req.request_id}</span>
              <span>{req.service_day || "—"}</span>
            </span>
          ))}
          {group.request_count > group.sample_requests.length && (
            <span className="field-hint tabular">
              +{group.request_count - group.sample_requests.length} more order(s)
            </span>
          )}
        </div>
      )}

      <div className="review-actions-grid">
        {/* Option 1: Link to existing client */}
        <div className="review-option">
          <span className="review-option-label">Option 1 · Link to an existing client</span>
          <div className="review-option-row">
            <select
              aria-label={`Link ${group.entered_name} to existing client`}
              value={selectedCustomerId}
              onChange={(e) => setSelectedCustomerId(e.target.value)}
            >
              <option value="">Select registered client…</option>
              {customers.map((c) => (
                <option key={c.customer_id} value={c.customer_id}>
                  {c.display_name} ({c.customer_id})
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn sm primary"
              disabled={isPending || !selectedCustomerId}
              onClick={linkAll}
            >
              <Link2 size={14} aria-hidden="true" />
              Link {group.request_count > 1 ? `all ${group.request_count}` : "order"}
            </button>
          </div>
        </div>

        {/* Option 2: Create 1 single new client ID */}
        <div className="review-option">
          <span className="review-option-label">Option 2 · Create 1 new client ID (idempotent)</span>
          <div className="review-option-row">
            <input
              type="text"
              aria-label="New client display name"
              maxLength={200}
              value={newDisplayName}
              onChange={(e) => setNewDisplayName(e.target.value)}
              placeholder="Client display name"
            />
            <select
              aria-label="New client segment"
              value={segment}
              onChange={(e) => setSegment(e.target.value as ClientSegment)}
            >
              {CLIENT_SEGMENTS.map((seg) => (
                <option key={seg} value={seg}>
                  {humanize(seg)}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn sm"
              disabled={isPending || !newDisplayName.trim()}
              onClick={createSingleNew}
            >
              <UserPlus size={14} aria-hidden="true" />
              Create 1 New ID
            </button>
          </div>
        </div>
      </div>

      <div className="review-group-footer">
        <label className="mini-check">
          <input
            type="checkbox"
            checked={approveAlias}
            onChange={(e) => setApproveAlias(e.target.checked)}
          />
          Approve &ldquo;{group.entered_name}&rdquo; as an automatic alias for future bookings
        </label>
        <div className="review-footer-right">
          <input
            type="text"
            className="reason-input"
            aria-label="Optional review note"
            maxLength={300}
            placeholder="Optional note / reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <button
            type="button"
            className="btn sm subtle"
            disabled={isPending}
            onClick={markUnresolved}
          >
            Keep unresolved
          </button>
        </div>
      </div>
    </article>
  );
}
