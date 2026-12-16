import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { UploadDraftProvider } from "@/lib/upload-draft";
import { UploadPage } from "@/pages/upload";
import { PageBarContext } from "@/components/page-bar";

// #69: when the platforms list failed to load, Upload's Send to was empty and
// pressing Upload said "Connect a platform", so producers went to reconnect
// accounts that were fine.

const api = vi.hoisted(() => ({
  draft: {
    get: vi.fn(),
    putMeta: vi.fn(),
    putFile: vi.fn(),
    deleteFile: vi.fn(),
    clear: vi.fn(),
    file: vi.fn(),
  },
  platforms: { list: vi.fn(), connect: vi.fn() },
  uploads: { list: vi.fn(), create: vi.fn() },
  flStudio: { get: vi.fn(), open: vi.fn(), pick: vi.fn(), render: vi.fn(), getRender: vi.fn(), file: vi.fn() },
  prefs: { get: vi.fn(), patch: vi.fn() },
}));
vi.mock("@/lib/api", () => ({ api, ApiError: class ApiError extends Error {} }));
vi.mock("@/lib/auth", () => ({ useAuth: () => ({ user: null }) }));

beforeEach(() => {
  api.draft.get.mockResolvedValue({ meta: null, files: [] });
  api.draft.putMeta.mockResolvedValue(undefined);
  api.platforms.list.mockRejectedValue(new Error("engine unreachable"));
  api.uploads.list.mockResolvedValue([]);
  api.flStudio.get.mockResolvedValue(null);
  api.flStudio.open.mockResolvedValue(null);
  api.prefs.get.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  document.body.innerHTML = "";
});

function renderUpload() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // The layout owns the slot the Send to / Upload bar renders into.
  const barSlot = document.body.appendChild(document.createElement("div"));
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <PageBarContext.Provider value={barSlot}>
          <UploadDraftProvider>
            <UploadPage />
          </UploadDraftProvider>
        </PageBarContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("a failed platforms load says so instead of 'Connect a platform'", async () => {
  renderUpload();

  expect(await screen.findByText(/Couldn't load platforms/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /^Upload/ }));
  expect(await screen.findByText("Before you upload")).toBeTruthy();
  expect(screen.queryByText("Connect a platform")).toBeNull();
  expect(screen.getByText("Platforms didn't load")).toBeTruthy();
});

test("pressing Upload while platforms are still loading doesn't say 'Connect a platform'", async () => {
  api.platforms.list.mockReturnValue(new Promise(() => {}));
  renderUpload();
  fireEvent.click(await screen.findByRole("button", { name: /^Upload/ }));
  expect(await screen.findByText("Platforms are still loading")).toBeTruthy();
  expect(screen.queryByText("Connect a platform")).toBeNull();
});
