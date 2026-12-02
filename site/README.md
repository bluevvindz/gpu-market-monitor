# site

Static Astro site with Observable Plot charts. Reads `$GMM_DATA_DIR/public/v1/analytics/*.json` (default `../data/`) at build time.

    cd site && npm ci && npm run build   # output: site/dist (deploy to Cloudflare Pages)

Shows a "Sample data" banner whenever `meta.json` says `sample: true`.
