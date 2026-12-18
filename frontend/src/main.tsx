import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Analytics } from "@vercel/analytics/react";
import App from "@/App";
import { ErrorBoundary } from "@/components/error-boundary";
import { AuthProvider } from "@/lib/auth";
import { IS_DESKTOP } from "@/lib/target";
import { initTheme } from "@/lib/theme";
import "@/fonts.css";
import "@/index.css";

// The website keeps its own look; only the app has light and dark modes.
if (IS_DESKTOP) initTheme();
// The FL companion's windows (the bubble, the export banner) are transparent
// around their content, from the first paint (before the page, or the
// loading spinner, renders).
if (IS_DESKTOP && window.location.pathname.startsWith("/companion")) {
  document.documentElement.classList.add("companion");
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      retry: (failureCount, error) => {
        // Don't retry auth failures
        const status = (error as { status?: number })?.status;
        if (status === 401 || status === 403) return false;
        return failureCount < 2;
      },
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <BrowserRouter>
        <QueryClientProvider client={queryClient}>
          {/* Only the desktop app has a (local) user; the website has none. */}
          {IS_DESKTOP ? (
            <AuthProvider>
              <App />
            </AuthProvider>
          ) : (
            <App />
          )}
          {/* Website visitor counts (Vercel Web Analytics: cookieless, bots
              filtered). Never in the desktop app, which promises no tracking. */}
          {!IS_DESKTOP && <Analytics />}
        </QueryClientProvider>
      </BrowserRouter>
    </ErrorBoundary>
  </StrictMode>,
);
