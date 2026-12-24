"""SQLite 索引层。整个库就是一个 .db 文件，删了重扫即可。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id          TEXT PRIMARY KEY,
    rel_path    TEXT NOT NULL UNIQUE,
    abs_path    TEXT NOT NULL,
    name        TEXT NOT NULL,
    ext         TEXT NOT NULL,
    modality    TEXT NOT NULL,
    subtype     TEXT,
    category    TEXT,
    path_segs   TEXT NOT NULL DEFAULT '[]',
    size        INTEGER NOT NULL DEFAULT 0,
    mtime       REAL NOT NULL DEFAULT 0,
    duration    REAL,
    samplerate  INTEGER,
    channels    INTEGER,
    width       INTEGER,
    height      INTEGER,
    desc        TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '[]',
    manual_tags TEXT NOT NULL DEFAULT '[]',
    indexed_at  REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS asset_terms (
    term     TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    w        REAL NOT NULL,
    PRIMARY KEY (term, asset_id)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_terms_term  ON asset_terms(term);
-- WITHOUT ROWID 表按 (term, asset_id) 聚簇，按 asset_id 删除会全表扫描，
-- 建这个索引后重扫从 O(n²) 变成线性，1 万条素材快一个数量级。
CREATE INDEX IF NOT EXISTS idx_terms_asset ON asset_terms(asset_id);
CREATE INDEX IF NOT EXISTS idx_assets_mod  ON assets(modality);
CREATE INDEX IF NOT EXISTS idx_assets_cat  ON assets(category);
CREATE INDEX IF NOT EXISTS idx_assets_sub  ON assets(subtype);

CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);

-- 外部素材源：主目录之外注册的任意目录。
-- 其文件的 rel_path 统一带 "<label>/" 前缀，与主目录共用一张 assets 表。
CREATE TABLE IF NOT EXISTS sources (
    id         TEXT PRIMARY KEY,
    root       TEXT NOT NULL UNIQUE,
    label      TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL DEFAULT 0
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        (key, value),
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return row["v"] if row else default
