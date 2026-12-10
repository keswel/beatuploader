import { AlertCircle, CheckCircle2, Loader2, Music2, RotateCcw, X } from "lucide-react";
import { motion } from "motion/react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { AuthedImage } from "@/components/authed-image";
import { cn, formatBytes } from "@/lib/utils";
import type { UploadOut, UploadStatus } from "@/lib/types";

export const PROVIDER_LABEL: Partial<Record<string, string>> = {
  beatstars: "BeatStars",
  youtube: "YouTube",
  soundcloud: "SoundCloud",
};

// Same order the backend runs targets in (jobs.py `_TARGET_ORDER`).
const TARGET_ORDER = ["beatstars", "soundcloud", "spotify", "audiomack", "bandcamp", "youtube"];

// One line per platform: what it's doing now, or how it ended. Partial
// failures are only visible here; the job's own status says "Done".
function TargetLines({ targets }: { targets: UploadOut["targets"] }) {
  const providers = Object.keys(targets).sort(
    (a, b) => TARGET_ORDER.indexOf(a) - TARGET_ORDER.indexOf(b),
  );
  if (providers.length === 0) return null;
  return (
    <ul className="mt-1.5 space-y-0.5 text-xs">
      {providers.map((provider) => {
        const t = targets[provider];
        const label = PROVIDER_LABEL[provider] ?? provider;
        let text: string;
        if (t.status === "uploading") {
          text = `${t.detail ?? "Starting"} · ${t.progress}%`;
        } else if (t.status === "failed") {
          text = t.error ?? "Failed";
        } else if (t.status === "done") {
          // Google keeps uploads from its unaudited API apps private, and
          // Beatuploader's is still in review; say where to publish it.
          text = provider === "youtube" ? "Done · private, publish it in YouTube Studio" : "Done";
        } else {
          text = "Waiting for its turn";
        }
        return (
          <li key={provider} className="flex items-center gap-1.5 min-w-0">
            <span className="text-zinc-400 shrink-0">{label}</span>
            <span className="text-zinc-700 shrink-0">·</span>
            <span
              className={cn(
                "truncate",
                t.status === "failed" ? "text-red-400" : "text-zinc-500",
              )}
              title={text}
            >
              {text}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** Labels of the platforms that failed; a retry re-runs only these. */
export function failedPlatforms(job: UploadOut): string[] {
  return Object.entries(job.targets)
    .filter(([, t]) => t.status === "failed")
    .map(([provider]) => PROVIDER_LABEL[provider] ?? provider);
}

/** One upload job: per-platform progress or errors, plus retry and remove. */
export function UploadJobRow({
  job,
  onRemove,
  onRetry,
  retrying,
}: {
  job: UploadOut;
  onRemove: () => void;
  onRetry: () => void;
  retrying: boolean;
}) {
  const failed = failedPlatforms(job);

  const canRetry = failed.length > 0 && (job.status === "failed" || job.status === "done");
  // The backend refuses to remove a running job: its platforms may still publish.
  const running = job.status === "queued" || job.status === "uploading";

  const statusBadge = {
    queued: <Badge variant="outline">Queued</Badge>,
    uploading: (
      <Badge variant="default" className="gap-1">
        <Loader2 className="h-2.5 w-2.5 animate-spin" /> Uploading
      </Badge>
    ),
    done: (
      <Badge variant="success" className="gap-1">
        <CheckCircle2 className="h-2.5 w-2.5" /> Done
      </Badge>
    ),
    failed: (
      <Badge variant="destructive" className="gap-1">
        <AlertCircle className="h-2.5 w-2.5" /> Failed
      </Badge>
    ),
  }[job.status as UploadStatus];

  return (
    <motion.div
      layout
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={{ duration: 0.3, ease: [0.32, 0.72, 0, 1] }}
      className="flex flex-wrap sm:flex-nowrap items-center gap-3 sm:gap-4 px-4 sm:px-5 py-3 sm:py-3.5 overflow-hidden"
    >
      <div className="h-9 w-9 rounded-lg bg-sunken shadow-pressed flex items-center justify-center shrink-0 overflow-hidden">
        <AuthedImage
          src={job.has_artwork ? `/uploads/${job.id}/artwork` : null}
          alt={job.filename}
          className="h-full w-full object-cover"
          fallback={<Music2 className="h-4 w-4 text-zinc-500" />}
        />
      </div>
      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between gap-3">
          <div className="text-sm font-medium truncate">{job.filename}</div>
          <div className="text-xs text-zinc-500 tabular-nums shrink-0">
            {formatBytes(job.size_bytes)}
          </div>
        </div>
        {job.status === "uploading" && (
          <div className="mt-2 flex items-center gap-3">
            <Progress value={job.progress} className="flex-1" />
            <div className="text-xs text-zinc-500 tabular-nums w-9 text-right">
              {job.progress}%
            </div>
          </div>
        )}
        {job.status !== "queued" && <TargetLines targets={job.targets} />}
        {job.error && (
          <div className="mt-1 text-xs text-red-400 truncate">{job.error}</div>
        )}
      </div>
      {/* On narrow screens the action cluster wraps to a new row under the filename
          instead of crushing against it. ml-auto pushes it right when wrapped. */}
      <div className="flex items-center gap-2 shrink-0 ml-auto sm:ml-0">
        {/* A job with a failed platform shows what to do about it, not "Done". */}
        {canRetry ? null : statusBadge}
        {canRetry && (
          <Button
            variant="secondary"
            size="sm"
            className="h-7 gap-1.5 px-2.5"
            onClick={onRetry}
            disabled={retrying}
            title={`Upload to ${failed.join(" and ")} again. Platforms that worked aren't touched.`}
          >
            {retrying ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RotateCcw className="h-3.5 w-3.5" />
            )}
            Retry {failed.length === 1 ? failed[0] : "failed"}
          </Button>
        )}
        {!running && (
          <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onRemove}>
            <X className="h-3.5 w-3.5" />
          </Button>
        )}
      </div>
    </motion.div>
  );
}
