import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { expect, test } from "vitest";

const root = resolve(__dirname, "..");

test("every font file fonts.css points at exists", () => {
  const css = readFileSync(join(root, "src/fonts.css"), "utf8");
  const files = [...css.matchAll(/url\("\.\/fonts\/([^"]+)"\)/g)].map((m) => m[1]);
  expect(files.length).toBeGreaterThan(0);
  for (const f of files) expect(existsSync(join(root, "src/fonts", f)), f).toBe(true);
});

test("no page asks Google for fonts (the privacy page says it doesn't)", () => {
  const walk = (dir: string): string[] =>
    readdirSync(dir).flatMap((n) => {
      const p = join(dir, n);
      return statSync(p).isDirectory() ? walk(p) : /\.(tsx?|css|html)$/.test(n) ? [p] : [];
    });
  const files = [join(root, "index.html"), ...walk(join(root, "src"))].filter(
    (f) => !f.endsWith("fonts.test.ts"),
  );
  for (const f of files) {
    expect(readFileSync(f, "utf8"), f).not.toMatch(/fonts\.(googleapis|gstatic)\.com/);
  }
});
