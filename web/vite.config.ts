import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const api = process.env.KINGSWALK_API ?? "http://127.0.0.1:8020";

// `--mode demo` builds the static recorded demo (.env.demo sets VITE_STATIC): relative paths, its recordings in public-demo/.
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  base: mode === "demo" ? "./" : "/",
  publicDir: mode === "demo" ? "public-demo" : "public",
  build: { outDir: mode === "demo" ? "dist-demo" : "dist" },
  server: {
    port: 5180,
    host: "127.0.0.1",
    fs: { allow: [".."] },
    proxy: Object.fromEntries(["/alarms", "/plant", "/procedures", "/graph", "/plants", "/stream", "/health"].map((p) => [p, api])),
  },
  test: { include: ["test/**/*.test.ts"] },
}));
