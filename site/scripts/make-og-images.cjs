// Renders the 1200x630 social preview cards in public/og/. Run from site/: node scripts/make-og-images.cjs
// Text is deliberately free of numbers so the cards never go stale.
const { chromium } = require('playwright');
const path = require('path');
const font = 'file://' + require.resolve('@fontsource-variable/inter/files/inter-latin-wght-normal.woff2');
const cards = {
  home: ['Public data, updated automatically', 'Is AI demand squeezing PC gamers?', 'SEC filings, Steam\'s hardware survey and retail card prices, in one place.'],
  bottleneck: ['The bottleneck', 'Where the bottleneck is', 'Margins, memory prices and customer concentration from SEC filings, by market era.'],
  squeeze: ['The squeeze', 'Is the AI boom reaching gamers\' wallets?', 'Graphics card prices against MSRP, memory costs and data-center demand, tested on the data.'],
  guidance: ['Guidance', 'Company guidance vs what was reported', 'Each company\'s guided revenue range against what it then reported, from SEC filings.'],
};
const html = ([eyebrow, title, sub]) => `<!doctype html><html><head><style>
@font-face{font-family:Inter;src:url(${font}) format('woff2');font-weight:100 900}
*{margin:0;box-sizing:border-box}
body{width:1200px;height:630px;background:#f6f6f3;font-family:Inter,sans-serif;color:#17171a;position:relative;overflow:hidden}
.bars{position:absolute;right:72px;bottom:0;display:flex;gap:22px;align-items:flex-end}
.bars i{display:block;width:46px;border-radius:10px 10px 0 0;background:#e4e3de}
.bars i.a{background:#5b3fd9}
.wrap{position:absolute;left:80px;top:72px;right:420px}
.brand{display:flex;align-items:center;gap:16px;font-weight:650;font-size:28px;letter-spacing:-0.01em}
.eyebrow{margin-top:70px;color:#4a30c4;font-weight:650;font-size:24px;text-transform:uppercase;letter-spacing:0.08em}
h1{margin-top:18px;font-size:64px;line-height:1.06;font-weight:750;letter-spacing:-0.03em}
p{margin-top:26px;font-size:26px;line-height:1.4;color:#55555c}
.url{position:absolute;left:80px;bottom:56px;font-size:22px;color:#85858c;font-weight:500}
</style></head><body>
<div class="bars"><i style="height:150px"></i><i style="height:230px"></i><i style="height:190px"></i><i style="height:300px"></i><i class="a" style="height:470px"></i></div>
<div class="wrap"><div class="brand"><svg width="44" height="44" viewBox="0 0 26 26"><rect width="26" height="26" rx="7" fill="#17171a"/><rect x="6" y="14" width="3" height="6" rx="1" fill="#fff"/><rect x="11.5" y="10" width="3" height="10" rx="1" fill="#fff"/><rect x="17" y="6" width="3" height="14" rx="1" fill="#9d87ff"/></svg>GPU Market Monitor</div>
<div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${sub}</p></div>
<div class="url">gpu.secondorderdata.com</div></body></html>`;
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1200, height: 630 } });
  for (const [k, v] of Object.entries(cards)) { await p.setContent(html(v)); await p.waitForTimeout(300); await p.screenshot({ path: path.join(__dirname, '..', 'public', 'og') + '/' + k + '.png' }); }
  await b.close();
})();
