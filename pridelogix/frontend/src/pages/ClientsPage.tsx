import { useQuery } from "@tanstack/react-query";
import { BarChart3, Building2, UserCheck } from "lucide-react";
import { useState } from "react";
import { NoticeBanner, OfflineBanner, PageHeader, ViewSwitcher, type ViewTab } from "../components/ui";
import { api } from "../lib/api";
import type { RuntimeChangesResponse } from "../lib/schemas";
import { ClientAnalysisPanel } from "./clients/ClientAnalysisPanel";
import { ClientLookupPanel } from "./clients/ClientLookupPanel";
import { IdentityReviewPanel } from "./clients/IdentityReviewPanel";
import type { Notice } from "./manager/useManagerAction";

interface ClientsPageProps {
  changes?: RuntimeChangesResponse;
  backendOffline: boolean;
}

type ClientsTab = "analysis" | "lookup" | "identity";

export function ClientsPage({ changes, backendOffline }: ClientsPageProps) {
  const [tab, setTab] = useState<ClientsTab>("analysis");
  const [selectedClientId, setSelectedClientId] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  const clientsQuery = useQuery({
    queryKey: ["clients"],
    queryFn: api.getClients,
  });

  const matchesQuery = useQuery({
    queryKey: ["customer-matches"],
    queryFn: api.getCustomerMatches,
  });

  const pendingGroups =
    matchesQuery.data?.grouped_pending.length ?? clientsQuery.data?.pending_unmatched_groups ?? 0;

  const tabs: ViewTab<ClientsTab>[] = [
    { id: "analysis", label: "Client Analysis", icon: BarChart3 },
    { id: "lookup", label: "Client Lookup", icon: Building2 },
    {
      id: "identity",
      label: "Identity Review",
      icon: UserCheck,
      badge: pendingGroups > 0 ? pendingGroups : null,
      badgeTone: "warn",
    },
  ];

  const handleInspectClient = (customerId: string) => {
    setSelectedClientId(customerId);
    setTab("lookup");
  };

  return (
    <main className="page-main">
      <PageHeader
        title="Client analysis & directory"
        description="Analyze per-client inbound demand and arrival patterns, edit client profiles and aliases directly in the local database, and resolve unmatched company names."
      />

      <div className="view-bar">
        <ViewSwitcher
          idPrefix="cl"
          tabs={tabs}
          value={tab}
          onChange={setTab}
          ariaLabel="Client analysis sections"
        />
        <div className="view-bar-meta">
          <span className="sync-badge tabular" title="Local change version (live across tabs)">
            <span className={`sync-dot${backendOffline ? " off" : ""}`} aria-hidden="true" />
            Sync v{changes?.change_version ?? 0}
          </span>
        </div>
      </div>

      <OfflineBanner show={backendOffline} />
      <NoticeBanner notice={notice} onDismiss={() => setNotice(null)} />

      <div role="tabpanel" id={`cl-panel-${tab}`} aria-labelledby={`cl-tab-${tab}`}>
        {tab === "analysis" && (
          <ClientAnalysisPanel
            clientsQuery={clientsQuery}
            onInspectClient={handleInspectClient}
            onOpenIdentityReview={() => setTab("identity")}
          />
        )}
        {tab === "lookup" && (
          <ClientLookupPanel
            clientsQuery={clientsQuery}
            selectedClientId={selectedClientId}
            onSelectClient={setSelectedClientId}
            notify={setNotice}
          />
        )}
        {tab === "identity" && (
          <IdentityReviewPanel
            matchesQuery={matchesQuery}
            notify={setNotice}
            onOpenClient={handleInspectClient}
          />
        )}
      </div>
    </main>
  );
}
