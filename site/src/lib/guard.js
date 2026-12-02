// Build-time guard for stat tiles. Every change a tile shows must be computed
// on the same basis as the value next to it (the Steam bug: share of ALL GPUs
// shown with a change computed on share of IDENTIFIED GPUs). Tiles get their
// numbers through metric(), which reads both columns from the same row and
// throws, failing the site build, when the pair isn't registered below. A
// failed build leaves the last good site deployed.
import { meta } from './data.js';

// change column -> the value column it is computed from (see gmm/verify.py check_basis)
export const BASIS = {
  yoy_change_pp: 'share_pct',
  mom_change_pp: 'share_pct',
  identified_yoy_change_pp: 'share_of_identified_pct',
  identified_mom_change_pp: 'share_of_identified_pct',
  discrete_yoy_change_pp: 'discrete_share_of_identified_pct',
  discrete_mom_change_pp: 'discrete_share_of_identified_pct',
  revenue_yoy: 'revenue',
  revenue_qoq: 'revenue',
  capex_yoy: 'capex',
};

// "held: <reason> since <date>" from the verifier, or null.
export function heldReason(section, sections = meta.sections) {
  const v = section ? sections?.[section] : null;
  return typeof v === 'string' && v.startsWith('held') ? v.replace(/^held:?\s*/, '') || 'failed verification' : null;
}

export function metric(row, value, delta = null, { section = null, scale = 1, sections } = {}) {
  if (!row || !(value in row)) throw new Error(`Tile reads "${value}", which is not in its data row`);
  if (delta != null && BASIS[delta] !== value) {
    throw new Error(`Tile basis mismatch: "${delta}" is computed on "${BASIS[delta] ?? 'an unregistered basis'}" but the tile shows "${value}"`);
  }
  // Row-level flags from the pipeline: no comparison is shown against a flagged value.
  const flags = [row.is_survey_anomaly ? 'survey sampling swing this month' : null, row.quality_flag || null].filter(Boolean);
  const d = delta == null ? null : row[delta];
  return {
    value: row[value],
    delta: d == null || flags.length ? null : d * scale,
    held: heldReason(section, sections),
    flags,
    basis: delta ? `${value}/${delta}` : value,
  };
}
