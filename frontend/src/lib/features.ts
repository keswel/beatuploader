import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/target";

/** The build's feature flags, fixed when the desktop shell is built
 * (desktop/features.json). A feature is off until the flags have loaded, and
 * always off on the website. */
export function useFeature(name: string): boolean {
  const { data } = useQuery({
    queryKey: ["features"],
    queryFn: api.features,
    enabled: IS_DESKTOP,
    staleTime: Infinity, // can't change while the app runs
  });
  return data?.[name] ?? false;
}
