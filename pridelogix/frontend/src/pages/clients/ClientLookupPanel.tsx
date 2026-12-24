import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import {
  AlertTriangle,
  Building2,
  GitMerge,
  History,
  Plus,
  RotateCcw,
  Save,
  Search,
  Tag,
  X,
} from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { EmptyState, ErrorState, LoadingBlock, SegmentPill } from "../../components/ui";
import { api } from "../../lib/api";
import {
  fmtHours,
  humanize,
  ISO_WEEKDAYS,
  mytTime,
  vehicleCargoLabel,
} from "../../lib/format";
import {
  CLIENT_SEGMENTS,
  ClientProfileFormSchema,
  type ClientAlias,
  type ClientDetailResponse,
  type ClientOrderHistoryItem,
  type ClientProfileForm,
  type ClientSegment,
  type ClientSummary,
  type ClientsListResponse,
} from "../../lib/schemas";
import { useManagerAction, type Notify } from "../manager/useManagerAction";

interface ClientLookupPanelProps {
  clientsQuery: UseQueryResult<ClientsListResponse>;
  selectedClientId: string | null;
  onSelectClient: (customerId: string | null) => void;
  notify: Notify;
}

export function ClientLookupPanel({
  clientsQuery,
  selectedClientId,
  onSelectClient,
  notify,
}: ClientLookupPanelProps) {
  const [search, setSearch] = useState("");
  const [segment, setSegment] = useState<string>("all");

  const clients = clientsQuery.data?.clients ?? [];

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

  const activeId =
    selectedClientId && clients.some((c) => c.customer_id === selectedClientId)
      ? selectedClientId
      : filtered[0]?.customer_id ?? clients[0]?.customer_id ?? null;

  const detailQuery = useQuery({
    queryKey: ["client-detail", activeId],
    queryFn: () => api.getClient(activeId!),
    enabled: !!activeId,
  });

  if (clientsQuery.isPending) {
    return (
      <section className="panel">
        <LoadingBlock rows={4} height={54} label="Loading client directory…" />
      </section>
    );
  }

  if (clientsQuery.isError) {
    return (
      <section className="panel">
        <ErrorState
          title="Could not load client directory."
          error={clientsQuery.error}
          onRetry={() => void clientsQuery.refetch()}
        />
      </section>
    );
  }

  if (clients.length === 0) {
    return (
      <section className="panel">
        <EmptyState icon={Building2} title="No registered clients yet.">
          Import a warehouse operations log in Operations Settings or create a client from Identity Review.
        </EmptyState>
      </section>
    );
  }

  return (
    <div className="lookup-split">
      {/* Left Directory Rail */}
      <aside className="panel lookup-rail" aria-label="Registered clients directory">
        <div className="rail-head">
          <h2>Registered clients</h2>
          <span className="badge neutral tabular">{filtered.length}</span>
        </div>

        <div className="rail-filters">
          <div className="search-box">
            <Search size={14} aria-hidden="true" />
            <input
              type="search"
              aria-label="Search registered clients"
              placeholder="Name, ID, or group…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            aria-label="Filter directory by segment"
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

        <div className="rail-list" role="listbox" aria-label="Client list">
          {filtered.length === 0 ? (
            <p className="field-hint rail-empty">No clients match this filter.</p>
          ) : (
            filtered.map((c) => {
              const selected = c.customer_id === activeId;
              return (
                <button
                  key={c.customer_id}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  className={`client-row-btn${selected ? " selected" : ""}`}
                  onClick={() => onSelectClient(c.customer_id)}
                >
                  <span className="client-row-top">
                    <strong className="client-row-name">{c.display_name}</strong>
                    <span className="client-row-count tabular" title="Orders in last 24 months">
                      {c.total_orders_24m}
                    </span>
                  </span>
                  <span className="client-row-bottom">
                    <span className="mono-tag">{c.customer_id}</span>
                    <SegmentPill segment={c.segment} />
                    {c.group_name && <span className="client-row-group">{c.group_name}</span>}
                  </span>
                </button>
              );
            })
          )}
        </div>
      </aside>

      {/* Right Detail Workspace */}
      <div className="lookup-detail">
        {!activeId ? (
          <section className="panel">
            <EmptyState icon={Building2} title="Select a client from the directory." />
          </section>
        ) : detailQuery.isPending ? (
          <section className="panel">
            <LoadingBlock rows={4} height={56} label="Loading client profile…" />
          </section>
        ) : detailQuery.isError || !detailQuery.data ? (
          <section className="panel">
            <ErrorState
              title="Could not load client profile."
              error={detailQuery.error}
              onRetry={() => void detailQuery.refetch()}
            />
          </section>
        ) : (
          <ClientInspector
            key={`${detailQuery.data.client.customer_id}-${detailQuery.data.aliases.length}-${detailQuery.data.client.display_name}-${detailQuery.data.client.segment}-${detailQuery.data.client.group_name ?? ""}-${JSON.stringify(detailQuery.data.client.stated_preference)}`}
            detail={detailQuery.data}
            allClients={clients}
            onSelectClient={onSelectClient}
            notify={notify}
          />
        )}
      </div>
    </div>
  );
}

function toFormState(c: ClientSummary): ClientProfileForm {
  const seg = (CLIENT_SEGMENTS as readonly string[]).includes(c.segment)
    ? (c.segment as ClientSegment)
    : "general";
  const pref = c.stated_preference;
  return {
    display_name: c.display_name,
    segment: seg,
    group_name: c.group_name ?? "",
    preferred_weekday: pref.preferred_weekday != null ? (String(pref.preferred_weekday) as ClientProfileForm["preferred_weekday"]) : "",
    arrival_preference:
      pref.arrival_preference === "morning" || pref.arrival_preference === "afternoon"
        ? pref.arrival_preference
        : "not_sure",
    typical_vehicle:
      pref.typical_vehicle === "container" || pref.typical_vehicle === "lorry"
        ? pref.typical_vehicle
        : "",
    typical_cargo:
      pref.typical_cargo === "palletised" || pref.typical_cargo === "loose"
        ? pref.typical_cargo
        : "",
    lead_days: pref.lead_days != null ? String(pref.lead_days) : "",
  };
}

function ClientInspector({
  detail,
  allClients,
  onSelectClient,
  notify,
}: {
  detail: ClientDetailResponse;
  allClients: ClientSummary[];
  onSelectClient: (id: string | null) => void;
  notify: Notify;
}) {
  const { client, aliases, orders } = detail;
  const initialForm = useMemo(() => toFormState(client), [client]);
  const [form, setForm] = useState<ClientProfileForm>(initialForm);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const { mutate: run, isPending } = useManagerAction(notify);

  const dirty = JSON.stringify(form) !== JSON.stringify(initialForm);

  const updateField = <K extends keyof ClientProfileForm>(key: K, value: ClientProfileForm[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  function handleSaveProfile(e: FormEvent) {
    e.preventDefault();
    const parsed = ClientProfileFormSchema.safeParse(form);
    if (!parsed.success) {
      const errs: Record<string, string> = {};
      for (const issue of parsed.error.issues) {
        const k = String(issue.path[0] ?? "form");
        if (!errs[k]) errs[k] = issue.message;
      }
      setFieldErrors(errs);
      return;
    }
    setFieldErrors({});
    const values = parsed.data;
    run(async () => {
      await api.updateClient(client.customer_id, {
        ...values,
        reason: "Manager profile edit",
      });
      return {
        change: `client-update:${client.customer_id}`,
        text: `Saved changes for ${values.display_name} (${client.customer_id}) directly to the local database.`,
      };
    });
  }

  return (
    <>
      {/* 1. Direct Database Profile Editor */}
      <section className="panel" aria-labelledby="client-editor-title">
        <div className="panel-header">
          <div>
            <div className="client-title-row">
              <h2 id="client-editor-title">{client.display_name}</h2>
              <span className="mono-tag">{client.customer_id}</span>
              <SegmentPill segment={client.segment} />
              {dirty && <span className="badge warn">Unsaved changes</span>}
            </div>
            <p className="tabular">
              {client.total_orders_24m} orders in 24m · {fmtHours(client.avg_monthly_hours)}/mo avg · Observed window:{" "}
              <strong>
                {client.observed_pattern.dominant_arrival_window === "insufficient_history"
                  ? "Insufficient history"
                  : `${humanize(client.observed_pattern.dominant_arrival_window)} (${client.observed_pattern.observed_arrivals} arrivals)`}
              </strong>
            </p>
          </div>
        </div>

        <form onSubmit={handleSaveProfile} noValidate>
          <div className="profile-grid">
            <div className="field span-2">
              <label htmlFor="cl-display-name">Display name *</label>
              <input
                id="cl-display-name"
                type="text"
                maxLength={200}
                value={form.display_name}
                aria-invalid={Boolean(fieldErrors.display_name)}
                onChange={(e) => updateField("display_name", e.target.value)}
              />
              {fieldErrors.display_name && <span className="field-err">{fieldErrors.display_name}</span>}
            </div>

            <div className="field">
              <label htmlFor="cl-segment">Segment *</label>
              <select
                id="cl-segment"
                value={form.segment}
                onChange={(e) => updateField("segment", e.target.value as ClientSegment)}
              >
                {CLIENT_SEGMENTS.map((seg) => (
                  <option key={seg} value={seg}>
                    {humanize(seg)}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="cl-group">Group / account tier</label>
              <input
                id="cl-group"
                type="text"
                maxLength={120}
                placeholder="Optional (e.g. Key Accounts)"
                value={form.group_name}
                aria-invalid={Boolean(fieldErrors.group_name)}
                onChange={(e) => updateField("group_name", e.target.value)}
              />
              {fieldErrors.group_name && <span className="field-err">{fieldErrors.group_name}</span>}
            </div>

            <div className="field">
              <label htmlFor="cl-weekday">Preferred weekday</label>
              <select
                id="cl-weekday"
                value={form.preferred_weekday}
                onChange={(e) =>
                  updateField("preferred_weekday", e.target.value as ClientProfileForm["preferred_weekday"])
                }
              >
                <option value="">Any open day</option>
                {ISO_WEEKDAYS.map((w) => (
                  <option key={w.value} value={String(w.value)}>
                    {w.long}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="cl-window">Stated arrival window</label>
              <select
                id="cl-window"
                value={form.arrival_preference}
                onChange={(e) =>
                  updateField("arrival_preference", e.target.value as ClientProfileForm["arrival_preference"])
                }
              >
                <option value="not_sure">Not sure</option>
                <option value="morning">Morning (08:00)</option>
                <option value="afternoon">Afternoon (13:00)</option>
              </select>
            </div>

            <div className="field">
              <label htmlFor="cl-vehicle">Typical vehicle</label>
              <select
                id="cl-vehicle"
                value={form.typical_vehicle}
                onChange={(e) =>
                  updateField("typical_vehicle", e.target.value as ClientProfileForm["typical_vehicle"])
                }
              >
                <option value="">Not specified</option>
                <option value="container">Container</option>
                <option value="lorry">Lorry</option>
              </select>
            </div>

            <div className="field">
              <label htmlFor="cl-cargo">Typical cargo</label>
              <select
                id="cl-cargo"
                value={form.typical_cargo}
                onChange={(e) =>
                  updateField("typical_cargo", e.target.value as ClientProfileForm["typical_cargo"])
                }
              >
                <option value="">Not specified</option>
                <option value="palletised">Palletised</option>
                <option value="loose">Loose cartons</option>
              </select>
            </div>

            <div className="field">
              <label htmlFor="cl-lead">Typical booking lead (days)</label>
              <input
                id="cl-lead"
                type="number"
                inputMode="numeric"
                min={0}
                max={60}
                step={1}
                className="tabular"
                placeholder="0–60"
                value={form.lead_days}
                aria-invalid={Boolean(fieldErrors.lead_days)}
                onChange={(e) => updateField("lead_days", e.target.value)}
              />
              {fieldErrors.lead_days && <span className="field-err">{fieldErrors.lead_days}</span>}
            </div>
          </div>

          <div className="form-actions end profile-actions">
            <button
              type="button"
              className="btn subtle"
              disabled={!dirty || isPending}
              onClick={() => {
                setForm(initialForm);
                setFieldErrors({});
              }}
            >
              <RotateCcw size={14} aria-hidden="true" />
              Reset
            </button>
            <button type="submit" className="btn primary" disabled={!dirty || isPending}>
              <Save size={14} aria-hidden="true" />
              Save Client Details
            </button>
          </div>
        </form>
      </section>

      {/* 2. Approved Name Aliases Card */}
      <AliasManagerCard customerId={client.customer_id} aliases={aliases} notify={notify} />

      {/* 3. Duplicate Client Cleanup / Merge Card */}
      <MergeClientsCard
        currentClient={client}
        allClients={allClients}
        onMerged={(targetId) => onSelectClient(targetId)}
        notify={notify}
      />

      {/* 4. Client Order History Table */}
      <OrderHistoryCard orders={orders} clientName={client.display_name} />
    </>
  );
}

function AliasManagerCard({
  customerId,
  aliases,
  notify,
}: {
  customerId: string;
  aliases: ClientAlias[];
  notify: Notify;
}) {
  const [rawName, setRawName] = useState("");
  const { mutate: run, isPending } = useManagerAction(notify);

  function handleAdd(e: FormEvent) {
    e.preventDefault();
    const clean = rawName.trim();
    if (!clean) return;
    run(async () => {
      await api.addClientAlias(customerId, clean);
      setRawName("");
      return {
        change: `alias-add:${customerId}`,
        text: `Approved alias "${clean}" for ${customerId}. Future bookings using this spelling will link automatically.`,
      };
    });
  }

  function handleDelete(alias: ClientAlias) {
    run(async () => {
      await api.deleteClientAlias(customerId, alias.id);
      return {
        change: `alias-del:${customerId}`,
        text: `Removed alias "${alias.raw_name}" from ${customerId}.`,
      };
    });
  }

  return (
    <section className="panel" aria-labelledby="aliases-title">
      <div className="panel-header compact">
        <div>
          <h2 id="aliases-title">
            <Tag size={15} aria-hidden="true" className="h-icon" />
            Approved company name aliases
          </h2>
          <p>Booking submissions matching any approved alias automatically link to this client ID.</p>
        </div>
        <span className="badge neutral tabular">{aliases.length} alias(es)</span>
      </div>

      <div className="alias-chips">
        {aliases.length === 0 ? (
          <span className="field-hint">No aliases recorded yet.</span>
        ) : (
          aliases.map((al) => (
            <span key={al.id} className="alias-chip" title={`Normalized: ${al.normalized_name}`}>
              <span>{al.raw_name}</span>
              <button
                type="button"
                className="chip-remove"
                disabled={isPending}
                aria-label={`Remove alias ${al.raw_name}`}
                onClick={() => handleDelete(al)}
              >
                <X size={13} aria-hidden="true" />
              </button>
            </span>
          ))
        )}
      </div>

      <form className="inline-form alias-form" onSubmit={handleAdd}>
        <div className="field grow">
          <label htmlFor="alias-new-input" className="sr-only">
            Add spelling alias
          </label>
          <input
            id="alias-new-input"
            type="text"
            maxLength={200}
            placeholder="Add spelling variant or subsidiary name…"
            value={rawName}
            onChange={(e) => setRawName(e.target.value)}
          />
        </div>
        <button type="submit" className="btn" disabled={isPending || !rawName.trim()}>
          <Plus size={14} aria-hidden="true" />
          Add alias
        </button>
      </form>
    </section>
  );
}

function MergeClientsCard({
  currentClient,
  allClients,
  onMerged,
  notify,
}: {
  currentClient: ClientSummary;
  allClients: ClientSummary[];
  onMerged: (targetId: string) => void;
  notify: Notify;
}) {
  const [mode, setMode] = useState<"absorb" | "merge_into">("absorb");
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [targetId, setTargetId] = useState("");
  const [filter, setFilter] = useState("");
  const [reason, setReason] = useState("");
  const { mutate: run, isPending } = useManagerAction(notify);

  const others = useMemo(
    () => allClients.filter((c) => c.customer_id !== currentClient.customer_id),
    [allClients, currentClient.customer_id]
  );

  const filteredOthers = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return others;
    return others.filter(
      (c) =>
        c.display_name.toLowerCase().includes(q) || c.customer_id.toLowerCase().includes(q)
    );
  }, [others, filter]);

  const toggleSource = (id: string) => {
    setSelectedSources((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const finalTarget = mode === "absorb" ? currentClient.customer_id : targetId;
  const finalSources = mode === "absorb" ? selectedSources : [currentClient.customer_id];
  const canMerge = Boolean(finalTarget && finalSources.length > 0 && reason.trim());

  function handleMerge(e: FormEvent) {
    e.preventDefault();
    if (!canMerge) return;
    const targetLabel = allClients.find((c) => c.customer_id === finalTarget)?.display_name ?? finalTarget;
    if (
      !window.confirm(
        `Permanently merge ${finalSources.join(", ")} into ${targetLabel} (${finalTarget})? All orders, aliases, and reviews will be reassigned and the duplicate ID(s) deleted.`
      )
    ) {
      return;
    }
    run(async () => {
      const res = await api.mergeClients({
        target_customer_id: finalTarget,
        source_customer_ids: finalSources,
        reason: reason.trim(),
      });
      setSelectedSources([]);
      setTargetId("");
      setReason("");
      onMerged(res.target_customer_id);
      return {
        change: `client-merge:${res.target_customer_id}`,
        text: `Merged ${res.merged_source_ids.length} duplicate ID(s) into ${res.target_customer_id} (${res.reassigned_requests} order(s), ${res.merged_aliases} alias(es) consolidated).`,
      };
    });
  }

  return (
    <section className="panel maintenance-panel">
      <details className="fold merge-fold">
        <summary>
          <span>
            <GitMerge size={15} aria-hidden="true" />
            Duplicate cleanup &amp; client merge
          </span>
          <span className="fold-hint">Consolidate duplicate IDs atomically</span>
        </summary>

        <div className="merge-body">
          <div className="merge-mode-bar" role="group" aria-label="Merge direction">
            <button
              type="button"
              className={`btn sm${mode === "absorb" ? " primary" : ""}`}
              onClick={() => setMode("absorb")}
            >
              Absorb duplicate IDs into {currentClient.customer_id}
            </button>
            <button
              type="button"
              className={`btn sm${mode === "merge_into" ? " primary" : ""}`}
              onClick={() => setMode("merge_into")}
            >
              Merge {currentClient.customer_id} into another client
            </button>
          </div>

          <form onSubmit={handleMerge} className="merge-form">
            {mode === "absorb" ? (
              <div className="field">
                <label htmlFor="merge-filter">
                  Select duplicate client IDs to absorb into <strong>{currentClient.display_name}</strong> (
                  {selectedSources.length} selected)
                </label>
                <div className="search-box">
                  <Search size={14} aria-hidden="true" />
                  <input
                    id="merge-filter"
                    type="search"
                    placeholder="Filter duplicates by name or ID (e.g. DRL)…"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                  />
                </div>
                <div className="merge-checklist">
                  {filteredOthers.length === 0 ? (
                    <span className="field-hint">No other clients match.</span>
                  ) : (
                    filteredOthers.map((c) => (
                      <label key={c.customer_id} className="merge-check-item">
                        <input
                          type="checkbox"
                          checked={selectedSources.includes(c.customer_id)}
                          onChange={() => toggleSource(c.customer_id)}
                        />
                        <span className="merge-item-name">{c.display_name}</span>
                        <span className="mono-tag">{c.customer_id}</span>
                        <span className="field-hint tabular">{c.total_orders_24m} orders</span>
                      </label>
                    ))
                  )}
                </div>
              </div>
            ) : (
              <div className="field">
                <label htmlFor="merge-target">Target client to keep *</label>
                <select
                  id="merge-target"
                  value={targetId}
                  onChange={(e) => setTargetId(e.target.value)}
                >
                  <option value="">Select target client…</option>
                  {others.map((c) => (
                    <option key={c.customer_id} value={c.customer_id}>
                      {c.display_name} ({c.customer_id})
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="field">
              <label htmlFor="merge-reason">Merge reason *</label>
              <input
                id="merge-reason"
                type="text"
                maxLength={300}
                required
                placeholder="e.g. Consolidating duplicate DRL shells created during testing"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </div>

            {finalTarget && finalSources.length > 0 && (
              <div className="banner warn merge-preview">
                <AlertTriangle size={16} aria-hidden="true" />
                <span>
                  Will move all bookings, requests, aliases, and reviews from{" "}
                  <strong className="tabular">{finalSources.join(", ")}</strong> into{" "}
                  <strong className="tabular">{finalTarget}</strong> and permanently delete{" "}
                  {finalSources.length === 1 ? "that duplicate record" : `those ${finalSources.length} duplicate records`}.
                </span>
              </div>
            )}

            <div className="form-actions end">
              <button type="submit" className="btn danger" disabled={isPending || !canMerge}>
                <GitMerge size={14} aria-hidden="true" />
                {mode === "absorb"
                  ? `Absorb ${selectedSources.length || ""} Duplicate(s)`
                  : `Merge ${currentClient.customer_id} & Delete Shell`}
              </button>
            </div>
          </form>
        </div>
      </details>
    </section>
  );
}

function OrderHistoryCard({
  orders,
  clientName,
}: {
  orders: ClientOrderHistoryItem[];
  clientName: string;
}) {
  return (
    <section className="panel" aria-labelledby="client-history-title">
      <div className="panel-header compact">
        <div>
          <h2 id="client-history-title">
            <History size={15} aria-hidden="true" className="h-icon" />
            Client operations history
          </h2>
          <p>Chronological inbound orders recorded for {clientName}.</p>
        </div>
        <span className="badge neutral tabular">{orders.length} order(s)</span>
      </div>

      {orders.length === 0 ? (
        <EmptyState icon={History} title="No inbound orders linked to this client yet." />
      ) : (
        <div className="table-wrap">
          <table className="data-table dense tabular">
            <thead>
              <tr>
                <th>Date</th>
                <th>Reference</th>
                <th>Vehicle &amp; cargo</th>
                <th>Est. vs. actual qty</th>
                <th>Milestones · MYT</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((o) => {
                const diff =
                  o.estimated_quantity != null && o.actual_quantity != null
                    ? o.actual_quantity - o.estimated_quantity
                    : null;
                const unit = o.actual_unit ?? o.estimated_unit ?? (o.cargo_type === "palletised" ? "pallets" : "cartons");
                return (
                  <tr key={o.request_id}>
                    <td className="nowrap">
                      <strong>{o.service_day}</strong>
                    </td>
                    <td>
                      <strong>{o.reference}</strong>
                      {o.booking_id && <div className="cell-sub">{o.booking_id}</div>}
                    </td>
                    <td className="nowrap">{vehicleCargoLabel(o.vehicle_format, o.cargo_type)}</td>
                    <td className="nowrap">
                      {o.estimated_quantity == null && o.actual_quantity == null ? (
                        <span className="text-muted">—</span>
                      ) : (
                        <span className="qty">
                          <span>{o.estimated_quantity ?? "—"}</span>
                          <span className="qty-sep">→</span>
                          <strong>{o.actual_quantity ?? "—"}</strong>
                          <span className="text-muted"> {unit}</span>
                          {diff != null && diff !== 0 && (
                            <span
                              className={`variance ${
                                Math.abs(diff) / Math.max(o.estimated_quantity ?? 1, 1) > 0.1 ? "warn" : "ok"
                              }`}
                            >
                              {diff > 0 ? "+" : ""}
                              {diff}
                            </span>
                          )}
                        </span>
                      )}
                    </td>
                    <td className="nowrap">
                      <span className="milestones">
                        <span>Gate {mytTime(o.arrived_at)}</span>
                        <span>Unl {mytTime(o.unloading_finished_at)}</span>
                        {o.stock_visible_at && <span>Stock {mytTime(o.stock_visible_at)}</span>}
                      </span>
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          o.status === "confirmed"
                            ? "ok"
                            : o.status === "cancelled" || o.status === "declined"
                            ? "err"
                            : "neutral"
                        }`}
                      >
                        {humanize(o.status)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
