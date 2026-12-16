import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import {
  Music2,
  MoreHorizontal,
  Search,
  Filter,
  Download,
  CheckCircle2,
  AlertCircle,
  Clock,
  MinusCircle,
  Loader2,
} from "lucide-react";
import { CoverThumb } from "@/components/cover-thumb";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { LoadError } from "@/components/load-error";
import { PageHeader } from "@/components/page-header";
import { cn, formatDate } from "@/lib/utils";
import { fieldClass } from "@/components/ui/input";
import { api } from "@/lib/api";
import { YOUTUBE_TAGS_MAX_CHARS } from "@/lib/limits";
import type { BeatPlatformStatus, PlatformProvider } from "@/lib/types";
import { SHOW_UNFINISHED } from "@/lib/target";

const platformLabels: Record<PlatformProvider, string> = {
  beatstars: "BS",
  youtube: "YT",
  soundcloud: "SC",
  spotify: "SP",
  audiomack: "AM",
  bandcamp: "BC",
};

const PAGE_SIZE = 50;

const visibleProviders: PlatformProvider[] = SHOW_UNFINISHED
  ? ["beatstars", "youtube", "soundcloud", "spotify"]
  : ["beatstars", "youtube"];

function StatusDot({ status }: { status: BeatPlatformStatus }) {
  const map = {
    live: { Icon: CheckCircle2, className: "text-emerald-400" },
    uploading: { Icon: Clock, className: "text-amber-400 animate-pulse" },
    failed: { Icon: AlertCircle, className: "text-red-400" },
    none: { Icon: MinusCircle, className: "text-zinc-700" },
  };
  const { Icon, className } = map[status];
  return <Icon className={cn("h-3.5 w-3.5", className)} />;
}

export function LibraryPage() {
  const [query, setQuery] = useState("");
  const {
    data,
    isLoading,
    error,
    isFetching,
    refetch,
    fetchNextPage,
    isFetchingNextPage,
    isFetchNextPageError,
  } = useInfiniteQuery({
    queryKey: ["library", query],
    queryFn: ({ pageParam }) =>
      api.library.list({ q: query || undefined, limit: PAGE_SIZE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (_last, pages) => pages.length * PAGE_SIZE,
  });
  // The list comes a page at a time; the count is the real total, and says
  // whether there's more to load.
  const { data: count } = useQuery({
    queryKey: ["library-count", query],
    queryFn: () => api.library.count(query || undefined),
  });
  // Failed means nothing to show; a failed refresh or "Load more" keeps the
  // last list.
  const failed = !!error && !data;

  const beats = data?.pages.flat() ?? [];
  const hasMore = count !== undefined && beats.length < count.total;

  return (
    <>
      <PageHeader
        title="Library"
        description="Every beat you've shipped, across every platform."
        actions={
          SHOW_UNFINISHED && (
            <Button variant="outline" size="sm">
              <Download className="h-4 w-4" />
              Export CSV
            </Button>
          )
        }
      />

      <Card>
        <CardContent className="p-0">
          <div className="flex items-center gap-3 px-5 py-3.5 border-b border-zinc-800/60">
            <div className="relative flex-1 max-w-sm">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-zinc-500 pointer-events-none" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                // The API's own limit: the longest text a search can match.
                maxLength={YOUTUBE_TAGS_MAX_CHARS}
                placeholder="Search title or tag..."
                className={cn("w-full h-9 pl-9 pr-3", fieldClass)}
              />
            </div>
            {SHOW_UNFINISHED && (
              <Button variant="outline" size="sm">
                <Filter className="h-3.5 w-3.5" />
                Filter
              </Button>
            )}
            {count && (
              <div className="ml-auto text-xs text-zinc-500 tabular-nums">
                {count.total} {count.total === 1 ? "beat" : "beats"}
              </div>
            )}
          </div>

          {isLoading && (
            <div className="flex justify-center py-12">
              <Loader2 className="h-5 w-5 text-zinc-500 animate-spin" />
            </div>
          )}

          {failed && (
            <LoadError what="your library" onRetry={() => void refetch()} retrying={isFetching} />
          )}

          {!isLoading && !failed && beats.length === 0 && (
            <div className="px-5 py-16 text-center">
              <Music2 className="h-8 w-8 text-zinc-700 mx-auto mb-3" />
              {query ? (
                // Nothing matched the search: the producer may well have beats.
                <>
                  <div className="text-sm font-medium text-zinc-300">No beats match “{query}”</div>
                  <div className="mt-1 text-xs text-zinc-500">Search looks at titles and tags.</div>
                </>
              ) : (
                <>
                  <div className="text-sm font-medium text-zinc-300">No beats yet</div>
                  <div className="mt-1 text-xs text-zinc-500">
                    Upload your first beat to start your library.
                  </div>
                </>
              )}
            </div>
          )}

          {!isLoading && !failed && beats.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase tracking-wider text-zinc-500 border-b border-zinc-800/60">
                    <th className="font-medium px-5 py-3">Title</th>
                    <th className="font-medium px-3 py-3">BPM</th>
                    <th className="font-medium px-3 py-3">Key</th>
                    <th className="font-medium px-3 py-3">Tags</th>
                    <th className="font-medium px-3 py-3">Platforms</th>
                    {SHOW_UNFINISHED && (
                      <th className="font-medium px-3 py-3 text-right">Plays</th>
                    )}
                    <th className="font-medium px-3 py-3">Released</th>
                    {SHOW_UNFINISHED && <th className="px-3 py-3"></th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800/60">
                  {beats.map((beat, i) => (
                    <motion.tr
                      key={beat.id}
                      initial={{ opacity: 0, y: 4 }}
                      animate={{ opacity: 1, y: 0 }}
                      // Per page, so loaded-more rows don't wait for the earlier ones.
                      transition={{ delay: (i % PAGE_SIZE) * 0.025, duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
                      className="hover:bg-zinc-900/30 transition-colors duration-200"
                    >
                      <td className="px-5 py-3">
                        <div className="flex items-center gap-3">
                          <CoverThumb uploadId={beat.artwork_upload_id} alt={beat.title} />
                          <span className="font-medium">{beat.title}</span>
                        </div>
                      </td>
                      <td className="px-3 py-3 text-zinc-400 tabular-nums">
                        {beat.bpm ?? "—"}
                      </td>
                      <td className="px-3 py-3 text-zinc-400 font-mono text-xs">
                        {beat.music_key ?? "—"}
                      </td>
                      <td className="px-3 py-3">
                        <div className="flex flex-wrap gap-1">
                          {beat.tags.slice(0, 2).map((tag) => (
                            <Badge key={tag} variant="secondary" className="text-[10px]">
                              {tag}
                            </Badge>
                          ))}
                          {beat.tags.length > 2 && (
                            <span className="text-[10px] text-zinc-500 self-center">
                              +{beat.tags.length - 2}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        <div className="flex items-center gap-2">
                          {visibleProviders.map((p) => (
                            <div key={p} className="flex flex-col items-center gap-0.5">
                              <StatusDot status={beat.platform_statuses[p] ?? "none"} />
                              <span className="text-[9px] text-zinc-600 font-medium">
                                {platformLabels[p]}
                              </span>
                            </div>
                          ))}
                        </div>
                      </td>
                      {SHOW_UNFINISHED && (
                        <td className="px-3 py-3 text-right tabular-nums">
                          {beat.plays.toLocaleString()}
                        </td>
                      )}
                      <td className="px-3 py-3 text-zinc-400">
                        {beat.released_at ? formatDate(beat.released_at) : "—"}
                      </td>
                      {SHOW_UNFINISHED && (
                        <td className="px-3 py-3">
                          <Button variant="ghost" size="icon" className="h-7 w-7">
                            <MoreHorizontal className="h-3.5 w-3.5" />
                          </Button>
                        </td>
                      )}
                    </motion.tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {!isLoading && !failed && hasMore && (
            <div className="flex flex-col items-center gap-2 px-5 py-4 border-t border-zinc-800/60">
              {isFetchNextPageError ? (
                <LoadError
                  compact
                  what="more beats"
                  onRetry={() => void fetchNextPage()}
                  retrying={isFetchingNextPage}
                />
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void fetchNextPage()}
                  disabled={isFetchingNextPage}
                >
                  {isFetchingNextPage ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Load more"}
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </>
  );
}
