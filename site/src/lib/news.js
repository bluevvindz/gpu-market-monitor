// Read side of analytics/news.py: the "What's moving" list and the earnings calendar.
import { load } from './data.js';

const raw = load('news', null);
// Shown only when the feed is switched on in config (news.show_on_site). GMM_NEWS_PREVIEW=1 forces it
// for local review builds.
export const news = raw && { ...raw, visible: Boolean(raw.show || process.env.GMM_NEWS_PREVIEW === '1') };

export const AFFECT_PAGES = {
  gpu_prices: '/prices', memory: '/squeeze', supply: '/squeeze', dc_revenue: '/earnings', gaming_revenue: '/earnings',
  capex: '/earnings', export_controls: '/earnings', gamer_share: '/share',
};

export function calendar() {
  const c = load('earnings_calendar', null);
  if (!c || !news?.visible) return [];
  const key = (r) => r.next?.date ?? '9999';
  return [...c.rows].sort((a, b) => key(a).localeCompare(key(b)));
}

export const fmtDay = (iso) => new Date(String(iso).slice(0, 10) + 'T00:00:00Z')
  .toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
export const fmtStamp = (iso) => (iso ? new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'UTC' }) + ' UTC' : 'never');
// Calendar dates: "Jan 14", with the year only when it isn't the current one.
export const fmtCal = (iso) => {
  const d = new Date(String(iso).slice(0, 10) + 'T00:00:00Z');
  const sameYear = d.getUTCFullYear() === new Date().getUTCFullYear();
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(sameYear ? {} : { year: 'numeric' }), timeZone: 'UTC' });
};

// Event studies (analytics/events.py). Shown with the news feed.
const ev = load('events', null);
export const events = ev && news?.visible && (ev.show || process.env.GMM_NEWS_PREVIEW === '1') ? ev : null;

const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
// Series names for one study: the stock, what its benchmark implied for it, and the benchmark.
export function eventNames(study) {
  const bench = study.bench_name || 'chip stocks (SOXX)';
  return { stock: cap(study.name), expected: `Expected from ${bench.replace(/ \(.*\)$/, '')}`, bench: cap(bench) };
}

// Cumulative returns from the close two trading days before day 0: the stock, what the benchmark
// implied for it (the market model), and the benchmark itself. Percent.
export function eventPath(study, last = 10) {
  const n = eventNames(study);
  const rows = [];
  let a = 1, e = 1, b = 1;
  const days = study.main.daily.filter((d) => d.rel_day >= -1 && d.rel_day <= last);
  rows.push({ d: -2, z: n.stock, v: 0 }, { d: -2, z: n.expected, v: 0 }, { d: -2, z: n.bench, v: 0 });
  for (const d of days) {
    a *= 1 + d.ret; e *= 1 + d.ret - d.ar; b *= 1 + d.bench_ret;
    rows.push({ d: d.rel_day, z: n.stock, v: (a - 1) * 100 }, { d: d.rel_day, z: n.expected, v: (e - 1) * 100 },
      { d: d.rel_day, z: n.bench, v: (b - 1) * 100 });
  }
  return rows;
}

export const fmtPct = (x) => `${x >= 0 ? '+' : '−'}${Math.abs(x * 100).toFixed(1)}%`;

// Group items that are one story, so a later turn (a reinstatement) is never shown without the
// item it reverses. Two items belong together when, within STORY_DAYS, their summaries name the
// same person or organisation (a run of two capitalised words, e.g. "Jensen Huang"). Summaries
// are sentence case, so headline Title Case doesn't create false matches.
const STORY_DAYS = 21;
const names = (i) => new Set([...(i.summary || '').matchAll(/\b([A-Z][a-z]+ [A-Z][a-z]+)\b/g)].map((m) => m[1]));
export function stories(items) {
  const groups = [];
  for (const it of items) {   // items arrive newest first
    const n = names(it);
    const g = n.size && groups.find((gr) => gr.items.some((o) => [...names(o)].some((x) => n.has(x)) &&
      Math.abs(Date.parse(o.date) - Date.parse(it.date)) <= STORY_DAYS * 864e5));
    if (g) g.items.push(it); else groups.push({ items: [it] });
  }
  return groups.map((g) => ({ lead: g.items[0], earlier: g.items.slice(1) }));
}
