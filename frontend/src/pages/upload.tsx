import { useCallback, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  UploadCloud,
  X,
  Loader2,
  Plus,
  FileAudio,
  FileArchive,
  FileVideo,
  ImageIcon,
  AudioLines,
} from "lucide-react";
import { motion, AnimatePresence } from "motion/react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { PageHeader } from "@/components/page-header";
import { PROVIDER_LABEL, UploadJobRow } from "@/components/upload-job-row";
import { cn, formatBytes } from "@/lib/utils";
import { api, ApiError } from "@/lib/api";
import { IS_DESKTOP, SHOW_UNFINISHED } from "@/lib/target";
import type { LicenseType, PlatformProvider, UploadOut } from "@/lib/types";

type FileRole = "master" | "tagged" | "stems" | "artwork" | "video";

interface PendingFiles {
  master: File | null;
  tagged: File | null;
  stems: File | null;
  artwork: File | null;
  video: File | null;
}

interface Metadata {
  title: string;
  tags: string;
  bpm: string;
  music_key: string;
  price: string;
  license_type: LicenseType;
  genre: string;
  description: string;
}

const emptyFiles: PendingFiles = {
  master: null,
  tagged: null,
  stems: null,
  artwork: null,
  video: null,
};
const emptyMeta: Metadata = {
  title: "",
  tags: "",
  bpm: "",
  music_key: "",
  price: "",
  license_type: "AUTO",
  genre: "",
  description: "",
};

// BeatStars's most common genres. Their input is autocomplete-only — typing
// something not in their list silently fails to add a chip. Stay on the safe side.
const COMMON_GENRES = [
  "Hip Hop",
  "Trap",
  "R&B",
  "Drill",
  "Pop",
  "Afrobeat",
  "Dancehall",
  "House",
  "EDM",
  "Reggaeton",
  "Latin",
  "Rock",
  "Country",
  "Lo-fi",
  "Pluggnb",
  "Phonk",
  "Alternative Hip Hop",
  "Soul",
  "Funk",
  "Jazz",
];

function classify(file: File): FileRole | null {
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

// Laid out to fit the default 1280×820 window without scrolling: files on the
// left, details and the upload button on the right, and only the latest job
// here (the full list, with retry and remove, is on Overview).
export function UploadPage() {
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);

  const [files, setFiles] = useState<PendingFiles>(emptyFiles);
  const [dragOver, setDragOver] = useState(false);
  const [meta, setMeta] = useState<Metadata>(emptyMeta);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [unsorted, setUnsorted] = useState<string[]>([]);
  const [flRender, setFlRender] = useState<{
    state: "rendering" | "done" | "failed";
    message: string;
  } | null>(null);

  // Set while asking whether to render the project open in FL Studio.
  const [flConfirm, setFlConfirm] = useState<{ project: string | null } | null>(null);

  const { data: flStudio } = useQuery({
    queryKey: ["fl-studio"],
    queryFn: api.flStudio.get,
    enabled: IS_DESKTOP,
    staleTime: Infinity,
  });

  const { data: serverJobs = [] } = useQuery({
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

  const { data: allPlatforms = [] } = useQuery({
    queryKey: ["platforms"],
    queryFn: api.platforms.list,
  });
  // Simple mode: coming-soon platforms aren't offered as targets.
  const platforms = SHOW_UNFINISHED
    ? allPlatforms
    : allPlatforms.filter((p) => p.configured !== false);

  const [selectedTargets, setSelectedTargets] = useState<PlatformProvider[]>([]);
  if (selectedTargets.length === 0 && platforms.length > 0) {
    const connected = platforms
      .filter((p) => p.status === "connected")
      .map((p) => p.provider);
    if (connected.length > 0) setSelectedTargets(connected);
  }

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

  const deleteUpload = useMutation({
    mutationFn: api.uploads.delete,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  const retryUpload = useMutation({
    mutationFn: api.uploads.retry,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  const addFiles = useCallback((dropped: FileList | File[]) => {
    setUnsorted([]);
    setFiles((prev) => {
      const next = { ...prev };
      const unknown: string[] = [];
      for (const f of Array.from(dropped)) {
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
      setFlRender({
        state: "failed",
        message: "Fill in Title, BPM and Key first. They name the rendered files.",
      });
      return;
    }
    if (!Number.isInteger(bpm) || bpm < 20 || bpm > 400) {
      setFlRender({ state: "failed", message: "BPM must be a whole number from 20 to 400." });
      return;
    }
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
    setSelectedTargets((prev) =>
      prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id],
    );
  };

  const clearRole = (role: FileRole) =>
    setFiles((prev) => ({ ...prev, [role]: null }));

  const startUpload = async () => {
    setSubmitError(null);
    if (!files.tagged || selectedTargets.length === 0) return;
    // Primary file for filename/size hints: master if present, else tagged
    const primary = files.master ?? files.tagged;
    try {
      await createUpload.mutateAsync({
        files: {
          master: files.master ?? undefined,
          tagged: files.tagged,
          stems: files.stems ?? undefined,
          artwork: files.artwork ?? undefined,
          video: files.video ?? undefined,
        },
        payload: {
          filename: primary.name,
          size_bytes: primary.size,
          targets: selectedTargets,
          title: meta.title || primary.name.replace(/\.[^.]+$/, ""),
          tags: meta.tags
            ? meta.tags
                .split(",")
                .map((t) => t.trim())
                .filter(Boolean)
            : undefined,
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
          description: meta.description || undefined,
        },
      });
      setFiles(emptyFiles);
      setMeta(emptyMeta);
    } catch (err) {
      setSubmitError(err instanceof ApiError ? err.detail : "Upload failed");
    }
  };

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

  // BeatStars requires at least one tag. If BeatStars is a target, gate submit on tags.
  const parsedTags = meta.tags
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  const beatstarsSelected = selectedTargets.includes("beatstars");
  const tagsRequired = beatstarsSelected;
  const tagsMissing = tagsRequired && parsedTags.length === 0;

  // Only connected platforms can be targets; a stale selection never counts.
  const targetCount = selectedTargets.filter((id) =>
    platforms.some((p) => p.provider === id && p.status === "connected"),
  ).length;
  const latest = serverJobs[0];

  return (
    <>
      <PageHeader
        title="Upload"
        description="Drop your files, fill in the details, send it everywhere."
        className="sm:mb-4"
        actions={
          <>
            {fileCount > 0 && (
              <div className="text-xs text-zinc-500 tabular-nums">
                {fileCount} of 5 files · {formatBytes(totalBytes)}
              </div>
            )}
            {flStudio?.installed && (
              <Button
                variant="outline"
                size="sm"
                onClick={renderFromFl}
                disabled={flRender?.state === "rendering"}
                title={`Render MP3, WAV and stems from a project in ${flStudio.name ?? "FL Studio"}`}
              >
                {flRender?.state === "rendering" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <AudioLines className="h-3.5 w-3.5" />
                )}
                Render from FL Studio
              </Button>
            )}
          </>
        }
      />

      <div className="grid gap-4 grid-cols-1 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] items-start">
        <div className="space-y-3">
          <motion.div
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
            onClick={() => inputRef.current?.click()}
            animate={{
              scale: dragOver ? 1.01 : 1,
              borderColor: dragOver ? "rgb(195 162 238 / 0.6)" : "rgb(63 63 70)",
            }}
            transition={{ duration: 0.3, ease: [0.32, 0.72, 0, 1] }}
            className={cn(
              "group relative cursor-pointer rounded-xl border border-dashed transition-colors overflow-hidden",
              dragOver
                ? "bg-zinc-900/60"
                : "bg-zinc-900/30 hover:bg-zinc-900/50",
            )}
          >
            {dragOver && (
              <div className="absolute inset-0 shimmer pointer-events-none" />
            )}
            <div className="relative flex items-center gap-4 px-5 py-4">
              <div className="h-10 w-10 rounded-full bg-gradient-to-br from-zinc-800 to-zinc-900 ring-1 ring-zinc-700/50 flex items-center justify-center shrink-0">
                <UploadCloud className="h-[18px] w-[18px] text-zinc-300" />
              </div>
              <div className="min-w-0">
                <div className="text-sm font-medium text-zinc-100">
                  <span className="md:hidden">Tap to choose files</span>
                  <span className="hidden md:inline">
                    Drop files here or click to browse
                  </span>
                </div>
                <div className="mt-0.5 text-xs text-zinc-500">
                  We sort them:{" "}
                  <span className="font-mono text-[11px]">
                    .mp3 .wav .zip .png .mp4
                  </span>
                </div>
              </div>
              <input
                ref={inputRef}
                type="file"
                multiple
                accept="audio/*,image/*,video/*,.zip,.rar"
                className="hidden"
                onChange={(e) => e.target.files && addFiles(e.target.files)}
              />
            </div>
          </motion.div>

          {unsorted.length > 0 && (
            <div className="text-xs text-amber-300 bg-amber-950/30 border border-amber-900/50 rounded-md px-3 py-2">
              Couldn't categorize: {unsorted.join(", ")} — unsupported extension.
            </div>
          )}

          {flConfirm && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs rounded-md px-3 py-2 border text-zinc-300 bg-zinc-900/50 border-zinc-800">
              <span className="flex-1 min-w-0">
                Render{" "}
                <span className="font-medium text-zinc-100">
                  {flConfirm.project ?? "the unsaved project"}
                </span>
                , open in FL Studio? Beatuploader uses FL's window for a minute or two.
              </span>
              <div className="flex gap-2">
                <Button size="sm" className="h-7" onClick={() => runFlRender(null)}>
                  Render
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-7"
                  onClick={() => setFlConfirm(null)}
                >
                  Cancel
                </Button>
              </div>
            </div>
          )}

          {flRender && (
            <div
              className={cn(
                "flex items-center gap-2 text-xs rounded-md px-3 py-2 border",
                flRender.state === "failed"
                  ? "text-red-400 bg-red-950/30 border-red-900/50"
                  : flRender.state === "done"
                    ? "text-emerald-300 bg-emerald-950/30 border-emerald-900/50"
                    : "text-zinc-300 bg-zinc-900/50 border-zinc-800",
              )}
            >
              {flRender.state === "rendering" && (
                <Loader2 className="h-3 w-3 animate-spin shrink-0" />
              )}
              <span>
                {flRender.message}
                {flRender.state === "rendering" &&
                  " · Leave FL Studio alone until it's done."}
              </span>
            </div>
          )}

          {submitError && (
            <div className="text-xs text-red-400 bg-red-950/30 border border-red-900/50 rounded-md px-3 py-2">
              {submitError}
            </div>
          )}

          <Card>
            <CardContent className="p-0 divide-y divide-zinc-800/60">
              <FileSlot
                role="tagged"
                label="MP3 preview"
                hint="The Basic license uses it"
                required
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
            </CardContent>
          </Card>

          {latest && (
            <Card>
              <CardContent className="p-0">
                <div className="px-5 py-2.5 border-b border-zinc-800/60 flex items-center justify-between">
                  <div className="text-sm font-medium">Latest upload</div>
                  <Link
                    to="/dashboard"
                    className="inline-flex items-center gap-1 text-xs text-zinc-400 hover:text-zinc-200 transition-colors"
                  >
                    All uploads
                    <ArrowRight className="h-3 w-3" />
                  </Link>
                </div>
                <AnimatePresence initial={false} mode="popLayout">
                  <UploadJobRow
                    key={latest.id}
                    job={latest}
                    onRemove={() => deleteUpload.mutate(latest.id)}
                    onRetry={() => retryUpload.mutate(latest.id)}
                    retrying={
                      retryUpload.isPending && retryUpload.variables === latest.id
                    }
                  />
                </AnimatePresence>
              </CardContent>
            </Card>
          )}
        </div>

        <Card>
          <CardContent className="p-5 space-y-3">
            <div className="space-y-1.5">
              <div className="text-xs font-medium text-zinc-400">Send to</div>
              {platforms.length === 0 && (
                <div className="text-xs text-zinc-500 py-2">Loading platforms...</div>
              )}
              <div className="grid grid-cols-2 gap-2">
                {platforms.map((p) => {
                  const label = PROVIDER_LABEL[p.provider] ?? p.provider;
                  if (p.status !== "connected") {
                    return (
                      <Link
                        key={p.provider}
                        to="/platforms"
                        className="flex items-center gap-2 h-9 rounded-md border border-dashed border-zinc-700 px-3 text-sm text-zinc-400 hover:text-zinc-200 hover:border-zinc-600 transition-colors"
                      >
                        <Plus className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">Connect {label}</span>
                      </Link>
                    );
                  }
                  const checked = selectedTargets.includes(p.provider);
                  return (
                    <label
                      key={p.provider}
                      className={cn(
                        "flex items-center gap-2.5 h-9 rounded-md border px-3 cursor-pointer transition-colors",
                        checked
                          ? "border-lilac/30 bg-zinc-900/60"
                          : "border-zinc-800/60 bg-zinc-900/20 hover:bg-zinc-900/40",
                      )}
                    >
                      <span
                        className={cn(
                          "h-4 w-4 rounded border flex items-center justify-center shrink-0 transition-colors",
                          checked
                            ? "border-lilac bg-lilac"
                            : "border-zinc-700 bg-transparent",
                        )}
                      >
                        {checked && <Check className="h-3 w-3 text-zinc-950" />}
                      </span>
                      <span className="text-sm truncate">{label}</span>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => togglePlatform(p.provider)}
                        className="sr-only"
                      />
                    </label>
                  );
                })}
              </div>
            </div>

            <Field label="Title">
              <Input
                placeholder="Untitled beat"
                value={meta.title}
                onChange={(e) => setMeta({ ...meta, title: e.target.value })}
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field
                label={
                  tagsMissing
                    ? "Tags (BeatStars needs one)"
                    : tagsRequired
                      ? "Tags (required)"
                      : "Tags"
                }
              >
                <Input
                  placeholder="trap, dark, 808"
                  value={meta.tags}
                  onChange={(e) => setMeta({ ...meta, tags: e.target.value })}
                  className={
                    tagsMissing ? "border-amber-900/60 focus:border-amber-700" : ""
                  }
                />
              </Field>
              <Field label="Genre">
                <Input
                  list="bs-genres"
                  placeholder="BeatStars default"
                  value={meta.genre}
                  onChange={(e) => setMeta({ ...meta, genre: e.target.value })}
                />
                <datalist id="bs-genres">
                  {COMMON_GENRES.map((g) => (
                    <option key={g} value={g} />
                  ))}
                </datalist>
              </Field>
            </div>

            <div className="grid grid-cols-[4.5rem_6rem_minmax(0,1fr)] gap-3">
              <Field label="BPM">
                <Input
                  type="number"
                  placeholder="140"
                  value={meta.bpm}
                  onChange={(e) => setMeta({ ...meta, bpm: e.target.value })}
                />
              </Field>
              <Field label="Key">
                <Input
                  placeholder="C# min"
                  value={meta.music_key}
                  onChange={(e) => setMeta({ ...meta, music_key: e.target.value })}
                />
              </Field>
              <Field label="License">
                <select
                  value={meta.license_type}
                  onChange={(e) =>
                    setMeta({
                      ...meta,
                      license_type: e.target.value as LicenseType,
                    })
                  }
                  className="flex h-9 w-full rounded-md border border-zinc-800 bg-zinc-900/50 px-3 py-1 text-sm text-zinc-100 shadow-sm focus:outline-none focus:ring-1 focus:ring-lilac/50 focus:border-lilac/40"
                >
                  {LICENSE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {SHOW_UNFINISHED && (
              <Field label="Price (USD)">
                <Input
                  type="number"
                  placeholder="29.99"
                  value={meta.price}
                  onChange={(e) => setMeta({ ...meta, price: e.target.value })}
                />
              </Field>
            )}
            <div className="text-[10px] leading-relaxed text-zinc-500 -mt-1">
              {LICENSE_OPTIONS.find((o) => o.value === meta.license_type)?.hint}.
              {!SHOW_UNFINISHED &&
                " Prices come from your license settings on BeatStars."}
            </div>

            <Field label="YouTube description">
              <textarea
                placeholder={"Blank uses your template from Settings. Placeholders: {title} {bpm} {key} {tags} {beatstars_link}"}
                value={meta.description}
                onChange={(e) => setMeta({ ...meta, description: e.target.value })}
                rows={3}
                className="flex w-full rounded-md border border-zinc-800 bg-zinc-900/50 px-3 py-2 text-sm text-zinc-100 shadow-sm focus:outline-none focus:ring-1 focus:ring-lilac/50 focus:border-lilac/40 resize-y"
              />
            </Field>

            {SHOW_UNFINISHED && (
              <Button variant="outline" size="sm" className="w-full">
                <Plus className="h-3.5 w-3.5" />
                Save as preset
              </Button>
            )}

            <Button
              className="w-full h-10"
              disabled={
                !files.tagged ||
                targetCount === 0 ||
                tagsMissing ||
                createUpload.isPending
              }
              onClick={startUpload}
            >
              {createUpload.isPending ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <UploadCloud className="h-4 w-4" />
              )}
              {targetCount > 1
                ? `Upload to ${targetCount} platforms`
                : "Start upload"}
            </Button>
          </CardContent>
        </Card>
      </div>
    </>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5 min-w-0">
      <label className="text-xs font-medium text-zinc-400">{label}</label>
      {children}
    </div>
  );
}

interface FileSlotProps {
  role: FileRole;
  label: string;
  hint: string;
  required?: boolean;
  file: File | null;
  onClear: () => void;
}

function FileSlot({ role, label, hint, required, file, onClear }: FileSlotProps) {
  const Icon =
    role === "stems"
      ? FileArchive
      : role === "artwork"
        ? ImageIcon
        : role === "video"
          ? FileVideo
          : FileAudio;
  return (
    <div className="flex items-center gap-3 px-4 h-12">
      <div
        className={cn(
          "h-8 w-8 rounded-md ring-1 flex items-center justify-center shrink-0 transition-colors",
          file
            ? "bg-gradient-to-br from-zinc-700 to-zinc-900 ring-zinc-700"
            : "bg-zinc-900/40 ring-zinc-800",
        )}
      >
        <Icon
          className={cn(
            "h-4 w-4 transition-colors",
            file ? "text-zinc-200" : "text-zinc-600",
          )}
        />
      </div>
      <div
        className={cn(
          "w-24 shrink-0 text-sm font-medium",
          !file && "text-zinc-400",
        )}
      >
        {label}
      </div>
      {file ? (
        <>
          <span className="flex-1 min-w-0 truncate text-sm text-zinc-300">
            {file.name}
          </span>
          <span className="shrink-0 text-xs text-zinc-500 tabular-nums">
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
      ) : (
        <span className="flex-1 min-w-0 truncate text-xs text-zinc-500">
          {required ? (
            <Badge variant="outline" className="text-[9px] mr-2">
              Required
            </Badge>
          ) : null}
          {hint}
        </span>
      )}
    </div>
  );
}
