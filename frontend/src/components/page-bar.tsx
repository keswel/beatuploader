import { createContext, useContext } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "motion/react";
import { cn } from "@/lib/utils";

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

/**
 * A panel that rises above the bar from one of its controls (the recent
 * uploads, the "before you upload" list). Position it with `className`.
 */
export function BarPopover({
  open,
  className,
  children,
}: {
  open: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: 6 }}
          transition={{ duration: 0.18, ease: [0.32, 0.72, 0, 1] }}
          className={cn("absolute z-30 bg-raised shadow-pop", className)}
        >
          {children}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
