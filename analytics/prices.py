"""Street price per GPU model against MSRP and its own last 12 months, with a listing-quality flag.

Input is the pipeline's model-level table (fct_gpu_model_prices_daily): one row per
day, model and memory variant, already summarised over listings and joined to MSRP.
Nothing here sees or emits individual listings."""
from __future__ import annotations

import pandas as pd

LOOKBACK_DAYS = 365


KEYS = ["gpu_model", "variant"]


def daily_best_price(prices: pd.DataFrame) -> pd.DataFrame:
    """Lowest in-stock price per model and variant per day, with its MSRP."""
    p = prices.rename(columns={"price_date": "date", "min_price_usd": "price_usd"}).copy()
    if "variant" not in p.columns:
        p["variant"] = ""
    p["variant"] = p["variant"].fillna("")
    p["date"] = pd.to_datetime(p["date"])
    p = p[p["price_usd"].notna() & p["msrp_usd"].notna()]
    return p[["gpu_model", "variant", "vendor", "date", "price_usd", "msrp_usd"]]


SUSPECT_ABOVE_MSRP_PCT = 100   # more than double MSRP: a thin third-party listing until shown otherwise
SUSPECT_BELOW_MSRP_PCT = -50
STALE_DAYS = 10                # no price this recent relative to the newest price in the table


def range_position(percentile: float) -> str:
    """Where today's price sits in the card's own last 12 months. A description, not advice."""
    return "low" if percentile <= 25 else "high" if percentile >= 75 else "mid"


def listing_quality(current: pd.DataFrame) -> pd.DataFrame:
    """Mark each card's latest price as ok, suspect or stale, with the reason in words.

    A price far from MSRP, or one that has not refreshed, is more often a leftover third-party
    listing of a card no longer sold at retail than a street price. Such rows are shown apart,
    with no position in the 12-month range, and are kept out of the briefing's named cards."""
    c = current.copy()
    age = (pd.to_datetime(c["price_date"]).max() - pd.to_datetime(c["price_date"])).dt.days
    quality, reason = [], []
    for pct, days in zip(c["pct_vs_msrp"], age):
        if days > STALE_DAYS:
            quality.append("stale"); reason.append(f"no price for {int(days)} days")
        elif pct > SUSPECT_ABOVE_MSRP_PCT:
            quality.append("suspect"); reason.append("more than double MSRP: likely a third-party listing of a card no longer sold at retail")
        elif pct < SUSPECT_BELOW_MSRP_PCT:
            quality.append("suspect"); reason.append("less than half MSRP: likely a mislabelled or used listing")
        else:
            quality.append("ok"); reason.append("")
    c["quality"], c["quality_reason"] = quality, reason
    if "range_position" in c.columns:
        c.loc[c["quality"] != "ok", "range_position"] = None
    return c


def price_signals(prices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    best = daily_best_price(prices)
    best["pct_vs_msrp"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    rows = []
    for (model, variant), g in best.groupby(KEYS):
        g = g.sort_values("date")
        last = g.iloc[-1]
        window = g[g["date"] > last["date"] - pd.Timedelta(days=LOOKBACK_DAYS)]
        pctile = float((window["price_usd"] < last["price_usd"]).mean() * 100)
        last90 = g[g["date"] > last["date"] - pd.Timedelta(days=90)]
        trend30 = g[g["date"] > last["date"] - pd.Timedelta(days=30)]["price_usd"]
        rows.append(dict(
            gpu_model=model, variant=variant, vendor=last["vendor"], msrp_usd=float(last["msrp_usd"]),
            price_usd=float(last["price_usd"]), price_date=last["date"].date().isoformat(),
            pct_vs_msrp=round(float(last["pct_vs_msrp"]), 1),
            low_90d=float(last90["price_usd"].min()), high_90d=float(last90["price_usd"].max()),
            percentile_365d=round(pctile, 0),
            change_30d_pct=round(float(trend30.iloc[-1] / trend30.iloc[0] - 1) * 100, 1) if len(trend30) > 1 else None,
            range_position=range_position(pctile),
        ))
    current = listing_quality(pd.DataFrame(rows).sort_values(["vendor", "msrp_usd"]))
    # Weeks run Monday to Sunday and are labelled by their Monday, so the current week never
    # carries a future date.
    weekly = (best.set_index("date").groupby(KEYS)["price_usd"]
              .resample("W-MON", label="left", closed="left").min()
              .reset_index().dropna())
    weekly = weekly.merge(best[KEYS + ["msrp_usd", "vendor"]].drop_duplicates(KEYS), on=KEYS)
    return current, weekly


def monthly_premium(prices: pd.DataFrame) -> pd.DataFrame:
    """Median % premium over MSRP per vendor per month (input to the squeeze test)."""
    best = daily_best_price(prices)
    best["premium_pct"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    best["month"] = best["date"].dt.to_period("M").dt.to_timestamp()
    by_vendor = best.groupby(["month", "vendor"], as_index=False)["premium_pct"].median()
    overall = best.groupby("month", as_index=False)["premium_pct"].median().assign(vendor="All")
    return pd.concat([by_vendor, overall], ignore_index=True)


MIN_BASKET = 5        # a month-to-month step needs at least this many cards priced in both months
EOL_GRACE_MONTHS = 6  # a card leaves the basket this long after its maker's next generation first appears


def in_production(card_month: pd.DataFrame) -> pd.Series:
    """True while a card is still a current product: until EOL_GRACE_MONTHS after the first month
    its vendor's next generation is on sale. End-of-life cards trade on a few leftover listings at
    prices that say nothing about the market. Without a generation column every card counts."""
    if "generation" not in card_month.columns:
        return pd.Series(True, index=card_month.index)
    first = card_month.groupby(["vendor", "generation"])["month"].min().reset_index().sort_values(["vendor", "month"])
    first["next_gen_month"] = first.groupby("vendor")["month"].shift(-1)
    cutoff = card_month.merge(first[["vendor", "generation", "next_gen_month"]], on=["vendor", "generation"], how="left")["next_gen_month"]
    cutoff = pd.to_datetime(cutoff) + pd.DateOffset(months=EOL_GRACE_MONTHS)
    return pd.Series((cutoff.isna() | (card_month["month"].values < cutoff.values)).values, index=card_month.index)


def matched_premium(prices: pd.DataFrame) -> pd.DataFrame:
    """Premium over MSRP on a like-for-like basket, for the squeeze test.

    A plain monthly median mixes two things: prices moving, and the set of tracked cards changing
    (one card in 2022, dozens now). Here each month-to-month step is the median change in premium
    among the same cards priced in both months, end-of-life cards excluded.

    Keepa records price changes, and the daily table carries each price forward until the next
    one. A card with no recorded change in either month of a step adds a zero that was never
    measured, so it is left out of that step. A step with fewer than MIN_BASKET measured cards is
    missing, not flat: the chain stops there and starts again, at the measured median, as a new
    segment. Columns: month, premium_pct, cards (measured cards in the step into that month),
    segment (steps chained together), vendor ("All")."""
    best = daily_best_price(prices).sort_values(KEYS + ["date"])
    cols = [c for c in ("generation",) if c in prices.columns]
    if cols:
        best = best.merge(prices[KEYS[:1] + cols].drop_duplicates(KEYS[:1]), on=KEYS[:1], how="left")
    best["month"] = best["date"].dt.to_period("M").dt.to_timestamp()
    # A day "moved" when its price differs from the card's previous priced day. A card's first day
    # is not a move: there is nothing before it to compare with.
    prev_price = best.groupby(KEYS)["price_usd"].shift()
    best["moved"] = prev_price.notna() & (best["price_usd"] != prev_price)
    cm = best.groupby(KEYS + ["vendor", "month"] + cols, dropna=False).agg(
        price=("price_usd", "median"), msrp=("msrp_usd", "first"), moved=("moved", "any")).reset_index()
    cm["premium_pct"] = (cm["price"] / cm["msrp"] - 1) * 100
    cm = cm[in_production(cm)]
    wide = cm.pivot_table(index="month", columns=KEYS, values="premium_pct")
    moved = cm.pivot_table(index="month", columns=KEYS, values="moved", aggfunc="any").reindex_like(wide).fillna(False).astype(bool)
    rows, level, seg = [], None, 0
    months = list(wide.index)
    for prev, cur in zip(months, months[1:], strict=False):
        priced = wide.loc[[prev, cur]].notna().all()
        measured = priced & (moved.loc[prev] | moved.loc[cur])
        if (cur.to_period("M") - prev.to_period("M")).n != 1 or measured.sum() < MIN_BASKET:
            level = None   # missing step: end this segment rather than carry a value across it
            continue
        both = wide.loc[[prev, cur], measured[measured].index]
        if level is None:
            seg += 1
            level = float(both.loc[prev].median())
            rows.append(dict(month=prev, premium_pct=level, cards=int(both.shape[1]), segment=seg))
        level += float((both.loc[cur] - both.loc[prev]).median())
        rows.append(dict(month=cur, premium_pct=level, cards=int(both.shape[1]), segment=seg))
    out = pd.DataFrame(rows, columns=["month", "premium_pct", "cards", "segment"])
    # A month that ends one segment and starts the next appears twice; keep the later, measured start.
    return out.drop_duplicates("month", keep="last").reset_index(drop=True).assign(vendor="All")
