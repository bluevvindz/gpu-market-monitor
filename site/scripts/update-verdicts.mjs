// Advance the verdict state one pipeline run (src/lib/verdicts.js). Run from site/:
//
//   GMM_DATA_DIR=/path/with/public node scripts/update-verdicts.mjs <state-out.json> [report.json]
//
// Reads the previous state from $GMM_DATA_DIR/public/v1/analytics/verdicts.json (if any), decides each
// verdict on this run's data, and writes the new state to <state-out.json> and to the input copy, so the
// claim guards that run next see it. The report lists readings that changed, verdicts no variant fits,
// and changes waiting to confirm; scripts/alert.py turns it into an issue comment.
import fs from 'node:fs';
import path from 'node:path';
import { step } from '../src/lib/verdicts.js';
import { context } from '../src/lib/ctx.js';

const [out, reportOut] = process.argv.slice(2);
if (!out) { console.error('usage: update-verdicts.mjs <state-out.json> [report.json]'); process.exit(2); }
const pub = path.join(path.resolve(path.resolve(process.cwd(), '..'), process.env.GMM_DATA_DIR || 'data'), 'public', 'v1');
const read = (f) => (fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, 'utf8')) : null);
const ctx = context();
const { state, report } = step(ctx.verdictState, ctx, new Date().toISOString(), read(path.join(pub, 'manifest.json')));
const json = JSON.stringify(state, null, 1);
fs.mkdirSync(path.dirname(path.resolve(out)), { recursive: true });
fs.writeFileSync(out, json);
fs.writeFileSync(path.join(pub, 'analytics', 'verdicts.json'), json);
if (reportOut) fs.writeFileSync(reportOut, JSON.stringify(report, null, 1));
for (const [id, s] of Object.entries(state.verdicts)) console.log(`${id}: ${s.shown}${s.candidate ? ` (pending: ${s.candidate})` : ''}`);
for (const c of report.changes) console.log(`::notice title=Verdict changed: ${c.id}::${c.from} -> ${c.to}. ${c.detail}`);
for (const n of report.none) console.log(`::warning title=No verdict fits: ${n.id}::${n.detail}`);
console.log(`data updated ${state.data_changed_at}; analysis updated ${state.analysis_changed_at}`);
