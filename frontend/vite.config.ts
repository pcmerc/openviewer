import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const backend = process.env.OV_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": backend,
      "/auth": backend,
    },
  },
  build: {
    sourcemap: false,
    // Keep everything as same-origin files so the strict CSP (script-src 'self') applies.
    assetsInlineLimit: 0,
  },
});
