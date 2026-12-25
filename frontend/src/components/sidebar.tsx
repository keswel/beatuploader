import { useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { motion } from "motion/react";
import {
  LayoutDashboard,
  UploadCloud,
  Plug,
  Library,
  Moon,
  Settings,
  Sun,
  Users,
  type LucideIcon,
} from "lucide-react";
import { cn, ICON_STROKE } from "@/lib/utils";
import { useNewFromFriends } from "@/lib/collab";
import { useFeature } from "@/lib/features";
import { setTheme, useTheme } from "@/lib/theme";
import { Logo } from "@/components/logo";

const navItems = [
  { to: "/upload", label: "Upload", icon: UploadCloud },
  { to: "/dashboard", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/platforms", label: "Platforms", icon: Plug },
  { to: "/library", label: "Library", icon: Library },
];

/** Label that slides out to the right of a rail button on hover or focus. */
function Tip({ children, hidden }: { children: string; hidden?: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "pointer-events-none absolute left-[calc(100%+10px)] top-1/2 z-30 -translate-y-1/2 -translate-x-1 whitespace-nowrap rounded-[7px] bg-zinc-50 px-2 py-1 text-xs font-medium text-zinc-950 opacity-0 transition-[opacity,transform] duration-150 ease-out-spring group-hover:translate-x-0 group-hover:opacity-100 group-focus-visible:translate-x-0 group-focus-visible:opacity-100",
        hidden && "invisible",
      )}
    >
      {children}
    </span>
  );
}

function RailLink({
  to,
  label,
  icon: Icon,
  active,
  end,
  dot,
}: {
  to: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  end?: boolean;
  /** Something new there. */
  dot?: boolean;
}) {
  return (
    <NavLink
      to={to}
      end={end}
      aria-label={dot ? `${label}, something new` : label}
      className="group relative flex h-10 w-10 items-center justify-center rounded-[10px] focus-ring"
    >
      {active && (
        <motion.div
          layoutId="sidebar-pill"
          className="absolute inset-0 rounded-[10px] bg-raised shadow-raised"
          transition={{ type: "spring", stiffness: 380, damping: 32 }}
        />
      )}
      <Icon
        {...ICON_STROKE}
        className={cn(
          "relative h-4 w-4 transition-colors duration-200",
          active ? "text-lilac-ink" : "text-zinc-500 group-hover:text-foreground",
        )}
      />
      {dot && <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-lilac" />}
      <Tip>{label}</Tip>
    </NavLink>
  );
}

/**
 * The app's navigation: a 64px icon rail, so the pages get the width. Labels
 * show on hover. The window's minimum width (900px) always leaves room for it.
 */
export function Sidebar() {
  const location = useLocation();
  const theme = useTheme();
  const nextTheme = theme === "dark" ? "light" : "dark";
  const companion = useFeature("companion");
  const newFromFriends = useNewFromFriends();
  const [justToggled, setJustToggled] = useState(false);

  return (
    // z-30: the hover labels overhang the page. A pressed button moves 1px,
    // which puts its label in the button's own layer; without this the page
    // painted over it, leaving a sliver beside the rail.
    <aside className="relative z-30 flex w-16 shrink-0 flex-col items-center gap-1 border-r border-hair py-3.5">
      <NavLink to="/upload" aria-label="Beatuploader" className="mb-4 mt-1 px-2 py-1">
        <Logo className="h-auto w-[30px]" />
      </NavLink>

      <nav aria-label="Main" className="flex flex-col items-center gap-1">
        {navItems.map((item) => (
          <RailLink
            key={item.to}
            {...item}
            active={
              item.end
                ? location.pathname === item.to
                : location.pathname.startsWith(item.to)
            }
          />
        ))}
        {companion && (
          <RailLink
            to="/friends"
            label="Friends"
            icon={Users}
            active={location.pathname.startsWith("/friends")}
            dot={newFromFriends}
          />
        )}
      </nav>

      <div className="mt-auto flex flex-col items-center gap-1">
        <RailLink
          to="/settings"
          label="Settings"
          icon={Settings}
          active={location.pathname.startsWith("/settings")}
        />
        <button
          type="button"
          onClick={() => {
            setTheme(nextTheme);
            setJustToggled(true);
          }}
          onMouseLeave={() => setJustToggled(false)}
          aria-label={nextTheme === "light" ? "Switch to light mode" : "Switch to dark mode"}
          className="group relative mt-1.5 flex h-[34px] w-[34px] items-center justify-center rounded-[9px] bg-raised text-zinc-500 shadow-raised transition-[color,box-shadow,transform] duration-150 hover:text-foreground active:translate-y-px active:shadow-pressed focus-ring"
        >
          {theme === "dark" ? (
            <Sun {...ICON_STROKE} className="h-3.5 w-3.5" />
          ) : (
            <Moon {...ICON_STROKE} className="h-3.5 w-3.5" />
          )}
          {/* The label would just repeat what the click did; it returns once
              the pointer has left. */}
          <Tip hidden={justToggled}>{nextTheme === "light" ? "Light mode" : "Dark mode"}</Tip>
        </button>
      </div>
    </aside>
  );
}
