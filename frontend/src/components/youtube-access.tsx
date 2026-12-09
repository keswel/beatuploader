import { useId, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/target";
import { cn } from "@/lib/utils";
import type { YouTubeAccessOut } from "@/lib/types";

/**
 * Desktop: whether the producer has asked to be added to the YouTube tester
 * list. While Google reviews the app, only testers can connect YouTube, so the
 * app asks for the Google account up front (the Send to toggle, the welcome).
 */
export function useYouTubeAccess() {
  const prefs = useQuery({
    queryKey: ["prefs"],
    queryFn: api.prefs.get,
    enabled: IS_DESKTOP,
    staleTime: Infinity,
  });
  return {
    loaded: prefs.isSuccess,
    prefs: prefs.data,
    requestedFor: prefs.data?.youtube_access_requested_at
      ? prefs.data.youtube_access_email
      : null,
  };
}

/** The Google account field and its Request button. */
export function YouTubeAccessForm({
  label = "Request access",
  onRequested,
  autoFocus,
}: {
  label?: string;
  onRequested?: (out: YouTubeAccessOut) => void;
  autoFocus?: boolean;
}) {
  const inputId = useId();
  const errorId = useId();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setError(null);
    try {
      const out = await api.platforms.youtubeAccessRequest(email.trim());
      // Before the refetch, so a caller showing a "sent" state has it in place
      // when the prefs say the request exists.
      onRequested?.(out);
      await qc.invalidateQueries({ queryKey: ["prefs"] });
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 422
          ? "That doesn't look like an email address."
          : err instanceof ApiError
            ? err.detail
            : "Couldn't send your request. Try again in a moment.",
      );
    } finally {
      setSending(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-1.5">
      <div className="flex flex-wrap gap-2">
        <label htmlFor={inputId} className="sr-only">
          Google account you use for YouTube
        </label>
        <Input
          id={inputId}
          type="email"
          required
          maxLength={254}
          autoComplete="email"
          autoFocus={autoFocus}
          placeholder="you@gmail.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          aria-invalid={!!error || undefined}
          aria-describedby={error ? errorId : undefined}
          className="w-auto min-w-0 flex-1 basis-44"
        />
        <Button type="submit" disabled={sending}>
          {sending && <Loader2 className="animate-spin" />}
          {sending ? "Sending…" : label}
        </Button>
      </div>
      {sending && (
        <p className="text-[11.5px] text-zinc-500" role="status">
          This can take up to a minute the first time.
        </p>
      )}
      {error && (
        <p id={errorId} className="text-[11.5px] text-red-400" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

/** Opens a prefilled email in the producer's own Gmail; nothing is sent from the app. */
export function GmailFallback({ className }: { className?: string }) {
  const [opening, setOpening] = useState(false);
  return (
    <button
      type="button"
      disabled={opening}
      onClick={async () => {
        setOpening(true);
        try {
          await api.platforms.requestYoutubeAccess();
        } catch {
          // The browser didn't open; the form above still works.
        } finally {
          setOpening(false);
        }
      }}
      className={cn(
        "focus-ring rounded text-[12px] text-lilac-ink underline decoration-lilac/50 underline-offset-2 transition-colors hover:decoration-lilac disabled:opacity-60",
        className,
      )}
    >
      Email us from Gmail instead
    </button>
  );
}
