// Writes dist/<route>.html for each website page (WEBSITE_PAGES in App.tsx),
// with the page already rendered inside #root, its own title and a canonical
// link; cleanUrls in vercel.json serves it at /<route>. Runs after
// `vite build` and the SSR build of src/entry-server.tsx. Keep
// public/sitemap.xml in sync with WEBSITE_PAGES.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

// www is primary; the apex redirects to it.
const SITE = "https://www.beatuploader.app";

const dist = path.resolve("dist");
const template = fs.readFileSync(path.join(dist, "index.html"), "utf8");
const { render, WEBSITE_PAGES } = await import(
  pathToFileURL(path.resolve("dist-ssr/entry-server.js")).href
);

const description = template.match(/<meta\s+name="description"\s+content="([^"]*)"/)?.[1];
if (!description) throw new Error("prerender: meta description not found in index.html");

// The faces the first screen of every page draws with, fetched in parallel with
// the stylesheet instead of after it has been parsed.
const assets = fs.readdirSync(path.join(dist, "assets"));
const fontPreloads = ["bodoni-moda-latin-opsz-normal", "zen-kaku-gothic-new-latin-400-normal", "zen-kaku-gothic-new-latin-700-normal"]
  .map((name) => {
    const file = assets.find((f) => f.startsWith(`${name}-`) && f.endsWith(".woff2"));
    if (!file) throw new Error(`prerender: no built font file for ${name}`);
    return `<link rel="preload" as="font" type="font/woff2" crossorigin href="/assets/${file}" />`;
  })
  .join("\n    ");

// Home page only: what the app is, for search engines and AI assistants.
const software = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: "Beatuploader",
  description,
  url: `${SITE}/`,
  applicationCategory: "MultimediaApplication",
  operatingSystem: "Windows 10, Windows 11",
  offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
};

for (const [route, title] of Object.entries(WEBSITE_PAGES)) {
  let head = `${fontPreloads}\n    <link rel="canonical" href="${SITE}${route}" />`;
  if (route === "/") {
    head += `\n    <script type="application/ld+json">${JSON.stringify(software)}</script>`;
  }
  const html = template
    // Replacer functions: a string replacement would treat "$&", "$'" etc. in
    // the page text as patterns.
    .replace(/<title>[^<]*<\/title>/, () => `<title>${title}</title>`)
    .replace("</head>", () => `    ${head}\n  </head>`)
    .replace('<div id="root"></div>', () => `<div id="root">${render(route)}</div>`);
  if (!html.includes(`<title>${title}</title>`) || html.includes('<div id="root"></div>')) {
    throw new Error(`prerender: couldn't fill the template for ${route}`);
  }
  const file = path.join(dist, route === "/" ? "index.html" : `${route.slice(1)}.html`);
  fs.writeFileSync(file, html);
  console.log(`prerendered ${route}`);
}
