import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";

// Rules from frontend/CLAUDE.md about how files relate, which ESLint can't see.
// A failure says what to do.

// Vitest runs from frontend/ (its config lives there).
const REPO = resolve(process.cwd(), "..") + "/";
const read = (path: string) => readFileSync(REPO + path, "utf-8");

const sources = () =>
  (readdirSync(REPO + "frontend/src", { recursive: true }) as string[])
    .map((f) => f.replaceAll("\\", "/"))
    .filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));

test("every feature the app asks for is a flag in desktop/features.json", () => {
  const flags = Object.keys(JSON.parse(read("desktop/features.json")));
  const asked = sources().flatMap((f) =>
    [...read(`frontend/src/${f}`).matchAll(/useFeature\("([^"]+)"\)/g)].map((m) => m[1]),
  );
  expect(asked.length).toBeGreaterThan(0);
  const missing = asked.filter((name) => !flags.includes(name));
  expect(missing, "Add these to desktop/features.json (off until a build turns them on)").toEqual([]);
});

test("every app page has a nav entry in the sidebar", () => {
  const app = read("frontend/src/App.tsx");
  const layout = app.slice(app.indexOf("<Route element={<Layout />}>"));
  const pages = [...layout.slice(0, layout.indexOf("</Route>")).matchAll(/path="([^"]+)"/g)].map(
    (m) => m[1],
  );
  const sidebar = read("frontend/src/components/sidebar.tsx");
  const missing = pages.filter((p) => !sidebar.includes(`to: "${p}"`) && !sidebar.includes(`to="${p}"`));
  expect(pages.length).toBeGreaterThan(3);
  expect(missing, "Add a nav entry in components/sidebar.tsx for each page").toEqual([]);
});

test("the sidebar keeps its sliding pill", () => {
  expect(read("frontend/src/components/sidebar.tsx")).toContain('layoutId="sidebar-pill"');
});

test("every website page is in the sitemap, and only those", () => {
  const app = read("frontend/src/App.tsx");
  const block = app.slice(app.indexOf("WEBSITE_PAGES"), app.indexOf("};", app.indexOf("WEBSITE_PAGES")));
  const pages = [...block.matchAll(/^\s*"(\/[^"]*)":/gm)].map((m) => m[1]).sort();
  const sitemap = [...read("frontend/public/sitemap.xml").matchAll(/<loc>https?:\/\/[^/]+(\/[^<]*)<\/loc>/g)]
    .map((m) => m[1])
    .sort();
  expect(pages.length).toBeGreaterThan(2);
  expect(sitemap, "A website page goes in WEBSITE_PAGES (App.tsx) and public/sitemap.xml").toEqual(pages);
});

test("the desktop version has a devlog entry", () => {
  const { version } = JSON.parse(read("desktop/src-tauri/tauri.conf.json"));
  expect(
    read("frontend/src/pages/devlog.tsx"),
    `Add a pages/devlog.tsx entry for ${version} (the release skill)`,
  ).toContain(`version: "${version}"`);
});
