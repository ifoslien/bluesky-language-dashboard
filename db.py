"""
SQLite storage for the dashboard. Every data source ends up in this one file.

Tables
  post_counts   live post stream, counted per 10 minute bucket
  speakers      speaker population per language (CLDR)
  forecasts     each hourly prediction alongside the actual value once known
  model_state   saved forecasting model parameters per language
  meta          small key value store (stream cursor, last processed hour)
"""

import os
import sqlite3
import threading

import pandas as pd

DB_PATH = os.environ.get("DB_PATH", "monitor.db")
BUCKET_SECONDS = 600

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS post_counts (
    bucket_start    INTEGER NOT NULL,
    declared_lang   TEXT    NOT NULL,
    detected_lang   TEXT    NOT NULL,
    confidence_band TEXT    NOT NULL,
    mismatch        INTEGER NOT NULL,
    n               INTEGER NOT NULL,
    PRIMARY KEY (bucket_start, declared_lang, detected_lang, confidence_band, mismatch)
);
CREATE INDEX IF NOT EXISTS idx_counts_time ON post_counts (bucket_start);

CREATE TABLE IF NOT EXISTS speakers (
    lang          TEXT PRIMARY KEY,
    language_name TEXT,
    speakers      INTEGER,
    main_country  TEXT
);

CREATE TABLE IF NOT EXISTS forecasts (
    target_hour INTEGER NOT NULL,
    lang        TEXT    NOT NULL,
    model       TEXT    NOT NULL,
    predicted   REAL    NOT NULL,
    made_at     INTEGER NOT NULL,
    actual      REAL,
    PRIMARY KEY (target_hour, lang, model)
);

CREATE TABLE IF NOT EXISTS model_state (
    lang       TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with _lock, connect() as conn:
        conn.executescript(SCHEMA)
        count = conn.execute("SELECT COUNT(*) FROM speakers").fetchone()[0]
    if count == 0 and os.path.exists("speakers.csv"):
        load_speakers("speakers.csv")


def load_speakers(path):
    df = pd.read_csv(path, keep_default_na=False)
    with _lock, connect() as conn:
        conn.execute("DELETE FROM speakers")
        conn.executemany(
            "INSERT INTO speakers VALUES (?, ?, ?, ?)",
            df[["lang", "language_name", "speakers", "main_country"]].itertuples(index=False),
        )


def add_counts(rows):
    """rows is a list of (bucket_start, declared, detected, band, mismatch, n)"""
    if not rows:
        return
    with _lock, connect() as conn:
        conn.executemany(
            """
            INSERT INTO post_counts VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (bucket_start, declared_lang, detected_lang, confidence_band, mismatch)
            DO UPDATE SET n = n + excluded.n
            """,
            rows,
        )


def get_meta(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(key, value):
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def query(sql, params=()):
    with connect() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def execute(sql, params=()):
    with _lock, connect() as conn:
        conn.execute(sql, params)


def executemany(sql, rows):
    with _lock, connect() as conn:
        conn.executemany(sql, rows)


def compact(older_than):
    """Merge 10 minute buckets older than the given time into hourly buckets to keep the file small."""
    with _lock, connect() as conn:
        conn.execute("DROP TABLE IF EXISTS temp_rollup")
        conn.execute(
            """
            CREATE TEMP TABLE temp_rollup AS
            SELECT (bucket_start / 3600) * 3600 AS bucket_start, declared_lang, detected_lang,
                   confidence_band, mismatch, SUM(n) AS n
            FROM post_counts
            WHERE bucket_start < ?
            GROUP BY 1, 2, 3, 4, 5
            """,
            (older_than,),
        )
        conn.execute("DELETE FROM post_counts WHERE bucket_start < ?", (older_than,))
        conn.execute("INSERT INTO post_counts SELECT * FROM temp_rollup")
        conn.execute("DROP TABLE temp_rollup")


def snapshot(dest_path):
    """Consistent copy of the database for backup."""
    with _lock:
        src = connect()
        dst = sqlite3.connect(dest_path)
        src.backup(dst)
        dst.close()
        src.close()
