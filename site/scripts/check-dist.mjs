// Broken-value gate: fails the build when the built site shows a value that didn't render.
// Reads every page in dist/ (visible text only: scripts, styles and SVG internals are skipped) and
// every JSON file the pages load, and fails on:
//   NaN, undefined, Infinity, -Infinity, [object Object]   (whole words, case-sensitive, so a name
//                                                           like "Hernandez" never matches)
//   null as a shown value (not "null hypothesis")
//   a unit with its number missing: "$B", "$M", "$%", " %" after a space, "+%", "-%"
// The last good site stays live when this fails; the job log lists every hit with its file.
//
//   node scripts/check-dist.mjs [distDir] [--stamp <build id>]   --stamp also writes dist/build.json
// Shared by the Second Order Data sites; keep the copies identical.
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

export const TOKENS = /(?<![A-Za-z0-9_])(?:-?NaN|-?Infinity|undefined|\[object Object\])(?![a-z0-9_])/g;
const SHOWN_NULL = /(?<![\w-])null(?![\w-])(?!\s+hypothes)/g;
const NO_NUMBER = /(?:\$(?:B|M|K|bn|%)(?![\w])|(?<=(?:^|[\s(])[+−-]?)(?<![\d.]\s*)%(?![\w)]|\s+(?:of|change|points?)\b)|(?<=(?:^|\s)[+−-]\s?)(?:pts?|points)\b)/g;

export function visibleText(html) {
  return html
    .replace(/<(script|style|svg|noscript|template)\b[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(+d)).replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&dollar;/g, '$').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .replace(/\s+/g, ' ');
}

// Text values inside JSON: every string, and the raw text for bare NaN/Infinity (invalid JSON that a
// lenient writer could still produce).
export function jsonHits(raw) {
  const hits = [...raw.matchAll(/(?<=[:,\[]\s*)-?(?:NaN|Infinity)(?=\s*[,\]}])/g)].map((m) => m[0]);
  let data;
  try { data = JSON.parse(raw); } catch { return [...hits, 'invalid JSON']; }
  const walk = (v) => {
    if (typeof v === 'string') { for (const m of v.matchAll(TOKENS)) hits.push(m[0]); }
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === 'object') Object.values(v).forEach(walk);
  };
  walk(data);
  return hits;
}

export function textHits(text) {
  const out = [];
  for (const re of [TOKENS, SHOWN_NULL, NO_NUMBER]) {
    for (const m of text.matchAll(re)) out.push(text.slice(Math.max(0, m.index - 50), m.index + m[0].length + 30).trim());
  }
  return out;
}

function* files(dir) {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) yield* files(p);
    else yield p;
  }
}

export function check(dist) {
  const problems = [];
  let pages = 0, json = 0;
  for (const f of files(dist)) {
    const rel = relative(dist, f);
    if (f.endsWith('.html')) {
      pages++;
      for (const h of textHits(visibleText(readFileSync(f, 'utf8')))) problems.push(`${rel}: …${h}…`);
    } else if (f.endsWith('.json') && statSync(f).size < 50e6) {
      json++;
      for (const h of jsonHits(readFileSync(f, 'utf8'))) problems.push(`${rel}: ${h}`);
    }
  }
  return { pages, json, problems };
}

// build.json, served with the site: which build this is, its pages, and the numbers each static page
// shows, so the after-deploy check (live-check.mjs) can confirm the live site serves exactly this build.
export const NUMBER = /[+−-]?\$?\d(?:[\d,]*\d)?(?:\.\d+)?/g;
export function stamp(dist, build) {
  const pages = {};
  for (const f of files(dist)) {
    if (!f.endsWith('.html') || f.endsWith('404.html')) continue;
    const rel = relative(dist, f).replace(/index\.html$/, '').replace(/\\/g, '/');
    pages[`/${rel}`] = [...new Set(visibleText(readFileSync(f, 'utf8')).match(NUMBER) || [])].slice(0, 400);
  }
  writeFileSync(join(dist, 'build.json'), JSON.stringify({ build, built_at: new Date().toISOString(), pages }));
  return Object.keys(pages).length;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const si = args.indexOf('--stamp');
  const build = si >= 0 ? args.splice(si, 2)[1] : null;
  const dist = args[0] || fileURLToPath(new URL('../dist', import.meta.url));
  const { pages, json, problems } = check(dist);
  if (!pages) { console.error(`check-dist: no pages in ${dist}`); process.exit(1); }
  if (problems.length) {
    console.error(`check-dist: ${problems.length} broken value(s) in ${pages} pages and ${json} JSON files:`);
    for (const p of problems.slice(0, 200)) console.error(`  ${p}`);
    process.exit(1);
  }
  console.log(`check-dist: ${pages} pages and ${json} JSON files, no broken values`);
  if (build) console.log(`check-dist: stamped build ${build} (${stamp(dist, build)} pages) into build.json`);
}
