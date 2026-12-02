// Prefix internal links with the deploy base path (e.g. /gpu-market-monitor on GitHub Pages).
const BASE = import.meta.env.BASE_URL.replace(/\/$/, '');
export const u = (p) => `${BASE}${p}` || '/';
export const stripBase = (p) => (BASE && p.startsWith(BASE) ? p.slice(BASE.length) : p) || '/';
