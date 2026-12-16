// Privacy promise: the desktop app never sends user data to us on its own.
// Fails if the desktop bundle carries any analytics. The website's own bundle
// must still carry Vercel's marker, so a renamed marker fails here instead of
// passing for nothing. Run after `npm run build` and `npm run build:desktop`.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

const MARKERS = [
  "_vercel/insights",
  "va.vercel-scripts.com",
  "google-analytics.com",
  "googletagmanager.com",
  "plausible.io",
  "posthog",
  "segment.io",
  "sentry.io",
];

const files = (dir) =>
  readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((e) => e.isFile())
    .map((e) => join(e.parentPath ?? e.path, e.name));

const website = files("dist").some((f) => readFileSync(f, "utf-8").includes("_vercel/insights"));
if (!website) {
  console.error("The website bundle no longer has Vercel's analytics marker: update this check's markers.");
  process.exit(1);
}

const hits = files("dist-desktop").flatMap((f) => {
  const text = readFileSync(f, "utf-8");
  return MARKERS.filter((m) => text.includes(m)).map((m) => `${f}: ${m}`);
});
if (hits.length) {
  console.error(hits.join("\n"));
  console.error("Analytics in the desktop build. The desktop app never sends user data to us on its own (AGENTS.md).");
  process.exit(1);
}
console.log("No analytics in the desktop build.");
