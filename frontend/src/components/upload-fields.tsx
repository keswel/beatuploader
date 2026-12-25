import { Check } from "lucide-react";
import { Input } from "@/components/ui/input";
import { COMMON_GENRES } from "@/lib/genres";
import { BPM_MAX, BPM_MIN, GENRE_MAX_CHARS } from "@/lib/limits";
import { cn } from "@/lib/utils";

/**
 * The upload form's pieces, shared by the Upload page and the FL companion's
 * panel so each works and looks one way. Built as the Upload page had them.
 */

/** A label above its input; `action` (e.g. Reset to template) sits at the
 * end of the label's line. */
export function Field({
  label,
  htmlFor,
  className,
  action,
  children,
}: {
  label: string;
  htmlFor?: string;
  className?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  const labelEl = (
    <label htmlFor={htmlFor} className="block text-xs font-medium text-zinc-500">
      {label}
    </label>
  );
  return (
    <div className={cn("min-w-0 space-y-1.5", className)}>
      {action ? (
        <div className="flex items-baseline justify-between gap-2">
          {labelEl}
          {action}
        </div>
      ) : (
        labelEl
      )}
      {children}
    </div>
  );
}

/** BeatStars genre: free text with BeatStars' common genres suggested. */
export function GenreInput({
  id,
  listId,
  value,
  onChange,
}: {
  id: string;
  listId: string;
  value: string;
  onChange: (genre: string) => void;
}) {
  return (
    <>
      <Input
        id={id}
        list={listId}
        placeholder="BeatStars default"
        maxLength={GENRE_MAX_CHARS}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <datalist id={listId}>
        {COMMON_GENRES.map((g) => (
          <option key={g} value={g} />
        ))}
      </datalist>
    </>
  );
}

/** A connected platform in Send to: a checkbox-style toggle. */
export function PlatformCheck({
  label,
  selected,
  onToggle,
}: {
  label: string;
  selected: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onToggle}
      className={cn(
        "flex h-[34px] items-center gap-2.5 rounded-[9px] px-3 text-[13.5px] font-medium transition-[background-color,box-shadow,color] duration-200 ease-out-spring focus-ring",
        selected ? "bg-raised text-foreground shadow-raised" : "text-zinc-500 hover:text-foreground",
      )}
    >
      <span
        className={cn(
          "flex h-4 w-4 items-center justify-center rounded-[5px] transition-colors duration-200",
          selected ? "bg-lilac text-on-lilac" : "ring-[1.5px] ring-inset ring-zinc-600",
        )}
      >
        <Check
          className={cn(
            "h-3 w-3 transition-[opacity,transform] duration-200",
            selected ? "scale-100 opacity-100" : "scale-50 opacity-0",
          )}
          strokeWidth={3}
        />
      </span>
      {label}
    </button>
  );
}

/** Why the upload won't accept this BPM, or null when it will. */
export function bpmProblem(bpm: number): string | null {
  return Number.isInteger(bpm) && bpm >= BPM_MIN && bpm <= BPM_MAX
    ? null
    : `BPM must be a whole number from ${BPM_MIN} to ${BPM_MAX}.`;
}
