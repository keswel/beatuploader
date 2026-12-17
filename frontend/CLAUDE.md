# Frontend: rules

React 19 + Vite + Tailwind v4, two builds from one tree: the website
(`npm run build` → `dist/`) and the desktop app UI (`npm run build:desktop` →
`dist-desktop/`). **Both type-check; run both**, and `npx eslint .` and
`npm test`, after any change. How the pages work, for people:
`ARCHITECTURE.md`, "The app" and "The website".

The rules a program can check are enforced, not just written here:
`eslint.config.js` (imports, `fetch`, native dialogs, storage, the platforms
list, links to `/`, theme colours), `src/repo-rules.test.ts` (feature flags,
nav entries, sitemap, devlog), and `backend/tests/test_codebase_rules.py`
(limits mirrored, the draft never stricter than the form). Their failures say
what to do.

## Code

- Import from `src/` with the `@/` alias (`@/lib/api`), never a relative path.
- `lib/api.ts` is the only module that talks to the backend. Keep
  `lib/types.ts` in sync with the Pydantic schemas by hand (a backend test
  fails on a field the schema doesn't have).
- Tests sit next to the code (`companion.desktop.test.tsx` runs with
  `IS_DESKTOP` true, `*.test.tsx` false) and mock `@/lib/api`, never the
  network, so they never need a backend (`lib/api.test.tsx`, which tests that
  module, stubs `fetch`).
- TanStack Query for server data; `qc.invalidateQueries(...)` after
  mutations. **Every data view needs loading, empty and error states.** Never
  show a failed load as empty data (no zeros, no "Fully connected"): show
  `<LoadError>` (`components/load-error.tsx`, with Retry), and only when
  there's no data, since a failed background refresh keeps the last data.
- Show a failed action where it happened (next to its button, or in the
  Upload bar's popover), never with `alert()` and never silently.
- Use `useAuth()` for the user; don't pass it through props. Use
  `<AuthedImage>` for images behind auth.
- **One version of each piece of UI.** Reuse what the app has (a field, a
  toggle, a rule like the BPM range) instead of writing a second copy for
  another screen such as the FL companion. When it lives inside one page,
  move it into a shared component (`components/upload-fields.tsx`,
  `components/reset-to-template.tsx`) without changing how that page looks
  or behaves.
- Import animation from `motion/react` (not framer-motion). Keep the
  sidebar's `layoutId="sidebar-pill"`.

## Two builds

- Gate target-specific code on `IS_DESKTOP` (`lib/target.ts::IS_DESKTOP`). Website and
  desktop routes are separate trees in `App.tsx`. Website-only code must not
  reach the desktop build, and the reverse.
- Code that runs at import must not touch `document` or `window` on the
  website build (it's prerendered in Node).
- **No analytics in the desktop build.** The website may use Vercel Web
  Analytics only. If what we collect changes, update
  `pages/legal/privacy.tsx` and its `updated` date in the same change.

## Desktop app

- **Never keep anything that must survive a restart in `localStorage` or
  IndexedDB**: the app gets a new port, so empty storage, every launch. Use
  `/api/draft` or `/api/prefs`.
- Don't show controls that don't work yet: gate them on `SHOW_UNFINISHED`
  (`lib/target.ts`, `false` during the beta). When a feature works, delete its
  gate.
- Anything that lists, counts or offers platforms goes through
  `usePlatforms()` (`lib/platforms.ts`), which returns only the platforms this
  build can connect; it's the only way to the list.
- A feature a build may or may not have (e.g. for supporters) is a flag in
  `desktop/features.json`, read with `useFeature(name)` (`lib/features.ts`),
  off until loaded; e.g. Settings hides the companion's switches behind
  `useFeature("companion")`.
- Title, tags and description limits come from `lib/limits.ts`, a hand-kept
  mirror of `backend/app/schemas/limits.py`. Change both together.
- The home page is `/upload`. Link there (or `/dashboard` for Overview),
  never to `/`.
- A new top-level page needs a nav entry in `components/sidebar.tsx`.
- **The Upload draft can't be lost.** `lib/upload-draft.tsx` mirrors every
  change to `/api/draft`. Nothing may write the draft, `clear()` included,
  until the saved one has loaded (`canSave`); if it can't be loaded, nothing
  writes it that session. A failed load or save must say so.
- Upload is never disabled: pressed with something missing, it lists what's
  missing under "Before you upload" and marks the fields.
- The served UI (including the FL companion's `/companion` pages) gets **no
  Tauri IPC**. The companion talks to the shell only through the sidecar
  (`PUT /companion/window`).
- Re-render the website's demo video (`tools/demo`) when the Upload page
  changes visibly.

## App look

- Soft material, light and dark. Surfaces are raised (`bg-raised
  shadow-raised`: cards, buttons) or sunken (`bg-sunken shadow-pressed`:
  inputs, wells, toggle groups), with crisp 1–2px shadows. **No gradients,
  blur or glow.**
- Reuse `focus-ring`, `fieldClass` (`ui/input.tsx`), `ICON_STROKE`
  (`lib/utils.ts`) and `<BarPopover>` (`page-bar.tsx`).
- **One accent: the logo lilac** (`lilac`; `lilac-ink` for text), for focus,
  selection, progress, the active nav item and a screen's one primary button.
  Other colour only means state (done, working, error). No decorative colour.
- Light mode flips the `zinc`, `red`, `emerald` and `amber` scales and the
  theme tokens under `[data-theme="light"]` (`index.css`). Use only those;
  **never literal `white`/`black` or other scales**, which won't follow the
  theme. Check both themes.
- Keep the UI quiet: show warnings and limits only when they apply.

## Website

- The light cut-paper collage (`pages/landing.css` under `.landing`, chrome in
  `components/site-chrome.tsx`). Don't mix it with the app's styles.
- A new page goes in `WEBSITE_PAGES` in `App.tsx` (title and prerender list)
  and in `public/sitemap.xml`, or crawlers won't see it.
- Every release gets a `pages/devlog.tsx` entry (see the `release` skill).
- The Download button is a real link to the installer (it works without
  JavaScript and for "save link"). A click may ask for the YouTube-access
  email first, but the ask always has a Skip that downloads at once: the
  email is never required.
  The site doesn't link to the GitHub repo.

---

Keep this file current: when a change adds a rule here or makes one wrong,
edit it in the same change. One imperative bullet with its reason, in the
style above; change or delete the old line rather than adding another.
