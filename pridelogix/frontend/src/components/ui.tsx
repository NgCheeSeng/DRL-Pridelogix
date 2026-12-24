/**
 * Small shared presentation primitives (page header, pill view switcher, KPI cells,
 * loading / empty / error states, notice banner). Pure markup on top of styles.css.
 */
import { AlertTriangle, CheckCircle2, Info, RotateCw, X, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import type { Notice } from "../pages/manager/useManagerAction";

export function PageHeader({
  eyebrow,
  title,
  description,
  aside,
}: {
  eyebrow?: string;
  title: string;
  description?: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className="page-header">
      <div className="page-header-copy">
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {aside && <div className="page-header-aside">{aside}</div>}
    </div>
  );
}

export interface ViewTab<T extends string> {
  id: T;
  label: string;
  icon?: LucideIcon;
  badge?: number | null;
  badgeTone?: "warn" | "info" | "err";
}

export function ViewSwitcher<T extends string>({
  tabs,
  value,
  onChange,
  ariaLabel,
  idPrefix,
}: {
  tabs: ViewTab<T>[];
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  idPrefix: string;
}) {
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const idx = tabs.findIndex((t) => t.id === value);
    const next = tabs[(idx + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    onChange(next.id);
    document.getElementById(`${idPrefix}-tab-${next.id}`)?.focus();
  };
  return (
    <div className="view-switcher" role="tablist" aria-label={ariaLabel} onKeyDown={onKeyDown}>
      {tabs.map(({ id, label, icon: Icon, badge, badgeTone }) => {
        const selected = id === value;
        return (
          <button
            key={id}
            id={`${idPrefix}-tab-${id}`}
            type="button"
            role="tab"
            className="view-tab"
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(id)}
          >
            {Icon && <Icon size={15} aria-hidden="true" />}
            {label}
            {badge != null && badge > 0 && (
              <span className={`tab-count ${badgeTone ?? "warn"} tabular`} aria-label={`${badge} pending`}>
                {badge}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export type Tone = "ok" | "warn" | "err" | "info" | "neutral";

export function Kpi({
  label,
  value,
  sub,
  tone,
  icon: Icon,
  onClick,
  actionLabel,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  tone?: Tone;
  icon?: LucideIcon;
  onClick?: () => void;
  actionLabel?: string;
}) {
  const body = (
    <>
      <span className="kpi-label">
        {Icon && <Icon size={14} aria-hidden="true" />}
        {label}
      </span>
      <span className="kpi-value tabular">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
      {onClick && actionLabel && <span className="kpi-action">{actionLabel} →</span>}
    </>
  );
  const cls = `kpi${tone ? ` tone-${tone}` : ""}${onClick ? " clickable" : ""}`;
  return onClick ? (
    <button type="button" className={cls} onClick={onClick}>
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  );
}

export function LoadingBlock({ rows = 3, height = 44, label = "Loading…" }: { rows?: number; height?: number; label?: string }) {
  return (
    <div className="loading-block" role="status" aria-live="polite">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton" style={{ height }} />
      ))}
    </div>
  );
}

export function ErrorState({
  title = "Could not load this view.",
  error,
  onRetry,
}: {
  title?: string;
  error?: unknown;
  onRetry?: () => void;
}) {
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : null;
  return (
    <div className="banner err state-banner" role="alert">
      <AlertTriangle size={18} aria-hidden="true" />
      <div className="state-copy">
        <strong>{title}</strong>
        {message && <span>{message}</span>}
      </div>
      {onRetry && (
        <button type="button" className="btn sm" onClick={onRetry}>
          <RotateCw size={13} aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  icon: Icon = Info,
  title,
  children,
  tone = "neutral",
  action,
}: {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
  tone?: "neutral" | "ok" | "info" | "warn";
  action?: ReactNode;
}) {
  return (
    <div className={`empty-state tone-${tone}`}>
      <span className="empty-icon" aria-hidden="true">
        <Icon size={20} />
      </span>
      <div className="empty-copy">
        <strong>{title}</strong>
        {children && <span>{children}</span>}
      </div>
      {action}
    </div>
  );
}

export function NoticeBanner({ notice, onDismiss }: { notice: Notice | null; onDismiss: () => void }) {
  if (!notice) return null;
  return (
    <div className={`banner ${notice.kind} notice-banner`} role="status">
      {notice.kind === "ok" ? (
        <CheckCircle2 size={18} aria-hidden="true" />
      ) : (
        <AlertTriangle size={18} aria-hidden="true" />
      )}
      <span className="state-copy">{notice.text}</span>
      <button type="button" className="icon-btn" aria-label="Dismiss message" onClick={onDismiss}>
        <X size={15} aria-hidden="true" />
      </button>
    </div>
  );
}

export function OfflineBanner({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div className="banner err" role="alert">
      <AlertTriangle size={18} aria-hidden="true" />
      <div>
        <strong>Local backend unreachable.</strong> Start PrideLogix locally to resume updates (no internet
        connection required).
      </div>
    </div>
  );
}

export function SegmentPill({ segment }: { segment: string }) {
  return <span className={`seg-pill seg-${segment}`}>{segment}</span>;
}
