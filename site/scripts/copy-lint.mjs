// Copy lint: fails on wording that reads as machine-written, in the text a visitor actually sees.
// It reads the built site (dist/), so sentences assembled from data, briefings and news items are
// checked too, not only the fixed copy in the page files.
//
//   node scripts/copy-lint.mjs [distDir]        exit 1 and list every hit, one per line (deploy gate)
//   node scripts/copy-lint.mjs --ci [distDir]   fail only on wording from site/src; data text warns
//
// Quoted material is skipped: <blockquote> and any element marked data-verbatim (source headlines).
//
// Rules are deliberately narrow: each one targets a pattern that plain analyst writing has no use
// for. Statistical words that look like "AI vocabulary" (robust, significant, comprehensive) are
// left alone on purpose. To allow a legitimate use, make the rule more precise rather than adding
// a page-level exception.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const dist = new URL('../dist', import.meta.url).pathname;

// The rules live in copy-lint-rules.json so the news summariser (analytics/news.py) applies the same list.
export const RULES = JSON.parse(readFileSync(new URL('./copy-lint-rules.json', import.meta.url), 'utf8')).rules
  .map((r) => ({ ...r, re: new RegExp(r.pattern, 'gi') }));

// Visible text of a page: drop scripts, styles, SVG internals and attributes, keep text nodes.
export function visibleText(html) {
  return html
    .replace(/<(script|style|svg|noscript|template)\b[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    // Quoted source text (filing excerpts, source headlines) is someone else's wording: not ours to lint.
    .replace(/<blockquote\b[\s\S]*?<\/blockquote>/gi, ' ')
    .replace(/<(\w+)\b[^>]*\sdata-verbatim\b[^>]*>[\s\S]*?<\/\1>/gi, ' ')
    // A table cell holding only a dash means "no value", not punctuation.
    .replace(/<t([dh])\b([^>]*)>\s*(?:—|&mdash;|&#8212;|&#x2014;)\s*<\/t\1>/gi, '<t$1$2></t$1>')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#39;|&#x27;|&apos;/g, "'")
    .replace(/&mdash;|&#8212;|&#x2014;/gi, '—').replace(/&ndash;/g, '–').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .replace(/&rsquo;|&lsquo;/g, "'").replace(/[‘’]/g, "'")
    .replace(/\s+/g, ' ');
}

// Text that also reaches visitors outside the page body: title and meta descriptions.
function metaText(html) {
  const out = [];
  const t = html.match(/<title>([\s\S]*?)<\/title>/i);
  if (t) out.push(t[1]);
  for (const m of html.matchAll(/<meta\s+[^>]*(?:name|property)="(?:description|og:description|og:title|twitter:description)"[^>]*content="([^"]*)"/gi)) out.push(m[1]);
  return visibleText(out.join(' . '));
}

export function lint(text) {
  const hits = [];
  for (const r of RULES) {
    for (const m of text.matchAll(r.re)) {
      const i = m.index;
      hits.push({ rule: r.id, why: r.why, match: m[0], at: i, ctxAt: i - Math.max(0, i - 70), context: text.slice(Math.max(0, i - 70), i + m[0].length + 70) });
    }
  }
  return hits;
}

function* htmlFiles(dir) {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) yield* htmlFiles(p);
    else if (p.endsWith('.html')) yield p;
  }
}

// In PR CI (--ci) only wording written in the site's source fails the check. Text generated from
// data (briefings, event studies) is reported as a warning, so one bad data line can't turn every
// unrelated PR red; site.yml runs without --ci and blocks the deploy on any hit.
const SRC = new URL('../src', import.meta.url).pathname;
function* srcFiles(dir) {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) yield* srcFiles(p);
    else if (/\.(astro|js|mjs|md)$/.test(p) && !/\.test\.mjs$/.test(p)) yield p;
  }
}
let srcText = null;
const norm = (t) => t.replace(/&mdash;/g, '—').replace(/[‘’]/g, "'").replace(/\s+/g, ' ');
export function fromSource(hit) {
  srcText ??= [...srcFiles(SRC)].map((f) => norm(readFileSync(f, 'utf8'))).join('\n');
  const i = hit.ctxAt;
  // The match with a few words of its own sentence on each side, as fixed text would appear in a page file.
  const left = hit.context.slice(0, i).split(/[.!?]\s/).at(-1).split(' ').slice(-3).join(' ');
  const right = hit.context.slice(i + hit.match.length).split(/[.!?](\s|$)/)[0].split(' ').slice(0, 3).join(' ');
  return [left + hit.match + right, left + hit.match, hit.match + right].some((frag) => frag.trim().length > hit.match.length + 2 && srcText.includes(frag));
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const ci = process.argv.includes('--ci');
  const dir = process.argv.slice(2).find((a) => !a.startsWith('--')) || dist;
  let errors = 0, warnings = 0;
  for (const file of htmlFiles(dir)) {
    const html = readFileSync(file, 'utf8');
    const seen = new Set();
    for (const h of [...lint(visibleText(html)), ...lint(metaText(html))]) {
      const key = h.rule + h.at + h.context;
      if (seen.has(key)) continue;
      seen.add(key);
      const page = '/' + relative(dir, file).replace(/index\.html$/, '');
      const line = `${page} [${h.rule}] "${h.match}" in "…${h.context.trim()}…": ${h.why}`;
      if (ci && !fromSource(h)) { warnings++; console.log(`::warning title=copy-lint (data text)::${line}`); }
      else { errors++; console.log(ci ? `::error title=copy-lint::${line}` : line); }
    }
  }
  if (errors) { console.log(`\ncopy-lint: ${errors} problem(s)${warnings ? `, ${warnings} warning(s) in data text` : ''}.`); process.exit(1); }
  console.log(`copy-lint: clean${warnings ? ` (${warnings} warning(s) in data-generated text)` : ''}.`);
}
