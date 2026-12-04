// Check every guarded claim against the data in $GMM_DATA_DIR (run from site/).
//
//   GMM_DATA_DIR=/path/to/data node scripts/check-claims.mjs [report.json]
//
// Prints one line per claim and exits 1 if any shown claim fails or any guarded sentence is no
// longer in its page (the guard would be testing nothing). With a report path, writes
// {status, failed: [...], results: [...]} there for the pipeline's alert step.
import fs from 'node:fs';
import { CLAIMS, evaluate } from '../src/lib/claims.js';

const results = evaluate();
for (const c of CLAIMS) {
  const src = fs.readFileSync(new URL(`../src/pages/${c.page}`, import.meta.url), 'utf8');
  if (!src.includes(c.quote)) {
    const r = results.find((x) => x.id === c.id);
    Object.assign(r, { status: 'fail', detail: `guarded sentence no longer in ${c.page}: update its guard in src/lib/claims.js` });
  }
}
const failed = results.filter((r) => r.status === 'fail');
for (const r of results) console.log(`${r.status.padEnd(9)} ${r.id}${r.detail ? `: ${r.detail}` : ''}`);
console.log(`claims: ${results.filter((r) => r.status === 'pass').length} pass, ${failed.length} fail, ${results.filter((r) => r.status === 'not shown').length} not shown`);

const out = process.argv[2];
if (out) fs.writeFileSync(out, JSON.stringify({ status: failed.length ? 'failed' : 'ok', failed, results }, null, 2));
if (failed.length) {
  for (const r of failed) console.log(`::error title=Claim no longer supported: ${r.id}::${r.page}: "${r.quote}" ${r.detail}`);
  process.exit(1);
}
