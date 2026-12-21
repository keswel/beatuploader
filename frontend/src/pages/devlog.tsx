import { LegalLayout } from "@/pages/legal/layout";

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
    version: "1.2.0",
    date: "2026-12-20",
    added: [
      "A Beatuploader bubble in FL Studio's bottom-right corner. Hover to see the open project, click to add cover art, BPM and key, then press Render & upload: a banner shows FL Studio's export, and the finished files go to the platforms you picked.",
      "Settings → FL Studio turns the bubble on or off (also in the tray menu), and can start Beatuploader with Windows so the bubble is there when you open FL Studio.",
    ],
    fixed: [
      "Render from FL Studio works with FL Studio 2026, which stopped with \"isn't laid out the way Beatuploader knows\". It also turns on FL Studio 2026's \"Include: Master\", which the master WAV needs.",
    ],
  },
  {
    version: "1.1.0",
    date: "2026-12-14",
    added: [
      "Your cover art shows on the Upload page as soon as you add it, and next to each beat in Library.",
      "Library shows all your beats with a Load more button, instead of stopping at 50. Overview counts all your uploads and beats.",
      "Library search finds beats by their tags as well as their titles.",
      "If Beatuploader's engine stops while the app is open, it says so and offers a Restart button.",
      "Installing an update while an upload or FL Studio render is running asks first. If the download fails, nothing stops.",
    ],
    changed: [
      "Rendering from FL Studio gets to the export sooner and no longer waits several seconds after FL Studio has finished. Options that are already on are no longer clicked off and on again.",
      "Titles, tags and the YouTube description are checked against what BeatStars and YouTube accept before you upload, instead of being cut afterwards. Tags BeatStars won't take are greyed out, with the reason on hover.",
      "When a page can't load, it says so with a Retry button instead of showing zero or \"No uploads yet\".",
      "Platform connect and disconnect problems show next to the button, saying what happened and what to do.",
      "Stored cover art is cleared 90 days after an upload finishes on every platform.",
    ],
    fixed: [
      "A YouTube upload interrupted right at the end, by a dropped connection or the app closing, could be posted twice when you retried. It now checks with YouTube first.",
      "If your saved draft couldn't be loaded, typing or starting an upload could overwrite or delete it. It's now left untouched until it loads.",
      "The draft could silently stop saving when a field was longer than allowed.",
      "Render from FL Studio works with any FL Studio theme and finds FL Studio installed in a custom folder. If something covers FL Studio's window or the render doesn't start, it stops and says why.",
      "A startup error could leave the loading screen spinning forever.",
      "Settings counted platforms that can't be connected yet.",
      "Library said \"No beats yet\" when a search just found nothing.",
    ],
  },
  {
    version: "1.0.0",
    date: "2026-12-10",
    added: [
      "A mistyped SMS code when connecting BeatStars can be typed again, up to three times, without waiting for a new code.",
      "The app keeps a log of its own startup and updates next to the upload log, so problems can be traced. Both stay on your PC.",
    ],
    changed: [
      "Uploads to the same account now take turns. Two at once could sign you out of BeatStars.",
      "When your YouTube sign-in expires, the upload says so and the Platforms page asks you to reconnect, instead of showing Google's error. While Google reviews the app, this happens about once a week.",
      "An upload that's still running can't be removed until it finishes.",
      "A value the app can't accept, like a BPM of 500, shows a message saying what's wrong. Errors from BeatStars and YouTube show a plain message instead of technical details.",
    ],
    fixed: [
      "Retrying a BeatStars upload could publish the beat a second time or leave an extra draft. A retry now finishes the draft from the first attempt.",
      "Pressing Retry twice, or in two places at once, could upload a beat twice.",
      "A finished upload could be marked as failed, and pressing Retry then posted it twice. This happened when saving its progress or your BeatStars sign-in hit a problem, or when Windows briefly held the temporary YouTube video.",
      "A YouTube upload that lost its connection right at the end failed even though YouTube had the video. It now checks with YouTube and finishes.",
      "A brief network drop while renewing your BeatStars sign-in asked you to reconnect, which costs an SMS code. Now only a sign-in BeatStars actually refuses does.",
      "A long upload could fail at the very end because the BeatStars sign-in ran out partway through.",
      "Entering a value the app couldn't accept turned the whole window white.",
      "The log file could contain temporary upload links. It no longer records them.",
    ],
  },
  {
    version: "0.2.3",
    date: "2026-12-09",
    fixed: [
      "An upload cut off by closing or updating the app stayed stuck as uploading and couldn't be retried. It now shows as failed with a Retry button, and Retry only re-runs the platforms that didn't finish.",
      "A YouTube description containing a brace, such as \"Prod by me :}\", made the upload fail after BeatStars had already published the beat.",
      "Closing the app during a BeatStars upload could sign you out of BeatStars, so reconnecting needed a new SMS code.",
      "Keys pressed while Render from FL Studio was naming the export could end up in the file path. The path is now filled in all at once.",
      "The buttons on the Platforms page weren't lined up at the bottom of each card.",
    ],
  },
  {
    version: "0.2.2",
    date: "2026-12-09",
    added: [
      "YouTube access can be requested from inside the app, from a welcome screen on first launch or from Request access on the YouTube toggle in the Send to bar. While Google reviews the app, only accounts on its tester list can connect YouTube.",
    ],
    changed: [
      "The YouTube description starts as your template, as text you can edit for each beat. Reset to template brings the template back, and an emptied description uploads with no description.",
    ],
    fixed: [
      "YouTube rejected uploads whose title, description or tags contained < or >, or went over its length limits, while BeatStars went through.",
    ],
  },
  {
    version: "0.2.1",
    date: "2026-12-06",
    fixed: [
      "A failed YouTube upload showed \"The process cannot access the file because it is being used by another process\" instead of the real error, and left the temporary video behind.",
    ],
  },
  {
    version: "0.2.0",
    date: "2026-12-05",
    added: [
      "The app has a light mode. It follows the Windows setting until you choose one with the button at the bottom of the sidebar.",
      "The Upload page keeps your draft. Files and details stay when you switch pages, close the app or restart, and restored files are marked as saved copies.",
      "BeatStars and YouTube can be connected straight from the Upload page.",
      "The app warns before you upload a beat whose title is already up, since uploading again makes a new listing and video.",
      "Render from FL Studio shows which project FL Studio has open.",
    ],
    changed: [
      "A new look: a softer design, a slim icon sidebar, and an Upload page laid out in three steps, with the platforms and the Upload button in a bar at the bottom.",
      "The Upload button is never greyed out. Pressed with something missing, it lists what's needed and marks those fields.",
      "Tags are entered as separate tags instead of one comma-separated line.",
      "Once every platform has an upload, the app deletes its stored copies of the audio, stems and video to free up disk space. The cover art is kept.",
    ],
    fixed: [
      "Retrying an upload uploaded it again to platforms where it had already worked, publishing the beat twice. Retry now only re-runs the platforms that failed.",
      "Retrying an upload added the beat to the Library a second time.",
      "The early-development notice came back every time the app started.",
    ],
  },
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
      "The Upload page has Render from FL Studio. It renders the MP3, WAV and stems of a beat and adds them to the upload. If FL Studio is open, the open project is rendered; otherwise the app opens a chosen project.",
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
      "You can set a display name in Settings, under Profile. Connecting BeatStars fills it in from the BeatStars username.",
      "A notice says the app is in early development and gives an address for reporting problems.",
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
      "Each platform shows its own upload status: the current step, or the error if it fails.",
      "Connecting YouTube during the beta shows guidance and a one-click request to join the tester list.",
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
    changed: ["The app has a new icon."],
  },
  {
    version: "0.1.0",
    date: "2026-10-02",
    added: [
      "First release as a Windows desktop app. Uploads, files and platform sessions stay on your PC. Nothing is stored on our servers.",
      "The app has a tray icon and updates itself.",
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
      "You can connect YouTube and upload to it, with upload progress.",
      "You can connect BeatStars and upload to it without a browser, including SMS verification.",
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
