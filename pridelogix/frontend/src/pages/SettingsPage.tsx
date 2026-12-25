import { useQuery } from "@tanstack/react-query";
import {
  ArchiveRestore,
  CalendarCheck2,
  CheckCircle2,
  Cpu,
  Database,
  Download,
  FileSpreadsheet,
  FolderArchive,
  HardDrive,
  Layers,
  Power,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
} from "lucide-react";
import { useState, type ChangeEvent, type DragEvent } from "react";
import { EmptyState, ErrorState, Kpi, LoadingBlock, NoticeBanner, OfflineBanner, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { formatMonth, mytDateTime, plural } from "../lib/format";
import type { LocalBackupItem, RuntimeChangesResponse } from "../lib/schemas";
import { useManagerAction, type Notice } from "./manager/useManagerAction";

interface SettingsPageProps {
  changes?: RuntimeChangesResponse;
  backendOffline: boolean;
}

function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

export function SettingsPage({ changes, backendOffline }: SettingsPageProps) {
  const [notice, setNotice] = useState<Notice | null>(null);
  const [draggingLog, setDraggingLog] = useState(false);
  const [draggingBackup, setDraggingBackup] = useState(false);
  const [draggingModel, setDraggingModel] = useState(false);

  const statusQuery = useQuery({
    queryKey: ["system-status"],
    queryFn: api.getSystemStatus,
  });
  const backupsQuery = useQuery({
    queryKey: ["system-backups"],
    queryFn: api.getBackups,
  });
  const modelsQuery = useQuery({
    queryKey: ["system-models"],
    queryFn: api.getModels,
  });
  const sys = statusQuery.data;
  const backupsData = backupsQuery.data;
  const models = modelsQuery.data;
  const activePolicyName = sys?.policy.active && sys.policy.active !== "booking-only" ? sys.policy.active : "DRL";
  const { mutate: run, isPending } = useManagerAction(setNotice);

  const processLogFile = (file: File) => {
    run(async () => {
      const result = await api.uploadHistoryFile(file);
      const fcCount = result.forecasts_published?.length ?? 0;
      const inb = result.result?.summary?.counts?.inbound_requests;
      const detail = [
        inb !== undefined ? plural(inb, "inbound record") : null,
        fcCount > 0 ? `${plural(fcCount, "monthly forecast")} published for ${activePolicyName}` : null,
      ]
        .filter(Boolean)
        .join(" · ");
      return {
        change: "history-import",
        text: `Operations log ${result.status} from ${file.name}${detail ? ` (${detail})` : ""}.`,
      };
    });
  };

  const processBackupUpload = (file: File) => {
    if (
      !window.confirm(
        `Restore database from "${file.name}"?\n\nPrideLogix will automatically save a pre-restore safety backup of your current database before restoring.`
      )
    ) {
      return;
    }
    run(async () => {
      const res = await api.uploadRestoreBackup(file);
      const safetyNote = res.safety_backup_filename
        ? ` Safety backup saved as ${res.safety_backup_filename}.`
        : "";
      return {
        change: "backup-restore",
        text: `Restored database from ${res.source_name} (${plural(res.summary.bookings, "booking")}, ${plural(res.summary.requests, "request")}).${safetyNote}`,
      };
    });
  };

  const handleRestoreSavedBackup = (item: LocalBackupItem) => {
    const countText = item.summary
      ? `${plural(item.summary.bookings, "booking")}, ${plural(item.summary.requests, "request")}`
      : "saved snapshot";
    if (
      !window.confirm(
        `Restore database from "${item.filename}" (${countText})?\n\nPrideLogix will automatically save a pre-restore safety backup of your current database before restoring.`
      )
    ) {
      return;
    }
    run(async () => {
      const res = await api.restoreLocalBackup(item.filename);
      const safetyNote = res.safety_backup_filename
        ? ` Safety backup saved as ${res.safety_backup_filename}.`
        : "";
      return {
        change: "backup-restore",
        text: `Restored database from ${res.source_name} (${plural(res.summary.bookings, "booking")}, ${plural(res.summary.requests, "request")}).${safetyNote}`,
      };
    });
  };

  const processModelFile = (file: File) => {
    run(async () => {
      const res = await api.uploadModelFile(file);
      return {
        change: "model-upload",
        text: `Hot-plugged & verified ${res.label} (${res.contract_id}, SHA ${res.checkpoint_sha256.slice(0, 10)}…). Now active for live staffing predictions.`,
      };
    });
  };

  const handleLogUploadChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    processLogFile(file);
  };

  const handleBackupUploadChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    processBackupUpload(file);
  };

  const handleModelUploadChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    processModelFile(file);
  };

  const handleLogDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDraggingLog(false);
    if (isPending || backendOffline) return;
    const file = e.dataTransfer.files?.[0];
    if (file) processLogFile(file);
  };

  const handleBackupDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDraggingBackup(false);
    if (isPending || backendOffline) return;
    const file = e.dataTransfer.files?.[0];
    if (file) processBackupUpload(file);
  };

  const handleModelDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDraggingModel(false);
    if (isPending || backendOffline) return;
    const file = e.dataTransfer.files?.[0];
    if (file) processModelFile(file);
  };

  const handleActivateModel = (bundleId: string, selector: string, label: string) =>
    run(async () => {
      const res = await api.activateModel(bundleId, selector);
      return {
        change: "model-activate",
        text: `Switched active staffing policy to ${res.label || label} (${res.contract_id}, commit probe=${res.smoke_test.commit_action}).`,
      };
    });

  const handleDeleteBundle = (bundleId: string) => {
    if (!window.confirm(`Remove hot-plugged model bundle "${bundleId}" from database/models/?`)) return;
    run(async () => {
      const res = await api.deleteModelBundle(bundleId);
      return {
        change: "model-delete",
        text: res.fell_back_to_builtin
          ? `Removed "${bundleId}" and restored the built-in default PPO+ policy.`
          : `Removed custom model bundle "${bundleId}".`,
      };
    });
  };

  const handleRefreshForecast = () =>
    run(async () => {
      const res = await api.refreshForecast();
      const count = res.published.length;
      return {
        warning: count === 0,
        change: "forecast-refresh",
        text:
          count > 0
            ? `Published ${plural(count, "monthly forecast issue")} for ${activePolicyName} advance staffing predictions.`
            : "No prior monthly operations history found yet. Import an operations log (.sqlite) first.",
      };
    });

  const handleBackup = () =>
    run(async () => {
      const backup = await api.createBackup();
      return {
        change: "backup-create",
        text: `Local SQLite backup saved to ${backup.filename ?? backup.backup_path} (SHA-256 ${backup.sha256.slice(0, 12)}…).`,
      };
    });

  const handleShutdown = () => {
    if (!window.confirm("Shut down the local PrideLogix application now?")) return;
    run(async () => {
      await api.shutdownApp();
      return { warning: true, text: "PrideLogix is shutting down. You may close this browser tab." };
    });
  };

  return (
    <main className="page-main">
      <PageHeader
        title="Operations settings"
        description="Import validated warehouse operations logs (.sqlite), create or restore local SQLite database backups in one click, hot-plug verified DRL staffing models, and verify solver health."
        aside={
          <span className="sync-badge tabular" title="Local change version (live across tabs)">
            <span className={`sync-dot${backendOffline ? " off" : ""}`} aria-hidden="true" />
            Sync v{changes?.change_version ?? sys?.runtime.change_version ?? 0}
          </span>
        }
      />

      <OfflineBanner show={backendOffline} />
      <NoticeBanner notice={notice} onDismiss={() => setNotice(null)} />

      {/* 1. Operations Log Importer (17-Table Exchange Format) */}
      <section className="panel" aria-labelledby="importer-title">
        <div className="panel-header">
          <div>
            <h2 id="importer-title">
              <Upload size={16} aria-hidden="true" className="h-icon" />
              Operations log importer (17-table exchange file)
            </h2>
            <p>
              Import historical warehouse logs (such as a populated template file). Validated against the schema
              contract, archived under <code>database/imports/</code>, and automatically publishes causal monthly
              forecasts for {activePolicyName}.
            </p>
          </div>
        </div>

        <label
          className={`dropzone${draggingLog ? " dragging" : ""}${isPending || backendOffline ? " disabled" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!isPending && !backendOffline) setDraggingLog(true);
          }}
          onDragLeave={() => setDraggingLog(false)}
          onDrop={handleLogDrop}
        >
          <span className="dropzone-icon" aria-hidden="true">
            <Upload size={22} />
          </span>
          <span className="dropzone-copy">
            <strong>{isPending ? "Processing request…" : "Import operations log (.sqlite)"}</strong>
            <span>Drop a PrideLogix 17-table operations log file here, or click to browse this PC.</span>
          </span>
          <span className="btn primary sm">Choose .sqlite log</span>
          <input
            type="file"
            accept=".sqlite,.db"
            disabled={isPending || backendOffline}
            onChange={handleLogUploadChange}
            className="sr-only"
          />
        </label>

        <div className="settings-actions">
          <a
            className="btn"
            href="/api/v1/system/template"
            download="PrideLogix-operations-log-template.sqlite"
          >
            <FileSpreadsheet size={15} aria-hidden="true" />
            Download blank template (.sqlite)
          </a>
          <button
            type="button"
            className="btn"
            disabled={isPending || backendOffline}
            onClick={handleRefreshForecast}
          >
            <RefreshCw size={15} aria-hidden="true" className={isPending ? "spin" : undefined} />
            Refresh {activePolicyName} forecast
          </button>
          {sys?.can_shutdown && (
            <button
              type="button"
              className="btn danger"
              disabled={isPending}
              onClick={handleShutdown}
            >
              <Power size={15} aria-hidden="true" />
              Exit PrideLogix
            </button>
          )}
        </div>
      </section>

      {/* 2. Database Backups & One-Click Restore (43-Table Runtime Snapshot) */}
      <section className="panel" aria-labelledby="backups-title">
        <div className="panel-header compact">
          <div>
            <h2 id="backups-title">
              <ArchiveRestore size={16} aria-hidden="true" className="h-icon" />
              Database backups &amp; restore
            </h2>
            <p>
              Save or restore full <code>schedule.db</code> snapshots (bookings, rosters, overrides, clients, and model
              settings) directly in the browser without restarting or handling WAL files. Restoring always saves an
              automatic <code>pre-restore</code> safety copy first.
            </p>
          </div>
          <div className="model-actions-cell">
            {backupsData && (
              <span className="badge neutral tabular">{plural(backupsData.backups.length, "backup")}</span>
            )}
            <button
              type="button"
              className="btn primary sm"
              disabled={isPending || backendOffline}
              onClick={handleBackup}
            >
              <Download size={14} aria-hidden="true" />
              Create local backup
            </button>
          </div>
        </div>

        <label
          className={`dropzone model-dropzone${draggingBackup ? " dragging" : ""}${
            isPending || backendOffline ? " disabled" : ""
          }`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!isPending && !backendOffline) setDraggingBackup(true);
          }}
          onDragLeave={() => setDraggingBackup(false)}
          onDrop={handleBackupDrop}
        >
          <span className="dropzone-icon" aria-hidden="true">
            <ArchiveRestore size={20} />
          </span>
          <span className="dropzone-copy">
            <strong>{isPending ? "Verifying & restoring backup…" : "Restore from backup file (.sqlite)"}</strong>
            <span>
              Drop a PrideLogix database backup (e.g. <code>schedule-YYYYMMDDTHHMMSSZ.sqlite</code>) from any folder
              or USB drive, or restore a saved backup from the list below.
            </span>
          </span>
          <span className="btn sm">Choose backup .sqlite</span>
          <input
            type="file"
            accept=".sqlite,.db"
            disabled={isPending || backendOffline}
            onChange={handleBackupUploadChange}
            className="sr-only"
          />
        </label>

        {backupsQuery.isPending ? (
          <LoadingBlock rows={2} height={40} label="Scanning local database backups…" />
        ) : backupsQuery.isError || !backupsData ? (
          <ErrorState
            title="Could not load local backups."
            error={backupsQuery.error}
            onRetry={() => void backupsQuery.refetch()}
          />
        ) : backupsData.backups.length === 0 ? (
          <EmptyState icon={Database} title="No local backups saved yet.">
            Click <strong>Create local backup</strong> above to save an atomic snapshot under{" "}
            <code>database/backups/</code>.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data-table dense tabular">
              <thead>
                <tr>
                  <th>Backup file</th>
                  <th>Contents</th>
                  <th className="num">Size</th>
                  <th>Saved · MYT</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {backupsData.backups.map((bk) => (
                  <tr key={bk.filename}>
                    <td>
                      <strong>{bk.filename}</strong>
                      <div className="cell-sub">
                        <span className={`badge ${bk.kind === "pre_restore" ? "neutral" : "info"}`}>
                          {bk.kind === "pre_restore" ? "Auto safety backup" : "Manual backup"}
                        </span>
                      </div>
                    </td>
                    <td>
                      {bk.valid && bk.summary ? (
                        <>
                          <strong>{plural(bk.summary.bookings, "booking")}</strong> ·{" "}
                          {plural(bk.summary.requests, "request")}
                          <div className="cell-sub">
                            {plural(bk.summary.customers, "client")} · Schema {bk.summary.alembic_version} (
                            {bk.summary.table_count} tables)
                          </div>
                        </>
                      ) : (
                        <span className="text-err">{bk.error ?? "Invalid SQLite backup"}</span>
                      )}
                    </td>
                    <td className="num nowrap">{formatFileSize(bk.size_bytes)}</td>
                    <td className="nowrap">{mytDateTime(bk.modified_at)}</td>
                    <td className="nowrap">
                      <div className="model-actions-cell">
                        <button
                          type="button"
                          className="btn sm primary"
                          disabled={!bk.valid || isPending || backendOffline}
                          onClick={() => handleRestoreSavedBackup(bk)}
                        >
                          <ArchiveRestore size={13} aria-hidden="true" />
                          Restore
                        </button>
                        <a
                          className="btn sm"
                          href={`/api/v1/system/backups/${encodeURIComponent(bk.filename)}/download`}
                          download={bk.filename}
                          title={`Download ${bk.filename}`}
                        >
                          <Download size={13} aria-hidden="true" />
                        </a>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 3. Model, Solver & Database Health Strip */}
      <section className="panel" aria-labelledby="health-title">
        <div className="panel-header compact">
          <div>
            <h2 id="health-title">
              <Cpu size={16} aria-hidden="true" className="h-icon" />
              Model, solver &amp; database health
            </h2>
            <p>Live local verification of the active DRL staffing checkpoint, OR-Tools CP-SAT solver, and SQLite store.</p>
          </div>
        </div>

        {statusQuery.isPending ? (
          <LoadingBlock rows={2} height={58} label="Checking local database, staffing model, and solver…" />
        ) : statusQuery.isError || !sys ? (
          <ErrorState
            title="Could not verify system status."
            error={statusQuery.error}
            onRetry={() => void statusQuery.refetch()}
          />
        ) : (
          <div className="kpi-strip">
            <Kpi
              icon={ShieldCheck}
              label="Active Staffing Policy"
              value={sys.policy.active}
              sub={
                sys.policy.status === "verified"
                  ? `${sys.policy.tag ?? sys.policy.label} · SHA ${sys.policy.checkpoint_sha256?.slice(0, 10) ?? "—"}…`
                  : sys.policy.label
              }
              tone={sys.policy.status === "verified" ? "ok" : "warn"}
            />
            <Kpi
              icon={Cpu}
              label="Crew Solver"
              value={sys.solver.name}
              sub={`Status: ${sys.solver.status}`}
              tone={sys.solver.status === "ready" ? "ok" : "warn"}
            />
            <Kpi
              icon={Database}
              label="Active Database"
              value={<span className="db-path-val">{sys.db_path}</span>}
              sub={sys.packaged ? "Packaged Windows desktop app" : "Local system folder database"}
            />
            <Kpi
              icon={CalendarCheck2}
              label="Monthly Forecast"
              value={formatMonth(sys.forecast.target_month)}
              sub={
                sys.forecast.status === "available"
                  ? `Active (${sys.forecast.model ?? "causal issue"})`
                  : "Awaiting operations log import"
              }
              tone={sys.forecast.status === "available" ? "info" : "warn"}
            />
          </div>
        )}
      </section>

      {/* 4. DRL Staffing Model Registry (Hot-Plug) */}
      <section className="panel" aria-labelledby="models-title">
        <div className="panel-header compact">
          <div>
            <h2 id="models-title">
              <Layers size={16} aria-hidden="true" className="h-icon" />
              DRL staffing model (Hot-Plug)
            </h2>
            <p>
              Swap between trained <code>MaskablePPO</code> and <code>MaskableDoubleDQN</code> models live without
              rebuilding or restarting. Accepts either a standalone SB3 checkpoint <code>.zip</code> or a full
              manifest bundle <code>.zip</code> (stored under <code>database/models/</code>).
            </p>
          </div>
          {models && (
            <span className={`badge ${models.active.status === "verified" ? "ok" : "warn"}`}>
              {models.active.short_name} · {models.active.tag ?? models.active.bundle_id}
            </span>
          )}
        </div>

        {models?.env_override && (
          <div className="banner info" role="status">
            <strong>Locked by PRIDELOGIX_PPO_RUN environment override.</strong> Unset that variable to switch models
            from the UI.
          </div>
        )}

        <label
          className={`dropzone model-dropzone${draggingModel ? " dragging" : ""}${
            isPending || backendOffline || models?.env_override ? " disabled" : ""
          }`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!isPending && !backendOffline && !models?.env_override) setDraggingModel(true);
          }}
          onDragLeave={() => setDraggingModel(false)}
          onDrop={handleModelDrop}
        >
          <span className="dropzone-icon" aria-hidden="true">
            <Layers size={20} />
          </span>
          <span className="dropzone-copy">
            <strong>{isPending ? "Verifying & loading DRL model…" : "Hot-plug DRL model (.zip)"}</strong>
            <span>
              Drop a standalone checkpoint (e.g. <code>ppo-on-15.zip</code>, <code>dqn-on-14.zip</code>) or a full
              manifest bundle <code>.zip</code>. Verified before activation.
            </span>
          </span>
          <span className="btn sm">Upload model .zip</span>
          <input
            type="file"
            accept=".zip"
            disabled={isPending || backendOffline || Boolean(models?.env_override)}
            onChange={handleModelUploadChange}
            className="sr-only"
          />
        </label>

        {modelsQuery.isPending ? (
          <LoadingBlock rows={2} height={42} label="Loading installed DRL models…" />
        ) : modelsQuery.isError || !models ? (
          <ErrorState
            title="Could not load installed DRL models."
            error={modelsQuery.error}
            onRetry={() => void modelsQuery.refetch()}
          />
        ) : (
          <div className="table-wrap">
            <table className="data-table dense tabular">
              <thead>
                <tr>
                  <th>Bundle / Model</th>
                  <th>Policy</th>
                  <th>Contract</th>
                  <th>SHA-256</th>
                  <th>Source</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {models.bundles.map((bundle) => {
                  if (bundle.error || bundle.candidates.length === 0) {
                    return (
                      <tr key={`${bundle.source}-${bundle.bundle_id}`}>
                        <td>
                          <strong>{bundle.bundle_id}</strong>
                          <div className="cell-sub text-err">{bundle.error ?? "No usable checkpoints"}</div>
                        </td>
                        <td colSpan={3} className="text-muted">
                          —
                        </td>
                        <td>
                          <span className="badge neutral">{bundle.source}</span>
                        </td>
                        <td className="nowrap">
                          {bundle.removable && (
                            <button
                              type="button"
                              className="btn sm danger"
                              disabled={isPending || backendOffline}
                              onClick={() => handleDeleteBundle(bundle.bundle_id)}
                            >
                              <Trash2 size={13} aria-hidden="true" />
                              Remove
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  }
                  return bundle.candidates.map((cand, idx) => (
                    <tr
                      key={`${bundle.source}-${bundle.bundle_id}-${cand.selector}-${cand.file}`}
                      className={cand.is_active ? "row-active-model" : undefined}
                    >
                      <td>
                        <strong>{cand.tag}</strong>
                        <div className="cell-sub">
                          {bundle.bundle_id === "builtin" ? "Built-in default bundle" : `Bundle: ${bundle.bundle_id}`}
                          {" · "}
                          <code>{cand.selector}</code>
                        </div>
                      </td>
                      <td className="nowrap">
                        <span className={`badge ${cand.use_forecast ? "info" : "neutral"}`}>{cand.short_name}</span>
                        <div className="cell-sub">
                          {cand.algorithm === "ppo" ? "MaskablePPO" : "MaskableDoubleDQN"}
                        </div>
                      </td>
                      <td className="nowrap">
                        <span className="mono-tag">{cand.contract_id}</span>
                      </td>
                      <td className="nowrap">
                        <span className="mono-tag">{cand.sha256.slice(0, 12)}…</span>
                      </td>
                      <td className="nowrap">
                        <span className={`badge ${bundle.source === "custom" ? "warn" : "neutral"}`}>
                          {bundle.source === "builtin" ? "Built-in" : bundle.source === "env" ? "Env" : "Hot-plug"}
                        </span>
                      </td>
                      <td className="nowrap">
                        <div className="model-actions-cell">
                          {cand.is_active ? (
                            <span className="badge ok">
                              <CheckCircle2 size={12} aria-hidden="true" />
                              Active
                            </span>
                          ) : (
                            <button
                              type="button"
                              className="btn sm primary"
                              disabled={isPending || backendOffline || models.env_override}
                              onClick={() => handleActivateModel(bundle.bundle_id, cand.selector, cand.label)}
                            >
                              Activate
                            </button>
                          )}
                          {bundle.removable && idx === 0 && (
                            <button
                              type="button"
                              className="btn sm"
                              title={`Remove custom bundle ${bundle.bundle_id}`}
                              disabled={isPending || backendOffline}
                              onClick={() => handleDeleteBundle(bundle.bundle_id)}
                            >
                              <Trash2 size={13} aria-hidden="true" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ));
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 5. Imported Operations Logs Ledger */}
      <section className="panel" aria-labelledby="imports-title">
        <div className="panel-header compact">
          <div>
            <h2 id="imports-title">
              <FolderArchive size={16} aria-hidden="true" className="h-icon" />
              Imported operations logs
            </h2>
            <p>Audit trail of validated SQLite history imports recorded in this database.</p>
          </div>
          {sys && (
            <span className="badge neutral tabular">{plural(sys.imports.length, "import")}</span>
          )}
        </div>

        {statusQuery.isPending ? (
          <LoadingBlock rows={2} height={38} />
        ) : !sys || sys.imports.length === 0 ? (
          <EmptyState icon={HardDrive} title="No operations logs imported yet.">
            Import a validated <code>.sqlite</code> warehouse log above to populate 24-month demand history,
            activate {activePolicyName} staffing predictions, and populate the Client Analysis directory.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data-table dense tabular">
              <thead>
                <tr>
                  <th>Source file</th>
                  <th>Dataset ID</th>
                  <th>Month coverage</th>
                  <th className="num">Inbound records</th>
                  <th className="num">Flagged outbound</th>
                  <th>SHA-256</th>
                  <th>Imported · MYT</th>
                </tr>
              </thead>
              <tbody>
                {sys.imports.map((imp) => {
                  const cov = imp.summary?.coverage;
                  const monthCount = Array.isArray(cov?.months_covered)
                    ? cov.months_covered.length
                    : typeof cov?.months_covered === "number"
                    ? cov.months_covered
                    : null;
                  const outboundCount = imp.summary?.flagged_outbound_ids?.length ?? 0;
                  return (
                    <tr key={`${imp.dataset_id}-${imp.content_digest}`}>
                      <td>
                        <strong>{imp.source_name}</strong>
                      </td>
                      <td>
                        <span className="mono-tag">{imp.dataset_id}</span>
                      </td>
                      <td className="nowrap">
                        {cov?.first_month
                          ? `${cov.first_month} → ${cov.last_month}${monthCount ? ` (${monthCount}m)` : ""}`
                          : "—"}
                      </td>
                      <td className="num">
                        <strong>{imp.summary?.counts?.inbound_requests ?? "—"}</strong>
                      </td>
                      <td className="num">
                        {outboundCount > 0 ? (
                          <span className="badge warn">{outboundCount} excluded</span>
                        ) : (
                          <span className="text-muted">0</span>
                        )}
                      </td>
                      <td>
                        <span className="mono-tag">{imp.content_digest.slice(0, 12)}…</span>
                      </td>
                      <td className="nowrap">{mytDateTime(imp.imported_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
