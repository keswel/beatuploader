import { FlaskConical } from "lucide-react";
import { IS_SANDBOX } from "@/lib/sandbox";

/** Sandbox only: says the platforms are fake, so nobody mistakes it for the
 * real app and wonders where an upload went. */
export function SandboxBanner() {
  if (!IS_SANDBOX) return null;
  return (
    <div
      role="status"
      className="mb-4 flex items-center gap-2 rounded-xl bg-sunken px-4 py-2 text-xs text-amber-400 shadow-pressed"
    >
      <FlaskConical className="h-3.5 w-3.5 shrink-0" />
      <span>
        <b>Sandbox.</b> BeatStars and YouTube are fake here. Nothing is sent to them, and your
        real data isn&apos;t used.
      </span>
    </div>
  );
}
