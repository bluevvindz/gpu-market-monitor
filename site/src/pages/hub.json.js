// hub.json: one live line for the Second Order Data home page (secondorderdata.com), which reads
// it in the browser. It repeats the home page's hero stat, computed the same way, so it is built
// and checked by this site's own guarded build: if a claim guard fails, the site (and this file)
// stays at the last good version. Nothing here is new wording that needs its own guard: the
// sentence is built from the number. Held or sample data publishes no stat. Fields: lib/hub.js.
import fs from 'node:fs';
import path from 'node:path';
import { meta } from '../lib/data.js';
import { nvdaDcSplit, loadPublic } from '../lib/view.js';
import { hubBody } from '../lib/hub.js';

function runReport() {
  const file = path.join(path.resolve(path.resolve(process.cwd(), '..'), process.env.GMM_DATA_DIR || 'data'), 'run_report.json');
  try { return fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : null; } catch { return null; }
}

export function GET({ site }) {
  const base = String(site || '').replace(/\/$/, '') + import.meta.env.BASE_URL.replace(/\/$/, '');
  const body = hubBody({ base, meta, split: nvdaDcSplit(), companyQuarters: loadPublic('company_quarterly'), runReport: runReport() });
  return new Response(JSON.stringify(body, null, 2), {
    headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' },
  });
}
