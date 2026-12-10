import { useState } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { Sidebar } from "@/components/sidebar";
import { VerifyEmailBanner } from "@/components/verify-email-banner";
import { DevNotice } from "@/components/dev-notice";
import { WelcomeDialog } from "@/components/welcome-dialog";
import { PageBarContext } from "@/components/page-bar";
import { IS_DESKTOP } from "@/lib/target";
import { UploadDraftProvider } from "@/lib/upload-draft";

export function Layout() {
  const location = useLocation();
  const [barSlot, setBarSlot] = useState<HTMLElement | null>(null);

  return (
    <div className="flex h-screen w-screen overflow-hidden">
      <Sidebar />
      {IS_DESKTOP && <WelcomeDialog />}
      {/* Owns the Upload form, so leaving the page doesn't throw it away. */}
      <UploadDraftProvider>
        <PageBarContext.Provider value={barSlot}>
          <main className="flex min-w-0 flex-1 flex-col overflow-y-auto">
            <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col px-5 py-5">
              {IS_DESKTOP ? <DevNotice /> : <VerifyEmailBanner />}
              <AnimatePresence mode="wait">
                <motion.div
                  key={location.pathname}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
                  className="flex flex-1 flex-col"
                >
                  <Outlet />
                </motion.div>
              </AnimatePresence>
            </div>
            {/* Stays empty (no height) unless the page renders a <PageBar>. */}
            <div ref={setBarSlot} className="sticky bottom-0 z-20" />
          </main>
        </PageBarContext.Provider>
      </UploadDraftProvider>
    </div>
  );
}
