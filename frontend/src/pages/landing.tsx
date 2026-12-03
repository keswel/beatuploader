import { useId, useState, type FormEvent } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Collage, SiteFonts, SiteFooter, SiteHeader } from "@/components/site-chrome";
import { api } from "@/lib/api";
import { DONATE_URL, DOWNLOAD_URL } from "@/lib/target";

// Public page for beatuploader.app: what it does, a demo, and the download.
// Cut-paper collage over generated skies; styles live in landing.css.

const STEPS = [
  { title: "Add your files", body: "The tagged MP3, plus the WAV, stems and cover art if you have them." },
  { title: "Check the details", body: "Licenses are picked from the files you added. Set a price if you want one." },
  { title: "Upload", body: "It publishes to BeatStars and posts to YouTube at the same time." },
];

/**
 * During the beta, YouTube only works for Google accounts we add to the app's
 * tester list by hand, so the download asks for that email. The download
 * itself never waits on it.
 */
type AccessRequest = { email: string; status: "saving" | "saved" | "failed" } | null;

export function LandingPage() {
  const [dialog, setDialog] = useState<{ open: boolean; access: AccessRequest }>({
    open: false,
    access: null,
  });
  const started = (access: AccessRequest) => setDialog({ open: true, access });

  return (
    <div className="landing">
      <SiteFonts />
      <SiteHeader>
        <a href="#demo">See it</a>
        <a href="#how">How it works</a>
        <a href="#download">Download</a>
      </SiteHeader>

      <main>
        <Collage preset="hero" className="hero">
          <div className="wrap">
            <div className="paper intro" id="download">
              <p>
                Beatuploader is a free Windows app for producers. Add a beat's
                files once and it uploads to BeatStars and YouTube at the same
                time.
              </p>
              <DownloadForm onStarted={started} onAccessUpdate={(access) =>
                setDialog((d) => ({ ...d, access }))
              } />
            </div>

            <div className="fine w98" role="note" aria-label="About your data">
              <div className="w98-title">
                <span>Your data</span>
                <span className="w98-btns" aria-hidden>
                  <span className="w98-bevel">?</span>
                  <span className="w98-bevel">✕</span>
                </span>
              </div>
              <div className="w98-body">
                <span className="w98-icon" aria-hidden>i</span>
                <div>
                  <p>Everything runs on your own computer. There's no account to make.</p>
                  <p>
                    Your BeatStars and YouTube logins are kept in Windows
                    Credential Manager and are never sent to us.
                  </p>
                </div>
              </div>
              <div className="w98-actions" aria-hidden>
                <span className="w98-btn w98-bevel w98-default">OK</span>
              </div>
            </div>

            <h1>
              <span className="row"><span className="strip">Upload once.</span></span>
              <span className="row"><span className="strip">Post everywhere.</span></span>
            </h1>
          </div>
        </Collage>

        <Collage preset="pale" className="app-sec" id="demo">
          <div className="wrap">
            <div className="paper app-note">
              <h2>This is the whole app</h2>
              <p>
                Drop in the files, fill in the details, press upload. Each
                platform shows what it's doing until it's live.
              </p>
            </div>
            <DemoVideo />
          </div>
        </Collage>

        <Collage preset="haze" className="how" id="how">
          <div className="wrap">
            <h2><span className="strip">How it works</span></h2>
            <ol className="steps">
              {STEPS.map((s, i) => (
                <li key={s.title} className="paper">
                  <span className="step-n" aria-hidden>{i + 1}</span>
                  <b>{s.title}</b>
                  <span>{s.body}</span>
                </li>
              ))}
            </ol>
            <p className="how-cta">
              <a className="btn" href="#download">
                <DownloadIcon />
                Download for Windows
              </a>
            </p>
          </div>
        </Collage>
      </main>

      <SiteFooter />

      <DownloadStartedDialog
        open={dialog.open}
        access={dialog.access}
        onOpenChange={(open) => setDialog((d) => ({ ...d, open }))}
      />
    </div>
  );
}

function DownloadIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="square" aria-hidden>
      <path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16.5h12" />
    </svg>
  );
}

function DownloadForm({
  onStarted,
  onAccessUpdate,
}: {
  onStarted: (access: AccessRequest) => void;
  onAccessUpdate: (access: AccessRequest) => void;
}) {
  const inputId = useId();
  const noteId = useId();
  const [email, setEmail] = useState("");

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const address = email.trim();
    // Start the download first; saving the email can be slow (the hosted API
    // sleeps when idle) and must never hold it up.
    window.location.href = DOWNLOAD_URL;
    onStarted({ email: address, status: "saving" });
    api.waitlist
      .join(address)
      .then(() => onAccessUpdate({ email: address, status: "saved" }))
      .catch(() => onAccessUpdate({ email: address, status: "failed" }));
  };

  return (
    <div className="dl-form">
      <form className="early-form" onSubmit={onSubmit}>
        <label htmlFor={inputId} className="sr-only">
          The Google account you use for YouTube
        </label>
        <input
          id={inputId}
          type="email"
          required
          maxLength={254}
          autoComplete="email"
          placeholder="you@gmail.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          aria-describedby={noteId}
        />
        <button className="btn" type="submit">
          <DownloadIcon />
          Download for Windows
        </button>
      </form>
      <p id={noteId} className="dl-note">
        <b>Free beta, for Windows 10 and 11.</b> BeatStars works right away.
        YouTube access is added by hand while we're in beta, so enter the
        Google account you use for YouTube. We'll email you within a day or
        two once you're in.{" "}
        <a href={DOWNLOAD_URL} onClick={() => onStarted(null)}>
          Only using BeatStars? Download without an email
        </a>
        .
      </p>
    </div>
  );
}

/** The recorded walkthrough of the desktop app (public/demo.mp4). */
function DemoVideo() {
  const reduceMotion =
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <div className="window">
      <div className="titlebar">
        <span>Beatuploader</span>
        <span className="wc" aria-hidden><span>–</span><span>▢</span><span>✕</span></span>
      </div>
      <video
        src="/demo.mp4"
        poster="/demo-poster.jpg"
        width={1280}
        height={760}
        muted
        loop
        playsInline
        autoPlay={!reduceMotion}
        controls={reduceMotion}
        preload="metadata"
        aria-label="Demo: adding a beat's files, filling in the details, and uploading to BeatStars and YouTube at once"
      />
    </div>
  );
}

/** Shown when a download starts: install help, YouTube access status, one quiet donation ask. */
function DownloadStartedDialog({
  open,
  access,
  onOpenChange,
}: {
  open: boolean;
  access: AccessRequest;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="dl-overlay" />
        <Dialog.Content className="dl-dialog w98">
          <div className="w98-title">
            <Dialog.Title asChild>
              <span>Download started</span>
            </Dialog.Title>
            <span className="w98-btns">
              <Dialog.Close className="w98-bevel" aria-label="Close">✕</Dialog.Close>
            </span>
          </div>
          <div className="w98-body">
            <span className="w98-icon" aria-hidden>i</span>
            <Dialog.Description asChild>
              <div>
                <p>
                  Beatuploader-setup.exe is downloading. Open it when it's done
                  to install. If it didn't start,{" "}
                  <a className="w98-link" href={DOWNLOAD_URL}>download it again</a>.
                </p>
                <p>
                  If Windows says "Windows protected your PC", click More info,
                  then Run anyway.
                </p>
                {access && <AccessStatus access={access} />}
                {DONATE_URL && (
                  <p>
                    Beatuploader is free and has no ads. If it saves you time,
                    a small donation helps keep it going.
                  </p>
                )}
              </div>
            </Dialog.Description>
          </div>
          <div className="w98-actions">
            {DONATE_URL && (
              <a
                className="w98-btn w98-bevel"
                href={DONATE_URL}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => onOpenChange(false)}
              >
                Donate
              </a>
            )}
            {/* Closing is the default action, so the ask never gets in the way. */}
            <Dialog.Close className="w98-btn w98-bevel w98-default">
              {DONATE_URL ? "Maybe later" : "OK"}
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function AccessStatus({ access }: { access: NonNullable<AccessRequest> }) {
  if (access.status === "failed") {
    return (
      <p role="alert">
        We couldn't save your email for YouTube access. Send the Google account
        you use for YouTube to{" "}
        <a className="w98-link" href="mailto:hello@beatuploader.app">hello@beatuploader.app</a>{" "}
        and we'll add you.
      </p>
    );
  }
  return (
    <p role="status">
      <b>YouTube access:</b>{" "}
      {access.status === "saving"
        ? "saving your email…"
        : `we'll add ${access.email} by hand and email you within a day or two. BeatStars works right away.`}
    </p>
  );
}
