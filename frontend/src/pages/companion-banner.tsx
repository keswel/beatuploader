import { useEffect, useState } from "react";
import { Check, X } from "lucide-react";
import { Logo } from "@/components/logo";
import { followTheme } from "@/lib/theme";
import { api } from "@/lib/api";
import type { CompanionExport } from "@/lib/types";
import { cn } from "@/lib/utils";

// How far the fill goes in each phase, and how it gets there. FL doesn't say
// how far along it is, so the fill eases toward a stop short of full and
// only completes when the render is done.
const FILL: Record<CompanionExport["phase"], { width: number; transition: string }> = {
  driving: { width: 35, transition: "width 6s cubic-bezier(0.2, 0.6, 0.3, 1)" },
  rendering: { width: 92, transition: "width 25s cubic-bezier(0.1, 0.5, 0.2, 1)" },
  done: { width: 100, transition: "width 400ms cubic-bezier(0.2, 0.8, 0.2, 1)" },
  failed: { width: 100, transition: "width 400ms cubic-bezier(0.2, 0.8, 0.2, 1)" },
};

/**
 * The banner the shell shows top-centre on FL Studio from a render's start
 * until a moment after it ends (desktop/src-tauri/src/companion.rs), so a
 * producer whose cursor is taken over knows why. Click-through and never
 * focused; the shell shows and hides it, this page says what's happening.
 */
export function CompanionBannerPage() {
  const [current, setCurrent] = useState<CompanionExport | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    let since = -1;
    void (async () => {
      while (!ctrl.signal.aborted) {
        try {
          const next = await api.companion.window(since, 25, ctrl.signal);
          since = next.version;
          followTheme(next.theme);
          // Kept once it ends, so the text doesn't blank while the shell
          // hides the window.
          if (next.export) setCurrent(next.export);
        } catch {
          if (ctrl.signal.aborted) return;
          await new Promise((r) => setTimeout(r, 1000));
        }
      }
    })();
    return () => ctrl.abort();
  }, []);

  // Each export's fill starts from empty: jump to 0 without a transition,
  // then let the phase's transition run from there on the next frames.
  const phase = current?.phase ?? null;
  const [fill, setFill] = useState({ width: 0, transition: "none" });
  useEffect(() => {
    if (phase === null) return;
    if (phase !== "driving") {
      setFill(FILL[phase]);
      return;
    }
    setFill({ width: 0, transition: "none" });
    let inner = 0;
    const outer = requestAnimationFrame(() => {
      inner = requestAnimationFrame(() => setFill(FILL.driving));
    });
    return () => {
      cancelAnimationFrame(outer);
      cancelAnimationFrame(inner);
    };
  }, [phase, current?.project]);

  const project = current?.project ?? "your beat";
  // Once exported, FL isn't needed any more: the files are in Beatuploader
  // (and a bubble run uploads them on its own). Say it's optional to keep it
  // open, not an instruction to close it, and without calling it a
  // "project" (producers say beat, song...).
  const text =
    phase === "done"
      ? `Done! ${project} is exported, so you don't need to keep it open.`
      : phase === "failed"
        ? `Couldn't export ${project}. Open Beatuploader to see why.`
        : `Exporting ${project}, this will only take a few seconds`;

  return (
    <div className="fixed inset-0 flex items-start justify-center p-1.5">
      <div
        role="status"
        className="relative flex h-11 min-w-0 max-w-full items-center overflow-hidden rounded-full bg-raised shadow-over-fl"
      >
        <div
          aria-hidden
          className={cn(
            "absolute inset-y-0 left-0",
            phase === "failed" ? "bg-red-500/25" : "bg-lilac/30",
          )}
          style={{ width: `${fill.width}%`, transition: fill.transition }}
        />
        <span className="relative flex min-w-0 items-center gap-2.5 pl-3 pr-5 text-[13px] font-medium">
          <span className="relative flex h-6 w-6 shrink-0 items-center justify-center">
            <Logo className="h-5 w-5" />
            {(phase === "done" || phase === "failed") && (
              <span
                className={cn(
                  "absolute -bottom-1 -right-1 flex h-3.5 w-3.5 items-center justify-center rounded-full ring-2 ring-raised",
                  phase === "done" ? "bg-emerald-500 text-zinc-950" : "bg-red-500 text-zinc-950",
                )}
              >
                {phase === "done" ? (
                  <Check className="h-2.5 w-2.5" strokeWidth={3.5} />
                ) : (
                  <X className="h-2.5 w-2.5" strokeWidth={3.5} />
                )}
              </span>
            )}
          </span>
          <span className="truncate">{text}</span>
        </span>
      </div>
    </div>
  );
}
