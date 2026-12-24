import { useMutation, useQueryClient } from "@tanstack/react-query";
import { invalidateWorkspaceQueries } from "../../lib/sync";

export type Notice = { kind: "ok" | "err" | "warn"; text: string };
export type Notify = (notice: Notice | null) => void;
type Outcome = { text?: string; warning?: boolean; change?: string };

export function useManagerAction(notify: Notify) {
  const cache = useQueryClient();
  return useMutation({
    mutationFn: (action: () => Promise<Outcome>) => action(),
    onMutate: () => notify(null),
    onError: (error) => notify({ kind: "err", text: error.message }),
    onSuccess: ({ change, text, warning }) => {
      if (text) notify({ kind: warning ? "warn" : "ok", text });
      if (change) invalidateWorkspaceQueries(cache, change);
    },
  });
}
