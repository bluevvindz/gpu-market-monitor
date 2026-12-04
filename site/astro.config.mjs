import { defineConfig } from 'astro/config';

// SITE_URL and SITE_BASE are set by the deploy workflow (GitHub Pages serves under /<repo>).
export default defineConfig({
  // configure-pages reports http:// until 'Enforce HTTPS' is ticked; Pages serves https regardless.
  site: (process.env.SITE_URL || 'http://localhost:4321').replace(/^http:\/\/(?!localhost)/, 'https://'),
  base: process.env.SITE_BASE || '/',
  outDir: './dist',
});
