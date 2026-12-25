import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { AddFriend, FriendPicker, FriendRow, SharingSetup, TrackList } from "@/components/collab";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { fieldClass } from "@/components/ui/input";
import { bpmProblem, Field } from "@/components/upload-fields";
import { NOTE_MAX_CHARS } from "@/lib/limits";
import { api, ApiError } from "@/lib/api";
import { useCollab } from "@/lib/collab";
import { cn } from "@/lib/utils";
import type { CollabShareOut, CompanionForm } from "@/lib/types";

/** The share under way: rendering in FL, then handing the files over. */
export function useShare() {
  const [share, setShare] = useState<CollabShareOut | null>(null);
  const running = share?.phase === "rendering" || share?.phase === "sharing";
  useEffect(() => {
    if (!share || !running) return;
    const timer = setInterval(() => {
      api.collab
        .getShare(share.id)
        .then(setShare)
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [share, running]);
  return { share, setShare, running };
}

/** The companion's Share tab: sends the project open in FL to friends.
 * `fields` is the title, BPM and key it has in common with the Upload tab. */
export function SharePanel({
  form,
  project,
  fields,
  sharing,
  uploading,
}: {
  form: CompanionForm;
  project: string | null;
  fields: React.ReactNode;
  sharing: ReturnType<typeof useShare>;
  uploading: boolean;
}) {
  const { data, isError, isFetching, refetch } = useCollab(true);
  // The track the producer picked ("" is a new one); until they do, the one
  // this project was last shared to.
  const [choice, setChoice] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  useEffect(() => setChoice(null), [project]);

  if (!data) {
    return isError ? (
      <LoadError what="your friends" onRetry={() => void refetch()} retrying={isFetching} />
    ) : (
      <div className="flex flex-1 items-center justify-center">
        <Loader2 className="h-5 w-5 animate-spin text-zinc-500" />
      </div>
    );
  }
  if (!data.enabled) {
    return (
      <div className="overflow-y-auto px-4 pb-4">
        <SharingSetup name={data.name} />
      </div>
    );
  }

  const friends = data.friends.filter((f) => f.status === "friend");
  if (friends.length === 0 && data.tracks.length === 0) {
    return (
      <div className="overflow-y-auto px-4 pb-4">
        {data.code && <AddFriend code={data.code} />}
        <ul className="mt-2 divide-y divide-hair">
          {data.friends.map((f) => (
            <FriendRow key={f.id} friend={f} />
          ))}
        </ul>
      </div>
    );
  }

  const suggested = data.tracks.find((t) => project !== null && t.project === project)?.id;
  const track = data.tracks.find((t) => t.id === (choice ?? suggested));
  const { share, setShare, running } = sharing;

  const submit = async () => {
    const bpm = Number(form.bpm);
    const missing = !form.title.trim()
      ? "Add a title."
      : (bpmProblem(bpm) ??
        (!form.music_key.trim()
          ? "Add the key."
          : !track && picked.length === 0
            ? "Pick a friend."
            : null));
    setProblem(missing);
    if (missing) return;
    setStarting(true);
    try {
      setShare(
        await api.collab.share({
          track_id: track?.id ?? null,
          friends: track ? [] : picked,
          title: form.title.trim(),
          bpm,
          music_key: form.music_key.trim(),
          note: note.trim(),
          project,
        }),
      );
      setNote("");
    } catch (err) {
      setProblem(err instanceof ApiError ? err.detail : "Couldn't start the render.");
    } finally {
      setStarting(false);
    }
  };

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 pb-3">
        {fields}
        {data.tracks.length > 0 && (
          <Field label="Share as" htmlFor="s-track">
            <select
              id="s-track"
              value={track?.id ?? ""}
              onChange={(e) => setChoice(e.target.value)}
              className={cn("h-9 w-full px-2.5", fieldClass)}
            >
              <option value="">A new track</option>
              {data.tracks.map((t) => (
                <option key={t.id} value={t.id}>
                  A new version of {t.title}
                </option>
              ))}
            </select>
          </Field>
        )}
        {!track && (
          <Field label="With">
            <FriendPicker friends={friends} picked={picked} onChange={setPicked} />
          </Field>
        )}
        <Field label="Note" htmlFor="s-note">
          <textarea
            id="s-note"
            rows={2}
            maxLength={NOTE_MAX_CHARS}
            placeholder="New drums, needs a melody"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className={cn("w-full resize-none px-3 py-2 text-[13px]", fieldClass)}
          />
        </Field>
        <TrackList collab={data} className="space-y-3" />
      </div>
      <div className="flex flex-col gap-2 border-t border-hair px-4 py-3">
        <ShareLine share={share} problem={problem} />
        <Button onClick={() => void submit()} disabled={starting || running || uploading}>
          {(starting || running) && <Loader2 className="animate-spin" />}
          {share?.phase === "rendering"
            ? "Rendering…"
            : share?.phase === "sharing"
              ? "Sharing…"
              : "Render & share"}
        </Button>
      </div>
    </>
  );
}

function ShareLine({ share, problem }: { share: CollabShareOut | null; problem: string | null }) {
  if (problem) return <p className="text-[12px] text-red-400">{problem}</p>;
  if (!share) {
    return (
      <p className="text-[12px] text-zinc-500">
        Renders the MP3, WAV and stems. Leave FL Studio alone for a few seconds while it starts.
      </p>
    );
  }
  switch (share.phase) {
    case "done":
      return (
        <p className="text-[12px] text-emerald-400">
          Shared. Friends can get it whenever you're both online.
        </p>
      );
    case "failed":
      return <p className="text-[12px] text-red-400">{share.message}</p>;
    default:
      return <p className="truncate text-[12px] text-zinc-400">{share.message}…</p>;
  }
}
