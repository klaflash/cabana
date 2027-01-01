import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// The install prompt tells an agent to download this file, so its address must not change.
const steps = {
  name: 'install-steps',
  generateBundle(this: { emitFile(file: { type: 'asset'; fileName: string; source: string }): void }) {
    const source = readFileSync(new URL('./site/install.md', import.meta.url), 'utf8');
    this.emitFile({ type: 'asset', fileName: 'install.md', source });
  },
};

// The public install page. It is static, works in any folder of a site, and is not part of cabana's own UI.
export default defineConfig({
  root: fileURLToPath(new URL('./site', import.meta.url)),
  base: './',
  plugins: [react(), tailwindcss(), steps],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: { outDir: '../dist', emptyOutDir: true, assetsInlineLimit: 0 },
});
