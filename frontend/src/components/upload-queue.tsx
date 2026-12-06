import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, ArrowRight, CheckCircle2, Loader2 } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PROVIDER_LABEL, UploadJobRow } from "@/components/upload-job-row";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { UploadOut } from "@/lib/types";

const needsAttention = (job: UploadOut) =>
  job.status === "failed" || Object.values(job.targets).some((t) => t.status === "failed");

function summary(job: UploadOut): string {
  if (job.status === "queued") return "Waiting to start";
  if (job.status === "uploading") {
    const active = Object.entries(job.targets).find(([, t]) => t.status === "uploading");
    if (active) return `${PROVIDER_LABEL[active[0]] ?? active[0]} ${active[1].progress}%`;
    return `${job.progress}%`;
  }
  if (job.status === "failed") return "Failed";
  return needsAttention(job) ? "Done, with a problem" : "Done";
}

/**
 * The bottom bar's left side: the latest upload at a glance, and the recent
 * ones (with retry and remove) one click away.
 */
export function UploadQueue({ jobs }: { jobs: UploadOut[] }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  const deleteUpload = useMutation({
    mutationFn: api.uploads.delete,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });
  const retryUpload = useMutation({
    mutationFn: api.uploads.retry,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const recent = jobs.slice(0, 5);
  const latest = recent[0];
  if (!latest) {
    return (
      <div className="min-w-0 flex-1 truncate px-2.5 text-[12.5px] text-zinc-600">
        No uploads yet. They show up here while they run.
      </div>
    );
  }

  const attention = recent.filter(needsAttention).length;
  const running = latest.status === "queued" || latest.status === "uploading";

  return (
    <div ref={ref} className="relative min-w-0 flex-1">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className={cn(
          "flex h-10 max-w-full items-center gap-2.5 rounded-[10px] pl-2.5 pr-3 text-left transition-[background-color,box-shadow] duration-150 hover:bg-raised hover:shadow-raised focus-visible:outline-2 focus-visible:outline-lilac/70",
          open && "bg-raised shadow-raised",
        )}
      >
        {running ? (
          <Loader2 className="h-[18px] w-[18px] shrink-0 animate-spin text-lilac" strokeWidth={2.5} />
        ) : needsAttention(latest) ? (
          <AlertCircle className="h-[18px] w-[18px] shrink-0 text-red-400" />
        ) : (
          <CheckCircle2 className="h-[18px] w-[18px] shrink-0 text-emerald-400" />
        )}
        <span className="min-w-0">
          <span className="block truncate text-[13px] font-medium">{latest.filename}</span>
          <span className="block truncate text-[11.5px] tabular-nums text-zinc-500">
            {summary(latest)}
          </span>
        </span>
        {attention > 0 && (
          <span className="ml-1 inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-[11.5px] font-medium text-red-400 ring-1 ring-inset ring-red-500/35">
            <span className="h-1.5 w-1.5 rounded-full bg-red-500" />
            {attention} need{attention === 1 ? "s" : ""} attention
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 6 }}
            transition={{ duration: 0.18, ease: [0.32, 0.72, 0, 1] }}
            className="absolute bottom-[calc(100%+10px)] left-0 z-30 w-[min(460px,calc(100vw-7rem))] overflow-hidden rounded-2xl bg-raised shadow-pop"
          >
            <div className="flex items-center justify-between border-b border-hair px-4 py-2.5">
              <div className="text-sm font-medium">Recent uploads</div>
              <Link
                to="/dashboard"
                className="inline-flex items-center gap-1 text-xs text-zinc-500 transition-colors hover:text-foreground"
              >
                All uploads
                <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
            <div className="max-h-[50vh] divide-y divide-hair overflow-y-auto">
              {recent.map((job) => (
                <UploadJobRow
                  key={job.id}
                  job={job}
                  onRemove={() => deleteUpload.mutate(job.id)}
                  onRetry={() => retryUpload.mutate(job.id)}
                  retrying={retryUpload.isPending && retryUpload.variables === job.id}
                />
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
