import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { ImageIcon, Loader2, X } from "lucide-react";
import { Logo } from "@/components/logo";
import { AuthedImage } from "@/components/authed-image";
import { Button } from "@/components/ui/button";
import { Input, fieldClass } from "@/components/ui/input";
import { TagInput, parseTags } from "@/components/tag-input";
import { PROVIDER_LABEL } from "@/components/upload-job-row";
import { ResetToTemplate } from "@/components/reset-to-template";
import { SharePanel, useShare } from "@/components/share-panel";
import { bpmProblem, Field, GenreInput, PlatformCheck } from "@/components/upload-fields";
import { followTheme } from "@/lib/theme";
import { api, ApiError } from "@/lib/api";
import { useNewFromFriends } from "@/lib/collab";
import { usePlatforms } from "@/lib/platforms";
import { useAuth } from "@/lib/auth";
import { KEY_MAX_CHARS, TITLE_MAX_CHARS, beatstarsTags, tagNote } from "@/lib/limits";
import { cn, ICON_STROKE } from "@/lib/utils";
import type {
  CollabShareOut,
  CompanionForm,
  CompanionMode,
  CompanionRunOut,
  CompanionWindowOut,
  PlatformProvider,
  UploadOut,
} from "@/lib/types";

/**
 * The bubble the shell pins to FL Studio's bottom-right corner (see
 * desktop/src-tauri/src/companion.rs). The shell sizes its window by the mode
 * this page sets: a logo (collapsed), the logo with the project name (hover),
 * or the panel (expanded). Render & upload renders the project open in FL and
 * uploads it; Render & share gives it to friends. FL's windows are driven
 * meanwhile, so the shell hides the bubble until FL renders on its own.
 */
export function CompanionPage() {
  const [win, setWin] = useState<CompanionWindowOut | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    let since = -1;
    void (async () => {
      while (!ctrl.signal.aborted) {
        try {
          const next = await api.companion.window(since, 25, ctrl.signal);
          since = next.version;
          followTheme(next.theme);
          setWin(next);
        } catch {
          if (ctrl.signal.aborted) return;
          await new Promise((r) => setTimeout(r, 1000));
        }
      }
    })();
    return () => ctrl.abort();
  }, []);
  const mode = win?.mode ?? "collapsed";
  const modeNow = useRef(mode);
  modeNow.current = mode;
  const setMode = useCallback((next: CompanionMode) => {
    modeNow.current = next;
    setWin((w) => (w ? { ...w, mode: next } : w));
    void api.companion.setMode(next).catch(() => {});
  }, []);

  const qc = useQueryClient();
  const { refresh: refreshUser } = useAuth();
  const { data: open, dataUpdatedAt } = useQuery({
    queryKey: ["fl-studio", "open"],
    queryFn: api.flStudio.open,
    refetchInterval: mode === "collapsed" ? false : 3000,
  });
  // This window lives for the whole session, so what it last heard can be
  // long out of date (FL opened since, a platform connected in the main
  // window). Ask again each time the bubble is hovered or opened, and don't
  // name a project until FL has answered since.
  const [askedAt, setAskedAt] = useState(0);
  const wasCollapsed = useRef(true);
  useEffect(() => {
    if (mode === "collapsed") {
      wasCollapsed.current = true;
      return;
    }
    if (wasCollapsed.current) {
      wasCollapsed.current = false;
      setAskedAt(Date.now());
      void qc.invalidateQueries({ queryKey: ["fl-studio", "open"] });
    }
    if (mode === "expanded") {
      void qc.invalidateQueries({ queryKey: ["platforms"] });
      // The description template may have changed in Settings since.
      void refreshUser().catch(() => {});
    }
  }, [mode, qc, refreshUser]);
  const known = dataUpdatedAt >= askedAt;
  const project = known ? (open?.project ?? null) : null;
  const projectLabel = known ? (project ?? "Unsaved project") : "FL Studio";

  // Both live here, not in the panel, so collapsing it loses nothing.
  const job = useJob();
  const uploadStatus = jobStatus(job.run, job.upload);
  const sharing = useShare();
  const [tab, setTab] = useState<Tab>("upload");
  const status = tab === "share" ? shareStatus(sharing.share) : uploadStatus;
  const newFromFriends = useNewFromFriends();
  const form = useCompanionForm(project);

  return (
    <Shell>
      <AnimatePresence initial={false} mode="popLayout">
        {mode === "expanded" ? (
          <motion.div
            key="panel"
            className="h-full w-full"
            style={{ transformOrigin: "100% 100%" }}
            // The shell widens the window's clip a frame or two after the
            // mode changes; starting just after keeps the first frames whole.
            initial={{ opacity: 0, scale: 0.94, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0, transition: { duration: 0.26, ease: SMOOTH, delay: 0.03 } }}
            exit={{ opacity: 0, scale: 0.94, y: 8, transition: { duration: 0.16, ease: SMOOTH } }}
          >
            <Panel
              projectLabel={projectLabel}
              companion={form}
              job={job}
              status={uploadStatus}
              project={project}
              sharing={sharing}
              tab={tab}
              onTab={setTab}
              newFromFriends={newFromFriends}
              onClose={() => setMode("collapsed")}
            />
          </motion.div>
        ) : (
          <motion.button
            key="bubble"
            type="button"
            style={{ transformOrigin: "100% 50%" }}
            initial={{ opacity: 0, scale: 0.85 }}
            animate={{ opacity: 1, scale: 1, transition: { duration: 0.2, ease: SMOOTH } }}
            exit={{ opacity: 0, scale: 0.85, transition: { duration: 0.12, ease: SMOOTH } }}
            // Read the mode now, not when this rendered: after a click the
            // bubble animates out with its old handlers, and leaving it then
            // must not collapse the panel that just opened.
            onMouseEnter={() => modeNow.current === "collapsed" && setMode("hover")}
            onMouseLeave={() => modeNow.current === "hover" && setMode("collapsed")}
            onClick={() => setMode("expanded")}
            className="flex h-11 items-center rounded-full bg-raised p-1 text-[13px] font-medium shadow-over-fl transition-[box-shadow] duration-150 active:translate-y-px active:shadow-pressed focus-ring"
            aria-label="Upload or share this beat with Beatuploader"
          >
            {/* Opens once FL has named the project, so the text doesn't change
                mid-slide (a fraction of a second after the hover). */}
            <PillLabel open={mode === "hover" && known} status={status} projectLabel={projectLabel} />
            <Badge status={status} dot={newFromFriends} />
          </motion.button>
        )}
      </AnimatePresence>
    </Shell>
  );
}

// As the app: the sidebar's spring, and its ease for distance-based moves.
const SPRING = { type: "spring", stiffness: 380, damping: 32 } as const;
const SMOOTH = [0.22, 1, 0.36, 1] as const;

/** The project name and "Upload", sliding out of the logo on hover. */
function PillLabel({
  open,
  status,
  projectLabel,
}: {
  open: boolean;
  status: Status;
  projectLabel: string;
}) {
  return (
    <motion.span
      aria-hidden={!open}
      initial={false}
      animate={open ? { width: "auto", opacity: 1 } : { width: 0, opacity: 0 }}
      transition={{
        // Opening waits a frame for the shell to widen the clip.
        width: { ...SPRING, delay: open ? 0.03 : 0 },
        opacity: { duration: open ? 0.2 : 0.1, ease: SMOOTH, delay: open ? 0.08 : 0 },
      }}
      // The label keeps its full width while the pill grows over it, so it's
      // revealed, not re-cut ("titl…") on every frame.
      className="flex max-w-[236px] justify-end overflow-hidden whitespace-nowrap"
    >
      <span className="flex w-max max-w-[236px] shrink-0 items-center gap-1.5 pl-3 pr-2.5">
        <span className="truncate">{pillText(status, projectLabel)}</span>
        {status.kind === "idle" && (
          <>
            <span className="text-zinc-500">·</span>
            <span className="text-lilac-ink">Upload</span>
          </>
        )}
      </span>
    </motion.span>
  );
}

/** Pins the page's content to the bottom-right of the window, which the shell
 * pins to FL's bottom-right and clips to what's shown. The inset leaves room
 * for the shadow. */
function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 flex items-end justify-end overflow-hidden p-1.5">
      {children}
    </div>
  );
}

// ---------------------------------------------------------------- status

type Status =
  | { kind: "idle" }
  | { kind: "rendering"; message: string }
  | { kind: "uploading"; progress: number }
  | { kind: "done"; pill: string }
  | { kind: "failed"; pill: string; message: string };

function jobStatus(run: CompanionRunOut | null, upload: UploadOut | undefined): Status {
  if (!run) return { kind: "idle" };
  if (run.phase === "rendering") return { kind: "rendering", message: run.message };
  if (run.phase === "failed") return { kind: "failed", pill: "Upload failed", message: run.message };
  if (!upload || upload.status === "queued" || upload.status === "uploading") {
    return { kind: "uploading", progress: upload?.progress ?? 0 };
  }
  if (upload.status === "done") return { kind: "done", pill: "Uploaded" };
  return { kind: "failed", pill: "Upload failed", message: "The upload failed." };
}

function shareStatus(share: CollabShareOut | null): Status {
  if (!share) return { kind: "idle" };
  if (share.phase === "done") return { kind: "done", pill: "Shared" };
  if (share.phase === "failed") {
    return { kind: "failed", pill: "Sharing failed", message: share.message };
  }
  return { kind: "rendering", message: share.message };
}

function pillText(status: Status, projectLabel: string): string {
  switch (status.kind) {
    case "idle":
      return projectLabel;
    case "rendering":
      return "Rendering…";
    case "uploading":
      return `Uploading ${status.progress}%`;
    case "done":
    case "failed":
      return status.pill;
  }
}

/** The logo, with a ring for progress, a corner mark for done or failed, and
 * one for something new from a friend. */
function Badge({ status, dot }: { status: Status; dot: boolean }) {
  const r = 17;
  const circumference = 2 * Math.PI * r;
  const fraction =
    status.kind === "uploading" ? Math.max(0.04, status.progress / 100) : status.kind === "rendering" ? 0.25 : 0;
  return (
    <span className="relative flex h-9 w-9 shrink-0 items-center justify-center">
      <Logo className="h-7 w-7" />
      {fraction > 0 && (
        <svg
          viewBox="0 0 40 40"
          className={cn("absolute inset-0 -rotate-90", status.kind === "rendering" && "animate-spin")}
          aria-hidden
        >
          <circle cx="20" cy="20" r={r} fill="none" strokeWidth="2.5" className="stroke-zinc-800" />
          <circle
            cx="20"
            cy="20"
            r={r}
            fill="none"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={circumference * (1 - fraction)}
            className="stroke-lilac transition-[stroke-dashoffset] duration-500"
          />
        </svg>
      )}
      {(status.kind === "done" || status.kind === "failed") && (
        <span
          className={cn(
            "absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full ring-2 ring-raised",
            status.kind === "done" ? "bg-emerald-500" : "bg-red-500",
          )}
        />
      )}
      {dot && (
        <span
          title="New from a friend"
          className="absolute -right-0.5 -top-0.5 h-3 w-3 rounded-full bg-lilac ring-2 ring-raised"
        />
      )}
    </span>
  );
}

// ------------------------------------------------------------------ job

/** The current run: rendering in FL, then the upload job it started. */
function useJob() {
  const [run, setRun] = useState<CompanionRunOut | null>(null);
  useEffect(() => {
    if (!run || run.phase !== "rendering") return;
    const timer = setInterval(() => {
      api.companion
        .getRun(run.id)
        .then(setRun)
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [run]);

  const uploading = run?.phase === "uploading";
  const { data: uploads } = useQuery({
    queryKey: ["uploads"],
    queryFn: api.uploads.list,
    enabled: uploading,
    refetchInterval: (q) => {
      const job = q.state.data?.find((u) => u.id === run?.upload_id);
      return job && (job.status === "done" || job.status === "failed") ? false : 2000;
    },
  });
  const upload = uploads?.find((u) => u.id === run?.upload_id);
  return { run, setRun, upload };
}

// ----------------------------------------------------------------- form

/** The bubble's own form: loaded once, saved as typed, and reset for each
 * new FL project. */
function useCompanionForm(project: string | null) {
  const { user } = useAuth();
  const template = user ? (user.youtube_description_template ?? "") : null;
  const { data: saved, isError: failed } = useQuery({
    queryKey: ["companion", "form"],
    queryFn: api.companion.form,
  });
  const { data: platforms, isError: platformsFailed } = usePlatforms();
  // A load that failed or hasn't finished isn't "nothing connected": don't
  // send the producer to reconnect accounts that are fine (#69).
  const noTargets = platforms
    ? "Connect a platform in Beatuploader first."
    : platformsFailed
      ? "Platforms didn't load. Close this and try again."
      : "Loading platforms…";
  const connected = (platforms ?? [])
    .filter((p) => p.status === "connected" && PROVIDER_LABEL[p.provider])
    .map((p) => p.provider);

  const [form, setForm] = useState<CompanionForm | null>(null);
  useEffect(() => {
    if (saved && form === null) setForm(saved.form);
  }, [saved, form]);

  // A new project in FL starts a new beat: the per-beat fields reset; tags,
  // platforms and genre carry over. The first beat also picks every
  // connected platform, as the Upload page does.
  useEffect(() => {
    if (!form || template === null) return;
    // Never filled in (null, unlike an emptied ""): start from the template.
    if (form.description === null) {
      setForm({ ...form, description: template });
      return;
    }
    if (project === null || !platforms || form.project === project) return;
    setForm({
      ...form,
      project,
      title: project,
      bpm: "",
      music_key: "",
      description: template,
      targets: form.project === null && form.targets.length === 0 ? connected : form.targets,
    });
    // `connected` is derived from `platforms`.
  }, [form, project, template, platforms]);

  // Saved as typed, shortly after the last change.
  useEffect(() => {
    if (!form) return;
    const timer = setTimeout(() => void api.companion.putForm(form).catch(() => {}), 400);
    return () => clearTimeout(timer);
  }, [form]);

  return { form, setForm, failed, artwork: saved?.artwork ?? null, connected, noTargets, template };
}

// ---------------------------------------------------------------- panel

function Panel({
  projectLabel,
  companion,
  job,
  status,
  project,
  sharing,
  tab,
  onTab,
  newFromFriends,
  onClose,
}: {
  projectLabel: string;
  companion: ReturnType<typeof useCompanionForm>;
  job: ReturnType<typeof useJob>;
  status: Status;
  project: string | null;
  sharing: ReturnType<typeof useShare>;
  tab: Tab;
  onTab: (tab: Tab) => void;
  newFromFriends: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const { form, setForm, failed: formFailed, artwork, connected, noTargets, template } = companion;
  const [problem, setProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const busy =
    starting || sharing.running || status.kind === "rendering" || status.kind === "uploading";

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
  };

  if (formFailed) {
    return (
      <PanelFrame projectLabel={projectLabel} onClose={onClose} onKey={onKey}>
        <p className="p-4 text-sm text-red-400">Couldn't load the form. Close this and try again.</p>
      </PanelFrame>
    );
  }
  if (!form) {
    return (
      <PanelFrame projectLabel={projectLabel} onClose={onClose} onKey={onKey}>
        <div className="flex flex-1 items-center justify-center">
          <Loader2 className="h-5 w-5 animate-spin text-zinc-500" />
        </div>
      </PanelFrame>
    );
  }

  const set = (patch: Partial<CompanionForm>) => setForm({ ...form, ...patch });
  const targets = form.targets.filter((t) => connected.includes(t));
  const toBeatstars = beatstarsTags(parseTags(form.tags));
  const beatstars = targets.includes("beatstars");
  const toggle = (id: PlatformProvider) =>
    set({ targets: form.targets.includes(id) ? form.targets.filter((t) => t !== id) : [...form.targets, id] });

  // A failed upload is retried as it is in the main app: only the platforms
  // that failed run again. A failed render has no upload yet, so it's run
  // again from the start (submit).
  const uploadFailed = status.kind === "failed" && job.upload !== undefined;
  const retryUpload = async () => {
    if (!job.upload) return;
    setProblem(null);
    setStarting(true);
    try {
      await api.uploads.retry(job.upload.id);
      await qc.invalidateQueries({ queryKey: ["uploads"] });
    } catch (err) {
      setProblem(err instanceof ApiError ? err.detail : "Couldn't retry the upload.");
    } finally {
      setStarting(false);
    }
  };

  const submit = async () => {
    const bpm = Number(form.bpm);
    const tags = parseTags(form.tags);
    const missing = !form.title.trim()
      ? "Add a title."
      : (bpmProblem(bpm) ??
        (!form.music_key.trim()
          ? "Add the key."
          : targets.length === 0
            ? connected.length
              ? "Pick a platform."
              : noTargets
            : beatstars && tags.length === 0
              ? "BeatStars needs at least one tag."
              : null));
    setProblem(missing);
    if (missing) return;
    setStarting(true);
    try {
      job.setRun(
        await api.companion.run({
          title: form.title.trim(),
          bpm,
          music_key: form.music_key.trim(),
          tags,
          targets,
          genre: beatstars && form.genre.trim() ? form.genre.trim() : null,
          description: form.description,
        }),
      );
    } catch (err) {
      setProblem(err instanceof ApiError ? err.detail : "Couldn't start the render.");
    } finally {
      setStarting(false);
    }
  };

  const title = (
    <Field label="Title" htmlFor="c-title" className="min-w-0 flex-1">
      <Input
        id="c-title"
        maxLength={TITLE_MAX_CHARS}
        value={form.title}
        onChange={(e) => set({ title: e.target.value })}
      />
    </Field>
  );
  const bpmAndKey = (
    <div className="grid grid-cols-2 gap-2.5">
      <Field label="BPM" htmlFor="c-bpm">
        <Input
          id="c-bpm"
          inputMode="numeric"
          placeholder="140"
          value={form.bpm}
          onChange={(e) => set({ bpm: e.target.value })}
        />
      </Field>
      <Field label="Key" htmlFor="c-key">
        <Input
          id="c-key"
          placeholder="C# min"
          maxLength={KEY_MAX_CHARS}
          value={form.music_key}
          onChange={(e) => set({ music_key: e.target.value })}
        />
      </Field>
    </div>
  );
  const tabs = <Tabs tab={tab} onTab={onTab} newFromFriends={newFromFriends} />;

  if (tab === "share") {
    return (
      <PanelFrame projectLabel={projectLabel} onClose={onClose} onKey={onKey}>
        {tabs}
        <SharePanel
          form={form}
          project={project}
          fields={
            <>
              <div className="flex">{title}</div>
              {bpmAndKey}
            </>
          }
          sharing={sharing}
          uploading={status.kind === "rendering"}
        />
      </PanelFrame>
    );
  }

  return (
    <PanelFrame projectLabel={projectLabel} onClose={onClose} onKey={onKey}>
      {tabs}
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 pb-3">
        <div className="flex gap-3">
          <ArtworkSlot
            artwork={artwork}
            onChanged={() => qc.invalidateQueries({ queryKey: ["companion", "form"] })}
          />
          {title}
        </div>
        {bpmAndKey}
        <Field label="Tags" htmlFor="c-tags">
          <TagInput
            id="c-tags"
            value={form.tags}
            onChange={(tags) => set({ tags })}
            placeholder="trap, dark, 808"
            note={(tag) => tagNote(tag, targets, toBeatstars)}
          />
        </Field>
        <Field label="Send to" htmlFor="c-targets">
          <div id="c-targets" className="flex flex-wrap gap-1 rounded-xl bg-sunken p-1 shadow-pressed">
            {connected.length === 0 && (
              <span className="px-2 py-1.5 text-[12.5px] text-zinc-500">{noTargets}</span>
            )}
            {connected.map((id) => (
              <PlatformCheck
                key={id}
                label={PROVIDER_LABEL[id] ?? id}
                selected={targets.includes(id)}
                onToggle={() => toggle(id)}
              />
            ))}
          </div>
        </Field>
        {beatstars && (
          <Field label="BeatStars genre" htmlFor="c-genre">
            <GenreInput
              id="c-genre"
              listId="c-genres"
              value={form.genre}
              onChange={(genre) => set({ genre })}
            />
          </Field>
        )}
        <Field
          label="YouTube description"
          htmlFor="c-desc"
          action={
            <ResetToTemplate
              template={template}
              value={form.description}
              onReset={(description) => set({ description })}
            />
          }
        >
          <textarea
            id="c-desc"
            rows={4}
            value={form.description ?? ""}
            onChange={(e) => set({ description: e.target.value })}
            className={cn("w-full resize-none px-3 py-2 text-[13px]", fieldClass)}
          />
        </Field>
      </div>
      <div className="flex flex-col gap-2 border-t border-hair px-4 py-3">
        <StatusLine status={status} problem={problem} />
        <Button onClick={() => void (uploadFailed ? retryUpload() : submit())} disabled={busy}>
          {busy && <Loader2 className="animate-spin" />}
          {status.kind === "rendering"
            ? "Rendering…"
            : status.kind === "uploading"
              ? "Uploading…"
              : uploadFailed
                ? "Retry upload"
                : status.kind === "failed"
                  ? "Try again"
                  : "Render & upload"}
        </Button>
      </div>
    </PanelFrame>
  );
}

type Tab = "upload" | "share";

function Tabs({
  tab,
  onTab,
  newFromFriends,
}: {
  tab: Tab;
  onTab: (tab: Tab) => void;
  newFromFriends: boolean;
}) {
  return (
    <div className="mx-4 mb-3 grid shrink-0 grid-cols-2 gap-1 rounded-xl bg-sunken p-1 shadow-pressed">
      {(["upload", "share"] as const).map((id) => (
        <button
          key={id}
          type="button"
          aria-pressed={tab === id}
          onClick={() => onTab(id)}
          className={cn(
            "flex h-[30px] items-center justify-center gap-2 rounded-[9px] text-[13px] font-medium transition-[background-color,box-shadow,color] duration-200 ease-out-spring focus-ring",
            tab === id
              ? "bg-raised text-foreground shadow-raised"
              : "text-zinc-500 hover:text-foreground",
          )}
        >
          {id === "upload" ? "Upload" : "Share with friends"}
          {id === "share" && newFromFriends && (
            <span title="New from a friend" className="h-2 w-2 rounded-full bg-lilac" />
          )}
        </button>
      ))}
    </div>
  );
}

function PanelFrame({
  projectLabel,
  onClose,
  onKey,
  children,
}: {
  projectLabel: string;
  onClose: () => void;
  onKey: (e: React.KeyboardEvent) => void;
  children: React.ReactNode;
}) {
  return (
    <div
      onKeyDown={onKey}
      className="flex h-full w-full flex-col overflow-hidden rounded-[14px] bg-raised shadow-over-fl"
    >
      <div className="flex items-center gap-2.5 px-4 pb-3 pt-3.5">
        <Logo className="h-5 w-5 shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="text-[13.5px] font-semibold leading-tight">Beatuploader</div>
          <div className="truncate text-[11.5px] text-zinc-500">{projectLabel}</div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-500 hover:text-foreground focus-ring"
        >
          <X className="h-4 w-4" {...ICON_STROKE} />
        </button>
      </div>
      {children}
    </div>
  );
}

function StatusLine({ status, problem }: { status: Status; problem: string | null }) {
  if (problem) return <p className="text-[12px] text-red-400">{problem}</p>;
  switch (status.kind) {
    case "idle":
      return (
        <p className="text-[12px] text-zinc-500">
          Renders the MP3, WAV and stems. Leave FL Studio alone for a few seconds while it starts.
        </p>
      );
    case "rendering":
      return <p className="truncate text-[12px] text-zinc-400">{status.message}…</p>;
    case "uploading":
      return (
        <div className="h-1.5 overflow-hidden rounded-full bg-sunken shadow-pressed">
          <div className="h-full bg-lilac transition-[width] duration-500" style={{ width: `${status.progress}%` }} />
        </div>
      );
    case "done":
      return <p className="text-[12px] text-emerald-400">Uploaded. It's in your uploads in Beatuploader.</p>;
    case "failed":
      return <p className="text-[12px] text-red-400">{status.message}</p>;
  }
}

/** The cover art, kept for the next beat until it's changed. */
function ArtworkSlot({
  artwork,
  onChanged,
}: {
  artwork: { name: string; size_bytes: number } | null;
  onChanged: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [failed, setFailed] = useState(false);
  const pick = async (file: File | undefined) => {
    if (!file) return;
    try {
      await api.companion.putArtwork(file);
      setFailed(false);
      onChanged();
    } catch {
      setFailed(true);
    }
  };
  return (
    <div className="relative shrink-0">
      <button
        type="button"
        onClick={() => input.current?.click()}
        title={failed ? "That image couldn't be used" : artwork ? `Cover: ${artwork.name}` : "Add cover art"}
        className={cn(
          "flex h-[62px] w-[62px] items-center justify-center overflow-hidden rounded-[10px] bg-sunken shadow-pressed focus-ring",
          failed && "ring-1 ring-red-500",
        )}
      >
        {artwork ? (
          <AuthedImage
            // The name and size in the path make a replaced cover load anew.
            src={`/companion/artwork?v=${encodeURIComponent(artwork.name)}-${artwork.size_bytes}`}
            alt=""
            className="h-full w-full object-cover"
            fallback={<ImageIcon className="h-5 w-5 text-zinc-500" {...ICON_STROKE} />}
          />
        ) : (
          <ImageIcon className="h-5 w-5 text-zinc-500" {...ICON_STROKE} />
        )}
      </button>
      {artwork && (
        <button
          type="button"
          aria-label="Remove cover art"
          onClick={() => void api.companion.deleteArtwork().then(onChanged)}
          className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-raised text-zinc-500 shadow-raised hover:text-foreground focus-ring"
        >
          <X className="h-3 w-3" strokeWidth={2.5} />
        </button>
      )}
      <input
        ref={input}
        type="file"
        accept=".png,.jpg,.jpeg,.webp"
        className="hidden"
        onChange={(e) => {
          void pick(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </div>
  );
}
