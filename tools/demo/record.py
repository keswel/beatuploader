"""Render the website demo frame by frame from the real app UI.

The local sidecar serves the actual desktop frontend; platforms, uploads and the
draft are mocked. Time is virtual: Playwright's clock drives timers and
requestAnimationFrame, and CSS/WAAPI animations are paused and seeked to the
same clock, so every frame is exactly 1/60 s apart no matter how long a
screenshot takes. A fake cursor and a CSS "camera" (scale on #root, so the
browser re-rasterises crisply) are drawn on top.

usage: record.py <out_frames_dir> [--preview]
"""

import json
import math
import sys
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
PREVIEW = "--preview" in sys.argv  # every 10th frame only, to check the story fast
W, H, FPS = 1280, 720, 60
BASE = "http://127.0.0.1:8765"
MB = 1024 * 1024

# What FL Studio renders, named the way Beatuploader packages them.
RENDERED = [
    ("tagged", "OSAKA [142bpm, F# min].mp3", int(6.1 * MB)),
    ("master", "OSAKA [142bpm, F# min].wav", int(48.2 * MB)),
    ("stems", "OSAKA [stems].zip", int(212 * MB)),
]
COVER_NAME = "OSAKA cover.png"
COVER_PNG = (Path(__file__).parent / "cover.png").read_bytes()
SIZES = {name: size for _, name, size in RENDERED}
EARLIER = {
    "id": 7, "filename": "TOKYO [160bpm, C# min].wav", "title": "TOKYO", "size_bytes": 58_000_000,
    "progress": 100, "status": "done", "error": None, "has_artwork": False,
    "created_at": "2026-12-04T19:20:00Z", "updated_at": "2026-12-04T19:24:00Z",
    "targets": {"beatstars": {"status": "done", "progress": 100},
                "youtube": {"status": "done", "progress": 100}},
}

state = {"vt": 0.0, "posted_at": None, "render_at": None}


# ------------------------------------------------------------------ mocks

def job_now():
    """The new upload as the backend would report it, from the virtual clock."""
    t = (state["vt"] - state["posted_at"]) / 1000
    bs = {"status": "queued", "progress": 0}
    yt = {"status": "queued", "progress": 0}
    status = "queued"
    if t >= 0.6:
        status = "uploading"
        if t < 5:
            p = int(min(99, (t - 0.6) / 4.4 * 100))
            detail = ("Uploading the MP3 (6.1 MB)" if p < 20 else
                      "Uploading the WAV (48.2 MB)" if p < 45 else
                      "Uploading stems (212 MB)" if p < 90 else "Publishing")
            bs = {"status": "uploading", "progress": p, "detail": detail}
        else:
            bs = {"status": "done", "progress": 100}
            if t < 8.6:
                p = int(min(99, (t - 5) / 3.6 * 100))
                detail = "Making the video" if p < 30 else "Uploading video"
                yt = {"status": "uploading", "progress": p, "detail": detail}
            else:
                yt = {"status": "done", "progress": 100}
                status = "done"
    targets = {"beatstars": bs, "youtube": yt}
    overall = sum(100 if x["status"] == "done" else x["progress"] for x in targets.values()) // 2
    return {
        "id": 8, "filename": RENDERED[1][1], "title": "OSAKA", "size_bytes": RENDERED[1][2],
        "progress": overall, "status": status, "error": None, "has_artwork": True,
        "created_at": "2026-12-05T20:31:00Z", "updated_at": "2026-12-05T20:31:00Z",
        "targets": targets,
    }


def render_now():
    """The FL Studio render as the backend reports it while the page polls."""
    t = (state["vt"] - state["render_at"]) / 1000
    if t < 4.5:
        message = ("Rendering the MP3" if t < 1.5 else
                   "Rendering the WAV" if t < 3 else "Rendering stems")
        return {"id": "r1", "status": "rendering", "message": message, "files": []}
    return {"id": "r1", "status": "done", "message": "Done",
            "files": [{"role": r, "name": n, "size_bytes": z} for r, n, z in RENDERED]}


def renders(route):
    req = route.request
    if req.method == "POST":
        state["render_at"] = state["vt"]
        fulfil(route, render_now(), 202)
    elif "/files/" in req.url:
        # Tiny bodies; the page's File reports the real size (see SIZE_JS).
        route.fulfill(status=200, content_type="application/octet-stream", body=b"\0" * 64)
    else:
        fulfil(route, render_now())


def fulfil(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def uploads(route):
    if route.request.method == "POST":
        state["posted_at"] = state["vt"]
        fulfil(route, job_now(), 201)
    else:
        jobs = [EARLIER] if state["posted_at"] is None else [job_now(), EARLIER]
        fulfil(route, jobs)


def draft(route):
    req = route.request
    if req.method == "GET" and req.url.endswith("/api/draft"):
        fulfil(route, {"meta": None, "files": []})
    elif req.method == "PUT" and "/files/" in req.url:
        fulfil(route, {"role": req.url.rsplit("/", 1)[1], "name": "x", "size_bytes": 1,
                       "saved_at": "2026-12-05T20:30:00Z"})
    else:
        route.fulfill(status=204, body="")


PLATFORMS = [
    {"id": i, "provider": p, "status": "connected", "account_label": "nightshift",
     "connected_at": "2026-12-01T10:00:00Z", "last_error": None, "configured": True}
    for i, p in enumerate(("beatstars", "youtube"), 1)
]

# ------------------------------------------------------------------ page helpers

OVERLAY_JS = """
() => {
  const style = document.createElement('style');
  style.textContent = `
    #root { transform-origin: 0 0; }
    #__cur { position: fixed; left: 0; top: 0; z-index: 2147483647; pointer-events: none; transform-origin: 0 0; }
  `;
  document.head.appendChild(style);
  const cur = document.createElement('div');
  cur.id = '__cur';
  cur.innerHTML = `
    <svg width="26" height="26" viewBox="0 0 24 24" style="display:block;filter:drop-shadow(0 2px 3px rgba(0,0,0,.5))">
      <path d="M3 2.5 3.2 19l4.3-4.1 2.8 6.4 3-1.3-2.8-6.3 6-.2z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/>
    </svg>`;
  document.body.appendChild(cur);

  const seen = new Map();
  window.__frame = (cam, cursor, vt) => {
    document.getElementById('root').style.transform =
      `translate(${cam.tx}px, ${cam.ty}px) scale(${cam.s})`;
    const c = document.getElementById('__cur');
    c.style.transform = `translate(${cursor.x}px, ${cursor.y}px) scale(${cursor.scale})`;
    c.style.opacity = cursor.visible ? 1 : 0;
    // CSS transitions and WAAPI animations follow the virtual clock too.
    for (const a of document.getAnimations()) {
      if (!seen.has(a)) seen.set(a, vt);
      const t = vt - seen.get(a);
      const end = a.effect ? a.effect.getComputedTiming().endTime : 0;
      if (Number.isFinite(end) && t >= end) { if (a.playState !== 'finished') a.finish(); }
      else { a.pause(); a.currentTime = t; }
    }
    // Let React commit anything scheduled by this tick (MessageChannel isn't faked).
    return new Promise((r) => { const ch = new MessageChannel(); ch.port1.onmessage = () => r(); ch.port2.postMessage(0); });
  };

  // Page-space rect of an element, undoing the current camera.
  window.__rect = (sel, text) => {
    let el = document.querySelector(sel);
    if (text) el = [...document.querySelectorAll(sel)].find((e) =>
      text.startsWith('=') ? e.textContent.trim() === text.slice(1) : e.textContent.includes(text));
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const m = new DOMMatrix(getComputedStyle(document.getElementById('root')).transform);
    const s = m.a || 1;
    return { x: (r.x - m.e) / s, y: (r.y - m.f) / s, w: r.width / s, h: r.height / s };
  };
}
"""

# Files fetched from the render mock are tiny; give them the sizes a real render has.
SIZE_JS = """
(sizes) => {
  const Real = window.File;
  window.File = class extends Real {
    constructor(bits, name, opts) {
      super(bits, name, opts);
      if (name in sizes) Object.defineProperty(this, 'size', { value: sizes[name] });
    }
  };
}
"""

# The cover art, added before the demo starts (it isn't part of FL's render).
COVER_JS = """
([name, b64]) => {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const f = new File([bytes], name, { type: 'image/png' });
  Object.defineProperty(f, 'size', { value: 1.4 * 1024 * 1024 });
  const dt = new DataTransfer();
  dt.items.add(f);
  document.querySelector('[aria-label="Choose files"]')
    .dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
}
"""

def ease(t):  # easeInOutCubic
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


class Director:
    def __init__(self, page):
        self.page = page
        self.f = 0
        self.cam = {"s": 1.0, "tx": 0.0, "ty": 0.0}
        self.cursor = {"x": W + 40, "y": H * 0.62, "scale": 1.0, "visible": True}
        self.tweens = []
        self._anchor = None  # page point the cursor rests on, once it has moved
        self.speed = 1  # virtual ms per real ms; >1 is a time-lapse

    # --- primitives ---------------------------------------------------------
    def tween(self, frames, fn):
        self.tweens.append([self.f, self.f + max(1, frames), fn])

    def cam_target(self, rect, s):
        cx, cy = rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2
        tx = min(0, max(W - W * s, W / 2 - cx * s))
        ty = min(0, max(H - H * s, H / 2 - cy * s))
        return {"s": s, "tx": tx, "ty": ty}

    def camera(self, rect, s, secs=0.9):
        a, b = dict(self.cam), self.cam_target(rect, s)

        def fn(p):
            e = ease(p)
            # Scale moves in log space so zooms feel even.
            self.cam["s"] = math.exp(math.log(a["s"]) + (math.log(b["s"]) - math.log(a["s"])) * e)
            self.cam["tx"] = a["tx"] + (b["tx"] - a["tx"]) * e
            self.cam["ty"] = a["ty"] + (b["ty"] - a["ty"]) * e
        self.tween(int(secs * FPS), fn)

    def to_view(self, x, y):
        return x * self.cam["s"] + self.cam["tx"], y * self.cam["s"] + self.cam["ty"]

    def move(self, target_page, secs=0.7):
        """Cursor glides to a page-space point (it stays on that UI as the camera moves)."""
        sx, sy = self.cursor["x"], self.cursor["y"]
        state_page = {}

        def fn(p):
            if "start" not in state_page:  # convert the starting viewport point once
                state_page["start"] = ((sx - self.cam["tx"]) / self.cam["s"], (sy - self.cam["ty"]) / self.cam["s"])
            (ax, ay), (bx, by) = state_page["start"], target_page
            e = ease(p)
            arc = math.sin(math.pi * e) * 0.08 * math.hypot(bx - ax, by - ay)
            nx, ny = -(by - ay), (bx - ax)
            n = math.hypot(nx, ny) or 1
            px = ax + (bx - ax) * e + nx / n * arc * 0.5
            py = ay + (by - ay) * e + ny / n * arc * 0.5
            self.cursor["x"], self.cursor["y"] = self.to_view(px, py)
            self._anchor = (px, py)
        self.tween(int(secs * FPS), fn)

    def wait(self, secs):
        end = self.f + int(secs * FPS)
        while self.f < end:
            self.frame()

    def run(self):  # play out all pending tweens
        while any(self.f < e for _, e, _ in self.tweens):
            self.frame()

    def frame(self):
        live = []
        for t in self.tweens:
            start, end, fn = t
            if self.f >= start:
                fn(min(1.0, (self.f - start + 1) / (end - start)))
            if self.f < end:
                live.append(t)
        self.tweens = live
        # Keep the cursor pinned to its page point while the camera moves.
        if self._anchor is not None:
            self.cursor["x"], self.cursor["y"] = self.to_view(*self._anchor)

        step = (round((self.f + 1) * 1000 / FPS) - round(self.f * 1000 / FPS)) * self.speed
        self.page.clock.run_for(step)
        state["vt"] += step
        self.page.evaluate("([c, k, t]) => window.__frame(c, k, t)", [self.cam, self.cursor, state["vt"]])
        if self.cursor["visible"]:
            self.page.mouse.move(self.cursor["x"], self.cursor["y"])
        if not PREVIEW or self.f % 10 == 0:
            self.page.screenshot(path=str(OUT / f"f{self.f:05d}.jpg"), type="jpeg", quality=95)
        self.f += 1

    # --- actions ------------------------------------------------------------
    def rect(self, sel, text=None):
        r = self.page.evaluate("([s, t]) => window.__rect(s, t)", [sel, text])
        if r is None:
            raise RuntimeError(f"not found: {sel} {text or ''}")
        return r

    def center(self, r, dx=0.5, dy=0.5):
        return (r["x"] + r["w"] * dx, r["y"] + r["h"] * dy)

    def click(self):
        # A small press on the cursor, then a real click where it points.
        def press(p):
            self.cursor["scale"] = 1 - 0.14 * math.sin(math.pi * p)
        self.tween(int(0.16 * FPS), press)
        self.frame()
        self.page.mouse.down()
        self.frame()
        self.frame()
        self.page.mouse.up()
        self.run()

    def type(self, text, cps=16):
        per = max(1, round(FPS / cps))
        for ch in text:
            self.page.keyboard.type(ch)
            for _ in range(per):
                self.frame()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.jpg"):
        old.unlink()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=2,
                                  color_scheme="light")
        page = ctx.new_page()
        page.on("pageerror", lambda e: print("pageerror:", e))
        page.route("**/api/platforms", lambda r: fulfil(r, PLATFORMS))
        page.route("**/api/uploads", uploads)
        page.route("**/api/uploads/*", lambda r: fulfil(r, job_now()))
        page.route("**/api/uploads/*/artwork",
                   lambda r: r.fulfill(status=200, content_type="image/png", body=COVER_PNG))
        page.route("**/api/fl-studio", lambda r: fulfil(r, {"installed": True, "name": "FL Studio 2025"}))
        page.route("**/api/fl-studio/open", lambda r: fulfil(r, {"running": True, "project": "OSAKA"}))
        page.route(lambda url: "/api/fl-studio/renders" in url, renders)
        page.route("**/api/draft**", draft)
        page.add_init_script(f"({SIZE_JS})({json.dumps(SIZES)})")
        page.clock.install(time=datetime(2026, 12, 5, 20, 30))
        page.goto(BASE + "/upload")
        page.wait_for_selector('[aria-label="Choose files"]')
        page.clock.run_for(1500)
        page.wait_for_timeout(500)
        page.evaluate(OVERLAY_JS)
        d = Director(page)

        files_card = d.rect("section, div.rounded-2xl", "Add files")
        details_card = d.rect("div.rounded-2xl", "Details")

        # Details and cover art are already in: the demo is about the one-click part.
        page.fill("#up-title", "OSAKA")
        page.fill("#up-bpm", "142")
        page.fill("#up-key", "F# min")
        page.click("#up-tags")
        page.keyboard.type("trap, dark, 808, ")
        import base64
        page.evaluate(COVER_JS, [COVER_NAME, base64.b64encode(COVER_PNG).decode()])
        page.mouse.move(W + 40, H * 0.6)
        page.clock.run_for(1000)
        page.wait_for_timeout(300)
        fl_tile = d.rect("button", "Render from FL Studio")

        # 1. Render from FL Studio: click, confirm, watch the three files land.  (~2.9 s)
        d.camera(files_card, 1.22, 0.75)
        d.move(d.center(fl_tile, 0.4, 0.5), 0.75)
        d.run()
        d.click()
        d.wait(0.25)
        d.move(d.center(d.rect("button", "=Render")), 0.4)
        d.run()
        d.click()
        d.move(d.center(fl_tile, 0.75, 1.6), 0.5)
        d.speed = 4  # the render itself, as a time-lapse
        for _ in range(FPS * 8):
            if state["render_at"] is not None and page.evaluate(
                    "() => document.body.textContent.includes('MP3, WAV and stems added')"):
                break
            d.frame()
        else:
            raise RuntimeError("the FL render never finished")
        d.speed = 1
        d.wait(0.35)

        # 2. Press Upload.  (~1.4 s)
        bar = d.rect("main > div.sticky")
        upload_btn = d.rect("button", "Upload to")
        d.camera({"x": W - 700, "y": H - 260, "w": 700, "h": 260}, 1.55, 0.8)
        d.move(d.center(upload_btn, 0.55), 0.7)
        d.run()
        d.click()
        d.wait(0.2)

        # 3. Open the queue and watch both platforms finish, as a 4x time-lapse.  (~3 s)
        queue_btn = d.rect("main > div.sticky button[aria-expanded]")
        d.camera({"x": 0, "y": H - 340, "w": 700, "h": 340}, 1.5, 0.7)
        d.move(d.center(queue_btn, 0.4), 0.7)
        d.run()
        d.click()
        d.move((queue_btn["x"] + 520, queue_btn["y"] - 160), 0.6)
        d.speed = 6
        while job_now()["status"] != "done":
            d.frame()
        d.speed = 1
        d.wait(0.4)

        # 4. Ease back out to the whole window, so the loop restarts on the same framing.
        d.camera({"x": 0, "y": 0, "w": W, "h": H}, 1.0, 0.6)
        toggle = d.rect('button[aria-label="Switch to dark mode"]')
        d.move(d.center(toggle), 0.6)
        d.run()

        # 5. Switch to dark mode and hold, so both themes show; the loop's
        #    crossfade brings it back to light.  (~1.7 s)
        d.wait(0.15)
        d.click()
        d.move((W * 0.82, H * 0.3), 0.6)
        d.run()
        d.wait(0.9)
        print("frames:", d.f, "seconds:", round(d.f / FPS, 2))
        browser.close()


if __name__ == "__main__":
    main()
