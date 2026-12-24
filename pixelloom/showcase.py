"""只读资产橱窗数据：从 showcase_data 清单与扩展资产目录构建展示用目录。

仅暴露展示所需字段与相对 URL，不返回本地绝对路径。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import asset_catalog

_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")

_DOMAIN_LABELS = {"vfx": "特效", "art": "美术"}
_OVERLAY_TARGET_LABELS = {
    "ui": "UI 挂载",
    "text": "文字挂载",
    "sprite": "角色挂载",
    "screen": "屏幕后处理",
    "environment": "环境挂载",
}
_TYPE_DOMAIN = {"vfx": "vfx", "overlay": "vfx", "art": "art"}
_PREVIEW_FRAMES_V2 = 6
_KIND_LABELS = {
    "explosion": "爆炸",
    "hit": "命中",
    "laser": "激光",
    "lightning": "雷电",
    "trail": "拖尾",
    "glow": "光晕",
    "ambient": "环境",
    "projectile": "弹道",
    "ui": "界面",
    "art.icon": "图标",
    "art.prop": "道具",
    "art.tileset": "地砖",
    "art.ui_panel": "UI 面板",
    "art.ui_button": "UI 按钮",
    "art.ui_bar": "UI 条",
    "art.ui_cursor": "UI 光标",
}
_KIND_GROUPS = {
    "explosion": ("explosion", "爆炸"),
    "hit": ("hit", "命中"),
    "laser": ("laser", "激光"),
    "lightning": ("lightning", "雷电"),
    "trail": ("trail", "拖尾"),
    "glow": ("glow", "光晕"),
    "ambient": ("ambient", "环境"),
    "projectile": ("projectile", "弹道"),
    "ui": ("ui", "界面"),
    "art.icon": ("icon", "图标"),
    "art.prop": ("prop", "道具"),
    "art.tileset": ("tileset", "地砖"),
    "art.ui_panel": ("ui_art", "UI 组件"),
    "art.ui_button": ("ui_art", "UI 组件"),
    "art.ui_bar": ("ui_art", "UI 组件"),
    "art.ui_cursor": ("ui_art", "UI 组件"),
}


def _palette_labels(settings) -> dict[str, str]:
    labels: dict[str, str] = {}
    try:
        from .palettes import load_palettes_for

        for pid, pal in load_palettes_for(settings).items():
            if isinstance(pal, dict) and pal.get("name"):
                labels[str(pid)] = str(pal["name"])
    except Exception:  # noqa: BLE001
        pass
    return labels


def _asset_summary(raw: dict, labels: dict[str, str]) -> dict:
    aid = str(raw.get("id") or "")
    domain = str(raw.get("domain") or "")
    kind = str(raw.get("kind") or "")
    group_id, group_label = _KIND_GROUPS.get(kind, (str(raw.get("category") or kind), raw.get("category_label") or _KIND_LABELS.get(kind, kind)))
    pack_id = str(raw.get("pack_id") or "")
    palette = str(raw.get("palette") or "")
    return {
        "id": aid,
        "name": str(raw.get("name") or aid),
        "domain": domain,
        "domain_label": _DOMAIN_LABELS.get(domain, domain),
        "kind": kind,
        "kind_label": _KIND_LABELS.get(kind, kind),
        "group": group_id,
        "group_label": group_label,
        "category": str(raw.get("taxonomy") or raw.get("category") or ""),
        "group_category": str(raw.get("category") or group_id),
        "description": str(raw.get("description") or ""),
        "hero": bool(raw.get("hero")),
        "standard": bool(raw.get("standard")),
        "palette": palette,
        "palette_label": labels.get(palette, palette),
        "frames": int(raw.get("frames") or 0),
        "fps": int(raw.get("fps") or 24),
        "loop": bool(raw.get("loop")),
        "reskin_supported": bool(raw.get("reskin_supported")),
        "has_audio": bool(raw.get("has_audio")),
        "tags": [str(t) for t in (raw.get("tags") or [])],
        "use_cases": [str(u) for u in (raw.get("use_cases") or [])],
        "genre": [str(g) for g in (raw.get("genre") or [])],
        "phase": [str(ph) for ph in (raw.get("phase") or [])],
        "pack_id": pack_id,
        "pack_name": str(raw.get("pack_name") or ""),
        "license": "MIT",
        "preview_url": f"/api/v1/showcase/previews/{aid}",
        "preview_frames": int(raw.get("preview_frames") or 4),
        "preview_style": str(raw.get("preview_style") or "strip"),
    }


def _v2_ready() -> bool:
    try:
        from .expansion import catalog as exp_catalog

        return exp_catalog.catalog_ready()
    except Exception:  # noqa: BLE001
        return False


def _v2_summary(meta: dict, pack: dict | None, labels: dict[str, str]) -> dict:
    from .expansion import taxonomy

    aid = str(meta.get("id") or "")
    typ = str(meta.get("type") or "vfx")
    domain = _TYPE_DOMAIN.get(typ, "vfx")
    family = str(meta.get("effect_family") or meta.get("kind") or "")
    fam_info = taxonomy.FAMILIES.get(family) or {}
    fam_zh = str(fam_info.get("zh") or family)
    if typ == "overlay":
        target = str(meta.get("target") or "ui")
        group = f"ov_{target}"
        group_label = _OVERLAY_TARGET_LABELS.get(target, target)
    else:
        group = family
        group_label = fam_zh
    kind = str(meta.get("kind") or family)
    kind_label = _KIND_LABELS.get(kind, fam_zh)
    palette = str(meta.get("palette") or meta.get("element") or "")
    palette_label = labels.get(palette) or palette
    dims = meta.get("dimensions") or {}
    frame_dim = dims.get("frame") if isinstance(dims, dict) else {}
    frame_dim = frame_dim if isinstance(frame_dim, dict) else {}
    genres = [str(g) for g in (meta.get("genres") or [])]
    genre_zh = [str(taxonomy.GENRES.get(g) or g) for g in genres]
    element = str(meta.get("element") or "")
    element_zh = str((taxonomy.ELEMENTS.get(element) or {}).get("zh") or element) if isinstance(taxonomy.ELEMENTS, dict) else element
    style = str(meta.get("style") or "")
    pack_id = str((pack or {}).get("id") or "")
    pack_name = str((pack or {}).get("name") or "")
    description = str(meta.get("description") or f"{fam_zh} · {element_zh or palette_label} · {style} · 适配 {('、'.join(genre_zh[:4])) or '通用游戏类型'}")
    tags: list[str] = []
    for raw in [*(meta.get("tags") or []), style, *genres[:3], element]:
        t = str(raw)
        if t and t not in tags:
            tags.append(t)
    frames = int(meta.get("frames") or 0)
    return {
        "id": aid,
        "name": str(meta.get("title") or aid),
        "domain": domain,
        "domain_label": _DOMAIN_LABELS.get(domain, domain),
        "kind": kind,
        "kind_label": kind_label,
        "group": group,
        "group_label": group_label,
        "category": family,
        "group_category": group,
        "description": description,
        "hero": bool(meta.get("hero")),
        "standard": not bool(meta.get("hero")),
        "palette": palette,
        "palette_label": palette_label,
        "frames": frames,
        "fps": int(meta.get("fps") or 24),
        "loop": True,
        "reskin_supported": False,
        "has_audio": bool(meta.get("audio")),
        "tags": tags,
        "use_cases": genre_zh[:3],
        "genre": genres,
        "phase": [],
        "pack_id": pack_id,
        "pack_name": pack_name,
        "license": "MIT",
        "preview_url": f"/api/v1/showcase/previews/{aid}",
        "preview_frames": _PREVIEW_FRAMES_V2,
        "preview_style": "strip",
        "type": typ,
        "effect_family": family,
        "element": element,
        "style": style,
        "target": meta.get("target"),
        "attach_mode": meta.get("attach_mode"),
        "width": int(frame_dim.get("width") or frame_dim.get("w") or 64),
        "height": int(frame_dim.get("height") or frame_dim.get("h") or 64),
    }


def _v2_packs_payload(packs_raw: list[dict], assets_by_id: dict[str, dict]) -> list[dict]:
    out: list[dict] = []
    for p in packs_raw:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "")
        asset_ids = [str(x) for x in (p.get("assets") or p.get("asset_ids") or [])]
        previews = [f"/api/v1/showcase/previews/{aid}" for aid in asset_ids if aid in assets_by_id][:4]
        typ = str(p.get("type") or "")
        fams = p.get("families") or ([p.get("family")] if p.get("family") else [])
        summary = f"{'特效' if typ == 'vfx' else ('挂载' if typ == 'overlay' else '美术')} · {len(fams)} 族 · {int(p.get('asset_count') or len(asset_ids))} 套"
        out.append({
            "id": pid,
            "name": str(p.get("name") or pid),
            "summary": summary,
            "asset_count": int(p.get("asset_count") or len(asset_ids)),
            "hero_count": int(p.get("hero_count") or 0),
            "cover_url": previews[0] if previews else "",
            "preview_urls": previews,
            "asset_ids": asset_ids,
            "type": typ,
            "family": str(p.get("family") or ""),
            "bytes": int(p.get("bytes") or 0),
        })
    return out


def _v2_showcase_payload(settings) -> dict:
    from .expansion import catalog as exp_catalog

    metas, order = exp_catalog.load_catalog()
    labels = _palette_labels(settings)
    packs_raw: list[dict] = []
    try:
        packs_path = exp_catalog.FACTORY_V2_DIR / "packs" / "packs.json"
        raw = json.loads(packs_path.read_text(encoding="utf-8"))
        packs_raw = raw.get("packs") if isinstance(raw, dict) else raw
        if not isinstance(packs_raw, list):
            packs_raw = []
    except (OSError, json.JSONDecodeError):
        packs_raw = []
    asset_pack: dict[str, str] = {}
    for p in packs_raw:
        if isinstance(p, dict):
            for aid in p.get("assets") or p.get("asset_ids") or []:
                asset_pack[str(aid)] = str(p.get("id") or "")
    pack_by_id = {str(p.get("id") or ""): p for p in packs_raw if isinstance(p, dict)}
    assets: list[dict] = []
    for aid in order:
        meta = metas[aid]
        pack = pack_by_id.get(asset_pack.get(aid, "")) or None
        assets.append(_v2_summary(meta, pack, labels))
    by_id = {a["id"]: a for a in assets}
    packs = _v2_packs_payload(packs_raw, by_id)
    packs_by_id = {p["id"]: p for p in packs}

    domain_counts: dict[str, int] = {}
    group_counts: dict[str, int] = {}
    group_labels: dict[str, str] = {}
    group_order: list[str] = []
    palette_counts: dict[str, int] = {}
    for a in assets:
        domain_counts[a["domain"]] = domain_counts.get(a["domain"], 0) + 1
        g = a["group"]
        if g not in group_counts:
            group_order.append(g)
            group_labels[g] = a["group_label"]
        group_counts[g] = group_counts.get(g, 0) + 1
        palette_counts[a["palette"]] = palette_counts.get(a["palette"], 0) + 1
    categories = [{"id": gid, "label": group_labels.get(gid, gid), "count": group_counts[gid]} for gid in group_order if group_counts.get(gid)]
    styles = [
        {"id": pid, "label": labels.get(pid, pid), "count": count}
        for pid, count in sorted(palette_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    stats = {
        "assets": len(assets),
        "packs": len(packs),
        "hero": sum(1 for a in assets if a["hero"]),
        "vfx": domain_counts.get("vfx", 0),
        "art": domain_counts.get("art", 0),
    }
    return {
        "ok": True,
        "stats": stats,
        "domains": [
            {"id": "all", "label": "全部领域", "count": len(assets)},
            {"id": "vfx", "label": "特效", "count": stats["vfx"]},
            {"id": "art", "label": "美术", "count": stats["art"]},
        ],
        "categories": categories,
        "styles": styles,
        "assets": assets,
        "packs": packs,
        "packs_by_id": packs_by_id,
    }


def showcase_payload(settings) -> dict:
    if _v2_ready():
        try:
            return _v2_showcase_payload(settings)
        except Exception:  # noqa: BLE001
            pass
    raw_packs = asset_catalog.packs()
    labels = _palette_labels(settings)
    raw_assets = asset_catalog.all_assets()
    assets = [_asset_summary(a, labels) for a in raw_assets]
    by_id = {a["id"]: a for a in assets}

    packs: list[dict] = []
    for p in raw_packs:
        pid = str(p.get("id") or "")
        asset_ids = [str(x) for x in (p.get("asset_ids") or p.get("assets") or [])]
        pack_previews = [
            f"/api/v1/showcase/previews/{by_id[aid]['id']}"
            for aid in asset_ids
            if aid in by_id
        ][:4]
        packs.append({
            "id": pid,
            "name": str(p.get("name") or pid),
            "summary": str(p.get("summary") or ""),
            "asset_count": int(p.get("asset_count") or len(asset_ids)),
            "hero_count": sum(1 for aid in asset_ids if by_id.get(aid, {}).get("hero")),
            "cover_url": pack_previews[0] if pack_previews else "",
            "preview_urls": pack_previews,
            "asset_ids": asset_ids,
        })
    packs_by_id = {p["id"]: p for p in packs}

    domain_counts: dict[str, int] = {}
    group_counts: dict[str, int] = {}
    palette_counts: dict[str, int] = {}
    for a in assets:
        domain_counts[a["domain"]] = domain_counts.get(a["domain"], 0) + 1
        group_counts[a["group"]] = group_counts.get(a["group"], 0) + 1
        palette_counts[a["palette"]] = palette_counts.get(a["palette"], 0) + 1

    ordered_groups = []
    seen = set()
    for _kind, (gid, label) in _KIND_GROUPS.items():
        if gid in seen:
            continue
        if group_counts.get(gid):
            ordered_groups.append((gid, label))
            seen.add(gid)
    for gid in group_counts:
        if gid not in seen:
            ordered_groups.append((gid, gid))
    categories = [{"id": gid, "label": label, "count": group_counts[gid]} for gid, label in ordered_groups]
    styles = [
        {"id": pid, "label": labels.get(pid, pid), "count": count}
        for pid, count in sorted(palette_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    stats = {
        "assets": len(assets),
        "packs": len(packs),
        "hero": sum(1 for a in assets if a["hero"]),
        "vfx": domain_counts.get("vfx", 0),
        "art": domain_counts.get("art", 0),
    }
    return {
        "ok": True,
        "stats": stats,
        "domains": [
            {"id": "all", "label": "全部领域", "count": len(assets)},
            {"id": "vfx", "label": "特效", "count": stats["vfx"]},
            {"id": "art", "label": "美术", "count": stats["art"]},
        ],
        "categories": categories,
        "styles": styles,
        "assets": assets,
        "packs": packs,
        "packs_by_id": packs_by_id,
    }


def _player_from_metadata(meta_path: Path, summary: dict) -> dict:
    player: dict = {
        "frames": [],
        "fps": summary["fps"],
        "events": [],
        "act": {},
        "pivot": {},
        "anchors": {},
        "size": {},
        "sheet_url": f"/api/v1/showcase/assets/{summary['id']}/spritesheet",
        "preview_url": summary["preview_url"],
        "preview_frames": summary["preview_frames"],
        "preview_style": summary["preview_style"],
    }
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        meta = None
    if isinstance(meta, dict):
        loom_meta = ((meta.get("meta") or {}).get("pixelloom") or {}) if isinstance(meta.get("meta"), dict) else {}
        frames = []
        for fr in meta.get("frames") or []:
            if not isinstance(fr, dict) or not isinstance(fr.get("frame"), dict):
                continue
            f = fr["frame"]
            frames.append({
                "x": int(f.get("x", 0)),
                "y": int(f.get("y", 0)),
                "w": int(f.get("w", 0)),
                "h": int(f.get("h", 0)),
                "duration": int(fr.get("duration") or 0),
            })
        player["frames"] = frames
        player["fps"] = int(loom_meta.get("fps") or summary["fps"])
        player["events"] = loom_meta.get("events") or []
        player["act"] = loom_meta.get("act") or {}
        player["pivot"] = loom_meta.get("pivot") or {}
        player["anchors"] = loom_meta.get("anchors") or {}
        player["size"] = loom_meta.get("frame_size") or loom_meta.get("canvas") or {}
    return player


def _v2_asset_detail(settings, asset_id: str) -> dict | None:
    from .expansion import catalog as exp_catalog

    meta = exp_catalog.get_asset(asset_id)
    if meta is None:
        return None
    labels = _palette_labels(settings)
    pack_raw = None
    try:
        packs_path = exp_catalog.FACTORY_V2_DIR / "packs" / "packs.json"
        raw = json.loads(packs_path.read_text(encoding="utf-8"))
        packs_raw = raw.get("packs") if isinstance(raw, dict) else raw
        for p in packs_raw or []:
            if isinstance(p, dict) and asset_id in (p.get("assets") or p.get("asset_ids") or []):
                pack_raw = p
                break
    except (OSError, json.JSONDecodeError):
        pack_raw = None
    summary = _v2_summary(meta, pack_raw, labels)
    pack = pack_raw or {}
    summary["pack"] = {
        "id": summary["pack_id"],
        "name": summary["pack_name"],
        "summary": str(pack.get("families") or ""),
        "asset_count": int(pack.get("asset_count") or 0),
        "hero_count": int(pack.get("hero_count") or 0),
    }
    tool = "render_art" if meta.get("type") == "art" else "render_effect"
    summary["mcp_example"] = {"tool": tool, "arguments": {"asset_id": asset_id}}
    player = {
        "frames": [],
        "fps": summary["fps"],
        "events": [],
        "act": {},
        "pivot": {},
        "anchors": {},
        "size": {"width": summary["width"], "height": summary["height"]},
        "sheet_url": None,
        "preview_url": summary["preview_url"],
        "preview_frames": summary["preview_frames"],
        "preview_style": summary["preview_style"],
    }
    return {"ok": True, "asset": summary, "player": player}


def asset_detail(settings, asset_id: str) -> dict | None:
    if not _ID_RE.match(str(asset_id or "")):
        return None
    if _v2_ready():
        try:
            res_v2 = _v2_asset_detail(settings, asset_id)
            if res_v2 is not None:
                return res_v2
        except Exception:  # noqa: BLE001
            pass
    raw = asset_catalog.get_asset(asset_id)
    if not raw:
        return None
    labels = _palette_labels(settings)
    summary = _asset_summary(raw, labels)
    pack = asset_catalog.packs_by_id().get(summary["pack_id"]) or {}
    summary["pack"] = {
        "id": summary["pack_id"],
        "name": summary["pack_name"],
        "summary": str(pack.get("summary") or ""),
        "asset_count": int(pack.get("asset_count") or 0),
    }
    summary["mcp_example"] = {
        "tool": "render_art" if summary.get("domain") == "art" else "render_effect",
        "arguments": {"recipe_id": summary["id"], "export": {"scale": 2}},
    }
    meta_path = asset_catalog.sample_metadata_path(asset_id)
    player = _player_from_metadata(meta_path, summary) if meta_path else {
        "frames": [], "fps": summary["fps"], "events": [], "act": {}, "pivot": {},
        "anchors": {}, "size": {}, "sheet_url": None,
        "preview_url": summary["preview_url"], "preview_frames": summary["preview_frames"],
        "preview_style": summary["preview_style"],
    }
    return {"ok": True, "asset": summary, "player": player}


def preview_path(asset_id: str) -> Path | None:
    if not _ID_RE.match(str(asset_id or "")):
        return None
    if _v2_ready():
        try:
            from .expansion import catalog as exp_catalog

            if exp_catalog.get_asset(asset_id) is not None:
                return exp_catalog.preview_file(asset_id)
        except Exception:  # noqa: BLE001
            pass
    if not asset_catalog.get_asset(asset_id):
        return None
    return asset_catalog.preview_file(asset_id)


def spritesheet_path(asset_id: str) -> Path | None:
    if not _ID_RE.match(str(asset_id or "")):
        return None
    if _v2_ready():
        try:
            from .expansion import catalog as exp_catalog

            if exp_catalog.get_asset(asset_id) is not None:
                d = exp_catalog.asset_dir(asset_id)
                return (d / "spritesheet.png") if d is not None and (d / "spritesheet.png").is_file() else None
        except Exception:  # noqa: BLE001
            pass
    if not asset_catalog.is_sample_asset(asset_id):
        return None
    return asset_catalog.sample_spritesheet_path(asset_id)
