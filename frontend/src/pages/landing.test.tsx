import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { DOWNLOAD_URL } from "@/lib/target";
import { LandingPage } from "@/pages/landing";

// The Download button asks for the YouTube-access email first, but the email
// is never required: Skip downloads at once, and a failed save still
// downloads. Only a mistyped address holds the download, so it can be fixed.

const api = vi.hoisted(() => ({ downloadClick: vi.fn(), waitlist: { join: vi.fn(), count: vi.fn() } }));
const ApiError = vi.hoisted(
  () =>
    class ApiError extends Error {
      constructor(public status: number) {
        super(`HTTP ${status}`);
      }
    },
);
vi.mock("@/lib/api", () => ({ api, ApiError }));

let downloads: string[];

beforeEach(() => {
  vi.resetAllMocks();
  api.downloadClick.mockResolvedValue(undefined);
  // jsdom has no matchMedia; "reduce" also keeps the holiday snow off.
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener() {}, removeEventListener() {} }));
  // Nor ResizeObserver, which sizes the collage skies.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  downloads = [];
  // Every link click that would download (the button, Skip, startDownload) is recorded, not followed.
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push(this.href);
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderPage() {
  // The page's early-release signup reads the waitlist count.
  api.waitlist.count.mockResolvedValue({ count: 0 });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** A plain left click on the hero's Download button; returns whether the browser would follow the link. */
function clickDownload(): boolean {
  const [button] = screen.getAllByRole("link", { name: /Download for Windows/ });
  return fireEvent.click(button, { button: 0 });
}

async function submit(email: string) {
  fireEvent.change(screen.getByLabelText("Google account"), { target: { value: email } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Add my account and download" }));
  });
}

test("Download asks for the account first, with a Skip that is the download link", () => {
  renderPage();
  expect(clickDownload()).toBe(false);
  expect(screen.getByRole("dialog", { name: "Download Beatuploader" })).toBeTruthy();
  const skip = screen.getByRole("link", { name: "Skip, just download" });
  expect(skip.getAttribute("href")).toBe(DOWNLOAD_URL);
  expect(api.downloadClick).not.toHaveBeenCalled();
  fireEvent.click(skip);
  expect(api.downloadClick).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("dialog", { name: "Your download has started" })).toBeTruthy();
  expect(api.waitlist.join).not.toHaveBeenCalled();
});

test("Leaving the account saves it, starts the download, and shows the install steps", async () => {
  api.waitlist.join.mockResolvedValue(undefined);
  renderPage();
  clickDownload();
  await submit("producer@gmail.com");
  expect(api.waitlist.join).toHaveBeenCalledWith("producer@gmail.com", "download");
  expect(downloads).toEqual([DOWNLOAD_URL]);
  expect(api.downloadClick).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("dialog", { name: "Your download has started" })).toBeTruthy();
  expect(screen.getByText("You're on the list.")).toBeTruthy();
});

test("A failed save still downloads, and says how to get YouTube access", async () => {
  api.waitlist.join.mockRejectedValue(new Error("network down"));
  renderPage();
  clickDownload();
  await submit("producer@gmail.com");
  expect(downloads).toEqual([DOWNLOAD_URL]);
  expect(api.downloadClick).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("dialog", { name: "Your download has started" })).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toContain("hello@beatuploader.app");
});

test("A mistyped address holds the download so it can be fixed, and Skip still works", async () => {
  api.waitlist.join.mockRejectedValue(new ApiError(422));
  renderPage();
  clickDownload();
  await submit("producer@gmail");
  expect(downloads).toEqual([]);
  expect(api.downloadClick).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toContain("doesn't look like an email address");
  expect(screen.getByRole("link", { name: "Skip, just download" })).toBeTruthy();
});

test("Once the account is sent, Download downloads without asking again", async () => {
  api.waitlist.join.mockResolvedValue(undefined);
  renderPage();
  clickDownload();
  await submit("producer@gmail.com");
  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  expect(clickDownload()).toBe(true);
  expect(api.downloadClick).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("dialog", { name: "Your download has started" })).toBeTruthy();
});

test("A modified click (new tab, save link) is left to the browser", () => {
  renderPage();
  const [button] = screen.getAllByRole("link", { name: /Download for Windows/ });
  expect(fireEvent.click(button, { button: 0, ctrlKey: true })).toBe(true);
  expect(api.downloadClick).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("dialog", { name: "Download Beatuploader" })).toBeNull();
});

test("The FL companion block doesn't say it is held back, and describes each image", () => {
  renderPage();
  // The companion is in the free download: a "Supporter only" note would be false.
  expect(screen.queryByText("Supporter only.")).toBeNull();
  for (const img of screen.getAllByAltText(/companion|FL Studio/)) {
    expect(img.getAttribute("width")).toBeTruthy();
    expect(img.getAttribute("height")).toBeTruthy();
  }
});

test("Skip and retry follow the installer link even if notifications fail", () => {
  api.downloadClick.mockRejectedValue(new Error("offline"));
  renderPage();
  clickDownload();
  expect(fireEvent.click(screen.getByText("Skip, just download"))).toBe(true);
  expect(fireEvent.click(screen.getByText("Download it again"))).toBe(true);
  expect(api.downloadClick).toHaveBeenCalledTimes(2);
});
