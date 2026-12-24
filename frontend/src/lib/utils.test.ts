import { afterEach, expect, test, vi } from "vitest";
import { formatDate, formatWhen } from "@/lib/utils";

afterEach(() => vi.restoreAllMocks());

test("dates follow the producer's own locale", () => {
  const format = vi.spyOn(Date.prototype, "toLocaleDateString");
  formatDate("2026-12-03T12:00:00Z");
  formatWhen("2020-12-03T12:00:00Z");
  expect(format.mock.calls.map(([locale]) => locale)).toEqual([undefined, undefined]);
});
