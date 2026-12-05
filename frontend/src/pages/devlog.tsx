import { LegalLayout } from "./legal/layout";

interface Entry {
  version: string;
  date: string;
  added?: string[];
  changed?: string[];
  fixed?: string[];
}

// Newest first. One entry per desktop release; only features, reworks and fixes.
const ENTRIES: Entry[] = [
  {
    version: "0.1.5",
    date: "2026-12-04",
    fixed: [
      "YouTube uploads failed when no video was attached, because YouTube only accepts video. The app now makes the video from the cover art and the WAV.",
    ],
  },
  {
    version: "0.1.4",
    date: "2026-12-04",
    added: [
      "Render from FL Studio on the Upload page. It renders the MP3, WAV and stems of a beat and adds them to the upload. If FL Studio is open, the open project is rendered; otherwise the app opens a chosen project.",
      "Rendered files are named after the beat, BPM and key, for example \"tascam [129bpm, E min]\". The stems and a copy of the WAV are zipped together.",
    ],
    changed: [
      "The app uses the lilac from the logo as an accent for focus, progress and the current page.",
    ],
    fixed: [
      "The YouTube description was also published as the BeatStars track description.",
      "Uploaded files reached BeatStars renamed, with a number and file type prefix and without brackets or commas. They now keep their original names.",
    ],
  },
  {
    version: "0.1.3",
    date: "2026-12-03",
    added: [
      "A display name, editable under Settings → Profile. Connecting BeatStars fills it in from the BeatStars username.",
      "A notice stating that the app is in early development, with a contact address for reporting issues.",
    ],
    changed: [
      "The Upload page was reworked to fit on one screen and is now the page the app opens on. Earlier uploads, with retry and remove, are listed under Overview.",
      "The price field was removed from the Upload page. BeatStars listings use the license prices set in the BeatStars account.",
    ],
    fixed: [
      "The Upload page extended past the window when no tags were entered.",
      "Changes saved in Settings did not appear until the app was restarted.",
      "The license hints listed stems as a requirement for Premium Plus and Unlimited, which only require a WAV.",
    ],
  },
  {
    version: "0.1.2",
    date: "2026-12-02",
    added: [
      "Per-platform upload status, showing the current step for each platform and the error for any platform that fails.",
      "Guidance when connecting YouTube during the beta, with a one-click request to be added to the tester list.",
    ],
    changed: [
      "Upload progress follows the bytes sent and covers all platforms, so the bar no longer restarts for each one.",
      "Controls for features that are not yet available are hidden.",
    ],
    fixed: [
      "BeatStars uploads stalled while waiting for processing and left an empty draft. Files are now sent through BeatStars' current upload method.",
    ],
  },
  {
    version: "0.1.1",
    date: "2026-10-05",
    changed: ["New application icon."],
  },
  {
    version: "0.1.0",
    date: "2026-10-02",
    added: [
      "First release as a Windows desktop app. Uploads, files and platform sessions stay on the user's computer; nothing is stored on our servers.",
      "Tray icon and automatic updates.",
    ],
    changed: [
      "The BeatStars password is no longer stored. Only the session is kept, and the app asks to reconnect when it expires.",
    ],
    fixed: [
      "BeatStars publishing failed when files were attached before BeatStars had finished processing them.",
      "BeatStars publishing failed when no genre was given. The account's default genres are now used.",
      "Releases were scheduled in the future when the computer's clock ran fast.",
    ],
  },
  {
    version: "Early development",
    date: "2026-05",
    added: [
      "YouTube connection and upload, with upload progress.",
      "BeatStars connection and upload without a browser, including SMS verification.",
    ],
  },
];

const SECTIONS = [
  ["added", "Added"],
  ["changed", "Changed"],
  ["fixed", "Fixed"],
] as const;

export function DevlogPage() {
  return (
    <LegalLayout title="Devlog" updated={ENTRIES[0].date}>
      {ENTRIES.map((entry) => (
        <section key={entry.version} className="devlog-entry">
          <h2>
            {entry.version}
            <time dateTime={entry.date}>{entry.date}</time>
          </h2>
          {SECTIONS.map(([key, label]) => {
            const items = entry[key];
            if (!items?.length) return null;
            return (
              <div key={key}>
                <h3>{label}</h3>
                <ul>
                  {items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            );
          })}
        </section>
      ))}
    </LegalLayout>
  );
}
