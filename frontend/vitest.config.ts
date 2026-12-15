import { defineConfig, mergeConfig } from "vitest/config";
import viteConfig from "./vite.config";

// Two projects, one per build: the mode is what lib/target.ts reads, so
// `*.desktop.test.tsx` runs with IS_DESKTOP true and every other test with it
// false.
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: "jsdom",
      projects: [
        {
          extends: true,
          mode: "web",
          test: {
            name: "web",
            include: ["src/**/*.test.{ts,tsx}"],
            exclude: ["src/**/*.desktop.test.{ts,tsx}"],
          },
        },
        {
          extends: true,
          mode: "desktop",
          test: { name: "desktop", include: ["src/**/*.desktop.test.{ts,tsx}"] },
        },
      ],
    },
  }),
);
