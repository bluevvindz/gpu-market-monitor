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


FROZEN_MIN_DAYS = 60           # a price identical on at least this many of the last 90 days is a placeholder, not a market
JUMP_OVER_90D_LOW = 2.0        # a third-party price above this multiple of the card's own 90-day low is not a street price
THIN_LISTINGS = 3              # a current card far above MSRP stays only if Amazon sells it or this many listings price it
DROP_AFTER_DAYS = 90           # no price for this long: the card is no longer tracked at all


def listing_quality(current: pd.DataFrame) -> pd.DataFrame:
    """Mark each card's latest price as ok, suspect or stale, with the reason in words.

    A high price is not in itself a bad price: current cards well above MSRP are the squeeze the
    site is about, and they stay. What is set apart is a price that is not a street price:
      * stale: nothing recorded within STALE_DAYS of the newest price in the table;
      * superseded: a card from a generation its maker has replaced, which trades on leftover
        listings. The table covers current cards only;
      * suspect: under half MSRP; or, where Amazon itself does not sell the card, a price that
        has not moved in 90 days (a placeholder), a price more than double the card's own 90-day
        low, or a price more than double MSRP backed by fewer than THIN_LISTINGS sellers.
    Optional columns `in_production`, `listings_in_stock` and `amazon_listings` drive the last two
    tests; without them only the stale test and the under-half test apply. A current card kept
    above double MSRP carries `far_above_msrp` so the page can say why it is there."""
    c = current.copy()
    age = (pd.to_datetime(c["price_date"]).max() - pd.to_datetime(c["price_date"])).dt.days
    c = c[age <= DROP_AFTER_DAYS].copy()
    age = age[c.index]
    has = lambda col: col in c.columns  # noqa: E731
    quality, reason, far = [], [], []
    for i, (pct, days) in enumerate(zip(c["pct_vs_msrp"], age)):
        row = c.iloc[i]
        current_gen = bool(row["in_production"]) if has("in_production") and pd.notna(row["in_production"]) else None
        n = int(row["listings_in_stock"]) if has("listings_in_stock") and pd.notna(row["listings_in_stock"]) else None
        amazon = int(row["amazon_listings"]) if has("amazon_listings") and pd.notna(row["amazon_listings"]) else None
        price = float(row["price_usd"]) if has("price_usd") and pd.notna(row["price_usd"]) else None
        low90 = float(row["low_90d"]) if has("low_90d") and pd.notna(row["low_90d"]) else None
        high90 = float(row["high_90d"]) if has("high_90d") and pd.notna(row["high_90d"]) else None
        days90 = int(row["days_90d"]) if has("days_90d") and pd.notna(row["days_90d"]) else None
        q, why, flag = "ok", "", False
        if days > STALE_DAYS:
            q, why = "stale", f"no price for {int(days)} days"
        elif current_gen is False:
            q, why = "superseded", "from a superseded generation: the table covers current cards only"
        elif amazon == 0 and price and low90 and high90 and low90 == high90 == price and (days90 or 0) >= FROZEN_MIN_DAYS:
            q, why = "suspect", "the price has not moved in 90 days and Amazon does not sell it: likely a placeholder listing"
        elif amazon == 0 and price and low90 and price > JUMP_OVER_90D_LOW * low90:
            q, why = "suspect", f"more than double its own 90-day low (${low90:,.0f}) and not sold by Amazon"
        elif pct < SUSPECT_BELOW_MSRP_PCT:
            q, why = "suspect", "less than half MSRP: likely a mislabelled or used listing"
        elif pct > SUSPECT_ABOVE_MSRP_PCT:
            if current_gen and amazon == 0 and n is not None and n < THIN_LISTINGS:
                q, why = "suspect", f"more than double MSRP, not sold by Amazon and priced by only {n} sellers"
            elif current_gen:
                flag = True
        quality.append(q); reason.append(why); far.append(flag)
    c["quality"], c["quality_reason"], c["far_above_msrp"] = quality, reason, far
    if "range_position" in c.columns:
        c.loc[c["quality"] != "ok", "range_position"] = None
    return c


def card_status(prices: pd.DataFrame) -> pd.DataFrame:
    """Per card, from the model-level daily table: whether it is still a current product in its
    latest priced month, and how many listings backed its latest price."""
    p = prices.rename(columns={"price_date": "date"}).copy()
    if "variant" not in p.columns:
        p["variant"] = ""
    p["variant"] = p["variant"].fillna("")
    p["date"] = pd.to_datetime(p["date"])
    p["month"] = p["date"].dt.to_period("M").dt.to_timestamp()
    last = p.sort_values("date").groupby(KEYS).tail(1)
    out = last[KEYS + [c for c in ("listings_in_stock", "amazon_listings") if c in last.columns]].copy()
    if "generation" in p.columns:
        cm = p[KEYS + ["vendor", "generation", "month"]].drop_duplicates().reset_index(drop=True)
        cm["in_production"] = in_production(cm).values
        latest = cm.sort_values("month").groupby(KEYS).tail(1)
        out = out.merge(latest[KEYS + ["in_production"]], on=KEYS, how="left")
    return out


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
            days_90d=int(last90["date"].nunique()),
            percentile_365d=round(pctile, 0),
            change_30d_pct=round(float(trend30.iloc[-1] / trend30.iloc[0] - 1) * 100, 1) if len(trend30) > 1 else None,
            range_position=range_position(pctile),
        ))
    current = pd.DataFrame(rows).sort_values(["vendor", "msrp_usd"]).merge(card_status(prices), on=KEYS, how="left")
    # The listing counts decide the flag and are not published per card.
    current = listing_quality(current).drop(columns=["listings_in_stock", "amazon_listings", "days_90d"], errors="ignore")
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
