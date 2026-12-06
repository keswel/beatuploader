import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/target";
import type { DraftRole, LicenseType, PlatformProvider } from "@/lib/types";

/**
 * The Upload form, owned above the routes so it survives switching pages, and
 * mirrored to the local backend's data folder so it survives closing the app,
 * a reload or a crash. Losing a producer's half-prepared upload is the one
 * thing this app must never do.
 *
 * Restored files stay on disk as `SavedFile`s (name and size only) and are
 * read back only when the upload is sent.
 */

export type FileRole = DraftRole;

/** A file kept in the draft from an earlier session. */
export interface SavedFile {
  saved: true;
  name: string;
  size: number;
  /** When the copy was made; a re-export after this isn't what's in the slot. */
  savedAt: string;
}

export type DraftFile = File | SavedFile;

export type PendingFiles = Record<FileRole, DraftFile | null>;

export interface Metadata {
  title: string;
  tags: string;
  bpm: string;
  music_key: string;
  price: string;
  license_type: LicenseType;
  genre: string;
  description: string;
}

export const ROLES: FileRole[] = ["tagged", "master", "stems", "artwork", "video"];

export const emptyFiles: PendingFiles = {
  master: null,
  tagged: null,
  stems: null,
  artwork: null,
  video: null,
};

export const emptyMeta: Metadata = {
  title: "",
  tags: "",
  bpm: "",
  music_key: "",
  price: "",
  license_type: "AUTO",
  genre: "",
  description: "",
};

interface UploadDraft {
  files: PendingFiles;
  setFiles: (update: (prev: PendingFiles) => PendingFiles) => void;
  meta: Metadata;
  setMeta: (meta: Metadata) => void;
  /** False until the saved draft has been read (always true on the website). */
  restored: boolean;
  /** Chosen platforms; null until the first platforms load picks the default. */
  targets: PlatformProvider[] | null;
  setTargets: (update: (prev: PlatformProvider[] | null) => PlatformProvider[]) => void;
  /** Connected platforms already offered once, so a deselection sticks. */
  seen: PlatformProvider[] | null;
  setSeen: (seen: PlatformProvider[]) => void;
  /** Set when a file couldn't be copied into the draft, so it wouldn't survive a restart. */
  saveError: string | null;
  /** The "restored your last draft" notice was closed (kept across page switches). */
  restoreNoticeClosed: boolean;
  closeRestoreNotice: () => void;
  /** Every file as a real File, reading saved ones back from the draft. */
  resolveFiles: () => Promise<Record<FileRole, File | null>>;
  /** Empties the form and the saved draft, after the upload has started. */
  clear: () => void;
}

const UploadDraftContext = createContext<UploadDraft | null>(null);

export const isSaved = (f: DraftFile | null): f is SavedFile => !!f && "saved" in f;

export function UploadDraftProvider({ children }: { children: ReactNode }) {
  const [files, setFilesState] = useState<PendingFiles>(emptyFiles);
  const [meta, setMeta] = useState<Metadata>(emptyMeta);
  const [targets, setTargetsState] = useState<PlatformProvider[] | null>(null);
  const [seen, setSeen] = useState<PlatformProvider[] | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [restoreNoticeClosed, setRestoreNoticeClosed] = useState(false);
  const closeRestoreNotice = useCallback(() => setRestoreNoticeClosed(true), []);
  // Nothing is written until the saved draft has been read, so an empty form
  // on startup can never overwrite it.
  const [restored, setRestored] = useState(!IS_DESKTOP);

  // Draft writes run one at a time, in order: a slot saved and then removed
  // must end up removed, and clearing must come after every save before it.
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const enqueue = useCallback((op: () => Promise<unknown>) => {
    chain.current = chain.current.then(op).catch(() => undefined);
  }, []);

  // What the draft on disk holds, per slot, to diff the next change against.
  const synced = useRef<PendingFiles>(emptyFiles);

  useEffect(() => {
    if (!IS_DESKTOP) return;
    let cancelled = false;
    api.draft
      .get()
      .then((draft) => {
        if (cancelled) return;
        const restoredFiles = { ...emptyFiles };
        for (const f of draft.files) {
          restoredFiles[f.role] = {
            saved: true,
            name: f.name,
            size: f.size_bytes,
            savedAt: f.saved_at,
          };
        }
        synced.current = restoredFiles;
        // Restoring only fills what's still empty, so a file dropped in the
        // moment before the draft loaded isn't replaced by an older one.
        setFilesState((prev) => {
          const merged = { ...prev };
          for (const role of ROLES) merged[role] = prev[role] ?? restoredFiles[role];
          return merged;
        });
        if (draft.meta) {
          const { targets: savedTargets, ...fields } = draft.meta;
          setMeta((prev) => (prev === emptyMeta ? { ...emptyMeta, ...fields } : prev));
          setTargetsState((prev) => prev ?? savedTargets);
        }
      })
      .catch(() => {
        // No draft to restore; start empty.
      })
      .finally(() => !cancelled && setRestored(true));
    return () => {
      cancelled = true;
    };
  }, []);

  const setFiles = useCallback((update: (prev: PendingFiles) => PendingFiles) => {
    setFilesState(update);
  }, []);

  const setTargets = useCallback(
    (update: (prev: PlatformProvider[] | null) => PlatformProvider[]) => setTargetsState(update),
    [],
  );

  // Mirror slot changes to disk: a new File is copied in, an emptied slot removed.
  useEffect(() => {
    if (!IS_DESKTOP || !restored) return;
    for (const role of ROLES) {
      const next = files[role];
      const prev = synced.current[role];
      if (next === prev) continue;
      if (next === null) {
        enqueue(() => api.draft.deleteFile(role));
      } else if (!isSaved(next)) {
        const file = next;
        enqueue(() =>
          api.draft.putFile(role, file).then(
            () => setSaveError(null),
            () =>
              setSaveError(
                `Couldn't keep a copy of ${file.name}. It's still added, but would be lost if the app closed.`,
              ),
          ),
        );
      }
    }
    synced.current = files;
  }, [files, restored, enqueue]);

  // Fields save shortly after typing stops.
  useEffect(() => {
    if (!IS_DESKTOP || !restored) return;
    const t = setTimeout(() => {
      enqueue(() => api.draft.putMeta({ ...meta, targets: targets ?? [] }));
    }, 400);
    return () => clearTimeout(t);
  }, [meta, targets, restored, enqueue]);

  const resolveFiles = useCallback(async () => {
    const out = {} as Record<FileRole, File | null>;
    await Promise.all(
      ROLES.map(async (role) => {
        const f = files[role];
        out[role] = isSaved(f) ? await api.draft.file(role, f.name) : f;
      }),
    );
    return out;
  }, [files]);

  const clear = useCallback(() => {
    synced.current = emptyFiles;
    setFilesState(emptyFiles);
    setMeta(emptyMeta);
    setSaveError(null);
    if (IS_DESKTOP) enqueue(() => api.draft.clear());
  }, [enqueue]);

  return (
    <UploadDraftContext.Provider
      value={{
        files,
        setFiles,
        meta,
        setMeta,
        restored,
        targets,
        setTargets,
        seen,
        setSeen,
        saveError,
        restoreNoticeClosed,
        closeRestoreNotice,
        resolveFiles,
        clear,
      }}
    >
      {children}
    </UploadDraftContext.Provider>
  );
}

export function useUploadDraft(): UploadDraft {
  const ctx = useContext(UploadDraftContext);
  if (!ctx) throw new Error("useUploadDraft needs an UploadDraftProvider above it");
  return ctx;
}
