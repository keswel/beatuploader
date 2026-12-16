---
name: release
description: Ship a new Beatuploader desktop version to every install (version bump, devlog, release PR, v* tag, check the published release). Only when the user asks for a release.
---

# Releasing the desktop app

Pushing a `v*` tag runs `.github/workflows/desktop-release.yml`, which builds,
signs and publishes the release and `latest.json`. **Every installed app
updates from it.** It also re-uploads the installer as `Beatuploader-setup.exe`,
the file the website links to.

**Only release when the user asks.** Confirm the version number with them.

## 1. Prepare (on a `release/<version>` branch, through a PR)

1. Pick the version (semver; ask if unsure). It must be **new**: a run at an
   existing version publishes into that release and replaces the website's
   installer (`--clobber`). The workflow checks that the tag matches the three
   files, not that the version is new.
2. Bump `version` in all three:
   - `desktop/src-tauri/tauri.conf.json`
   - `desktop/src-tauri/Cargo.toml` (and let `cargo check` update `Cargo.lock`)
   - `desktop/package.json`
3. Add the devlog entry at the **top** of `ENTRIES` in
   `frontend/src/pages/devlog.tsx`: `version`, `date` (today), and
   `added` / `changed` / `fixed` lines written for producers. Features,
   reworks and fixes only, no docs or infra. Every line must be true of the
   release: check each claimed fix against its merged PR and tests.
4. Run the checks: `cd backend && ruff check . && python -m pytest tests/`;
   `cd frontend && npx eslint . && npm test && npm run build && npm run build:desktop`;
   `cd desktop/src-tauri && cargo check`.
5. Open the PR (title like `Release desktop <version>`), and merge it once
   approved. No AI credit lines in commits or the PR.

## 2. Tag (only after the release PR is on `main`)

```bash
git checkout main && git pull
git tag v<version> && git push origin v<version>
```

Never force-push or re-push a tag: a push to a `v*` tag publishes again.

## 3. Check it shipped

```bash
gh run watch "$(gh run list --workflow desktop-release.yml --limit 1 --json databaseId -q '.[0].databaseId')"
gh release view v<version>
```

- The release has the NSIS installer, its `.sig`, `latest.json` and
  `Beatuploader-setup.exe`.
- `https://github.com/keswel/beatuploader/releases/latest/download/latest.json`
  names the new version.
- The website's Download button serves the new installer.

## If it goes wrong

- A failed run publishes nothing; fix it and push a **new** version's tag.
- The updater signing key is `~/.tauri/beatuploader-updater.key`, stored as
  the repo secret `TAURI_SIGNING_PRIVATE_KEY`. If it's lost, no install can
  update again; never rotate it casually.
- The repo must stay public, or release downloads (and so updates) fail.
