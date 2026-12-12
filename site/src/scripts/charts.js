// Draws every <figure data-chart> with Observable Plot, using the site's CSS tokens
// so charts follow light/dark mode. Each chart gets a crosshair/hover tip and,
// under the figure, a data-table view built from the same rows.
import * as Plot from '@observablehq/plot';
import { erasWithin } from '../lib/eras.js';

const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const color = (v) => (v && v.startsWith('--') ? css(v) : v);

const toDate = (s) => (s instanceof Date ? s : new Date(String(s).length <= 10 ? s + 'T00:00:00Z' : s));
const qLabel = (d) => `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${d.getUTCFullYear()}`;
const mLabel = (d) => d.toLocaleString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });

const FMT = {
  usdB: (v) => (v == null ? '—' : `$${(v / 1e9).toFixed(Math.abs(v) < 1e11 ? 1 : 0)}B`),
  usdBAxis: (v) => (v === 0 ? '$0' : `$${(v / 1e9).toLocaleString('en-US', { maximumFractionDigits: 1 })}B`),
  pct: (v) => (v == null ? '—' : `${(+v).toFixed(1)}%`),
  pctAxis: (v) => `${v}%`,
  num: (v) => (v == null ? '—' : (+v).toLocaleString('en-US', { maximumFractionDigits: 2 })),
};
const fmt = (k) => FMT[k] || FMT.num;

function base(width, o) {
  return {
    width, height: o.height || 320,
    marginTop: o.marginTop ?? 24, marginRight: o.marginRight ?? 16, marginBottom: 30, marginLeft: o.marginLeft ?? 52,
    style: { fontSize: '12px', color: css('--ink-2'), background: 'transparent', overflow: 'visible' },
  };
}
const gridY = (o, extra = {}) => ({
  grid: true, label: null, tickSize: 0, tickPadding: 8, ticks: o.yTicks ?? 5,
  tickFormat: o.yFormat ? (FMT[o.yFormat + 'Axis'] || FMT[o.yFormat]) : undefined, nice: true, ...extra,
});
const axisX = (o, extra = {}) => ({ label: null, tickSize: 0, tickPadding: 10, ...extra });

function annotations(o, top) {
  if (!o.annotate) return [];
  const rows = o.annotate.map((a) => ({ ...a, x: toDate(a.x) }));
  return [
    Plot.ruleX(rows, { x: 'x', stroke: css('--ink-3'), strokeWidth: 1, strokeDasharray: '2 3' }),
    Plot.text(rows, { x: 'x', y: top, text: 'label', textAnchor: 'start', dx: 6, dy: -2, fill: css('--ink-2'), fontSize: 11, fontWeight: 550, lineWidth: 14 }),
  ];
}

// Shaded periods, e.g. o.shade = [{ from: '2021-01-01', to: '2022-12-31', label: 'Crypto cycle' }].
// Drawn under everything else so it reads as context, not data.
function shades(o, top) {
  if (!o.shade) return [];
  const rows = o.shade.map((s) => ({ ...s, x1: toDate(s.from), x2: toDate(s.to) }));
  return [
    Plot.rect(rows, { x1: 'x1', x2: 'x2', fill: css('--ink-3'), fillOpacity: 0.09 }),
    Plot.text(rows, { x: 'x1', y: top, frameAnchor: top == null ? 'top' : undefined, text: 'label', textAnchor: 'start', dx: 4, dy: top == null ? 4 : -2, fill: css('--ink-2'), fontSize: 11, fontStyle: 'italic' }),
  ];
}

// Market eras (o.eras = true, or a list of ids from lib/eras.js): the same quiet bands on every chart,
// from one list of dates. Only eras the chart's own dates reach are drawn. Where two overlap, the
// overlap reads darker and the second label drops to its own row. On a narrow screen the labels
// shorten, and a band too thin to carry even that goes unlabelled (the "View data" note names it).
function eraBands(o, xs, width) {
  if (!o.eras || !xs.length) return [];
  const min = Math.min(...xs), max = Math.max(...xs);
  const plotW = Math.max(1, width - 70);
  return erasWithin(o.eras, min, max).map((e) => {
    const px = ((e.to - e.from) / Math.max(1, max - min)) * plotW;
    const label = px >= e.label.length * 6.2 ? e.label : px >= e.short.length * 6.2 ? e.short : '';
    return { ...e, x1: new Date(e.from), x2: new Date(e.to), text: label };
  });
}
function eraMarks(bands) {
  if (!bands.length) return [];
  return [
    Plot.rect(bands, { x1: 'x1', x2: 'x2', fill: css('--ink-3'), fillOpacity: 0.07 }),
    // dy must be a constant in Plot, so each label row gets its own text mark.
    ...[...new Set(bands.map((b) => b.row))].map((row) => Plot.text(bands.filter((b) => b.text && b.row === row), { x: 'x1', frameAnchor: 'top', text: 'text', textAnchor: 'start', dx: 4, dy: 4 + row * 13, fill: css('--ink-3'), fontSize: 10.5, fontStyle: 'italic' })),
  ];
}

const DRAW = {
  // Stacked columns, one per period. o.keys = [[field, label, colorVar], ...] bottom to top.
  stack({ data, options: o }, width) {
    const rows = data.map((r) => ({ ...r, x: toDate(r[o.x]) }));
    const long = rows.flatMap((r) => o.keys.map(([k, label]) => ({ x: r.x, key: label, v: r[k] ?? 0 })));
    const max = Math.max(...rows.map((r) => o.keys.reduce((s, [k]) => s + (r[k] || 0), 0)));
    const f = fmt(o.yFormat);
    // o.totalKey: the tooltip's Total is that field (e.g. reported revenue), not the sum of the drawn parts.
    const tipRows = rows.map((r) => ({ x: r.x, total: o.keys.reduce((s, [k]) => s + (r[k] || 0), 0), shown: o.totalKey ? r[o.totalKey] : null, r }));
    const n = rows.length;
    const bw = Math.max(2, Math.min(24, (width - 70) / n - 3));
    return Plot.plot({
      ...base(width, o),
      x: axisX(o, { type: 'band', tickFormat: (d) => (d.getUTCMonth() === 0 && (width > 560 || d.getUTCFullYear() % 2 === 0) ? String(d.getUTCFullYear()) : ''), padding: 0.1 }),
      y: gridY(o, { domain: [0, max * 1.08] }),
      color: { domain: o.keys.map((k) => k[1]), range: o.keys.map((k) => color(k[2])) },
      marks: [
        ...eraBands(o, rows.map((r) => +r.x), width).flatMap((b) => {
          const inRange = rows.filter((r) => +r.x >= b.from && +r.x <= b.to);
          return inRange.length ? [
            Plot.barY(inRange, { x: 'x', y1: 0, y2: max * 1.08, fill: css('--ink-3'), fillOpacity: 0.07, inset: -((width - 70) / n) * 0.05 }),
            ...(b.text ? [Plot.text([inRange[0]], { x: 'x', frameAnchor: 'top', text: () => b.text, textAnchor: 'start', dx: -bw / 2 + 3, dy: 4 + b.row * 13, fill: css('--ink-3'), fontSize: 10.5, fontStyle: 'italic' })] : []),
          ] : [];
        }),
        ...(o.shade ? o.shade.flatMap((sh) => {
          const inRange = rows.filter((r) => r.x >= toDate(sh.from) && r.x <= toDate(sh.to));
          return inRange.length ? [
            Plot.barY(inRange, { x: 'x', y1: 0, y2: max * 1.08, fill: css('--ink-3'), fillOpacity: 0.09, inset: -1 }),
            Plot.text([inRange[0]], { x: 'x', y: max * 1.04, text: () => sh.label, textAnchor: 'start', dx: -bw / 2, fill: css('--ink-2'), fontSize: 11, fontStyle: 'italic', lineWidth: 10 }),
          ] : [];
        }) : []),
        Plot.gridY({ stroke: css('--grid'), strokeOpacity: 1 }),
        Plot.barY(long, Plot.stackY({ x: 'x', y: 'v', fill: 'key', order: o.keys.map((k) => k[1]), inset: 0, insetLeft: 0, insetRight: 0, stroke: css('--surface'), strokeWidth: 1, rx: 0 })),
        Plot.ruleY([0], { stroke: css('--rule-strong') }),
        ...(o.annotate ? (() => {
          const a = o.annotate.map((x) => ({ ...x, x: toDate(x.x) }));
          return [Plot.text(a, { x: 'x', y: max * 1.04, text: 'label', textAnchor: 'start', dx: -bw / 2, fill: css('--ink-2'), fontSize: 11, fontWeight: 550, lineWidth: 12 }),
            Plot.tickX(a, { x: 'x', y1: 0, y2: max * 0.98, stroke: css('--ink-3'), strokeDasharray: '2 3' })];
        })() : []),
        Plot.tip(tipRows, Plot.pointerX({
          x: 'x', y: 'total', fill: css('--surface'), stroke: css('--rule-strong'),
          title: (d) => [`${o.periodLabel === 'month' ? mLabel(d.x) : qLabel(d.x)}${d.r.label ? ' · ' + d.r.label : ''}`, ...[...o.keys].reverse().map(([k, l]) => `${l}: ${f(d.r[k])}`), o.tipTotal ? `${o.totalLabel || 'Total'}: ${f(d.shown ?? (d.r.gap ? null : d.total))}` : null, o.tipExtra ? o.tipExtra.map(([k, l, fk]) => `${l}: ${fmt(fk)(d.r[k])}`).join('\n') : null].filter(Boolean).join('\n'),
        })),
      ],
    });
  },

  // Lines with direct end labels. o.series = [[name, colorVar], ...] (z values); o.z = field.
  lines({ data, options: o }, width) {
    // o.xNumeric: x is a plain number (e.g. months since launch), tooltip reads o.xTipPrefix + n + o.xTipSuffix.
    const rows = data.map((r) => ({ ...r, x: o.xNumeric ? +r[o.x] : toDate(r[o.x]) }));
    const series = o.series || [[null, o.color || '--accent']];
    const zOf = (r) => (o.z ? r[o.z] : null);
    const f = fmt(o.yFormat);
    const last = series.map(([name, c]) => {
      const rs = rows.filter((r) => zOf(r) === name && r[o.y] != null);
      return rs.length ? { ...rs.at(-1), _c: color(c), _n: name } : null;
    }).filter(Boolean);
    const labels = o.endLabels !== false && o.z;
    const ys = o.y;
    const marks = [...(o.xNumeric ? [] : eraMarks(eraBands(o, rows.map((r) => +r.x), width - (labels ? (o.marginRight ?? 96) : 0)))), ...shades(o, o.annotateY), Plot.gridY({ stroke: css('--grid'), strokeOpacity: 1, ticks: o.yTicks ?? 5 })];
    if (o.zero) marks.push(Plot.ruleY([0], { stroke: css('--rule-strong') }));
    if (o.ruleY != null) marks.push(Plot.ruleY([o.ruleY], { stroke: css('--ink-3'), strokeDasharray: '4 4' }));
    marks.push(...annotations(o, o.annotateY));
    const badSet = new Set(o.anomalies || []);
    for (const [name, c] of series) {
      const rs = rows.filter((r) => zOf(r) === name && !badSet.has(String(r[o.x]).slice(0, 10)));
      if (o.area) marks.push(Plot.areaY(rs, { x: 'x', y: ys, fill: color(c), fillOpacity: 0.1, curve: o.curve || 'linear' }));
      marks.push(Plot.lineY(rs, { x: 'x', y: ys, stroke: color(c), strokeWidth: 2, curve: o.curve || 'linear', strokeLinecap: 'round', strokeLinejoin: 'round' }));
    }
    if (o.anomalies?.length) {
      const bad = new Set(o.anomalies);
      const flagged = rows.filter((r) => bad.has(String(r[o.x]).slice(0, 10)) && r[ys] != null);
      marks.push(Plot.dot(flagged, { x: 'x', y: ys, r: 4.5, fill: css('--surface'), stroke: (d) => color((series.find((s) => s[0] === zOf(d)) || series[0])[1]), strokeWidth: 1.5 }));
    }
    marks.push(Plot.dot(last, { x: 'x', y: ys, fill: (d) => d._c, r: 4, stroke: css('--surface'), strokeWidth: 2 }));
    if (labels) {
      marks.push(Plot.text(last, { x: 'x', y: ys, text: (d) => `${d._n} ${f(d[ys])}`, textAnchor: 'start', dx: 9, fill: css('--ink'), fontWeight: 600, fontSize: 12 }));
    } else if (o.endValue) {
      marks.push(Plot.text(last, { x: 'x', y: ys, text: (d) => f(d[ys]), textAnchor: 'start', dx: 9, fill: css('--ink'), fontWeight: 600, fontSize: 12 }));
    }
    marks.push(Plot.ruleX(rows, Plot.pointerX({ x: 'x', stroke: css('--ink-3'), strokeWidth: 1 })));
    marks.push(Plot.dot(rows, Plot.pointerX({ x: 'x', y: ys, fill: (d) => color((series.find((s) => s[0] === zOf(d)) || series[0])[1]), r: 4, stroke: css('--surface'), strokeWidth: 2 })));
    // one tip per x with every series' value
    const byX = new Map();
    for (const r of rows) { const k = +r.x; if (!byX.has(k)) byX.set(k, { x: r.x, vals: {} }); byX.get(k).vals[zOf(r)] = r[ys]; }
    const tipRows = [...byX.values()].map((t) => ({ ...t, y: Math.max(...Object.values(t.vals).filter((v) => v != null)) }));
    marks.push(Plot.tip(tipRows, Plot.pointerX({
      x: 'x', y: 'y', fill: css('--surface'), stroke: css('--rule-strong'),
      title: (d) => [(o.xNumeric ? `${o.xTipPrefix ?? ''}${d.x}${o.xTipSuffix ?? ''}` : o.periodLabel === 'quarter' ? qLabel(d.x) : mLabel(d.x)) + (badSet.has(d.x.toISOString?.().slice(0, 10)) ? ' · sampling swing, not counted' : ''), ...series.map(([n]) => (d.vals[n] == null ? null : `${n ?? o.seriesName ?? 'Value'}: ${f(d.vals[n])}`))].filter(Boolean).join('\n'),
    })));
    return Plot.plot({
      ...base(width, { ...o, marginRight: labels ? (o.marginRight ?? 96) : o.endValue ? 56 : o.marginRight }),
      x: axisX(o, { ticks: width < 500 ? 3 : 7, ...(o.xNumeric ? { label: o.xLabel ?? null, labelAnchor: 'right', labelArrow: 'none' } : {}) }),
      y: gridY(o, o.yDomain ? { domain: o.yDomain } : {}),
      marks,
    });
  },

  // Actuals + 80% fan + dashed median. Rows: calendar_quarter, p10, p50, p90, kind.
  // kind "guidance" rows are the company's own range (low, mid, high), drawn as a bar, not a fan.
  forecast({ data, options: o }, width) {
    const rows = data.map((r) => ({ ...r, x: toDate(r.calendar_quarter) })).filter((r) => r.x >= toDate(o.since || '2022-01-01'));
    const actual = rows.filter((r) => r.kind === 'actual');
    const fc = rows.filter((r) => r.kind === 'forecast');
    const gd = rows.filter((r) => r.kind === 'guidance');
    const ahead = fc.length || gd.length;
    const a = actual.at(-1);
    const bridge = a ? [{ ...a, p10: a.p50, p90: a.p50 }, ...fc] : fc;
    const c = color(o.color || '--accent');
    const f = FMT.usdB;
    const lastFc = fc.at(-1);
    return Plot.plot({
      ...base(width, { ...o, marginRight: 64 }),
      x: axisX(o, { ticks: width < 500 ? 4 : 6 }),
      y: gridY({ ...o, yFormat: 'usdB' }, { zero: true, tickFormat: FMT.usdBAxis }),
      marks: [
        ...eraMarks(eraBands(o, rows.map((r) => +r.x), width - 64)),
        Plot.gridY({ stroke: css('--grid'), strokeOpacity: 1, ticks: 5 }),
        Plot.ruleY([0], { stroke: css('--rule-strong') }),
        a && ahead ? Plot.ruleX([a.x], { stroke: css('--ink-3'), strokeDasharray: '2 3' }) : null,
        a && ahead ? Plot.text([a], { x: 'x', frameAnchor: 'top', text: () => (fc.length ? 'Forecast →' : 'Guidance →'), textAnchor: 'start', dx: 6, dy: 2, fill: css('--ink-2'), fontSize: 11, fontWeight: 550 }) : null,
        fc.length ? Plot.areaY(bridge, { x: 'x', y1: 'p10', y2: 'p90', fill: c, fillOpacity: 0.16 }) : null,
        Plot.lineY(actual, { x: 'x', y: 'p50', stroke: css('--ink'), strokeWidth: 2, strokeLinejoin: 'round' }),
        fc.length ? Plot.lineY(bridge, { x: 'x', y: 'p50', stroke: c, strokeWidth: 2, strokeDasharray: '5 4' }) : null,
        Plot.ruleX(gd, { x: 'x', y1: 'p10', y2: 'p90', stroke: css('--ink-2'), strokeWidth: 3, strokeLinecap: 'round' }),
        Plot.dot(gd, { x: 'x', y: 'p50', fill: css('--surface'), stroke: css('--ink'), strokeWidth: 2, r: 4 }),
        Plot.dot(fc, { x: 'x', y: 'p50', fill: c, r: 4, stroke: css('--surface'), strokeWidth: 2 }),
        lastFc ? Plot.text([lastFc], { x: 'x', y: 'p50', text: (d) => f(d.p50), textAnchor: 'start', dx: 9, fill: css('--ink'), fontWeight: 650, fontSize: 12 }) : null,
        Plot.ruleX(rows, Plot.pointerX({ x: 'x', stroke: css('--ink-3') })),
        Plot.tip(rows, Plot.pointerX({
          x: 'x', y: 'p50', fill: css('--surface'), stroke: css('--rule-strong'),
          title: (d) => d.kind === 'actual' ? `${qLabel(d.x)} · reported\n${f(d.p50)}` : d.kind === 'guidance' ? `${qLabel(d.x)} · company guidance\nMidpoint: ${f(d.p50)}\nGuided range: ${f(d.p10)} to ${f(d.p90)}` : `${qLabel(d.x)} · forecast\nMiddle: ${f(d.p50)}\n80% range: ${f(d.p10)} to ${f(d.p90)}`,
        })),
      ].filter(Boolean),
    });
  },

  scatter({ data, options: o }, width) {
    return Plot.plot({
      ...base(width, o), grid: true,
      x: { label: o.xLabel, tickSize: 0 }, y: { label: o.yLabel, tickSize: 0 },
      marks: [
        Plot.dot(data, { x: o.x, y: o.y, fill: css('--accent'), r: 5, stroke: css('--surface'), strokeWidth: 2, tip: true }),
        Plot.linearRegressionY(data, { x: o.x, y: o.y, stroke: css('--ink-3') }),
      ],
    });
  },
};

function tableFor(spec) {
  const cols = spec.options.table;
  if (!cols) return null;
  const t = document.createElement('table');
  const thead = t.createTHead().insertRow();
  for (const c of cols) { const th = document.createElement('th'); th.textContent = c[1]; if (c[2] && c[2] !== 'text' && c[2] !== 'quarter' && c[2] !== 'month') th.className = 'num'; thead.append(th); }
  const tb = t.createTBody();
  for (const r of [...spec.data].reverse()) {
    const tr = tb.insertRow();
    for (const [k, , kind] of cols) {
      const td = tr.insertCell();
      const v = r[k];
      td.textContent = kind === 'quarter' ? qLabel(toDate(v)) : kind === 'month' ? mLabel(toDate(v)) : kind === 'text' ? (v ?? '') : fmt(kind)(v);
      if (kind && kind !== 'text' && kind !== 'quarter' && kind !== 'month') td.className = 'num';
    }
  }
  return t;
}

function render() {
  for (const el of document.querySelectorAll('[data-chart]')) {
    const spec = JSON.parse(el.dataset.chart);
    const plot = el.querySelector('.plot');
    const width = Math.max(280, plot.clientWidth);
    plot.replaceChildren(DRAW[spec.kind](spec, width));
    const holder = el.querySelector('.data-table');
    if (holder && !holder.childElementCount) { const t = tableFor(spec); if (t) holder.append(t); }
  }
}
render();
let t;
let lastW = window.innerWidth;
window.addEventListener('resize', () => { if (window.innerWidth === lastW) return; lastW = window.innerWidth; clearTimeout(t); t = setTimeout(render, 150); });
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', render);
window.addEventListener('gmm-theme', render);
