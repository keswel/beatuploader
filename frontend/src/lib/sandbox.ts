import { IS_DESKTOP } from "@/lib/target";

/** True in `beatuploader --sandbox`. The backend puts a meta tag in the page,
 * like the theme, so this is known before anything loads. Gated so the
 * website's prerender, which has no `document`, can load this module. */
export const IS_SANDBOX =
  IS_DESKTOP &&
  document.querySelector<HTMLMetaElement>('meta[name="beatuploader-sandbox"]')?.content === "1";
