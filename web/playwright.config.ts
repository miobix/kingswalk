import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  use: { baseURL: "http://127.0.0.1:4180" },
  webServer: {
    command: "npx vite preview --outDir dist-demo --host 127.0.0.1 --port 4180 --strictPort",
    url: "http://127.0.0.1:4180/",
    reuseExistingServer: false,
  },
});
