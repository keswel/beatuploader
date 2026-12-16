import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";
import type { PlatformOut } from "@/lib/types";
import { OverviewPage } from "@/pages/overview";
import { PlatformsPage } from "@/pages/platforms";
import { LibraryPage } from "@/pages/library";
import { SettingsPage } from "@/pages/settings";

// #69: pages read only data/isLoading, so a failed request showed as zeros,
// "No uploads yet", "Fully connected" or "Connect a platform", and producers
// went to reconnect accounts that were fine. A failed load must say so.

const api = vi.hoisted(() => ({
  uploads: { list: vi.fn(), delete: vi.fn(), retry: vi.fn() },
  stats: vi.fn(),
  platforms: { list: vi.fn(), connect: vi.fn(), disconnect: vi.fn() },
  library: { list: vi.fn(), count: vi.fn() },
  features: vi.fn(),
  prefs: { get: vi.fn(), update: vi.fn() },
  auth: { updateMe: vi.fn() },
}));
vi.mock("@/lib/api", () => ({ api, ApiError: class ApiError extends Error {} }));
vi.mock("@/lib/auth", () => ({
  useAuth: () => ({
    user: { id: 1, email: "local@beatuploader", handle: "producer", plan: "free",
      email_verified_at: null, youtube_description_template: "", created_at: "2026-01-01T00:00:00Z" },
    refresh: vi.fn(),
  }),
}));

beforeEach(() => {
  vi.resetAllMocks();
  const down = () => Promise.reject(new Error("engine unreachable"));
  api.uploads.list.mockImplementation(down);
  api.stats.mockImplementation(down);
  api.platforms.list.mockImplementation(down);
  api.library.list.mockImplementation(down);
  api.library.count.mockImplementation(down);
  api.prefs.get.mockImplementation(down);
  api.features.mockResolvedValue({ companion: true });
});
afterEach(cleanup);

const YOUTUBE: PlatformOut = {
  id: 1,
  provider: "youtube",
  status: "connected",
  account_label: "Producer",
  connected_at: "2026-01-01T00:00:00Z",
  last_error: null,
};

function renderPage(page: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  );
  return { qc };
}

test("Overview says what didn't load instead of zeros and empty states", async () => {
  renderPage(<OverviewPage />);
  expect(await screen.findByText(/Couldn't load your uploads/)).toBeTruthy();
  expect(screen.getAllByText("Couldn't load").length).toBeGreaterThan(0);
  // "Connect a platform" is a quick action that's always there; what's under
  // it must not claim a state it couldn't check.
  expect(screen.getByText("Couldn't check your platforms")).toBeTruthy();
  for (const falseState of ["No uploads yet", "Fully connected", "Everything's connected"]) {
    expect(screen.queryByText(falseState)).toBeNull();
  }
  expect(screen.queryByText(/^0$|^0 \/ 0$/)).toBeNull();
});

test("Platforms says the list didn't load instead of showing accounts as not connected", async () => {
  renderPage(<PlatformsPage />);
  expect(await screen.findByText(/Couldn't load your platforms/)).toBeTruthy();
  expect(screen.queryByText("Not connected")).toBeNull();
});

test("a failed background refresh keeps the platforms that loaded, with no error on top", async () => {
  api.platforms.list.mockResolvedValueOnce([YOUTUBE]);
  const { qc } = renderPage(<PlatformsPage />);
  expect(await screen.findByText("Producer")).toBeTruthy();

  await act(async () => {
    await qc.refetchQueries({ queryKey: ["platforms"] });
    // The query hands its update to React on a later tick.
    await new Promise((r) => setTimeout(r, 50));
  });
  expect(qc.getQueryState(["platforms"])?.status).toBe("error");
  expect(screen.getByText("Producer")).toBeTruthy();
  expect(screen.queryByText(/Couldn't load your platforms/)).toBeNull();
});

test("Library says it didn't load instead of 'No beats yet' or a zero count", async () => {
  renderPage(<LibraryPage />);
  expect(await screen.findByText(/Couldn't load your library/)).toBeTruthy();
  expect(screen.queryByText("No beats yet")).toBeNull();
  expect(screen.queryByText(/^0 beats$/)).toBeNull();
});

test("Settings never counts platforms it couldn't load", async () => {
  renderPage(<SettingsPage />);
  expect(await screen.findByText("Connected platforms")).toBeTruthy();
  await act(() => new Promise((r) => setTimeout(r, 50)));
  expect(api.platforms.list).toHaveBeenCalled();
  expect(screen.queryByText(/\d+ of \d+ active/)).toBeNull(); // #71: "0 of 0 active"
});

test("Settings says its switches didn't load", async () => {
  renderPage(<SettingsPage />);
  expect(await screen.findByText("Couldn't load these settings.")).toBeTruthy();
});
