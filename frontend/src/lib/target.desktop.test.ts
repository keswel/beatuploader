import { expect, test } from "vitest";
import { IS_DESKTOP } from "@/lib/target";

test("a .desktop test runs as the desktop app build", () => {
  expect(IS_DESKTOP).toBe(true);
});
