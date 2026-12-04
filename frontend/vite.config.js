import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development, /api is proxied to the FastAPI server so the browser talks to one origin.
// Set API_PROXY_TARGET to point at a backend on another port (default: 127.0.0.1:8000).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": process.env.API_PROXY_TARGET || "http://127.0.0.1:8000",
    },
  },
});
