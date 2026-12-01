import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { viteSingleFile } from 'vite-plugin-singlefile';

// `npm run build:single` inlines JS/CSS/fonts into one index.html (handy for sharing a preview).
// envDir '..': one .env at the repository root serves the API and the dashboard. Vite only exposes
// VITE_-prefixed variables to the browser, so server secrets (SV_SECRET_KEY, …) never reach the bundle.
export default defineConfig(({ mode }) => ({
  envDir: '..',
  server: { fs: { allow: ['..'] } },   // the dev server may read ../models/smartvitals_model.json
  plugins: [react(), tailwindcss(), ...(mode === 'single' ? [viteSingleFile()] : [])],
  build: mode === 'single' ? { outDir: 'dist-single', assetsInlineLimit: 100_000_000 } : {},
}));
