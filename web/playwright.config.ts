import { defineConfig } from "@playwright/test";

// DEMO_URL runs the same tests against a deployed copy (e.g. https://miobix.github.io/kingswalk/) instead of the build.
const live = process.env.DEMO_URL;

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  use: { baseURL: live ?? "http://127.0.0.1:4180/" },
  webServer: live ? undefined : {
    command: "npx vite preview --outDir dist-demo --host 127.0.0.1 --port 4180 --strictPort",
    url: "http://127.0.0.1:4180/",
    reuseExistingServer: false,
  },
});
