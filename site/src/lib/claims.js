// Claim guards. The site runs unattended, so every fixed sentence whose truth depends on the data
// is registered here with a test. If the latest data no longer supports the wording, the check
// fails: the pipeline doesn't publish the snapshot, site.yml doesn't deploy, the last good site
// stays live and an alert opens. Sentences built from the data itself (numbers, "rose"/"fell"
// picked from the value) need no entry; only wording that is fixed in a page does.
//
// Each claim:
//   id     stable name, used in alerts
//   page   the page file under src/pages whose text contains `quote`
//   quote  an exact substring of that page. A test fails if it disappears, so rewording a guarded
//          sentence means updating its guard in the same change.
//   shown  (ctx) => is the sentence on the page with this data? Hidden sentences aren't tested.
//   check  (ctx) => { ok, detail }: does the data still support it? detail is the evidence.
import { load } from './data.js';
import { nvdaDcSplit, captureRatio, discreteShare, loadPublic, regimeGate, languageSpikes } from './view.js';

const r1 = (v) => (v == null || Number.isNaN(v) ? 'n/a' : Math.round(v * 10) / 10);
const r2 = (v) => (v == null || Number.isNaN(v) ? 'n/a' : Math.round(v * 100) / 100);

function corr(pairs) {
  const n = pairs.length;
  if (n < 3) return null;
  const mx = pairs.reduce((s, p) => s + p[0], 0) / n;
  const my = pairs.reduce((s, p) => s + p[1], 0) / n;
  let sxy = 0, sx = 0, sy = 0;
  for (const [x, y] of pairs) { sxy += (x - mx) * (y - my); sx += (x - mx) ** 2; sy += (y - my) ** 2; }
  return sx && sy ? sxy / Math.sqrt(sx * sy) : null;
}

// Everything the claims read, loaded once. Pass overrides in tests.
export function context(over = {}) {
  const ctx = {
    split: nvdaDcSplit(),
    capture: captureRatio(),
    ladder: load('forecast_ladder', { summary: [] }),
    bottleneck: load('bottleneck', {}),
    memory: load('memory_squeeze', null),
    share: discreteShare(),
    language: loadPublic('steam_language_monthly'),
    squeezeTest: load('squeeze', { stats: {} })?.stats || {},
    quarterly: loadPublic('company_quarterly'),
    segments: load('segment_revenue', []),
    regime: regimeGate(),
    ...over,
  };
  return ctx;
}

// ---- shared tests (several pages make the same claim) ----

// "Capex and NVIDIA data-center revenue growth rates don't line up": quarter-over-quarter growth of
// the two, last 12 pairs, correlate below 0.5.
function capexGrowthUnlinked(ctx) {
  const c = ctx.capture || [];
  const g = c.slice(1).map((r, i) => [r.dc / c[i].dc - 1, r.capex / c[i].capex - 1]).slice(-12);
  const rho = corr(g);
  return { ok: rho != null && g.length >= 8 && rho < 0.5, detail: `correlation of quarterly growth, last ${g.length} quarters: ${r2(rho)} (must be below 0.5)` };
}

// Backtest summary: the series that have both a guidance error and our next-quarter error.
function guidanceVsModel(ctx) {
  const s = ctx.ladder?.summary || [];
  const both = s.filter((x) => x.guidance_same_quarters_mape_pct != null && x.h1_same_quarters_mape_pct != null);
  const better = both.filter((x) => x.guidance_same_quarters_mape_pct < x.h1_same_quarters_mape_pct);
  return { both, better };
}
function guidanceBeatsModels(ctx) {
  const { both, better } = guidanceVsModel(ctx);
  return { ok: both.length > 0 && better.length === both.length, detail: `guidance more accurate for ${better.length} of ${both.length} series compared (must be all)` };
}

// Intel's latest quarter: segment sum vs reported total, and its "Other" segment.
function intelOther(ctx) {
  const seg = (ctx.segments || []).filter((r) => r.ticker === 'INTC');
  const q = seg.map((r) => String(r.calendar_quarter)).sort().at(-1);
  const rows = seg.filter((r) => String(r.calendar_quarter) === q);
  const total = ctx.quarterly.find((r) => r.ticker === 'INTC' && String(r.calendar_quarter) === q)?.revenue;
  if (!q || !total) return null;
  const sum = rows.reduce((a, r) => a + (r.revenue || 0), 0);
  return { q: q.slice(0, 7), sum, total, excess: sum - total, other: rows.find((r) => r.segment === 'other')?.revenue };
}

// The memory episode the squeeze page charts starts here (retail indexes: September 2025 = 100).
const EPISODE = '2025-09';
const mem = (ctx) => ctx.memory?.headline || {};
const memShown = (ctx) => (ctx.memory?.dram_index || []).length > 0;
const pricesShown = (ctx) => memShown(ctx) && (ctx.memory?.gpu_premium || []).some((r) => !r.partial);

export const CLAIMS = [
  // ---------------- home page ----------------
  {
    id: 'home.dc-majority', page: 'index.astro',
    quote: 'With that mix, NVIDIA has every reason to favor data centers when supply is tight.',
    shown: (ctx) => ctx.split.length > 0,
    check: (ctx) => { const s = ctx.split.at(-1)?.share; return { ok: s >= 50, detail: `data-center share of NVIDIA revenue, latest quarter: ${r1(s)}% (must be at least 50%)` }; },
  },
  {
    id: 'home.capex-not-predictor', page: 'index.astro',
    quote: "Their quarter-to-quarter growth rates don't line up, so capex is context for the level, not a short-term predictor.",
    shown: (ctx) => ctx.capture.length > 0,
    check: capexGrowthUnlinked,
  },
  {
    id: 'home.guidance-beats-models', page: 'index.astro',
    quote: "on our backtests the companies' guidance was more accurate than our best model-picking procedure",
    shown: () => true,
    check: guidanceBeatsModels,
  },

  // ---------------- earnings ----------------
  {
    id: 'earnings.capex-not-predictor', page: 'earnings.astro',
    quote: "It is context for the level of data-center revenue, not a quarter-to-quarter predictor: the growth rates don't line up.",
    shown: (ctx) => ctx.capture.length > 0,
    check: capexGrowthUnlinked,
  },
  {
    id: 'earnings.capture-steady', page: 'earnings.astro',
    quote: 'What matters is how steady it has been.',
    shown: (ctx) => ctx.capture.length > 0,
    check: (ctx) => {
      const c = ctx.capture.slice(-10).map((r) => r.ratio);
      const lo = Math.min(...c), hi = Math.max(...c);
      return { ok: c.length >= 6 && hi / lo <= 1.5, detail: `NVIDIA data-center revenue per $1 of capex, last ${c.length} quarters: ${r2(lo)} to ${r2(hi)} (high/low must be at most 1.5)` };
    },
  },

  {
    id: 'earnings.intel-other-internal', page: 'earnings.astro',
    quote: "read Other's growth as internal transfers, not outside demand",
    // The page shows this only when Intel's segments exceed its reported total by more than 2%.
    shown: (ctx) => { const x = intelOther(ctx); return !!x && x.excess > 0.02 * x.total; },
    check: (ctx) => {
      const x = intelOther(ctx);
      const share = x.other ? x.excess / x.other : null;
      return { ok: share != null && share >= 0.5, detail: `Intel ${x.q}: segments sum to $${r1(x.sum / 1e9)}B vs reported $${r1(x.total / 1e9)}B; the $${r1(x.excess / 1e9)}B of internal sales is ${r1(share * 100)}% of Other's $${r1(x.other / 1e9)}B (must be 50%+)` };
    },
  },

  // ---------------- guidance ----------------
  {
    id: 'guidance.beats-models', page: 'guidance.astro',
    quote: "on our backtests, the companies' guidance has been more accurate than our best model-picking procedure",
    shown: () => true,
    check: guidanceBeatsModels,
  },

  // ---------------- bottleneck ----------------
  {
    id: 'bottleneck.mu-low-2023', page: 'bottleneck.astro',
    quote: "in 2023–24, when HBM for AI accelerators was in short supply, Micron's margin was low or negative",
    shown: (ctx) => (ctx.bottleneck.margins || []).length > 0,
    check: (ctx) => {
      const m = (ctx.bottleneck.margins || []).filter((r) => r.ticker === 'MU' && String(r.calendar_quarter) >= '2023-01-01' && String(r.calendar_quarter) < '2024-07-01').map((r) => r.operating_margin);
      const hi = Math.max(...m), lo = Math.min(...m);
      return { ok: m.length >= 4 && lo < 0 && hi < 25, detail: `Micron operating margin, 2023 to mid-2024: ${r1(lo)}% to ${r1(hi)}% (needs a negative quarter and none at 25% or more)` };
    },
  },
  {
    id: 'bottleneck.mu-capex-heavier', page: 'bottleneck.astro',
    quote: 'Micron owns its factories and spends far more of its sales on equipment',
    shown: (ctx) => (ctx.bottleneck.margins || []).length > 0,
    check: (ctx) => {
      const last = (t) => ctx.quarterly.filter((r) => r.ticker === t && r.capex_ttm && r.revenue_ttm).sort((a, b) => String(a.calendar_quarter).localeCompare(String(b.calendar_quarter))).at(-1);
      const mu = last('MU'), nv = last('NVDA');
      const a = mu && mu.capex_ttm / mu.revenue_ttm, b = nv && nv.capex_ttm / nv.revenue_ttm;
      return { ok: a != null && b != null && a >= 3 * b, detail: `capex as a share of sales, last four quarters: Micron ${r1(a * 100)}%, NVIDIA ${r1(b * 100)}% (Micron must be at least 3x)` };
    },
  },
  {
    id: 'bottleneck.growth-through-price', page: 'bottleneck.astro',
    quote: 'Revenue growing through price while bits grow modestly is consistent with a supply limit.',
    shown: (ctx) => { const l = (ctx.bottleneck.dram_price_volume || []).filter((r) => r.sales_change_pct != null).at(-1); return !!l && l.sales_change_pct > 0; },
    check: (ctx) => {
      const l = (ctx.bottleneck.dram_price_volume || []).filter((r) => r.sales_change_pct != null).at(-1);
      return { ok: l.price_share != null && l.price_share >= 0.5 && (l.bits_high_pct ?? l.volume_high_pct ?? 0) < (l.price_low_pct ?? 0), detail: `fiscal ${l.fiscal_year}: price share of growth ${r2(l.price_share)}, price up ${l.price_low_pct}–${l.price_high_pct}%, bits up ${l.bits_low_pct ?? l.volume_low_pct}–${l.bits_high_pct ?? l.volume_high_pct}% (price share must be at least 0.5 and bits must grow less than price)` };
    },
  },

  // ---------------- share ----------------
  {
    id: 'share.intel-integrated', page: 'share.astro',
    quote: "Intel's number there is almost all laptop and desktop integrated graphics, not Arc cards.",
    shown: (ctx) => ctx.share.length > 0,
    check: (ctx) => {
      const last = ctx.share.at(-1)?.month;
      const i = ctx.share.find((r) => r.month === last && r.vendor === 'Intel');
      // Intel's discrete share of named discrete GPUs bounds its discrete share of all GPUs from above.
      const integrated = i && i.share_pct > 0 ? 1 - i.discrete_share_of_identified_pct / i.share_pct : null;
      return { ok: integrated != null && integrated >= 0.75, detail: `Intel ${String(last).slice(0, 7)}: ${r1(i?.share_pct)}% of all GPUs, discrete at most ${r1(i?.discrete_share_of_identified_pct)} points of that, so at least ${r1(integrated * 100)}% is not Arc (must be 75%+)` };
    },
  },

  // ---------------- squeeze ----------------
  {
    // The short answer at the top of the page. The page only shows the "yes" branch when the cards sit 10+
    // points above their low and memory is up 1.5x+; this also requires the CPU control to stay flat,
    // since the "likeliest reason" is memory only while a product without graphics memory hasn't surged.
    id: 'squeeze.short-answer-yes', page: 'squeeze.astro',
    quote: 'Yes, since late 2025, and memory prices are the leading explanation.',
    shown: (ctx) => { const h = mem(ctx); return pricesShown(ctx) && h.gpu_latest_pct != null && h.trough_pct != null && h.gpu_latest_pct - h.trough_pct >= 10 && String(h.trough_month) >= '2025-09' && String(h.trough_month) <= '2025-12' && (h.dram_multiple >= 1.5 || h.kit_index_latest >= 150); },
    check: (ctx) => {
      const h = mem(ctx);
      const c = (ctx.memory.retail_controls || []).filter((r) => !r.partial && r.cpu_index != null && String(r.month) >= EPISODE).map((r) => r.cpu_index);
      const cpuHi = c.length ? Math.max(...c) : null;
      const lateLow = String(h.trough_month) >= '2025-09' && String(h.trough_month) <= '2025-12';
      const ok = h.gpu_latest_pct - h.trough_pct >= 10 && lateLow && (h.dram_multiple >= 1.5 || h.kit_index_latest >= 150) && (cpuHi == null || cpuHi <= 115);
      return { ok, detail: `low ${r1(h.trough_pct)}% in ${h.trough_month} (must be Sep–Dec 2025), card premium ${r1(h.trough_pct)}% low to ${r1(h.gpu_latest_pct)}% latest (must be 10 points+ up); DRAM multiple ${r2(h.dram_multiple)}, kit index ${r1(h.kit_index_latest)} (one must be 1.5x+); CPU index high ${r1(cpuHi)} (must stay at 115 or below)` };
    },
  },
  {
    id: 'squeeze.short-answer-no-dc-link', page: 'squeeze.astro',
    quote: 'shows no link that holds up in our test further down',
    shown: (ctx) => { const st = ctx.squeezeTest || {}; const h = mem(ctx); return pricesShown(ctx) && h.gpu_latest_pct - h.trough_pct >= 10 && String(h.trough_month) >= '2025-09' && String(h.trough_month) <= '2025-12' && (h.dram_multiple >= 1.5 || h.kit_index_latest >= 150) && !st.conclusive && st.slope_pp_per_pp != null; },
    check: (ctx) => { const st = ctx.squeezeTest || {}; return { ok: !st.conclusive && (st.p_value_ols >= 0.05 || st.p_value_without_it >= 0.05 || st.p_value >= 0.05), detail: `broader test conclusive = ${st.conclusive}; p = ${st.p_value} (Newey-West), ${st.p_value_ols} (OLS), ${st.p_value_without_it} leaving out the most influential quarter (must not be conclusive, and one of them must be 0.05 or more)` }; },
  },
  {
    id: 'squeeze.dc-share-flat', page: 'squeeze.astro',
    quote: 'The demand measure has stopped moving.',
    shown: () => true,
    check: (ctx) => {
      const s = ctx.split.slice(-9).map((r) => r.share);
      const lo = Math.min(...s), hi = Math.max(...s);
      return { ok: s.length >= 6 && hi - lo <= 10, detail: `data-center share, last ${s.length} quarters: ${r1(lo)}% to ${r1(hi)}% (range must be 10 points or less)` };
    },
  },
  {
    id: 'squeeze.through-memory', page: 'squeeze.astro',
    quote: 'The evidence points to memory as the channel through which AI demand reached gamers in 2026.',
    shown: memShown,
    check: (ctx) => {
      const h = mem(ctx);
      const prices = pricesShown(ctx);
      const rose = !prices || (h.gpu_latest_pct != null && h.gpu_base_pct != null && h.gpu_latest_pct - h.gpu_base_pct >= 5);
      return { ok: h.dram_multiple >= 1.5 && rose, detail: `Micron DRAM price multiple ${r2(h.dram_multiple)} (must be 1.5x+); card premium ${r1(h.gpu_base_pct)}% to ${r1(h.gpu_latest_pct)}% (must rise 5 points+)` };
    },
  },
  {
    id: 'squeeze.cards-followed', page: 'squeeze.astro',
    quote: 'Gaming card prices followed',
    shown: (ctx) => pricesShown(ctx) && mem(ctx).gpu_latest_pct != null,
    check: (ctx) => { const h = mem(ctx); return { ok: h.gpu_latest_pct - h.gpu_base_pct >= 5, detail: `typical card premium over MSRP: ${r1(h.gpu_base_pct)}% late 2025, ${r1(h.gpu_latest_pct)}% latest (must rise 5 points+)` }; },
  },
  {
    id: 'squeeze.second-rise', page: 'squeeze.astro',
    quote: "What's unusual is the second rise",
    shown: (ctx) => pricesShown(ctx) && mem(ctx).launch_pct != null && mem(ctx).trough_pct != null,
    check: (ctx) => { const h = mem(ctx); return { ok: h.gpu_latest_pct - h.trough_pct >= 5 && h.trough_pct < h.launch_pct, detail: `launch ${r1(h.launch_pct)}%, trough ${r1(h.trough_pct)}%, latest ${r1(h.gpu_latest_pct)}% (latest must be 5 points+ above the trough, trough below launch)` }; },
  },
  {
    id: 'squeeze.cpus-no-surge', page: 'squeeze.astro',
    quote: 'CPUs sell through the same retailer and channel and show no surge',
    shown: (ctx) => (ctx.memory?.retail_controls || []).some((r) => !r.partial && r.cpu_index != null),
    check: (ctx) => {
      const c = (ctx.memory.retail_controls || []).filter((r) => !r.partial && r.cpu_index != null && String(r.month) >= EPISODE).map((r) => r.cpu_index);
      const hi = Math.max(...c);
      return { ok: hi <= 115, detail: `desktop CPU index (Sep 2025 = 100), highest month since then: ${r1(hi)} (must stay at 115 or below)` };
    },
  },
  {
    id: 'squeeze.kits-before-cards', page: 'squeeze.astro',
    quote: 'Memory kits rose months before card prices did',
    shown: (ctx) => (ctx.memory?.retail_controls || []).some((r) => !r.partial && r.memory_index != null),
    check: (ctx) => {
      const ctrl = (ctx.memory.retail_controls || []).filter((r) => !r.partial && r.memory_index != null && String(r.month) >= EPISODE);
      const gp = (ctx.memory.gpu_premium || []).filter((r) => !r.partial && r.nvidia_pct != null && String(r.month) >= EPISODE);
      const kit = ctrl.find((r) => r.memory_index >= 120)?.month;
      const base = gp[0]?.nvidia_pct;
      const card = gp.find((r) => r.nvidia_pct >= base + 10)?.month;
      const gap = kit && card ? (new Date(card) - new Date(kit)) / 2.63e9 : null;
      return { ok: kit != null && card != null && gap >= 1.5, detail: `memory kits first 20%+ up: ${kit ?? 'never'}; NVIDIA card premium first 10 points up: ${card ?? 'never'}; lead ${r1(gap)} months (both must have risen, kits leading by 1.5 months or more)` };
    },
  },
  {
    id: 'squeeze.size-price-inseparable', page: 'squeeze.astro',
    quote: 'Memory size and card price move together too closely across the',
    shown: (ctx) => (ctx.memory?.cards || []).length > 0 || memShown(ctx),
    check: (ctx) => { const f = ctx.memory?.card_fit || {}; return { ok: f.separable === false, detail: `card fit: separable = ${f.separable}, correlation ${f.gb_msrp_correlation}, p = ${f.p_value_gb_controlling_price} (must not be separable)` }; },
  },
  {
    id: 'squeeze.pairs-disagree', page: 'squeeze.astro',
    quote: "The two pairs disagree, so this can't pin down a cost per GB.",
    shown: (ctx) => (ctx.memory?.card_fit?.same_chip_pairs || []).length > 0,
    check: (ctx) => {
      const p = ctx.memory.card_fit.same_chip_pairs;
      const per = p.map((x) => x.extra_rise_usd / x.extra_gb);
      const lo = Math.min(...per), hi = Math.max(...per);
      return { ok: p.length === 2 && (lo <= 0 || hi / lo >= 2), detail: `extra rise per extra GB: ${per.map((v) => `$${r1(v)}`).join(' vs ')} (exactly two pairs, differing in sign or by 2x+)` };
    },
  },

  // ---------------- share: survey language mix ----------------
  {
    id: 'share.language-spikes-reverse', page: 'share.astro',
    quote: 'so most of each jump is most likely a change in who Valve sampled, not in who plays.',
    shown: (ctx) => (ctx.language || []).length > 0,
    check: (ctx) => {
      const { median, spikes } = languageSpikes(ctx.language);
      const done = spikes.filter((x) => !x.pending && x.month >= '2019-01-01');
      const stuck = done.filter((x) => !x.back || Math.abs(x.back.share - median) >= 5);
      return { ok: done.length >= 2 && stuck.length === 0 && median >= 20 && median <= 30 && done.every((x) => x.share >= 45), detail: `Simplified Chinese median ${r1(median)}%; spikes 15+ points above it: ${done.map((x) => `${x.month.slice(0, 7)} ${r1(x.share)}% -> ${x.back ? `${x.back.month.slice(0, 7)} ${r1(x.back.share)}%` : 'did not fall back within 3 months'}`).join('; ') || 'none'} (median must be 20–30%; need 2+ spikes since 2019, each 45%+ and back within 5 points of the median within 3 months)` };
    },
  },

  {
    id: 'share.language-not-regulation', page: 'share.astro',
    quote: "They don't line up with China's gaming rules either",
    shown: (ctx) => (ctx.language || []).length > 0,
    check: (ctx) => {
      const { zh, median } = languageSpikes(ctx.language);
      const at = ['2021-09-01', '2021-12-01', '2022-01-01'].map((m) => [m, zh.find((r) => r.month === m)?.share]);
      return { ok: median != null && at.every(([, v]) => v != null && Math.abs(v - median) < 5), detail: `Simplified Chinese share ${at.map(([m, v]) => `${m.slice(0, 7)} ${r1(v)}%`).join(', ')} vs median ${r1(median)}% (each must be within 5 points)` };
    },
  },

  // ---------------- methodology ----------------
  {
    id: 'methodology.guidance-beats-models', page: 'methodology.astro',
    quote: "A company's own guidance has been more accurate than our next-quarter forecast for every company we can compare",
    shown: () => true,
    check: guidanceBeatsModels,
  },
  {
    id: 'methodology.one-series-cleared', page: 'methodology.astro',
    quote: 'Only one series beat "same as last quarter" by our 10% bar, and by a fraction of a point',
    shown: () => true,
    check: (ctx) => {
      const c = (ctx.ladder?.summary || []).filter((s) => s.beats_naive);
      return { ok: c.length === 1 && c[0].gate_margin_pts != null && c[0].gate_margin_pts < 1, detail: `series clearing the 10% bar: ${c.map((s) => `${s.series} by ${r2(s.gate_margin_pts)} pts`).join(', ') || 'none'} (must be exactly one, by under 1 point)` };
    },
  },
  {
    id: 'methodology.regime-split', page: 'methodology.astro',
    quote: 'scored without the pandemic quarters (Q2 2020 to Q1 2022) it fails, and without the crypto cycles as well it passes comfortably',
    shown: () => true,
    check: (ctx) => {
      const g = (ctx.regime || []).filter((r) => r.all?.clears);
      const x = g.length === 1 ? g[0] : null;
      const ok = !!x && x.no_pandemic?.clears === false && x.no_pandemic_crypto?.clears === true && x.no_pandemic_crypto.gain >= 15;
      return { ok, detail: x ? `${x.series}: all ${r1(x.all.gain)}%, without pandemic ${r1(x.no_pandemic?.gain)}%, without pandemic and crypto ${r1(x.no_pandemic_crypto?.gain)}% (needs exactly one passing series that fails without the pandemic and gains 15%+ without both)` : `series passing on all quarters: ${g.map((r) => r.series).join(', ') || 'none'} (must be exactly one)` };
    },
  },
  {
    id: 'methodology.dram-tripled', page: 'methodology.astro',
    quote: 'it fell while DRAM prices tripled',
    shown: memShown,
    check: (ctx) => { const x = mem(ctx).dram_multiple; return { ok: x != null && x >= 2.8, detail: `Micron DRAM price multiple: ${r2(x)} (must be 2.8x or more to say tripled)` }; },
  },
  {
    id: 'methodology.vendors-not-in-step', page: 'methodology.astro',
    quote: "NVIDIA's and AMD's cards didn't rise in step",
    shown: pricesShown,
    check: (ctx) => { const h = mem(ctx); return { ok: h.vendor_gap_pp != null && h.vendor_gap_pp >= 10, detail: `largest NVIDIA-AMD gap in premium: ${r1(h.vendor_gap_pp)} points (must be 10+)` }; },
  },
];

// The methodology page repeats three squeeze findings in its own words: same tests.
const byId = Object.fromEntries(CLAIMS.map((c) => [c.id, c]));
for (const [id, from, quote] of [
  ['methodology.kits-before-cards', 'squeeze.kits-before-cards', "Memory kits rose before card prices, but that is one episode, so we don't estimate a lag."],
  ['methodology.size-price-inseparable', 'squeeze.size-price-inseparable', 'memory size and price are too correlated to separate'],
  ['methodology.pairs-disagree', 'squeeze.pairs-disagree', 'the two same-chip 8 GB/16 GB pairs disagree'],
]) CLAIMS.push({ ...byId[from], id, page: 'methodology.astro', quote });

export function evaluate(ctx = context()) {
  return CLAIMS.map((c) => {
    let shown;
    try { shown = c.shown(ctx); } catch { shown = true; }
    if (!shown) return { id: c.id, page: c.page, quote: c.quote, status: 'not shown' };
    try {
      const { ok, detail } = c.check(ctx);
      return { id: c.id, page: c.page, quote: c.quote, status: ok ? 'pass' : 'fail', detail };
    } catch (e) {
      return { id: c.id, page: c.page, quote: c.quote, status: 'fail', detail: `could not evaluate: ${e.message}` };
    }
  });
}
