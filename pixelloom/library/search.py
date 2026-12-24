"""检索：倒排索引打分 + 结构化过滤 + 结果解释。

为什么不用向量库：
这批素材的检索词几乎都是「名词 + 名词」（黑熊、溶洞、刀剑、界面按钮），
倒排索引在这类查询上比任何小模型都准，而且零下载、可解释、毫秒级。
向量只是补充召回手段，接口留了 modalities/semantic 扩展位。
"""
from __future__ import annotations

import json
import math
import sqlite3
from typing import Iterable

from . import db, text
from ..config import Settings


def _row_to_asset(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "rel_path": row["rel_path"],
        "abs_path": row["abs_path"],
        "name": row["name"],
        "ext": row["ext"],
        "modality": row["modality"],
        "subtype": row["subtype"],
        "category": row["category"],
        "path_segs": json.loads(row["path_segs"]),
        "size": row["size"],
        "duration": row["duration"],
        "samplerate": row["samplerate"],
        "channels": row["channels"],
        "width": row["width"],
        "height": row["height"],
        "tags": json.loads(row["tags"]),
        "manual_tags": json.loads(row["manual_tags"] or "[]"),
    }


def _load_assets(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, dict]:
    ids = list(ids)
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        q = f"SELECT * FROM assets WHERE id IN ({','.join('?' * len(chunk))})"
        for row in conn.execute(q, chunk):
            out[row["id"]] = _row_to_asset(row)
    return out


def _explain(asset: dict, scored_terms: list[tuple[str, float]]) -> str:
    """生成给调用方 AI 看的人话解释。单字命中不参与解释，噪音太大。"""
    name_tokens = set(text.tokenize(asset["name"]))
    path_tokens = set(text.tokenize(" ".join(asset["path_segs"])))
    tag_tokens = set(text.tokenize(" ".join(asset["manual_tags"])))

    parts: list[str] = []
    for term, _score in scored_terms:
        if len(term) < 2:
            continue
        if term in name_tokens:
            parts.append(f"{term}(名称)")
        elif term in tag_tokens:
            parts.append(f"{term}(手动标签)")
        elif term in path_tokens:
            parts.append(f"{term}(路径)")
        if len(parts) >= 4:
            break
    return "命中 " + " · ".join(parts) if parts else ""


def search(
    settings: Settings,
    conn: sqlite3.Connection,
    query: str,
    modality: str | None = None,
    category: str | None = None,
    subtype: str | None = None,
    limit: int = 30,
    offset: int = 0,
    terms: dict[str, float] | None = None,
) -> dict:
    query = (query or "").strip()
    if not query:
        return {"query": query, "total": 0, "results": [], "terms": [], "slots": {}, "approximate": False}

    qterms = terms or text.expand(query, settings.synonyms_enabled)
    if not qterms:
        return {"query": query, "total": 0, "results": [], "terms": [], "slots": {}, "approximate": False}

    total_assets = conn.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"] or 1

    # 一次取回所有 postings
    term_list = list(qterms.keys())
    postings: list[sqlite3.Row] = []
    for i in range(0, len(term_list), 400):
        chunk = term_list[i : i + 400]
        sql = (
            "SELECT term, asset_id, w FROM asset_terms "
            f"WHERE term IN ({','.join('?' * len(chunk))})"
        )
        postings.extend(conn.execute(sql, chunk).fetchall())

    df: dict[str, int] = {}
    scores: dict[str, float] = {}
    hits: dict[str, list[tuple[str, float]]] = {}

    for row in postings:
        term = row["term"]
        df[term] = df.get(term, 0) + 1
        contribution = row["w"] * qterms[term]  # idf 在下面统一乘
        scores[row["asset_id"]] = scores.get(row["asset_id"], 0.0) + contribution
        hits.setdefault(row["asset_id"], []).append((term, contribution))

    # IDF 加权：用 df 归一化每个 term 的整体贡献
    idf = {t: math.log(1 + total_assets / (1 + n)) for t, n in df.items()}
    for aid, terms_list in hits.items():
        total = 0.0
        for t, c in terms_list:
            total += c * idf.get(t, 1.0)
        scores[aid] = total

    if not scores:
        return {"query": query, "total": 0, "results": [], "terms": [], "slots": {}, "approximate": False}

    # 只用单字命中的结果噪音极大（"声"、"斗"几乎命中全库），
    # 因此要求至少命中一个多字词；命中越多概念，加权越高。
    strong_terms = {t for t in qterms if len(t) > 1}
    approximate = False

    def collect(require_strong: bool) -> list[tuple[str, float]]:
        out = []
        for aid, base in scores.items():
            matched = {t for t, _ in hits.get(aid, [])}
            strong_hits = matched & strong_terms
            if require_strong and strong_terms and not strong_hits:
                continue
            out.append((aid, base * (1.0 + 0.10 * len(strong_hits))))
        out.sort(key=lambda kv: kv[1], reverse=True)
        if out:
            floor = max(0.5, out[0][1] * 0.10)
            out = [(aid, sc) for aid, sc in out if sc >= floor]
        return out

    ranked = collect(require_strong=True)
    if not ranked:
        # 没有任何多字词命中，说明库里可能真没这类素材：
        # 退化到单字匹配，但只给一小批「近似结果」，避免把全库倒出来。
        ranked = collect(require_strong=False)[:30]
        approximate = True

    # 结构化过滤：批量取回候选的模态/分类，避免逐条查询
    if (modality or category or subtype) and ranked:
        ranked = ranked[:3000]
        meta = _load_assets(conn, [aid for aid, _ in ranked])
        filtered = []
        for aid, sc in ranked:
            asset = meta.get(aid)
            if not asset:
                continue
            if modality and asset["modality"] != modality:
                continue
            if category and not (
                asset["category"] == category or "/".join(asset["path_segs"]).startswith(category)
            ):
                continue
            if subtype and asset["subtype"] != subtype:
                continue
            filtered.append((aid, sc))
        ranked = filtered

    page = ranked[offset : offset + limit]
    assets = _load_assets(conn, [aid for aid, _ in page])

    results = []
    for aid, score in page:
        asset = assets.get(aid)
        if not asset:
            continue
        term_hits = sorted(hits.get(aid, []), key=lambda kv: kv[1], reverse=True)
        item = dict(asset)
        item["score"] = round(score, 3)
        item["why"] = _explain(asset, term_hits)
        results.append(item)

    return {
        "query": query,
        "total": len(ranked),
        "results": results,
        "terms": sorted(qterms.keys())[:40],
        "slots": text.detect_slots(query),
        "detected_modality": text.detect_modality(query),
        "approximate": approximate,
    }


def browse(
    settings: Settings,
    conn: sqlite3.Connection,
    modality: str | None = None,
    category: str | None = None,
    subtype: str | None = None,
    sort: str = "path",
    limit: int = 30,
    offset: int = 0,
) -> dict:
    where = ["1=1"]
    params: list = []
    if modality:
        where.append("modality = ?")
        params.append(modality)
    if category:
        where.append("(category = ? OR rel_path LIKE ?)")
        params.extend([category, category + "/%"])
    if subtype:
        where.append("subtype = ?")
        params.append(subtype)

    order = {
        "path": "rel_path COLLATE NOCASE ASC",
        "name": "name COLLATE NOCASE ASC, rel_path ASC",
        "duration": "duration DESC NULLS LAST",
        "size": "size DESC",
        "recent": "mtime DESC",
    }.get(sort, "rel_path COLLATE NOCASE ASC")

    clause = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) AS n FROM assets WHERE {clause}", params).fetchone()["n"]
    rows = conn.execute(
        f"SELECT * FROM assets WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()

    return {"total": total, "offset": offset, "limit": limit, "results": [_row_to_asset(r) for r in rows]}


def category_tree(conn: sqlite3.Connection) -> list[dict]:
    """按 rel_path 的目录层级构建分类树（含计数）。"""

    rows = conn.execute("SELECT rel_path, modality FROM assets").fetchall()
    root: dict = {}

    for row in rows:
        parts = row["rel_path"].split("/")[:-1]
        node = root
        for depth, seg in enumerate(parts):
            if seg not in node:
                node[seg] = {
                    "name": seg,
                    "count": 0,
                    "children": {},
                    "path": "/".join(parts[: depth + 1]),
                }
            node[seg]["count"] += 1
            node = node[seg]["children"]

    def to_list(node: dict) -> list[dict]:
        items = []
        for child in node.values():
            items.append(
                {
                    "name": child["name"],
                    "path": child["path"],
                    "count": child["count"],
                    "children": to_list(child["children"]),
                }
            )
        items.sort(key=lambda x: (-x["count"], x["name"]))
        return items

    return to_list(root)


def stats(conn: sqlite3.Connection) -> dict:
    by_mod = {
        r["modality"]: r["n"]
        for r in conn.execute("SELECT modality, COUNT(*) AS n FROM assets GROUP BY modality")
    }
    by_sub = {
        (r["subtype"] or "-"): r["n"]
        for r in conn.execute(
            "SELECT subtype, COUNT(*) AS n FROM assets WHERE modality='audio' GROUP BY subtype"
        )
    }
    total = conn.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"]
    size = conn.execute("SELECT COALESCE(SUM(size),0) AS s FROM assets").fetchone()["s"]
    dur = conn.execute("SELECT COALESCE(SUM(duration),0) AS d FROM assets").fetchone()["d"]
    return {
        "total": total,
        "bytes": size,
        "audio_seconds": round(dur, 1),
        "by_modality": by_mod,
        "audio_subtypes": by_sub,
        "last_scan_at": db.get_meta(conn, "last_scan_at"),
    }
