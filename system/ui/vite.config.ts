import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

// Vite config — https://vitejs.dev/config/
// The bundle is served by system/web at /ui/ behind its session (docs/reference/decisions.md):
// the build goes straight into the web's public folder, so Docker and e2e need no extra step.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: '/ui/',
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    outDir: path.resolve(__dirname, '../web/public/ui'),
    emptyOutDir: true,
  },
})
