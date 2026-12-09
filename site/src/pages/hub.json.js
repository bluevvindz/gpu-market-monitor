// hub.json: one live line for the Second Order Data home page (secondorderdata.com), which reads
// it in the browser. It repeats the home page's hero stat, computed the same way, so it is built
// and checked by this site's own guarded build: if a claim guard fails, the site (and this file)
// stays at the last good version. Nothing here is new wording that needs its own guard: the
// sentence is built from the number. Held or sample data publishes no stat.
import { meta } from '../lib/data.js';
import { nvdaDcSplit, nvdaQEnd } from '../lib/view.js';

export function GET({ site }) {
  const base = String(site || '').replace(/\/$/, '') + import.meta.env.BASE_URL.replace(/\/$/, '');
  const held = String(meta.sections?.revenue || '').startsWith('held');
  const nowQ = nvdaDcSplit().at(-1);
  const stat = !meta.sample && !held && nowQ && Number.isFinite(nowQ.share)
    ? { value: `${Math.round(nowQ.share)}%`, label: `of NVIDIA's revenue came from data centers in the quarter ended ${nvdaQEnd(nowQ.q)}.`, as_of: String(nowQ.q).slice(0, 10) }
    : null;
  const body = {
    version: 1,
    name: 'GPU Market Monitor',
    url: base + '/',
    updated: meta.refreshed_at || null,
    stat,
  };
  return new Response(JSON.stringify(body, null, 2), {
    headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' },
  });
}
