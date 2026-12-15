import {
  UploadCloud,
  Music2,
  TrendingUp,
  Headphones,
  ArrowUpRight,
  Loader2,
} from "lucide-react";
import { AnimatePresence } from "motion/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/page-header";
import { LoadError } from "@/components/load-error";
import { UploadJobRow } from "@/components/upload-job-row";
import { Stagger, StaggerItem, FadeUp } from "@/components/motion";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { UploadOut } from "@/lib/types";
import { visiblePlatforms } from "@/lib/platforms";
import { SHOW_UNFINISHED } from "@/lib/target";

export function OverviewPage() {
  const qc = useQueryClient();
  const {
    data: uploadsData,
    isLoading: uploadsLoading,
    isError: uploadsError,
    isFetching: uploadsFetching,
    refetch: refetchUploads,
  } = useQuery({
    queryKey: ["uploads"],
    queryFn: api.uploads.list,
    // Poll while a job runs so a retry started here shows its progress.
    refetchInterval: (q) => {
      const items = q.state.data as UploadOut[] | undefined;
      const active = items?.some(
        (j) => j.status === "queued" || j.status === "uploading",
      );
      return active ? 2000 : false;
    },
  });
  const running = uploadsData?.some((j) => j.status === "queued" || j.status === "uploading");
  // Counted over every row (the lists are capped). Fetched afresh on each
  // visit and while a job runs, since uploads made elsewhere change them.
  const {
    data: counts,
    isLoading: countsLoading,
    isError: countsError,
  } = useQuery({
    queryKey: ["stats"],
    queryFn: api.stats,
    staleTime: 0,
    refetchInterval: running ? 2000 : false,
  });
  const {
    data: platformsData,
    isLoading: platformsLoading,
    isError: platformsError,
  } = useQuery({
    queryKey: ["platforms"],
    queryFn: api.platforms.list,
  });

  const deleteUpload = useMutation({
    mutationFn: api.uploads.delete,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["uploads"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
  });
  const retryUpload = useMutation({
    mutationFn: api.uploads.retry,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  // Failed means nothing to show. A failed refresh keeps the last data (the
  // upload list polls while a job runs), so it doesn't count.
  const uploadsFailed = uploadsError && !uploadsData;
  const countsFailed = countsError && !counts;
  const platformsFailed = platformsError && !platformsData;
  const uploads = uploadsData ?? [];

  const isLoading = uploadsLoading || countsLoading || platformsLoading;
  const platforms = visiblePlatforms(platformsData ?? []);

  const connectedCount = platforms.filter((p) => p.status === "connected").length;
  const pendingPlatforms = platforms.filter((p) => p.status !== "connected").length;
  const totalPlays = counts?.plays ?? 0;
  const uploadsThisWeek = counts?.uploads_this_week ?? 0;
  const drafts = counts?.drafts ?? 0;
  const recent = uploads.slice(0, 10);

  // A stat whose data didn't load says so; its zero would be made up.
  const allStats = [
    {
      label: "Total uploads",
      failed: countsFailed,
      value: (counts?.uploads ?? 0).toLocaleString(),
      change: uploadsThisWeek > 0 ? `+${uploadsThisWeek} this week` : "—",
      trend: uploadsThisWeek > 0 ? "up" : "neutral",
      icon: UploadCloud,
    },
    {
      label: "Beats in library",
      failed: countsFailed,
      value: (counts?.beats ?? 0).toLocaleString(),
      change: drafts > 0 ? `${drafts} drafts` : "All released",
      trend: "neutral",
      icon: Music2,
    },
    {
      label: "Total plays",
      failed: countsFailed,
      value: totalPlays >= 1000 ? `${(totalPlays / 1000).toFixed(1)}K` : totalPlays.toString(),
      change: totalPlays > 0 ? "Across all platforms" : "No plays yet",
      trend: "neutral",
      icon: Headphones,
    },
    {
      label: "Connected platforms",
      failed: platformsFailed,
      value: `${connectedCount} / ${platforms.length}`,
      change: pendingPlatforms > 0 ? `${pendingPlatforms} to set up` : "Fully connected",
      trend: "neutral",
      icon: TrendingUp,
    },
  ];
  // Play counts aren't fetched from any platform yet, so they're always 0.
  const stats = SHOW_UNFINISHED
    ? allStats
    : allStats.filter((s) => s.label !== "Total plays");

  return (
    <>
      <PageHeader
        title="Overview"
        description="Your release pipeline at a glance."
        actions={
          <>
            {SHOW_UNFINISHED && (
              <Button variant="outline" size="sm">
                Export report
              </Button>
            )}
            <Button asChild size="sm">
              <Link to="/upload">
                <UploadCloud className="h-4 w-4" />
                New upload
              </Link>
            </Button>
          </>
        }
      />

      <Stagger
        className={cn(
          "grid gap-4 grid-cols-1 sm:grid-cols-2 mb-8",
          stats.length === 4 ? "lg:grid-cols-4" : "lg:grid-cols-3",
        )}
      >
        {stats.map((stat) => {
          const Icon = stat.icon;
          return (
            <StaggerItem key={stat.label}>
              <Card interactive className="relative overflow-hidden">
                <CardContent className="p-5">
                  <div className="flex items-start justify-between">
                    <div className="text-xs font-medium uppercase tracking-wider text-zinc-500">
                      {stat.label}
                    </div>
                    <Icon className="h-4 w-4 text-zinc-600" />
                  </div>
                  <div className="mt-3 text-3xl font-semibold tracking-tight tabular-nums">
                    {isLoading || stat.failed ? (
                      <span className="text-zinc-700">—</span>
                    ) : (
                      stat.value
                    )}
                  </div>
                  <div className="mt-1 flex items-center gap-1 text-xs">
                    {stat.failed ? (
                      <span className="text-red-300">Couldn't load</span>
                    ) : (
                      <>
                        {stat.trend === "up" && (
                          <ArrowUpRight className="h-3 w-3 text-emerald-400" />
                        )}
                        <span
                          className={
                            stat.trend === "up" ? "text-emerald-400" : "text-zinc-500"
                          }
                        >
                          {stat.change}
                        </span>
                      </>
                    )}
                  </div>
                </CardContent>
              </Card>
            </StaggerItem>
          );
        })}
      </Stagger>

      <FadeUp delay={0.15} className="grid gap-4 grid-cols-1 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Recent activity</CardTitle>
              <CardDescription>Latest uploads across all platforms</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm" className="text-zinc-400">
              <Link to="/library">View all</Link>
            </Button>
          </CardHeader>
          <CardContent className="px-0 pb-0">
            {uploadsLoading && (
              <div className="flex justify-center py-8">
                <Loader2 className="h-5 w-5 text-zinc-500 animate-spin" />
              </div>
            )}

            {uploadsFailed && (
              <LoadError
                what="your uploads"
                onRetry={() => void refetchUploads()}
                retrying={uploadsFetching}
              />
            )}

            {!uploadsLoading && !uploadsFailed && recent.length === 0 && (
              <div className="px-6 py-12 text-center">
                <UploadCloud className="h-8 w-8 text-zinc-700 mx-auto mb-3" />
                <div className="text-sm font-medium text-zinc-300">
                  No uploads yet
                </div>
                <div className="mt-1 text-xs text-zinc-500">
                  Push your first beat to get started.
                </div>
                <Button asChild size="sm" className="mt-4">
                  <Link to="/upload">Upload a beat</Link>
                </Button>
              </div>
            )}

            <div className="divide-y divide-zinc-800/60">
              <AnimatePresence initial={false}>
                {recent.map((job) => (
                  <UploadJobRow
                    key={job.id}
                    job={job}
                    onRemove={() => deleteUpload.mutate(job.id)}
                    onRetry={() => retryUpload.mutate(job.id)}
                    retrying={
                      retryUpload.isPending && retryUpload.variables === job.id
                    }
                  />
                ))}
              </AnimatePresence>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Quick actions</CardTitle>
            <CardDescription>Jump straight back into work</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {!SHOW_UNFINISHED && (
              <Link
                to="/upload"
                className="block w-full text-left p-3 rounded-xl bg-sunken shadow-pressed hover:outline-2 hover:outline-lilac/40 transition-[outline-color] group"
              >
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-sm font-medium">Upload a beat</div>
                    <div className="text-xs text-zinc-500 mt-0.5">
                      To every connected platform at once
                    </div>
                  </div>
                  <ArrowUpRight className="h-4 w-4 text-zinc-600 group-hover:text-zinc-300 transition-colors" />
                </div>
              </Link>
            )}
            {SHOW_UNFINISHED && (
            <>
            <button className="w-full text-left p-3 rounded-xl bg-sunken shadow-pressed hover:outline-2 hover:outline-lilac/40 transition-[outline-color] group">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-medium">Watch FL Studio folder</div>
                  <div className="text-xs text-zinc-500 mt-0.5">
                    Auto-detect new exports
                  </div>
                </div>
                <Badge variant="outline" className="text-[10px]">
                  Coming soon
                </Badge>
              </div>
            </button>
            <Link
              to="/upload"
              className="block w-full text-left p-3 rounded-xl bg-sunken shadow-pressed hover:outline-2 hover:outline-lilac/40 transition-[outline-color] group"
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-medium">Bulk upload</div>
                  <div className="text-xs text-zinc-500 mt-0.5">
                    Push 10+ beats at once
                  </div>
                </div>
                <ArrowUpRight className="h-4 w-4 text-zinc-600 group-hover:text-zinc-300 transition-colors" />
              </div>
            </Link>
            <button className="w-full text-left p-3 rounded-xl bg-sunken shadow-pressed hover:outline-2 hover:outline-lilac/40 transition-[outline-color] group">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-medium">Schedule release</div>
                  <div className="text-xs text-zinc-500 mt-0.5">Drop at a specific time</div>
                </div>
                <ArrowUpRight className="h-4 w-4 text-zinc-600 group-hover:text-zinc-300 transition-colors" />
              </div>
            </button>
            </>
            )}
            <Link
              to="/platforms"
              className="block w-full text-left p-3 rounded-xl bg-sunken shadow-pressed hover:outline-2 hover:outline-lilac/40 transition-[outline-color] group"
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-medium">Connect a platform</div>
                  <div className="text-xs text-zinc-500 mt-0.5">
                    {platformsFailed
                      ? "Couldn't check your platforms"
                      : pendingPlatforms > 0
                        ? `${pendingPlatforms} not connected yet`
                        : "Everything's connected"}
                  </div>
                </div>
                <ArrowUpRight className="h-4 w-4 text-zinc-600 group-hover:text-zinc-300 transition-colors" />
              </div>
            </Link>
          </CardContent>
        </Card>
      </FadeUp>
    </>
  );
}
