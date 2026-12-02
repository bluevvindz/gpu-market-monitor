"""Diagnostics: print the structure of a page around a keyword (for building parsers).

    python scripts/probe_page.py URL KEYWORD
"""
from __future__ import annotations

import re
import sys

import requests

url, kw = sys.argv[1], sys.argv[2]
r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0 (compatible; gpu-market-monitor)",
                                           "Cookie": "Steam_Language=english; birthtime=0"})
t = r.text
print("status", r.status_code, "bytes", len(t))
print("links:", sorted(set(re.findall(r'href="([^"]*hwsurvey[^"]*)"', t)))[:60])
print("classes:", sorted(set(re.findall(r'class="([^"]+)"', t)))[:120])
for m in list(re.finditer(re.escape(kw), t, re.I))[:3]:
    print("=" * 40, m.start())
    print(t[max(0, m.start() - 1500): m.start() + 2500])
