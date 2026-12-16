import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SHOW_UNFINISHED } from "@/lib/target";
import type { PlatformOut } from "@/lib/types";

/**
 * The platforms the producer gets to see and count. Pages list, count and
 * offer only these, so a platform this build can't connect ("Coming soon")
 * never shows up as missing (#71).
 */
function visiblePlatforms(platforms: PlatformOut[]): PlatformOut[] {
  return SHOW_UNFINISHED ? platforms : platforms.filter((p) => p.configured !== false);
}

/**
 * The platforms list every page uses, already narrowed to the visible ones.
 * It's the only way to the list (ESLint refuses `api.platforms.list`
 * elsewhere), so no page can count a platform the others hide.
 */
export function usePlatforms() {
  return useQuery({ queryKey: ["platforms"], queryFn: api.platforms.list, select: visiblePlatforms });
}
