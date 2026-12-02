"""Warehouse adapter.

Read-only access to the dbt marts owned by the pipeline (schema `marts`). Analytics
outputs are files under $GMM_DATA_DIR, so they ship with the data snapshot. Uses Neon Postgres when NEON_DATABASE_URL is set,
otherwise the local DuckDB file the pipeline falls back to.
"""
from __future__ import annotations

import os

import duckdb
import pandas as pd


class Warehouse:
    def __init__(self, path: str | None = None):
        self.con = duckdb.connect()
        url = os.getenv("NEON_DATABASE_URL")
        if url and path is None:
            self.con.execute("INSTALL postgres; LOAD postgres;")
            safe = url.replace("'", "''")
            self.con.execute(f"ATTACH '{safe}' AS wh (TYPE postgres)")
            self.kind = "postgres"
        else:
            path = path or os.getenv("GMM_WAREHOUSE", "warehouse/gmm.duckdb")
            self.con.execute(f"ATTACH '{path}' AS wh")
            self.kind = "duckdb"
        self.marts = os.getenv("GMM_MART_SCHEMA", "marts")

    def has(self, table: str) -> bool:
        q = """select count(*) from duckdb_tables()
               where database_name = 'wh' and schema_name = ? and table_name = ?"""
        return self.con.execute(q, [self.marts, table]).fetchone()[0] > 0

    def read(self, table: str) -> pd.DataFrame:
        return self.con.execute(f'select * from wh."{self.marts}"."{table}"').df()
