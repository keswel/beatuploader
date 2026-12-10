import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Copy, Sparkles, X } from "lucide-react";
import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/target";

const CONTACT_EMAIL = "hello@beatuploader.app";
// Saved by the local backend (localStorage starts empty every launch, since
// the app gets a new port) and injected into index.html. Gated so the
// website's build-time prerender, which has no `document`, can load this module.
const DISMISSED_AT_LAUNCH =
  IS_DESKTOP &&
  document.querySelector<HTMLMetaElement>('meta[name="beatuploader-dev-notice"]')?.content ===
  "dismissed";

/**
 * Desktop: a friendly heads-up that the app is early, with where to report
 * problems. The address copies on click because mailto: links don't reliably
 * reach a mail client from inside the app's webview.
 */
export function DevNotice() {
  const [dismissed, setDismissed] = useState(DISMISSED_AT_LAUNCH);
  const [copied, setCopied] = useState(false);

  const copyAddress = async () => {
    try {
      await navigator.clipboard.writeText(CONTACT_EMAIL);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked: the address is on screen to copy by hand.
    }
  };

  const dismiss = () => {
    setDismissed(true);
    api.prefs.update({ dev_notice_dismissed: true }).catch(() => {
      // Not saved: it shows again next launch.
    });
  };

  return (
    <AnimatePresence initial={false}>
      {!dismissed && (
        <motion.div
          initial={{ opacity: 0, y: -8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.35, ease: [0.32, 0.72, 0, 1] }}
          className="mb-4 rounded-xl bg-sunken shadow-pressed px-4 py-2.5 flex items-center gap-3 text-xs"
        >
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-raised shadow-raised shrink-0">
            <Sparkles className="h-3.5 w-3.5 text-zinc-300" />
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-zinc-200 font-medium">
              Hey! Beatuploader is still in early development
            </div>
            <div className="text-zinc-500 mt-0.5">
              You might run into a few quirks. If something breaks or feels off,
              email us at{" "}
              <button
                type="button"
                onClick={copyAddress}
                className="inline-flex items-center gap-1 text-zinc-300 hover:text-zinc-100 transition-colors"
                title="Copy the address"
              >
                {CONTACT_EMAIL}
                {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
              </button>{" "}
              and we'll sort it out. Thanks for trying it!
            </div>
          </div>
          <button
            type="button"
            onClick={dismiss}
            className="text-zinc-500 hover:text-zinc-300 transition-colors shrink-0"
            aria-label="Dismiss"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
