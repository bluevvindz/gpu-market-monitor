// Market eras drawn as bands behind time-series charts. This is the one place the dates live:
// charts read it through `options.eras`, and the forecast audit reads the same list, so a chart
// band and an audit table can never disagree.
//
// Dates are whole calendar quarters and approximate. Each crypto cycle includes its bust, because
// the inventory hangover afterwards is part of what the cycle did to revenue.
export const ERAS = [
  { id: 'crypto1', label: 'Crypto cycle', short: 'Crypto', from: '2017-04-01', to: '2019-03-31',
    note: 'Crypto-mining boom of 2017 to early 2018, then the gaming channel-inventory hangover into early 2019.' },
  { id: 'pandemic', label: 'Pandemic shortage', short: 'Pandemic', from: '2020-04-01', to: '2022-03-31',
    note: 'Pandemic demand and the chip supply shortage.' },
  { id: 'crypto2', label: 'Crypto cycle', short: 'Crypto', from: '2020-10-01', to: '2022-12-31',
    note: "Second mining boom, then the bust through Ethereum's move to proof of stake (15 September 2022) and the gaming inventory correction in late 2022." },
  { id: 'ai', label: 'AI era', short: 'AI', from: '2023-01-01', to: null,
    note: 'After ChatGPT launched on 30 November 2022. Open-ended.' },
];

// Eras drawn by default with `eras: true`. The AI era is left to the "ChatGPT" marker most charts
// already carry: shading everything since 2023 would tint half of every chart.
export const DEFAULT_ERAS = ['crypto1', 'pandemic', 'crypto2'];

const day = (s) => Date.parse(s.length <= 10 ? s + 'T00:00:00Z' : s);

// The eras that overlap [min, max] (ms), clipped to it, with a label row so overlapping bands
// don't print their labels on top of each other. `want` is true or a list of era ids.
export function erasWithin(want, min, max) {
  const ids = want === true ? DEFAULT_ERAS : Array.isArray(want) ? want : [];
  const out = [];
  for (const e of ERAS.filter((x) => ids.includes(x.id))) {
    const from = Math.max(day(e.from), min);
    const to = Math.min(e.to ? day(e.to) : max, max);
    if (!(to > from)) continue;
    // A band the data only catches the edge of, or one that covers nearly the whole chart, explains nothing.
    const span = max - min;
    if (span > 0 && ((to - from) / span > 0.85 || (to - from) / (day(e.to || e.from) - day(e.from) || 1) < 0.25)) continue;
    const row = out.filter((o) => o.from < to && from < o.to).length;
    out.push({ id: e.id, label: e.label, short: e.short, from, to, row });
  }
  return out;
}
