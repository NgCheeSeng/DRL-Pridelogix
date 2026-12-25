import { QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "./api";

const CHANNEL_NAME = "pridelogix-local-sync";

/**
 * Query roots that hold workspace data derived from the shared local database.
 * Every one of these is refreshed after a local write, a cross-tab broadcast, or a
 * backend `change_version` bump. Any other non-clock query is refreshed as well so a
 * newly added view can never silently drift out of sync.
 */
export const WORKSPACE_QUERY_KEYS = [
  "shift",
  "shift-week",
  "weekly-roster",
  "outlook",
  "clients",
  "client-detail",
  "customer-matches",
  "system-status",
  "system-models",
  "system-backups",
] as const;

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        refetchOnWindowFocus: true,
        staleTime: 2_000,
      },
    },
  });
}

export function broadcastDataChange(reason: string): void {
  try {
    if (typeof BroadcastChannel !== "undefined") {
      const ch = new BroadcastChannel(CHANNEL_NAME);
      ch.postMessage({ type: "invalidate", reason, at: Date.now() });
      ch.close();
    }
  } catch {
    // Ignore when BroadcastChannel is unsupported (e.g. JSDOM)
  }
}

function refreshWorkspace(qc: QueryClient, includeClock: boolean): void {
  // A new clock response must not immediately refetch itself.
  // Covers every WORKSPACE_QUERY_KEYS root (and any other non-clock view) in one pass.
  void qc.invalidateQueries({
    predicate: ({ queryKey }) => (queryKey[0] === "changes" ? includeClock : true),
  });
}

export function invalidateWorkspaceQueries(qc: QueryClient, reason: string): void {
  refreshWorkspace(qc, true);
  broadcastDataChange(reason);
}

/**
 * Shared TanStack Query revision synchroniser across tabs and reconnects.
 * Uses BroadcastChannel for instant local cross-tab invalidation and TanStack Query's
 * built-in background refetch on `/api/v1/changes` (no manual setInterval loops).
 */
export function useRealtimeChanges() {
  const qc = useQueryClient();
  const lastVersionRef = useRef<string | null>(null);

  const query = useQuery({
    queryKey: ["changes"],
    queryFn: api.getChanges,
    refetchInterval: 1000,
    refetchIntervalInBackground: true,
    retry: false,
  });

  useEffect(() => {
    if (!query.data) return;
    const v = `${query.data.business_day}:${query.data.change_version}`;
    if (lastVersionRef.current !== null && v !== lastVersionRef.current) {
      refreshWorkspace(qc, false);
    }
    lastVersionRef.current = v;
  }, [query.data?.business_day, query.data?.change_version, qc]);

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const ch = new BroadcastChannel(CHANNEL_NAME);
    ch.onmessage = () => {
      refreshWorkspace(qc, true);
    };
    return () => ch.close();
  }, [qc]);

  return query;
}
