"""Offline HTTP double that serves tests/fixtures payloads by URL pattern.

`python -m gmm run --offline` exercises the whole pipeline (ingest -> load ->
dbt build -> export) without network, which is what CI does on every push.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from gmm.core import REPO_ROOT, SourceError

FIX = REPO_ROOT / "tests" / "fixtures"


class FakeResponse:
    def __init__(self, body: bytes | str, status: int = 200):
        self.content = body if isinstance(body, bytes) else body.encode()
        self.text = self.content.decode("utf-8", "replace")
        self.status_code = status

    def json(self):
        return json.loads(self.text)


class FixtureHttp:
    offline = True   # sources skip politeness waits (e.g. GDELT spacing)

    def __init__(self):
        self.cf = json.loads((FIX / "companyfacts.json").read_text())
        self.cik_to_ticker = {f"{v['cik']:010d}": k for k, v in self.cf.items()}
        self.calls: list[str] = []

    def _route(self, url: str) -> FakeResponse:
        if m := re.search(r"companyfacts/CIK(\d{10})", url):
            return FakeResponse(json.dumps(self.cf[self.cik_to_ticker[m.group(1)]]))
        if "submissions/CIK0000723125" in url:  # Micron: one 10-Q whose MD&A text the micron_dram parser reads
            return FakeResponse(json.dumps({"filings": {"recent": {
                "form": ["10-Q"], "filingDate": ["2026-03-19"], "accessionNumber": ["0000723125-26-000006"],
                "reportDate": ["2026-02-26"], "primaryDocument": ["mu-20260226.htm"], "items": [""]}, "files": []}}))
        if url.endswith("/723125/000072312526000006/mu-20260226.htm"):
            return FakeResponse((FIX / "micron_10q_snippet.html").read_bytes())
        if m := re.search(r"submissions/CIK(\d{10})", url):
            if self.cik_to_ticker.get(m.group(1)) != "NVDA":
                return FakeResponse(json.dumps({"filings": {"recent": {"form": [], "filingDate": [],
                                    "accessionNumber": [], "reportDate": [], "primaryDocument": []}}}))
            return FakeResponse(json.dumps({"filings": {"recent": {
                "form": ["10-Q", "4", "8-K"], "filingDate": ["2025-11-19", "2025-11-20", "2025-11-12"],
                "accessionNumber": ["0001045810-25-000230", "x", "0001045810-25-000225"],
                "reportDate": ["2025-10-26", "", "2025-11-11"], "items": ["", "", "5.02,9.01"],
                "primaryDocument": ["nvda-20251026.htm", "x", "nvda-20251111.htm"]}, "files": []}}))
        if url.endswith("/index.json"):
            return FakeResponse(json.dumps({"directory": {"item": [
                {"name": "nvda-20251026.htm", "size": "100"}, {"name": "nvda-20251026_htm.xml", "size": "90"},
                {"name": "nvda-20251026_cal.xml", "size": "5"}, {"name": "FilingSummary.xml", "size": "5"}]}}))
        if url.endswith("_htm.xml"):
            return FakeResponse((FIX / "nvda_instance.xml").read_bytes())
        if "finance.yahoo.com" in url:
            return FakeResponse((FIX / "yahoo_chart.json").read_text())
        if "stooq.com" in url:
            return FakeResponse((FIX / "stooq.csv").read_text())
        if "api.bls.gov" in url:
            return FakeResponse((FIX / "bls.json").read_text())
        if "hwsurvey/videocard" in url and "web.archive.org/web/" in url:
            return FakeResponse((FIX / "steam_videocard_2024-01-03.html").read_text())
        if "web.archive.org/cdx" in url:
            if "videocard" in url:
                return FakeResponse(json.dumps([["timestamp", "statuscode"], ["20240103101010", "200"]]))
            return FakeResponse("")
        if "hwsurvey/videocard" in url:
            return FakeResponse((FIX / "steam_videocard.html").read_text())
        if "Steam-Hardware-Software-Survey-Welcome-to-Steam" in url and "web.archive.org" not in url:
            return FakeResponse((FIX / "steam_main_language.html").read_text())
        if "hwsurvey/processormfg" in url:
            return FakeResponse((FIX / "steam_processormfg.html").read_text())
        if m := re.search(r"GetNumberOfCurrentPlayers/v1/\?appid=(\d+)", url):
            return FakeResponse(json.dumps({"response": {"player_count": int(m.group(1)) % 997 * 1000, "result": 1}}))
        if "federalregister.gov/api" in url:
            return FakeResponse((FIX / "news_fedreg.json").read_text())
        if "api.gdeltproject.org" in url:
            return FakeResponse((FIX / ("news_gdelt_timeline.json" if "timelinevolraw" in url else "news_gdelt.json")).read_text())
        if "wikimedia.org/api/rest_v1/metrics/pageviews" in url:
            return FakeResponse((FIX / "news_pageviews.json").read_text())
        if url.endswith((".xml", "/rss", "pressrelease.aspx")):
            return FakeResponse((FIX / "news_ir.xml").read_bytes())
        raise SourceError(f"no fixture for {url}")

    def get(self, url: str, **kw) -> FakeResponse:
        self.calls.append(url)
        return self._route(url)

    def post(self, url: str, **kw) -> FakeResponse:
        self.calls.append(url)
        return self._route(url)


__all__ = ["FixtureHttp", "Path"]
