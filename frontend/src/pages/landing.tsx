import { useEffect, useId, useState, type FormEvent, type MouseEvent } from "react";
import { Link } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import Snowfall from "react-snowfall";
import { Collage, SiteFooter, SiteHeader } from "@/components/site-chrome";
import { EarlyReleaseSignup } from "@/components/early-release-signup";
import { ApiError, api } from "@/lib/api";
import { DONATE_URL, DOWNLOAD_URL } from "@/lib/target";

// Public page for beatuploader.app: a download funnel. Download opens a dialog
// that asks for the YouTube-access email first, with a Skip that downloads at
// once, so the email is never required. Cut-paper collage over generated
// skies; styles live in landing.css.

const BY_HAND = [
  "Export the MP3, WAV and stems from FL Studio, then rename and zip them",
  "Open BeatStars, fill in the title, tags, BPM, key and genre",
  "Upload the MP3, the WAV and the stems, one by one",
  "Turn on the right licenses for the files you have",
  "Make a video from the cover art for YouTube",
  "Upload it, and type the title and tags again",
  "Paste the BeatStars link into the description",
];

const WITH_APP = [
  "Drop the files in, or let it export them from FL Studio",
  "Type the title, BPM and key once",
  "Press Upload",
];

const FEATURES = [
  { title: "Stems from FL Studio in one click", body: "It renders the project you have open into the MP3, the WAV and a stem for each mixer track. The files are named with the BPM and key, and the stems are zipped for BeatStars. Your project is never saved over." },
  { title: "BeatStars and YouTube at once", body: "One upload publishes the beat on BeatStars and posts it to your channel." },
  { title: "Licenses from your files", body: "Add a WAV and stems and the matching license tiers turn on, at your own BeatStars prices." },
  { title: "A YouTube video, made for you", body: "No video? It makes one from your cover art and the WAV." },
  { title: "Your description, written once", body: "Set up a YouTube description template and each video gets its title, BPM, key and BeatStars link filled in." },
  { title: "See every upload through", body: "Each platform shows what it's doing until it's live. If one stops partway, Retry finishes it and never posts the beat twice." },
];

const FAQ = [
  {
    q: "Why does Windows warn me when I install it?",
    a: (
      <>
        Beatuploader isn't code-signed yet, so Windows shows a blue "Windows
        protected your PC" screen, as it does for any new app like it. Click{" "}
        <b>More info</b>, then <b>Run anyway</b>. You only do this once;
        updates install without it.
      </>
    ),
  },
  {
    q: "Is it really free?",
    a: (
      <>
        Yes. Uploading to BeatStars and YouTube is free and always will be, with
        no ads. Optional extras for a small fee may come later.
      </>
    ),
  },
  {
    q: "Does YouTube work right away?",
    a: (
      <>
        BeatStars works as soon as you sign in. Google is still reviewing
        Beatuploader, so for now only accounts we add can connect to YouTube.
        After you download, tell us the Google account you post with and we'll
        add it within a day or two. Videos go up as private for now; you
        publish them in YouTube Studio.
      </>
    ),
  },
  {
    q: "Do I need FL Studio?",
    a: (
      <>
        No. If you make beats in FL Studio, Beatuploader can render them for
        you. From any other DAW, export the MP3, WAV and stems as usual and drop
        them in.
      </>
    ),
  },
  {
    q: "Is there a Mac version?",
    a: <>Not yet. Beatuploader runs on Windows 10 and 11.</>,
  },
];

export function LandingPage() {
  const [phase, setPhase] = useState<DialogPhase>("closed");
  const [accessSent, setAccessSent] = useState(false);
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const onDownload = (e: MouseEvent<HTMLAnchorElement>) => {
    // A modified click (new tab, save link) is the link doing its job, and
    // someone who already left their account isn't asked twice.
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || accessSent) {
      notifyDownload();
      setPhase("started");
      return;
    }
    e.preventDefault();
    setPhase("ask");
  };

  return (
    <div className="landing" ref={setRoot}>
      <SiteHeader>
        <a href="#features">What it does</a>
        <a href="#privacy">Privacy</a>
        <a href="#faq">FAQ</a>
        <a href="#download" className="nav-cta">Download free</a>
      </SiteHeader>

      <main>
        <Collage preset="hero" className="hero">
          <HolidaySnow />
          <div className="wrap">
            <div className="hero-copy">
              <Link to="/devlog" className="paper release-note">
                <span className="release-dot" aria-hidden />
                <span>
                  <b>1.0 is out now!</b> Thanks to everyone who tested the beta.
                  Retrying an upload no longer posts a beat twice.{" "}
                  <span className="release-more">See what's new →</span>
                </span>
              </Link>
              <h1>
                <span className="row"><span className="strip">Upload once.</span></span>
                <span className="row"><span className="strip">Post everywhere.</span></span>
              </h1>
              <div className="paper intro" id="download">
                <p>
                  Free for Windows. Beatuploader exports the MP3, WAV and stems of
                  your beat from FL Studio and posts it to BeatStars and YouTube
                  in one go.
                </p>
                <DownloadButton onClick={onDownload} />
                <ul className="chips">
                  <li><MonitorIcon />Runs on your PC</li>
                  <li><LockIcon />Logins stay on your PC</li>
                  <li><UserOffIcon />No account to make</li>
                </ul>
              </div>
            </div>

            <figure className="demo" id="demo">
              <DemoVideo />
              <figcaption className="paper">
                <b>Watch an upload.</b> Drop in the files, fill in the
                details, press Upload. Each platform shows what it's doing
                until it's live.
              </figcaption>
            </figure>
          </div>
        </Collage>

        <section className="twice">
          <div className="wrap">
            <h2>Stop uploading every beat twice.</h2>
            <div className="compare">
              <div className="paper before">
                <span className="label">Today, by hand</span>
                <ol>{BY_HAND.map((s) => <li key={s}>{s}</li>)}</ol>
              </div>
              <div className="paper after">
                <span className="label">With Beatuploader</span>
                <ol>{WITH_APP.map((s) => <li key={s}>{s}</li>)}</ol>
                <p>
                  It takes under a minute from finished beat to Upload.
                  Beatuploader turns on the licenses and makes the YouTube
                  video. Your description template can add the BeatStars link.
                </p>
              </div>
            </div>
          </div>
        </section>

        <Collage preset="pale" className="features" id="features">
          <HolidaySnow />
          <div className="wrap">
            <div className="companion">
              <div className="companion-copy">
                <h2><span className="strip">Your companion in FL&nbsp;Studio.</span></h2>
                <p className="companion-note">
                  <b>Supporter only.</b> The companion isn't in the free
                  download yet.
                </p>
                <div className="paper">
                  <p>
                    <b>Look in the bottom-right corner of FL Studio.</b> With
                    Beatuploader running, hover over its bubble to see the open
                    project. Click it to add your cover art, BPM and key.
                  </p>
                  <img src="/companion-hover.png" width="174" height="56" loading="lazy"
                    alt="The companion bubble shows OSAKA and the Upload action" />
                  <p>
                    <b>Press Render &amp; upload.</b> The banner shows when FL Studio
                    is exporting your beat. Beatuploader sends the finished files
                    to the platforms you picked.
                  </p>
                  <img src="/companion-banner.png" width="366" height="56" loading="lazy"
                    alt="Export progress for OSAKA in FL Studio" />
                </div>
              </div>
              <div className="companion-shots">
                <figure className="paper">
                  <img src="/companion-fl-panel.webp" width="1600" height="955" loading="lazy"
                    alt="FL Studio with the Beatuploader panel open in its bottom-right corner, title, BPM, key and tags filled in, and YouTube and BeatStars ticked" />
                  <figcaption>
                    <b>It opens inside FL Studio.</b> The panel sits over your
                    project, so you never switch windows.
                  </figcaption>
                </figure>
                <figure className="paper">
                  <img src="/companion-fl-export.webp" width="1600" height="955" loading="lazy"
                    alt="FL Studio's own export window with a Beatuploader banner above it reading Exporting demo2.flp" />
                  <figcaption>
                    <b>It exports through FL's own window.</b> Beatuploader sets
                    up the MP3, WAV and stems, and starts the export.
                  </figcaption>
                </figure>
              </div>
            </div>
            <h2><span className="strip">What it does for you</span></h2>
            <ul className="feature-grid paper">
              {FEATURES.map((f) => (
                <li key={f.title}>
                  <b>{f.title}</b>
                  <span>{f.body}</span>
                </li>
              ))}
            </ul>
          </div>
        </Collage>

        <section className="privacy" id="privacy">
          <div className="wrap">
            <div className="privacy-copy">
              <h2>Your accounts stay yours.</h2>
              <p>
                Beatuploader runs on your PC. There's no Beatuploader account
                and no server in between. The app talks to BeatStars and
                YouTube directly from your PC.
              </p>
              <Link className="ghost" to="/devlog">See what's new in the devlog</Link>
            </div>
            <ul className="privacy-points">
              <li>
                <b>Your password is never stored</b>
                <span>
                  You sign in once. Beatuploader keeps only an encrypted session
                  on your PC, locked with a key in the Windows credential vault.
                </span>
              </li>
              <li>
                <b>Nothing is sent to us</b>
                <span>
                  The app has no analytics, tracking or crash reports. Your beats
                  go from your PC to the platforms you pick.
                </span>
              </li>
              <li>
                <b>Free, without ads</b>
                <span>
                  Uploading to BeatStars and YouTube is free and always will be.{" "}
                  <Link to="/privacy">Read the privacy policy</Link>.
                </span>
              </li>
            </ul>
          </div>
        </section>

        <section className="faq" id="faq">
          <div className="wrap">
            <h2>Questions</h2>
            <div className="faq-list">
              {FAQ.map((f, i) => (
                <details key={f.q} open={i === 0}>
                  <summary>
                    {f.q}
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                      <path d="M12 5v14M5 12h14" />
                    </svg>
                  </summary>
                  <p>{f.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        <Collage preset="deep" className="closing">
          <HolidaySnow />
          <div className="wrap">
            <div className="paper final-cta">
              <h2>Upload your next beat in one go.</h2>
              <DownloadButton onClick={onDownload} />
            </div>
            <EarlyReleaseSignup title="Not on your PC?" showWhyLink />
          </div>
        </Collage>
      </main>

      <SiteFooter />

      <DownloadDialog
        phase={phase}
        onPhase={setPhase}
        onAccessSent={() => setAccessSent(true)}
        container={root}
      />
    </div>
  );
}

/** Snow in a sky section (place it first inside a <Collage>), from 1 December
 * to 6 January, so it switches itself off after the holidays. Decided in the
 * browser, not baked in at prerender, and skipped when the visitor prefers
 * reduced motion. */
function HolidaySnow() {
  const [flakes, setFlakes] = useState(0);
  useEffect(() => {
    const now = new Date();
    const season = now.getMonth() === 11 || (now.getMonth() === 0 && now.getDate() <= 6);
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (season && !calm) setFlakes(window.innerWidth < 640 ? 30 : 70);
  }, []);
  if (!flakes) return null;
  return (
    <Snowfall
      snowflakeCount={flakes}
      color="#ffffff"
      radius={[1, 3.5]}
      speed={[0.5, 1.6]}
      wind={[-0.4, 1]}
      opacity={[0.55, 1]}
      // Clipped to the section (.collage hides overflow and isolates), over its
      // sky canvas (also -1, but earlier) and behind the cards and text.
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", zIndex: -1 }}
    />
  );
}

/** The download itself: a real link to the installer (it works without
 * JavaScript and for "save link"), plus what to expect. */
function DownloadButton({ onClick }: { onClick: (e: MouseEvent<HTMLAnchorElement>) => void }) {
  return (
    <div className="dl">
      <a className="btn" href={DOWNLOAD_URL} onClick={onClick} onAuxClick={onAuxDownload}>
        <DownloadIcon />
        Download for Windows
      </a>
      <span className="meta">Free · Windows 10 and 11 · Updates itself</span>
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

const chipIcon = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2.25,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
} as const;

function MonitorIcon() {
  return (
    <svg {...chipIcon}><rect x="3" y="4" width="18" height="12" rx="1" /><path d="M8 20h8M12 16v4" /></svg>
  );
}

function LockIcon() {
  return (
    <svg {...chipIcon}><rect x="4" y="11" width="16" height="10" rx="1" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
  );
}

function UserOffIcon() {
  return (
    <svg {...chipIcon}><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 12.5-6.6M3 3l18 18" /></svg>
  );
}

/**
 * The walkthrough of the desktop app, rendered at 2x from the real UI by
 * tools/demo (see its README). AV1 where the browser has it, H.264 otherwise.
 */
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
        poster="/demo-poster.jpg"
        width={1920}
        height={1080}
        muted
        loop
        playsInline
        autoPlay={!reduceMotion}
        controls={reduceMotion}
        preload="auto"
        aria-label="Demo: rendering a beat from FL Studio, pressing Upload, and watching BeatStars and YouTube both finish"
      >
        <source src="/demo.webm" type='video/webm; codecs="av01.0.08M.08"' />
        <source src="/demo.mp4" type="video/mp4" />
      </video>
    </div>
  );
}

type DialogPhase = "closed" | "ask" | "started";

// Never wait for the notification or interrupt a download if the API is down.
function notifyDownload() {
  void api.downloadClick().catch(() => {});
}

function onAuxDownload(e: MouseEvent<HTMLAnchorElement>) {
  if (e.button === 1) notifyDownload();
}

/** Starts the download the way the Download link itself would. */
function startDownload() {
  const link = document.createElement("a");
  link.href = DOWNLOAD_URL;
  document.body.append(link);
  notifyDownload();
  link.click();
  link.remove();
}

/**
 * "ask": before the download, the YouTube-access request with a Skip that
 * downloads at once, so the email is never required. "started": install
 * steps (naming the SmartScreen warning before it appears), the request again
 * for anyone who skipped, and one quiet donation ask. The form keeps its place
 * in the tree across both, so what was typed or sent carries over.
 */
function DownloadDialog({
  phase,
  onPhase,
  onAccessSent,
  container,
}: {
  phase: DialogPhase;
  onPhase: (phase: DialogPhase) => void;
  onAccessSent: () => void;
  container: HTMLElement | null;
}) {
  const asking = phase === "ask";
  const close = () => onPhase("closed");
  const settled = (saved: boolean) => {
    if (saved) onAccessSent();
    if (asking) {
      startDownload();
      onPhase("started");
    }
  };
  return (
    <Dialog.Root open={phase !== "closed"} onOpenChange={(open) => !open && close()}>
      {/* Portal inside .landing so the page's scoped styles and fonts apply. */}
      <Dialog.Portal container={container}>
        <Dialog.Overlay className="dl-overlay" />
        <Dialog.Content className="dl-dialog paper">
          <Dialog.Close className="dl-close" aria-label="Close">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
              <path d="M5 5l10 10M15 5 5 15" />
            </svg>
          </Dialog.Close>
          <Dialog.Title className="dl-title">
            {asking ? "Download Beatuploader" : "Your download has started"}
          </Dialog.Title>
          <Dialog.Description className="dl-text">
            {asking ? (
              "Free for Windows 10 and 11. BeatStars works as soon as you sign in."
            ) : (
              <>Didn't start? <a href={DOWNLOAD_URL} onClick={notifyDownload} onAuxClick={onAuxDownload}>Download it again</a>.</>
            )}
          </Dialog.Description>
          {/* The installer isn't code-signed yet, so SmartScreen always warns.
              Saying so up front keeps it from reading as malware. */}
          {!asking && <ol className="install-steps">
            <li><span className="n" aria-hidden>1</span><span>Open <b>Beatuploader-setup.exe</b> when it finishes.</span></li>
            <li>
              <span className="n" aria-hidden>2</span>
              <span>
                Windows says it "protected your PC". That's expected for a new
                app that isn't code-signed yet. Click <span className="key">More info</span>{" "}
                then <span className="key">Run anyway</span>. Only this once.
              </span>
            </li>
            <li><span className="n" aria-hidden>3</span><span>Sign in to BeatStars in the app, and you can upload your first beat.</span></li>
          </ol>}
          <YouTubeAccessForm
            submitLabel={asking ? "Add my account and download" : "Add my account"}
            onSettled={settled}
          />
          {asking ? (
            <div className="dl-actions">
              {/* The way past the ask is as plain as the ask: the download, at once. */}
              <a
                className="btn btn-quiet"
                href={DOWNLOAD_URL}
                onClick={() => {
                  notifyDownload();
                  onPhase("started");
                }}
                onAuxClick={onAuxDownload}
              >
                Skip, just download
              </a>
            </div>
          ) : (
            <div className="dl-actions">
              {DONATE_URL && (
                <span className="dl-text dl-small">
                  Free and ad-free.{" "}
                  <a href={DONATE_URL} target="_blank" rel="noopener noreferrer" onClick={close}>
                    Donate
                  </a>{" "}
                  if it saves you time.
                </span>
              )}
              {/* Closing is the default action, so the asks never get in the way. */}
              <Dialog.Close className="btn btn-quiet">Got it</Dialog.Close>
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/**
 * Until Google approves the app, YouTube only works for Google accounts added to its
 * tester list by hand, so the download dialog asks for that account. The
 * backend emails the producer (and the owner) about it. `onSettled` runs once
 * the request is done either way (saved or not), except for a mistyped
 * address, which the producer can fix or skip.
 */
function YouTubeAccessForm({
  submitLabel,
  onSettled,
}: {
  submitLabel: string;
  onSettled: (saved: boolean) => void;
}) {
  const inputId = useId();
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [error, setError] = useState("");

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setState("sending");
    try {
      await api.waitlist.join(email.trim(), "download");
      setState("done");
      onSettled(true);
    } catch (err) {
      const mistyped = err instanceof ApiError && err.status === 422;
      setError(
        mistyped
          ? "That doesn't look like an email address."
          : "Couldn't save it. Email the Google account you use for YouTube to hello@beatuploader.app and we'll add you.",
      );
      setState("error");
      if (!mistyped) onSettled(false);
    }
  };

  if (state === "done") {
    return (
      <div className="yt-access" role="status">
        <b>You're on the list.</b>
        <p>We'll add {email.trim()} and email you when YouTube is on, usually within a day or two. BeatStars works right away.</p>
      </div>
    );
  }

  return (
    <form className="yt-access" onSubmit={onSubmit}>
      <b>Want YouTube uploads too?</b>
      <p>
        Google is still reviewing Beatuploader, so we add YouTube accounts by
        hand for now. Tell us the Google account you post with and we'll email
        you when it's on.
      </p>
      <label htmlFor={inputId}>Google account</label>
      <div className="early-form">
        <input
          id={inputId}
          type="email"
          required
          maxLength={254}
          autoComplete="email"
          placeholder="you@gmail.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          aria-invalid={state === "error" || undefined}
        />
        <button className="btn" type="submit" disabled={state === "sending"}>
          {state === "sending" ? "Saving…" : submitLabel}
        </button>
      </div>
      {state === "error" && <p role="alert" className="yt-error">{error}</p>}
    </form>
  );
}
