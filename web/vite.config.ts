import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const api = process.env.KINGSWALK_API ?? "http://127.0.0.1:8020";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180,
    host: "127.0.0.1",
    fs: { allow: [".."] },
    proxy: Object.fromEntries(["/alarms", "/plant", "/procedures", "/graph", "/plants", "/stream", "/health"].map((p) => [p, api])),
  },
});
