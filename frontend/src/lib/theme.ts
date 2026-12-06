import { useSyncExternalStore } from "react";

/**
 * Light / dark mode for the desktop app. An explicit choice is remembered;
 * until the producer makes one, the app follows Windows' setting. The theme
 * lives on <html data-theme>, which index.css keys its tokens off.
 */
export type Theme = "light" | "dark";

const STORAGE_KEY = "beatuploader.theme";
const EVENT = "beatuploader:theme";
const media = () => window.matchMedia("(prefers-color-scheme: light)");

function stored(): Theme | null {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === "light" || v === "dark" ? v : null;
  } catch {
    return null;
  }
}

function apply(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  window.dispatchEvent(new Event(EVENT));
}

/** Call once before the first render, so the page never flashes the wrong theme. */
export function initTheme() {
  apply(stored() ?? (media().matches ? "light" : "dark"));
  media().addEventListener("change", (e) => {
    if (!stored()) apply(e.matches ? "light" : "dark");
  });
}

export function setTheme(theme: Theme) {
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // Storage blocked: the choice still applies until the app restarts.
  }
  apply(theme);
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
