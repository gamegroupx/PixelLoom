"""PixelLoom 统一目录库（SQLite WAL）。与素材库的 index.db 分开存放。"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS fx_assets (
  id             TEXT PRIMARY KEY,
  source         TEXT NOT NULL,
  rel_path       TEXT NOT NULL UNIQUE,
  abs_path       TEXT NOT NULL DEFAULT '',
  name           TEXT NOT NULL,
  ext            TEXT NOT NULL,
  modality       TEXT NOT NULL,
  subtype        TEXT,
  category       TEXT NOT NULL DEFAULT '',
  path_segs      TEXT NOT NULL DEFAULT '[]',
  size           INTEGER NOT NULL DEFAULT 0,
  mtime          REAL NOT NULL DEFAULT 0,
  duration       REAL,
  width          INTEGER,
  height         INTEGER,
  desc           TEXT NOT NULL DEFAULT '',
  tags           TEXT NOT NULL DEFAULT '[]',
  manual_tags    TEXT NOT NULL DEFAULT '[]',
  kind           TEXT,
  palette_id     TEXT,
  pattern_id     TEXT,
  recipe_id      TEXT,
  recipe_version INTEGER,
  spec_hash      TEXT,
  frame_count    INTEGER,
  fps            REAL,
  loop           INTEGER NOT NULL DEFAULT 0,
  pivot_json     TEXT,
  events_json    TEXT,
  meta_json      TEXT,
  preview_rel    TEXT,
  spec_version   INTEGER,
  engine_version TEXT,
  generated_at   REAL,
  indexed_at     REAL NOT NULL DEFAULT 0,
  domain         TEXT,
  logical_id     TEXT,
  project_id     TEXT,
  style_hash     TEXT
);

CREATE TABLE IF NOT EXISTS fx_asset_terms (
  term     TEXT NOT NULL,
  asset_id TEXT NOT NULL,
  w        REAL NOT NULL,
  PRIMARY KEY (term, asset_id)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_fx_terms_term ON fx_asset_terms(term);
CREATE INDEX IF NOT EXISTS idx_fx_terms_asset ON fx_asset_terms(asset_id);
CREATE INDEX IF NOT EXISTS idx_fx_assets_source ON fx_assets(source, modality);
CREATE INDEX IF NOT EXISTS idx_fx_assets_kind ON fx_assets(kind);
CREATE INDEX IF NOT EXISTS idx_fx_assets_palette ON fx_assets(palette_id);
CREATE INDEX IF NOT EXISTS idx_fx_assets_spec ON fx_assets(spec_hash);
CREATE INDEX IF NOT EXISTS idx_fx_assets_pattern ON fx_assets(pattern_id);
CREATE INDEX IF NOT EXISTS idx_fx_assets_logical ON fx_assets(logical_id);
CREATE INDEX IF NOT EXISTS idx_fx_assets_project ON fx_assets(project_id);

CREATE TABLE IF NOT EXISTS fx_specs (
  spec_hash       TEXT PRIMARY KEY,
  spec_json       TEXT NOT NULL,
  normalized_json TEXT NOT NULL,
  palette_id      TEXT,
  seed            INTEGER,
  created_at      REAL,
  hit_count       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fx_jobs (
  id           TEXT PRIMARY KEY,
  kind         TEXT NOT NULL,
  status       TEXT NOT NULL,
  progress     INTEGER DEFAULT 0,
  total        INTEGER DEFAULT 0,
  payload_json TEXT,
  result_json  TEXT,
  error        TEXT,
  created_at   REAL,
  started_at   REAL,
  finished_at  REAL
);

CREATE TABLE IF NOT EXISTS fx_sources (
  id              TEXT PRIMARY KEY,
  kind            TEXT NOT NULL,
  root            TEXT NOT NULL,
  label           TEXT NOT NULL,
  last_sync_at    REAL,
  last_result_json TEXT
);

CREATE TABLE IF NOT EXISTS fx_meta (
  k TEXT PRIMARY KEY,
  v TEXT
);

CREATE TABLE IF NOT EXISTS fx_user_palettes (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  json            TEXT NOT NULL,
  source_asset_id TEXT,
  created_at      REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fx_projects (
  project_id      TEXT PRIMARY KEY,
  root            TEXT NOT NULL UNIQUE,
  name            TEXT NOT NULL DEFAULT '',
  engine          TEXT NOT NULL DEFAULT 'godot4',
  style_id        TEXT,
  style_version   INTEGER NOT NULL DEFAULT 1,
  style_hash      TEXT,
  export_revision INTEGER NOT NULL DEFAULT 0,
  created_at      REAL NOT NULL DEFAULT 0,
  updated_at      REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fx_project_assets (
  project_id  TEXT NOT NULL,
  logical_id  TEXT NOT NULL,
  asset_id    TEXT NOT NULL,
  kind        TEXT NOT NULL DEFAULT '',
  title       TEXT NOT NULL DEFAULT '',
  domain      TEXT NOT NULL DEFAULT '',
  version     INTEGER NOT NULL DEFAULT 1,
  spec_hash   TEXT NOT NULL DEFAULT '',
  style_hash  TEXT NOT NULL DEFAULT '',
  status      TEXT NOT NULL DEFAULT 'active',
  updated_at  REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (project_id, logical_id)
);
CREATE INDEX IF NOT EXISTS idx_fx_project_assets_asset ON fx_project_assets(asset_id);

CREATE TABLE IF NOT EXISTS fx_styles (
  style_hash  TEXT PRIMARY KEY,
  style_id    TEXT NOT NULL,
  version     INTEGER NOT NULL DEFAULT 1,
  json        TEXT NOT NULL,
  created_at  REAL NOT NULL DEFAULT 0
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def now() -> float:
    return time.time()


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO fx_meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, value))
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT v FROM fx_meta WHERE k=?", (key,)).fetchone()
    return row["v"] if row else default
