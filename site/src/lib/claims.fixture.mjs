// Test data shared by claims.test.mjs and verdicts.test.mjs.
// A data snapshot that supports every claim.
const quarters = Array.from({ length: 13 }, (_, i) => `20${23 + Math.floor(i / 4)}-${String((i % 4) * 3 + 1).padStart(2, '0')}-01`);
export const good = () => ({
  split: [
    // 2022: data center flat while the rest, mostly gaming, fell
    { q: '2022-01-01', dc: 3.75e9, rest: 4.0e9, total: 7.75e9, share: 48 }, { q: '2022-10-01', dc: 3.62e9, rest: 2.0e9, total: 5.62e9, share: 64 },
    ...quarters.map((q, i) => ({ q, dc: 10 + i, rest: 1, total: 11 + i, share: 88 + (i % 3) })),
  ],
  capture: quarters.map((q, i) => ({ q, dc: 10 * 1.1 ** i, capex: 20 * (i % 2 ? 1.25 : 0.95) ** i, ratio: 0.5 + (i % 3) * 0.03 })),
  ladder: { summary: [
    { series: 'NVDA total', beats_naive: true, gate_margin_pts: 0.06, guidance_same_quarters_mape_pct: 5, h1_same_quarters_mape_pct: 10 },
    { series: 'AMD total', beats_naive: false, gate_margin_pts: -2, guidance_same_quarters_mape_pct: 4, h1_same_quarters_mape_pct: 12 },
  ] },
  bottleneck: {
    margins: [
      { ticker: 'MU', calendar_quarter: '2023-01-01', operating_margin: -40 }, { ticker: 'MU', calendar_quarter: '2023-04-01', operating_margin: -30 },
      { ticker: 'MU', calendar_quarter: '2023-10-01', operating_margin: 3 }, { ticker: 'MU', calendar_quarter: '2024-04-01', operating_margin: 19 },
    ],
    margin_summary: { latest: { NVDA: 66, MU: 80 }, episodes: [{ ongoing: true }] },
    dram_price_volume: [{ fiscal_year: 2026, sales_change_pct: 252, price_share: 0.82, price_low_pct: 179, price_high_pct: 181, bits_low_pct: 24, bits_high_pct: 26 }],
    customers: [{ kind: 'year', period_end: '2026-01-25', fiscal_label: 'FY2026', customers_10pct: 2, combined_pct: 36 }],
  },
  memory: {
    headline: { dram_multiple: 3.1, gpu_base_pct: 5, gpu_latest_pct: 40, vendor_gap_pp: 18, launch_pct: 43, trough_pct: 3, trough_month: '2025-11' },
    dram_index: [{ month: '2025-07-01', index: 100 }],
    gpu_premium: [{ month: '2024-01-01', nvidia_pct: -20, all_pct: -15 }, { month: '2025-09-01', nvidia_pct: 5, all_pct: 6 }, { month: '2025-12-01', nvidia_pct: 8, all_pct: 3 }, { month: '2026-03-01', nvidia_pct: 30, all_pct: 40 }],
    retail_controls: [{ month: '2019-07-01', memory_index: 150, cpu_index: 160 }, { month: '2025-09-01', memory_index: 100, cpu_index: 100 }, { month: '2025-11-01', memory_index: 160, cpu_index: 98 }],
    cards: [{ card: 'x' }],
    card_fit: { separable: false, same_chip_pairs: [{ extra_gb: 8, extra_rise_usd: 120 }, { extra_gb: 8, extra_rise_usd: 20 }] },
  },
  regime: [
    { series: 'AMD total', all: { gain: -10, clears: false }, no_pandemic: { gain: -11, clears: false }, no_pandemic_crypto: { gain: 2, clears: false } },
    { series: 'NVDA total', aiOnly: false, all: { gain: 10.4, clears: true, first: '2014-01-01' }, no_pandemic: { gain: 7.9, clears: false }, no_pandemic_crypto: { gain: 21, clears: true } },
  ],
  guideEras: [
    { series: 'NVDA total', all: { n: 40, guide: 3, ours: 9 }, ordinary: { n: 20, guide: 3, ours: 8 }, crypto: { n: 6, guide: 4, ours: 12 }, pandemic: { n: 7, guide: 3, ours: 10 }, ai: { n: 12, guide: 5, ours: 11 } },
    { series: 'AMD total', all: { n: 30, guide: 3, ours: 7 }, ordinary: { n: 20, guide: 3, ours: 6 }, crypto: null, pandemic: { n: 2, guide: 9, ours: 3 }, ai: { n: 12, guide: 2, ours: 8 } },
  ],
  squeezeTest: { conclusive: false, slope_pp_per_pp: 0.4, p_value: 0.011, p_value_ols: 0.097, p_value_without_it: 0.185 },
  language: [['2021-09-01', 24.6], ['2021-12-01', 24.9], ['2022-01-01', 24.1], ['2025-01-01', 24], ['2025-02-01', 50], ['2025-03-01', 25], ['2026-01-01', 23], ['2026-02-01', 54], ['2026-04-01', 23], ['2026-11-01', 22]]
    .map(([month, share_pct]) => ({ month, language: 'Simplified Chinese', share_pct, is_simplified_chinese: true })),
  share: [{ month: '2026-11-01', vendor: 'Intel', share_pct: 5.8, discrete_share_of_identified_pct: 1.1 }],
  segments: [{ ticker: 'NVDA', calendar_quarter: '2022-01-01', segment: 'gaming', revenue: 3.6e9 }, { ticker: 'NVDA', calendar_quarter: '2022-10-01', segment: 'gaming', revenue: 1.8e9 },
    { ticker: 'INTC', calendar_quarter: '2026-07-01', segment: 'client', revenue: 8 }, { ticker: 'INTC', calendar_quarter: '2026-07-01', segment: 'other', revenue: 7 }],
  quarterly: [
    { ticker: 'INTC', calendar_quarter: '2026-07-01', revenue: 10 },
    { ticker: 'MU', calendar_quarter: '2026-07-01', capex_ttm: 20, revenue_ttm: 80 },
    { ticker: 'NVDA', calendar_quarter: '2026-07-01', capex_ttm: 7, revenue_ttm: 300 },
  ],
});
