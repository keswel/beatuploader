import { useSyncExternalStore } from "react";

import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/target";

/**
 * Light / dark mode for the desktop app. An explicit choice is remembered;
 * until the producer makes one, the app follows Windows' setting. The theme
 * lives on <html data-theme>, which index.css keys its tokens off.
 *
 * The choice is saved by the local backend, not localStorage: the app gets a
 * new port (so a new, empty localStorage) every launch. The backend injects
 * it into index.html, so the first paint is already in the right theme.
 */
export type Theme = "light" | "dark";

const EVENT = "beatuploader:theme";
const media = () => window.matchMedia("(prefers-color-scheme: light)");

// Gated so the website's build-time prerender, which has no `document`, can load this module.
const injected = IS_DESKTOP
  ? document.querySelector<HTMLMetaElement>('meta[name="beatuploader-theme"]')?.content
  : undefined;
let choice: Theme | null = injected === "light" || injected === "dark" ? injected : null;

function apply(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  window.dispatchEvent(new Event(EVENT));
}

/** Call once before the first render, so the page never flashes the wrong theme. */
export function initTheme() {
  apply(choice ?? (media().matches ? "light" : "dark"));
  media().addEventListener("change", (e) => {
    if (!choice) apply(e.matches ? "light" : "dark");
  });
}

export function setTheme(theme: Theme) {
  choice = theme;
  apply(theme);
  api.prefs.update({ theme }).catch(() => {
    // Not saved: the choice still applies until the app restarts.
  });
}

/** Take on a theme chosen elsewhere (the FL companion's windows follow the
 * main window's choice), without saving it again. null follows Windows. */
export function followTheme(theme: Theme | null) {
  if (theme === choice) return;
  choice = theme;
  apply(theme ?? (media().matches ? "light" : "dark"));
}

function subscribe(onChange: () => void) {
  window.addEventListener(EVENT, onChange);
  return () => window.removeEventListener(EVENT, onChange);
}

const current = (): Theme =>
  document.documentElement.dataset.theme === "light" ? "light" : "dark";

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, current);
}
