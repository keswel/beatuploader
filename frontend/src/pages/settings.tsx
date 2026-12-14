import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { CheckCircle2, Loader2, Plug } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input, fieldClass } from "@/components/ui/input";
import { PageHeader } from "@/components/page-header";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useFeature } from "@/lib/features";
import { visiblePlatforms } from "@/lib/platforms";
import type { Prefs } from "@/lib/types";
import { cn } from "@/lib/utils";

export function SettingsPage() {
  const { user, refresh } = useAuth();
  const { data } = useQuery({
    queryKey: ["platforms"],
    queryFn: api.platforms.list,
  });
  // Not counted until loaded: "0 of 0 active" while loading would be a lie.
  const platforms = data && visiblePlatforms(data);
  // The FL companion's switches, only in builds that have it.
  const companion = useFeature("companion");

  return (
    <>
      <PageHeader title="Settings" description="Upload defaults and integrations." />

      {!user ? (
        <div className="flex justify-center py-12">
          <Loader2 className="h-5 w-5 text-zinc-500 animate-spin" />
        </div>
      ) : (
        <div className="space-y-4 max-w-2xl">
          <NameSection name={user.handle} onSaved={refresh} />
          <YouTubeSection
            template={user.youtube_description_template ?? ""}
            onSaved={refresh}
          />
          <IntegrationsSection
            counts={
              platforms && {
                connected: platforms.filter((p) => p.status === "connected").length,
                total: platforms.length,
              }
            }
          />
          {companion && <FlStudioSection />}
        </div>
      )}
    </>
  );
}

// ─────────────────────────────────────────────────────────────────────────────

function Section({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardContent className="p-6">
        <div className="mb-5">
          <div className="text-sm font-semibold">{title}</div>
          {description && (
            <div className="text-xs text-zinc-500 mt-0.5">{description}</div>
          )}
        </div>
        {children}
      </CardContent>
    </Card>
  );
}

function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="space-y-1.5">
      <label className="text-xs font-medium text-zinc-400">{label}</label>
      {children}
      {hint && <div className="text-[10px] text-zinc-600 pt-0.5">{hint}</div>}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────

/** The producer's display name (the sidebar shows it). */
function NameSection({
  name: initialName,
  onSaved,
}: {
  name: string;
  onSaved: () => void;
}) {
  const [name, setName] = useState(initialName);
  const [error, setError] = useState<string | null>(null);
  const dirty = name.trim() !== initialName;

  const save = useMutation({
    mutationFn: () => api.auth.updateMe({ handle: name.trim() }),
    onSuccess: () => {
      setError(null);
      onSaved();
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.detail : "Couldn't save");
    },
  });

  return (
    <Section title="Profile" description="How Beatuploader shows you in the app.">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (dirty) save.mutate();
        }}
      >
        <Field
          label="Your name"
          hint="Filled in from BeatStars when you connect it. Letters, numbers, spaces and _ . - only."
        >
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            minLength={2}
            maxLength={64}
            pattern="\s*[a-zA-Z0-9_. \-]{2,64}\s*"
            required
          />
        </Field>
        {error && (
          <div className="text-xs text-red-400 bg-red-950/30 border border-red-900/50 rounded-md px-3 py-2">
            {error}
          </div>
        )}
        <div className="flex justify-end">
          <Button size="sm" type="submit" disabled={!dirty || save.isPending}>
            {save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Save
          </Button>
        </div>
      </form>
    </Section>
  );
}

// ─────────────────────────────────────────────────────────────────────────────

function YouTubeSection({
  template: initialTemplate,
  onSaved,
}: {
  template: string;
  onSaved: () => void;
}) {
  const [template, setTemplate] = useState(initialTemplate);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const dirty = template !== initialTemplate;

  const save = useMutation({
    mutationFn: () =>
      api.auth.updateMe({
        youtube_description_template: template || null,
      }),
    onSuccess: () => {
      setError(null);
      setSuccess(true);
      onSaved();
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.detail : "Couldn't save");
      setSuccess(false);
    },
  });

  return (
    <Section
      title="YouTube description template"
      description="Every new upload's YouTube description starts as this. Change it per upload on the Upload page."
    >
      <div className="space-y-4">
        <Field
          label="Template"
          hint="Placeholders: {title} {bpm} {key} {tags} {beatstars_link}. {beatstars_link} fills with the BeatStars URL after upload — leave blank if BeatStars isn't a target."
        >
          <textarea
            placeholder={"Purchase: {beatstars_link}\nBPM: {bpm}  Key: {key}\n\n#typebeat #freebeat"}
            value={template}
            onChange={(e) => {
              setTemplate(e.target.value);
              setSuccess(false);
            }}
            rows={6}
            className={cn("flex w-full px-3 py-2 resize-y font-mono", fieldClass)}
          />
        </Field>
        {error && (
          <div className="text-xs text-red-400 bg-red-950/30 border border-red-900/50 rounded-md px-3 py-2">
            {error}
          </div>
        )}
        {success && (
          <div className="text-xs text-emerald-300 bg-emerald-950/30 border border-emerald-900/50 rounded-md px-3 py-2 flex items-center gap-2">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Template saved.
          </div>
        )}
        <div className="flex justify-end">
          <Button
            size="sm"
            disabled={!dirty || save.isPending}
            onClick={() => save.mutate()}
          >
            {save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Save template
          </Button>
        </div>
      </div>
    </Section>
  );
}

// ─────────────────────────────────────────────────────────────────────────────

function IntegrationsSection({
  counts,
}: {
  counts: { connected: number; total: number } | undefined;
}) {
  return (
    <Section title="Integrations" description="Manage your connected platforms.">
      <div className="flex items-center justify-between gap-3 rounded-xl bg-sunken shadow-pressed px-4 py-3">
        <div className="flex items-center gap-3">
          <div className="h-9 w-9 rounded-md bg-zinc-900 ring-1 ring-zinc-800 flex items-center justify-center">
            <Plug className="h-4 w-4 text-zinc-400" />
          </div>
          <div>
            <div className="text-sm font-medium">Connected platforms</div>
            {counts && (
              <div className="text-xs text-zinc-500">
                {counts.connected} of {counts.total} active
              </div>
            )}
          </div>
        </div>
        <Button asChild variant="secondary" size="sm">
          <Link to="/platforms">Manage</Link>
        </Button>
      </div>
    </Section>
  );
}

// ─────────────────────────────────────────────────────────────────────────────

/** The bubble over FL Studio, and starting with Windows so it's there. */
function FlStudioSection() {
  const qc = useQueryClient();
  const { data: prefs, isLoading, isError } = useQuery({
    queryKey: ["prefs"],
    queryFn: api.prefs.get,
  });
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (change: Partial<Prefs>) => api.prefs.update(change),
    onSuccess: (next) => {
      setError(null);
      qc.setQueryData(["prefs"], next);
    },
    onError: (err) => setError(err instanceof ApiError ? err.detail : "Couldn't save"),
  });

  return (
    <Section
      title="FL Studio"
      description="A Beatuploader bubble in FL Studio's corner renders and uploads the beat you have open."
    >
      {isLoading ? (
        <Loader2 className="h-4 w-4 animate-spin text-zinc-500" />
      ) : isError || !prefs ? (
        <div className="text-xs text-red-400">Couldn't load these settings.</div>
      ) : (
        <div className="space-y-3">
          <Switch
            label="Show the bubble in FL Studio"
            hint="Appears while FL Studio is in front. Also in the tray menu."
            checked={prefs.companion_enabled}
            disabled={save.isPending}
            onChange={(on) => save.mutate({ companion_enabled: on })}
          />
          <Switch
            label="Start with Windows"
            hint="Starts quietly in the tray, so the bubble is there when you open FL Studio."
            checked={prefs.start_with_windows}
            disabled={save.isPending}
            onChange={(on) => save.mutate({ start_with_windows: on })}
          />
          {error && <div className="text-xs text-red-400">{error}</div>}
        </div>
      )}
    </Section>
  );
}

function Switch({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="flex w-full items-center justify-between gap-4 rounded-xl bg-sunken px-4 py-3 text-left shadow-pressed focus-ring disabled:opacity-60"
    >
      <span>
        <span className="block text-sm font-medium">{label}</span>
        <span className="block text-xs text-zinc-500">{hint}</span>
      </span>
      <span
        className={cn(
          "relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200",
          checked ? "bg-lilac" : "bg-zinc-700",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 h-4 w-4 rounded-full bg-raised shadow-raised transition-[left] duration-200",
            checked ? "left-[18px]" : "left-0.5",
          )}
        />
      </span>
    </button>
  );
}
