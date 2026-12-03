import { useState } from "react";
import { Check, Copy, Loader2, Mail } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { PlatformProvider } from "@/lib/types";

const ACCESS_EMAIL = "hello@beatuploader.app";

interface Props {
  provider: PlatformProvider;
  displayName: string;
  open: boolean;
  /** Closing it stops waiting for the browser. */
  onCancel: () => void;
}

/**
 * Desktop OAuth runs in the system browser (Google blocks embedded webviews),
 * so this window explains where to look while the platforms list polls for
 * the new connection.
 *
 * YouTube also gets tester-list help. While the Google app is unverified,
 * Google refuses accounts that aren't on its tester list, and it does so on
 * its own error page without redirecting back to us. The app can't detect
 * that, so the explanation is shown up front.
 */
export function ConnectInBrowserDialog({ provider, displayName, open, onCancel }: Props) {
  // YouTube's consent screen is Google's sign-in page.
  const signInWith = provider === "youtube" ? "Google" : displayName;
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onCancel()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Finish connecting in your browser</DialogTitle>
          <DialogDescription>
            We opened {signInWith} in your web browser. Sign in, allow access to
            {" "}{displayName}, and this window will update by itself.
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2 text-sm text-zinc-400">
          <Loader2 className="h-4 w-4 animate-spin" />
          Waiting for you to finish in the browser…
        </div>

        {provider === "youtube" && <YouTubeTesterHelp />}

        <div className="flex justify-end">
          <Button variant="ghost" size="sm" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function YouTubeTesterHelp() {
  const [opening, setOpening] = useState(false);
  const [copied, setCopied] = useState(false);

  const emailFromGmail = async () => {
    setOpening(true);
    try {
      await api.platforms.requestYoutubeAccess();
    } finally {
      setOpening(false);
    }
  };

  const copyAddress = async () => {
    try {
      await navigator.clipboard.writeText(ACCESS_EMAIL);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked: the address is on screen to copy by hand.
    }
  };

  return (
    <div className="rounded-lg border border-zinc-800/80 bg-zinc-900/40 p-4 space-y-3">
      <div className="text-sm font-medium text-zinc-200">
        Google says Beatuploader “has not completed the Google verification
        process”?
      </div>
      <p className="text-xs text-zinc-400 leading-relaxed">
        No worries, that just means you're not on our list yet. YouTube uploads
        are in early access while Google reviews the app, so we add people by
        hand. Send us the Google account you use for YouTube and we'll add you
        as soon as we can. BeatStars works in the meantime.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={emailFromGmail} disabled={opening}>
          {opening ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Mail className="h-3.5 w-3.5" />
          )}
          Email us from Gmail
        </Button>
        <button
          type="button"
          onClick={copyAddress}
          className="inline-flex items-center gap-1.5 text-xs text-zinc-400 hover:text-zinc-200 transition-colors"
          title="Copy the address"
        >
          or {ACCESS_EMAIL}
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
        </button>
      </div>
    </div>
  );
}
