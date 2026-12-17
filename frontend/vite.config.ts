import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the Vite server proxies API calls to FastAPI on :8000.
// In production FastAPI serves the built files from frontend/dist.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      "/health": "http://localhost:8000",
      "/ready": "http://localhost:8000",
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
