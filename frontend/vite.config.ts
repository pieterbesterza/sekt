import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: `npm run dev` proxies the API to the backend on 5077. Prod: ./run serves dist/ from FastAPI.
export default defineConfig({
  plugins: [react()],
  server: { port: 5078, proxy: { "/api": { target: "http://127.0.0.1:5077", changeOrigin: false } } },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 800 },
});
