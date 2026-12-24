"""统一目录：生成素材入库、本地素材库用户素材只读同步、统一倒排检索与统计。"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Iterable

from .. import ENGINE_VERSION
from ..spec import model
from . import db, library_bridge
from .db import connect, get_meta, now, set_meta

__all__ = [
    "connect",
    "db",
    "index_generated",
    "sync_library",
    "search_assets",
    "browse_assets",
    "get_asset",
    "row_to_asset",
    "library_stats",
    "library_bridge",
]


def _max_weight(weights: dict[str, float], text: str, mult: float) -> None:
    if not text:
        return
    for tok, w in library_bridge.token_weights(str(text)).items():
        val = w * mult
        if weights.get(tok, 0.0) < val:
            weights[tok] = val


def _terms_from_weights(weights: dict[str, float], asset_id: str) -> list[tuple[str, str, float]]:
    return [(tok, asset_id, round(w, 3)) for tok, w in sorted(weights.items()) if tok]


def build_generated_terms(spec: dict, palette: dict, recipe: dict | None, recipe_id: str | None = None) -> tuple[dict[str, float], list[str], str]:
    """权重：标题/名称 3.0；kind/recipe 2.4；palette 2.0；描述/标签/路径 1.6。"""
    weights: dict[str, float] = {}
    title = spec.get("title") or ""
    name = spec.get("name") or ""
    kind = spec.get("kind", "ambient")
    kind_label = model.KIND_LABELS.get(kind, kind)
    palette_name = palette.get("name", "")
    palette_intent = palette.get("intent", [])

    _max_weight(weights, name, 3.0)
    _max_weight(weights, title, 3.0)
    _max_weight(weights, kind, 2.4)
    _max_weight(weights, kind_label, 2.4)
    if recipe:
        _max_weight(weights, recipe.get("name", ""), 2.4)
        _max_weight(weights, recipe.get("id", ""), 2.4)
        for word in recipe.get("intent", []):
            _max_weight(weights, word, 2.4)
    if recipe_id:
        _max_weight(weights, recipe_id, 2.4)
    _max_weight(weights, palette.get("id", ""), 2.0)
    _max_weight(weights, palette_name, 2.0)
    for word in palette_intent:
        _max_weight(weights, word, 2.0)
    _max_weight(weights, spec.get("description", ""), 1.6)
    for tag in spec.get("tags", []):
        _max_weight(weights, tag, 1.6)
    for seg in [kind, kind_label, name, palette.get("id", "")]:
        _max_weight(weights, seg, 1.6)
    # P0 资产模式：pattern / element / traits 参与检索
    pattern_id = spec.get("pattern") or (recipe or {}).get("pattern") or ""
    pattern_meta: dict = {}
    if pattern_id:
        try:
            from ..patterns.catalog import get_pattern

            pattern_meta = get_pattern(pattern_id) or {}
        except Exception:  # noqa: BLE001
            pattern_meta = {}
        _max_weight(weights, pattern_id, 2.4)
        for word in [pattern_meta.get("name", ""), pattern_meta.get("code", "")] + list(pattern_meta.get("intent", [])):
            _max_weight(weights, word, 2.4)
    element = spec.get("element") or ""
    if element:
        _max_weight(weights, element, 2.2)
    for trait in spec.get("traits", []) or []:
        _max_weight(weights, str(trait), 1.6)

    tags: list[str] = []
    tag_source = (
        ([title] if title else [])
        + [kind_label]
        + list(recipe.get("intent", []) if recipe else [])
        + list(palette_intent)
        + [palette_name]
        + list(spec.get("tags", []))
        + ([pattern_meta.get("name", ""), pattern_meta.get("code", ""), element] if pattern_id or element else [])
    )
    for tag in tag_source:
        if tag and tag not in tags:
            tags.append(tag)
    desc = spec.get("description") or f"{title or name} · {kind_label} · {palette_name}"
    return weights, tags, desc


def index_generated(settings, conn, asset: dict, spec: dict, palette: dict, recipe: dict | None = None) -> dict:
    """把一次成功导出登记进 fx_assets / fx_asset_terms（幂等）。"""
    info = asset
    aid = info["asset_id"]
    kind = spec.get("kind", "ambient")
    domain = spec.get("domain") or info.get("domain") or ("art" if str(kind).startswith("art.") else "vfx")
    kind_dir = info.get("kind_dir") or ("art" if domain == "art" else kind)
    logical_id = info.get("logical_id") or spec.get("logical_id") or ""
    project_id = info.get("project_id") or spec.get("project_id") or ""
    style_hash = info.get("style_hash") or spec.get("style_hash") or ""
    out_dir = Path(info["files"]["dir"])
    rel_path = f"out/{kind_dir}/{out_dir.name}/spritesheet.png"
    preview_rel = f"out/{kind_dir}/{out_dir.name}/preview.png"
    weights, tags, desc = build_generated_terms(spec, palette, recipe, spec.get("_recipe_id"))
    recipe_info = info.get("recipe") or {}
    recipe_id = recipe_info.get("id") or spec.get("recipe_id") or ""
    recipe_version = recipe_info.get("recipe_version")

    prev = conn.execute("SELECT manual_tags FROM fx_assets WHERE id=?", (aid,)).fetchone()
    manual = json.loads(prev["manual_tags"] or "[]") if prev else []
    pattern_id = spec.get("pattern") or (recipe or {}).get("pattern") or ""
    meta_snapshot = {
        "title": spec.get("title", ""),
        "description": spec.get("description", ""),
        "tags": spec.get("tags", []),
        "palette_name": palette.get("name", ""),
        "recipe_name": recipe_info.get("name", ""),
        "canvas": spec.get("canvas"),
        "trim_rect": info.get("trim_rect"),
        "pattern": pattern_id,
        "element": spec.get("element", ""),
        "license": "user_owned" if info.get("user_owned") or spec.get("license") == "user_owned" else spec.get("license", "system"),
        "user_owned": bool(info.get("user_owned")),
        "external_refs": info.get("external_refs", []),
        "traits": spec.get("traits", []),
        "engine_hints": spec.get("engine_hints", {}),
        "parts": info.get("parts", []),
        "domain": domain,
        "logical_id": logical_id,
        "project_id": project_id,
        "style_hash": style_hash,
        "style": spec.get("style") or None,
        "art": info.get("art") or spec.get("art") or None,
        "post": spec.get("post") or None,
    }
    rec = {
        "id": aid,
        "source": "generated",
        "rel_path": rel_path,
        "abs_path": info["files"].get("spritesheet", ""),
        "name": spec.get("title") or spec.get("name") or aid,
        "ext": ".png",
        "modality": "art" if domain == "art" else "fx",
        "subtype": kind,
        "category": model.KIND_LABELS.get(kind, kind),
        "path_segs": json.dumps(["out", kind_dir, out_dir.name], ensure_ascii=False),
        "size": Path(info["files"].get("spritesheet", "")).stat().st_size if info["files"].get("spritesheet") and Path(info["files"]["spritesheet"]).exists() else 0,
        "mtime": now(),
        "duration": round(int(spec["timing"]["frames"]) / max(float(spec["timing"]["fps"]), 1.0), 3),
        "width": info.get("width"),
        "height": info.get("height"),
        "desc": desc,
        "tags": json.dumps(tags, ensure_ascii=False),
        "manual_tags": json.dumps(manual, ensure_ascii=False),
        "kind": kind,
        "palette_id": palette.get("id"),
        "recipe_id": recipe_id or None,
        "pattern_id": pattern_id or None,
        "recipe_version": recipe_version,
        "spec_hash": info.get("spec_hash"),
        "frame_count": int(spec["timing"]["frames"]),
        "fps": float(spec["timing"]["fps"]),
        "loop": 1 if spec["timing"].get("loop") else 0,
        "pivot_json": json.dumps(spec.get("pivot", {}), ensure_ascii=False),
        "events_json": json.dumps(spec.get("events", []), ensure_ascii=False),
        "meta_json": json.dumps(meta_snapshot, ensure_ascii=False),
        "preview_rel": preview_rel,
        "spec_version": spec.get("spec_version", 1),
        "engine_version": ENGINE_VERSION,
        "domain": domain,
        "logical_id": logical_id or None,
        "project_id": project_id or None,
        "style_hash": style_hash or None,
        "generated_at": now(),
        "indexed_at": now(),
    }
    conn.execute(
        """INSERT INTO fx_assets(id, source, rel_path, abs_path, name, ext, modality, subtype, category,
             path_segs, size, mtime, duration, width, height, desc, tags, manual_tags, kind, palette_id,
             recipe_id, pattern_id, recipe_version, spec_hash, frame_count, fps, loop, pivot_json, events_json,
             meta_json, preview_rel, spec_version, engine_version, domain, logical_id, project_id, style_hash,
             generated_at, indexed_at)
           VALUES(:id,:source,:rel_path,:abs_path,:name,:ext,:modality,:subtype,:category,:path_segs,
             :size,:mtime,:duration,:width,:height,:desc,:tags,:manual_tags,:kind,:palette_id,
             :recipe_id,:pattern_id,:recipe_version,:spec_hash,:frame_count,:fps,:loop,:pivot_json,:events_json,
             :meta_json,:preview_rel,:spec_version,:engine_version,:domain,:logical_id,:project_id,:style_hash,
             :generated_at,:indexed_at)
           ON CONFLICT(id) DO UPDATE SET
             rel_path=excluded.rel_path, abs_path=excluded.abs_path, name=excluded.name,
             ext=excluded.ext, modality=excluded.modality, subtype=excluded.subtype,
             category=excluded.category, path_segs=excluded.path_segs, size=excluded.size,
             mtime=excluded.mtime, duration=excluded.duration, width=excluded.width,
             height=excluded.height, desc=excluded.desc, tags=excluded.tags,
             manual_tags=excluded.manual_tags, kind=excluded.kind, palette_id=excluded.palette_id,
             recipe_id=excluded.recipe_id, pattern_id=excluded.pattern_id, recipe_version=excluded.recipe_version,
             spec_hash=excluded.spec_hash, frame_count=excluded.frame_count, fps=excluded.fps,
             loop=excluded.loop, pivot_json=excluded.pivot_json, events_json=excluded.events_json,
             meta_json=excluded.meta_json, preview_rel=excluded.preview_rel,
             spec_version=excluded.spec_version, engine_version=excluded.engine_version,
             domain=excluded.domain, logical_id=excluded.logical_id, project_id=excluded.project_id,
             style_hash=excluded.style_hash, generated_at=excluded.generated_at, indexed_at=excluded.indexed_at""",
        rec,
    )
    conn.execute("DELETE FROM fx_asset_terms WHERE asset_id=?", (aid,))
    conn.executemany("INSERT OR REPLACE INTO fx_asset_terms(term, asset_id, w) VALUES(?,?,?)", _terms_from_weights(weights, aid))
    # 内容寻址 spec 缓存
    norm_json = model.canonical_json(spec)
    conn.execute(
        """INSERT INTO fx_specs(spec_hash, spec_json, normalized_json, palette_id, seed, created_at, hit_count)
           VALUES(?,?,?,?,?,?,0)
           ON CONFLICT(spec_hash) DO UPDATE SET normalized_json=excluded.normalized_json,
             palette_id=excluded.palette_id, seed=excluded.seed,
             hit_count=fx_specs.hit_count+1""",
        (info.get("spec_hash"), norm_json, norm_json, palette.get("id"), spec.get("seed", 0), now()),
    )
    conn.commit()
    return {"asset_id": aid, "rel_path": rel_path}


def sync_library(settings, conn, force: bool = False) -> dict:
    """只读同步本地素材库用户素材到统一目录；绝不修改/删除用户文件。"""
    started = time.time()
    snapshot = library_bridge.read_user_source(settings)
    if snapshot is None:
        return {
            "ok": False,
            "user_source": "unavailable",
            "configured": False,
            "message": "素材库暂无素材（索引为空或目录为空）；生成素材功能不受影响。",
            "added": 0, "updated": 0, "skipped": 0, "removed": 0,
        }
    assets = snapshot["assets"]
    existing: dict[str, tuple[int, float, str]] = {}
    for row in conn.execute("SELECT rel_path, size, mtime, id FROM fx_assets WHERE source='user'"):
        existing[row["rel_path"]] = (row["size"] or 0, row["mtime"] or 0, row["id"])
    seen: set[str] = set()
    added = updated = skipped = 0
    to_write: list[dict] = []
    term_batch: list[tuple[str, str, float]] = []
    for item in assets:
        rel_path = item.get("rel_path")
        if not rel_path:
            continue
        if rel_path in seen:
            continue
        seen.add(rel_path)
        size = int(item.get("size") or 0)
        mtime = float(item.get("mtime") or 0)
        prev = existing.get(rel_path)
        if prev and not force and prev[0] == size and abs(prev[1] - mtime) < 1e-6:
            skipped += 1
            continue
        aid = item.get("id") or ("a_" + hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:12])
        if not str(aid).startswith("a_"):
            aid = "a_" + hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:12]
        manual_raw = item.get("manual_tags") or "[]"
        if isinstance(manual_raw, str):
            try:
                manual = json.loads(manual_raw)
            except json.JSONDecodeError:
                manual = []
        else:
            manual = list(manual_raw)
        tags_raw = item.get("tags") or "[]"
        if isinstance(tags_raw, str):
            try:
                tags = json.loads(tags_raw)
            except json.JSONDecodeError:
                tags = []
        else:
            tags = list(tags_raw)
        segs_raw = item.get("path_segs") or "[]"
        if isinstance(segs_raw, str):
            try:
                segs = json.loads(segs_raw)
            except json.JSONDecodeError:
                segs = []
        else:
            segs = list(segs_raw)
        abs_path = item.get("abs_path") or ""
        if not abs_path:
            root = Path(snapshot.get("library_root", ""))
            abs_path = str(root / rel_path)
        rec = {
            "id": aid,
            "source": "user",
            "rel_path": rel_path,
            "abs_path": abs_path,
            "name": item.get("name") or Path(rel_path).stem,
            "ext": item.get("ext") or Path(rel_path).suffix.lower(),
            "modality": item.get("modality") or "image",
            "subtype": item.get("subtype"),
            "category": item.get("category") or (segs[0] if segs else "未分类"),
            "path_segs": json.dumps(segs, ensure_ascii=False),
            "size": size,
            "mtime": mtime,
            "duration": item.get("duration"),
            "width": item.get("width"),
            "height": item.get("height"),
            "desc": item.get("desc") or "",
            "tags": json.dumps(tags, ensure_ascii=False),
            "manual_tags": json.dumps(manual, ensure_ascii=False),
            "indexed_at": now(),
        }
        to_write.append(rec)
        weights: dict[str, float] = {}
        for tag in manual:
            _max_weight(weights, tag, 2.4)
        _max_weight(weights, rec["name"], 3.0)
        for seg in segs:
            _max_weight(weights, seg, 1.6)
        term_batch.extend(_terms_from_weights(weights, aid))
        if rel_path in existing:
            updated += 1
        else:
            added += 1
    for rec in to_write:
        conn.execute(
            """INSERT INTO fx_assets(id, source, rel_path, abs_path, name, ext, modality, subtype,
                 category, path_segs, size, mtime, duration, width, height, desc, tags, manual_tags, indexed_at)
               VALUES(:id,'user',:rel_path,:abs_path,:name,:ext,:modality,:subtype,:category,:path_segs,
                 :size,:mtime,:duration,:width,:height,:desc,:tags,:manual_tags,:indexed_at)
               ON CONFLICT(id) DO UPDATE SET
                 rel_path=excluded.rel_path, abs_path=excluded.abs_path, name=excluded.name,
                 ext=excluded.ext, modality=excluded.modality, subtype=excluded.subtype,
                 category=excluded.category, path_segs=excluded.path_segs, size=excluded.size,
                 mtime=excluded.mtime, duration=excluded.duration, width=excluded.width,
                 height=excluded.height, desc=excluded.desc, tags=excluded.tags,
                 manual_tags=excluded.manual_tags, indexed_at=excluded.indexed_at""",
            rec,
        )
        conn.execute("DELETE FROM fx_asset_terms WHERE asset_id=?", (rec["id"],))
    if term_batch:
        conn.executemany("INSERT OR REPLACE INTO fx_asset_terms(term, asset_id, w) VALUES(?,?,?)", term_batch)
    removed = 0
    for rel_path, (_s, _m, aid) in existing.items():
        if rel_path in seen:
            continue
        # 只移除镜像记录，绝不触碰用户磁盘文件
        row = conn.execute("SELECT source FROM fx_assets WHERE id=?", (aid,)).fetchone()
        if row and row["source"] == "user":
            conn.execute("DELETE FROM fx_assets WHERE id=?", (aid,))
            conn.execute("DELETE FROM fx_asset_terms WHERE asset_id=?", (aid,))
            removed += 1
    result = {
        "ok": True,
        "user_source": "ok",
        "mode": snapshot.get("mode"),
        "home": snapshot.get("home"),
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "removed": removed,
        "total_user_assets": len(seen),
        "seconds": round(time.time() - started, 3),
    }
    conn.execute(
        """INSERT INTO fx_sources(id, kind, root, label, last_sync_at, last_result_json)
           VALUES('src_library','library',?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET root=excluded.root, last_sync_at=excluded.last_sync_at,
             last_result_json=excluded.last_result_json""",
        (snapshot.get("home", ""), "素材库", now(), json.dumps(result, ensure_ascii=False)),
    )
    set_meta(conn, "last_sync_at", str(int(now())))
    conn.commit()
    return result


def row_to_asset(row, settings=None, include_path: bool = True) -> dict:
    def _j(val, default):
        if not val:
            return default
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return default

    item = {
        "id": row["id"],
        "source": row["source"],
        "rel_path": row["rel_path"],
        "name": row["name"],
        "ext": row["ext"],
        "modality": row["modality"],
        "subtype": row["subtype"],
        "category": row["category"],
        "path_segs": _j(row["path_segs"], []),
        "size": row["size"],
        "mtime": row["mtime"],
        "duration": row["duration"],
        "width": row["width"],
        "height": row["height"],
        "desc": row["desc"],
        "tags": _j(row["tags"], []),
        "manual_tags": _j(row["manual_tags"], []),
    }
    row_keys = set(row.keys())
    for key in ("kind", "palette_id", "recipe_id", "pattern_id", "recipe_version", "spec_hash", "frame_count", "fps", "preview_rel", "engine_version", "generated_at", "domain", "logical_id", "project_id", "style_hash"):
        if key not in row_keys:
            item[key] = None
            continue
        item[key] = row[key]
    item["domain"] = item.get("domain") or ("art" if str(item.get("kind") or "").startswith("art.") else "vfx")
    item["exported"] = False
    item["loop"] = bool(row["loop"])
    item["pivot"] = _j(row["pivot_json"], {})
    item["events"] = _j(row["events_json"], [])
    meta_snapshot = _j(row["meta_json"], {})
    if meta_snapshot:
        item["meta"] = meta_snapshot
    if include_path:
        item["abs_path"] = row["abs_path"]
        item["preview_abs"] = str(Path(row["abs_path"]).parent / Path(row["preview_rel"]).name) if row["abs_path"] and row["preview_rel"] else ""
    if settings is not None:
        base = settings.base_url
        if row["source"] == "generated":
            item["preview_url"] = f"{base}/api/v1/assets/{row['id']}/preview"
            item["url"] = f"{base}/api/v1/assets/{row['id']}/spritesheet"
        else:
            item["preview_url"] = f"{base}/api/v1/assets/{row['id']}/file"
            item["url"] = f"{base}/api/v1/assets/{row['id']}/file"
    return item


def get_asset(conn, asset_id: str, settings=None) -> dict | None:
    row = conn.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
    if not row:
        return None
    return row_to_asset(row, settings)


def _explain(asset: dict, scored_terms: list[tuple[str, float]]) -> str:
    name_tokens = set(library_bridge.tokenize(asset.get("name", "")))
    tag_tokens = set(library_bridge.tokenize(" ".join(asset.get("tags", []) + asset.get("manual_tags", []))))
    desc_tokens = set(library_bridge.tokenize(asset.get("desc", "")))
    path_tokens = set(library_bridge.tokenize(" ".join(asset.get("path_segs", []))))
    parts: list[str] = []
    for term, _score in sorted(scored_terms, key=lambda kv: kv[1], reverse=True):
        if len(term) < 2:
            continue
        if term in name_tokens:
            parts.append(f"{term}(名称)")
        elif term in tag_tokens:
            parts.append(f"{term}(标签)")
        elif term in desc_tokens:
            parts.append(f"{term}(描述)")
        elif term in path_tokens:
            parts.append(f"{term}(路径)")
        if len(parts) >= 4:
            break
    return "命中 " + " · ".join(parts) if parts else ""


def search_assets(
    settings,
    conn,
    query: str = "",
    *,
    kind: str | None = None,
    palette: str | None = None,
    source: str | None = None,
    modality: str | None = None,
    pattern: str | None = None,
    domain: str | None = None,
    logical_id: str | None = None,
    project_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    query = (query or "").strip()
    limit = max(1, min(int(limit or 20), 100))
    if not query:
        return browse_assets(settings, conn, kind=kind, palette=palette, source=source, modality=modality, pattern=pattern, domain=domain, logical_id=logical_id, project_id=project_id, limit=limit, offset=offset)
    qterms = library_bridge.expand_fx_terms(query, enabled=True)
    if not qterms:
        return {"query": query, "total": 0, "results": [], "terms": [], "approximate": False}
    total_assets = conn.execute("SELECT COUNT(*) AS n FROM fx_assets").fetchone()["n"] or 1
    term_list = list(qterms.keys())
    postings: list = []
    for i in range(0, len(term_list), 400):
        chunk = term_list[i : i + 400]
        sql = f"SELECT term, asset_id, w FROM fx_asset_terms WHERE term IN ({','.join('?' * len(chunk))})"
        postings.extend(conn.execute(sql, chunk).fetchall())
    df: dict[str, int] = {}
    scores: dict[str, float] = {}
    hits: dict[str, list[tuple[str, float]]] = {}
    for row in postings:
        term = row["term"]
        df[term] = df.get(term, 0) + 1
        contrib = row["w"] * qterms[term]
        scores[row["asset_id"]] = scores.get(row["asset_id"], 0.0) + contrib
        hits.setdefault(row["asset_id"], []).append((term, contrib))
    idf = {t: __import__("math").log(1 + total_assets / (1 + n)) for t, n in df.items()}
    for aid, terms_list in hits.items():
        scores[aid] = sum(c * idf.get(t, 1.0) for t, c in terms_list)
    if not scores:
        return {"query": query, "total": 0, "results": [], "terms": [], "approximate": False}
    strong_terms = {t for t in qterms if len(t) > 1}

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
    approximate = False
    if not ranked:
        ranked = collect(require_strong=False)[:30]
        approximate = True
    if ranked and (kind or palette or source or modality or pattern or domain or logical_id or project_id):
        ranked = ranked[:3000]
        filtered = []
        for aid, sc in ranked:
            row = conn.execute(
                "SELECT kind, palette_id, source, modality, pattern_id, domain, logical_id, project_id FROM fx_assets WHERE id=?", (aid,)
            ).fetchone()
            if not row:
                continue
            if kind and row["kind"] != kind:
                continue
            if palette and row["palette_id"] != palette:
                continue
            if source and row["source"] != source:
                continue
            if modality and row["modality"] != modality:
                continue
            if pattern and row["pattern_id"] != pattern:
                continue
            row_domain = row["domain"] or ("art" if str(row["kind"] or "").startswith("art.") else "vfx")
            if domain and domain != "all" and row_domain != domain:
                continue
            if logical_id and row["logical_id"] != logical_id:
                continue
            if project_id and row["project_id"] != project_id:
                continue
            filtered.append((aid, sc))
        ranked = filtered
    page = ranked[offset : offset + limit]
    results = []
    for aid, score in page:
        row = conn.execute("SELECT * FROM fx_assets WHERE id=?", (aid,)).fetchone()
        if not row:
            continue
        item = row_to_asset(row, settings)
        item["score"] = round(score, 3)
        item["why"] = _explain(item, hits.get(aid, []))
        results.append(item)
    return {
        "query": query,
        "total": len(ranked),
        "results": results,
        "terms": sorted(qterms.keys())[:40],
        "approximate": approximate,
    }


def browse_assets(
    settings,
    conn,
    *,
    kind: str | None = None,
    palette: str | None = None,
    source: str | None = None,
    modality: str | None = None,
    pattern: str | None = None,
    domain: str | None = None,
    logical_id: str | None = None,
    project_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["1=1"]
    params: list[Any] = []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if palette:
        where.append("palette_id = ?")
        params.append(palette)
    if source:
        where.append("source = ?")
        params.append(source)
    if modality:
        where.append("modality = ?")
        params.append(modality)
    if pattern:
        where.append("pattern_id = ?")
        params.append(pattern)
    if domain and domain != "all":
        if domain == "art":
            where.append("(domain = 'art' OR kind LIKE 'art.%')")
        else:
            where.append("(domain IS NULL OR domain = '' OR domain = 'vfx') AND (kind IS NULL OR kind NOT LIKE 'art.%')")
    if logical_id:
        where.append("logical_id = ?")
        params.append(logical_id)
    if project_id:
        where.append("project_id = ?")
        params.append(project_id)
    clause = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) AS n FROM fx_assets WHERE {clause}", params).fetchone()["n"]
    rows = conn.execute(
        f"SELECT * FROM fx_assets WHERE {clause} ORDER BY indexed_at DESC, id ASC LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    results = []
    for r in rows:
        item = row_to_asset(r, settings)
        item["why"] = ""
        item["score"] = 0
        results.append(item)
    return {"query": "", "total": total, "results": results, "terms": [], "approximate": False}


def library_stats(conn, settings=None) -> dict:
    def _group(col: str, extra_where: str = "") -> dict[str, int]:
        rows = conn.execute(
            f"SELECT {col} AS k, COUNT(*) AS n FROM fx_assets {extra_where} GROUP BY {col}"
        ).fetchall()
        return {(r["k"] or "-"): r["n"] for r in rows}

    total = conn.execute("SELECT COUNT(*) AS n FROM fx_assets").fetchone()["n"]
    size = conn.execute("SELECT COALESCE(SUM(size),0) AS s FROM fx_assets").fetchone()["s"]
    sources = []
    for row in conn.execute("SELECT * FROM fx_sources ORDER BY id"):
        try:
            last = json.loads(row["last_result_json"] or "{}")
        except json.JSONDecodeError:
            last = {}
        sources.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "root": row["root"],
                "label": row["label"],
                "last_sync_at": row["last_sync_at"],
                "last_result": last,
            }
        )
    top_palettes = conn.execute(
        "SELECT palette_id AS k, COUNT(*) AS n FROM fx_assets WHERE palette_id IS NOT NULL GROUP BY palette_id ORDER BY n DESC LIMIT 10"
    ).fetchall()
    top_recipes = conn.execute(
        "SELECT recipe_id AS k, COUNT(*) AS n FROM fx_assets WHERE recipe_id IS NOT NULL AND recipe_id!='' GROUP BY recipe_id ORDER BY n DESC LIMIT 10"
    ).fetchall()
    return {
        "total": total,
        "bytes": size,
        "by_source": _group("source"),
        "by_modality": _group("modality"),
        "by_kind": _group("kind", "WHERE kind IS NOT NULL"),
        "by_palette": _group("palette_id", "WHERE palette_id IS NOT NULL"),
        "by_pattern": _group("pattern_id", "WHERE pattern_id IS NOT NULL AND pattern_id != ''"),
        "top_palettes": [{"id": r["k"], "count": r["n"]} for r in top_palettes],
        "top_recipes": [{"id": r["k"], "count": r["n"]} for r in top_recipes],
        "sources": sources,
        "last_sync_at": get_meta(conn, "last_sync_at"),
        "library": library_bridge.library_state(settings),
    }
