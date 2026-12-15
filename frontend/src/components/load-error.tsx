import { AlertCircle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ICON_STROKE, cn } from "@/lib/utils";

/**
 * What a view shows when its data didn't load, in place of an empty state
 * (which would claim there's nothing there). Every page uses this one, so
 * a failure looks and recovers the same everywhere.
 *
 * `compact` fits a toolbar or a toggle group; otherwise it fills a card.
 */
export function LoadError({
  what,
  onRetry,
  retrying,
  compact,
  className,
}: {
  /** What didn't load, as in "Couldn't load {what}." */
  what: string;
  onRetry: () => void;
  retrying: boolean;
  compact?: boolean;
  className?: string;
}) {
  if (compact) {
    return (
      <span
        role="alert"
        className={cn("flex h-[34px] min-w-0 items-center gap-2 px-3 text-[12.5px] text-red-300", className)}
      >
        <AlertCircle className="h-3.5 w-3.5 shrink-0" {...ICON_STROKE} />
        <span className="truncate">Couldn't load {what}.</span>
        <button
          type="button"
          onClick={onRetry}
          disabled={retrying}
          className="shrink-0 rounded font-medium text-zinc-400 underline underline-offset-2 transition-colors hover:text-foreground disabled:opacity-60 focus-ring"
        >
          {retrying ? "Retrying…" : "Retry"}
        </button>
      </span>
    );
  }
  return (
    <div
      role="alert"
      className={cn("flex flex-col items-center gap-3 px-5 py-12 text-center text-sm text-red-300", className)}
    >
      <span className="flex items-center gap-2">
        <AlertCircle className="h-4 w-4 shrink-0" {...ICON_STROKE} />
        Couldn't load {what}.
      </span>
      <Button size="sm" variant="secondary" onClick={onRetry} disabled={retrying}>
        {retrying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Retry"}
      </Button>
    </div>
  );
}
