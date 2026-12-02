import fs from 'node:fs';
import path from 'node:path';

// Analytics JSON written by `python -m analytics.run` to $GMM_DATA_DIR/public/v1/analytics.
// GMM_DATA_DIR is relative to the repo root (the site builds from site/).
const ROOT = path.resolve(process.cwd(), '..');
const DIR = path.join(path.resolve(ROOT, process.env.GMM_DATA_DIR || 'data'), 'public', 'v1', 'analytics');

export function load(name, fallback = null) {
  const file = path.join(DIR, `${name}.json`);
  if (!fs.existsSync(file)) return fallback;
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

export function loadBriefings() {
  const dir = path.join(DIR, 'briefings');
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir).filter((f) => f.endsWith('.json')).sort().reverse()
    .map((f) => JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8')));
}

export const meta = load('meta', { sample: true, refreshed_at: null, sections: {} });

export const fmtUsd = (v) => v == null ? '—' : '$' + Math.round(v).toLocaleString('en-US');
export const fmtB = (v) => v == null ? '—' : '$' + (v / 1e9).toFixed(1) + 'B';
export const fmtPct = (v, d = 1) => v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}%`;
export const fmtPP = (v, d = 1) => v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)} pp`;
export const monthLabel = (iso) => new Date(iso + 'T00:00:00Z').toLocaleString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });
