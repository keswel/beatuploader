import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Logo } from "@/components/logo";
import { api } from "@/lib/api";

/**
 * The banner the shell shows top-centre on FL Studio while a render drives
 * FL's windows (desktop/src-tauri/src/companion.rs), so a producer whose
 * cursor is taken over knows why. Click-through and never focused; the shell
 * shows and hides it, this page only says which project.
 */
export function CompanionBannerPage() {
  const [project, setProject] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    let since = -1;
    void (async () => {
      while (!ctrl.signal.aborted) {
        try {
          const next = await api.companion.window(since, 25, ctrl.signal);
          since = next.version;
          // Kept after driving ends, so the text doesn't blank while the
          // shell hides the window.
          if (next.driving_project) setProject(next.driving_project);
        } catch {
          if (ctrl.signal.aborted) return;
          await new Promise((r) => setTimeout(r, 1000));
        }
      }
    })();
    return () => ctrl.abort();
  }, []);

  return (
    <div className="fixed inset-0 flex items-start justify-center p-1.5">
      <div
        role="status"
        className="flex h-11 min-w-0 max-w-full items-center gap-2.5 rounded-full bg-raised pl-2 pr-4 text-[13px] font-medium shadow-raised"
      >
        <span className="relative flex h-8 w-8 shrink-0 items-center justify-center">
          <Logo className="h-5 w-5" />
          <Loader2 className="absolute inset-0 h-8 w-8 animate-spin text-lilac" strokeWidth={1.5} />
        </span>
        <span className="truncate">
          Exporting {project ?? "your beat"}, this will only take a few seconds
        </span>
      </div>
    </div>
  );
}
