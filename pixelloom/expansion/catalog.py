"""试点资产目录：加载 manifest/asset.json，提供检索、详情、推荐、兼容关系。"""
from __future__ import annotations

import base64
import difflib
import json
import math
import re
from pathlib import Path
from typing import Any

from .taxonomy import ATTACH_MODES, FAMILIES, GENRES, SCENARIOS, TARGETS

FACTORY_V2_DIR = Path(__file__).resolve().parent.parent / "factory_v2"
ASSETS_DIR = FACTORY_V2_DIR / "assets"
PREVIEWS_DIR = FACTORY_V2_DIR / "previews"
MANIFEST_PATH = FACTORY_V2_DIR / "manifest.json"
PACKS_PATH = FACTORY_V2_DIR / "packs" / "packs.json"

_CACHE: dict[str, Any] = {"mtime": 0.0, "assets": {}, "order": []}
_PACK_CACHE: dict[str, Any] = {"mtime": -1.0, "by_asset": {}, "names": {}}


def catalog_ready() -> bool:
    return MANIFEST_PATH.is_file()


def load_catalog(force: bool = False) -> tuple[dict[str, dict], list[str]]:
    """返回 ({id: meta}, [id 顺序])。"""
    if not catalog_ready():
        return {}, []
    mtime = MANIFEST_PATH.stat().st_mtime
    if not force and _CACHE["assets"] and _CACHE["mtime"] == mtime:
        return _CACHE["assets"], _CACHE["order"]
    manifest_ids: list[str] = []
    try:
        raw_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        if isinstance(raw_manifest, dict):
            manifest_ids = [str(x) for x in (raw_manifest.get("asset_ids") or [])]
    except (OSError, json.JSONDecodeError):
        manifest_ids = []
    assets: dict[str, dict] = {}
    order: list[str] = []
    for ap in sorted(ASSETS_DIR.glob("*/asset.json")):
        try:
            meta = json.loads(ap.read_text(encoding="utf-8"))
            aid = meta.get("id") or ap.parent.name
            assets[aid] = meta
            order.append(aid)
        except (OSError, json.JSONDecodeError):
            continue
    # 仅解压了预览索引时仍可从 manifest 列出条目
    if not assets:
        for aid in manifest_ids:
            ap = PREVIEWS_DIR / aid / "asset.json"
            if ap.is_file():
                try:
                    meta = json.loads(ap.read_text(encoding="utf-8"))
                    assets[aid] = meta
                    order.append(aid)
                except (OSError, json.JSONDecodeError):
                    continue
    _CACHE.update({"mtime": mtime, "assets": assets, "order": order})
    return assets, order


def preview_file(asset_id: str) -> Path | None:
    """资产预览图：优先完整资产目录，其次 public 预览索引目录。"""
    aid = str(asset_id or "")
    if not aid or "/" in aid or "\\" in aid or ".." in aid:
        return None
    for base in (ASSETS_DIR, PREVIEWS_DIR):
        p = base / aid / "preview.png"
        if p.is_file():
            return p
    return None


def get_asset(asset_id: str) -> dict | None:
    assets, _ = load_catalog()
    return assets.get(str(asset_id or ""))


def load_pack_index() -> tuple[dict[str, str], dict[str, str]]:
    """返回 ({asset_id: pack_id}, {pack_id: pack_name})；读取并缓存 factory_v2/packs/packs.json。"""
    try:
        mtime = PACKS_PATH.stat().st_mtime
        if _PACK_CACHE["by_asset"] and _PACK_CACHE["mtime"] == mtime:
            return _PACK_CACHE["by_asset"], _PACK_CACHE["names"]
        raw = json.loads(PACKS_PATH.read_text(encoding="utf-8"))
        plist = raw.get("packs") if isinstance(raw, dict) else raw
        by_asset: dict[str, str] = {}
        names: dict[str, str] = {}
        for p in plist or []:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "")
            if not pid:
                continue
            names[pid] = str(p.get("name") or pid)
            for aid in p.get("assets") or p.get("asset_ids") or []:
                by_asset[str(aid)] = pid
        _PACK_CACHE.update({"mtime": mtime, "by_asset": by_asset, "names": names})
        return by_asset, names
    except (OSError, json.JSONDecodeError):
        return {}, {}


def pack_fields(asset_id: str) -> dict:
    """检索结果的套件归属：有套件给 pack_id/pack_name；无套件显式 null 并说明原因。"""
    by_asset, names = load_pack_index()
    pid = by_asset.get(str(asset_id or ""))
    if pid:
        return {"pack_id": pid, "pack_name": names.get(pid) or pid}
    return {
        "pack_id": None,
        "pack_name": None,
        "pack_reason": "not_in_pack",
        "pack_note": "该资产未归属任何主题套件",
    }


def asset_dir(asset_id: str) -> Path | None:
    aid = str(asset_id or "")
    if not aid or "/" in aid or "\\" in aid or ".." in aid:
        return None
    d = ASSETS_DIR / aid
    return d if d.is_dir() else None


def asset_ids() -> list[str]:
    _, order = load_catalog()
    return order


def suggest_ids(asset_id: str, limit: int = 5) -> list[str]:
    assets, _ = load_catalog()
    ids = list(assets)
    out = difflib.get_close_matches(str(asset_id or ""), ids, n=limit, cutoff=0.35)
    if len(out) < limit:
        q = str(asset_id or "").lower()
        for aid in ids:
            if aid not in out and (q and (q in aid or any(t in aid for t in re.split(r"[^a-z0-9]+", q) if len(t) >= 3))):
                out.append(aid)
            if len(out) >= limit:
                break
    return out[:limit]


def _haystack(meta: dict) -> str:
    fields = [
        meta.get("id"),
        meta.get("name"),
        meta.get("title"),
        meta.get("description"),
        meta.get("type"),
        meta.get("kind"),
        meta.get("effect_family"),
        meta.get("element"),
        meta.get("style"),
        meta.get("target"),
        meta.get("attach_mode"),
        meta.get("palette"),
        " ".join(meta.get("genres") or []),
        " ".join(GENRES.get(g, "") for g in (meta.get("genres") or [])),
        " ".join(meta.get("tags") or []),
        " ".join(meta.get("compatible_slots") or []),
        FAMILIES.get(meta.get("effect_family"), {}).get("zh", ""),
    ]
    return " ".join(str(x) for x in fields if x).lower()


def semantic_summary(meta: dict) -> dict:
    """search_assets 返回的语义字段。"""
    aid = meta["id"]
    return {
        "id": aid,
        "name": meta.get("title") or meta["id"],
        "title": meta.get("title") or meta["id"],
        "source": "expansion",
        "domain": meta.get("domain", "vfx"),
        "modality": "art" if meta.get("type") == "art" else "fx",
        "type": meta["type"],
        "kind": meta.get("kind"),
        "genres": meta.get("genres", []),
        "effect_family": meta.get("effect_family"),
        "element": meta.get("element"),
        "style": meta.get("style"),
        "palette": meta.get("palette"),
        "dimensions": meta.get("dimensions"),
        "frames": meta.get("frames"),
        "fps": meta.get("fps"),
        "anchor": meta.get("anchor"),
        "blend_mode": meta.get("blend_mode"),
        "target": meta.get("target"),
        "attach_mode": meta.get("attach_mode"),
        "params": meta.get("params"),
        "compatible_slots": meta.get("compatible_slots", []),
        "compatible_assets": meta.get("compatible_assets", []),
        "tags": meta.get("tags", []),
        "hero": bool(meta.get("hero")),
        "license": meta.get("license", "system"),
        **pack_fields(aid),
        "preview_url": f"/api/v1/expansion/assets/{meta['id']}/preview",
        "spritesheet_url": f"/api/v1/expansion/assets/{meta['id']}/spritesheet",
        "pattern_id": None,
        "logical_id": None,
        "project_id": None,
        "exported": False,
    }


# 中文口语/连写词 → 目录关键字（解决「蓝色发光」这类连写 token 无法整词命中的问题）
QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "蓝色": ("ice", "blue", "frost"),
    "蓝条": ("bar", "fill", "ice"),
    "蓝": ("ice", "blue", "frost"),
    "发光": ("glow",),
    "描边": ("border", "outline"),
    "边框": ("border",),
    "火花": ("spark",),
    "点击": ("click",),
    "按钮": ("button",),
    "抖动": ("shake",),
    "打字机": ("typewriter",),
    "伤害": ("damage", "pop"),
    "护盾": ("shield",),
    "附魔": ("enchant",),
    "光环": ("aura",),
    "拖尾": ("trail",),
    "血条": ("bar", "fill"),
    "冷却": ("cooldown",),
    "扫光": ("sweep",),
    "提示": ("toast",),
    "稀有度": ("rarity",),
    "像素": ("pixel",),
    "调色板": ("palette",),
    "扫描线": ("scanline",),
    "溶解": ("dissolve",),
    "受击": ("hit", "flash"),
    "闪白": ("flash",),
    "暗角": ("vignette",),
    "爆炸": ("explosion",),
    "烟雾": ("smoke",),
    "冲击波": ("shockwave",),
    "火焰": ("fire",),
    "寒冰": ("ice",),
    "雷电": ("lightning",),
    "闪电": ("lightning",),
    "圣光": ("holy",),
    "奥术": ("arcane",),
    "虚空": ("void",),
    "毒素": ("poison",),
    "疾风": ("wind",),
    "蓄力": ("charge", "telegraph"),
    "命中": ("impact",),
    "治疗": ("heal",),
    "激光": ("laser",),
    "弹道": ("projectile",),
    "环境": ("environment",),
    "悬停": ("hover",),
    "按下": ("press",),
    "外发光": ("glow",),
    "文字": ("text",),
    "角色": ("sprite",),
    "屏幕": ("screen",),
    "面板": ("panel",),
    "开合": ("panel", "open"),
    "径向": ("radial",),
    "遮罩": ("mask", "radial"),
    "色差": ("chromatic",),
    "全屏": ("screen",),
    "后处理": ("screen", "scanline", "vignette"),
    "装饰": ("ornate",),
    "冰霜": ("ice", "frost"),
    "雷链": ("lightning", "chain"),
}
_SYN_KEYS = sorted(QUERY_SYNONYMS, key=len, reverse=True)


def _match_token(token: str, hay: str) -> tuple[list[str], int]:
    """匹配单个查询 token：先整词，再按中文同义词拆分，最后按二元组覆盖回退。"""
    if token in hay:
        return [token], 1 + hay.count(token)
    # 1) 中文同义词贪心扫描（支持「蓝色发光」= 蓝色 + 发光）
    terms: list[str] = []
    pos = 0
    found = False
    while pos < len(token):
        hit = next((k for k in _SYN_KEYS if token.startswith(k, pos)), None)
        if hit:
            terms.extend(QUERY_SYNONYMS[hit])
            pos += len(hit)
            found = True
        else:
            pos += 1
    if found:
        uniq = list(dict.fromkeys(terms))
        hits = [t for t in uniq if t in hay]
        if hits and len(hits) >= max(1, math.ceil(len(uniq) * 0.5)):
            return hits, 2 + sum(hay.count(t) for t in hits)
    # 2) 二元组覆盖回退（例如未收录的中文短语）
    if len(token) >= 2:
        grams = [token[i : i + 2] for i in range(len(token) - 1)]
        hits = [g for g in grams if g in hay]
        if len(hits) >= max(1, math.ceil(len(grams) * 0.5)):
            return hits, 1 + sum(hay.count(g) for g in hits)
    return [], 0


def search_expansion_page(
    query: str = "",
    *,
    type: str | None = None,
    domain: str | None = None,
    kind: str | None = None,
    effect_family: str | None = None,
    family: str | None = None,
    element: str | None = None,
    genre: str | None = None,
    target: str | None = None,
    attach_mode: str | None = None,
    style: str | None = None,
    hero: bool | None = None,
    palette: str | None = None,
    modality: str | None = None,
    limit: int = 20,
    offset: int = 0,
    settings=None,
) -> tuple[list[dict], int]:
    """分页检索扩展资产目录（覆盖全部 3,240 套）。

    返回 (当前页条目, 匹配总数)；只为当前页构造完整摘要，避免一次序列化数 MB。
    """
    assets, order = load_catalog()
    q = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"[\s,，、/]+", q) if t]
    want_domain = str(domain).lower() if domain else None
    if want_domain == "all":
        want_domain = None
    want_kind = str(kind).lower() if kind else None
    want_family = effect_family or family
    matches: list[tuple[int, int, str, list[str]]] = []
    for aid in order:
        meta = assets[aid]
        if type and meta.get("type") != type:
            continue
        if want_domain and meta.get("domain") != want_domain:
            continue
        if want_kind and not (meta.get("kind") == want_kind or str(meta.get("kind", "")).startswith(want_kind + ".")):
            continue
        if want_family and meta.get("effect_family") != want_family:
            continue
        if element and meta.get("element") != element:
            continue
        if genre and genre not in (meta.get("genres") or []):
            continue
        if target and meta.get("target") != target:
            continue
        if attach_mode and meta.get("attach_mode") != attach_mode:
            continue
        if style and meta.get("style") != style:
            continue
        if hero is not None and bool(meta.get("hero")) != bool(hero):
            continue
        if palette and meta.get("palette") != palette:
            continue
        if modality and meta.get("modality") != modality:
            continue
        hay = _haystack(meta)
        score = 1
        matched_terms: list[str] = []
        if tokens:
            score = 0
            ok = True
            for t in tokens:
                hits, sc = _match_token(t, hay)
                if not hits:
                    ok = False
                    break
                score += sc + sum(4 for h in hits if h in str(aid).lower() or h in str(meta.get("effect_family", "")).lower())
                matched_terms.extend(hits)
            if not ok:
                continue
            matched_terms = list(dict.fromkeys(matched_terms))
        matches.append((score, 0 if meta.get("hero") else 1, aid, matched_terms))
    matches.sort(key=lambda x: (-int(x[0]), x[1], x[2]))
    total = len(matches)
    lo = max(0, int(offset or 0))
    take = max(0, min(int(limit if limit is not None else 20), 500))
    out: list[dict] = []
    for score, _hero_rank, aid, matched_terms in matches[lo : lo + take]:
        meta = assets[aid]
        item = semantic_summary(meta)
        item["score"] = score
        item["why"] = ("匹配：" + ", ".join(matched_terms)) if matched_terms else "扩展资产目录"
        out.append(item)
    return out, total


def search_expansion(
    query: str = "",
    *,
    type: str | None = None,
    domain: str | None = None,
    kind: str | None = None,
    effect_family: str | None = None,
    family: str | None = None,
    element: str | None = None,
    genre: str | None = None,
    target: str | None = None,
    attach_mode: str | None = None,
    style: str | None = None,
    hero: bool | None = None,
    palette: str | None = None,
    modality: str | None = None,
    limit: int = 20,
    offset: int = 0,
    settings=None,
) -> list[dict]:
    page, _total = search_expansion_page(
        query,
        type=type,
        domain=domain,
        kind=kind,
        effect_family=effect_family,
        family=family,
        element=element,
        genre=genre,
        target=target,
        attach_mode=attach_mode,
        style=style,
        hero=hero,
        palette=palette,
        modality=modality,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    return page


def describe_meta(meta: dict, *, include_preview: bool = True, settings=None) -> dict:
    aid = meta["id"]
    d = asset_dir(aid)
    hints = [
        f'render_effect(asset_id="{aid}", modifiers=[...]) 可直接渲染',
        f'compose_effect(asset_ids=["{aid}", ...]) 可与兼容资产拼接',
        "apply_modifiers(...) 可先预览变形/加强效果（确定性 seed）",
    ]
    out: dict[str, Any] = {
        "ok": True,
        "asset": meta,
        "license": meta.get("license", "system"),
        "semantic": semantic_summary(meta),
        "hints": hints,
    }
    if include_preview:
        prev = preview_file(aid)
        if prev is not None:
            try:
                out["preview_png_b64"] = base64.b64encode(prev.read_bytes()).decode("ascii")
                out["preview"] = {"width": 0, "height": 0}
            except OSError:
                pass
    if d is not None:
        out["files"] = {
            "dir": f"factory_v2/assets/{aid}",
            "asset_json": f"factory_v2/assets/{aid}/asset.json",
            "recipe": f"factory_v2/assets/{aid}/recipe.json",
            "preview": f"factory_v2/assets/{aid}/preview.png",
            "spritesheet": f"factory_v2/assets/{aid}/spritesheet.png",
            "frames": f"factory_v2/assets/{aid}/frames",
        }
    elif preview_file(aid) is not None:
        out["files"] = {"preview": f"factory_v2/previews/{aid}/preview.png"}
    return out


def meta_events(meta: dict) -> list[dict]:
    """从 asset.json 或 effect.json 获取事件帧（兼容未写入 meta 的旧资产）。"""
    evs = meta.get("events")
    if isinstance(evs, list) and evs:
        return evs
    d = asset_dir(meta["id"])
    if d and (d / "effect.json").is_file():
        try:
            spec = json.loads((d / "effect.json").read_text(encoding="utf-8"))
            return spec.get("events") or []
        except (OSError, json.JSONDecodeError):
            pass
    return [{"name": "impact", "frame": max(1, int(meta.get("frames", 16)) // 4)}]


def _match_scenario(scene: str, brief: str = "") -> tuple[str | None, float]:
    text = f"{scene} {brief}".lower()
    best = (None, 0.0)
    for sid, sc in SCENARIOS.items():
        score = 0.0
        for kw in sc.get("keywords", []):
            if kw.lower() in text:
                score += 3.0 if kw.lower() in scene.lower() else 1.5
        if sc.get("zh", "").lower() in text:
            score += 2.0
        if sid.lower() in text:
            score += 3.0
        if score > best[1]:
            best = (sid, score)
    return best


def _pick_family_asset(assets: dict[str, dict], order: list[str], family: str, *, element_pref: list[str] | None = None, genre: str | None = None, target: str | None = None) -> str | None:
    pool = [assets[a] for a in order if assets[a].get("effect_family") == family]
    if not pool:
        return None
    if target:
        tpool = [m for m in pool if m.get("target") == target]
        if tpool:
            pool = tpool
    def rank(m: dict) -> tuple:
        el = m.get("element")
        ep = 0 if (element_pref and el in element_pref) else (1 if not element_pref else 2)
        gp = 0 if (genre and genre in (m.get("genres") or [])) else 1
        return (ep, gp, 0 if m.get("hero") else 1, -(m.get("quality", {}).get("info_score") or 0.0), m["id"])
    pool.sort(key=rank)
    return pool[0]["id"] if pool else None


def recommend(scene: str = "", brief: str = "", *, domain: str | None = None, target: str | None = None, genre: str | None = None, element: str | None = None, limit: int = 8, settings=None) -> dict:
    """按场景/关键词推荐资产并给出可直接传给 compose_effect 的组合计划草稿。"""
    assets, order = load_catalog()
    if not assets:
        return {"ok": False, "error": {"code": "E_CATALOG_EMPTY", "message": "试点资产目录为空", "hint": "先运行 python -m pixelloom.expansion.pipeline", "retryable": False}}
    sid, sc_score = _match_scenario(scene, brief)
    scenario = SCENARIOS.get(sid) if sid and sc_score > 0 else None
    text = f"{scene} {brief}".lower()
    query_tokens = [t for t in re.split(r"[\s,，、/]+", text) if t]
    # 1) 场景固定族
    families: list[str] = []
    layers_plan: list[dict] = []
    modifiers: list[dict] = []
    target_kind = None
    target_params: dict = {}
    recipe_id = None
    if scenario:
        families = list(scenario.get("families") or [])
        target_kind = scenario.get("target_kind")
        modifiers = list(scenario.get("modifiers") or [])
        # 优先复用 compositions/ 中已通过门禁的默认组合（与 compose_effect(recipe_id=...) 完全一致）
        comp_recipe = get_composite_recipe(scenario.get("composite_id")) if scenario.get("composite_id") else None
        if comp_recipe:
            recipe_id = comp_recipe.get("id")
            comp_cfg = comp_recipe.get("composition") or {}
            if comp_cfg.get("modifiers") and not modifiers:
                modifiers = list(comp_cfg.get("modifiers"))
            target_kind = comp_recipe.get("target_kind") or target_kind
            target_params = dict(comp_cfg.get("target_params") or {})
            for layer in comp_recipe.get("layers") or []:
                sname = layer.get("slot")
                sdef = (comp_recipe.get("slots") or {}).get(sname) or {}
                aid = sdef.get("default")
                meta = assets.get(str(aid)) if aid else None
                if meta is None:
                    continue
                lp = {
                    "asset_id": aid,
                    "family": meta.get("effect_family"),
                    "slot": sname,
                    "blend": layer.get("blend") or meta.get("blend_mode", "normal"),
                    "opacity": layer.get("opacity", 1.0),
                }
                for k in ("attach_mode", "params", "anchor", "target_anchor", "offset_frames", "align_event"):
                    if layer.get(k) is not None:
                        lp[k] = layer[k]
                layers_plan.append(lp)
        element_pref: list[str] = []
        if "蓝" in scene or "blue" in text:
            element_pref = ["ice", "lightning", "holy"]
        elif element:
            element_pref = [element]
        if not layers_plan:
            for lp in scenario.get("layers") or []:
                fam_name = lp.get("asset_family") or lp.get("family")
                aid = _pick_family_asset(assets, order, fam_name, element_pref=element_pref or ([element] if element else None), genre=genre, target=target or scenario.get("target"))
                if aid:
                    layers_plan.append({**{k: v for k, v in lp.items() if k not in ("asset_family", "family")}, "asset_id": aid, "family": fam_name})
        if not layers_plan:
            for f in families:
                aid = _pick_family_asset(assets, order, f, element_pref=element_pref or ([element] if element else None), genre=genre, target=target or scenario.get("target"))
                if aid:
                    layers_plan.append({"asset_id": aid, "family": f, "blend": assets[aid].get("blend_mode", "normal")})
    else:
        # 2) 关键词检索 + 族聚类
        found = search_expansion(scene + " " + brief, type="overlay" if (target and target != "environment") else None, target=target, genre=genre, element=element, limit=40, settings=settings)
        if not found:
            found = search_expansion(scene + " " + brief, limit=40, settings=settings)
        if not found:
            found = search_expansion("", domain=domain, target=target, genre=genre, element=element, limit=40, settings=settings)
        seen_f: set[str] = set()
        for item in found:
            f = item.get("effect_family")
            if f and f not in seen_f:
                seen_f.add(f)
                families.append(f)
                layers_plan.append({"asset_id": item["id"], "family": f, "blend": item.get("blend_mode", "normal")})
            if len(layers_plan) >= 4:
                break
    recs: list[dict] = []
    for lp in layers_plan:
        meta = assets.get(lp["asset_id"])
        if meta:
            item = semantic_summary(meta)
            item["role"] = lp.get("slot") or (meta.get("compatible_slots") or ["primary"])[0]
            item["suggested_layer"] = lp
            item["score"] = 9
            item["why"] = f"场景 {scenario['zh'] if scenario else scene} 的 {item['effect_family']} 族匹配"
            recs.append(item)
    # 补充其他语义匹配（去重，填充 limit）
    if len(recs) < limit:
        extra = search_expansion(scene + " " + brief, domain=domain, target=target, genre=genre, element=element, limit=limit * 2, settings=settings)
        for item in extra:
            if item["id"] not in {r["id"] for r in recs}:
                item["why"] = item.get("why") or "语义匹配补充"
                recs.append(item)
            if len(recs) >= limit:
                break
    recs = recs[:limit]
    plan = {
        "domain": scenario.get("domain", "vfx") if scenario else ("art" if all(assets[x["asset_id"]]["type"] == "art" for x in layers_plan if x["asset_id"] in assets) and layers_plan else (domain or "vfx")),
        "target": target or (scenario or {}).get("target"),
        "target_kind": target_kind,
        "target_params": target_params,
        "recipe_id": recipe_id,
        "layers": layers_plan,
        "modifiers": modifiers,
        "frames": (scenario or {}).get("frames"),
        "composite_id": (scenario or {}).get("composite_id"),
    }
    hints = []
    if scenario and recipe_id:
        hints.append(f'已命中场景组合 recipe：直接 compose_effect(recipe_id="{recipe_id}") 或传 composition.recipe_id；可用 slots 替换同族资产')
    elif scenario:
        hints.append(f"已匹配场景模板「{scenario['zh']}」，可直接把 composition.layers 传给 compose_effect")
    else:
        hints.append("未命中内置场景模板，已按关键词/语义给出组合草稿；可调整 layers 的 blend/mask/offset")
    if scenario and scenario.get("target"):
        hints.append(f"该场景按 target={scenario['target']} 选择挂载特效；render_effect 时传入 target_kind 与 target_params")
    hints.append("可用 describe_asset 查看 params 范围；apply_modifiers 可先预览修改器")
    return {
        "ok": True,
        "scene": scene,
        "matched_scenario": sid if scenario else None,
        "scenario_zh": (scenario or {}).get("zh"),
        "recommendations": recs,
        "composition": plan,
        "hints": hints,
    }


def composite_recipes() -> dict[str, dict]:
    """载入 factory_v2/compositions/*.json 中的组合 recipe（含可替换资产 slots）。"""
    comp_dir = FACTORY_V2_DIR / "compositions"
    out: dict[str, dict] = {}
    if comp_dir.is_dir():
        for p in sorted(comp_dir.glob("*.json")):
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
                rid = rec.get("id") or p.stem
                out[rid] = rec
            except (OSError, json.JSONDecodeError):
                continue
    return out


def get_composite_recipe(recipe_id: str) -> dict | None:
    if not recipe_id:
        return None
    return composite_recipes().get(str(recipe_id))
