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
  const [root, setRoot] = useState<HTMLDivElement | null>(null);

  return (
    <div className="landing" ref={setRoot}>
      <SiteFonts />
      <SiteHeader>
        <a href="#demo">See it</a>
        <a href="#how">How it works</a>
        <a href="#download">Download</a>
      </SiteHeader>

      <main>
        {/* The demo sits in the hero, beside the download, so it's the first thing seen. */}
        <Collage preset="hero" className="hero">
          <div className="wrap">
            <div className="hero-copy">
              <h1>
                <span className="row"><span className="strip">Upload once.</span></span>
                <span className="row"><span className="strip">Post everywhere.</span></span>
              </h1>
              <div className="paper intro" id="download">
                <p>
                  A free Windows app for producers. Add a beat's files once and
                  it uploads to BeatStars and YouTube at the same time.
                </p>
                <DownloadForm onStarted={started} onAccessUpdate={(access) =>
                  setDialog((d) => ({ ...d, access }))
                } />
              </div>
              <p className="trust">
                Runs on your PC. No account to make. Your logins never leave
                your computer.
              </p>
            </div>

            <figure className="demo" id="demo">
              <DemoVideo />
              <figcaption className="paper">
                <b>This is the whole app.</b> Drop in the files, fill in the
                details, press upload. Each platform shows what it's doing
                until it's live.
              </figcaption>
            </figure>
          </div>
        </Collage>

        <section className="how" id="how">
          <div className="wrap">
            <h2>How it works</h2>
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
        </section>
      </main>

      <SiteFooter />

      <DownloadStartedDialog
        open={dialog.open}
        access={dialog.access}
        onOpenChange={(open) => setDialog((d) => ({ ...d, open }))}
        container={root}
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
      .join(address, "download")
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
        <b>Free beta for Windows 10 and 11.</b> YouTube access is added by
        hand during the beta, so use the Google account you post with. We'll
        email you within a day or two. BeatStars works right away.{" "}
        <a href={DOWNLOAD_URL} onClick={() => onStarted(null)}>
          No YouTube? Download without an email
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
  container,
}: {
  open: boolean;
  access: AccessRequest;
  onOpenChange: (open: boolean) => void;
  container: HTMLElement | null;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {/* Portal inside .landing so the page's scoped styles and fonts apply. */}
      <Dialog.Portal container={container}>
        <Dialog.Overlay className="dl-overlay" />
        <Dialog.Content className="dl-dialog paper">
          <Dialog.Close className="dl-close" aria-label="Close">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
              <path d="M5 5l10 10M15 5 5 15" />
            </svg>
          </Dialog.Close>
          <Dialog.Title className="dl-title">Your download has started</Dialog.Title>
          <Dialog.Description className="dl-text">
            Open <b>Beatuploader-setup.exe</b> when it finishes to install. If
            it didn't start, <a href={DOWNLOAD_URL}>download it again</a>.
          </Dialog.Description>
          {/* The installer isn't code-signed yet, so SmartScreen always warns.
              Saying so up front keeps it from reading as malware. */}
          <div className="smartscreen">
            <b>Windows will show a warning. That's expected.</b>
            <p>
              Beatuploader is still in development and isn't code-signed yet,
              so Windows shows a blue "Windows protected your PC" screen.
              Click <em>More info</em>, then <em>Run anyway</em>. You only do
              this once. Updates install without it.
            </p>
          </div>
          {access && <AccessStatus access={access} />}
          {DONATE_URL && (
            <p className="dl-text dl-small">
              Beatuploader is free and has no ads. If it saves you time, a
              small donation helps keep it going.
            </p>
          )}
          <div className="dl-actions">
            {DONATE_URL && (
              <a
                className="dl-link"
                href={DONATE_URL}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => onOpenChange(false)}
              >
                Donate
              </a>
            )}
            {/* Closing is the default action, so the ask never gets in the way. */}
            <Dialog.Close className="btn">Got it</Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function AccessStatus({ access }: { access: NonNullable<AccessRequest> }) {
  if (access.status === "failed") {
    return (
      <p role="alert" className="dl-text dl-small">
        We couldn't save your email for YouTube access. Send the Google account
        you use for YouTube to{" "}
        <a href="mailto:hello@beatuploader.app">hello@beatuploader.app</a>{" "}
        and we'll add you.
      </p>
    );
  }
  return (
    <p role="status" className="dl-text dl-small">
      <b>YouTube access:</b>{" "}
      {access.status === "saving"
        ? "saving your email…"
        : `we'll add ${access.email} by hand and email you within a day or two. BeatStars works right away.`}
    </p>
  );
}
