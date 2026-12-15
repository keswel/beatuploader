import { useRef, useState } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

/** Splits the Upload form's comma-separated tags into chips. */
export function parseTags(value: string): string[] {
  return value
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
}

interface Props {
  id?: string;
  /** Comma-separated, the shape the upload request already takes. */
  value: string;
  onChange: (value: string) => void;
  invalid?: boolean;
  placeholder?: string;
  /** Why a tag won't go everywhere (shown on hover, the chip dimmed), or null. */
  note?: (tag: string) => string | null;
}

/**
 * Tags as chips: Enter or a comma adds one, Backspace on an empty field
 * removes the last, pasting "trap, dark, 808" adds all three.
 */
export function TagInput({ id, value, onChange, invalid, placeholder = "Add tag", note }: Props) {
  const tags = parseTags(value);
  const [draft, setDraft] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  const commit = (text: string) => {
    const added = parseTags(text).filter((t) => !tags.includes(t));
    if (added.length) onChange([...tags, ...added].join(", "));
    setDraft("");
  };

  const remove = (i: number) => onChange(tags.filter((_, j) => j !== i).join(", "));

  return (
    <div
      onClick={() => inputRef.current?.focus()}
      className={cn(
        "flex min-h-9 w-full cursor-text flex-wrap items-center gap-1.5 rounded-[9px] bg-sunken px-1.5 py-1.5 shadow-pressed transition-shadow focus-within:outline-2 focus-within:outline-lilac/70",
        invalid && "outline-2 outline-red-500/70",
      )}
    >
      {tags.map((t, i) => {
        const why = note?.(t) ?? null;
        return (
          <span
            key={t}
            title={why ?? undefined}
            className={cn(
              "inline-flex h-6 items-center gap-1 rounded-[7px] bg-raised pl-2 pr-1 text-xs shadow-raised",
              why && "text-zinc-500",
            )}
          >
            {t}
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                remove(i);
              }}
              aria-label={`Remove ${t}`}
              className="flex h-4 w-4 items-center justify-center rounded text-zinc-500 hover:text-foreground"
            >
              <X className="h-3 w-3" strokeWidth={2.5} />
            </button>
          </span>
        );
      })}
      <input
        id={id}
        ref={inputRef}
        value={draft}
        placeholder={tags.length ? "" : placeholder}
        onChange={(e) => {
          const v = e.target.value;
          if (v.includes(",")) commit(v);
          else setDraft(v);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit(draft);
          } else if (e.key === "Backspace" && !draft && tags.length) {
            remove(tags.length - 1);
          }
        }}
        onBlur={() => draft.trim() && commit(draft)}
        className="h-6 min-w-[5rem] flex-1 bg-transparent px-1.5 text-sm text-foreground outline-none placeholder:text-zinc-600"
      />
    </div>
  );
}
