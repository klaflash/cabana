import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// `npm run dev` talks to `uv run python tests/browser/server.py`, never to your live cabana.
const FAKE = 'http://127.0.0.1:4399';
const proxy = { target: FAKE, changeOrigin: true, headers: { origin: FAKE } };

export default defineConfig({
  base: '/static/',
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { proxy: { '/api': proxy, '/files': proxy } },
  build: {
    outDir: '../src/cabana/web/static',
    emptyOutDir: true,
    target: 'esnext', // keeps light-dark() as written
    modulePreload: { polyfill: false },
    // Fixed names, because the build is committed.
    rolldownOptions: {
      output: { entryFileNames: 'app.js', assetFileNames: (a) => (a.names[0]?.endsWith('.woff2') ? '[name][extname]' : 'style.css'), codeSplitting: false },
    },
  },
});
