import {
  Youtube,
  Music,
  Cloud,
  Disc,
  CheckCircle2,
  AlertCircle,
  ExternalLink,
  Settings2,
  Loader2,
} from "lucide-react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { LoadError } from "@/components/load-error";
import { PageHeader } from "@/components/page-header";
import { Stagger, StaggerItem } from "@/components/motion";
import { cn } from "@/lib/utils";
import { api } from "@/lib/api";
import type { PlatformOut, PlatformProvider } from "@/lib/types";
import { platformErrorText, useConnectPlatform } from "@/components/connect-platform";
import { visiblePlatforms } from "@/lib/platforms";
import { SHOW_UNFINISHED } from "@/lib/target";

interface PresentationMeta {
  description: string;
  icon: React.ElementType;
  method: "API" | "Headless" | "OAuth";
  displayName: string;
}

const presentation: Record<PlatformProvider, PresentationMeta> = {
  youtube: {
    displayName: "YouTube",
    description:
      "Uploads your beat to your channel as a private video. While Google reviews Beatuploader, YouTube keeps uploads private; publish them in YouTube Studio.",
    icon: Youtube,
    method: "OAuth",
  },
  soundcloud: {
    displayName: "SoundCloud",
    description: "OAuth 2.1 — uploads and metadata",
    icon: Cloud,
    method: "OAuth",
  },
  beatstars: {
    displayName: "BeatStars",
    description: "Publishes your beat with your licenses and prices",
    icon: Disc,
    method: "Headless",
  },
  spotify: {
    displayName: "Spotify",
    description: "Via DistroKid relay — splits & royalties",
    icon: Music,
    method: "API",
  },
  audiomack: {
    displayName: "Audiomack",
    description: "OAuth 2.0 — uploads, plays, royalties",
    icon: Music,
    method: "OAuth",
  },
  bandcamp: {
    displayName: "Bandcamp",
    description: "Headless — direct sales and downloads",
    icon: Disc,
    method: "Headless",
  },
};

const statusMap = {
  connected: {
    label: "Connected",
    badge: "success" as const,
    icon: CheckCircle2,
    iconClass: "text-emerald-400",
  },
  disconnected: {
    label: "Not connected",
    badge: "outline" as const,
    icon: AlertCircle,
    iconClass: "text-zinc-500",
  },
  error: {
    label: "Reauth needed",
    badge: "warning" as const,
    icon: AlertCircle,
    iconClass: "text-amber-400",
  },
};

export function PlatformsPage() {
  const qc = useQueryClient();

  const { data, isLoading, error, isFetching, refetch } = useQuery({
    queryKey: ["platforms"],
    queryFn: api.platforms.list,
  });

  const disconnect = useMutation({
    mutationFn: (provider: PlatformProvider) => api.platforms.disconnect(provider),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["platforms"] }),
  });

  return (
    <>
      <PageHeader
        title="Platforms"
        description="Connect your accounts once. Every upload then goes to all of them."
        actions={
          SHOW_UNFINISHED && (
            <Button variant="outline" size="sm">
              Request integration
            </Button>
          )
        }
      />

      {isLoading && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-5 w-5 text-zinc-500 animate-spin" />
        </div>
      )}

      {error && !data && (
        <Card>
          <LoadError what="your platforms" onRetry={() => void refetch()} retrying={isFetching} />
        </Card>
      )}

      {data && (
        <Stagger
          stagger={0.05}
          className="grid gap-4 grid-cols-1 md:grid-cols-2 lg:grid-cols-3"
        >
          {visiblePlatforms(data).map((p) => (
            <StaggerItem key={p.provider}>
              <PlatformCard
                platform={p}
                onDisconnect={() => disconnect.mutate(p.provider)}
                disconnecting={disconnect.isPending && disconnect.variables === p.provider}
                disconnectError={
                  disconnect.isError && disconnect.variables === p.provider
                    ? platformErrorText(
                        "disconnect",
                        presentation[p.provider].displayName,
                        disconnect.error,
                      )
                    : null
                }
              />
            </StaggerItem>
          ))}
        </Stagger>
      )}
    </>
  );
}

interface PlatformCardProps {
  platform: PlatformOut;
  onDisconnect: () => void;
  disconnecting: boolean;
  disconnectError: string | null;
}

function PlatformCard({
  platform,
  onDisconnect,
  disconnecting,
  disconnectError,
}: PlatformCardProps) {
  const meta = presentation[platform.provider];
  const status = statusMap[platform.status];
  const Icon = meta.icon;
  const StatusIcon = status.icon;
  // Only "coming soon" when the backend EXPLICITLY reports not-configured.
  // Treat a missing flag (older backend / deploy lag) as available, so we never
  // hide a working platform like YouTube.
  const comingSoon = platform.configured === false;

  const { connect, connecting, error: connectError, dialogs } = useConnectPlatform(platform);
  const actionError = disconnectError ?? connectError;
  const handleConnect = () => {
    if (!comingSoon) void connect();
  };

  return (
    <Card interactive className="relative overflow-hidden group h-full flex flex-col">
      <CardContent className="relative p-5 flex flex-1 flex-col">
        <div className="flex items-start justify-between mb-4">
          <div className="h-10 w-10 rounded-xl bg-sunken shadow-pressed flex items-center justify-center">
            <Icon className="h-5 w-5 text-zinc-200" />
          </div>
          {comingSoon ? (
            <Badge variant="outline" className="gap-1 text-zinc-400">
              Coming soon
            </Badge>
          ) : (
            <Badge variant={status.badge} className="gap-1">
              <StatusIcon className={cn("h-2.5 w-2.5", status.iconClass)} />
              {status.label}
            </Badge>
          )}
        </div>

        <div className="text-base font-semibold tracking-tight">{meta.displayName}</div>
        {/* Grows, so the details and buttons below sit at the bottom, at the
            same height on every card whatever the description's length. */}
        <div className="mt-1 flex-1 text-xs text-zinc-500 leading-relaxed">{meta.description}</div>

        {(SHOW_UNFINISHED || platform.account_label || platform.last_error) && (
          <div className="mt-4 pt-4 border-t border-zinc-800/60 space-y-2">
            {SHOW_UNFINISHED && (
              <div className="flex items-center justify-between text-xs">
                <span className="text-zinc-500">Method</span>
                <span className="font-mono text-zinc-300">{meta.method}</span>
              </div>
            )}
            {platform.account_label && (
              <div className="flex items-center justify-between text-xs">
                <span className="text-zinc-500">Account</span>
                <span className="text-zinc-300 truncate ml-2">{platform.account_label}</span>
              </div>
            )}
            {platform.last_error && (
              <div className="flex items-center justify-between text-xs">
                <span className="text-zinc-500">Last error</span>
                <span className="text-amber-300 truncate ml-2">{platform.last_error}</span>
              </div>
            )}
          </div>
        )}

        {actionError && (
          <p role="alert" className="pt-4 flex items-start gap-1.5 text-xs text-red-300">
            <AlertCircle className="mt-px h-3.5 w-3.5 shrink-0" />
            {actionError}
          </p>
        )}
        <div className="pt-4 flex items-center gap-2">
          {comingSoon && (
            <Button size="sm" className="flex-1" disabled>
              Coming soon
            </Button>
          )}
          {!comingSoon && platform.status === "connected" && !SHOW_UNFINISHED && (
            <Button
              variant="secondary"
              size="sm"
              className="flex-1"
              onClick={onDisconnect}
              disabled={disconnecting}
            >
              {disconnecting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Disconnect"}
            </Button>
          )}
          {!comingSoon && platform.status === "connected" && SHOW_UNFINISHED && (
            <>
              <Button variant="secondary" size="sm" className="flex-1">
                <Settings2 className="h-3.5 w-3.5" />
                Configure
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8"
                onClick={onDisconnect}
                disabled={disconnecting}
              >
                {disconnecting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ExternalLink className="h-3.5 w-3.5" />
                )}
              </Button>
            </>
          )}
          {!comingSoon && platform.status === "disconnected" && (
            <Button size="sm" className="flex-1" onClick={handleConnect} disabled={connecting}>
              {connecting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Connect"}
            </Button>
          )}
          {!comingSoon && platform.status === "error" && (
            <Button
              variant="secondary"
              size="sm"
              className="flex-1"
              onClick={handleConnect}
              disabled={connecting}
            >
              {connecting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Reauthorize"}
            </Button>
          )}
        </div>
      </CardContent>
      {dialogs}
    </Card>
  );
}
