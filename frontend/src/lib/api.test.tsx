import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { api, ApiError } from "@/lib/api";
import { ErrorBoundary } from "@/components/error-boundary";
import mainSource from "@/main.tsx?raw";

// #53: a 422's detail is a list of {loc, msg} objects. The app stored the list
// as the error and rendered it, React threw, and the window went blank (BPM
// 500 on Upload was enough).

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function respond(status: number, body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(body), { status, statusText: "Unprocessable" })),
  );
}

test("a validation error's detail becomes one line of text, with the field's name", async () => {
  respond(422, {
    detail: [
      { loc: ["body", "bpm"], msg: "Input should be less than or equal to 400", type: "less_than_equal" },
      { loc: ["body", "title"], msg: "Field required", type: "missing" },
    ],
  });
  const err = await api.platforms.list().catch((e: unknown) => e);
  expect(err).toBeInstanceOf(ApiError);
  expect((err as ApiError).detail).toBe(
    "BPM: Input should be less than or equal to 400; Title: Field required",
  );
});

test("a string detail is kept as is", async () => {
  respond(400, { detail: "Wrong BeatStars email or password." });
  const err = (await api.platforms.list().catch((e: unknown) => e)) as ApiError;
  expect(err.detail).toBe("Wrong BeatStars email or password.");
});

test("a render error shows Reload instead of a blank window", () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  function Broken(): never {
    throw new Error("Objects are not valid as a React child");
  }
  render(
    <ErrorBoundary>
      <Broken />
    </ErrorBoundary>,
  );
  expect(screen.getByText("Something went wrong on this screen.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
});

test("the whole app renders inside the error boundary", () => {
  // The boundary only helps if it wraps everything the root renders.
  const rendered = mainSource.slice(mainSource.indexOf(".render("));
  expect(rendered).toMatch(/\.render\(\s*<[\w.]+>\s*<ErrorBoundary>/);
});
