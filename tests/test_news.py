import datetime as dt
import json

import pandas as pd
import pytest

from gmm.sources import news as src
from gmm.testing import FIX, FixtureHttp


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GMM_PRIVATE_DIR", str(tmp_path / "private"))
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID"):
        monkeypatch.delenv(k, raising=False)
    from analytics import export
    monkeypatch.setattr(export, "OUT", tmp_path / "data" / "public" / "v1" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "data" / "state" / "analytics")
    return tmp_path


def test_rss_parse_and_announced_date():
    rows = src.parse_rss((FIX / "news_ir.xml").read_bytes())
    assert len(rows) == 3 and rows[0]["link"] == "https://example.com/pr/q1-date"
    pub = src._parse_date(rows[0]["pubDate"])
    assert pub.tzinfo is not None and pub.date() == dt.date(2026, 12, 1)
    assert src.announced_date(rows[0]["title"], "", pub) == "2027-01-14"
    # a date in the past of the release is never taken as the results date
    assert src.announced_date("X to report results", "Results for the quarter ended October 26, 2026.", pub) is None


def test_8k_body_starts_at_first_item():
    assert src.after_items("cover page boilerplate Item 5.02 Departure of Directors").startswith("Item 5.02")


def test_ingest_offline_keeps_descriptions_private_and_dates_public(env):
    from gmm.core import data_dir, private_dir
    res = src.run({"lookback_days": 4000, "gdelt": True}, FixtureHttp())
    assert res.rows > 0
    assert (private_dir() / "raw" / "news_candidates" / "news_candidates.parquet").exists()
    assert not (data_dir() / "raw" / "news_candidates").exists()
    ed = json.loads((data_dir() / "raw_meta" / "earnings_dates.json").read_text())
    assert any(a["date"] == "2027-01-14" for a in ed["announced"])
    # the routine paperwork notice never becomes a candidate
    c = pd.read_parquet(private_dir() / "raw" / "news_candidates" / "news_candidates.parquet")
    assert not c["title"].str.contains("Information Collection").any()


def test_summary_guard():
    from analytics.news import check_summary
    src_text = "Example Corp Reports Third Quarter Financial Results\nRevenue was 12.5 billion dollars, up 20 percent."
    assert check_summary("Example Corp reported results for its third quarter of 2026.", src_text) is None
    assert "figures" in check_summary("Revenue was 12.5 billion dollars.", src_text)
    body = "Revenue was higher than a year ago in every one of the segments the company reports."
    assert check_summary("It said revenue was higher than a year ago in every one of the segments.", src_text, body) == "copies the source"
    assert check_summary("", src_text) is None


def test_without_claude_rules_decide_and_press_reports_never_show(env):
    from analytics import news
    from gmm.core import State
    src.run({"lookback_days": 4000}, FixtureHttp())
    st = State()
    st.source("news").update(last_success_at=dt.datetime.now(dt.UTC).isoformat())
    st.save()
    now = pd.Timestamp("2026-12-02T04:00:00Z")
    news.run(now)
    doc = json.loads((news.export.OUT / "news.json").read_text())
    heads = [i["headline"] for i in doc["items"]]
    assert "Example Corp Reports Third Quarter Financial Results" in heads
    assert "Export Controls on Example Advanced Computing Items" in heads
    assert not any("award" in h.lower() for h in heads)
    assert not any(i["press_report"] for i in doc["items"])     # GDELT needs Claude's 3
    assert all(i["summary"] == "" for i in doc["items"])        # rules never write summaries
    assert doc["stale"] is False and doc["show"] is False


def test_stale_feed_empties_the_panel(env):
    from analytics import news
    from gmm.core import State
    src.run({"lookback_days": 4000}, FixtureHttp())
    st = State()
    st.source("news").update(last_success_at="2026-11-01T00:00:00+00:00")
    st.save()
    news.run(pd.Timestamp("2026-12-02T04:00:00Z"))
    doc = json.loads((news.export.OUT / "news.json").read_text())
    assert doc["stale"] is True and doc["items"] == []


def test_calendar_confirmed_beats_estimate_and_estimate_is_labelled(env):
    from analytics import news
    from gmm.core import data_dir
    p = data_dir() / "raw_meta" / "earnings_dates.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "history": {"NVDA": [{"date": "2025-11-19", "url": "a"}, {"date": "2026-02-25", "url": "b"},
                             {"date": "2026-11-17", "url": "c"}],
                    "AMD": [{"date": "2026-02-03", "url": "x"}, {"date": "2026-11-03", "url": "y"}]},
        "announced": [{"ticker": "AMD", "date": "2027-02-02", "url": "u", "headline": "AMD to report"}]}))
    rows = {r["ticker"]: r for r in news.calendar(dt.date(2026, 12, 2))}
    assert rows["NVDA"]["last_reported"] == "2026-11-17"
    assert rows["NVDA"]["next"] == {"date": "2027-02-24", "status": "estimated", "basis": "same week as a year earlier"}
    assert rows["AMD"]["next"]["status"] == "confirmed" and rows["AMD"]["next"]["date"] == "2027-02-02"
    assert rows["MU"]["next"] is None


def test_select_prefers_company_release_over_its_8k(env):
    from analytics import news
    now = pd.Timestamp("2026-12-02T00:00:00Z")
    c = pd.DataFrame([
        {"id": "a", "source": "ir", "publisher": "NVIDIA", "company": "NVDA", "url": "u1", "title": "NVIDIA results",
         "published": "2026-11-17T21:00:00+00:00", "kind": "press_release", "description": "", "meta": "{}"},
        {"id": "b", "source": "sec", "publisher": "SEC EDGAR", "company": "NVDA", "url": "u2", "title": "NVIDIA 8-K",
         "published": "2026-11-17T00:00:00+00:00", "kind": "filing", "description": "", "meta": "{}"},
    ])
    d = {k: {"relevance": 3, "affects": ["dc_revenue"], "summary": "", "uncertain": False} for k in "ab"}
    assert [r["id"] for r in news.select(c, d, now)] == ["a"]
