import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    // Development only: the built app is served by the Python server itself.
    proxy: { "/api": { target: "http://127.0.0.1:8765", ws: true } },
  },
});
