// The data every guarded sentence and every verdict reads, loaded once. Pass overrides in tests.
import { load } from './data.js';
import { nvdaDcSplit, captureRatio, discreteShare, loadPublic, regimeGate, languageSpikes, guidanceVsModelByEra } from './view.js';

export const r1 = (v) => (v == null || Number.isNaN(v) ? 'n/a' : Math.round(v * 10) / 10);
export const r2 = (v) => (v == null || Number.isNaN(v) ? 'n/a' : Math.round(v * 100) / 100);

export function corr(pairs) {
  const n = pairs.length;
  if (n < 3) return null;
  const mx = pairs.reduce((s, p) => s + p[0], 0) / n;
  const my = pairs.reduce((s, p) => s + p[1], 0) / n;
  let sxy = 0, sx = 0, sy = 0;
  for (const [x, y] of pairs) { sxy += (x - mx) * (y - my); sx += (x - mx) ** 2; sy += (y - my) ** 2; }
  return sx && sy ? sxy / Math.sqrt(sx * sy) : null;
}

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
    guideEras: guidanceVsModelByEra(),
    verdictState: load('verdicts', null),
    ...over,
  };
  return ctx;
}

