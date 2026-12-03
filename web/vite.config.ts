import { defineConfig } from "vitest/config"
import react from "@vitejs/plugin-react"

// PC_API lets a second dev server or e2e run point at another backend port.
const api = process.env.PC_API ?? "http://127.0.0.1:8787"
const proxy = Object.fromEntries(
  ["/api", "/updates", "/healthz", "/install.sh"].map((p) => [p, { target: api, changeOrigin: false }]),
)

export default defineConfig({
  plugins: [react()],
  server: { port: Number(process.env.PORT ?? 5173), strictPort: true, proxy },
  preview: { port: 4173, proxy },
  build: {
    target: "es2022",
    rollupOptions: {
      input: { main: "index.html", sw: "src/sw.ts" },
      output: {
        entryFileNames: (chunk) => (chunk.name === "sw" ? "sw.js" : "assets/[name]-[hash].js"),
      },
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
})
