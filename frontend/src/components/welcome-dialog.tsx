import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  GmailFallback,
  useYouTubeAccess,
  YouTubeAccessForm,
} from "@/components/youtube-access";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Desktop, once: what it takes to start, with the YouTube tester request up
 * front (only testers can connect YouTube while Google reviews the app).
 * Not shown to anyone who already connected YouTube or asked for access.
 */
export function WelcomeDialog() {
  const qc = useQueryClient();
  const access = useYouTubeAccess();
  const { data: platforms } = useQuery({
    queryKey: ["platforms"],
    queryFn: api.platforms.list,
  });
  const [closed, setClosed] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

  const youtube = platforms?.find((p) => p.provider === "youtube");
  const beatstars = platforms?.find((p) => p.provider === "beatstars");
  const open =
    !closed &&
    !!access.prefs &&
    !access.prefs.welcome_seen &&
    !!youtube?.configured &&
    youtube.status !== "connected" &&
    (!access.requestedFor || !!sentTo);

  const dismiss = () => {
    setClosed(true);
    api.prefs
      .update({ welcome_seen: true })
      .then(() => qc.invalidateQueries({ queryKey: ["prefs"] }))
      .catch(() => {
        // Not saved: it shows once more next launch.
      });
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && dismiss()}>
      <DialogContent
        className="max-w-[460px] gap-5 p-7"
        // A stray click beside it shouldn't throw it away for good.
        onInteractOutside={(e) => e.preventDefault()}
      >
        <DialogHeader className="space-y-1">
          <Logo className="mb-2 h-5 w-auto self-start" />
          <DialogTitle className="text-xl">Welcome to Beatuploader</DialogTitle>
          <DialogDescription>
            Three things and you're uploading everywhere at once.
          </DialogDescription>
        </DialogHeader>

        <ol className="space-y-2.5 text-[13px]">
          <li className="flex gap-2.5">
            <StepNumber n={1} done={!!sentTo} current />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="font-semibold leading-[22px]">Get YouTube access</div>
              {sentTo ? (
                <p className="text-[12.5px] leading-relaxed text-zinc-500" role="status">
                  Requested for {sentTo}. We'll email you once you're added,
                  usually within a day.
                </p>
              ) : (
                <>
                  <p className="text-[12.5px] leading-relaxed text-zinc-500">
                    YouTube is invite-only while Google reviews the app. Tell us
                    the Google account you use for YouTube and we'll add you,
                    usually within a day.
                  </p>
                  <YouTubeAccessForm onRequested={(out) => setSentTo(out.email)} />
                </>
              )}
            </div>
          </li>
          <li className="flex gap-2.5">
            <StepNumber n={2} done={beatstars?.status === "connected"} />
            <span className="leading-[22px] text-zinc-500">
              Connect BeatStars on the Platforms page
            </span>
          </li>
          <li className="flex gap-2.5">
            <StepNumber n={3} />
            <span className="leading-[22px] text-zinc-500">
              Connect YouTube once we email you
            </span>
          </li>
        </ol>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hair pt-4">
          {sentTo ? <span /> : <GmailFallback />}
          {sentTo ? (
            <Button onClick={dismiss}>Get started</Button>
          ) : (
            <Button variant="ghost" size="sm" onClick={dismiss}>
              Skip, I'll only use BeatStars for now
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function StepNumber({ n, done, current }: { n: number; done?: boolean; current?: boolean }) {
  return (
    <span
      className={cn(
        "flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
        done
          ? "bg-emerald-950 text-emerald-300"
          : current
            ? "bg-lilac text-on-lilac"
            : "bg-sunken text-zinc-500 shadow-pressed",
      )}
    >
      {done ? <Check className="h-3 w-3" strokeWidth={3} /> : n}
    </span>
  );
}
