import { Loader2 } from "lucide-react";
import { AddFriend, FriendRow, Problem, SharingSetup, TrackList } from "@/components/collab";
import { LoadError } from "@/components/load-error";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { api } from "@/lib/api";
import { useCollab, useCollabAction } from "@/lib/collab";

export function FriendsPage() {
  const { data, isError, isFetching, refetch } = useCollab(true);
  const reconnect = useCollabAction();
  const turnOff = useCollabAction();

  return (
    <>
      <PageHeader
        title="Friends"
        description="Work on tracks together. Share one from the bubble in FL Studio."
      />
      {!data ? (
        <Card>
          {isError ? (
            <LoadError what="your friends" onRetry={() => void refetch()} retrying={isFetching} />
          ) : (
            <div className="flex justify-center py-12">
              <Loader2 className="h-5 w-5 animate-spin text-zinc-500" />
            </div>
          )}
        </Card>
      ) : !data.enabled ? (
        <Card className="max-w-xl p-6">
          <SharingSetup name={data.name} />
        </Card>
      ) : (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
          <div className="space-y-4">
            {data.failed && (
              <Card role="alert" className="flex items-center gap-3 p-4 text-sm text-red-300">
                <span className="flex-1">
                  {reconnect.error ?? "Couldn't connect, so friends can't reach you."}
                </span>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={reconnect.busy}
                  onClick={() => void reconnect.run(() => api.collab.putProfile(data.name, true))}
                >
                  Try again
                </Button>
              </Card>
            )}
            {data.tracks.length === 0 ? (
              <Card className="px-6 py-12 text-center text-sm text-zinc-500">
                No shared tracks yet. In FL Studio, open the Beatuploader bubble and pick Share with
                friends.
              </Card>
            ) : (
              <TrackList collab={data} className="space-y-4" />
            )}
          </div>
          <Card className="space-y-4 p-5">
            {data.code && <AddFriend code={data.code} />}
            {data.friends.length > 0 && (
              <ul className="divide-y divide-hair">
                {data.friends.map((f) => (
                  <FriendRow key={f.id} friend={f} />
                ))}
              </ul>
            )}
            <div className="border-t border-hair pt-3">
              <Button
                size="sm"
                variant="ghost"
                disabled={turnOff.busy}
                onClick={() => void turnOff.run(() => api.collab.putProfile(data.name, false))}
              >
                Turn off sharing
              </Button>
              <Problem>{turnOff.error}</Problem>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}
