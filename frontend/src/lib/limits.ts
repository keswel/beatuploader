/**
 * What YouTube and BeatStars accept for a beat's title, tags and description,
 * and our own limits on the fields the app shares with the backend.
 * A hand-kept mirror of backend/app/schemas/limits.py, which the upload schema
 * enforces: change both together.
 */
export const YOUTUBE_TAGS_MAX_CHARS = 500;
export const YOUTUBE_DESCRIPTION_MAX_BYTES = 5000;

// One title goes to every platform, so it has to fit the strictest (BeatStars).
export const TITLE_MAX_CHARS = 60;
// Ours, not a platform's.
export const BPM_MIN = 20;
export const BPM_MAX = 400;
export const KEY_MAX_CHARS = 16;
export const GENRE_MAX_CHARS = 64;
export const NAME_MAX_CHARS = 64;
export const NOTE_MAX_CHARS = 500;

const BEATSTARS_MAX_TAGS = 3;
const BEATSTARS_TAG_MIN_CHARS = 2;
const BEATSTARS_TAG_MAX_CHARS = 25;

const youtubeSafe = (text: string) => text.replace(/</g, "‹").replace(/>/g, "›");
// Characters as Python counts them (code points), so an emoji is 1, not 2.
const chars = (text: string) => Array.from(text).length;

/** All the tags as YouTube counts them: each tag, the quotes it puts around
 * a tag with a space, and the commas between. */
export function youtubeTagsLength(tags: string[]): number {
  const cleaned = tags.map((t) => youtubeSafe(t).trim()).filter(Boolean);
  return cleaned.reduce((sum, t, i) => sum + chars(t) + (t.includes(" ") ? 2 : 0) + (i ? 1 : 0), 0);
}

export function youtubeDescriptionBytes(text: string): number {
  return new TextEncoder().encode(youtubeSafe(text)).length;
}

// Room kept for each {beatstars_link}, which is only known once BeatStars has
// published (a track URL: the site plus a slug of the 60-character title).
const BEATSTARS_LINK_RESERVE_CHARS = 128;

/** How far the YouTube description is over YouTube's limit once its
 * placeholders fill in from this beat (0 or less: it fits). */
export function descriptionOverBy(
  description: string,
  beat: { title: string; bpm: string; key: string; tags: string[]; targets: string[] },
): number {
  const values: Record<string, string> = {
    title: beat.title,
    bpm: beat.bpm,
    key: beat.key,
    tags: beat.tags.join(", "),
    beatstars_link: beat.targets.includes("beatstars")
      ? "x".repeat(BEATSTARS_LINK_RESERVE_CHARS)
      : "",
  };
  const filled = description.replace(
    /\{(title|bpm|key|tags|beatstars_link)\}/g,
    (_, name: string) => values[name],
  );
  return youtubeDescriptionBytes(filled) - YOUTUBE_DESCRIPTION_MAX_BYTES;
}

/** The tags BeatStars gets: the first 3 that are 2-25 characters. */
export function beatstarsTags(tags: string[]): string[] {
  return tags
    .map((t) => t.trim())
    .filter((t) => chars(t) >= BEATSTARS_TAG_MIN_CHARS && chars(t) <= BEATSTARS_TAG_MAX_CHARS)
    .slice(0, BEATSTARS_MAX_TAGS);
}

/** Why a tag won't reach BeatStars when it's a target (the tag input dims it
 * and shows this on hover), or null when it goes everywhere it's sent. */
export function tagNote(tag: string, targets: string[], toBeatstars: string[]): string | null {
  if (!targets.includes("beatstars") || toBeatstars.includes(tag)) return null;
  const where = targets.includes("youtube") ? "YouTube only" : "Not sent";
  return `${where}: BeatStars takes the first 3 tags of 2–25 characters`;
}
