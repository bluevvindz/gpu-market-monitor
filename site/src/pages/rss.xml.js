import { loadBriefings } from '../lib/data.js';

const esc = (s) => String(s).replace(/[<>&'"]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', "'": '&apos;', '"': '&quot;' }[c]));

export function GET({ site }) {
  const base = String(site || '').replace(/\/$/, '') + import.meta.env.BASE_URL.replace(/\/$/, '');
  const items = loadBriefings().map((b) => `
    <item>
      <title>${esc(b.title)}</title>
      <link>${base}/briefings#${b.month}</link>
      <guid>${base}/briefings#${b.month}</guid>
      <pubDate>${new Date(b.published_at || b.month + '-01').toUTCString()}</pubDate>
      <description>${esc(b.bullets.join(' '))}</description>
    </item>`).join('');
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>GPU Market Monitor briefings</title>
  <link>${base}/briefings</link>
  <description>How the AI boom is reshaping the GPU market, explained monthly.</description>${items}
</channel></rss>`;
  return new Response(xml, { headers: { 'Content-Type': 'application/rss+xml' } });
}
