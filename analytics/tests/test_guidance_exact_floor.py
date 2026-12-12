"""Audit 10: sequential-% guidance is re-based on exact filed revenue; AMD's old revenue tag is read."""
import pandas as pd

from analytics import forecast
from gmm.sources import edgar_companyfacts as ec


def test_sequential_guidance_uses_exact_prior_revenue():
    co = pd.DataFrame({"ticker": "AMD", "calendar_quarter": pd.to_datetime(["2011-04-01", "2011-07-01"]),
                       "revenue": [1_574e6, 1_690e6]})
    rel = pd.DataFrame([{"ticker": "AMD", "calendar_quarter": "2011-04-01", "filed": "2011-07-21",
                         "revenue_usd": 1.57e9, "guide_low_usd": 1.57e9 * 1.08, "guide_high_usd": 1.57e9 * 1.12,
                         "parse_note": "guidance given as sequential %, applied to reported revenue"}])
    g = forecast.guidance_scores(co, rel).iloc[0]
    assert round(g["guide_low"] / 1e6, 2) == 1699.92
    assert g["actual"] == 1_690e6 and not g["inside_range"]
    # dollar guidance is left alone
    rel2 = rel.assign(parse_note=None, guide_low_usd=1.6e9, guide_high_usd=1.7e9)
    assert forecast.guidance_scores(co, rel2).iloc[0]["guide_low"] == 1.6e9


def _payload(concept, end):
    item = dict(start="2011-07-03", end=end, val=1_690_000_000, fy=2011, fp="Q3", form="10-Q",
                filed="2011-11-09", accn="x", frame=None)
    return {"cik": 1, "facts": {"us-gaap": {concept: {"units": {"USD": [item]}}}}}


def test_goods_revenue_tag_only_for_amd_before_2012():
    assert len(ec.flatten(_payload("SalesRevenueGoodsNet", "2011-10-01"), "AMD", "t")) == 1
    assert ec.flatten(_payload("SalesRevenueGoodsNet", "2011-10-01"), "AMD", "t")["metric"].iloc[0] == "revenue"
    # after AMD's switch, and for filers that use it for product revenue only, it is never read
    assert ec.flatten(_payload("SalesRevenueGoodsNet", "2012-03-31"), "AMD", "t").empty
    assert ec.flatten(_payload("SalesRevenueGoodsNet", "2011-10-01"), "MSFT", "t").empty
    assert ec.flatten(_payload("SalesRevenueGoodsNet", "2011-10-01"), "AMZN", "t").empty
