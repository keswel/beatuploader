import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import { UploadDraftProvider, useUploadDraft } from "@/lib/upload-draft";

// #63/#149: a failed load of the saved draft turned autosave on, so the empty
// form overwrote the draft's details and files, and starting an upload
// deleted it.

const api = vi.hoisted(() => ({
  draft: {
    get: vi.fn(),
    putMeta: vi.fn(),
    putFile: vi.fn(),
    deleteFile: vi.fn(),
    clear: vi.fn(),
    file: vi.fn(),
  },
}));
vi.mock("@/lib/api", () => ({ api }));
vi.mock("@/lib/auth", () => ({ useAuth: () => ({ user: null }) }));

let draft: ReturnType<typeof useUploadDraft>;
function Probe() {
  draft = useUploadDraft();
  return null;
}

beforeEach(() => {
  vi.useFakeTimers();
  for (const fn of Object.values(api.draft)) fn.mockReset().mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

async function settle() {
  await act(() => vi.advanceTimersByTimeAsync(5000));
}

async function editEverythingThenClear() {
  act(() => {
    draft.setMeta({ ...draft.meta, title: "New title" });
    draft.setFiles((f) => ({ ...f, tagged: new File(["x"], "beat.mp3") }));
  });
  await settle();
  act(() => draft.clear());
  await settle();
}

test("a draft that can't be loaded is never overwritten or deleted", async () => {
  api.draft.get.mockRejectedValue(new Error("engine busy"));
  render(<UploadDraftProvider><Probe /></UploadDraftProvider>);
  await settle();

  expect(draft.restored).toBe(true);
  await editEverythingThenClear();
  expect(api.draft.putMeta).not.toHaveBeenCalled();
  expect(api.draft.putFile).not.toHaveBeenCalled();
  expect(api.draft.deleteFile).not.toHaveBeenCalled();
  expect(api.draft.clear).not.toHaveBeenCalled();
  // It says so, after a couple of retries (the engine is local, so a failure
  // is usually brief).
  expect(draft.saveError).toMatch(/Couldn't load your saved draft/);
  expect(api.draft.get).toHaveBeenCalledTimes(3);
});

test("once the draft has loaded, edits and clearing are saved", async () => {
  api.draft.get.mockResolvedValue({ meta: null, files: [] });
  render(<UploadDraftProvider><Probe /></UploadDraftProvider>);
  await settle();

  expect(draft.saveError).toBeNull();
  await editEverythingThenClear();
  expect(api.draft.putMeta).toHaveBeenCalledWith(expect.objectContaining({ title: "New title" }));
  expect(api.draft.putFile).toHaveBeenCalledWith("tagged", expect.any(File));
  expect(api.draft.clear).toHaveBeenCalled();
});

// #62: a details save the backend refused (a Key longer than it allows) was
// dropped silently, and closing the app lost every edit since.
test("a details save that fails says so", async () => {
  api.draft.get.mockResolvedValue({ meta: null, files: [] });
  render(<UploadDraftProvider><Probe /></UploadDraftProvider>);
  await settle();
  expect(draft.saveError).toBeNull();

  api.draft.putMeta.mockRejectedValue(new Error("422"));
  act(() => draft.setMeta({ ...draft.meta, music_key: "F# minor / A major" }));
  await settle();
  expect(api.draft.putMeta).toHaveBeenLastCalledWith(
    expect.objectContaining({ music_key: "F# minor / A major" }),
  );
  expect(draft.saveError).toMatch(/Couldn't save your details/);
});
