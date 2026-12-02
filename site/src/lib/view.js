// Presentation-side helpers: small derived views over the published data.
// Reads only files the pipeline already publishes; never writes anything.
import fs from 'node:fs';
import path from 'node:path';
import { load } from './data.js';

const ROOT = path.resolve(process.cwd(), '..');
const PUB = path.join(path.resolve(ROOT, process.env.GMM_DATA_DIR || 'data'), 'public', 'v1');

// public/v1/<name>.json is { meta, data }.
export function loadPublic(name, fallback = []) {
  const file = path.join(PUB, `${name}.json`);
  if (!fs.existsSync(file)) return fallback;
  const j = JSON.parse(fs.readFileSync(file, 'utf8'));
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
export const usdB = (v) => (v == null ? '—' : `$${(v / 1e9).toFixed(Math.abs(v) < 1e10 ? 1 : 0)}B`);
export const prettySeries = (s) => s.replace(/^NVDA/, 'NVIDIA').replace(/^INTC/, 'Intel');

// Steam survey months flagged as sampling glitches (is_survey_anomaly on the
// published vendor-share table). Empty until the pipeline publishes the flag.
export function surveyAnomalies() {
  return [...new Set(loadPublic('gpu_vendor_share_monthly').filter((r) => r.is_survey_anomaly).map((r) => String(r.month).slice(0, 10)))].sort();
}

// Pipeline source health (public/v1/status.json). is_stale may arrive as a string.
function readStatus() {
  const file = path.join(PUB, 'status.json');
  if (!fs.existsSync(file)) return [];
  try { return JSON.parse(fs.readFileSync(file, 'utf8')).sources || []; } catch { return []; }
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
  if (fs.existsSync(file)) { try { m = JSON.parse(fs.readFileSync(file, 'utf8')).meta || {}; } catch { m = {}; } }
  const archived = m.mode === 'archived';
  const on = m.archived_on ? new Date(String(m.archived_on).slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }) : null;
  return { archived, archivedOn: on, attribution: m.attribution || 'Data by Keepa' };
}
