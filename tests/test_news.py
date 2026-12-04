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
    assert "machine-written (em-dash" in check_summary("Example Corp reported results — and more.", src_text)
    assert "machine-written (banned-word" in check_summary("Example Corp described a shifting landscape.", src_text)
    assert "machine-written (throat-clearing" in check_summary("It\u2019s worth noting that Example Corp reported.", src_text)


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
    assert doc["stale"] is False and doc["show"] is True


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


def test_news_search_offline_stores_articles_privately_and_pageviews_publicly(env):
    from gmm.core import data_dir, private_dir
    from gmm.sources import news_search
    res = news_search.run({"topic_days": 2}, FixtureHttp(), sleep=lambda s: None)
    assert res.rows > 0
    assert (private_dir() / "raw" / "news_articles" / "news_articles.parquet").exists()
    assert not (data_dir() / "raw" / "news_articles").exists()
    pv = pd.read_parquet(data_dir() / "raw" / "wiki_pageviews" / "wiki_pageviews.parquet")
    assert {"Nvidia", "Jensen_Huang"} <= set(pv["article"])
    spread = json.loads((data_dir() / "raw_meta" / "event_spread.json").read_text())
    rec = spread["\"Jensen Huang\""]
    assert rec["daily"][8]["articles"] == 510 and len(rec["events"]) == 4


def test_gdelt_client_backs_off_on_429():
    from gmm.sources.news_search import Gdelt

    class R:
        def __init__(self, code):
            self.status_code, self.text = code, '{"articles": []}'

        def json(self):
            return {"articles": []}

    codes = iter([429, 200])
    waits = []
    http = type("H", (), {"get": lambda self, url, **kw: R(next(codes))})()
    assert Gdelt(http, sleep=waits.append).get({"query": "x"}) == {"articles": []}
    assert 45 in waits
    codes = iter([429, 429])
    with pytest.raises(RuntimeError):
        Gdelt(http, sleep=waits.append).get({"query": "x"})


def test_press_clusters_need_three_outlets_and_are_never_published_as_rumours(env):
    from analytics import news
    from gmm.sources import news_search
    news_search.run({"topic_days": 2, "pageviews": False}, FixtureHttp(), sleep=lambda s: None)
    from analytics import events
    cl = events.press_clusters(pd.Timestamp("2026-12-02T00:00:00Z"))
    assert len(cl) == 1 and json.loads(cl[0]["meta"])["outlets"] == 4
    c = cl[0]
    assert news.publishable(c, {"relevance": 3, "claim": "reported_fact"})
    assert not news.publishable(c, {"relevance": 3, "claim": "rumor"})
    assert not news.publishable(c, {"relevance": 3, "claim": "allegation"})
    assert not news.publishable(c, {"relevance": 2, "claim": "reported_fact"})
    thin = {**c, "meta": json.dumps({"outlets": 1, "trusted_outlets": ["reuters.com"]})}
    assert not news.publishable(thin, {"relevance": 3, "claim": "reported_fact"})


def test_event_study_finds_a_planted_jump_and_flags_confounders():
    import numpy as np

    from analytics import event_study as es
    rng = np.random.default_rng(0)
    days = pd.bdate_range("2025-01-01", periods=400)
    m = rng.normal(0, 0.01, len(days))
    s = 1.2 * m + rng.normal(0, 0.01, len(days))
    i0 = 300
    s[i0] += 0.15
    px = pd.concat([pd.DataFrame({"ticker": t, "trade_date": days, "adj_close": 100 * np.cumprod(1 + r)})
                    for t, r in (("NVDA", s), ("SOXX", m))])
    ret = es.returns(px)
    res = es.study(ret, "NVDA", days[i0].date())
    w = res["windows"]["d0"]
    assert abs(res["beta"] - 1.2) < 0.2 and w["unusual"] and w["car"] > 0.12 and w["p_empirical"] == 0
    ev = {"id": "e", "label": "Event"}
    other = {"id": "o", "date": days[i0 + 1].date().isoformat(), "tickers": ["NVDA"], "label": "Results"}
    conf = es.confounders(ev, [ev | {"date": days[i0].date().isoformat()}, other], res, "m1p1")
    v = es.verdict("NVIDIA", res, conf, None, "m1p1")
    assert v["status"] == "unusual_confounded" and "cannot be tied" in v["text"]
    # a quiet day is not flagged
    assert not es.study(ret, "NVDA", days[i0 - 40].date())["windows"]["d0"]["unusual"]


def test_no_model_call_when_nothing_is_new(env, monkeypatch):
    from analytics import news
    now = pd.Timestamp("2026-12-02T00:00:00Z")
    c = pd.DataFrame([{"id": "a", "source": "ir", "publisher": "NVIDIA", "company": "NVDA", "url": "u", "title": "t",
                       "published": "2026-11-30T00:00:00+00:00", "kind": "press_release", "description": "", "meta": "{}"}])
    dec = {"a": {"relevance": 0, "decided_by": "claude", "decider_version": news.DECIDER_VERSION}}

    def boom(*a, **k):
        raise AssertionError("model called")
    monkeypatch.setattr(news, "ask_claude", boom)
    stats = news.decide(c, dec, True, now)
    assert stats["new"] == 0 and stats["cost_usd"] == 0 and news.SCREEN_MODEL == "claude-haiku-5-5"


def test_briefing_events_for_a_month():
    from analytics import events
    rows = events.briefing_context("2026-11")
    assert [(r["ticker"], r["date"]) for r in rows] == [("NVDA", "2026-11-12"), ("NVDA", "2026-11-23")]
    assert all(r["url"].startswith("https://nvidianews.nvidia.com/") and r["coverage"] for r in rows)
    assert events.briefing_context("2026-10") == []


def test_results_date_notices_are_not_events():
    from analytics.events import SCHEDULING
    assert SCHEDULING.search("Micron Technology to Report Fiscal First Quarter Results on December 17, 2026")
    assert SCHEDULING.search("AMD to Host Conference Call to Discuss Fourth Quarter Results")
    assert not SCHEDULING.search("AMD Reports Third Quarter 2026 Financial Results")
    assert not SCHEDULING.search("NVIDIA Announces Financial Results for Third Quarter Fiscal 2027")
    assert not SCHEDULING.search("Addressing Remote Access to Advanced Semiconductors")


def test_results_date_notice_is_not_a_news_item():
    from analytics.news import publishable
    c = {"source": "ir", "title": "Micron Technology to Report Fiscal First Quarter Results on December 17, 2026"}
    assert not publishable(c, {"relevance": 3})
    assert publishable({"source": "ir", "title": "Micron Reports Results for the First Quarter"}, {"relevance": 3})


def test_verdict_flags_a_benchmark_far_rougher_than_the_fitting_year():

    import numpy as np
    import pandas as pd

    from analytics import event_study as es
    rng = np.random.default_rng(1)
    days = pd.bdate_range("2025-01-01", periods=400)
    bench = rng.normal(0, 0.01, len(days))
    bench[380:391] = rng.normal(0, 0.06, 11)          # a stormy fortnight around the event
    stock = 0.5 * bench + rng.normal(0, 0.01, len(days))
    ret = pd.DataFrame({"NVDA": stock, "SOXX": bench}, index=days)
    res = es.study(ret, "NVDA", days[381].date())
    assert res["bench_vol_ratio"] >= es.CALM_RATIO
    v = es.verdict("NVIDIA", res, [])
    assert "calmer times" in v["text"] and v["status"].endswith("_volatile")
    assert es.PRIMARY == "m1p1"
    calm = es.study(ret, "NVDA", days[300].date())
    assert "calmer times" not in es.verdict("NVIDIA", calm, [])["text"]


def test_event_outputs_carry_the_no_cause_caveat():
    from analytics import events
    assert "do not establish cause" in events.CAVEAT
