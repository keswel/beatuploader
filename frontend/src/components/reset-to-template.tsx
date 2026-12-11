/**
 * "Reset to template" for a YouTube description: puts the Settings template
 * back. Shown only once the text differs from a template that isn't empty.
 * Used by the Upload page and the FL companion's panel.
 */
export function ResetToTemplate({
  template,
  value,
  onReset,
}: {
  template: string | null | undefined;
  value: string | null | undefined;
  onReset: (template: string) => void;
}) {
  if (!template || value === template) return null;
  return (
    <button
      type="button"
      onClick={() => onReset(template)}
      className="focus-ring rounded text-[11.5px] text-zinc-500 transition-colors hover:text-foreground"
    >
      Reset to template
    </button>
  );
}
