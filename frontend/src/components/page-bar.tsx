import { createContext, useContext } from "react";
import { createPortal } from "react-dom";

/**
 * A bar pinned to the bottom of the window, below the scrolling page, that a
 * page can fill (the Upload page's Send to / Upload bar). The layout owns the
 * slot so the bar spans the full content width, outside the page's max width.
 */
export const PageBarContext = createContext<HTMLElement | null>(null);

export function PageBar({ children }: { children: React.ReactNode }) {
  const slot = useContext(PageBarContext);
  return slot ? createPortal(children, slot) : null;
}
