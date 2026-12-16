# Beatuploader: agent guide

A free, donation-supported **Windows desktop app** that uploads a producer's
beats to BeatStars and YouTube in one go. Everything runs on the producer's PC:
a Tauri shell, plus a local FastAPI sidecar serving a React UI. **Nothing is
stored on our servers.** `beatuploader.app` is only the marketing site and
download.

```
desktop/   Tauri v2 shell (Rust)
frontend/  React 19 + Vite + Tailwind: the website and the desktop app UI
backend/   FastAPI + async SQLAlchemy: the desktop sidecar (legacy: a hosted API)
```

## Where things are written down

| File | For | Holds |
|---|---|---|
| this file | every task | product promises, workflow, rules for the whole repo |
| `backend/CLAUDE.md` | backend work | backend conventions, local mode, security |
| `backend/app/services/CLAUDE.md` | uploads, FL Studio | upload pipeline and FL render rules |
| `backend/app/services/platforms/CLAUDE.md` | connectors | connector contract, YouTube and **BeatStars rules** |
| `frontend/CLAUDE.md` | UI, website | code rules, the two builds, the app look |
| `desktop/CLAUDE.md` | the shell | IPC, sidecar, flags, companion windows, releases |
| `ARCHITECTURE.md` | people (and you, for the big picture) | how it all fits and why; infrastructure; known gaps |
| `desktop/README.md`, `DEPLOY.md` | people | building the app; deploying the hosted parts |
| `.claude/skills/verify`, `release` | procedures | running the app headlessly; shipping a release |

The `CLAUDE.md` in a folder loads when you work there. For a change across
areas, read the `ARCHITECTURE.md` sections it touches first.

## Product promises

- **Desktop first.** New features target the desktop app. Hosted-only paths
  (accounts, email, Google sign-in) are legacy: don't build on them.
- **Privacy is a promise.** The desktop app never sends user data to us on its
  own: no analytics, telemetry or crash reporting. It may send only what the
  producer types and explicitly sends (today: their Google account for YouTube
  tester access). The website may use Vercel Web Analytics only. If what we
  collect changes, update `frontend/src/pages/legal/privacy.tsx` and its
  `updated` date in the same change.
- **Never store platform passwords.** Store the session or tokens only,
  Fernet-encrypted.
- **Never lose the producer's work, and never tell them something false.**
  Nothing is cut, overwritten or deleted behind their back, and a failure
  never shows as empty or fine (no made-up zeros, no "Connect a platform"
  when their accounts are fine). Say what happened, the state they're in, and
  what to do, and only when it applies: keep the UI quiet otherwise.

## Workflow

1. **Understand before changing.** Read the code you'll touch and its area's
   `CLAUDE.md`. For a new feature, a new platform, or anything touching
   security, storage, the upload pipeline, the shell or releases, also read
   the relevant `ARCHITECTURE.md` sections.
2. **Prove the problem first.** Reproduce a bug (a failing test, or a real
   run) before fixing it; if it doesn't reproduce, say so instead of fixing a
   guess. Fix the cause in its simplest form, with the smallest diff that
   does it, and show the same check passing after.
3. **Make the change**, following the area's rules and the surrounding code.
4. **Review before calling it done.**
   - Re-read your whole diff as a reviewer: bugs, edge cases, leftover debug
     code, unrelated changes, stale comments.
   - Run `npm run check` (repo root) and read the output: every check CI
     runs, the way CI runs it (`tools/check_all.py`; `backend`, `frontend` or
     `desktop` after it runs one group). A failure says what to do.
   - When behaviour changed, exercise it for real (the `verify` skill). If you
     couldn't verify something, say so plainly.
   - **A PR shows its evidence** (the PR template asks for it): what ran and
     what it showed. A UI change attaches screenshots of what changed, in
     both themes, and of its loading, empty and error states where it has
     them. A bug fix shows its new check failing on the code before the fix.
     No evidence, no review.
   - Re-read the docs for what you touched (step 5) against your diff.
5. **Keep the docs current. A change isn't done until every doc it made wrong
   is fixed, in the same change.** Stale docs mislead the next agent, so treat
   them like code.
   - **Where:** a rule goes in the `CLAUDE.md` of the area it governs (only
     repo-wide rules go here); how something works goes in `ARCHITECTURE.md`
     (endpoints, data flow, security, infrastructure, platform status, known
     gaps); also `desktop/README.md`, `DEPLOY.md`, and `privacy.tsx` when what
     we collect changes. New rule or convention? Add it where it belongs.
   - **How:** match the file you're editing. In a `CLAUDE.md`, a rule is one
     imperative bullet with its reason; in `ARCHITECTURE.md`, plain
     sentences for a person. Change the existing line rather than adding
     another; delete what's no longer true. No more words than the fact needs.
   - Write each fact once, describe the current state only (git holds the
     history, so no "now", "changed to" or "since #123"), and fix anything
     stale you notice.

## Rules for the whole repo

- **The repo's rules are the owner's.** Changing a path in
  `.github/protected-paths.txt` (CI, lint and test config, the rule checks,
  these docs, the privacy page) needs the owner's OK: Claude Code asks before
  editing one, and CI labels the PR `touches-rules`, which is never merged
  automatically. Don't route around the ask with a shell write. Tests are
  checks too: a PR that deletes a test or leaves a test file with fewer
  assertions gets the same label.
- **Record every catch and escape** (they decide when review can be lightened;
  `tools/harness_metrics.py` counts them). When the owner rejects or corrects
  a PR, file a `review-catch` issue (its template) naming the check that now
  catches it. A bug found in main is an `escaped-bug` issue, and its fix adds
  the check that would have caught it, shown failing on the code before the fix.
- Keep changes focused: no unrelated refactors, renames or reformatting.
- Match the style and patterns of the file you're in; reuse helpers before
  writing new ones.
- Prefer the simplest thing that works. No abstraction, dependency or config
  option for a hypothetical need.
- **Never hardcode what one machine looked like.** Anything the user can
  change (theme, language, install location, display scale, app version) is
  detected or judged against the user's own state. Example: FL's LEDs are
  checked by whether their colour changed, never by being pink.
- Comments explain *why*. Delete comments your change made untrue.
- Add or update tests for backend logic you change, especially connectors,
  auth and security. Never hit live platform APIs in tests.
- Never commit secrets, `.env` files, HAR captures (`*.har` hold live tokens)
  or `storage/` (diagnostics hold logged-in pages).
- Pin dependencies to an exact, established version (`==` in
  `backend/pyproject.toml`; `package-lock.json` for the frontend), so an
  upstream release can't change the app or turn CI red. Upgrade one on
  purpose, with the tests.
- **Git:** work on a branch and open a PR; don't push to `main`. **Never
  credit an AI** as author or co-author: no `Co-Authored-By: Claude…` trailers
  and no "Generated with…" lines in commits, PRs or release notes. When
  squash-merging, set the commit body explicitly.
- **Releases** publish to every install: only when asked, using the `release`
  skill.

## Dev environment

- Windows is the primary dev machine (`.venv\Scripts`; npm scripts run in
  cmd). Keep paths and scripts Windows-compatible.
- The backend dev port is **8001**: the root `package.json`,
  `BACKEND_BASE_URL`, `frontend/.env.local` (`VITE_API_BASE`) and the Google
  redirect URIs change together or not at all. `npm run dev` (repo root) runs
  the hosted API and the website; `dev:api` / `dev:web` run one.
