import { expect, test } from "vitest";
import { renderSky, SKY_PRESETS } from "@/lib/collage-sky";

test("renderSky is deterministic, so the worker and the fallback paint the same sky", () => {
  const a = renderSky(120, 80, SKY_PRESETS.hero);
  const b = renderSky(120, 80, SKY_PRESETS.hero);
  expect(a.w * a.h * 4).toBe(a.pixels.length);
  expect(a.w).toBeGreaterThan(0);
  expect(Buffer.from(a.pixels).equals(Buffer.from(b.pixels))).toBe(true);
  // Every pixel is opaque.
  for (let i = 3; i < a.pixels.length; i += 4) expect(a.pixels[i]).toBe(255);
});
