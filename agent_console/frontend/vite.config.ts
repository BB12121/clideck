import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

export default defineConfig({
  base: "/__CLIDECK_RUNTIME_BASE__/static/app/",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../static/app"),
    emptyOutDir: true,
    sourcemap: true,
    cssCodeSplit: false,
    // Lazy chunks use relative imports, which remain safe under a runtime root
    // path. Vite's generated preload URLs would retain the build-time base
    // placeholder, so preloading is disabled for correctness when mounted.
    modulePreload: false,
  },
  server: {
    host: "127.0.0.1",
    port: 5174,
    proxy: {
      "/api": "http://127.0.0.1:7878",
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
  },
});
