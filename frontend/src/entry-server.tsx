import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "@/App";

export { WEBSITE_PAGES } from "@/App";

// Website build only: renders a route to HTML at build time (see
// scripts/prerender.mjs) so crawlers that don't run JavaScript, which is most
// AI crawlers, can read the pages. main.tsx then renders over it as usual.
export function render(url: string) {
  return renderToString(
    <StaticRouter location={url}>
      <QueryClientProvider client={new QueryClient()}>
        <App />
      </QueryClientProvider>
    </StaticRouter>,
  );
}
