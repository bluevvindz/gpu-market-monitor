// Quarterly charts draw one column per row, so a quarter with no data would simply vanish and the
// columns either side would sit next to each other (audit 13: NVIDIA's chart showed 34 quarters
// across a 38-quarter span). quarterGrid puts every calendar quarter between the first and last row
// back, as an explicit gap that is labelled and never drawn as zero.

const qIndex = (iso) => { const d = new Date(String(iso).slice(0, 10) + 'T00:00:00Z'); return d.getUTCFullYear() * 4 + Math.floor(d.getUTCMonth() / 3); };
const qIso = (i) => `${Math.floor(i / 4)}-${String((i % 4) * 3 + 1).padStart(2, '0')}-01`;

export function quarterGrid(rows, { key = 'q', label = 'not on file', fill = () => ({}) } = {}) {
  if (!rows.length) return [];
  const by = new Map(rows.map((r) => [qIndex(r[key]), r]));
  const idx = [...by.keys()];
  const out = [];
  for (let i = Math.min(...idx); i <= Math.max(...idx); i++) {
    out.push(by.get(i) ?? { [key]: qIso(i), gap: true, label, ...fill(qIso(i)) });
  }
  return out;
}
