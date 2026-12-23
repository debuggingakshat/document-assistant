import { readFileSync } from "node:fs"
import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "stylesheet-notices",
      // CSS imports and fonts are absent from the JavaScript license report.
      generateBundle() {
        const licenses = [
          "@fontsource-variable/geist/LICENSE",
          "tailwindcss/LICENSE",
          "tw-animate-css/LICENSE",
          "shadcn/LICENSE.md",
        ]
        this.emitFile({
          type: "asset",
          fileName: "stylesheet-licenses.txt",
          source: licenses.map(file => {
            const source = path.resolve(import.meta.dirname, "node_modules", file)
            return file + "\n\n" + readFileSync(source, "utf8")
          }).join("\n\n"),
        })
      },
    },
  ],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  build: {
    license: { fileName: "third-party-licenses.md" },
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (id.includes("node_modules/lucide-react")) {
            return "icons"
          }
          if (id.includes("node_modules/katex")) {
            return "katex"
          }
          if (
            id.includes("node_modules/react") ||
            id.includes("node_modules/react-dom") ||
            id.includes("node_modules/react-router-dom")
          ) {
            return "vendor"
          }
        },
      },
    },
  },
})
