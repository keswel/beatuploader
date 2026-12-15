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
import { useAuth } from "@/lib/auth";
import type { DraftMeta, DraftRole, PlatformProvider } from "@/lib/types";

/**
 * The Upload form, owned above the routes so it survives switching pages, and
 * mirrored to the local backend's data folder so it survives closing the app,
 * a reload or a crash. Losing a producer's half-prepared upload is the one
 * thing this app must never do.
 *
 * Restored files stay on disk as `SavedFile`s (name and size only) and are
 * read back only when the upload is sent.
 */

/** A file kept in the draft from an earlier session. */
export interface SavedFile {
  saved: true;
  name: string;
  size: number;
  /** When the copy was made; a re-export after this isn't what's in the slot. */
  savedAt: string;
}

export type DraftFile = File | SavedFile;

export type PendingFiles = Record<DraftRole, DraftFile | null>;

/** The form's fields; the draft adds the chosen platforms. */
export type Metadata = Omit<DraftMeta, "targets">;

export const ROLES: DraftRole[] = ["tagged", "master", "stems", "artwork", "video"];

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
  description: null,
};

interface UploadDraft {
  files: PendingFiles;
  setFiles: (update: (prev: PendingFiles) => PendingFiles) => void;
  meta: Metadata;
  setMeta: (meta: Metadata) => void;
  /** False until loading the saved draft is over (read, or given up on). */
  restored: boolean;
  /** Chosen platforms; null until the first platforms load picks the default. */
  targets: PlatformProvider[] | null;
  setTargets: (update: (prev: PlatformProvider[] | null) => PlatformProvider[]) => void;
  /** Connected platforms already offered once, so a deselection sticks. */
  seen: PlatformProvider[] | null;
  setSeen: (seen: PlatformProvider[]) => void;
  /** Set when the draft couldn't be loaded, or a file or the details couldn't be saved into it, so they wouldn't survive a restart. */
  saveError: string | null;
  /** The "restored your last draft" notice was closed (kept across page switches). */
  restoreNoticeClosed: boolean;
  closeRestoreNotice: () => void;
  /** Every file as a real File, reading saved ones back from the draft. */
  resolveFiles: () => Promise<Record<DraftRole, File | null>>;
  /** Empties the form and the saved draft, after the upload has started. */
  clear: () => void;
}

const UploadDraftContext = createContext<UploadDraft | null>(null);

export const isSaved = (f: DraftFile | null): f is SavedFile => !!f && "saved" in f;

const DRAFT_LOAD_ATTEMPTS = 3;

export function UploadDraftProvider({ children }: { children: ReactNode }) {
  const [files, setFiles] = useState<PendingFiles>(emptyFiles);
  const [meta, setMeta] = useState<Metadata>(emptyMeta);
  const [targets, setTargets] = useState<PlatformProvider[] | null>(null);
  const [seen, setSeen] = useState<PlatformProvider[] | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  // Apart from saveError (files): a details save that works mustn't clear a
  // file's warning, nor the reverse.
  const [metaSaveError, setMetaSaveError] = useState<string | null>(null);
  const [restoreNoticeClosed, setRestoreNoticeClosed] = useState(false);
  const closeRestoreNotice = useCallback(() => setRestoreNoticeClosed(true), []);
  // Loading is over (the saved draft is in, or it couldn't be read), so the
  // page can fill in its defaults.
  const [restored, setRestored] = useState(false);
  // Nothing is written until the saved draft has been read, so an empty form
  // can never overwrite it. If it can't be read, nothing is written at all.
  const [canSave, setCanSave] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Draft writes run one at a time, in order: a slot saved and then removed
  // must end up removed, and clearing must come after every save before it.
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const enqueue = useCallback((op: () => Promise<unknown>) => {
    chain.current = chain.current.then(op).catch(() => undefined);
  }, []);

  // What the draft on disk holds, per slot, to diff the next change against.
  const synced = useRef<PendingFiles>(emptyFiles);

  useEffect(() => {
    let cancelled = false;
    // A failure here is transient (the engine is local), so try again a
    // couple of times before giving up for this session.
    const load = async () => {
      for (let attempt = 1; ; attempt++) {
        try {
          return await api.draft.get();
        } catch (err) {
          if (cancelled || attempt >= DRAFT_LOAD_ATTEMPTS) throw err;
          await new Promise((r) => setTimeout(r, 1000 * attempt));
        }
      }
    };
    load()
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
        setFiles((prev) => {
          const merged = { ...prev };
          for (const role of ROLES) merged[role] = prev[role] ?? restoredFiles[role];
          return merged;
        });
        if (draft.meta) {
          const { targets: savedTargets, ...fields } = draft.meta;
          setMeta((prev) => (prev === emptyMeta ? { ...emptyMeta, ...fields } : prev));
          setTargets((prev) => prev ?? savedTargets);
        }
        setCanSave(true);
        setRestored(true);
      })
      .catch(() => {
        if (cancelled) return;
        setLoadError(
          "Couldn't load your saved draft. It's still on disk, but nothing you change here is saved until you restart Beatuploader.",
        );
        setRestored(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Mirror slot changes to disk: a new File is copied in, an emptied slot removed.
  useEffect(() => {
    if (!canSave) return;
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
  }, [files, canSave, enqueue]);

  // A new draft's description starts as the producer's template, as real text
  // they can edit line by line. Until they do, a template saved in Settings
  // replaces it; once they've changed it (or emptied it), it's theirs.
  const { user } = useAuth();
  const template = user?.youtube_description_template ?? "";
  const filledWith = useRef<string | null>(null);
  useEffect(() => {
    if (!restored || !user) return;
    const current = meta.description;
    if (current === null || (current === filledWith.current && current !== template)) {
      filledWith.current = template;
      setMeta({ ...meta, description: template });
    } else if (current === template) {
      filledWith.current = template; // a restored draft still on the template
    }
  }, [restored, user, template, meta]);

  // Fields save shortly after typing stops.
  useEffect(() => {
    if (!canSave) return;
    const t = setTimeout(() => {
      enqueue(() =>
        api.draft.putMeta({ ...meta, targets: targets ?? [] }).then(
          () => setMetaSaveError(null),
          () =>
            setMetaSaveError(
              "Couldn't save your details. They're still filled in, but would be lost if the app closed.",
            ),
        ),
      );
    }, 400);
    return () => clearTimeout(t);
  }, [meta, targets, canSave, enqueue]);

  const resolveFiles = useCallback(async () => {
    const out = {} as Record<DraftRole, File | null>;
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
    setFiles(emptyFiles);
    setMeta(emptyMeta);
    setSaveError(null);
    setMetaSaveError(null);
    // After a failed load the draft on disk is one the producer hasn't seen:
    // leave it for the next start.
    if (canSave) enqueue(() => api.draft.clear());
  }, [enqueue, canSave]);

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
        saveError: loadError ?? saveError ?? metaSaveError,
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
