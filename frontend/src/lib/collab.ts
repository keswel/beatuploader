import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import { useFeature } from "@/lib/features";

const KEY = ["collab"];

/** Friends and shared tracks. `watching`: they're on screen, so keep up with
 * downloads and who's online; otherwise only often enough for the "new" dot. */
export function useCollab(watching: boolean) {
  return useQuery({
    queryKey: KEY,
    queryFn: api.collab.get,
    // Sharing starts from the FL companion, so it comes with it.
    enabled: useFeature("companion"),
    refetchInterval: watching ? 2000 : 15_000,
  });
}

/** Whether a friend has shared something the producer hasn't seen. */
export function useNewFromFriends(): boolean {
  const { data } = useCollab(false);
  return data?.tracks.some((t) => t.versions.some((v) => !v.seen)) ?? false;
}

/** Runs a change, then reloads. Its error belongs next to the button. */
export function useCollabAction() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<void>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await qc.invalidateQueries({ queryKey: KEY });
      return true;
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "That didn't work. Try again.");
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { run, busy, error };
}
