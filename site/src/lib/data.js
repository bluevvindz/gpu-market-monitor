import fs from 'node:fs';
import path from 'node:path';

// Analytics JSON written by `python -m analytics.run` to $GMM_DATA_DIR/public/v1/analytics.
// GMM_DATA_DIR is relative to the repo root (the site builds from site/).
const ROOT = path.resolve(process.cwd(), '..');
const DIR = path.join(path.resolve(ROOT, process.env.GMM_DATA_DIR || 'data'), 'public', 'v1', 'analytics');

// Python can write Infinity/NaN for a growth rate from a zero base. They are not valid JSON,
// and one such value must not stop the whole site from deploying: read them as null.
const NON_FINITE = /(?<=[:\[,]\s*)-?(?:Infinity|NaN)(?=\s*[,\]}])/g;
export function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8').replace(NON_FINITE, 'null'));
}

export function load(name, fallback = null) {
  const file = path.join(DIR, `${name}.json`);
  if (!fs.existsSync(file)) return fallback;
  return readJson(file);
}

export function loadBriefings() {
  const dir = path.join(DIR, 'briefings');
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir).filter((f) => f.endsWith('.json')).sort().reverse()
    .map((f) => readJson(path.join(dir, f)));
}

export const meta = load('meta', { sample: true, refreshed_at: null, sections: {} });

export const fmtUsd = (v) => v == null ? '—' : '$' + Math.round(v).toLocaleString('en-US');
export const fmtB = (v) => v == null ? '—' : '$' + (v / 1e9).toFixed(1) + 'B';
export const fmtPct = (v, d = 1) => v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}%`;
export const fmtPP = (v, d = 1) => v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)} pp`;
export const monthLabel = (iso) => new Date(iso + 'T00:00:00Z').toLocaleString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });
