import type {
  BeatCount,
  BeatOut,
  CollabOut,
  CollabShareCreate,
  CollabShareOut,
  CompanionForm,
  CompanionFormOut,
  CompanionMode,
  CompanionRunCreate,
  CompanionRunOut,
  CompanionWindowOut,
  DraftFileOut,
  DraftMeta,
  DraftOut,
  DraftRole,
  FlFileRole,
  FlOpenOut,
  FlRenderCreate,
  FlRenderOut,
  FlStudioOut,
  PlatformOut,
  PlatformProvider,
  Prefs,
  StatsOut,
  UploadCreate,
  UploadFiles,
  UploadOut,
  User,
  YouTubeAccessOut,
} from "@/lib/types";
import { IS_DESKTOP } from "@/lib/target";

// Desktop: the local backend serves this bundle, so the API is same-origin.
// Hosted dev fallback matches `npm run dev:api` (port 8001). In hosted prod,
// VITE_API_BASE MUST be set at build time — otherwise the bundle hits localhost.
export const API_BASE = IS_DESKTOP
  ? "/api"
  : (import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8001/api");

// Desktop: per-launch secret the local backend injects into index.html. Every
// API call echoes it — that's what stops other sites from driving the local API.
// Gated so the website's build-time prerender, which has no `document`, can load this module.
const DESKTOP_SESSION = IS_DESKTOP
  ? (document
      .querySelector<HTMLMetaElement>('meta[name="beatuploader-session"]')
      ?.content ?? "")
  : "";

/** Credentials header for a backend call: the desktop session token. The
 * website only calls public endpoints, so it sends none. */
export function authHeaders(): Record<string, string> {
  return IS_DESKTOP ? { "X-Beatuploader-Session": DESKTOP_SESSION } : {};
}

// Field names in validation errors, as the producer knows them.
const FIELD_LABELS: Record<string, string> = {
  bpm: "BPM",
  music_key: "Key",
  title: "Title",
  tags: "Tags",
  handle: "Name",
  youtube_description_template: "YouTube description template",
  description: "YouTube description",
  genre: "Genre",
  email: "Email",
  code: "Code",
};

/** A backend error body's `detail` as one line of text. FastAPI's 422s send
 * a list of `{loc, msg}` objects, and rendering that list crashes React (a
 * blank window), so every error becomes a string here. */
function detailText(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const lines = detail.map((item) => {
      if (typeof item === "string") return item;
      const { loc, msg } = (item ?? {}) as { loc?: unknown[]; msg?: unknown };
      const field = Array.isArray(loc)
        ? [...loc].reverse().find((part) => typeof part === "string" && part !== "body")
        : undefined;
      const label = typeof field === "string" ? (FIELD_LABELS[field] ?? field) : null;
      const text = typeof msg === "string" ? msg : "Invalid value";
      return label ? `${label}: ${text}` : text;
    });
    if (lines.length) return lines.join("; ");
  }
  return fallback;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(detail);
    this.name = "ApiError";
  }
}

/** Downloads a backend file as a File named `name`, ready to put in a slot. */
async function fetchFile(path: string, name: string, failure: string): Promise<File> {
  const res = await fetch(`${API_BASE}${path}`, { headers: authHeaders() });
  if (!res.ok) throw new ApiError(res.status, failure);
  return new File([await res.blob()], name);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { headers, ...rest } = init;
  const finalHeaders = new Headers(headers);
  const isFormData =
    typeof FormData !== "undefined" && init.body instanceof FormData;
  if (!finalHeaders.has("Content-Type") && init.body && !isFormData) {
    finalHeaders.set("Content-Type", "application/json");
  }
  for (const [k, v] of Object.entries(authHeaders())) finalHeaders.set(k, v);

  const res = await fetch(`${API_BASE}${path}`, { ...rest, headers: finalHeaders });

  if (!res.ok) {
    let detail = res.statusText || "Something went wrong";
    try {
      const body = await res.json();
      detail = detailText(body?.detail, detail);
    } catch {
      // Not JSON: keep the status text.
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  /** An image behind the session header (cover art), for <AuthedImage>. */
  image: (path: string) => fetchFile(path, "image", "Couldn't load the image"),
  downloadClick: () => request<void>("/downloads/click", {
    method: "POST",
    keepalive: true,
    credentials: "omit",
    referrerPolicy: "origin",
  }),
  /** Landing-page early-release signup (hosted backend only). */
  waitlist: {
    count: () => request<{ count: number }>("/waitlist/count"),
    join: (email: string, source: "download" | "early_access" = "early_access") =>
      request<void>("/waitlist", {
        method: "POST",
        body: JSON.stringify({ email, source }),
      }),
  },
  auth: {
    me: () => request<User>("/auth/me"),
    updateMe: (payload: {
      handle?: string;
      youtube_description_template?: string | null;
    }) =>
      request<User>("/auth/me", {
        method: "PATCH",
        body: JSON.stringify(payload),
      }),
  },
  platforms: {
    list: () => request<PlatformOut[]>("/platforms"),
    connect: (provider: PlatformProvider) =>
      // `external`: desktop — the backend opened the consent page in the
      // system browser; poll /platforms instead of navigating.
      request<{ authorize_url: string; state: string; external?: boolean }>(
        `/platforms/${provider}/connect`,
        { method: "POST" },
      ),
    disconnect: (provider: PlatformProvider) =>
      request<void>(`/platforms/${provider}`, { method: "DELETE" }),
    // Desktop only: opens a prefilled "please add me as a YouTube tester"
    // Gmail draft in the system browser. Nothing is sent from the app.
    requestYoutubeAccess: () =>
      request<void>("/platforms/youtube/request-access", { method: "POST" }),
    /** Desktop: send the Google account to the tester list (the hosted waitlist). */
    youtubeAccessRequest: (email: string) =>
      request<YouTubeAccessOut>("/platforms/youtube/access-request", {
        method: "POST",
        body: JSON.stringify({ email }),
      }),
    beatstarsCredentials: (payload: { username: string; password: string }) =>
      request<
        | { status: "connected"; account_label: string }
        | { status: "sms_required"; challenge_id: string; hint: string }
      >("/platforms/beatstars/credentials", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    beatstarsSms: (payload: { challenge_id: string; code: string }) =>
      // wrong_code: BeatStars rejected it, and the login waits for another try.
      request<
        | { status: "connected"; account_label: string }
        | { status: "wrong_code"; tries_left: number | null }
      >(
        "/platforms/beatstars/sms",
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
      ),
    beatstarsSmsCancel: (challenge_id: string) =>
      request<void>(`/platforms/beatstars/sms/${challenge_id}`, {
        method: "DELETE",
      }),
  },
  uploads: {
    list: () => request<UploadOut[]>("/uploads"),
    create: (files: UploadFiles, payload: UploadCreate) => {
      const form = new FormData();
      form.append("tagged", files.tagged);
      if (files.master) form.append("master", files.master);
      if (files.stems) form.append("stems", files.stems);
      if (files.artwork) form.append("artwork", files.artwork);
      if (files.video) form.append("video", files.video);
      form.append("metadata", JSON.stringify(payload));
      return request<UploadOut>("/uploads", {
        method: "POST",
        body: form,
      });
    },
    delete: (id: number) => request<void>(`/uploads/${id}`, { method: "DELETE" }),
    retry: (id: number) =>
      request<UploadOut>(`/uploads/${id}/retry`, { method: "POST" }),
  },
  flStudio: {
    get: () => request<FlStudioOut>("/fl-studio"),
    open: () => request<FlOpenOut>("/fl-studio/open"),
    pick: () => request<{ path: string | null }>("/fl-studio/pick", { method: "POST" }),
    render: (body: FlRenderCreate) =>
      request<FlRenderOut>("/fl-studio/renders", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    getRender: (id: string) => request<FlRenderOut>(`/fl-studio/renders/${id}`),
    /** A finished render's file, as a File the Upload page can put in a slot. */
    file: (id: string, role: FlFileRole, name: string) =>
      fetchFile(`/fl-studio/renders/${id}/files/${role}`, name, "Couldn't load the rendered file"),
  },
  /** Desktop: the build's feature flags (lib/features.ts). */
  features: () => request<Record<string, boolean>>("/features"),
  /** Desktop: the bubble over FL Studio (pages/companion.tsx). */
  companion: {
    form: () => request<CompanionFormOut>("/companion/form"),
    putForm: (form: CompanionForm) =>
      request<void>("/companion/form", { method: "PUT", body: JSON.stringify(form) }),
    putArtwork: (file: File) => {
      const form = new FormData();
      form.append("file", file, file.name);
      return request<{ name: string; size_bytes: number }>("/companion/artwork", {
        method: "PUT",
        body: form,
      });
    },
    deleteArtwork: () => request<void>("/companion/artwork", { method: "DELETE" }),
    /** Answers when the window's state moves past `since`, or after `wait` s. */
    window: (since: number, wait: number, signal?: AbortSignal) =>
      request<CompanionWindowOut>(`/companion/window?since=${since}&wait=${wait}`, { signal }),
    setMode: (mode: CompanionMode) =>
      request<CompanionWindowOut>("/companion/window", {
        method: "PUT",
        body: JSON.stringify({ mode }),
      }),
    run: (body: CompanionRunCreate) =>
      request<CompanionRunOut>("/companion/runs", { method: "POST", body: JSON.stringify(body) }),
    getRun: (id: string) => request<CompanionRunOut>(`/companion/runs/${id}`),
  },
  /** Desktop: tracks shared with friends, PC to PC. */
  collab: {
    get: () => request<CollabOut>("/collab"),
    putProfile: (name: string, enabled: boolean) =>
      request<void>("/collab/profile", { method: "PUT", body: JSON.stringify({ name, enabled }) }),
    seen: () => request<void>("/collab/seen", { method: "POST" }),
    /** Asks someone to be friends, or accepts their request. */
    addFriend: (code: string) =>
      request<void>("/collab/friends", { method: "POST", body: JSON.stringify({ code }) }),
    removeFriend: (id: string) => request<void>(`/collab/friends/${id}`, { method: "DELETE" }),
    setMembers: (trackId: string, friends: string[]) =>
      request<void>(`/collab/tracks/${trackId}/members`, {
        method: "PUT",
        body: JSON.stringify({ friends }),
      }),
    setWorking: (trackId: string, working: boolean) =>
      request<void>(`/collab/tracks/${trackId}/working`, {
        method: "PUT",
        body: JSON.stringify({ working }),
      }),
    leaveTrack: (trackId: string) =>
      request<void>(`/collab/tracks/${trackId}`, { method: "DELETE" }),
    download: (versionId: string) =>
      request<void>(`/collab/versions/${versionId}/download`, { method: "POST" }),
    cancelDownload: (versionId: string) =>
      request<void>(`/collab/versions/${versionId}/download`, { method: "DELETE" }),
    /** Shows the files in Explorer. */
    open: (versionId: string) =>
      request<void>(`/collab/versions/${versionId}/open`, { method: "POST" }),
    share: (body: CollabShareCreate) =>
      request<CollabShareOut>("/collab/shares", { method: "POST", body: JSON.stringify(body) }),
    getShare: (id: string) => request<CollabShareOut>(`/collab/shares/${id}`),
  },
  /** Desktop: the Upload draft, kept in the data folder across restarts. */
  draft: {
    get: () => request<DraftOut>("/draft"),
    putMeta: (meta: DraftMeta) =>
      request<void>("/draft/meta", { method: "PUT", body: JSON.stringify(meta) }),
    putFile: (role: DraftRole, file: File) => {
      const form = new FormData();
      form.append("file", file, file.name);
      return request<DraftFileOut>(`/draft/files/${role}`, { method: "PUT", body: form });
    },
    deleteFile: (role: DraftRole) =>
      request<void>(`/draft/files/${role}`, { method: "DELETE" }),
    clear: () => request<void>("/draft", { method: "DELETE" }),
    /** A saved slot's file, as a File the upload request can send. */
    file: (role: DraftRole, name: string) =>
      fetchFile(`/draft/files/${role}`, name, `Couldn't load ${name} from the draft`),
  },
  /** Desktop: theme and dismissed notices, kept across restarts. */
  prefs: {
    get: () => request<Prefs>("/prefs"),
    update: (prefs: Partial<Prefs>) =>
      request<Prefs>("/prefs", { method: "PATCH", body: JSON.stringify(prefs) }),
  },
  library: {
    list: (params: { q?: string; limit?: number; offset?: number } = {}) => {
      const qs = new URLSearchParams();
      if (params.q) qs.set("q", params.q);
      if (params.limit) qs.set("limit", String(params.limit));
      if (params.offset) qs.set("offset", String(params.offset));
      const suffix = qs.toString() ? `?${qs}` : "";
      return request<BeatOut[]>(`/library${suffix}`);
    },
    count: (q?: string) =>
      request<BeatCount>(`/library/count${q ? `?${new URLSearchParams({ q })}` : ""}`),
  },
  stats: () => request<StatsOut>("/stats"),
};
