import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/lib/auth";
import { FriendsPage } from "@/pages/friends";
import type { CollabOut, CollabTrackOut, CollabVersionOut } from "@/lib/types";

const { api, ApiError } = vi.hoisted(() => ({
  api: {
    auth: { me: vi.fn() },
    features: vi.fn(),
    collab: {
      get: vi.fn(),
      putProfile: vi.fn(),
      seen: vi.fn(),
      addFriend: vi.fn(),
      removeFriend: vi.fn(),
      setMembers: vi.fn(),
      setWorking: vi.fn(),
      leaveTrack: vi.fn(),
      download: vi.fn(),
      cancelDownload: vi.fn(),
      open: vi.fn(),
    },
  },
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      public detail: string,
    ) {
      super(detail);
    }
  },
}));
vi.mock("@/lib/api", () => ({ api, ApiError }));

const SAM = "a".repeat(64);
const VERSION: CollabVersionOut = {
  id: "v1",
  number: 1,
  author: "Sam",
  yours: false,
  created_at: "2026-01-01T10:00:00Z",
  note: "needs a melody",
  bpm: 140,
  music_key: "A min",
  size_bytes: 1000,
  stems: 3,
  seen: true,
  state: "remote",
  done_bytes: 0,
  waiting: null,
};
const TRACK: CollabTrackOut = {
  id: "t1",
  title: "Night Ride",
  yours: false,
  project: null,
  members: [
    { id: SAM, name: "Sam", you: false, online: true, working_since: null },
    { id: "b".repeat(64), name: "Me", you: true, online: true, working_since: null },
  ],
  versions: [VERSION],
};
const ON: CollabOut = {
  enabled: true,
  failed: false,
  name: "Me",
  code: "b".repeat(64),
  friends: [{ id: SAM, name: "Sam", status: "friend", online: true }],
  tracks: [TRACK],
};
const OFF: CollabOut = { ...ON, enabled: false, name: "", code: "", friends: [], tracks: [] };

beforeEach(() => {
  api.features.mockResolvedValue({ companion: true });
  api.auth.me.mockResolvedValue({ handle: "producer" });
  for (const call of Object.values(api.collab)) call.mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function renderPage(data: CollabOut | null) {
  if (data) api.collab.get.mockResolvedValue(data);
  else api.collab.get.mockRejectedValue(new Error("down"));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <FriendsPage />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

test("sharing is off until it's turned on, and says who sees your IP address", async () => {
  renderPage(OFF);
  const button = await screen.findByRole("button", { name: "Turn on sharing" });
  expect(screen.getByText(/can see your IP address/)).toBeTruthy();
  await waitFor(() => expect(screen.getByDisplayValue("producer")).toBeTruthy());
  expect(api.collab.putProfile).not.toHaveBeenCalled();

  fireEvent.click(button);
  await waitFor(() => expect(api.collab.putProfile).toHaveBeenCalledWith("producer", true));
});

test("a failed load says so instead of showing no friends", async () => {
  renderPage(null);
  expect(await screen.findByText("Couldn't load your friends.")).toBeTruthy();
  expect(screen.queryByText(/No shared tracks yet/)).toBeNull();
});

test("a request is accepted by adding them back", async () => {
  renderPage({ ...ON, friends: [{ ...ON.friends[0], status: "incoming" }] });
  fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
  await waitFor(() => expect(api.collab.addFriend).toHaveBeenCalledWith(SAM));
});

test("a refused friend code shows why and stays in the box", async () => {
  renderPage(ON);
  const box = await screen.findByLabelText("Add a friend");
  fireEvent.change(box, { target: { value: ON.code } });
  api.collab.addFriend.mockRejectedValue(new ApiError(409, "That's your own code. Paste your friend's."));
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
  expect(await screen.findByText("That's your own code. Paste your friend's.")).toBeTruthy();
  expect((box as HTMLInputElement).value).toBe(ON.code);
});

test("each state of a version offers what can be done with it", async () => {
  renderPage({
    ...ON,
    tracks: [
      {
        ...TRACK,
        versions: [
          { ...VERSION, id: "v3", number: 3, state: "wanted", done_bytes: 500, waiting: "Starts later" },
          { ...VERSION, id: "v2", number: 2, state: "ready" },
          VERSION,
        ],
      },
    ],
  });
  expect((await screen.findByRole("progressbar")).getAttribute("aria-valuenow")).toBe("50");
  expect(screen.getByText("Starts later.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(api.collab.cancelDownload).toHaveBeenCalledWith("v3"));
  fireEvent.click(screen.getByRole("button", { name: "Open stems" }));
  await waitFor(() => expect(api.collab.open).toHaveBeenCalledWith("v2"));

  fireEvent.click(screen.getByRole("button", { name: "1 older" }));
  fireEvent.click(screen.getByRole("button", { name: "Get files" }));
  await waitFor(() => expect(api.collab.download).toHaveBeenCalledWith("v1"));
});

test("a friend working on a track shows, and you can say you are", async () => {
  const [sam, me] = TRACK.members;
  renderPage({
    ...ON,
    tracks: [{ ...TRACK, members: [{ ...sam, working_since: "2026-01-01T11:00:00Z" }, me] }],
  });
  expect(await screen.findByText(/Sam is working on it/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "I'm working on it" }));
  await waitFor(() => expect(api.collab.setWorking).toHaveBeenCalledWith("t1", true));
});

test("a new version is marked New and reported as seen", async () => {
  renderPage({ ...ON, tracks: [{ ...TRACK, versions: [{ ...VERSION, seen: false }] }] });
  expect(await screen.findByText("New")).toBeTruthy();
  await waitFor(() => expect(api.collab.seen).toHaveBeenCalledTimes(1));
});

test("only the person who started a track changes who's in it", async () => {
  renderPage(ON);
  await screen.findByText("Night Ride");
  expect(screen.queryByRole("button", { name: "People" })).toBeNull();
});
