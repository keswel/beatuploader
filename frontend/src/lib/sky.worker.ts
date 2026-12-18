import { renderSky, type SkyPreset } from "@/lib/collage-sky";

// Computes a sky off the page's main thread (see collage-sky.ts).
self.onmessage = (e: MessageEvent<{ id: number; cssW: number; cssH: number; preset: SkyPreset }>) => {
  const { id, cssW, cssH, preset } = e.data;
  const sky = renderSky(cssW, cssH, preset);
  self.postMessage({ id, ...sky }, { transfer: [sky.pixels.buffer] });
};
