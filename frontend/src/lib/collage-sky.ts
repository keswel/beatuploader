// Procedural "posterized sky" backgrounds for the landing page. Everything is
// generated from seeded noise at paint time, so no photos or third-party art
// ship with the site. Rendered at 1/3 resolution and scaled up with
// `image-rendering: pixelated` for the jagged, cut-out cloud edges.
//
// The noise is about a second of work, so it runs in a worker (sky.worker.ts)
// and the page only copies the finished pixels in: computing it on the main
// thread held up the fonts, the video and every click for that second.

export type SkyPreset = {
  seed: number;
  top: string; // sky colour at the top edge
  bot: string; // sky colour at the bottom edge
  cover: number; // 0..1 noise threshold for white clouds; lower = cloudier
};

export const SKY_PRESETS = {
  hero: { seed: 3, top: "#4877b6", bot: "#b9cde6", cover: 0.56 },
  pale: { seed: 8, top: "#8fb2dc", bot: "#e3eaf4", cover: 0.5 },
  haze: { seed: 21, top: "#a7c1e2", bot: "#f2f5fa", cover: 0.46 },
  deep: { seed: 13, top: "#5383bf", bot: "#c6d6ea", cover: 0.58 },
} satisfies Record<string, SkyPreset>;

type RGB = [number, number, number];

function makeNoise(seed: number) {
  const h = (i: number, j: number) => {
    const s = Math.sin(i * 127.1 + j * 311.7 + seed * 74.7) * 43758.5453;
    return s - Math.floor(s);
  };
  const sm = (t: number) => t * t * (3 - 2 * t);
  const v = (x: number, y: number) => {
    const i = Math.floor(x), j = Math.floor(y);
    const fx = sm(x - i), fy = sm(y - j);
    const a = h(i, j), b = h(i + 1, j), c = h(i, j + 1), d = h(i + 1, j + 1);
    return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
  };
  return (x: number, y: number, oct = 5) => {
    let s = 0, amp = 0.5, f = 1, n = 0;
    for (let k = 0; k < oct; k++) {
      s += amp * v(x * f, y * f);
      n += amp;
      amp *= 0.5;
      f *= 2.03;
    }
    return s / n;
  };
}

const rng = (seed: number) => () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const hex = (c: string): RGB => [
  parseInt(c.slice(1, 3), 16),
  parseInt(c.slice(3, 5), 16),
  parseInt(c.slice(5, 7), 16),
];
const mix = (a: RGB, b: RGB, t: number): RGB => [
  a[0] + (b[0] - a[0]) * t,
  a[1] + (b[1] - a[1]) * t,
  a[2] + (b[2] - a[2]) * t,
];
const ss = (e0: number, e1: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - e0) / (e1 - e0)));
  return t * t * (3 - 2 * t);
};

const WHITE: RGB = [252, 253, 255];
const HAZE = hex("#dfe5f0");
const EDGE = hex("#4a5268");
const FRINGE_PINK: RGB = [235, 120, 170];
const FRINGE_CYAN: RGB = [110, 200, 235];

export type SkyPixels = { w: number; h: number; pixels: Uint8ClampedArray<ArrayBuffer> };

/** The sky for `p` at 1/3 of the given CSS size, as RGBA pixels. Pure
 * computation, so it runs in a worker as well as on the main thread. */
export function renderSky(cssW: number, cssH: number, p: SkyPreset): SkyPixels {
  const k = 3;
  const w = Math.max(2, Math.round(cssW / k));
  const hgt = Math.max(2, Math.round(cssH / k));
  const d = new Uint8ClampedArray(w * hgt * 4);
  const n = makeNoise(p.seed), r = rng(p.seed * 31 + 7);
  const top = hex(p.top), bot = hex(p.bot);
  const sc = 1 / 70;
  // 0 = sky, 1 = haze, 2 = white cloud
  const band = new Uint8Array(w * hgt);
  const base = new Float32Array(w * hgt * 3);

  for (let y = 0; y < hgt; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const wx = x * sc + n(x * sc * 0.5, y * sc * 0.5, 3) * 2.2;
      const v = n(wx * 0.7, y * sc * 1.6);
      let c = mix(top, bot, Math.pow(y / hgt, 0.85));
      c = mix(c, WHITE, ss(p.cover - 0.14, p.cover + 0.2, v) * 0.75);
      const b = v > p.cover + 0.06 ? 2 : v > p.cover ? 1 : 0;
      band[i] = b;
      base.set(b === 2 ? WHITE : b === 1 ? mix(c, HAZE, 0.75) : c, i * 3);
    }
  }

  for (let y = 0; y < hgt; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x, o = i * 4;
      let c: RGB = [base[i * 3], base[i * 3 + 1], base[i * 3 + 2]];
      const b = band[i];
      const bR = x + 1 < w ? band[i + 1] : b;
      const bD = y + 1 < hgt ? band[i + w] : b;
      // Dark outline round white areas, with a slight pink/cyan colour fringe.
      if ((b === 2) !== (bR === 2) || (b === 2) !== (bD === 2)) c = EDGE;
      else if (x + 1 < w && (band[i + 1] === 2) !== (b === 2)) c = mix(c, FRINGE_PINK, 0.4);
      else if (x > 0 && (band[i - 1] === 2) !== (b === 2)) c = mix(c, FRINGE_CYAN, 0.4);
      const grain = (r() - 0.5) * 10;
      d[o] = c[0] + grain;
      d[o + 1] = c[1] + grain;
      d[o + 2] = c[2] + grain;
      d[o + 3] = 255;
    }
  }
  return { w, h: hgt, pixels: d };
}

function putSky(canvas: HTMLCanvasElement, sky: SkyPixels) {
  canvas.width = sky.w;
  canvas.height = sky.h;
  canvas.getContext("2d")?.putImageData(new ImageData(sky.pixels, sky.w, sky.h), 0, 0);
}

/** Paint `p` into `canvas` on the main thread. The fallback when there is no
 * worker; the page uses `paintSkyInWorker`. */
export function paintSky(canvas: HTMLCanvasElement, cssW: number, cssH: number, p: SkyPreset) {
  putSky(canvas, renderSky(cssW, cssH, p));
}

type Reply = { id: number } & SkyPixels;

let worker: Worker | null | undefined; // undefined: not started; null: unusable
let nextId = 0;
const waiting = new Map<number, { canvas: HTMLCanvasElement; ask: () => void }>();
const latest = new WeakMap<HTMLCanvasElement, number>();

function startWorker(): Worker | null {
  if (worker !== undefined) return worker;
  if (typeof Worker === "undefined") return (worker = null);
  try {
    const w = new Worker(new URL("./sky.worker.ts", import.meta.url), { type: "module" });
    w.onmessage = (e: MessageEvent<Reply>) => {
      const job = waiting.get(e.data.id);
      waiting.delete(e.data.id);
      // Only the newest ask for a canvas counts: the section may have resized.
      if (job && latest.get(job.canvas) === e.data.id) putSky(job.canvas, e.data);
    };
    w.onerror = () => {
      // A browser that can't run it: do what is waiting here, and from now on.
      worker = null;
      for (const job of waiting.values()) job.ask();
      waiting.clear();
    };
    return (worker = w);
  } catch {
    return (worker = null);
  }
}

/** Like `paintSky`, but computed off the main thread. The canvas stays empty
 * (the section's own colour shows) until the pixels arrive. */
export function paintSkyInWorker(
  canvas: HTMLCanvasElement,
  cssW: number,
  cssH: number,
  preset: SkyPreset,
) {
  const sync = () => paintSky(canvas, cssW, cssH, preset);
  const w = startWorker();
  if (!w) return sync();
  const id = ++nextId;
  latest.set(canvas, id);
  waiting.set(id, { canvas, ask: sync });
  w.postMessage({ id, cssW, cssH, preset });
}
