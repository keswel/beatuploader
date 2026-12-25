import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/lib/auth";
import { CompanionPage } from "@/pages/companion";
import type { CollabOut, CompanionFormOut, CompanionWindowOut, FlOpenOut, PlatformOut, User } from "@/lib/types";

const api = vi.hoisted(() => ({
  auth: { me: vi.fn() },
  platforms: { list: vi.fn() },
  features: vi.fn(),
  collab: { get: vi.fn(), seen: vi.fn(), share: vi.fn(), getShare: vi.fn() },
  flStudio: { open: vi.fn() },
  uploads: { list: vi.fn(), retry: vi.fn() },
  companion: {
    window: vi.fn(),
    setMode: vi.fn(),
    form: vi.fn(),
    putForm: vi.fn(),
    putArtwork: vi.fn(),
    deleteArtwork: vi.fn(),
    run: vi.fn(),
    getRun: vi.fn(),
  },
}));
vi.mock("@/lib/api", () => ({ api, ApiError: class ApiError extends Error {} }));

const WINDOW: CompanionWindowOut = {
  version: 1,
  mode: "collapsed",
  driving: false,
  export: null,
  enabled: true,
  theme: "dark",
};
const USER: User = {
  id: 1,
  email: "local@beatuploader",
  handle: "producer",
  plan: "free",
  email_verified_at: null,
  youtube_description_template: "",
  created_at: "2026-01-01T00:00:00Z",
};
const FORM: CompanionFormOut = {
  form: { project: null, title: "", bpm: "", music_key: "", tags: "", targets: [], genre: "", description: "" },
  artwork: null,
};
const SAM = "a".repeat(64);
const COLLAB: CollabOut = {
  enabled: true,
  failed: false,
  name: "Me",
  code: "b".repeat(64),
  friends: [{ id: SAM, name: "Sam", status: "friend", online: true }],
  tracks: [],
};
const YOUTUBE: PlatformOut = {
  id: 1,
  provider: "youtube",
  status: "connected",
  account_label: "Producer",
  connected_at: "2026-01-01T00:00:00Z",
  last_error: null,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

beforeEach(() => {
  // Only the clock is fake, so "FL answered since the hover" can't be
  // decided by two calls landing in the same millisecond.
  vi.useFakeTimers({ toFake: ["Date"] });
  // The shell answers the first long-poll; later ones wait until unmount.
  api.companion.window.mockResolvedValueOnce(WINDOW);
  api.companion.window.mockImplementation(
    (_since: number, _wait: number, signal: AbortSignal) =>
      new Promise((_, reject) => signal.addEventListener("abort", () => reject(new Error("aborted")))),
  );
  api.companion.setMode.mockResolvedValue(WINDOW);
  api.companion.form.mockResolvedValue(FORM);
  api.companion.putForm.mockResolvedValue(undefined);
  api.auth.me.mockResolvedValue(USER);
  api.platforms.list.mockResolvedValue([]);
  api.features.mockResolvedValue({ companion: true });
  api.collab.get.mockResolvedValue(COLLAB);
  api.collab.seen.mockResolvedValue(undefined);
  api.flStudio.open.mockResolvedValue({ running: true, project: null } satisfies FlOpenOut);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

function renderCompanion() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <CompanionPage />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return screen.getByRole("button", { name: "Upload or share this beat with Beatuploader" });
}

test("hovering the bubble asks FL again and names no project until FL has answered", async () => {
  api.flStudio.open.mockResolvedValueOnce({ running: true, project: "Old beat" } satisfies FlOpenOut);
  const bubble = renderCompanion();
  await waitFor(() => expect(bubble.textContent).toContain("Old beat"));

  // FL has opened another project since; its answer is still on the way.
  vi.setSystemTime(Date.now() + 60_000);
  const answer = deferred<FlOpenOut>();
  api.flStudio.open.mockReturnValueOnce(answer.promise);
  fireEvent.mouseEnter(bubble);

  await waitFor(() => expect(api.flStudio.open).toHaveBeenCalledTimes(2));
  expect(bubble.textContent).not.toContain("Old beat");
  expect(bubble.textContent).toContain("FL Studio");

  answer.resolve({ running: true, project: "New beat" });
  await waitFor(() => expect(bubble.textContent).toContain("New beat"));
});

test("opening the panel reloads the platforms, so one connected since shows under Send to", async () => {
  const bubble = renderCompanion();
  await waitFor(() => expect(api.platforms.list).toHaveBeenCalledTimes(1));

  // Connected in the main window while the bubble sat collapsed.
  api.platforms.list.mockResolvedValue([YOUTUBE]);
  fireEvent.click(bubble);

  expect(await screen.findByRole("button", { name: "YouTube" })).toBeTruthy();
  expect(screen.queryByText("Connect a platform in Beatuploader first.")).toBeNull();
});

// #69's rule in the companion: a failed platforms load isn't "nothing
// connected", so it never sends the producer to reconnect accounts that are fine.
test("a failed platforms load says so instead of 'Connect a platform'", async () => {
  api.platforms.list.mockRejectedValue(new Error("engine unreachable"));
  const bubble = renderCompanion();
  await waitFor(() => expect(api.platforms.list).toHaveBeenCalledTimes(1));
  fireEvent.click(bubble);
  expect(await screen.findByText("Platforms didn't load. Close this and try again.")).toBeTruthy();
  expect(screen.queryByText("Connect a platform in Beatuploader first.")).toBeNull();
});

const FILLED: CompanionFormOut = {
  ...FORM,
  form: { ...FORM.form, project: "Night", title: "Night", bpm: "140", music_key: "A min", description: "" },
};

async function openPanel() {
  const bubble = renderCompanion();
  await waitFor(() => expect(bubble.textContent).toContain("Night"));
  fireEvent.click(bubble);
}

test("sharing the open project renders it for the friends picked", async () => {
  api.companion.form.mockResolvedValue(FILLED);
  api.flStudio.open.mockResolvedValue({ running: true, project: "Night" } satisfies FlOpenOut);
  api.collab.share.mockResolvedValue({ id: "s", phase: "rendering", message: "Starting" });
  await openPanel();
  fireEvent.click(await screen.findByRole("button", { name: "Share with friends" }));

  fireEvent.click(await screen.findByRole("button", { name: "Render & share" }));
  expect(await screen.findByText("Pick a friend.")).toBeTruthy();
  expect(api.collab.share).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Sam" }));
  fireEvent.change(screen.getByLabelText("Note"), { target: { value: "drums?" } });
  fireEvent.click(screen.getByRole("button", { name: "Render & share" }));

  await waitFor(() =>
    expect(api.collab.share).toHaveBeenCalledWith({
      track_id: null,
      friends: [SAM],
      title: "Night",
      bpm: 140,
      music_key: "A min",
      note: "drums?",
      project: "Night",
    }),
  );
  expect(await screen.findByText("Starting…")).toBeTruthy();
});

test("a project shared before is offered as a new version of its track", async () => {
  api.companion.form.mockResolvedValue(FILLED);
  api.flStudio.open.mockResolvedValue({ running: true, project: "Night" } satisfies FlOpenOut);
  api.collab.share.mockResolvedValue({ id: "s", phase: "rendering", message: "Starting" });
  api.collab.get.mockResolvedValue({
    ...COLLAB,
    tracks: [{ id: "t1", title: "Night", yours: true, project: "Night", members: [], versions: [] }],
  });
  await openPanel();
  fireEvent.click(await screen.findByRole("button", { name: "Share with friends" }));
  await waitFor(() => expect((screen.getByLabelText("Share as") as HTMLSelectElement).value).toBe("t1"));
  fireEvent.click(screen.getByRole("button", { name: "Render & share" }));
  await waitFor(() =>
    expect(api.collab.share).toHaveBeenCalledWith(expect.objectContaining({ track_id: "t1", friends: [] })),
  );
});
