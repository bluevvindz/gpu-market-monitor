"""Amazon GPU price history from the Keepa API (paid, Starter plan).

What it does each run
1. Discovery: for every GPU variant in seeds/gpu_catalog.csv, search Keepa for
   Amazon listings (10 tokens per search page) and keep up to
   `listings_per_variant` whose title clearly matches that card. The result is
   remembered in raw_meta/keepa_listings.json and refreshed every
   `rediscover_days`, so new board-partner listings get picked up without
   anyone editing ASINs. seeds/keepa_asins.csv can pin or exclude ASINs.
2. History: one product request per 100 ASINs returns each listing's full
   price history (Keepa tracks since 2011, or since the listing appeared).
   Re-fetching the full history every run is cheap (1 token per ASIN, plus
   Buy Box) and makes the raw table self-healing.

Tokens are the constraint: Starter refills 20/min into a bucket that holds at
most an hour's worth. The source reads the live balance from Keepa's free
/token endpoint and waits briefly for refills (up to `max_wait_minutes`). A run
that runs short fetches what it can afford, stalest listings first, and the
next run takes the rest, so Keepa never holds the pipeline for long.

Keepa time = minutes since 2011-01-01 UTC. Prices are integer cents; -1 means
no offer (out of stock). Buy Box history (csv[18]) is (time, price, shipping)
triples; the others are (time, price) pairs.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, private_dir, raw_dir, read_csv_config, upsert_parquet, utcnow

API = "https://api.keepa.com"
KEEPA_EPOCH = dt.datetime(2011, 1, 1, tzinfo=dt.UTC)
# csv index -> (series name, stride)
SERIES = {0: ("amazon", 2), 1: ("new_3p", 2), 18: ("buy_box", 3)}
GRAPHICS_CARD_CATEGORY = 284822  # Amazon.com "Computer Graphics Cards"
SEARCH_COST = 10

NOT_A_CARD = re.compile(
    r"\b(laptop|notebook|renewed|refurbished|used|pre-?owned|gaming pc|desktop pc|desktop computer|"
    r"tower|prebuilt|core i[3579]|ryzen [3579]|water ?block|backplate|bracket|riser|cable|fan replacement|"
    r"cooler for)\b", re.I)
LOOKS_LIKE_A_CARD = re.compile(r"graphics card|video card|\bgpu\b|gddr\d", re.I)
# Retail controls (seeds/retail_controls.csv): desktop DDR5/DDR4 kits (the same retailer's price for
# plain DRAM, to time the memory squeeze monthly) and desktop CPUs (same retailer, same tariffs and
# channel, no graphics memory: the control for everything that isn't memory). Stored with vendor
# "Control" in the same private table, so the GPU marts (which join gpu_catalog) never see them and
# the purge covers them.
CONTROL_VENDOR = "Control"
NOT_A_RETAIL_CONTROL = re.compile(r"\b(so-?dimm|laptop|notebook|server|rdimm|registered|ecc|renewed|refurbished|used|"
                               r"pre-?owned|gaming pc|desktop pc|desktop computer|all-in-one|tower|prebuilt|heatsink only)\b", re.I)


def decode(csv_list: list | None, stride: int = 2) -> list[tuple[dt.datetime, float | None]]:
    """Keepa history array -> [(time, price)]. For triples, price includes shipping."""
    if not csv_list:
        return []
    out = []
    for i in range(0, len(csv_list) - stride + 1, stride):
        t, p = csv_list[i], csv_list[i + 1]
        if stride == 3 and p >= 0 and csv_list[i + 2] > 0:
            p += csv_list[i + 2]
        out.append((KEEPA_EPOCH + dt.timedelta(minutes=int(t)), None if p < 0 else p / 100.0))
    return out


def model_pattern(gpu_model: str, variant: str) -> re.Pattern:
    """Title regex for one card, e.g. 'RTX 5070' but not 'RTX 5070 Ti'."""
    m = re.search(r"((?:RTX|RX|Arc)\s+[A-Z]?\d{3,4})((?:\s+(?:Ti|XTX|XT|GRE|SUPER))*)\s*$", gpu_model, re.I)
    if not m:
        raise ValueError(f"can't build a title pattern for {gpu_model!r}")
    base = r"\s?".join(re.escape(x) for x in m.group(1).split())
    suffix = m.group(2).split()
    suffix_re = "".join(r"\s?" + re.escape(s) for s in suffix)
    # The next word must not extend the name (5070 vs 5070 Ti, 7900 XT vs XTX).
    not_longer = r"(?![\s-]?(?:Ti|SUPER|XTX|XT|GRE)\b)" if not suffix else (
        r"(?!X)" if suffix[-1].upper() == "XT" else "")
    mem = ""
    if variant:
        gb = re.escape(variant.upper().replace("GB", ""))
        mem = rf"(?=.*(?<!\d){gb}\s?GB)"
    return re.compile(rf"{mem}.*\b{base}{suffix_re}\b{not_longer}", re.I)


def title_matches(title: str, pattern: re.Pattern) -> bool:
    return bool(title and pattern.search(title) and LOOKS_LIKE_A_CARD.search(title)
                and not NOT_A_CARD.search(title))


class Keepa:
    def __init__(self, http: Http, key: str, domain: int, max_wait_minutes: float, reserve: int):
        self.http, self.key, self.domain = http, key, domain
        self.deadline = time.monotonic() + max_wait_minutes * 60
        self.reserve = reserve
        self.tokens_left: int | None = None
        self.refill_rate = 20
        self.tokens_used = 0

    def _note(self, j: dict) -> None:
        if "tokensLeft" in j:
            self.tokens_left = int(j["tokensLeft"])
        if j.get("refillRate"):
            self.refill_rate = int(j["refillRate"])
        self.tokens_used += int(j.get("tokensConsumed") or 0)

    def refresh_balance(self) -> None:
        self._note(self.http.get(f"{API}/token", params={"key": self.key}, timeout=30).json())

    def afford(self, cost: int) -> bool:
        """Wait for refills until `cost` fits; False if that would pass the deadline."""
        if self.tokens_left is None:
            self.refresh_balance()
        while self.tokens_left - cost < self.reserve:
            need = cost + self.reserve - self.tokens_left
            wait = 60 * need / max(self.refill_rate, 1) + 5
            if time.monotonic() + wait > self.deadline:
                return False
            time.sleep(min(wait, 300))
            self.refresh_balance()
        return True

    def get(self, path: str, **params) -> dict:
        r = self.http.get(f"{API}/{path}", params={"key": self.key, "domain": self.domain, **params},
                          timeout=180, ok_statuses=(200, 429))
        j = r.json()
        self._note(j)
        if r.status_code == 429 or "error" in j:
            raise SourceError(f"keepa {path}: {j.get('error') or 'out of tokens (429)'}")
        return j


def least_recently_fetched_first(asins: list[str]) -> list[str]:
    """Order ASINs so a token-short run fetches the stalest first and the next run picks up the rest."""
    path = raw_dir("keepa_prices") / "keepa_prices.parquet"
    if not path.exists():
        return asins
    try:
        last = pd.read_parquet(path, columns=["asin", "fetched_at"]).groupby("asin")["fetched_at"].max().to_dict()
    except Exception:  # unreadable history is not a reason to skip a fetch
        return asins
    return sorted(asins, key=lambda a: (last.get(a) or "", a))


def listings_path():
    p = private_dir() / "raw_meta" / "keepa_listings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def discover(api: Keepa, catalog: list[dict], listings: dict, per_variant: int, rediscover_days: float,
             excluded: set[str]) -> int:
    """Search for listings of variants not searched recently. Returns searches run."""
    now = utcnow()
    searches = 0
    for c in catalog:
        vkey = f"{c['gpu_model']}|{c['variant']}"
        entry = listings.get(vkey)
        if entry and (now - dt.datetime.fromisoformat(entry["searched_at"])).days < rediscover_days:
            continue
        if not api.afford(SEARCH_COST):
            break
        short = re.sub(r"^(NVIDIA GeForce|AMD Radeon|Intel)\s+", "", c["gpu_model"])
        j = api.get("search", type="product", term=f"{short} {c['variant']} graphics card", page=0, history=0)
        searches += 1
        pat = model_pattern(c["gpu_model"], c["variant"])
        found = []
        for p in j.get("products") or []:
            cats = p.get("categories") or []
            if cats and GRAPHICS_CARD_CATEGORY not in cats:
                continue
            if p.get("asin") in excluded or not title_matches(p.get("title") or "", pat):
                continue
            found.append({"asin": p["asin"], "title": p.get("title"), "brand": p.get("brand")})
        keep = {a["asin"]: a for a in (entry or {}).get("asins", [])}  # listings never drop out of history
        for a in found:
            if len(keep) >= per_variant and a["asin"] not in keep:
                break
            keep[a["asin"]] = a
        listings[vkey] = {"gpu_model": c["gpu_model"], "variant": c["variant"], "vendor": c["vendor"],
                          "searched_at": now.isoformat(), "asins": list(keep.values())}
    return searches


def discover_controls(api: Keepa, products: list[dict], listings: dict, per_variant: int, rediscover_days: float,
                      excluded: set[str]) -> int:
    """Same as discover(), for the retail controls (memory kits, CPUs). Returns searches run."""
    now = utcnow()
    searches = 0
    for k in products:
        vkey = f"{k['product']}|control"
        entry = listings.get(vkey)
        if entry and (now - dt.datetime.fromisoformat(entry["searched_at"])).days < rediscover_days:
            continue
        if not api.afford(SEARCH_COST):
            break
        j = api.get("search", type="product", term=k["search_term"], page=0, history=0)
        searches += 1
        pat = re.compile(k["title_regex"], re.I)
        keep = {a["asin"]: a for a in (entry or {}).get("asins", [])}
        for p in j.get("products") or []:
            title = p.get("title") or ""
            if p.get("asin") in excluded or not pat.search(title) or NOT_A_RETAIL_CONTROL.search(title):
                continue
            if len(keep) >= per_variant and p["asin"] not in keep:
                break
            keep[p["asin"]] = {"asin": p["asin"], "title": title, "brand": p.get("brand")}
        listings[vkey] = {"gpu_model": k["product"], "variant": k["product_type"], "vendor": CONTROL_VENDOR,
                          "searched_at": now.isoformat(), "asins": list(keep.values())}
    return searches


def run(cfg: dict, http: Http) -> SourceResult:
    key = os.environ.get("KEEPA_API_KEY")
    if not key:
        raise SourceError("KEEPA_API_KEY is not set")
    catalog = read_csv_config("gpu_catalog.csv")
    overrides = read_csv_config("keepa_asins.csv")
    excluded = {o["asin"] for o in overrides if o.get("action") == "exclude"}
    api = Keepa(http, key, int(cfg.get("domain", 1)), float(cfg.get("max_wait_minutes", 5)),
                int(cfg.get("min_tokens_reserve", 50)))

    lp = listings_path()
    listings = json.loads(lp.read_text()) if lp.exists() else {}
    searches = discover(api, catalog, listings, int(cfg.get("listings_per_variant", 6)),
                        float(cfg.get("rediscover_days", 30)), excluded)
    if cfg.get("retail_controls", True):
        try:
            controls = read_csv_config("retail_controls.csv")
        except FileNotFoundError:
            controls = []
        searches += discover_controls(api, controls, listings, int(cfg.get("listings_per_control", 4)),
                                    float(cfg.get("rediscover_days", 30)), excluded)
    lp.write_text(json.dumps(listings, indent=1, sort_keys=True))

    meta: dict[str, dict] = {}
    for v in listings.values():
        for a in v["asins"]:
            if a["asin"] not in excluded:
                meta[a["asin"]] = {"gpu_model": v["gpu_model"], "variant": v["variant"], "vendor": v["vendor"],
                                   "brand": a.get("brand")}
    for o in overrides:
        if o.get("action") == "pin":
            cat = next((c for c in catalog if c["gpu_model"] == o["gpu_model"] and c["variant"] == o["variant"]), {})
            meta[o["asin"]] = {"gpu_model": o["gpu_model"], "variant": o["variant"],
                               "vendor": cat.get("vendor"), "brand": None}
    if not meta:
        raise SourceError("keepa: no listings found for any catalog GPU")

    buybox = bool(cfg.get("buybox", True))
    per_asin = 3 if buybox else 1  # Buy Box adds ~2 tokens per ASIN
    asins = least_recently_fetched_first(sorted(meta))
    fetched_at = utcnow().isoformat()
    rows, fetched = [], 0
    for i in range(0, len(asins), 100):
        batch = asins[i:i + 100]
        if not api.afford(per_asin * len(batch)):
            break
        j = api.get("product", asin=",".join(batch), history=1, buybox=int(buybox))
        for p in j.get("products") or []:
            m = meta.get(p["asin"], {})
            csvs = p.get("csv") or []
            fetched += 1
            for idx, (name, stride) in SERIES.items():
                for ts, price in decode(csvs[idx] if idx < len(csvs) else None, stride):
                    rows.append({"asin": p["asin"], "gpu_model": m.get("gpu_model"), "variant": m.get("variant"),
                                 "vendor": m.get("vendor"), "board_partner": p.get("brand") or m.get("brand"),
                                 "title": p.get("title"), "series": name, "observed_at": ts,
                                 "price_usd": price, "fetched_at": fetched_at})
    df = pd.DataFrame(rows)
    if df.empty:
        raise SourceError("keepa returned no price points (out of tokens before the first batch?)")
    upsert_parquet(df, raw_dir("keepa_prices") / "keepa_prices.parquet", keys=["asin", "series", "observed_at"])
    detail = {"listings": len(asins), "fetched": fetched, "searches": searches,
              "tokens_used": api.tokens_used, "tokens_left": api.tokens_left}
    if fetched < len(asins):
        detail["partial"] = True  # the rest come next run; history is re-fetched in full anyway
    return SourceResult(rows=len(df), last_data_date=str(df["observed_at"].max().date()), detail=detail)
