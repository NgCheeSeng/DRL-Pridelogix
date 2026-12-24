import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CalendarRange, RefreshCw, TrendingUp, Users } from "lucide-react";
import { useState } from "react";
import { NoticeBanner, OfflineBanner, PageHeader, ViewSwitcher, type ViewTab } from "../components/ui";
import { api } from "../lib/api";
import type { Navigate } from "../lib/routes";
import type { RuntimeChangesResponse } from "../lib/schemas";
import { OutlookPanel } from "./manager/OutlookPanel";
import { RosterPanel } from "./manager/RosterPanel";
import { ShiftPanel } from "./manager/ShiftPanel";
import { useManagerAction, type Notice } from "./manager/useManagerAction";

interface ManagerPageProps {
  changes?: RuntimeChangesResponse;
  backendOffline: boolean;
  onNavigate: Navigate;
}

type ManagerTab = "shift" | "roster" | "planning";

const TABS: ViewTab<ManagerTab>[] = [
  { id: "shift", label: "Shift Work", icon: CalendarRange },
  { id: "roster", label: "Roster & Staffing", icon: Users },
  { id: "planning", label: "Advance Planning", icon: TrendingUp },
];

export function ManagerPage({ changes, backendOffline, onNavigate }: ManagerPageProps) {
  const [tab, setTab] = useState<ManagerTab>("shift");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [chosenDay, setChosenDay] = useState<string | null>(null);
  const businessDay = changes?.business_day ?? "";
  const selectedDay = chosenDay ?? businessDay;
  const { mutate: run, isPending: refreshing } = useManagerAction(setNotice);

  const shiftQuery = useQuery({
    queryKey: ["shift", selectedDay],
    queryFn: () => api.getShift(selectedDay),
    enabled: !!selectedDay && tab !== "planning",
  });

  const selectDay = (day: string | null) => setChosenDay(day && day === businessDay ? null : day);

  const refresh = () =>
    run(async () => {
      await api.refreshClock();
      return { change: "manual-clock-refresh", text: "Checked due clock updates and refreshed all workspace views." };
    });

  return (
    <main className="page-main">
      <PageHeader
        title="Inbound operations"
        description="Run today's inbound shift, set next week's crew, and see PPO+ / CP-SAT staffing plans — all on this PC's local database."
      />

      <div className="view-bar">
        <ViewSwitcher idPrefix="ws" tabs={TABS} value={tab} onChange={setTab} ariaLabel="Workspace sections" />
        <div className="view-bar-meta">
          <span className="sync-badge tabular" title="Local change version (live across tabs)">
            <span className={`sync-dot${backendOffline ? " off" : ""}`} aria-hidden="true" />
            Sync v{changes?.change_version ?? shiftQuery.data?.change_version ?? 0}
          </span>
          <button type="button" className="btn sm" disabled={refreshing || backendOffline} onClick={refresh}>
            <RefreshCw size={14} aria-hidden="true" className={refreshing ? "spin" : undefined} />
            Check due updates
          </button>
        </div>
      </div>

      <OfflineBanner show={backendOffline} />

      {changes?.history_coverage_ended && (
        <div className="banner warn" role="status">
          <AlertTriangle size={18} aria-hidden="true" />
          <div>
            <strong>Synthetic history coverage ended ({changes.history_coverage?.last_month}):</strong> continuing
            on the live Malaysia clock and local operations without wrapping history.
          </div>
        </div>
      )}

      <NoticeBanner notice={notice} onDismiss={() => setNotice(null)} />

      <div role="tabpanel" id={`ws-panel-${tab}`} aria-labelledby={`ws-tab-${tab}`}>
        {tab === "shift" && (
          <ShiftPanel
            selectedDay={selectedDay}
            businessDay={businessDay}
            onSelectDay={selectDay}
            shiftQuery={shiftQuery}
            notify={setNotice}
          />
        )}
        {tab === "roster" && (
          <RosterPanel
            selectedDay={selectedDay}
            businessDay={businessDay}
            onSelectDay={selectDay}
            shiftQuery={shiftQuery}
            notify={setNotice}
          />
        )}
        {tab === "planning" && <OutlookPanel onNavigate={onNavigate} />}
      </div>
    </main>
  );
}
