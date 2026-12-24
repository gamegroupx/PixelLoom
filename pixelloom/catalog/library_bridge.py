"""本地素材库桥接层：分词/同义词、只读索引快照与同步。

负责把「本地素材库」里用户自己的素材（图片/音频/视频/模型）映射进 PixelLoom 统一目录，
并提供与生成素材共用的一套中文分词与检索扩展。绝不修改或删除用户原始文件。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..library import db as lib_db
from ..library import scan as lib_scan
from ..library import sources as lib_sources
from ..library import text as lib_text


def tokenize(text: str) -> list[str]:
    return lib_text.tokenize(text)


def token_weights(text: str) -> dict[str, float]:
    return lib_text.token_weights(text)


# PixelLoom 特效领域同义词（与素材库 text.SYNONYMS 合并使用）
FX_SYNONYMS: dict[str, list[str]] = {
    "爆炸": ["爆破", "爆裂", "火球", "爆开", "explosion", "blast"],
    "雷电": ["闪电", "电击", "雷击", "电弧", "lightning", "bolt"],
    "激光": ["光束", "射线", "炮击", "laser", "beam"],
    "命中": ["打击", "受击", "斩击", "暴击", "impact", "hit"],
    "拖尾": ["尾迹", "残影", "弹道", "trail", "comet"],
    "冲击波": ["气浪", "波纹", "扩散", "shockwave", "wave"],
    "蓄力": ["蓄能", "充能", "charge"],
    "调色板": ["配色", "色盘", "palette"],
    "像素": ["pixel", "像素风", "像素画"],
    "特效": ["效果", "fx", "effect"],
    "斩击": ["挥砍", "slash", "挥击"],
    "穿刺": ["刺击", "pierce", "刺穿"],
}


def expand_fx_terms(query: str, enabled: bool = True) -> dict[str, float]:
    """中文二元组 + 基础同义词（素材库）+ 特效同义词（合并）。"""
    weights = token_weights(query)
    if not enabled:
        return weights
    lowered = query.lower()
    merged: dict[str, list[str]] = {}
    for k, v in lib_text.SYNONYMS.items():
        merged.setdefault(k.lower(), []).extend(v)
    for k, v in FX_SYNONYMS.items():
        merged.setdefault(k.lower(), []).extend(v)
    for key, alts in merged.items():
        if key and key in lowered:
            for alt in alts:
                for tok, w in token_weights(alt).items():
                    val = w * 0.7
                    if weights.get(tok, 0.0) < val:
                        weights[tok] = val
    return weights


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def read_index(settings) -> dict | None:
    """只读读取素材库索引快照。"""
    db_path = settings.library_db_path
    if not db_path.exists():
        return None
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "assets" not in tables:
            return None
        lib_sources_list = []
        if "sources" in tables:
            for row in conn.execute("SELECT root, label FROM sources ORDER BY created_at"):
                lib_sources_list.append({"root": row["root"], "label": row["label"]})
        asset_rows = []
        for row in conn.execute("SELECT * FROM assets"):
            asset_rows.append({k: row[k] for k in row.keys()})
        return {
            "home": str(settings.home),
            "library_root": str(settings.library_root),
            "db_path": str(db_path),
            "sources": lib_sources_list,
            "assets": asset_rows,
        }
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _scan_dir(settings, root: Path, prefix: str = "") -> list[dict]:
    records = []
    if not root.is_dir():
        return records
    for p in root.rglob("*"):
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(root).parts):
            continue
        rec = lib_scan.build_record(settings, p, root, prefix)
        if rec:
            records.append(rec)
    return records


def configured(settings) -> bool:
    """素材库是否有可用的素材（索引有资产，或主目录里有可扫描文件）。"""
    idx = read_index(settings)
    if idx is not None:
        return bool(idx.get("assets"))
    return bool(_scan_dir(settings, settings.library_root))


def library_state(settings) -> dict:
    """素材库状态：configured=有数据目录；available=库中有素材。"""
    idx = read_index(settings)
    if idx is not None:
        if not idx.get("assets"):
            return {
                "configured": True, "available": False, "library_root": str(settings.library_root),
                "reason": "素材库索引为空，可在素材库页面扫描或上传素材",
            }
        return {
            "configured": True, "available": True, "library_root": str(settings.library_root),
            "user_assets": len(idx.get("assets") or []),
            "reason": "已连接本地素材库",
        }
    if _scan_dir(settings, settings.library_root):
        return {
            "configured": True, "available": True, "library_root": str(settings.library_root),
            "reason": "素材库目录包含素材文件（尚未建立索引）",
        }
    return {
        "configured": False, "available": False, "library_root": str(settings.library_root),
        "reason": "素材库为空，可在素材库页面扫描或上传素材",
    }


def read_user_source(settings) -> dict | None:
    """返回素材库用户素材的只读快照；无索引且无文件时返回 None。"""
    idx = read_index(settings)
    if idx is not None:
        if not idx.get("assets"):
            return None
        return {
            "kind": "library",
            "home": idx["home"],
            "library_root": idx["library_root"],
            "sources": idx["sources"],
            "assets": idx["assets"],
            "mode": "index.db",
        }
    records = _scan_dir(settings, settings.library_root)
    if not records:
        return None
    return {
        "kind": "library",
        "home": str(settings.home),
        "library_root": str(settings.library_root),
        "sources": [],
        "assets": records,
        "mode": "directory-scan",
    }


def register_with_library(settings, path: str | Path, label: str | None = None) -> dict:
    """把任意目录登记为素材库的识别文件夹并触发扫描。"""
    conn = lib_db.connect(settings.library_db_path)
    try:
        rec = lib_sources.add_source(settings, conn, str(path), label)
        scan_result = lib_scan.scan(settings, full=False)
        return {"ok": True, "library_root": str(settings.library_root), "source": rec, "scan": scan_result}
    finally:
        conn.close()


def library_search(settings, query: str, limit: int = 10) -> dict:
    """在素材库中检索（只读）。"""
    from ..library import search as lib_search

    conn = lib_db.connect(settings.library_db_path)
    try:
        res = lib_search.search(settings, conn, query, limit=limit)
    finally:
        conn.close()
    return res
