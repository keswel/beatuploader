# Brand assets

Source files (artwork as designed, metadata stripped):

- `logo.svg` — "bu" + wave mark on a black square, 2000×2000.
- `logo-transparent.svg` — same artwork, no background.

The product uses the **wave** on its own. Each file below draws the same
path (`M15 90 C69 23 111 23 165 90 S261 157 315 90 C347 50 375 28 405 18`)
with the lilac → pink gradient `#C3A2EE → #F0A8E0`.

| File | What it is | Used for |
|---|---|---|
| `frontend/public/logo-wave.svg` | the wave alone, transparent | `<Logo />` in the app, website and legal pages |
| `desktop/src-tauri/app-icon.svg` | the wave on a rounded dark tile (1024², tile inset 40 px, `rx` 216, transparent corners) | app, installer and tray icons |
| `frontend/public/favicon.svg` | a copy of `app-icon.svg` | browser tab icon |
| `frontend/public/og-image.png` | `favicon.svg` rendered at 512² | link previews (`og:image`, `twitter:image`) |

After changing `app-icon.svg`, copy it over `favicon.svg` and regenerate the
desktop icons with `cd desktop && npx tauri icon src-tauri/app-icon.svg`.
Delete the `android/` and `ios/` output.
