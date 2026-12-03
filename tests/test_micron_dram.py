"""Micron DRAM ASP wording -> numeric ranges. Cases are real sentences from Micron's 10-Q/10-K filings."""
import pytest

from gmm.sources.micron_dram import parse_filing, phrase_bounds


@pytest.mark.parametrize("phrase,expected", [
    ("a low-single-digit percent range", (1, 3)),
    ("a mid-single-digit percent range", (4, 6)),
    ("a high-single-digit percent range", (7, 9)),
    ("a low-double-digit percent range", (10, 13)),
    ("a low-teen percentage range", (10, 13)),
    ("a mid-teens percentage range", (14, 16)),
    ("a high-teen percentage", (17, 19)),
    ("a mid-60% range", (64, 66)),
    ("a low-60% range", (60, 63)),
    ("a high-70% range", (77, 79)),
    ("an approximate 180%", (179, 181)),
    ("over 20%", (20, 25)),
])
def test_phrase_bounds(phrase, expected):
    assert phrase_bounds(phrase) == expected


def one(text):
    rows = parse_filing(text)
    assert len(rows) == 1, rows
    return rows[0]


def test_reads_asp_not_sales_change():
    # FQ1 2026 10-Q: the sales change and the ASP change are both "20%"; the ASP one must be read.
    r = one("Total revenue for the first quarter of 2026 increased 21% as compared to the fourth quarter of 2025 primarily due to "
            "increases in sales of both DRAM and NAND products. • Sales of DRAM products increased 20% primarily due to an "
            "approximate 20% increase in average selling prices. • Sales of NAND products increased 22%")
    assert (r["fiscal_year"], r["fiscal_quarter"], r["compare_fy"], r["compare_fq"], r["basis"]) == (2026, 1, 2025, 4, "qoq")
    assert (r["asp_low"], r["asp_high"], r["dram_sales_change_pct"]) == (19, 21, 20)


def test_asp_decrease_in_offset_clause():
    # FQ3 2025: bit shipments up, ASP down, "partially offset by".
    r = one("Total revenue for the third quarter of 2025 increased 15% as compared to the second quarter of 2025 primarily due to "
            "increases in sales of both DRAM and NAND products. • Sales of DRAM products increased 15% primarily due to an over 20% "
            "increase in bit shipments, partially offset by a low-single-digit percent range decrease in average selling prices "
            "primarily due to a higher consumer-oriented revenue mix. • Sales of NAND products increased 16%")
    assert (r["asp_low"], r["asp_high"]) == (-3, -1)


def test_yoy_and_annual_basis():
    r = one("Total revenue for the first quarter of 2026 increased 57% as compared to the first quarter of 2025 primarily due to "
            "increases. • Sales of DRAM products increased 69% primarily due to a mid-30% range increase in average selling prices "
            "and a mid-20% range increase in bit shipments. • Sales of NAND")
    assert r["basis"] == "yoy" and (r["asp_low"], r["asp_high"]) == (34, 36)
    r = one("Total revenue for 2026 increased 256% as compared to 2025 primarily due to increases. • Sales of DRAM products increased "
            "252% primarily due to an approximate 180% increase in average selling prices and a mid-20% range increase in bit shipments.")
    assert (r["fiscal_quarter"], r["basis"], r["asp_low"], r["asp_high"]) == (0, "fy", 179, 181)


def test_older_inline_form():
    r = one("Sales of DRAM products in the third quarter of 2024 increased 13% as compared to the second quarter of 2024 primarily "
            "due to increases in average selling prices by approximately 20%, partially offset by a mid-single-digit percent range "
            "decrease in bit shipments.")
    assert (r["fiscal_year"], r["fiscal_quarter"], r["basis"], r["asp_low"], r["asp_high"]) == (2024, 3, "qoq", 19, 21)


def test_unknown_wording_is_dropped_not_guessed():
    assert parse_filing("Total revenue for the first quarter of 2026 increased 5% as compared to the fourth quarter of 2025. "
                        "• Sales of DRAM products increased 5% primarily due to favorable pricing.") == []
