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
import { context, corr, r1, r2 } from './ctx.js';
import { verdictClaims, verdict, squeezeFacts } from './verdicts.js';
import { languageSpikes, backtestPasses, backtestStory } from './view.js';

export { context };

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
// The squeeze page's own test for card prices (hasPrices), independent of Micron's series.
const cardPrices = (ctx) => (ctx.memory?.gpu_premium || []).some((r) => !r.partial);
// The squeeze page's supporting sentences follow its short answer (verdicts.js): memory is named as the
// explanation only while the answer is a "yes".
const squeezeYes = (ctx) => String(verdict('squeeze.answer', ctx).key).startsWith('yes');
const yesHolds = (ctx) => { const f = squeezeFacts(ctx); return { ok: f.memKnown && f.cpuKnown && f.up >= 10 && f.memUp && f.cpuFlat, detail: `${f.detail} (needs cards 10+ points above the late-2025 low, memory up 1.5x+, CPUs at 115 or below)` }; };

export const CLAIMS = [
  // Home, earnings and guidance headline sentences are verdicts now (verdicts.js), added below.
  // ---------------- earnings ----------------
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
    // Home "Start here" card (audit 12): a sign at Micron, never a ranking of the supply chain.
    id: 'home.mu-margin-above', page: 'index.astro',
    quote: 'a sign of scarcity at Micron, though it can',
    shown: (ctx) => { const m = ctx.bottleneck.margin_summary || {}; return m.latest?.MU != null && m.latest?.NVDA != null && (m.episodes || []).some((e) => e.ongoing); },
    check: (ctx) => { const m = ctx.bottleneck.margin_summary; return { ok: m.latest.MU > m.latest.NVDA, detail: `latest operating margin: Micron ${r1(m.latest.MU)}%, NVIDIA ${r1(m.latest.NVDA)}% (Micron must be higher)` }; },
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
    id: 'squeeze.short-answer-no-dc-link', page: 'squeeze.astro',
    quote: 'shows no link that holds up in our test further down',
    shown: (ctx) => { const st = ctx.squeezeTest || {}; return squeezeYes(ctx) && !st.conclusive && st.slope_pp_per_pp != null; },
    check: (ctx) => { const st = ctx.squeezeTest || {}; return { ok: !st.conclusive && (st.p_value_ols >= 0.05 || st.p_value_without_it >= 0.05 || st.p_value >= 0.05), detail: `broader test conclusive = ${st.conclusive}; p = ${st.p_value} (Newey-West), ${st.p_value_ols} (OLS), ${st.p_value_without_it} leaving out the most influential quarter (must not be conclusive, and one of them must be 0.05 or more)` }; },
  },
  {
    // 2022: data-center sales barely moved while the rest, mostly gaming, fell (audit 13 wording).
    id: 'squeeze.2022-rest-fell', page: 'squeeze.astro',
    quote: "while data-center sales barely moved, because the rest of NVIDIA's revenue, mostly gaming, fell",
    shown: (ctx) => ctx.split.filter((r) => r.q.startsWith('2022')).length >= 2,
    check: (ctx) => {
      const y = ctx.split.filter((r) => r.q.startsWith('2022')); const a = y[0], z = y.at(-1);
      const dc = z.dc - a.dc, rest = z.rest - a.rest;
      const gam = (q) => (ctx.segments || []).find((r) => r.ticker === 'NVDA' && r.segment === 'gaming' && String(r.calendar_quarter).slice(0, 10) === q)?.revenue;
      const g = gam(z.q) != null && gam(a.q) != null ? gam(z.q) - gam(a.q) : null;
      return { ok: rest < 0 && Math.abs(dc) < Math.abs(rest) / 4 && g != null && g / rest >= 0.5,
        detail: `2022 (${a.q} to ${z.q}): data center ${r1(dc / 1e9)}B, rest ${r1(rest / 1e9)}B, gaming ${r1((g ?? NaN) / 1e9)}B (rest must fall, data center move under a quarter of it, gaming at least half of the fall)` };
    },
  },
  {
    id: 'squeeze.through-memory', page: 'squeeze.astro',
    quote: 'Our leading hypothesis is memory: makers shifted capacity toward the memory AI chips use',
    // Only with retail card prices on the page: Micron's DRAM prices alone can't show anything reached gamers (audit 11).
    shown: (ctx) => cardPrices(ctx) && squeezeYes(ctx),
    check: (ctx) => yesHolds(ctx),
  },
  {
    id: 'squeeze.cards-followed', page: 'squeeze.astro',
    quote: 'Gaming card prices followed',
    // The page says "followed" only after a 5-point rise; otherwise it states the two levels.
    shown: (ctx) => { const h = mem(ctx); return pricesShown(ctx) && h.gpu_latest_pct != null && !(h.launch_pct != null && h.trough_pct != null) && h.gpu_latest_pct - h.gpu_base_pct >= 5; },
    check: (ctx) => { const h = mem(ctx); return { ok: h.gpu_latest_pct - h.gpu_base_pct >= 5, detail: `typical card premium over MSRP: ${r1(h.gpu_base_pct)}% late 2025, ${r1(h.gpu_latest_pct)}% latest (must rise 5 points+)` }; },
  },
  {
    id: 'squeeze.second-rise', page: 'squeeze.astro',
    quote: "What's unusual is the second rise",
    // The page calls it a second rise only after 5+ points off the trough; otherwise it states the levels.
    shown: (ctx) => { const h = mem(ctx); return pricesShown(ctx) && h.launch_pct != null && h.trough_pct != null && h.gpu_latest_pct - h.trough_pct >= 5; },
    check: (ctx) => { const h = mem(ctx); return { ok: h.gpu_latest_pct - h.trough_pct >= 5 && h.trough_pct < h.launch_pct, detail: `launch ${r1(h.launch_pct)}%, trough ${r1(h.trough_pct)}%, latest ${r1(h.gpu_latest_pct)}% (latest must be 5 points+ above the trough, trough below launch)` }; },
  },
  {
    id: 'squeeze.cpus-no-surge', page: 'squeeze.astro',
    quote: 'CPUs sell through the same retailer and channel and show no surge',
    // The page picks this or "CPUs ... rose too" from the same 115 line.
    shown: (ctx) => (ctx.memory?.retail_controls || []).some((r) => !r.partial && r.cpu_index != null) && squeezeFacts(ctx).cpuFlat,
    check: (ctx) => {
      const c = (ctx.memory.retail_controls || []).filter((r) => !r.partial && r.cpu_index != null && String(r.month) >= EPISODE).map((r) => r.cpu_index);
      const hi = Math.max(...c);
      return { ok: hi <= 115, detail: `desktop CPU index (Sep 2025 = 100), highest month since then: ${r1(hi)} (must stay at 115 or below)` };
    },
  },
  {
    id: 'squeeze.cpus-rose-too', page: 'squeeze.astro',
    quote: 'CPUs sold through the same retailer rose too',
    shown: (ctx) => (ctx.memory?.retail_controls || []).some((r) => !r.partial && r.cpu_index != null) && squeezeFacts(ctx).cpuKnown && !squeezeFacts(ctx).cpuFlat,
    check: (ctx) => { const f = squeezeFacts(ctx); return { ok: f.cpuHi > 115, detail: `desktop CPU index high since Sep 2025: ${r1(f.cpuHi)} (must be above 115)` }; },
  },
  {
    id: 'squeeze.channel-memory', page: 'squeeze.astro',
    quote: 'Memory, our leading hypothesis for 2026, is not in this regression',
    shown: squeezeYes,
    check: yesHolds,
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
    id: 'methodology.strongest-channel', page: 'methodology.astro',
    quote: 'Our leading hypothesis for 2026, the memory shortage',
    shown: squeezeYes,
    check: yesHolds,
  },
  {
    // The pass list and each pass's era story are written from the data (methodology.astro, backtestStory);
    // these guards re-derive the conditions behind each fixed phrase from the regime table itself.
    id: 'methodology.passes-listed', page: 'methodology.astro',
    quote: 'beat "same as last quarter" by our 10% bar: ',
    shown: (ctx) => backtestPasses(ctx.ladder?.summary, ctx.regime).full.length > 0,
    check: (ctx) => {
      const c = backtestPasses(ctx.ladder?.summary, ctx.regime).full;
      const byS = Object.fromEntries((ctx.regime || []).map((r) => [r.series, r]));
      const bad = c.filter((s) => s.gate_margin_pts == null || s.gate_margin_pts <= 0 || !(byS[s.series]?.all?.first < '2023-01-01'));
      return { ok: bad.length === 0, detail: `passes scored before 2023: ${c.map((s) => `${s.series} by ${r2(s.gate_margin_pts)} pts from ${byS[s.series]?.all?.first}`).join(', ')}${bad.length ? `; not supported: ${bad.map((s) => s.series).join(', ')}` : ''}` };
    },
  },
  {
    id: 'methodology.none-cleared', page: 'methodology.astro',
    quote: 'None of the series scored before 2023 beat "same as last quarter" by our 10% bar.',
    shown: (ctx) => backtestPasses(ctx.ladder?.summary, ctx.regime).full.length === 0,
    check: (ctx) => ({ ok: (ctx.regime || []).every((r) => r.aiOnly || !r.all?.clears), detail: 'no series scored before 2023 clears on all quarters' }),
  },
  {
    id: 'methodology.regime-split', page: 'methodology.astro',
    quote: 'scored without the pandemic quarters (Q2 2020 to Q1 2022) it fails, and without the crypto cycles as well it passes comfortably',
    shown: (ctx) => backtestStory(ctx.ladder?.summary, ctx.regime).some((s) => s.kind === 'pandemic-dependent'),
    check: (ctx) => {
      const xs = backtestStory(ctx.ladder?.summary, ctx.regime).filter((s) => s.kind === 'pandemic-dependent').map((s) => (ctx.regime || []).find((r) => r.series === s.series));
      const ok = xs.every((x) => x && x.no_pandemic?.clears === false && x.no_pandemic_crypto?.clears === true && x.no_pandemic_crypto.gain >= 15);
      return { ok, detail: xs.map((x) => `${x.series}: all ${r1(x.all.gain)}%, without pandemic ${r1(x.no_pandemic?.gain)}%, without pandemic and crypto ${r1(x.no_pandemic_crypto?.gain)}%`).join('; ') + ' (fails without the pandemic, 15%+ gain without both)' };
    },
  },
  {
    id: 'methodology.boom-only', page: 'methodology.astro',
    quote: "starts in the pandemic and crypto boom; scored without those quarters, what is left falls in the AI boom",
    shown: (ctx) => backtestStory(ctx.ladder?.summary, ctx.regime).some((s) => s.kind === 'boom-only'),
    check: (ctx) => {
      const xs = backtestStory(ctx.ladder?.summary, ctx.regime).filter((s) => s.kind === 'boom-only').map((s) => (ctx.regime || []).find((r) => r.series === s.series));
      const ok = xs.every((x) => x && x.all.first >= '2020-04-01' && x.all.first < '2023-01-01' && x.no_pandemic_crypto?.first >= '2023-01-01');
      return { ok, detail: xs.map((x) => `${x.series}: scored from ${x.all.first}; without pandemic and crypto from ${x.no_pandemic_crypto?.first}`).join('; ') + ' (must start in 2020 Q2 to 2022, and without both eras only 2023+ remains)' };
    },
  },
  {
    // A series scored only since the AI era began clears "same as last quarter" with any trend model.
    id: 'methodology.ai-only-cleared', page: 'methodology.astro',
    quote: 'also cleared it, but every quarter it was scored on falls in the AI boom',
    shown: (ctx) => backtestPasses(ctx.ladder?.summary, ctx.regime).aiOnly.length > 0,
    check: (ctx) => {
      const a = backtestPasses(ctx.ladder?.summary, ctx.regime).aiOnly;
      return { ok: a.length === 1 && a[0].first >= '2023-01-01', detail: `series clearing the bar on AI-era quarters only: ${a.map((s) => `${s.series} from ${s.first}`).join(', ') || 'none'} (must be exactly one, first scored quarter 2023 or later)` };
    },
  },
  {
    // The verb ("roughly tripled", "roughly doubled") comes from the multiple (verdicts.js multWords).
    id: 'methodology.dram-rose', page: 'methodology.astro',
    quote: 'it fell while the average price Micron got for DRAM',
    shown: (ctx) => memShown(ctx) && mem(ctx).dram_multiple >= 1.5,
    check: (ctx) => { const x = mem(ctx).dram_multiple; return { ok: x != null && x >= 1.5, detail: `Micron DRAM price multiple: ${r2(x)} (must be 1.5x or more)` }; },
  },
  {
    id: 'methodology.vendors-not-in-step', page: 'methodology.astro',
    quote: "NVIDIA's and AMD's cards didn't rise in step",
    // The page leaves the clause out when the gap is under 10 points.
    shown: (ctx) => pricesShown(ctx) && mem(ctx).vendor_gap_pp >= 10,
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

// Every verdict variant's wording, with its rule (verdicts.js).
CLAIMS.push(...verdictClaims());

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
