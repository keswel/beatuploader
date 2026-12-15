import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { BeatStarsCredentialsDialog } from "@/components/beatstars-credentials-dialog";
import { ConnectInBrowserDialog } from "@/components/connect-in-browser-dialog";
import { PROVIDER_LABEL } from "@/components/upload-job-row";
import { api, ApiError } from "@/lib/api";
import type { PlatformOut } from "@/lib/types";

/**
 * One line for a failed connect or disconnect. The backend's own message
 * already says what went wrong; anything else means the request never got an
 * answer, i.e. the local engine stopped, so say that and what to do.
 */
export function platformErrorText(
  action: "connect" | "disconnect",
  displayName: string,
  err: unknown,
): string {
  if (err instanceof ApiError) return `Couldn't ${action} ${displayName}: ${err.detail}`;
  const outcome =
    action === "connect"
      ? `${displayName} wasn't connected`
      : `${displayName} is still connected`;
  return `${outcome}: Beatuploader's engine isn't responding. Restart Beatuploader and try again.`;
}

/**
 * Connecting a platform, shared by the Platforms page and the Upload page's
 * "Connect" buttons. BeatStars signs in with email + SMS code in our own
 * dialog; OAuth platforms open the system browser while this polls for the
 * new connection. Render `dialogs` somewhere in the tree, and show `error`
 * (null unless the last connect failed) next to the button.
 */
export function useConnectPlatform(platform: PlatformOut | undefined) {
  const qc = useQueryClient();
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [credentialsOpen, setCredentialsOpen] = useState(false);
  // Desktop: consent happens in the system browser, so poll until the local
  // backend's callback records the connection (or give up after 5 min).
  // Holds connected_at at click time, so a Reauthorize waits for a NEW stamp.
  const [awaitingBrowser, setAwaitingBrowser] = useState<false | { since: string | null }>(
    false,
  );

  useEffect(() => {
    if (!awaitingBrowser) return;
    const poll = setInterval(
      () => qc.invalidateQueries({ queryKey: ["platforms"] }),
      2000,
    );
    const giveUp = setTimeout(() => {
      setAwaitingBrowser(false);
      setConnecting(false);
    }, 5 * 60_000);
    return () => {
      clearInterval(poll);
      clearTimeout(giveUp);
    };
  }, [awaitingBrowser, qc]);

  useEffect(() => {
    if (
      awaitingBrowser &&
      platform?.status === "connected" &&
      platform.connected_at !== awaitingBrowser.since
    ) {
      setAwaitingBrowser(false);
      setConnecting(false);
    }
  }, [awaitingBrowser, platform?.status, platform?.connected_at]);

  const displayName = platform ? PROVIDER_LABEL[platform.provider] ?? platform.provider : "";

  const connect = async () => {
    if (!platform || platform.configured === false) return;
    setError(null);
    if (platform.provider === "beatstars") {
      setCredentialsOpen(true);
      return;
    }
    setConnecting(true);
    try {
      // The backend opens the consent page in the system browser; poll until
      // the connection shows up.
      await api.platforms.connect(platform.provider);
      setAwaitingBrowser({ since: platform.connected_at });
    } catch (err) {
      setConnecting(false);
      setError(platformErrorText("connect", displayName, err));
    }
  };

  const dialogs = platform ? (
    <>
      {platform.provider === "beatstars" && (
        <BeatStarsCredentialsDialog open={credentialsOpen} onOpenChange={setCredentialsOpen} />
      )}
      <ConnectInBrowserDialog
        provider={platform.provider}
        displayName={displayName}
        open={awaitingBrowser !== false}
        onCancel={() => {
          setAwaitingBrowser(false);
          setConnecting(false);
        }}
      />
    </>
  ) : null;

  return { connect, connecting, error, dialogs };
}
