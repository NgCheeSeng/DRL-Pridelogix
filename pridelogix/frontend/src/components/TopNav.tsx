import { BarChart3, Clock, LayoutDashboard, Plus, Settings2, WifiOff, Warehouse, type LucideIcon } from "lucide-react";
import { formatMytClock } from "../lib/format";
import { handleInAppLink, type AppRoute, type Navigate } from "../lib/routes";
import type { RuntimeChangesResponse } from "../lib/schemas";

interface TopNavProps {
  currentPath: AppRoute;
  onNavigate: Navigate;
  changes?: RuntimeChangesResponse;
  backendOffline: boolean;
}

const PRIMARY: Array<{ path: AppRoute; label: string; icon: LucideIcon }> = [
  { path: "/", label: "Workspace", icon: LayoutDashboard },
  { path: "/clients", label: "Client Analysis", icon: BarChart3 },
  { path: "/settings", label: "Operations Settings", icon: Settings2 },
];

export function TopNav({ currentPath, onNavigate, changes, backendOffline }: TopNavProps) {
  return (
    <header className="masthead">
      <div className="masthead-inner">
        <a
          href="/"
          className="brand-block"
          onClick={(e) => handleInAppLink(e, "/", onNavigate)}
          aria-label="PrideLogix workspace home"
        >
          <span className="brand-mark" aria-hidden="true">
            <Warehouse size={18} strokeWidth={2.2} />
          </span>
          <span className="brand-name">PRIDELOGIX</span>
        </a>

        <nav className="nav-links" aria-label="Primary navigation">
          {PRIMARY.map(({ path, label, icon: Icon }) => (
            <a
              key={path}
              href={path}
              className="nav-link"
              aria-current={currentPath === path ? "page" : undefined}
              onClick={(e) => handleInAppLink(e, path, onNavigate)}
            >
              <Icon size={15} aria-hidden />
              {label}
            </a>
          ))}
        </nav>

        <div className="masthead-meta">
          <a
            href="/booking"
            className="nav-action"
            aria-current={currentPath === "/booking" ? "page" : undefined}
            title="Manually add a booking or test booking-to-shift sync"
            onClick={(e) => handleInAppLink(e, "/booking", onNavigate)}
          >
            <Plus size={14} aria-hidden="true" />
            Manual Booking
          </a>
          <span className="meta-divider" aria-hidden="true" />
          <span className="meta-pill demo">Local warehouse system</span>
          {backendOffline ? (
            <span className="meta-pill offline" role="status">
              <WifiOff size={14} aria-hidden="true" />
              Local server offline
            </span>
          ) : (
            <span className="meta-pill tabular" title="Current Malaysia business time from local backend">
              <Clock size={14} aria-hidden="true" />
              {formatMytClock(changes?.as_of)}
            </span>
          )}
        </div>
      </div>
    </header>
  );
}
