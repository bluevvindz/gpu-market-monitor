"""Concurrent player counts for a fixed basket of top Steam games.

ISteamUserStats/GetNumberOfCurrentPlayers needs no API key. Each run takes
one sample per game; daily aggregates are built downstream. Stored as one
Parquet file per month to keep files small.
"""
from __future__ import annotations

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={appid}"


def run(cfg: dict, http: Http) -> SourceResult:
    now = utcnow()
    rows, errors = [], []
    apps = read_csv_config("steam_apps.csv")
    for a in apps:
        try:
            j = http.get(URL.format(appid=a["appid"]), retries=2).json()["response"]
            if j.get("result") != 1:
                raise SourceError(f"result={j.get('result')}")
            rows.append({"sampled_at": now, "appid": int(a["appid"]), "game": a["game"],
                         "player_count": int(j["player_count"])})
        except Exception as e:
            errors.append(f"{a['appid']}: {e}")
    if len(rows) < len(apps) / 2:
        raise SourceError(f"steam players: {len(errors)} of {len(apps)} failed: {errors[:3]}")
    df = pd.DataFrame(rows)
    upsert_parquet(df, raw_dir("steam_players") / f"{now:%Y-%m}.parquet", keys=["sampled_at", "appid"])
    return SourceResult(rows=len(df), detail={"errors": errors}, last_data_date=str(now.date()))
