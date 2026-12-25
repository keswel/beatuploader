// Mirrors backend Pydantic schemas. Keep in sync with app/schemas/*.

export type PlatformProvider =
  | "beatstars"
  | "youtube"
  | "soundcloud"
  | "spotify"
  | "audiomack"
  | "bandcamp";

export type PlatformStatus = "connected" | "disconnected" | "error";

export type UploadStatus = "queued" | "uploading" | "done" | "failed";

export type BeatPlatformStatus = "live" | "uploading" | "failed" | "none";

export interface User {
  id: number;
  email: string;
  handle: string;
  plan: string;
  email_verified_at: string | null;
  youtube_description_template: string | null;
  created_at: string;
}

export interface PlatformOut {
  id: number;
  provider: PlatformProvider;
  status: PlatformStatus;
  account_label: string | null;
  connected_at: string | null;
  last_error: string | null;
  // False when the operator hasn't provisioned this connector's credentials
  // yet — the UI shows it as "Coming soon" instead of a Connect button.
  // Optional: an older/lagging backend may omit it, which we treat as available.
  configured?: boolean;
}

// One platform's slice of an upload job (backend `UploadJob.targets[provider]`).
export interface UploadTarget {
  status: UploadStatus;
  progress: number;
  // What's happening right now, e.g. "Uploading stems (325.3 MB)".
  detail?: string | null;
  error?: string | null;
}

export interface UploadOut {
  id: number;
  filename: string;
  size_bytes: number;
  progress: number;
  status: UploadStatus;
  targets: Record<string, UploadTarget>;
  error: string | null;
  created_at: string;
  updated_at: string;
  has_artwork: boolean;
  title: string | null;
}

export type LicenseType =
  | "AUTO"
  | "EXCLUSIVE"
  | "PREMIUM_PLUS"
  | "PREMIUM"
  | "UNLIMITED";

export interface UploadCreate {
  filename: string;
  size_bytes: number;
  targets: PlatformProvider[];
  title?: string;
  tags?: string[];
  bpm?: number;
  music_key?: string;
  price_cents?: number;
  license_type?: LicenseType;
  genre?: string;
  description?: string;  // the YouTube description as typed; "" = none, omitted = template
}

export interface UploadFiles {
  // tagged (MP3) is the required file — Basic license needs it,
  // and BeatStars can't publish without an MP3 preview
  tagged: File;
  master?: File;
  stems?: File;
  artwork?: File;  // cover art (PNG/JPG)
  video?: File;    // MP4/MOV/WEBM, YouTube only
}

export interface BeatOut {
  id: number;
  title: string;
  bpm: number | null;
  music_key: string | null;
  tags: string[];
  price_cents: number | null;
  plays: number;
  platform_statuses: Partial<Record<PlatformProvider, BeatPlatformStatus>>;
  released_at: string | null;
  created_at: string;
  /** The latest upload job with cover art, for `/uploads/{id}/artwork`. */
  artwork_upload_id: number | null;
}

export interface BeatCount {
  total: number;
}

// Overview's figures, counted over every row — app/schemas/stats.py
export interface StatsOut {
  uploads: number;
  uploads_this_week: number;
  beats: number;
  drafts: number;
  plays: number;
}

// Tracks shared with friends (desktop only) — app/schemas/collab.py
export interface CollabFriendOut {
  id: string;
  name: string;
  status: "friend" | "incoming" | "outgoing";
  online: boolean;
}

export interface CollabMemberOut {
  id: string;
  name: string;
  you: boolean;
  online: boolean;
  /** Since when they've said they're working on it. */
  working_since: string | null;
}

export interface CollabVersionOut {
  id: string;
  number: number;
  author: string;
  yours: boolean;
  created_at: string;
  note: string;
  bpm: number;
  music_key: string;
  size_bytes: number;
  stems: number;
  seen: boolean;
  /** remote: a friend has the files. wanted: on their way. ready: here. */
  state: "remote" | "wanted" | "ready";
  done_bytes: number;
  /** Why nothing is arriving yet. */
  waiting: string | null;
}

export interface CollabTrackOut {
  id: string;
  title: string;
  /** Shared by you first, so you decide who's in it. */
  yours: boolean;
  project: string | null;
  members: CollabMemberOut[];
  /** Newest first. */
  versions: CollabVersionOut[];
}

export interface CollabOut {
  enabled: boolean;
  /** Turned on, but this PC couldn't connect. */
  failed: boolean;
  name: string;
  /** Yours, to give to friends. */
  code: string;
  friends: CollabFriendOut[];
  tracks: CollabTrackOut[];
}

export interface CollabShareCreate {
  /** A new version of this track; null: a new track for `friends`. */
  track_id: string | null;
  friends: string[];
  title: string;
  bpm: number;
  music_key: string;
  note: string;
  project: string | null;
}

export interface CollabShareOut {
  id: string;
  phase: "rendering" | "sharing" | "done" | "failed";
  message: string;
}

// FL Studio companion (desktop only) — app/schemas/companion.py
export type CompanionMode = "collapsed" | "hover" | "expanded";

/** The companion's own form, as typed (BPM text, tags comma-separated). */
export interface CompanionForm {
  project: string | null;
  title: string;
  bpm: string;
  music_key: string;
  tags: string;
  targets: PlatformProvider[];
  genre: string;
  description: string | null;
}

export interface CompanionFormOut {
  form: CompanionForm;
  artwork: { name: string; size_bytes: number } | null;
}

export interface CompanionWindowOut {
  version: number;
  mode: CompanionMode;
  driving: boolean;
  /** From a render's start until a moment after it ends: the banner. */
  export: CompanionExport | null;
  enabled: boolean;
  /** The main window's theme choice (null: follow Windows). */
  theme: "light" | "dark" | null;
}

/** driving: FL's windows are being driven. rendering: FL renders on its own.
 * done / failed: shown for a moment after the render ends. */
export interface CompanionExport {
  project: string;
  phase: "driving" | "rendering" | "done" | "failed";
}

export interface CompanionRunCreate {
  title: string;
  bpm: number;
  music_key: string;
  tags: string[];
  targets: PlatformProvider[];
  genre: string | null;
  description: string | null;
}

export interface CompanionRunOut {
  id: string;
  phase: "rendering" | "uploading" | "failed";
  message: string;
  upload_id: number | null;
}

// FL Studio render (desktop only) — app/schemas/fl_studio.py
export type FlFileRole = "tagged" | "master" | "stems";

export interface FlStudioOut {
  installed: boolean;
  name: string | null;
}

export interface FlOpenOut {
  running: boolean;
  project: string | null; // null: FL closed, or the project was never saved
}

export interface FlRenderCreate {
  project_path: string | null; // null renders the project open in FL Studio
  title: string;
  bpm: number;
  music_key: string;
}

export interface FlRenderOut {
  id: string;
  status: "rendering" | "done" | "failed";
  message: string;
  files: { role: FlFileRole; name: string; size_bytes: number }[];
}

// Desktop Upload draft and prefs — app/schemas/local_state.py
export type DraftRole = "tagged" | "master" | "stems" | "artwork" | "video";

export interface DraftMeta {
  title: string;
  tags: string;
  bpm: string;
  music_key: string;
  price: string;
  license_type: LicenseType;
  genre: string;
  /** Null until the form fills in the producer's template; "" is an emptied field. */
  description: string | null;
  targets: PlatformProvider[];
}

export interface DraftFileOut {
  role: DraftRole;
  name: string;
  size_bytes: number;
  saved_at: string;
}

export interface DraftOut {
  meta: DraftMeta | null;
  files: DraftFileOut[];
}

export interface Prefs {
  theme: "light" | "dark" | null;
  dev_notice_dismissed: boolean;
  welcome_seen: boolean;
  /** Set once the hosted waitlist took the producer's YouTube tester request. */
  youtube_access_email: string | null;
  youtube_access_requested_at: string | null;
  /** The bubble over FL Studio (also the tray's "Show bubble in FL Studio"). */
  companion_enabled: boolean;
  start_with_windows: boolean;
}

export interface YouTubeAccessOut {
  email: string;
  requested_at: string;
}
