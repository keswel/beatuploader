import { SHOW_UNFINISHED } from "@/lib/target";
import type { PlatformOut } from "@/lib/types";

/**
 * The platforms the producer gets to see and count. Pages list, count and
 * offer only these, so a platform this build can't connect ("Coming soon")
 * never shows up as missing. Keep every page on this one rule.
 */
export function visiblePlatforms(platforms: PlatformOut[]): PlatformOut[] {
  return SHOW_UNFINISHED ? platforms : platforms.filter((p) => p.configured !== false);
}
