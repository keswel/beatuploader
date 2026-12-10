// Writes dist/<route>.html for each website route, with the page already
// rendered inside #root; cleanUrls in vercel.json serves it at /<route>.
// Runs after `vite build` and the SSR build of src/entry-server.tsx. Keep
// ROUTES in sync with WebsiteRoutes in App.tsx and public/sitemap.xml.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const ROUTES = ["/", "/devlog", "/early-access", "/privacy", "/terms"];

const dist = path.resolve("dist");
const template = fs.readFileSync(path.join(dist, "index.html"), "utf8");
const { render } = await import(pathToFileURL(path.resolve("dist-ssr/entry-server.js")).href);

for (const route of ROUTES) {
  const html = template.replace('<div id="root"></div>', `<div id="root">${render(route)}</div>`);
  if (html === template) throw new Error(`prerender: #root not found or ${route} rendered empty`);
  const file = path.join(dist, route === "/" ? "index.html" : `${route.slice(1)}.html`);
  fs.writeFileSync(file, html);
  console.log(`prerendered ${route}`);
}
