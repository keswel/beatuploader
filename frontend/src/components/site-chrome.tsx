import { useEffect, useRef, type ReactNode } from "react";
import { Link, useLocation, useNavigationType } from "react-router-dom";
import { paintSkyInWorker, SKY_PRESETS } from "@/lib/collage-sky";
import "@/pages/landing.css";

// Shared pieces of every public website page: header, footer and the
// generated-sky section. Styles live in pages/landing.css; the fonts are ours
// (src/fonts.css).

export function SiteHeader({ children }: { children?: ReactNode }) {
  return (
    <header className="top">
      <div className="wrap">
        <Link to="/" className="brand">
          <img src="/logo-wave.svg" alt="" aria-hidden draggable={false} />
          beatuploader
        </Link>
        <nav>{children}</nav>
      </div>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer>
      <div className="wrap">
        <span>© {new Date().getFullYear()} Beatuploader</span>
        <Link to="/devlog">Devlog</Link>
        <Link to="/privacy">Privacy</Link>
        <Link to="/terms">Terms</Link>
        <a href="mailto:hello@beatuploader.app">Contact</a>
      </div>
    </footer>
  );
}

/**
 * The router keeps the old scroll position on in-site links, so a link clicked
 * halfway down the landing page opened the next page halfway down too. On every
 * new navigation, jump to the #anchor if there is one, else to the top. Back and
 * forward (POP) are left alone so the browser can restore where you were.
 */
export function ScrollOnNavigate() {
  const { pathname, hash } = useLocation();
  const navType = useNavigationType();
  useEffect(() => {
    if (navType === "POP") return;
    const target = hash && document.getElementById(decodeURIComponent(hash.slice(1)));
    if (target) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [pathname, hash, navType]);
  return null;
}

/** A section whose background is a generated sky, repainted when its size
 * changes. Until the sky arrives (it is computed off the main thread, and only
 * once the section is about to scroll into view) the sky's own colours show as
 * a plain gradient. */
export function Collage({
  preset,
  className,
  id,
  children,
}: {
  preset: keyof typeof SKY_PRESETS;
  className: string;
  id?: string;
  children: ReactNode;
}) {
  const sectionRef = useRef<HTMLElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const section = sectionRef.current;
    const canvas = canvasRef.current;
    if (!section || !canvas) return;
    let last = { w: 0, h: 0 };
    let near = typeof IntersectionObserver === "undefined";
    const paint = () => {
      if (!near) return;
      const w = section.offsetWidth, h = section.offsetHeight;
      // Skip small changes (mobile URL bar) so the noise isn't recomputed constantly.
      if (Math.abs(w - last.w) < 40 && Math.abs(h - last.h) < 40) return;
      last = { w, h };
      paintSkyInWorker(canvas, w * 1.12, h, SKY_PRESETS[preset]); // canvas is 112% wide for the drift
    };
    paint();
    const ro = new ResizeObserver(paint);
    ro.observe(section);
    // A sky below the fold waits until it is about to scroll in.
    const io =
      typeof IntersectionObserver === "undefined"
        ? null
        : new IntersectionObserver(
            ([entry]) => {
              near = entry.isIntersecting;
              paint();
            },
            { rootMargin: "1200px 0px" },
          );
    io?.observe(section);
    return () => {
      ro.disconnect();
      io?.disconnect();
    };
  }, [preset]);

  const { top, bot } = SKY_PRESETS[preset];
  return (
    <section
      ref={sectionRef}
      id={id}
      className={`collage ${className}`}
      style={{ backgroundImage: `linear-gradient(${top}, ${bot})` }}
    >
      <canvas ref={canvasRef} className="sky" aria-hidden />
      {children}
    </section>
  );
}
