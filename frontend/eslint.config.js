// The frontend's rules from frontend/CLAUDE.md that a program can check. Each
// message says what to do instead. Only these rules run: this isn't a style
// linter, so a finding is always a broken rule.
import tseslint from "typescript-eslint";

// The marketing site: its own look (landing.css) and its own routes, where
// "/" is the home page.
const WEBSITE = [
  "src/App.tsx",
  "src/main.tsx",
  "src/pages/landing.tsx",
  "src/pages/early-access.tsx",
  "src/pages/devlog.tsx",
  "src/pages/legal/**",
  "src/components/site-chrome.tsx",
  "src/components/early-release-signup.tsx",
  "src/lib/collage-sky.ts",
];

// Colour that won't follow the light theme, or decoration the app look rules
// out. Only the zinc, red, emerald and amber scales and the theme tokens flip.
const UTILITY = "(?:bg|text|border|ring|ring-offset|from|to|via|fill|stroke|shadow|outline|divide|placeholder|decoration|accent|caret)";
const OFF_THEME = `\\b${UTILITY}-(?:white|black|slate|gray|neutral|stone|orange|yellow|lime|green|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)\\b`;
const DECORATION = "\\b(?:bg-gradient-to-|bg-linear-|bg-radial|backdrop-blur|blur-|drop-shadow|shadow-glow)";
const OFF_THEME_RULES = ["Literal", "TemplateElement"].map((type) => ({
  selector: `${type}[${type === "Literal" ? "value" : "value.raw"}=/${OFF_THEME}|${DECORATION}/]`,
  message:
    "Use the theme's colours only (zinc, red, emerald, amber, lilac and the theme tokens): " +
    "literal white/black and other scales don't flip in light mode, and the app look has " +
    "no gradients, blur or glow (frontend/CLAUDE.md, App look).",
}));

const RAW_PLATFORMS = {
  selector: "MemberExpression[object.object.name='api'][object.property.name='platforms'][property.name='list']",
  message:
    "Get platforms with usePlatforms() from @/lib/platforms, which shows only the ones " +
    "this build can connect, so every page lists and counts the same ones (#71).",
};
const HOME_LINK = {
  selector: "JSXAttribute[name.name=/^(to|href)$/][value.value='/']",
  message: "The desktop app's home is /upload (or /dashboard for Overview): never link to /.",
};

export default tseslint.config(
  { ignores: ["dist/**", "dist-desktop/**", "dist-ssr/**", "node_modules/**", "scripts/**"] },
  {
    files: ["src/**/*.{ts,tsx}"],
    extends: [tseslint.configs.base],
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["./*", "../*"],
              message: "Import from src/ with the @/ alias (@/lib/api), never a relative path.",
            },
            {
              group: ["framer-motion", "framer-motion/*"],
              message: "Import animation from motion/react.",
            },
            {
              group: ["@tauri-apps/*"],
              message:
                "The served UI gets no Tauri IPC (a website in the browser could call it). " +
                "Talk to the shell through the sidecar (PUT /companion/window).",
            },
          ],
        },
      ],
      "no-restricted-globals": [
        "error",
        {
          name: "fetch",
          message: "lib/api.ts is the only module that talks to the backend: add a call there.",
        },
        ...["alert", "confirm", "prompt"].map((name) => ({
          name,
          message:
            "Show a failed action where it happened (next to its button, or in the Upload bar's " +
            "popover), never in a native dialog (#72).",
        })),
        ...["localStorage", "sessionStorage", "indexedDB"].map((name) => ({
          name,
          message:
            "The desktop app gets a new port, so empty storage, every launch: keep what must " +
            "survive a restart in /api/draft or /api/prefs.",
        })),
      ],
      "no-restricted-properties": [
        "error",
        ...["alert", "confirm", "prompt", "fetch", "localStorage", "sessionStorage", "indexedDB"].map(
          (property) => ({
            object: "window",
            property,
            message: "See the same rule for the global (no-restricted-globals).",
          }),
        ),
      ],
      "no-restricted-syntax": ["error", RAW_PLATFORMS, HOME_LINK, ...OFF_THEME_RULES],
    },
  },
  // The one module allowed to talk to the backend.
  {
    files: ["src/lib/api.ts"],
    rules: { "no-restricted-globals": "off", "no-restricted-properties": "off" },
  },
  // The one place that asks for the raw platform list, and the tests that mock it.
  {
    files: ["src/lib/platforms.ts", "src/**/*.test.{ts,tsx}"],
    rules: { "no-restricted-syntax": ["error", HOME_LINK, ...OFF_THEME_RULES] },
  },
  // The website has its own look and routes ("/" is its home).
  {
    files: WEBSITE,
    rules: { "no-restricted-syntax": ["error", RAW_PLATFORMS] },
  },
);
