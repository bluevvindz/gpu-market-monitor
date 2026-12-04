import pandas as pd

from gmm import core


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GMM_PRIVATE_DIR", str(tmp_path / "data_private"))
    legacy = tmp_path / "data" / "raw" / "prices_daily"
    legacy.mkdir(parents=True)
    pd.DataFrame({"ticker": ["NVDA"], "close": [1.0]}).to_parquet(legacy / "NVDA.parquet")
    return legacy, tmp_path / "data_private" / "raw" / "prices_daily"


def test_history_moves_to_private_dir(tmp_path, monkeypatch):
    legacy, new = _setup(tmp_path, monkeypatch)
    core.move_private_tables()
    assert not legacy.exists()
    assert (new / "NVDA.parquet").exists()


def test_public_copy_dropped_when_private_has_data(tmp_path, monkeypatch):
    legacy, new = _setup(tmp_path, monkeypatch)
    new.mkdir(parents=True)
    pd.DataFrame({"ticker": ["AMD"], "close": [2.0]}).to_parquet(new / "AMD.parquet")
    core.move_private_tables()
    assert not legacy.exists()
    assert sorted(p.name for p in new.iterdir()) == ["AMD.parquet"]
