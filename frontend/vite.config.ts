import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In `python app.py --dev` mode the backend URL is passed in via SOVEREIGN_API.
const api = process.env.SOVEREIGN_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 800 },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: api, changeOrigin: true },
      "/v1": { target: api, changeOrigin: true },
      "/static": { target: api, changeOrigin: true },
    },
  },
});
