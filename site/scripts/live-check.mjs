// After-deploy check: the live site serves this build, and nothing on it is broken, on desktop and phone.
//
//   SITE=https://gpu.secondorderdata.com EXPECT=<build id> node scripts/live-check.mjs
//
// 1. Waits (up to WAIT_MIN minutes, default 15) until SITE/build.json names the build EXPECT
//    (check-dist.mjs --stamp writes it at build time), so the check runs against this deploy.
// 2. Opens every page (all top-level pages plus a fixed sample of deeper ones when there are many)
//    in Chromium at desktop and phone size, lets its scripts run, and fails on:
//      - an HTTP error, a page script error, or a same-site file (data, script) that fails to load
//      - NaN, undefined, Infinity, null, or a unit with no number, in the text a visitor sees
//        (same rules as check-dist.mjs, but after the page's own scripts have filled it in)
//      - a number from the built page missing from the page as served (the live page isn't this build)
//      - on phone: the page is wider than the screen
// Exit 1 lists every problem; site.yml's alert job opens an issue. Screenshots of failing pages go to
// OUT (default /tmp/live-check) for the run's artifact.
// ALLOW_UNREACHABLE=true (only before a site's launch): a domain that doesn't resolve is a warning.
// Shared by the Second Order Data sites; keep the copies identical.
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { textHits, visibleText } from './check-dist.mjs';

const require = createRequire(process.env.PW_DIR ? `${process.env.PW_DIR}/` : import.meta.url);
const SITE = (process.env.SITE || '').replace(/\/$/, '');
const EXPECT = process.env.EXPECT || '';
const WAIT_MIN = Number(process.env.WAIT_MIN || 15);
const MAX_PAGES = Number(process.env.MAX_PAGES || 30);
const OUT = process.env.OUT || '/tmp/live-check';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log(...a);

async function liveBuild() {
  try {
    const r = await fetch(`${SITE}/build.json?v=${Date.now()}`, { headers: { 'Cache-Control': 'no-cache' } });
    return r.ok ? await r.json() : { status: r.status };
  } catch (e) {
    return { error: e.cause?.code || e.message };
  }
}

// Every top-level page, then deeper pages spread evenly (same choice every run for the same list).
export function pick(paths, max = MAX_PAGES) {
  const top = paths.filter((p) => p.split('/').filter(Boolean).length <= 1);
  const deep = paths.filter((p) => !top.includes(p)).sort();
  const room = Math.max(0, max - top.length), step = deep.length / Math.max(room, 1);
  return [...top, ...Array.from({ length: Math.min(room, deep.length) }, (_, i) => deep[Math.floor(i * step)])];
}

async function main() {
  if (!SITE || !EXPECT) throw new Error('SITE and EXPECT are required');
  let b;
  for (let t = 0; t < WAIT_MIN * 2; t++) {
    b = await liveBuild();
    if (b.build === EXPECT) break;
    if (b.error && /ENOTFOUND|EAI_AGAIN/.test(b.error) && process.env.ALLOW_UNREACHABLE === 'true') {
      log(`::warning::${SITE} does not resolve (${b.error}); not launched yet, so the live check is skipped`);
      return 0;
    }
    log(`live build ${b.build ?? JSON.stringify(b)} != ${EXPECT}; waiting 30s`);
    await sleep(30_000);
  }
  if (b.build !== EXPECT) { console.error(`::error::${SITE} never served build ${EXPECT} (last answer: ${JSON.stringify(b).slice(0, 200)})`); return 1; }

  const { chromium, devices } = require('playwright');
  // software WebGL, so pages with a 3D globe render on runners without a GPU
  const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
  const origin = new URL(SITE).origin;
  const pages = pick(Object.keys(b.pages));
  const problems = [];
  mkdirSync(OUT, { recursive: true });
  const views = { desktop: { viewport: { width: 1366, height: 900 } }, phone: devices['iPhone 13'] };
  for (const [view, opts] of Object.entries(views)) {
    const ctx = await browser.newContext(opts);
    for (const path of pages) {
      const page = await ctx.newPage();
      const errs = [];
      page.on('pageerror', (e) => errs.push(`script error: ${e.message.split('\n')[0]}`));
      page.on('response', (r) => { if (r.url().startsWith(origin) && r.status() >= 400 && !r.url().endsWith('/favicon.ico')) errs.push(`HTTP ${r.status()} ${r.url().slice(origin.length)}`); });
      page.on('requestfailed', (r) => { if (r.url().startsWith(origin)) errs.push(`failed to load ${r.url().slice(origin.length)}`); });
      let res;
      try {
        // the build id in the query string gets past CDN copies of the previous build's page
        res = await page.goto(`${SITE}${path}?lc=${encodeURIComponent(EXPECT)}`, { waitUntil: 'networkidle', timeout: 45_000 });
      } catch (e) {
        errs.push(`did not load: ${e.message.split('\n')[0]}`);
      }
      if (res && !res.ok()) errs.push(`HTTP ${res.status()}`);
      await page.waitForTimeout(1500);   // let charts and counters finish
      const got = await page.evaluate(() => {
        const shown = document.body?.innerText || '';
        return { shown, wide: document.documentElement.scrollWidth - window.innerWidth };
      }).catch(() => ({ shown: '', wide: 0 }));
      for (const h of textHits(got.shown.replace(/\s+/g, ' '))) errs.push(`broken value: …${h}…`);
      if (view === 'desktop') {
        // the page as served, before its scripts change anything (a live counter updates its numbers)
        const served = res ? visibleText(await res.text().catch(() => '')) : '';
        const missing = (b.pages[path] || []).filter((n) => !served.includes(n));
        if (missing.length) errs.push(`${missing.length} number(s) from the build not on the live page, e.g. ${missing.slice(0, 5).join(', ')}`);
      }
      if (view === 'phone' && got.wide > 2) errs.push(`${got.wide}px wider than the phone screen`);
      if (errs.length) {
        problems.push(...[...new Set(errs)].map((e) => `${view} ${path}: ${e}`));
        await page.screenshot({ path: `${OUT}/${view}${path.replace(/\//g, '_') || '_'}.png`, fullPage: true }).catch(() => {});
      }
      await page.close();
    }
    await ctx.close();
  }
  await browser.close();
  if (problems.length) {
    console.error(`::error::live check found ${problems.length} problem(s) on ${SITE} (build ${EXPECT}):`);
    for (const p of problems) console.error(`  ${p}`);
    return 1;
  }
  log(`live check: ${SITE} serves build ${EXPECT}; ${pages.length} pages fine on desktop and phone`);
  return 0;
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].split('/').pop())) process.exitCode = await main();
