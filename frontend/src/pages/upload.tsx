import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowRight,
  AudioLines,
  Check,
  ChevronDown,
  FileArchive,
  FileAudio,
  FileVideo,
  ImageIcon,
  Loader2,
  Plus,
  UploadCloud,
  X,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { Link } from "react-router-dom";
import { AuthedImage } from "@/components/authed-image";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input, fieldClass } from "@/components/ui/input";
import { BarPopover, PageBar, useDismiss } from "@/components/page-bar";
import { TagInput, parseTags } from "@/components/tag-input";
import { UploadQueue } from "@/components/upload-queue";
import { PROVIDER_LABEL } from "@/components/upload-job-row";
import { ResetToTemplate } from "@/components/reset-to-template";
import { bpmProblem, Field, GenreInput, PlatformCheck } from "@/components/upload-fields";
import { useConnectPlatform } from "@/components/connect-platform";
import { LoadError } from "@/components/load-error";
import {
  GmailFallback,
  useYouTubeAccess,
  YouTubeAccessForm,
} from "@/components/youtube-access";
import { cn, formatBytes, formatWhen, ICON_STROKE } from "@/lib/utils";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  KEY_MAX_CHARS,
  TITLE_MAX_CHARS,
  YOUTUBE_TAGS_MAX_CHARS,
  beatstarsTags,
  descriptionOverBy,
  tagNote,
  youtubeTagsLength,
  YOUTUBE_DESCRIPTION_MAX_BYTES,
} from "@/lib/limits";
import { usePlatforms } from "@/lib/platforms";
import { SHOW_UNFINISHED } from "@/lib/target";
import {
  type DraftFile,
  isSaved,
  ROLES,
  useUploadDraft,
} from "@/lib/upload-draft";
import type {
  DraftRole,
  LicenseType,
  PlatformOut,
  PlatformProvider,
  UploadOut,
} from "@/lib/types";

function classify(file: File): DraftRole | null {
  const name = file.name.toLowerCase();
  if (name.endsWith(".wav") || name.endsWith(".wave") || name.endsWith(".flac")) {
    return "master";
  }
  if (name.endsWith(".mp3")) return "tagged";
  if (name.endsWith(".zip") || name.endsWith(".rar")) return "stems";
  if (
    name.endsWith(".mp4") ||
    name.endsWith(".mov") ||
    name.endsWith(".webm") ||
    name.endsWith(".m4v")
  ) {
    return "video";
  }
  if (
    name.endsWith(".png") ||
    name.endsWith(".jpg") ||
    name.endsWith(".jpeg") ||
    name.endsWith(".webp")
  ) {
    return "artwork";
  }
  return null;
}

const LICENSE_OPTIONS: { value: LicenseType; label: string; hint: string }[] = [
  {
    value: "AUTO",
    label: "Auto (all applicable)",
    hint: "Enables every license tier the uploaded files satisfy",
  },
  { value: "EXCLUSIVE", label: "Exclusive only", hint: "Needs WAV + MP3 + stems" },
  { value: "PREMIUM_PLUS", label: "Premium Plus only", hint: "Needs WAV" },
  { value: "PREMIUM", label: "Premium only", hint: "Needs WAV" },
  { value: "UNLIMITED", label: "Unlimited only", hint: "Needs WAV" },
];

type Problem = { go: "targets" | "drop" | "tags" | "description"; text: string };

// One screen, read in order: 1 Add files, 2 Details, then 3 Send to and the
// Upload button in the bottom bar (with the latest upload beside them). Fits
// a short window without scrolling; nothing here is decoration.
export function UploadPage() {
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const dropRef = useRef<HTMLDivElement>(null);
  const tagsRef = useRef<HTMLDivElement>(null);
  const targetsRef = useRef<HTMLDivElement>(null);

  // The form lives in the draft (above the routes, mirrored to disk), so
  // switching pages or closing the app never loses it.
  const {
    files,
    setFiles,
    meta,
    setMeta,
    restored,
    targets: chosenTargets,
    setTargets,
    seen,
    setSeen,
    saveError,
    restoreNoticeClosed,
    closeRestoreNotice,
    resolveFiles,
    clear: clearDraft,
  } = useUploadDraft();
  const template = useAuth().user?.youtube_description_template ?? "";
  // Set when the title matches a beat that's already up, until confirmed.
  const [duplicate, setDuplicate] = useState<UploadOut | null>(null);
  // A changed title is a different beat; ask again on the next press.
  useEffect(() => setDuplicate(null), [meta.title]);
  const [dragOver, setDragOver] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [unsorted, setUnsorted] = useState<string[]>([]);
  const [flRender, setFlRender] = useState<{
    state: "rendering" | "done" | "failed";
    message: string;
  } | null>(null);
  // Set when an FL render was asked for before Title, BPM and Key were filled.
  const [flNeedsFields, setFlNeedsFields] = useState(false);

  // Set while asking whether to render the project open in FL Studio.
  const [flConfirm, setFlConfirm] = useState<{ project: string | null } | null>(null);

  // Set once Upload is pressed with something missing; the missing things stay
  // marked until they're filled in.
  const [flagged, setFlagged] = useState(false);
  const [shake, setShake] = useState(0);
  const [sent, setSent] = useState(false);

  const { data: flStudio } = useQuery({
    queryKey: ["fl-studio"],
    queryFn: api.flStudio.get,
    staleTime: Infinity,
  });

  // Which project FL has open, so the button can name it before it's pressed.
  // Reading FL's window title is cheap; this stops while the app is hidden.
  const { data: flOpen } = useQuery({
    queryKey: ["fl-studio", "open"],
    queryFn: api.flStudio.open,
    enabled: !!flStudio?.installed,
    refetchInterval: 4000,
  });

  const {
    data: serverJobs = [],
    isError: jobsFailed,
    isFetching: jobsFetching,
    refetch: refetchJobs,
  } = useQuery({
    queryKey: ["uploads"],
    queryFn: api.uploads.list,
    refetchInterval: (q) => {
      const items = q.state.data as UploadOut[] | undefined;
      const active = items?.some(
        (j) => j.status === "queued" || j.status === "uploading",
      );
      return active ? 2000 : false;
    },
  });

  const {
    data: allPlatforms,
    isLoading: platformsLoading,
    isError: platformsFailed,
    isFetching: platformsFetching,
    refetch: refetchPlatforms,
  } = usePlatforms();
  const platforms = allPlatforms ?? [];

  const connectedIds = platforms
    .filter((p) => p.status === "connected")
    .map((p) => p.provider);
  const connectedKey = connectedIds.join(",");
  // Connected platforms start selected, including one connected from this
  // page; one the producer deselected stays deselected.
  useEffect(() => {
    // Wait for the saved draft, which may already say which platforms to use.
    if (!allPlatforms || !restored) return;
    const connected = connectedKey ? (connectedKey.split(",") as PlatformProvider[]) : [];
    if (seen === null) {
      setSeen(connected);
      setTargets((prev) => prev ?? connected);
      return;
    }
    const newlyConnected = connected.filter((id) => !seen.includes(id));
    if (newlyConnected.length > 0) {
      setSeen([...seen, ...newlyConnected]);
      setTargets((prev) => [...new Set([...(prev ?? []), ...newlyConnected])]);
    }
  }, [allPlatforms, restored, connectedKey, seen, setSeen, setTargets]);
  const selectedTargets = chosenTargets ?? [];

  const createUpload = useMutation({
    mutationFn: ({
      files,
      payload,
    }: {
      files: {
        tagged: File;
        master?: File;
        stems?: File;
        artwork?: File;
        video?: File;
      };
      payload: Parameters<typeof api.uploads.create>[1];
    }) => api.uploads.create(files, payload),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  const addFiles = useCallback((dropped: FileList | File[]) => {
    // Copy now: a FileList is live, and the input is cleared right after this
    // call (so picking the same file again still fires onChange).
    const list = Array.from(dropped);
    setUnsorted([]);
    setFiles((prev) => {
      const next = { ...prev };
      const unknown: string[] = [];
      for (const f of list) {
        const role = classify(f);
        if (role) next[role] = f;
        else unknown.push(f.name);
      }
      if (unknown.length > 0) setUnsorted(unknown);
      return next;
    });
  }, []);

  // Renders a project in FL Studio (MP3, WAV and stems) and fills those three
  // slots. Title, BPM and key name the files, so they come first. If FL is
  // open, its current project is the one to render (after asking); otherwise
  // the producer picks an .flp and Beatuploader opens it.
  const renderFromFl = async () => {
    setFlConfirm(null);
    const bpm = Number(meta.bpm);
    if (!meta.title.trim() || !meta.bpm || !meta.music_key.trim()) {
      setFlNeedsFields(true);
      setFlRender({
        state: "failed",
        message: "Fill in Title, BPM and Key first. They name the rendered files.",
      });
      return;
    }
    const badBpm = bpmProblem(bpm);
    if (badBpm) {
      setFlRender({ state: "failed", message: badBpm });
      return;
    }
    setFlNeedsFields(false);
    try {
      const open = await api.flStudio.open();
      if (open.running) {
        setFlRender(null);
        setFlConfirm({ project: open.project });
        return;
      }
      const { path } = await api.flStudio.pick();
      if (!path) return;
      await runFlRender(path);
    } catch (err) {
      setFlRender({
        state: "failed",
        message: err instanceof ApiError ? err.detail : "The FL Studio render failed.",
      });
    }
  };

  const runFlRender = async (projectPath: string | null) => {
    setFlConfirm(null);
    try {
      let render = await api.flStudio.render({
        project_path: projectPath,
        title: meta.title.trim(),
        bpm: Number(meta.bpm),
        music_key: meta.music_key.trim(),
      });
      while (render.status === "rendering") {
        setFlRender({ state: "rendering", message: render.message });
        await new Promise((r) => setTimeout(r, 1500));
        render = await api.flStudio.getRender(render.id);
      }
      if (render.status === "failed") {
        setFlRender({ state: "failed", message: render.message });
        return;
      }
      setFlRender({ state: "rendering", message: "Adding the files" });
      const byRole = Object.fromEntries(render.files.map((f) => [f.role, f.name]));
      const [tagged, master, stems] = await Promise.all([
        api.flStudio.file(render.id, "tagged", byRole.tagged),
        api.flStudio.file(render.id, "master", byRole.master),
        api.flStudio.file(render.id, "stems", byRole.stems),
      ]);
      setFiles((prev) => ({ ...prev, tagged, master, stems }));
      setFlRender({ state: "done", message: "Rendered from FL Studio: MP3, WAV and stems added." });
    } catch (err) {
      setFlRender({
        state: "failed",
        message: err instanceof ApiError ? err.detail : "The FL Studio render failed.",
      });
    }
  };

  const togglePlatform = (id: PlatformProvider) => {
    setTargets((prev) => {
      const current = prev ?? [];
      return current.includes(id) ? current.filter((p) => p !== id) : [...current, id];
    });
  };

  const clearRole = (role: DraftRole) =>
    setFiles((prev) => ({ ...prev, [role]: null }));

  const totalBytes =
    (files.master?.size ?? 0) +
    (files.tagged?.size ?? 0) +
    (files.stems?.size ?? 0) +
    (files.artwork?.size ?? 0) +
    (files.video?.size ?? 0);
  const fileCount = [
    files.master,
    files.tagged,
    files.stems,
    files.artwork,
    files.video,
  ].filter(Boolean).length;

  // Only connected platforms can be targets; a stale selection never counts.
  const targets = selectedTargets.filter((id) => connectedIds.includes(id));
  // BeatStars requires at least one tag, of the ones it takes.
  const tagList = parseTags(meta.tags);
  const toBeatstars = beatstarsTags(tagList);
  const tagsRequired = targets.includes("beatstars");
  const tagsMissing = tagsRequired && toBeatstars.length === 0;
  const toYoutube = targets.includes("youtube");
  const tagsLength = youtubeTagsLength(tagList);
  const descriptionOver = descriptionOverBy(meta.description ?? "", {
    title: meta.title.trim(),
    bpm: meta.bpm ? String(Number(meta.bpm)) : "",
    key: meta.music_key.trim(),
    tags: tagList,
    targets,
  });

  const problems: Problem[] = [];
  if (targets.length === 0) {
    problems.push({
      go: "targets",
      // A failed or unfinished load isn't "nothing connected": don't send them
      // to reconnect.
      text: !allPlatforms
        ? platformsFailed
          ? "Platforms didn't load"
          : "Platforms are still loading"
        : connectedIds.length
          ? "Pick a platform"
          : "Connect a platform",
    });
  }
  if (!files.tagged) problems.push({ go: "drop", text: "Add an MP3 preview" });
  if (tagsMissing) {
    problems.push({
      go: "tags",
      text: tagList.length
        ? "Add a tag of 2–25 characters for BeatStars"
        : "Add a tag for BeatStars",
    });
  }
  if (toYoutube && tagsLength > YOUTUBE_TAGS_MAX_CHARS) {
    problems.push({
      go: "tags",
      text: `Tags are ${tagsLength} characters; YouTube allows ${YOUTUBE_TAGS_MAX_CHARS}`,
    });
  }
  if (toYoutube && descriptionOver > 0) {
    problems.push({ go: "description", text: "Shorten the YouTube description" });
  }

  const showFlags = flagged && problems.length > 0;
  if (flagged && problems.length === 0) setFlagged(false);
  if (flNeedsFields && meta.title.trim() && meta.bpm && meta.music_key.trim()) {
    setFlNeedsFields(false);
  }
  const missing = (go: Problem["go"]) => showFlags && problems.some((p) => p.go === go);

  const goTo = (go: Problem["go"]) => {
    if (go === "tags") tagsRef.current?.querySelector("input")?.focus();
    else if (go === "description") {
      const field = document.getElementById("up-desc");
      const section = field?.closest("details");
      if (section) section.open = true;
      field?.focus();
    }
    else if (go === "targets") targetsRef.current?.querySelector("button")?.focus();
    else {
      dropRef.current?.focus();
      dropRef.current?.animate(
        [
          { boxShadow: "var(--shadow-pressed), 0 0 0 3px rgb(195 162 238 / 0.8)" },
          { boxShadow: "var(--shadow-pressed), 0 0 0 0 rgb(195 162 238 / 0)" },
        ],
        { duration: 900, easing: "cubic-bezier(0.32, 0.72, 0, 1)" },
      );
    }
  };

  const startUpload = async (confirmedDuplicate = false) => {
    setSubmitError(null);
    setDuplicate(null);
    if (createUpload.isPending) return;
    if (problems.length > 0 || !files.tagged) {
      setFlagged(true);
      setShake((n) => n + 1);
      return;
    }
    // Re-exporting and uploading the same beat again makes a second listing
    // and a second video; make sure that's what the producer wants.
    if (!confirmedDuplicate) {
      const title = effectiveTitle(meta.title, files.master ?? files.tagged).toLowerCase();
      const earlier = serverJobs.find(
        (j) =>
          j.title?.trim().toLowerCase() === title &&
          Object.values(j.targets).some((t) => t.status === "done"),
      );
      if (earlier) {
        setDuplicate(earlier);
        return;
      }
    }
    try {
      // Files restored from an earlier session are read back from the draft.
      const ready = await resolveFiles();
      if (!ready.tagged) return;
      // Primary file for filename/size hints: master if present, else tagged
      const primary = ready.master ?? ready.tagged;
      await createUpload.mutateAsync({
        files: {
          master: ready.master ?? undefined,
          tagged: ready.tagged,
          stems: ready.stems ?? undefined,
          artwork: ready.artwork ?? undefined,
          video: ready.video ?? undefined,
        },
        payload: {
          filename: primary.name,
          size_bytes: primary.size,
          targets,
          title: effectiveTitle(meta.title, primary),
          tags: parseTags(meta.tags).length ? parseTags(meta.tags) : undefined,
          bpm: meta.bpm ? Number(meta.bpm) : undefined,
          music_key: meta.music_key || undefined,
          // Hidden in beta: one price box can't say which license it's for
          // (the backend puts it on the top tier), so the producer's own
          // BeatStars license prices apply instead.
          price_cents:
            SHOW_UNFINISHED && meta.price
              ? Math.round(Number(meta.price) * 100)
              : undefined,
          license_type: meta.license_type,
          genre: meta.genre || undefined,
          // Sent as typed, so an emptied field uploads with no description.
          // Null (the template hasn't loaded) lets the backend use the template.
          description: meta.description ?? undefined,
        },
      });
      clearDraft();
      setFlRender(null);
      setSent(true);
      setTimeout(() => setSent(false), 1400);
    } catch (err) {
      setSubmitError(err instanceof ApiError ? err.detail : "Upload failed");
    }
  };

  const hasSavedFiles = ROLES.some((role) => isSaved(files[role]));

  const flSubline = !flOpen?.running
    ? "Pick an .flp and we open it"
    : flOpen.project
      ? `${flOpen.project}.flp is open`
      : "An unsaved project is open";

  return (
    <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
      {/* 1 · Files */}
      <Card className="min-w-0">
        <CardHead step={1} title="Add files">
          <span className="ml-auto text-xs tabular-nums text-zinc-500">
            {fileCount > 0
              ? `${fileCount} of 5 files · ${formatBytes(totalBytes)}`
              : "An MP3 preview is all you need"}
          </span>
        </CardHead>

        <div
          className={cn(
            "grid gap-2.5 px-3 pb-1.5 pt-3",
            flStudio?.installed && "sm:grid-cols-2",
          )}
        >
          <div
            ref={dropRef}
            role="button"
            tabIndex={0}
            aria-label="Choose files"
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                inputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              if (e.dataTransfer.files) addFiles(e.dataTransfer.files);
            }}
            className={cn(
              "flex min-w-0 cursor-pointer items-center gap-3 rounded-xl bg-sunken p-3 shadow-pressed outline-offset-0 transition-[outline-color] duration-200 hover:outline-2 hover:outline-lilac/50 focus-ring",
              dragOver && "outline-2 outline-lilac/80",
            )}
          >
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-raised shadow-raised">
              <UploadCloud className="h-4 w-4" {...ICON_STROKE} />
            </span>
            <span className="min-w-0">
              <span className="block text-[13.5px] font-semibold leading-tight">
                {dragOver ? "Drop to add" : "Drop files or browse"}
              </span>
              <span className="mt-0.5 block truncate text-[11.5px] text-zinc-500">
                We sort them:{" "}
                <span className="font-mono text-[10.5px]">.mp3 .wav .zip .png .mp4</span>
              </span>
            </span>
            <input
              ref={inputRef}
              type="file"
              multiple
              accept="audio/*,image/*,video/*,.zip,.rar"
              className="hidden"
              onChange={(e) => {
                if (e.target.files) addFiles(e.target.files);
                e.target.value = "";
              }}
            />
          </div>

          {flStudio?.installed && (
            <button
              type="button"
              onClick={renderFromFl}
              disabled={flRender?.state === "rendering"}
              title={`Render MP3, WAV and stems from a project in ${flStudio.name ?? "FL Studio"}`}
              className="group flex min-w-0 items-center gap-3 rounded-xl bg-raised p-3 text-left shadow-raised-hi transition-[box-shadow,transform] duration-150 ease-out-spring hover:outline-2 hover:outline-lilac/45 active:translate-y-px active:shadow-pressed focus-ring disabled:cursor-progress"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-lilac text-on-lilac shadow-lilac">
                {flRender?.state === "rendering" ? (
                  <Loader2 className="h-4 w-4 animate-spin" {...ICON_STROKE} />
                ) : (
                  <AudioLines className="h-4 w-4" {...ICON_STROKE} />
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13.5px] font-semibold leading-tight">
                  Render from FL Studio
                </span>
                <span className="mt-0.5 flex items-center gap-1.5 truncate text-[11.5px] text-zinc-500">
                  {flRender?.state === "rendering" ? (
                    <span className="truncate">{flRender.message}…</span>
                  ) : (
                    <>
                      {flOpen?.running && (
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
                      )}
                      <span className="truncate">{flSubline}</span>
                    </>
                  )}
                </span>
              </span>
              <ArrowRight
                className="h-4 w-4 shrink-0 text-zinc-600 transition-transform duration-200 group-hover:translate-x-0.5"
                {...ICON_STROKE}
              />
            </button>
          )}
        </div>

        <div className="space-y-1.5 px-3 empty:hidden">
          {saveError && <Notice tone="warn">{saveError}</Notice>}
          {hasSavedFiles && !restoreNoticeClosed && (
            <Notice>
              <span className="min-w-0 flex-1">
                <span className="font-medium text-foreground">Your last draft is back.</span>{" "}
                Re-exported since? Drop the new files to replace these saved copies.
              </span>
                <DismissButton onClick={closeRestoreNotice} />
            </Notice>
          )}
          {unsorted.length > 0 && (
            <Notice tone="warn">
              Couldn't sort {unsorted.join(", ")}: that file type isn't supported.
            </Notice>
          )}
          {flConfirm && (
            <Notice>
              <span className="min-w-0 flex-1">
                Render{" "}
                <span className="font-medium text-foreground">
                  {flConfirm.project ? `${flConfirm.project}.flp` : "the unsaved project"}
                </span>
                ? Beatuploader uses FL Studio's window for a minute or two.
              </span>
              <span className="flex shrink-0 gap-1.5">
                <Button size="sm" className="h-7" onClick={() => runFlRender(null)}>
                  Render
                </Button>
                <Button size="sm" variant="secondary" className="h-7" onClick={() => setFlConfirm(null)}>
                  Cancel
                </Button>
              </span>
            </Notice>
          )}
          {flRender && flRender.state !== "rendering" && (
            <Notice tone={flRender.state === "failed" ? "error" : "ok"}>
              <span className="min-w-0 flex-1">{flRender.message}</span>
                <DismissButton onClick={() => setFlRender(null)} />
            </Notice>
          )}
          {flRender?.state === "rendering" && (
            <Notice>
              <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
              <span>Leave FL Studio alone until it's done.</span>
            </Notice>
          )}
        </div>

        <div className="mt-1.5 divide-y divide-hair border-t border-hair">
          <FileSlot
            role="tagged"
            label="MP3 preview"
            hint="The Basic license uses it"
            required
            missing={missing("drop")}
            file={files.tagged}
            onClear={() => clearRole("tagged")}
          />
          <FileSlot
            role="master"
            label="Master"
            hint="Optional · WAV/FLAC · unlocks Premium, Unlimited"
            file={files.master}
            onClear={() => clearRole("master")}
          />
          <FileSlot
            role="stems"
            label="Stems"
            hint="Optional · ZIP/RAR · unlocks Exclusive"
            file={files.stems}
            onClear={() => clearRole("stems")}
          />
          <FileSlot
            role="artwork"
            label="Cover art"
            hint="Optional · PNG/JPG/WebP, 1000×1000px or more"
            file={files.artwork}
            onClear={() => clearRole("artwork")}
          />
          <FileSlot
            role="video"
            label="Video"
            hint="Optional · without one, YouTube gets the MP3"
            file={files.video}
            onClear={() => clearRole("video")}
          />
        </div>
      </Card>

      {/* 2 · Details */}
      <Card className="flex min-w-0 flex-col gap-3 px-3.5 pb-3.5">
        <CardHead step={2} title="Details" className="-mx-3.5 mb-0.5" />
        <div className="grid grid-cols-[minmax(0,1fr)_4.5rem_6rem] gap-2.5">
          <Field label="Title" htmlFor="up-title">
            <Input
              id="up-title"
              placeholder="Untitled beat"
              maxLength={TITLE_MAX_CHARS}
              value={meta.title}
              onChange={(e) => setMeta({ ...meta, title: e.target.value })}
              className={cn(flNeedsFields && !meta.title.trim() && INVALID)}
            />
          </Field>
          <Field label="BPM" htmlFor="up-bpm">
            <Input
              id="up-bpm"
              type="number"
              placeholder="140"
              value={meta.bpm}
              onChange={(e) => setMeta({ ...meta, bpm: e.target.value })}
              className={cn(flNeedsFields && !meta.bpm && INVALID)}
            />
          </Field>
          <Field label="Key" htmlFor="up-key">
            <Input
              id="up-key"
              placeholder="C# min"
              maxLength={KEY_MAX_CHARS}
              value={meta.music_key}
              onChange={(e) => setMeta({ ...meta, music_key: e.target.value })}
              className={cn(flNeedsFields && !meta.music_key.trim() && INVALID)}
            />
          </Field>
        </div>

        <div ref={tagsRef}>
          <div className="mb-1.5 flex items-baseline justify-between gap-2">
            <label htmlFor="up-tags" className="text-xs font-medium text-zinc-500">
              Tags
            </label>
            {tagsMissing && (
              <span className={cn("text-[11.5px]", missing("tags") ? "text-red-400" : "text-zinc-600")}>
                BeatStars needs at least one
              </span>
            )}
          </div>
          <TagInput
            id="up-tags"
            value={meta.tags}
            onChange={(tags) => setMeta({ ...meta, tags })}
            invalid={missing("tags")}
            placeholder="trap, dark, 808"
            note={(tag) => tagNote(tag, targets, toBeatstars)}
          />
        </div>

        <details className="group border-t border-hair pt-3">
          <summary className="flex cursor-pointer list-none items-center justify-between text-[13px] font-medium text-zinc-500 transition-colors hover:text-foreground [&::-webkit-details-marker]:hidden">
            Genre, license{SHOW_UNFINISHED ? ", price" : ""} and YouTube description
            <ChevronDown className="h-3.5 w-3.5 transition-transform duration-300 group-open:rotate-180" />
          </summary>
          <div className="mt-3 flex flex-col gap-3">
            <div className="grid grid-cols-2 gap-2.5">
              <Field label="Genre" htmlFor="up-genre">
                <GenreInput
                  id="up-genre"
                  listId="bs-genres"
                  value={meta.genre}
                  onChange={(genre) => setMeta({ ...meta, genre })}
                />
              </Field>
              <Field label="License" htmlFor="up-license">
                <div className="relative">
                  <select
                    id="up-license"
                    value={meta.license_type}
                    onChange={(e) =>
                      setMeta({ ...meta, license_type: e.target.value as LicenseType })
                    }
                    className={cn("flex h-9 w-full appearance-none pl-3 pr-8", fieldClass)}
                  >
                    {LICENSE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500" />
                </div>
              </Field>
            </div>
            {SHOW_UNFINISHED && (
              <Field label="Price (USD)" htmlFor="up-price">
                <Input
                  id="up-price"
                  type="number"
                  placeholder="29.99"
                  value={meta.price}
                  onChange={(e) => setMeta({ ...meta, price: e.target.value })}
                />
              </Field>
            )}
            <div className="-mt-1 text-[11px] leading-relaxed text-zinc-500">
              {LICENSE_OPTIONS.find((o) => o.value === meta.license_type)?.hint}.
              {!SHOW_UNFINISHED && " Prices come from your license settings on BeatStars."}
            </div>
            <div className="min-w-0 space-y-1.5">
              <div className="flex items-baseline justify-between gap-2">
                <label htmlFor="up-desc" className="text-xs font-medium text-zinc-500">
                  YouTube description
                </label>
                <ResetToTemplate
                  template={template}
                  value={meta.description}
                  onReset={(description) => setMeta({ ...meta, description })}
                />
              </div>
              <textarea
                id="up-desc"
                placeholder="No description"
                value={meta.description ?? ""}
                onChange={(e) => setMeta({ ...meta, description: e.target.value })}
                rows={5}
                maxLength={YOUTUBE_DESCRIPTION_MAX_BYTES}
                className={cn("flex w-full resize-y px-3 py-2", fieldClass)}
              />
              <div className="text-[11px] leading-relaxed text-zinc-500">
                {"{title} {bpm} {key} {tags} {beatstars_link}"} fill in when it uploads.{" "}
                <Link
                  to="/settings"
                  className="focus-ring rounded underline decoration-zinc-600 underline-offset-2 transition-colors hover:text-foreground"
                >
                  {template ? "Edit your template" : "Save a template"}
                </Link>{" "}
                {template ? "in Settings." : "in Settings to start every upload with it."}
              </div>
            </div>
            {SHOW_UNFINISHED && (
              <Button variant="outline" size="sm" className="w-full">
                <Plus className="h-3.5 w-3.5" />
                Save as preset
              </Button>
            )}
          </div>
        </details>
      </Card>

      {/* 3 · Send */}
      <PageBar>
        <div className="border-t border-hair bg-background">
          <div className="mx-auto flex max-w-6xl items-center gap-3 px-5 py-2.5">
            <UploadQueue
              jobs={serverJobs}
              loadFailed={
                jobsFailed
                  ? { onRetry: () => void refetchJobs(), retrying: jobsFetching }
                  : undefined
              }
            />
            <div className="flex shrink-0 items-center gap-2.5">
              <span className="flex items-center gap-2 whitespace-nowrap text-xs font-medium text-zinc-500">
                <Step n={3} />
                Send to
              </span>
              <div
                ref={targetsRef}
                role="group"
                aria-label="Send to"
                className={cn(
                  "flex gap-1 rounded-xl bg-sunken p-1 shadow-pressed",
                  missing("targets") && INVALID,
                )}
              >
                {platformsFailed && !allPlatforms && (
                  <LoadError
                    compact
                    what="platforms"
                    onRetry={() => void refetchPlatforms()}
                    retrying={platformsFetching}
                  />
                )}
                {platformsLoading && (
                  <span className="flex h-[34px] items-center px-3 text-xs text-zinc-500">
                    Loading…
                  </span>
                )}
                {platforms.map((p) => (
                  <TargetToggle
                    key={p.provider}
                    platform={p}
                    selected={targets.includes(p.provider)}
                    onToggle={() => togglePlatform(p.provider)}
                    onConnectError={setSubmitError}
                  />
                ))}
              </div>
            </div>
            <div className="relative shrink-0">
              <BarPopover
                open={showFlags || !!submitError || !!duplicate}
                className="bottom-[calc(100%+12px)] right-0 w-64 rounded-xl p-2.5"
              >
                {duplicate ? (
                  <div className="px-1 text-[13px]">
                    <div className="font-medium">
                      {duplicate.title} is already up
                    </div>
                    <p className="mt-1 text-zinc-500">
                      Uploaded {formatWhen(duplicate.created_at)}. Uploading again makes a
                      new listing and video; it doesn't replace the old ones.
                    </p>
                    <div className="mt-2.5 flex gap-1.5">
                      <Button size="sm" className="h-7" onClick={() => startUpload(true)}>
                        Upload again
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        className="h-7"
                        onClick={() => setDuplicate(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                ) : submitError ? (
                  <div className="flex items-start gap-2 px-1 text-[13px] text-red-400">
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span className="min-w-0 flex-1">{submitError}</span>
                    <DismissButton onClick={() => setSubmitError(null)} />
                  </div>
                ) : (
                  <>
                    <div className="mx-1.5 mb-1 text-[11.5px] font-semibold text-zinc-500">
                      Before you upload
                    </div>
                    <ul>
                      {problems.map((p) => (
                        <li key={p.go}>
                          <button
                            type="button"
                            onClick={() => goTo(p.go)}
                            className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-1.5 text-left text-[13px] transition-colors hover:bg-sunken"
                          >
                            <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-red-500" />
                            {p.text}
                            <ArrowRight className="ml-auto h-3 w-3 text-zinc-600" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
                <span className="absolute -bottom-[5px] right-8 h-2.5 w-2.5 rotate-45 bg-raised" />
              </BarPopover>
              <UploadButton
                count={targets.length}
                pending={createUpload.isPending}
                sent={sent}
                shake={shake}
                onClick={() => startUpload()}
              />
            </div>
          </div>
        </div>
      </PageBar>
    </div>
  );
}

/** The title an upload goes out under: the typed one, else the file's name. */
function effectiveTitle(title: string, primary: DraftFile | null): string {
  return title.trim() || (primary?.name ?? "").replace(/\.[^.]+$/, "");
}

const INVALID = "outline-2 outline-offset-0 outline-red-500/70";

function Step({ n }: { n: number }) {
  return (
    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sunken text-[11px] font-semibold tabular-nums text-zinc-500 shadow-pressed">
      {n}
    </span>
  );
}

function CardHead({
  step,
  title,
  className,
  children,
}: {
  step: number;
  title: string;
  className?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className={cn("flex items-center gap-2.5 border-b border-hair px-3.5 py-2.5", className)}>
      <Step n={step} />
      <h2 className="text-sm font-semibold tracking-tight">{title}</h2>
      {children}
    </div>
  );
}

function Notice({
  tone,
  children,
}: {
  tone?: "warn" | "error" | "ok";
  children: React.ReactNode;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[10px] bg-sunken px-3 py-2 text-xs text-zinc-400 shadow-pressed",
        tone === "warn" && "text-amber-300",
        tone === "error" && "text-red-400",
        tone === "ok" && "text-emerald-300",
      )}
    >
      {children}
    </div>
  );
}

function DismissButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Dismiss"
      className="shrink-0 text-zinc-500 hover:text-foreground"
    >
      <X className="h-3.5 w-3.5" />
    </button>
  );
}

/** One platform in the Send to group: a toggle once connected, else a Connect button. */
function TargetToggle({
  platform,
  selected,
  onToggle,
  onConnectError,
}: {
  platform: PlatformOut;
  selected: boolean;
  onToggle: () => void;
  onConnectError: (message: string) => void;
}) {
  const { connect, connecting, error, dialogs } = useConnectPlatform(platform);
  // The chip has no room for a sentence: the bar's popover shows it.
  useEffect(() => {
    if (error) onConnectError(error);
  }, [error, onConnectError]);
  const label = PROVIDER_LABEL[platform.provider] ?? platform.provider;
  const access = useYouTubeAccess();
  // Kept up after a request so the popover can say it worked.
  const [showRequested, setShowRequested] = useState(false);

  // YouTube only lets testers connect: ask for the Google account first.
  if (
    platform.provider === "youtube" &&
    platform.status === "disconnected" &&
    access.loaded &&
    (!access.requestedFor || showRequested)
  ) {
    return (
      <YouTubeRequestToggle
        onRequested={() => setShowRequested(true)}
        onClosed={() => setShowRequested(false)}
        onConnect={() => void connect()}
        dialogs={dialogs}
      />
    );
  }

  if (platform.status !== "connected") {
    return (
      <>
        <button
          type="button"
          onClick={() => void connect()}
          disabled={connecting}
          className="flex h-[34px] items-center gap-2 rounded-[9px] border border-dashed border-zinc-700 px-3 text-[13px] font-medium text-zinc-500 transition-colors hover:border-zinc-500 hover:text-foreground focus-ring"
        >
          {connecting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Plus className="h-3.5 w-3.5" strokeWidth={2.5} />
          )}
          {platform.status === "error" ? `Reconnect ${label}` : `Connect ${label}`}
        </button>
        {dialogs}
      </>
    );
  }

  return <PlatformCheck label={label} selected={selected} onToggle={onToggle} />;
}

/**
 * YouTube in Send to before the producer has asked for tester access: opens a
 * popover above the bar that asks for their Google account. Once sent, it says
 * so; closing it leaves the usual Connect button.
 */
function YouTubeRequestToggle({
  onRequested,
  onClosed,
  onConnect,
  dialogs,
}: {
  onRequested: () => void;
  onClosed: () => void;
  onConnect: () => void;
  dialogs: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  const close = useCallback(() => {
    setOpen(false);
    if (sentTo) onClosed();
  }, [sentTo, onClosed]);

  useDismiss(ref, open, close);

  return (
    <div ref={ref} className="relative">
      <BarPopover
        open={open}
        className="bottom-[calc(100%+12px)] right-0 w-[360px] max-w-[calc(100vw-2rem)] rounded-xl p-4"
      >
        <div role="dialog" aria-labelledby="yt-access-title" className="space-y-2.5">
          {sentTo ? (
            <>
              <div id="yt-access-title" className="flex items-center gap-2 text-sm font-semibold">
                <Check className="h-4 w-4 text-emerald-400" strokeWidth={2.5} />
                Request sent
              </div>
              <p className="text-[12.5px] leading-relaxed text-zinc-500">
                We'll add {sentTo} and email you once it's done, usually within a
                day. Then connect YouTube here.
              </p>
              <div className="flex justify-end">
                <Button size="sm" variant="secondary" onClick={close}>
                  Done
                </Button>
              </div>
            </>
          ) : (
            <>
              <div id="yt-access-title" className="text-sm font-semibold">
                Get YouTube access first
              </div>
              <p className="text-[12.5px] leading-relaxed text-zinc-500">
                While Google reviews Beatuploader, only testers can connect
                YouTube. Send us the Google account you use for YouTube and we'll
                add you, usually within a day.
              </p>
              <YouTubeAccessForm
                autoFocus
                onRequested={(out) => {
                  setSentTo(out.email);
                  onRequested();
                }}
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <GmailFallback />
                <button
                  type="button"
                  onClick={() => {
                    setOpen(false);
                    onConnect();
                  }}
                  className="focus-ring rounded text-[12px] text-zinc-500 transition-colors hover:text-foreground"
                >
                  Already added? Connect
                </button>
              </div>
            </>
          )}
        </div>
        <span className="absolute -bottom-[5px] right-8 h-2.5 w-2.5 rotate-45 bg-raised" />
      </BarPopover>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => (open ? close() : setOpen(true))}
        className={cn(
          "flex h-[34px] items-center gap-2 rounded-[9px] border border-dashed px-3 text-[13px] font-medium transition-colors focus-ring",
          open
            ? "border-lilac text-foreground"
            : "border-zinc-700 text-zinc-500 hover:border-zinc-500 hover:text-foreground",
        )}
      >
        YouTube
        <span className="text-[11.5px] font-semibold text-lilac-ink">Request access</span>
      </button>
      {dialogs}
    </div>
  );
}

/**
 * The bar's main action. Its label never changes shape: only the digit rolls
 * when platforms are toggled, and the plural "s" fades without reflowing. It
 * spins while sending, shows a check once queued, and shakes when something
 * is missing (the list above it says what).
 */
function UploadButton({
  count,
  pending,
  sent,
  shake,
  onClick,
}: {
  count: number;
  pending: boolean;
  sent: boolean;
  shake: number;
  onClick: () => void;
}) {
  return (
    <motion.button
      type="button"
      onClick={onClick}
      animate={shake ? { x: [0, -4, 4, -2, 0] } : undefined}
      key={shake}
      transition={{ duration: 0.32, ease: [0.32, 0.72, 0, 1] }}
      className="group flex h-[42px] items-center gap-2.5 whitespace-nowrap rounded-[10px] bg-lilac pl-1.5 pr-4 text-sm font-semibold text-on-lilac shadow-lilac transition-[box-shadow,transform,filter] duration-150 ease-out-spring hover:brightness-105 active:translate-y-px active:shadow-lilac-pressed focus-ring focus-visible:outline-offset-2"
    >
      {/* Duotone: the icon sits in a deeper lilac well and the count in a
          pressed chip, so the face has layers instead of one flat fill. */}
      <span className="flex h-[30px] w-[30px] items-center justify-center rounded-[7px] bg-lilac-deep text-on-lilac-deep shadow-[inset_0_1px_2px_rgb(30_10_60/0.35),0_1px_0_rgb(255_255_255/0.35)] transition-[filter] duration-150 group-hover:brightness-95">
        {pending ? (
          <Loader2 className="h-4 w-4 animate-spin" {...ICON_STROKE} />
        ) : sent ? (
          <Check className="h-4 w-4" strokeWidth={2.5} />
        ) : (
          <UploadCloud className="h-4 w-4" {...ICON_STROKE} />
        )}
      </span>
      <span>
        Upload to{" "}
        <span className="relative inline-block min-w-[1ch] overflow-hidden rounded-md bg-[rgb(60_30_110/0.14)] px-1.5 text-center align-bottom tabular-nums shadow-[inset_0_1px_1px_rgb(40_20_80/0.2)]">
          <AnimatePresence initial={false} mode="popLayout">
            <motion.span
              key={count}
              className="inline-block"
              initial={{ y: "-60%", opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              exit={{ y: "60%", opacity: 0 }}
              transition={{ duration: 0.26, ease: [0.32, 0.72, 0, 1] }}
            >
              {count}
            </motion.span>
          </AnimatePresence>
        </span>{" "}
        platform
        <span className={cn("transition-opacity duration-200", count === 1 && "opacity-0")}>s</span>
      </span>
    </motion.button>
  );
}

interface FileSlotProps {
  role: DraftRole;
  label: string;
  hint: string;
  required?: boolean;
  missing?: boolean;
  file: DraftFile | null;
  onClear: () => void;
}

/** The cover art itself, in place of the slot's icon: a file just added is
 * read from memory; a restored one is only on disk, so it's read from the draft. */
function ArtworkThumb({ file, fallback }: { file: DraftFile; fallback: ReactNode }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (isSaved(file)) return;
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => {
      URL.revokeObjectURL(objectUrl);
      setUrl(null);
    };
  }, [file]);

  const className = "h-full w-full object-cover";
  if (isSaved(file)) {
    // AuthedImage caches by path; savedAt keeps a newer copy from showing the old one.
    return (
      <AuthedImage
        src={`/draft/files/artwork?saved=${encodeURIComponent(file.savedAt)}`}
        className={className}
        fallback={fallback}
      />
    );
  }
  return url ? <img src={url} alt="" className={className} /> : <>{fallback}</>;
}

function FileSlot({ role, label, hint, required, missing, file, onClear }: FileSlotProps) {
  const Icon =
    role === "stems"
      ? FileArchive
      : role === "artwork"
        ? ImageIcon
        : role === "video"
          ? FileVideo
          : FileAudio;
  return (
    <div className="flex h-[42px] items-center gap-3 pl-3.5 pr-2.5">
      <div
        className={cn(
          "flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-lg transition-[background-color,box-shadow,color] duration-200",
          file ? "bg-raised text-foreground shadow-raised" : "bg-sunken text-zinc-600 shadow-pressed",
          missing && "text-red-400 outline-2 outline-red-500/70",
        )}
      >
        {role === "artwork" && file ? (
          <ArtworkThumb file={file} fallback={<Icon className="h-4 w-4" />} />
        ) : (
          <Icon className="h-4 w-4" />
        )}
      </div>
      <div
        className={cn(
          "w-24 shrink-0 text-sm font-medium",
          !file && "text-zinc-500",
          missing && "text-red-400",
        )}
      >
        {label}
      </div>
      {file ? (
        <>
          <span className="min-w-0 flex-1 truncate text-[13.5px] text-zinc-300">{file.name}</span>
          {isSaved(file) && (
            <span
              className="shrink-0 rounded-full bg-sunken px-2 py-0.5 text-[11px] text-zinc-500 shadow-pressed"
              title="A copy kept from your last session. If you've re-exported this file since, drop the new one to replace it."
            >
              Saved copy · {formatWhen(file.savedAt)}
            </span>
          )}
          <span className="shrink-0 text-xs tabular-nums text-zinc-500">
            {formatBytes(file.size)}
          </span>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={onClear}
            aria-label={`Remove ${label}`}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        </>
      ) : missing ? (
        <span className="min-w-0 flex-1 truncate text-xs text-red-400">
          Add an MP3 preview. {hint}.
        </span>
      ) : (
        <span className="min-w-0 flex-1 truncate text-xs text-zinc-500">
          {required && (
            <span className="mr-2 rounded-[5px] px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-lilac-ink ring-1 ring-inset ring-lilac/50">
              Required
            </span>
          )}
          {hint}
        </span>
      )}
    </div>
  );
}
