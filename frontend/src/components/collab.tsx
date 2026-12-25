import { useEffect, useState } from "react";
import { Check, Copy, FolderOpen, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Field, PlatformCheck } from "@/components/upload-fields";
import { NAME_MAX_CHARS } from "@/lib/limits";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCollabAction } from "@/lib/collab";
import { cn, formatBytes, formatWhen, ICON_STROKE } from "@/lib/utils";
import type { CollabFriendOut, CollabOut, CollabTrackOut, CollabVersionOut } from "@/lib/types";

/** Sharing's pieces, used by the Friends page and the FL companion's panel. */

export function Problem({ children }: { children: string | null }) {
  return (
    children && (
      <p role="alert" className="text-[12px] text-red-400">
        {children}
      </p>
    )
  );
}

/** Shown until the producer turns sharing on: nothing connects before that. */
export function SharingSetup({ name }: { name: string }) {
  const { user } = useAuth();
  const [typed, setTyped] = useState<string | null>(null);
  const { run, busy, error } = useCollabAction();
  const value = typed ?? (name || user?.handle || "");
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void run(() => api.collab.putProfile(value.trim(), true));
      }}
    >
      <p className="text-sm text-zinc-400">
        Share a track from FL Studio and your friends get the MP3, WAV and stems. They can send
        their version back, and every version is kept.
      </p>
      <Field label="Your name, as friends see it" htmlFor="collab-name">
        <Input
          id="collab-name"
          required
          maxLength={NAME_MAX_CHARS}
          value={value}
          onChange={(e) => setTyped(e.target.value)}
        />
      </Field>
      <p className="text-xs text-zinc-500">
        Files go between your PC and your friends', encrypted. While sharing is on, friends and the
        public relay that connects you can see your IP address.
      </p>
      <Problem>{error}</Problem>
      <Button type="submit" disabled={busy || !value.trim()}>
        {busy && <Loader2 className="animate-spin" />}
        Turn on sharing
      </Button>
    </form>
  );
}

/** The producer's code to give out, and the box for a friend's. */
export function AddFriend({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  const [theirs, setTheirs] = useState("");
  const { run, busy, error } = useCollabAction();
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <div className="space-y-3">
      <Field label="Your friend code" htmlFor="collab-code">
        <div className="flex gap-2">
          <Input
            id="collab-code"
            readOnly
            value={code}
            onFocus={(e) => e.target.select()}
            className="font-mono text-xs"
          />
          <Button
            variant="secondary"
            onClick={() => void navigator.clipboard.writeText(code).then(() => setCopied(true))}
          >
            {copied ? <Check /> : <Copy />}
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
      </Field>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => api.collab.addFriend(theirs)).then((ok) => ok && setTheirs(""));
        }}
      >
        <Field label="Add a friend" htmlFor="collab-add">
          <div className="flex gap-2">
            <Input
              id="collab-add"
              placeholder="Paste their code"
              autoComplete="off"
              value={theirs}
              onChange={(e) => setTheirs(e.target.value)}
              className="font-mono text-xs"
            />
            <Button type="submit" variant="secondary" disabled={busy || !theirs.trim()}>
              Add
            </Button>
          </div>
        </Field>
      </form>
      <Problem>{error}</Problem>
    </div>
  );
}

function OnlineDot({ online }: { online: boolean }) {
  return (
    <span
      title={online ? "Online" : "Offline"}
      className={cn("h-2 w-2 shrink-0 rounded-full", online ? "bg-emerald-500" : "bg-zinc-700")}
    />
  );
}

export function FriendRow({ friend }: { friend: CollabFriendOut }) {
  const { run, busy, error } = useCollabAction();
  const [confirming, setConfirming] = useState(false);
  const remove = () => void run(() => api.collab.removeFriend(friend.id));
  const shortCode = `${friend.id.slice(0, 8)}…`;
  return (
    <li className="py-2.5">
      <div className="flex min-h-8 items-center gap-2.5">
        {friend.status === "friend" && <OnlineDot online={friend.online} />}
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium">{friend.name || shortCode}</div>
          {friend.status === "incoming" && (
            // Anyone can use any name; the code is what's theirs.
            <div className="text-xs text-zinc-500">Wants to be friends. Code {shortCode}</div>
          )}
          {friend.status === "outgoing" && (
            <div className="text-xs text-zinc-500">
              Hasn't accepted yet. You both need to be online.
            </div>
          )}
        </div>
        {friend.status === "incoming" ? (
          <>
            <Button
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() => void run(() => api.collab.addFriend(friend.id))}
            >
              Accept
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={remove}>
              Decline
            </Button>
          </>
        ) : confirming ? (
          <>
            <Button size="sm" variant="destructive" disabled={busy} onClick={remove}>
              Remove
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </>
        ) : (
          <button
            type="button"
            aria-label={`Remove ${friend.name || shortCode}`}
            onClick={() => setConfirming(true)}
            className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-500 hover:text-foreground focus-ring"
          >
            <X className="h-4 w-4" {...ICON_STROKE} />
          </button>
        )}
      </div>
      {confirming && friend.status === "friend" && (
        <p className="mt-1 text-xs text-zinc-500">
          They leave the tracks you started, but keep the files they already have.
        </p>
      )}
      <Problem>{error}</Problem>
    </li>
  );
}

export function FriendPicker({
  friends,
  picked,
  onChange,
}: {
  friends: CollabFriendOut[];
  picked: string[];
  onChange: (ids: string[]) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1 rounded-xl bg-sunken p-1 shadow-pressed">
      {friends.map((f) => (
        <PlatformCheck
          key={f.id}
          label={f.name || f.id.slice(0, 8)}
          selected={picked.includes(f.id)}
          onToggle={() =>
            onChange(picked.includes(f.id) ? picked.filter((id) => id !== f.id) : [...picked, f.id])
          }
        />
      ))}
    </div>
  );
}

/** Every shared track. What's new stays marked for as long as this is open. */
export function TrackList({ collab, className }: { collab: CollabOut; className?: string }) {
  const [fresh, setFresh] = useState<string[]>([]);
  const unseen = collab.tracks
    .flatMap((t) => t.versions.filter((v) => !v.seen).map((v) => v.id))
    .join();
  useEffect(() => {
    if (!unseen) return;
    setFresh((old) => [...new Set([...old, ...unseen.split(",")])]);
    // If it fails they only stay marked as new.
    void api.collab.seen().catch(() => {});
  }, [unseen]);
  return (
    <div className={className}>
      {collab.tracks.map((t) => (
        <TrackCard key={t.id} track={t} friends={collab.friends} fresh={fresh} />
      ))}
    </div>
  );
}

function TrackCard({
  track,
  friends,
  fresh,
}: {
  track: CollabTrackOut;
  friends: CollabFriendOut[];
  fresh: string[];
}) {
  const { run, busy, error } = useCollabAction();
  const [showAll, setShowAll] = useState(false);
  const [editing, setEditing] = useState<"people" | "remove" | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const workingOnIt = track.members.some((m) => m.you && m.working_since);
  const others = track.members.filter((m) => !m.you);
  const versions = showAll ? track.versions : track.versions.slice(0, 2);
  const older = track.versions.length - versions.length;
  const accepted = friends.filter((f) => f.status === "friend");

  return (
    <section
      aria-label={track.title}
      className="space-y-3 rounded-2xl bg-raised p-4 text-foreground shadow-raised"
    >
      <div>
        <h3 className="truncate text-sm font-semibold">{track.title}</h3>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-500">
          {others.length === 0 && "Only you"}
          {others.map((m) => (
            <span key={m.id} className="flex items-center gap-1.5">
              <OnlineDot online={m.online} />
              {m.name}
            </span>
          ))}
        </div>
      </div>
      {others.map(
        (m) =>
          m.working_since && (
            <p key={m.id} className="text-xs text-amber-300">
              {m.name} is working on it (since {formatWhen(m.working_since)})
            </p>
          ),
      )}
      <ul className="divide-y divide-hair">
        {versions.map((v) => (
          <VersionRow key={v.id} version={v} isNew={fresh.includes(v.id)} />
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-1">
        <PlatformCheck
          label="I'm working on it"
          selected={workingOnIt}
          onToggle={() => void run(() => api.collab.setWorking(track.id, !workingOnIt))}
        />
        {older > 0 && (
          <Button size="sm" variant="ghost" onClick={() => setShowAll(true)}>
            {older} older
          </Button>
        )}
        {track.yours && accepted.length > 0 && (
          <Button
            size="sm"
            variant="ghost"
            aria-expanded={editing === "people"}
            onClick={() => {
              setPicked(accepted.filter((f) => others.some((m) => m.id === f.id)).map((f) => f.id));
              setEditing(editing === "people" ? null : "people");
            }}
          >
            People
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={editing === "remove"}
          onClick={() => setEditing(editing === "remove" ? null : "remove")}
        >
          Remove
        </Button>
      </div>
      {editing === "people" && (
        <div className="space-y-2">
          <FriendPicker friends={accepted} picked={picked} onChange={setPicked} />
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() =>
              void run(() => api.collab.setMembers(track.id, picked)).then(
                (ok) => ok && setEditing(null),
              )
            }
          >
            Save
          </Button>
        </div>
      )}
      {editing === "remove" && (
        <div className="space-y-2">
          <p className="text-xs text-zinc-500">
            You won't get new versions of it. The files on your PC stay.
          </p>
          <Button
            size="sm"
            variant="destructive"
            disabled={busy}
            onClick={() => void run(() => api.collab.leaveTrack(track.id))}
          >
            Remove from my list
          </Button>
        </div>
      )}
      <Problem>{error}</Problem>
    </section>
  );
}

function VersionRow({ version: v, isNew }: { version: CollabVersionOut; isNew: boolean }) {
  const { run, busy, error } = useCollabAction();
  const percent = Math.min(100, Math.round((v.done_bytes / v.size_bytes) * 100));
  return (
    <li className="space-y-1.5 py-2.5">
      <div className="flex items-center gap-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-[13px] font-medium">
            <span className="truncate">
              v{v.number} by {v.yours ? "you" : v.author}
            </span>
            {isNew && <Badge>New</Badge>}
          </div>
          <div className="text-xs text-zinc-500">
            {formatWhen(v.created_at)} · {v.bpm} BPM, {v.music_key} · {v.stems}{" "}
            {v.stems === 1 ? "stem" : "stems"}, {formatBytes(v.size_bytes)}
          </div>
        </div>
        {v.state === "ready" && (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            title="Drag the stems from the folder into FL Studio"
            onClick={() => void run(() => api.collab.open(v.id))}
          >
            <FolderOpen />
            Open stems
          </Button>
        )}
        {v.state === "remote" && (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => void run(() => api.collab.download(v.id))}
          >
            Get files
          </Button>
        )}
        {v.state === "wanted" && (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => void run(() => api.collab.cancelDownload(v.id))}
          >
            Cancel
          </Button>
        )}
      </div>
      {v.note && (
        <p className="whitespace-pre-wrap break-words text-[13px] text-zinc-300">{v.note}</p>
      )}
      {v.state === "wanted" && (
        <>
          <div
            role="progressbar"
            aria-label={`Getting v${v.number}`}
            aria-valuenow={percent}
            className="h-1.5 overflow-hidden rounded-full bg-sunken shadow-pressed"
          >
            <div
              className="h-full bg-lilac transition-[width] duration-500"
              style={{ width: `${percent}%` }}
            />
          </div>
          {v.waiting && <p className="text-xs text-zinc-500">{v.waiting}.</p>}
        </>
      )}
      <Problem>{error}</Problem>
    </li>
  );
}
