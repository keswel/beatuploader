import { Link } from "react-router-dom";
import { Bell, Command, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { MobileNav } from "./mobile-nav";
import { useAuth } from "@/lib/auth";
import { Logo } from "@/components/logo";
import { SHOW_UNFINISHED } from "@/lib/target";
import { initials } from "@/lib/utils";

export function Topbar() {
  const { user } = useAuth();
  const userInitials = initials(user?.handle);

  return (
    <header className="sticky top-0 z-20 h-14 border-b border-zinc-800/60 glass">
      <div className="flex h-full items-center gap-2 sm:gap-3 px-4 sm:px-6">
        {/* Mobile-only: hamburger + wordmark. The desktop sidebar carries the
            brand on >= md, so we render the wordmark only here on small. */}
        <MobileNav />
        <Link
          to="/dashboard"
          className="md:hidden flex items-center gap-2"
          aria-label="Beatuploader"
        >
          <Logo className="h-4" />
          <span className="text-sm font-semibold tracking-tight">
            Beatuploader
          </span>
        </Link>

        {/* Search and notifications aren't wired up yet. Search is also
            desktop-only; it just crowds the mobile header. */}
        {SHOW_UNFINISHED && (
          <div className="relative flex-1 max-w-md hidden md:block">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-zinc-500 pointer-events-none" />
            <input
              type="text"
              placeholder="Search beats, uploads, platforms..."
              className="w-full h-9 rounded-md border border-zinc-800/80 bg-zinc-900/30 pl-9 pr-16 text-sm placeholder:text-zinc-500 focus:outline-none focus:border-zinc-700 focus:bg-zinc-900/60 transition-all duration-200"
            />
            <kbd className="absolute right-2.5 top-1/2 -translate-y-1/2 hidden md:inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900/70 px-1.5 py-0.5 text-[10px] font-medium text-zinc-500">
              <Command className="h-2.5 w-2.5" />K
            </kbd>
          </div>
        )}

        <div className="ml-auto flex items-center gap-2">
          {SHOW_UNFINISHED && (
            <>
              <Button variant="ghost" size="icon" className="relative">
                <Bell className="h-4 w-4" />
                <span className="absolute top-2 right-2 h-1.5 w-1.5 rounded-full bg-zinc-300 ring-2 ring-zinc-950 pulse-ring" />
              </Button>
              <div className="h-6 w-px bg-zinc-800" />
            </>
          )}
          <div className="flex items-center gap-2.5 pl-1 pr-2">
            <div className="h-7 w-7 rounded-full bg-gradient-to-br from-zinc-600 to-zinc-900 ring-1 ring-zinc-700/50 flex items-center justify-center text-[10px] font-semibold text-zinc-200">
              {userInitials}
            </div>
          </div>
        </div>
      </div>
    </header>
  );
}
