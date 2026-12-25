import { useEffect } from "react";
import { Routes, Route, Navigate, useLocation } from "react-router-dom";
import { Layout } from "@/components/layout";
import { AuthGate } from "@/components/auth-gate";
import { LandingPage } from "@/pages/landing";
import { EarlyAccessPage } from "@/pages/early-access";
import { ScrollOnNavigate } from "@/components/site-chrome";
import { OverviewPage } from "@/pages/overview";
import { UploadPage } from "@/pages/upload";
import { PlatformsPage } from "@/pages/platforms";
import { LibraryPage } from "@/pages/library";
import { FriendsPage } from "@/pages/friends";
import { SettingsPage } from "@/pages/settings";
import { CompanionPage } from "@/pages/companion";
import { CompanionBannerPage } from "@/pages/companion-banner";
import { PrivacyPage } from "@/pages/legal/privacy";
import { TermsPage } from "@/pages/legal/terms";
import { DevlogPage } from "@/pages/devlog";
import { IS_DESKTOP } from "@/lib/target";

// The product is the desktop app, which has no accounts; the website only
// markets and distributes it. The hosted API's account endpoints have no UI.

export default function App() {
  return IS_DESKTOP ? <DesktopRoutes /> : <WebsiteRoutes />;
}

// Tab title per website page. Also the list of pages scripts/prerender.mjs
// renders, so a new website page goes here as well as in the routes below.
export const WEBSITE_PAGES: Record<string, string> = {
  "/": "Beatuploader",
  "/devlog": "Devlog · Beatuploader",
  "/early-access": "Early access · Beatuploader",
  "/privacy": "Privacy policy · Beatuploader",
  "/terms": "Terms of use · Beatuploader",
};

function TitleOnNavigate() {
  const { pathname } = useLocation();
  useEffect(() => {
    document.title = WEBSITE_PAGES[pathname] ?? WEBSITE_PAGES["/"];
  }, [pathname]);
  return null;
}

function WebsiteRoutes() {
  return (
    <>
      <ScrollOnNavigate />
      <TitleOnNavigate />
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/early-access" element={<EarlyAccessPage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="/terms" element={<TermsPage />} />
        <Route path="/devlog" element={<DevlogPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </>
  );
}

function DesktopRoutes() {
  return (
    <Routes>
      <Route element={<AuthGate />}>
        <Route element={<Layout />}>
          <Route path="/dashboard" element={<OverviewPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/platforms" element={<PlatformsPage />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/friends" element={<FriendsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
        {/* The bubble the shell shows over FL Studio, in its own window. */}
        <Route path="/companion" element={<CompanionPage />} />
        {/* "Exporting <project>…", then "Done!", during a render, in its own window. */}
        <Route path="/companion/banner" element={<CompanionBannerPage />} />
      </Route>
        <Route path="*" element={<Navigate to="/upload" replace />} />
    </Routes>
  );
}
