import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
  vi.resetModules();
});

async function renderBanner() {
  const { SandboxBanner } = await import("@/components/sandbox-banner");
  render(<SandboxBanner />);
}

test("The sandbox says its platforms are fake", async () => {
  document.head.innerHTML = '<meta name="beatuploader-sandbox" content="1">';
  await renderBanner();
  expect(screen.getByRole("status").textContent).toContain("BeatStars and YouTube are fake");
});

test("The real app shows no sandbox banner", async () => {
  await renderBanner();
  expect(screen.queryByRole("status")).toBeNull();
});
