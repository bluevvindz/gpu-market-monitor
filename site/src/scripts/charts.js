import * as Plot from '@observablehq/plot';

const VENDOR = { NVIDIA: '--nvidia', AMD: '--amd', Intel: '--intel', NVDA: '--nvidia', INTC: '--intel',
  'Data Center': '--seg-dc', Gaming: '--seg-gaming', Client: '--seg-client', Embedded: '--seg-other', Other: '--seg-other' };
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const colorFor = (k) => (VENDOR[k] ? css(VENDOR[k]) : null);

function colorScale(keys) {
  const fixed = keys.map(colorFor);
  if (fixed.every(Boolean)) return { domain: keys, range: fixed, legend: true };
  return { legend: true, scheme: 'tableau10' };
}

const parse = (rows, fields) => rows.map((r) => {
  const o = { ...r };
  for (const f of fields) if (typeof o[f] === 'string' && /^\d{4}-\d{2}-\d{2}/.test(o[f])) o[f] = new Date(o[f]);
  return o;
});

const quarterLabel = (d) => `${String(d.getUTCFullYear()).slice(2)}Q${Math.floor(d.getUTCMonth() / 3) + 1}`;

const DRAW = {
  line({ data, options: o }, width) {
    const rows = parse(data, [o.x]);
    const keys = o.z ? [...new Set(rows.map((r) => r[o.z]))] : [];
    const marks = [];
    if (o.zero) marks.push(Plot.ruleY([0]));
    if (o.ruleY != null) marks.push(Plot.ruleY([o.ruleY], { stroke: css('--muted'), strokeDasharray: '4 4' }));
    if (o.band) marks.push(Plot.areaY(rows, { x: o.x, y1: o.band[0], y2: o.band[1], fill: o.z, fillOpacity: 0.15 }));
    marks.push(Plot.lineY(rows, { x: o.x, y: o.y, stroke: o.z, strokeWidth: 2, tip: true }));
    return Plot.plot({
      width, height: o.height || 320, marginLeft: 56,
      y: { grid: true, label: o.yLabel, tickFormat: o.billions ? (d) => `$${d / 1e9}B` : undefined },
      x: { label: null },
      color: o.z ? colorScale(keys) : undefined, marks,
    });
  },
  bars({ data, options: o }, width) {
    const rows = parse(data, [o.x]);
    const keys = [...new Set(rows.map((r) => r[o.fill]))];
    return Plot.plot({
      width, height: o.height || 320, marginLeft: 56,
      y: { grid: true, label: o.yLabel, tickFormat: o.billions ? (d) => `$${d / 1e9}B` : undefined },
      x: { label: null, type: 'band', tickFormat: quarterLabel, interval: '3 months' },
      color: colorScale(keys),
      marks: [Plot.barY(rows, { x: o.x, y: o.y, fill: o.fill, tip: true }), Plot.ruleY([0])],
    });
  },
  forecast({ data, options: o }, width) {
    const rows = parse(data, ['calendar_quarter']).filter((r) => r.calendar_quarter >= new Date(o.since || '2022-01-01'));
    const actual = rows.filter((r) => r.kind === 'actual');
    const fc = rows.filter((r) => r.kind === 'forecast');
    const bridge = actual.length ? [{ ...actual.at(-1), p10: actual.at(-1).p50, p90: actual.at(-1).p50 }, ...fc] : fc;
    const accent = css('--accent');
    return Plot.plot({
      width, height: o.height || 260, marginLeft: 56,
      y: { grid: true, label: 'Revenue', tickFormat: (d) => `$${(d / 1e9).toFixed(d < 1e10 ? 1 : 0)}B`, zero: true },
      x: { label: null },
      marks: [
        Plot.areaY(bridge, { x: 'calendar_quarter', y1: 'p10', y2: 'p90', fill: accent, fillOpacity: 0.15 }),
        Plot.lineY(actual, { x: 'calendar_quarter', y: 'p50', stroke: css('--ink'), strokeWidth: 2, tip: true }),
        Plot.lineY(bridge, { x: 'calendar_quarter', y: 'p50', stroke: accent, strokeWidth: 2, strokeDasharray: '5 4', tip: true }),
      ],
    });
  },
  scatter({ data, options: o }, width) {
    return Plot.plot({
      width, height: o.height || 320, marginLeft: 56, grid: true,
      x: { label: o.xLabel }, y: { label: o.yLabel },
      marks: [
        Plot.dot(data, { x: o.x, y: o.y, fill: css('--accent'), r: 4, tip: true }),
        Plot.linearRegressionY(data, { x: o.x, y: o.y, stroke: css('--muted') }),
      ],
    });
  },
};

function render() {
  for (const el of document.querySelectorAll('figure[data-chart]')) {
    const spec = JSON.parse(el.dataset.chart);
    const width = Math.max(300, el.clientWidth);
    el.replaceChildren(DRAW[spec.kind](spec, width));
  }
}
render();
let t;
window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(render, 150); });
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', render);
