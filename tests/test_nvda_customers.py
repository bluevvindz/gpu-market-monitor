"""NVIDIA customer concentration from XBRL: which facts count, period kinds, and the 'none' row."""
from gmm.sources.nvda_customers import parse_instance

HEAD = """<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:srt="http://fasb.org/srt/2025" xmlns:nvda="http://www.nvidia.com/20251026">"""


def ctx(cid, start, end, **dims):
    m = "".join(f'<xbrldi:explicitMember dimension="{k}">{v}</xbrldi:explicitMember>' for k, v in dims.items())
    seg = f"<xbrli:segment>{m}</xbrli:segment>" if m else ""
    return (f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="x">1045810</xbrli:identifier>{seg}</xbrli:entity>'
            f'<xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period></xbrli:context>')


REV = {"us-gaap:ConcentrationRiskByBenchmarkAxis": "us-gaap:SalesRevenueNetMember",
       "us-gaap:ConcentrationRiskByTypeAxis": "us-gaap:CustomerConcentrationRiskMember"}


def doc(*parts):
    return (HEAD + "".join(parts) + "</xbrli:xbrl>").encode()


def fact(cid, v):
    return f'<us-gaap:ConcentrationRiskPercentage1 contextRef="{cid}" unitRef="pure" decimals="2">{v}</us-gaap:ConcentrationRiskPercentage1>'


def test_keeps_quarter_customers_and_drops_groups_receivables_and_ytd():
    q, ytd = ("2025-07-28", "2025-10-26"), ("2025-01-27", "2025-10-26")
    x = doc(
        ctx("q", *q), ctx("ytd", *ytd),
        ctx("a", *q, **{"srt:MajorCustomersAxis": "nvda:CustomerAMember", **REV, "us-gaap:StatementBusinessSegmentsAxis": "nvda:ComputeAndNetworkingMember"}),
        ctx("b", *q, **{"srt:MajorCustomersAxis": "nvda:CustomerBMember", **REV}),
        ctx("csp", *q, **{"srt:MajorCustomersAxis": "nvda:CloudServiceProviderMember", **REV}),
        ctx("both", *q, **{"srt:MajorCustomersAxis": "nvda:CustomerOneandCustomerTwoMember", **REV}),
        ctx("ar", "2025-10-26", "2025-10-26", **{"srt:MajorCustomersAxis": "nvda:CustomerAMember",
            "us-gaap:ConcentrationRiskByBenchmarkAxis": "us-gaap:AccountsReceivableMember"}),
        ctx("ya", *ytd, **{"srt:MajorCustomersAxis": "nvda:CustomerAMember", **REV}),
        ctx("geo", *q, **{"srt:MajorCustomersAxis": "nvda:CustomerAMember", **REV, "srt:StatementGeographicalAxis": "country:TW"}),
        fact("a", "0.22"), fact("b", "0.15"), fact("csp", "0.50"), fact("both", "0.30"), fact("ya", "0.21"), fact("geo", "0.05"),
    )
    rows = parse_instance(x, "2025-10-26", "10-Q")
    assert sorted((r["member"], r["share_pct"], r["own_period"]) for r in rows) == [("CustomerAMember", 22.0, 1), ("CustomerBMember", 15.0, 1)]
    assert {r["segment"] for r in rows} == {"ComputeAndNetworkingMember", None}


def test_no_customer_for_own_period_gives_a_none_row():
    x = doc(ctx("q", "2022-05-02", "2022-07-31"), ctx("prior", "2021-05-03", "2021-08-01"),
            ctx("p", "2021-05-03", "2021-08-01", **{"srt:MajorCustomersAxis": "nvda:CustomerOneMember", **REV}), fact("p", "0.11"))
    rows = parse_instance(x, "2022-07-31", "10-Q")
    own = [r for r in rows if r["own_period"]]
    assert own == [{"period_start": "2022-05-02", "period_end": "2022-07-31", "period_kind": "quarter", "member": None,
                    "share_pct": None, "segment": None, "own_period": 1}]
    assert [r["share_pct"] for r in rows if not r["own_period"]] == [11.0]


def test_10k_own_period_is_the_fiscal_year():
    x = doc(ctx("fy", "2025-01-27", "2026-01-25"), ctx("q4", "2025-10-27", "2026-01-25"),
            ctx("a", "2025-01-27", "2026-01-25", **{"srt:MajorCustomersAxis": "nvda:CustomerOneMember", **REV}), fact("a", "0.22"))
    rows = parse_instance(x, "2026-01-25", "10-K")
    assert [(r["period_kind"], r["share_pct"], r["own_period"]) for r in rows] == [("year", 22.0, 1)]


def test_unusable_customer_fact_is_not_read_as_no_customer():
    # NVIDIA's Q1 FY2020 10-Q tagged one combined member; the next year's 10-Q gives the single customer.
    x = doc(ctx("q", "2019-01-28", "2019-04-28"),
            ctx("c", "2019-01-28", "2019-04-28", **{"srt:MajorCustomersAxis": "nvda:CustomerOneandCustomerTwoMember", **REV}), fact("c", "0.11"))
    assert parse_instance(x, "2019-04-28", "10-Q") == []


def test_receivables_facts_do_not_hide_a_none_period():
    # A 10-K tags receivables concentration over the fiscal year; that must not suppress "no customer at 10%".
    x = doc(ctx("fy", "2021-02-01", "2022-01-30"),
            ctx("ar", "2021-02-01", "2022-01-30", **{"srt:MajorCustomersAxis": "nvda:CustomerOneMember",
                "us-gaap:ConcentrationRiskByBenchmarkAxis": "us-gaap:AccountsReceivableMember",
                "us-gaap:ConcentrationRiskByTypeAxis": "us-gaap:CustomerConcentrationRiskMember"}), fact("ar", "0.12"))
    rows = parse_instance(x, "2022-01-30", "10-K")
    assert [(r["member"], r["own_period"]) for r in rows] == [(None, 1)]
