// Presentation-side helpers: small derived views over the published data.
// Reads only files the pipeline already publishes; never writes anything.
import fs from 'node:fs';
import path from 'node:path';
import { load, readJson } from './data.js';
import { ERAS } from './eras.js';

const ROOT = path.resolve(process.cwd(), '..');
const PUB = path.join(path.resolve(ROOT, process.env.GMM_DATA_DIR || 'data'), 'public', 'v1');

// public/v1/<name>.json is { meta, data }.
export function loadPublic(name, fallback = []) {
  const file = path.join(PUB, `${name}.json`);
  if (!fs.existsSync(file)) return fallback;
  const j = readJson(file);
  return Array.isArray(j) ? j : (j.data ?? fallback);
}

// NVIDIA quarterly revenue split into data center vs everything else.
// Prefers analytics/nvda_dc_share.json when present; otherwise derives it from
// segment revenue + company totals.
export function nvdaDcSplit() {
  const pre = load('nvda_dc_share', null);
  if (Array.isArray(pre) && pre.length) {
    return pre.map((r) => ({ q: String(r.calendar_quarter).slice(0, 10), dc: r.dc_revenue, rest: r.total_revenue - r.dc_revenue, total: r.total_revenue, share: r.dc_share_pct }));
  }
  const seg = load('segment_revenue', []).filter((r) => r.ticker === 'NVDA' && r.segment === 'data_center');
  const tot = new Map(loadPublic('company_quarterly').filter((r) => r.ticker === 'NVDA' && r.revenue).map((r) => [r.calendar_quarter, r.revenue]));
  return seg.filter((r) => tot.has(r.calendar_quarter)).sort((a, b) => a.calendar_quarter.localeCompare(b.calendar_quarter)).map((r) => {
    const total = tot.get(r.calendar_quarter);
    return { q: r.calendar_quarter, dc: r.revenue, rest: total - r.revenue, total, share: (r.revenue / total) * 100 };
  });
}

export const qLabel = (iso) => { const d = new Date(iso.slice(0, 10) + 'T00:00:00Z'); return `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${d.getUTCFullYear()}`; };
export const usdB = (v) => (v == null ? '—' : `$${(v / 1e9).toFixed(Math.abs(v) < 1e11 ? 1 : 0)}B`); // one decimal under $100B, same as the guidance page
export const prettySeries = (s) => s.replace(/^NVDA/, 'NVIDIA').replace(/^INTC/, 'Intel');

// Steam survey months flagged as sampling glitches (is_survey_anomaly on the
// published vendor-share table). Empty until the pipeline publishes the flag.
export function surveyAnomalies() {
  return [...new Set(loadPublic('gpu_vendor_share_monthly').filter((r) => r.is_survey_anomaly).map((r) => String(r.month).slice(0, 10)))].sort();
}

// Steam survey language mix: months when Simplified Chinese jumped far above its usual share, and whether
// each fell back by the next month on file. A real change in who plays would last; these come and go.
// spikeOver: points above the median share that count as a spike. backWithin: months to look ahead.
export function languageSpikes(rows = loadPublic('steam_language_monthly'), { spikeOver = 15, backWithin = 3 } = {}) {
  const zh = rows.filter((r) => r.is_simplified_chinese === true || r.is_simplified_chinese === 'True' || r.language === 'Simplified Chinese')
    .map((r) => ({ month: String(r.month).slice(0, 10), share: +r.share_pct })).sort((a, b) => a.month.localeCompare(b.month));
  if (!zh.length) return { zh, median: null, spikes: [] };
  const s = zh.map((r) => r.share).sort((a, b) => a - b);
  const median = s.length % 2 ? s[(s.length - 1) / 2] : (s[s.length / 2 - 1] + s[s.length / 2]) / 2;
  const ym = (m) => +m.slice(0, 4) * 12 + +m.slice(5, 7);
  const spikes = zh.map((r, i) => ({ ...r, i })).filter((r) => r.share >= median + spikeOver).map((r) => {
    const next = zh.slice(r.i + 1).find((q) => ym(q.month) - ym(r.month) <= backWithin && q.share < median + spikeOver);
    const later = zh.slice(r.i + 1).some((q) => ym(q.month) - ym(r.month) <= backWithin);
    return { month: r.month, share: r.share, back: next ? { month: next.month, share: next.share } : null, pending: !later && r.i === zh.length - 1 };
  });
  return { zh, median, spikes };
}

// Pipeline source health (public/v1/status.json). is_stale may arrive as a string.
function readStatus() {
  const file = path.join(PUB, 'status.json');
  if (!fs.existsSync(file)) return [];
  try { return readJson(file).sources || []; } catch { return []; }
}
const STATUS = readStatus();
const truthy = (v) => v === true || v === 'true';
// For a chart fed by these sources: null when all fresh, else the oldest last-success date.
export function staleAsOf(sources = []) {
  const stale = STATUS.filter((s) => sources.includes(s.source) && truthy(s.is_stale));
  if (!stale.length) return null;
  const d = stale.map((s) => s.last_success_at).filter(Boolean).sort()[0];
  return d ? new Date(d).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }) : 'an earlier run';
}

// Keepa licence display info from public/v1/display/gpu_street_prices.json.
export function keepaInfo() {
  const file = path.join(PUB, 'display', 'gpu_street_prices.json');
  let m = {};
  if (fs.existsSync(file)) { try { m = readJson(file).meta || {}; } catch { m = {}; } }
  const archived = m.mode === 'archived';
  const on = m.archived_on ? new Date(String(m.archived_on).slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }) : null;
  // The export writes attribution as {text, url}; older snapshots wrote a string.
  const a = m.attribution;
  const attribution = typeof a === 'string' ? a : (a && typeof a.text === 'string' ? a.text : 'Data by Keepa');
  return { archived, archivedOn: on, attribution };
}

// NVIDIA data-center revenue per dollar of Big Tech (MSFT, GOOGL, AMZN, META) capex, same calendar quarter.
// Not a market share: the four aren't NVIDIA's only customers, and capex includes buildings and power.
// It's the steadier way to relate the two series; their quarter-to-quarter growth rates don't line up.
export function captureRatio() {
  const capex = new Map(load('hyperscaler_capex', []).filter((r) => r.ticker === 'TOTAL').map((r) => [String(r.calendar_quarter).slice(0, 10), r.capex]));
  return nvdaDcSplit().filter((r) => capex.get(r.q)).map((r) => ({ q: r.q, dc: r.dc, capex: capex.get(r.q), ratio: r.dc / capex.get(r.q) }));
}

// Quarter label that also names NVIDIA's own fiscal quarter, whose months run one ahead of the calendar
// (fiscal Q2 FY2027 = May to July 2026, shown here as calendar Q2 2026).
// Month NVIDIA's fiscal quarter ends in, for a calendar quarter start ("2026-04-01" -> "July 2026").
export const nvdaQEnd = (iso) => {
  const d = new Date(iso.slice(0, 10) + 'T00:00:00Z');
  return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 3, 1)).toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' });
};
// "early 2021", "mid-2021", "late 2021" for a calendar quarter start.
export const roughQ = (iso) => {
  const d = new Date(iso.slice(0, 10) + 'T00:00:00Z'); const q = Math.floor(d.getUTCMonth() / 3);
  return q === 0 ? `early ${d.getUTCFullYear()}` : q === 3 ? `late ${d.getUTCFullYear()}` : `mid-${d.getUTCFullYear()}`;
};
export const nvdaQLabel = (iso) => {
  const d = new Date(iso.slice(0, 10) + 'T00:00:00Z');
  const q = Math.floor(d.getUTCMonth() / 3) + 1;
  const m = (k) => new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + k, 1)).toLocaleString('en-US', { month: 'short', timeZone: 'UTC' });
  return `fiscal Q${q} FY${d.getUTCFullYear() + 1}, ${m(1)} to ${m(3)}`;
};

// Context an industry reader expects next to any GPU trend: things that move prices, revenue or survey
// share for reasons other than AI demand. Dates are approximate starts.
export const OTHER_DRIVERS = [
  { when: '2021 to mid-2022', what: 'Crypto mining boom, then bust', effect: 'Gaming card prices far above MSRP in 2021, then a gaming revenue collapse and channel inventory glut in 2022. Any gaming-share or price series that starts in 2021 starts at an extreme.' },
  { when: 'Oct 2022 onward', what: 'US export controls on AI chips to China, tightened in 2023 and 2025', effect: 'Reshape NVIDIA data-center revenue by region; the 2025 H20 restrictions brought a multi-billion-dollar charge that dents the series.' },
  { when: '2025 to 2026', what: 'US tariff threats on Chinese-made computer parts', effect: "USTR keeps deferring Section 301 tariffs on some Chinese-made products through exclusions, and extended its remaining 178 exclusions to January 9, 2027 (Federal Register 2026-22925). The notices don't say which exclusion covers graphics cards, so we don't claim one does. We found no change in tariffs on graphics cards during 2026, but can't confirm their exact duty status. A new tariff would land straight in US-only street prices." },
  { when: 'Late 2025 to 2026', what: 'DRAM and graphics-memory shortage as memory makers shift capacity to HBM for AI', effect: 'Micron says it moved DRAM supply to data-center and HBM products; trade press reported, without confirmation from NVIDIA, that GeForce RTX 50 supply was cut. Measured on this page.' },
  { when: 'Each GPU generation', what: 'Launch and end-of-life cycles', effect: 'New cards sell above MSRP for months; outgoing cards get discounted. A price index over a changing set of cards moves with the cycle.' },
  { when: 'Segment changes', what: 'Companies redraw their reporting lines', effect: 'NVIDIA stopped reporting Gaming on its own in fiscal 2027; AMD merged Client and Gaming in 2025; Intel recast its segments in 2024 and 2025. Growth rates across a redraw are not like for like.' },
];

// Steam share of DISCRETE GPUs among identified models, by vendor and month. The all-GPU share counts
// integrated graphics (most of Intel's ~6% and the Steam Deck / APUs for AMD), which says little about
// the graphics-card market. Changes are computed here on the same basis, and blanked when either month
// is a flagged survey glitch.
export function discreteShare() {
  const rows = loadPublic('gpu_vendor_share_monthly')
    .filter((r) => r.discrete_share_of_identified_pct != null)
    .map((r) => ({ month: String(r.month).slice(0, 10), vendor: r.vendor, discrete_share_of_identified_pct: r.discrete_share_of_identified_pct, share_pct: r.share_pct, is_survey_anomaly: !!r.is_survey_anomaly,
      p_yoy: r.discrete_yoy_change_pp, p_mom: r.discrete_mom_change_pp, discrete_yoy_basis: r.discrete_yoy_basis, discrete_yoy_spans_relabel: !!r.discrete_yoy_spans_relabel,
      common_models: r.discrete_yoy_common_models, common_now: r.discrete_yoy_common_weight_pct, common_then: r.discrete_yoy_common_weight_then_pct, unknown_pct: r.listed_unknown_pct }));
  const key = (m, v) => `${m}|${v}`;
  const by = new Map(rows.map((r) => [key(r.month, r.vendor), r]));
  const shift = (m, k) => { const d = new Date(m + 'T00:00:00Z'); d.setUTCMonth(d.getUTCMonth() - k); return d.toISOString().slice(0, 10); };
  const chg = (r, k) => { const p = by.get(key(shift(r.month, k), r.vendor)); return p && !p.is_survey_anomaly && !r.is_survey_anomaly ? r.discrete_share_of_identified_pct - p.discrete_share_of_identified_pct : null; };
  // Prefer the pipeline's changes (like for like across Valve's May 2026 relabel); fall back to
  // plain differences. Either way, no change is reported to or from a glitch month.
  const pick = (r, own, k) => (own === undefined || own === null || Number.isNaN(own) ? chg(r, k) : (chg(r, k) === null ? null : own));
  return rows.map(({ p_yoy, p_mom, ...r }) => ({ ...r, discrete_yoy_change_pp: pick(r, p_yoy, 12), discrete_mom_change_pp: pick(r, p_mom, 1) })).sort((a, b) => a.month.localeCompare(b.month));
}

// How fast each GPU generation spreads through Steam PCs, by months since launch (desktop and laptop
// parts together; share of all surveyed GPUs). A supply squeeze on gamers should show up as a slower
// climb than earlier generations at the same age. Steam lists only models above a small share
// threshold, so the first months of each generation are undercounted.
export const GENERATIONS = [
  { gen: 'RTX 30', vendor: 'NVIDIA', re: /RTX 30\d\d/, launch: '2020-09-01' },
  { gen: 'RTX 40', vendor: 'NVIDIA', re: /RTX 40\d\d/, launch: '2022-10-01' },
  { gen: 'RTX 50', vendor: 'NVIDIA', re: /RTX 50\d\d/, launch: '2025-01-01' },
  { gen: 'RX 6000', vendor: 'AMD', re: /RX 6\d\d\d/, launch: '2020-11-01' },
  { gen: 'RX 7000', vendor: 'AMD', re: /RX 7\d\d\d/, launch: '2022-12-01' },
  { gen: 'RX 9000', vendor: 'AMD', re: /RX 9\d\d\d/, launch: '2025-03-01' },
];
export function generationAdoption() {
  const bad = new Set(surveyAnomalies());
  const models = loadPublic('gpu_model_share_monthly');
  const out = [];
  for (const g of GENERATIONS) {
    const sums = new Map();
    for (const m of models) {
      const month = String(m.month).slice(0, 10);
      if (bad.has(month) || !g.re.test(m.gpu_model || '')) continue;
      sums.set(month, (sums.get(month) || 0) + (m.share_pct || 0));
    }
    const L = new Date(g.launch + 'T00:00:00Z');
    for (const [month, share] of sums) {
      const d = new Date(month + 'T00:00:00Z');
      const age = (d.getUTCFullYear() - L.getUTCFullYear()) * 12 + d.getUTCMonth() - L.getUTCMonth();
      if (age >= 0 && age <= 36) out.push({ gen: g.gen, vendor: g.vendor, age, month, share: Math.round(share * 100) / 100 });
    }
  }
  return out.sort((a, b) => a.gen.localeCompare(b.gen) || a.age - b.age);
}

// NVIDIA "Hyperscale" revenue as a share of its data-center revenue, where reported (fiscal 2027 on).
export function hyperscaleShare() {
  const seg = loadPublic('segment_revenue_quarterly').filter((r) => r.ticker === 'NVDA');
  const dc = new Map(seg.filter((r) => r.segment_group === 'data_center').map((r) => [String(r.calendar_quarter).slice(0, 10), r.revenue]));
  return seg.filter((r) => r.segment_raw === 'HyperscaleMember' && dc.get(String(r.calendar_quarter).slice(0, 10)))
    .map((r) => { const q = String(r.calendar_quarter).slice(0, 10); return { q, hyperscale: r.revenue, dc: dc.get(q), pct: (r.revenue / dc.get(q)) * 100 }; })
    .sort((a, b) => a.q.localeCompare(b.q));
}

// Free downloads, read from the pipeline's manifest so new datasets appear on their own.
// Allow-list by source: SEC filings, Steam, BLS, TSMC and Census only. Retail prices are
// licensed from Keepa for display on this site and must never be offered as a download,
// and market prices (Yahoo/Stooq) aren't ours to redistribute.
const RAW = 'https://raw.githubusercontent.com/bluevvindz/gpu-market-monitor/data/public/v1/';
const FREE_SOURCE = /SEC|EDGAR|Steam|Valve|Bureau of Labor|TSMC|Census/i;
const NEVER = /keepa|amazon|street|gpu_prices|stock_prices/i;
export function downloads() {
  const file = path.join(PUB, 'manifest.json');
  let m = { datasets: [] };
  if (fs.existsSync(file)) { try { m = readJson(file); } catch { m = { datasets: [] }; } }
  const ds = (m.datasets || [])
    .filter((d) => d.source && FREE_SOURCE.test(d.source.name) && !NEVER.test(d.name + ' ' + d.source.name) && d.name !== 'companies')
    .map((d) => ({ name: d.name, description: d.description, source: d.source.name, sourceUrl: d.source.url, csv: (d.files || []).find((f) => f.endsWith('.csv')), last: d.last_data_date }))
    .filter((d) => d.csv)
    .map((d) => ({ ...d, href: RAW + d.csv }));
  const extraFile = path.join(PUB, 'analytics', 'downloads', 'index.json');
  let extra = [];
  if (fs.existsSync(extraFile)) { try { extra = readJson(extraFile); } catch { extra = []; } }
  const EXTRA = {
    'downloads/revenue_history.csv': 'Clean quarterly revenue history for every series we forecast, from SEC filings.',
    'downloads/forecast_backtest.csv': 'Every backtest forecast with what actually happened, per model and for the model-picking procedure.',
    'downloads/guidance_vs_actual.csv': 'Each company\'s revenue guidance against what it then reported, from its earnings releases.',
  };
  const ex = (Array.isArray(extra) ? extra : []).filter((e) => EXTRA[e.file] && !NEVER.test(e.file))
    .map((e) => ({ name: e.file.replace(/^downloads\/|\.csv$/g, ''), description: EXTRA[e.file], source: 'SEC filings, analysed by GPU Market Monitor', href: RAW + 'analytics/' + e.file }));
  return [...ds, ...ex];
}

// How a company's results compared with its own guided range (analytics downloads CSV).
export function guidanceRecord(ticker) {
  const file = path.join(PUB, 'analytics', 'downloads', 'guidance_vs_actual.csv');
  if (!fs.existsSync(file)) return null;
  const [head, ...lines] = fs.readFileSync(file, 'utf8').trim().split('\n');
  const cols = head.split(',');
  const rows = lines.map((l) => Object.fromEntries(l.split(',').map((v, i) => [cols[i], v])))
    .filter((r) => r.ticker === ticker && r.actual && r.guide_high && r.guide_mid)
    .map((r) => ({ actual: +r.actual, high: +r.guide_high, mid: +r.guide_mid }));
  if (rows.length < 4) return null;
  const beat = rows.map((r) => (r.actual / r.mid - 1) * 100);
  return { n: rows.length, above: rows.filter((r) => r.actual > r.high).length, avgBeat: beat.reduce((s, v) => s + v, 0) / beat.length };
}

// Steam: Valve listed RX 9000 cards separately from May 2026 (before that they sat inside
// "AMD Radeon Graphics", which we class as integrated). The pipeline computes discrete changes
// that span that month like for like; label them so.
export const lflVs = (r, base = 'in a year') => (r && r.discrete_yoy_spans_relabel && r.discrete_yoy_basis === 'like_for_like' ? `${base}, like for like` : base);
export const relabelNote = (rows) => {
  if (!rows.some((r) => r.discrete_yoy_spans_relabel)) return '';
  const last = rows.filter((r) => r.discrete_yoy_spans_relabel && r.common_models > 0).sort((a, b) => a.month.localeCompare(b.month)).at(-1);
  const cover = last && last.common_now != null && last.common_then != null
    ? ` For ${new Date(last.month + 'T00:00:00Z').toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' })} that is ${last.common_models} cards, ${last.common_now.toFixed(1)}% of surveyed GPUs in that month and ${last.common_then.toFixed(1)}% a year before; each month's shares are re-based on those cards alone, so the year-on-year change and the level above it are measured on different sets.`
    : '';
  return ` AMD's step up in May 2026 is mostly Valve listing RX 9000 cards separately for the first time, so year-on-year changes across it count only cards listed under the same name at both ends, which leaves out new cards' own growth.${cover}`;
};

// A company results release newer than the latest quarter with segment detail (segments arrive
// with the 10-Q, which can follow the release by weeks).
export function newerRelease(ticker, lastQ) {
  const rel = loadPublic('earnings_releases').filter((r) => r.ticker === ticker && r.revenue_usd > 0 && String(r.calendar_quarter).slice(0, 10) > String(lastQ).slice(0, 10))
    .sort((a, b) => String(b.calendar_quarter).localeCompare(String(a.calendar_quarter)));
  return rel[0] || null;
}

// Model-picking backtest vs "same as last quarter", re-scored with abnormal stretches left out, so
// the publish verdict can be read against the pandemic and crypto cycles. Scores only the target
// quarters outside each stretch; the models were still trained on everything before each origin.
const era = (id) => ERAS.find((e) => e.id === id);
const span = (id) => [era(id).from, era(id).to];
export const REGIMES = [
  { key: 'all', label: 'All quarters', drop: [] },
  { key: 'no_pandemic', label: 'Without the pandemic', drop: [span('pandemic')] },
  { key: 'no_pandemic_crypto', label: 'Without the pandemic and both crypto cycles', drop: [span('crypto1'), span('pandemic'), span('crypto2')] },
  { key: 'since_2023', label: 'Since 2023 only', drop: [['1900-01-01', era('ai').from]], exclusiveEnd: true },
];
// Series that clear the 10% bar, split into those scored before the AI era and those scored only in it.
export function backtestPasses(summary, regime) {
  const byS = Object.fromEntries((regime || []).map((r) => [r.series, r]));
  const cleared = (summary || []).filter((s) => s.beats_naive);
  return { full: cleared.filter((s) => !byS[s.series]?.aiOnly), aiOnly: cleared.filter((s) => byS[s.series]?.aiOnly).map((s) => ({ ...s, first: byS[s.series].all.first })) };
}
// How each series that cleared the bar on quarters before 2023 holds up by era, for the methodology
// sentence. kind: 'pandemic-dependent' (fails without the pandemic, passes 15%+ without pandemic and
// crypto), 'boom-only' (passes, but what is left without the pandemic and crypto cycles is all AI-era),
// 'robust' (passes in every split with pre-2023 quarters left), else 'mixed'.
export function backtestStory(summary, regime) {
  const byS = Object.fromEntries((regime || []).map((r) => [r.series, r]));
  return backtestPasses(summary, regime).full.map((s) => {
    const r = byS[s.series] || {};
    const npc = r.no_pandemic_crypto;
    const kind = r.no_pandemic?.clears === false && npc?.clears && npc.gain >= 15 ? 'pandemic-dependent'
      : r.no_pandemic?.clears && npc?.clears && npc.first >= era('ai').from ? 'boom-only'
      : r.no_pandemic?.clears && npc?.clears ? 'robust' : 'mixed';
    return { series: s.series, margin: s.gate_margin_pts, first: r.all?.first, kind };
  });
}
export function regimeGate() {
  const file = path.join(PUB, 'analytics', 'downloads', 'forecast_backtest.csv');
  if (!fs.existsSync(file)) return [];
  const [head, ...lines] = fs.readFileSync(file, 'utf8').trim().split('\n');
  const cols = head.split(',');
  const rows = lines.map((l) => Object.fromEntries(l.split(',').map((v, i) => [cols[i], v])));
  const key = (r) => `${r.series}|${r.made_after_quarter}|${r.calendar_quarter}`;
  const naive = new Map(rows.filter((r) => r.model === 'naive').map((r) => [key(r), +r.abs_pct_error]));
  const proc = rows.filter((r) => r.model === 'procedure' && naive.has(key(r)));
  const out = [];
  for (const series of [...new Set(proc.map((r) => r.series))].sort()) {
    const res = { series };
    for (const g of REGIMES) {
      const p = proc.filter((r) => r.series === series && !g.drop.some(([a, b]) => { const q = r.calendar_quarter.slice(0, 10); return q >= a && (g.exclusiveEnd ? q < b : q <= b); }));
      if (p.length < 8) { res[g.key] = null; continue; }
      const m = p.reduce((s, r) => s + +r.abs_pct_error, 0) / p.length;
      const n = p.reduce((s, r) => s + naive.get(key(r)), 0) / p.length;
      const first = p.map((r) => r.calendar_quarter.slice(0, 10)).sort()[0];
      res[g.key] = { n: p.length, first, gain: (1 - m / n) * 100, clears: m <= 0.9 * n };
    }
    // Every scored quarter falls in the AI era: leaving out the older eras can't change the verdict.
    res.aiOnly = !!res.all && res.all.first >= era('ai').from;
    out.push(res);
  }
  return out;
}

// Guidance track record by market era. Overlaps resolve as AI era > pandemic > crypto > ordinary,
// so each quarter counts once (the pandemic and the second crypto boom overlap in 2020-22).
// Point guidance (low = high, Intel 2018-22) can't be "inside" a range, so it is counted apart.
const eraSpan = (id) => ERAS.find((e) => e.id === id);
export function guideEra(q) {
  const d = String(q).slice(0, 10);
  const inE = (id) => { const e = eraSpan(id); return e && d >= e.from && (!e.to || d <= e.to); };
  return inE('ai') ? 'ai' : inE('pandemic') ? 'pandemic' : inE('crypto1') || inE('crypto2') ? 'crypto' : 'ordinary';
}
const qLab = (iso) => { const d = new Date(String(iso).slice(0, 10) + 'T00:00:00Z'); return `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${d.getUTCFullYear()}`; };
export const GUIDE_ERAS = (() => {
  const c1 = eraSpan('crypto1'), c2 = eraSpan('crypto2'), p = eraSpan('pandemic'), ai = eraSpan('ai');
  const dayAfter = (iso) => { const d = new Date(iso + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + 1); return d.toISOString().slice(0, 10); };
  const c2from = [c2.from, dayAfter(p.to)].sort().at(-1);
  return [
    { key: 'ordinary', label: 'Ordinary quarters before 2023', short: 'ordinary quarters before 2023' },
    { key: 'crypto', label: `Crypto cycles (${qLab(c1.from)} to ${qLab(c1.to)}, ${qLab(c2from)} to ${qLab(c2.to)})`, short: 'crypto cycles' },
    { key: 'pandemic', label: `Pandemic shortage (${qLab(p.from)} to ${qLab(p.to)})`, short: 'the pandemic shortage' },
    { key: 'ai', label: `Since ${qLab(ai.from)}`, short: `since ${new Date(ai.from + 'T00:00:00Z').getUTCFullYear()}` },
  ];
})();
// rows: {calendar_quarter, guide_low, guide_mid, guide_high, actual}
export function guidanceByEra(rows) {
  const out = {};
  for (const g of GUIDE_ERAS) {
    const rs = rows.filter((r) => r.actual != null && r.guide_mid > 0 && guideEra(r.calendar_quarter) === g.key);
    const ranged = rs.filter((r) => r.guide_low != null && r.guide_high != null && r.guide_high > r.guide_low);
    const vs = rs.map((r) => (r.actual / r.guide_mid - 1) * 100);
    out[g.key] = {
      n: rs.length, ranged: ranged.length, point: rs.length - ranged.length,
      inside: ranged.filter((r) => r.actual >= r.guide_low && r.actual <= r.guide_high).length,
      above: ranged.filter((r) => r.actual > r.guide_high).length,
      below: ranged.filter((r) => r.actual < r.guide_low).length,
      avg: vs.length ? vs.reduce((a, v) => a + v, 0) / vs.length : null,
    };
  }
  return out;
}
// Company guidance vs our backtest procedure's next-quarter forecast, on the same quarters, by era.
// Guidance error is |midpoint - actual| / actual (ape_pct); ours is the procedure's 1-quarter-ahead
// abs_pct_error. Returns [{series, all: {n, guide, ours}, ordinary|crypto|pandemic|ai: {...} | null}].
export function guidanceVsModelByEra() {
  const read = (f) => {
    const file = path.join(PUB, 'analytics', 'downloads', f);
    if (!fs.existsSync(file)) return [];
    const [head, ...lines] = fs.readFileSync(file, 'utf8').trim().split('\n');
    const cols = head.split(',');
    return lines.map((l) => Object.fromEntries(l.split(',').map((v, i) => [cols[i], v])));
  };
  const guide = new Map(read('guidance_vs_actual.csv').filter((r) => r.ape_pct !== '' && r.series)
    .map((r) => [`${r.series}|${r.calendar_quarter.slice(0, 10)}`, +r.ape_pct]));
  const ours = read('forecast_backtest.csv').filter((r) => r.model === 'procedure' && r.quarters_ahead === '1')
    .map((r) => ({ series: r.series, q: r.calendar_quarter.slice(0, 10), ours: +r.abs_pct_error }))
    .filter((r) => guide.has(`${r.series}|${r.q}`));
  const agg = (rs) => (rs.length === 0 ? null : {
    n: rs.length,
    from: rs.map((r) => r.q).sort()[0],
    guide: rs.reduce((s, r) => s + guide.get(`${r.series}|${r.q}`), 0) / rs.length,
    ours: rs.reduce((s, r) => s + r.ours, 0) / rs.length,
  });
  return [...new Set(ours.map((r) => r.series))].sort().map((series) => {
    const rs = ours.filter((r) => r.series === series);
    const res = { series, all: agg(rs) };
    for (const e of GUIDE_ERAS) res[e.key] = agg(rs.filter((r) => guideEra(r.q) === e.key));
    return res;
  });
}
export function guidanceCsvRows(ticker) {
  const file = path.join(PUB, 'analytics', 'downloads', 'guidance_vs_actual.csv');
  if (!fs.existsSync(file)) return [];
  const [head, ...lines] = fs.readFileSync(file, 'utf8').trim().split('\n');
  const cols = head.split(',');
  const num = (v) => (v === '' || v == null ? null : +v);
  return lines.map((l) => Object.fromEntries(l.split(',').map((v, i) => [cols[i], v])))
    .filter((r) => r.ticker === ticker)
    .map((r) => ({ calendar_quarter: r.calendar_quarter, guide_low: num(r.guide_low), guide_mid: num(r.guide_mid), guide_high: num(r.guide_high), actual: num(r.actual) }));
}
