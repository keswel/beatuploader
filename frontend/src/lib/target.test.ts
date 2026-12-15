import { expect, test } from "vitest";
import { IS_DESKTOP } from "@/lib/target";

test("a plain test runs as the website build", () => {
  expect(IS_DESKTOP).toBe(false);
});
