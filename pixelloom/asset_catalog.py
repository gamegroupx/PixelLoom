"""资产目录（展示用）与内置样例资产。

数据来源：
- `pixelloom/showcase_data/showcase_manifest.json`：展示元数据、所属套件与轻量预览路径；
- `pixelloom/samples/manifest.json`：随源码提供的样例资产清单（完整资产 + 配方）。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
SHOWCASE_DIR = PKG_DIR / "showcase_data"
SHOWCASE_MANIFEST = SHOWCASE_DIR / "showcase_manifest.json"
PREVIEWS_DIR = SHOWCASE_DIR / "previews"
SAMPLES_DIR = PKG_DIR / "samples"
SAMPLES_MANIFEST = SAMPLES_DIR / "manifest.json"
SAMPLES_ASSETS_DIR = SAMPLES_DIR / "assets"
SAMPLES_RECIPES_DIR = SAMPLES_DIR / "recipes"

TAG_LABELS = {
    "feedback": "战斗反馈",
    "ui": "界面",
    "tutorial": "新手引导",
    "environment": "环境氛围",
    "combat": "战斗",
    "status": "状态提示",
    "boss": "Boss",
    "weather": "天气",
    "transition": "转场",
    "movement": "位移",
}


@lru_cache(maxsize=4)
def _read_json_cached(path_str: str, mtime: float, size: int) -> dict:
    try:
        raw = json.loads(Path(path_str).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _read_json(path: Path) -> dict:
    try:
        st = path.stat()
    except OSError:
        return {}
    return _read_json_cached(str(path), st.st_mtime, st.st_size)


def load_showcase() -> dict:
    return _read_json(SHOWCASE_MANIFEST)


def load_samples_manifest() -> dict:
    return _read_json(SAMPLES_MANIFEST)


def catalog_available() -> bool:
    return SHOWCASE_MANIFEST.is_file()


def all_assets() -> list[dict]:
    assets = load_showcase().get("assets")
    return assets if isinstance(assets, list) else []


def assets_by_id() -> dict[str, dict]:
    return {str(a.get("id")): a for a in all_assets() if isinstance(a, dict) and a.get("id")}


def packs() -> list[dict]:
    items = load_showcase().get("packs")
    return items if isinstance(items, list) else []


def packs_by_id() -> dict[str, dict]:
    return {str(p.get("id")): p for p in packs() if isinstance(p, dict) and p.get("id")}


def sample_ids() -> set[str]:
    raw = load_samples_manifest().get("samples")
    ids = {str(s.get("id")) for s in raw if isinstance(s, dict) and s.get("id")} if isinstance(raw, list) else set()
    if not ids:
        ids = {str(x) for x in load_showcase().get("sample_ids") or [] if x}
    return ids




def is_factory_asset(asset_id: str) -> bool:
    return bool(asset_id) and str(asset_id) in assets_by_id()


def is_sample_asset(asset_id: str) -> bool:
    return bool(asset_id) and str(asset_id) in sample_ids()



def get_asset(asset_id: str) -> dict | None:
    return assets_by_id().get(str(asset_id or ""))


def asset_pack_id(asset_id: str) -> str:
    meta = get_asset(asset_id) or {}
    return str(meta.get("pack_id") or "").strip().lower()


def preview_file(asset_id: str) -> Path | None:
    aid = str(asset_id or "")
    if not aid or "/" in aid or "\\" in aid or ".." in aid:
        return None
    candidate = PREVIEWS_DIR / f"{aid}.png"
    return candidate if candidate.is_file() else None


def sample_asset_dir(asset_id: str) -> Path | None:
    aid = str(asset_id or "")
    if not aid or "/" in aid or "\\" in aid or ".." in aid:
        return None
    if not is_sample_asset(aid):
        return None
    candidate = SAMPLES_ASSETS_DIR / aid
    return candidate if candidate.is_dir() else None



def sample_spritesheet_path(asset_id: str) -> Path | None:
    d = sample_asset_dir(asset_id)
    if not d:
        return None
    candidate = d / "spritesheet.png"
    return candidate if candidate.is_file() else None



def sample_metadata_path(asset_id: str) -> Path | None:
    d = sample_asset_dir(asset_id)
    if not d:
        return None
    candidate = d / "metadata.json"
    return candidate if candidate.is_file() else None



def sample_recipe_path(asset_id: str) -> Path | None:
    aid = str(asset_id or "")
    if not aid or "/" in aid or "\\" in aid or ".." in aid:
        return None
    candidate = SAMPLES_RECIPES_DIR / f"{aid}.json"
    return candidate if candidate.is_file() else None



def load_sample_recipe(asset_id: str) -> dict | None:
    path = sample_recipe_path(asset_id)
    if not path:
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError):
        return None



# ---------------------------------------------------------------- 检索辅助
def _haystack(meta: dict) -> str:
    tags = [str(x) for x in (meta.get("tags") or [])]
    tags_zh = [TAG_LABELS.get(t, t) for t in tags]
    fields = [
        meta.get("id"), meta.get("name"), meta.get("description"), meta.get("category"),
        meta.get("category_label"), meta.get("group_label"), meta.get("kind"), meta.get("domain"),
        meta.get("pack_id"), meta.get("pack_name"), meta.get("taxonomy"),
        " ".join(tags), " ".join(tags_zh), " ".join(str(x) for x in (meta.get("use_cases") or [])),
    ]
    return " ".join(str(x) for x in fields if x).lower()


def _kind_matches(asset_kind: str, wanted: str | None) -> bool:
    if not wanted:
        return True
    k = str(asset_kind or "")
    w = str(wanted)
    return k == w or k.startswith(w + ".")


# ---------------------------------------------------------------- 配方/检索合并（目录 + 内置）
def catalog_recipe_full(meta: dict) -> dict:
    """把目录条目转成 get_recipe/list_recipes 可用的配方摘要。"""
    aid = str(meta.get("id") or "")
    slots = meta.get("slots") if isinstance(meta.get("slots"), dict) else {}
    clean_slots = {k: v for k, v in slots.items() if isinstance(v, dict)}
    return {
        "id": aid,
        "name": str(meta.get("name") or aid),
        "kind": str(meta.get("kind") or ""),
        "domain": str(meta.get("domain") or ("art" if str(meta.get("kind") or "").startswith("art.") else "vfx")),
        "intent": list(meta.get("intent") or []),
        "tags": list(meta.get("tags") or []),
        "description": str(meta.get("recipe_description") or meta.get("description") or ""),
        "recipe_version": 1,
        "slots": clean_slots,
        "license": "MIT",
        "pack_id": str(meta.get("pack_id") or ""),
        "pack_name": str(meta.get("pack_name") or ""),
        "hero": bool(meta.get("hero")),
        "category": str(meta.get("category") or ""),
        "preview_url": f"/api/v1/showcase/previews/{aid}",
        "catalog_only": not is_sample_asset(aid),
    }


def merged_list_recipes(
    *,
    domain: str | None = None,
    kind: str | None = None,
    query: str | None = None,
    tag: str | None = None,
    detail: bool = False,
    pattern: str | None = None,
) -> list[dict]:
    """内置配方 + 资产目录配方。"""
    from .recipes import list_recipes as _builtin_list

    dom = None if not domain or str(domain).lower() == "all" else domain
    builtin = _builtin_list(kind=kind, query=query, tag=tag, detail=detail, domain=dom)
    builtin_ids = {str(r.get("id") or "") for r in builtin}
    factory: list[dict] = []
    if not pattern:
        q = (query or "").strip().lower()
        tag_q = (tag or "").strip().lower()
        for meta in all_assets():
            rid = str(meta.get("id") or "")
            if not rid or rid in builtin_ids:
                continue
            rec_domain = str(meta.get("domain") or ("art" if str(meta.get("kind") or "").startswith("art.") else "vfx"))
            if dom and rec_domain != dom:
                continue
            if kind:
                rkind = str(meta.get("kind") or "")
                if "." in kind:
                    if rkind != kind:
                        continue
                elif not (rkind == kind or rkind.startswith(kind + ".") or rkind.startswith(kind)):
                    continue
            rec = catalog_recipe_full(meta)
            haystack = " ".join(
                [rid, rec["name"], rec["description"]]
                + list(rec.get("intent") or [])
                + list(rec.get("tags") or [])
                + [str(x) for x in (meta.get("use_cases") or [])]
                + [str(meta.get("category_label") or ""), str(meta.get("pack_name") or "")]
            ).lower()
            if q and q not in haystack:
                parts = [p for p in q.split() if p]
                if not parts or not all(p in haystack for p in parts):
                    continue
            if tag_q and tag_q not in [str(t).lower() for t in rec.get("tags") or []] and tag_q not in haystack:
                continue
            factory.append(rec)
    factory.sort(key=lambda r: r["id"])
    return builtin + factory


def merged_recipe_detail(asset_id: str) -> dict | None:
    """目录资产的配方摘要。"""
    meta = get_asset(asset_id)
    if not meta:
        return None
    return catalog_recipe_full(meta)


def search_factory_assets(
    query: str = "",
    *,
    kind: str | None = None,
    palette: str | None = None,
    source: str | None = None,
    modality: str | None = None,
    domain: str | None = None,
    tag: str | None = None,
) -> list[dict]:
    """在资产目录中匹配。"""
    src = str(source or "").strip().lower()
    if src and src not in ("all", "factory"):
        return []
    q = str(query or "").strip().lower()
    parts = [p for p in q.split() if p]
    out: list[dict] = []
    for meta in all_assets():
        aid = str(meta.get("id") or "")
        if not aid:
            continue
        if kind and not _kind_matches(str(meta.get("kind") or ""), kind):
            continue
        if domain and str(domain).lower() != "all" and str(meta.get("domain") or "") != domain:
            continue
        if palette and str(meta.get("palette") or "") != palette:
            continue
        fact_modality = "art" if meta.get("domain") == "art" else "fx"
        if modality and fact_modality != modality:
            continue
        if tag:
            tg = str(tag).lower()
            tag_pool = [str(x).lower() for x in (meta.get("tags") or [])] + [TAG_LABELS.get(str(x), "").lower() for x in (meta.get("tags") or [])]
            if tg not in tag_pool:
                continue
        hay = _haystack(meta)
        score = 1
        if parts:
            score = 0
            for p in parts:
                if p in hay:
                    score += hay.count(p)
                else:
                    score = 0
                    break
            if score <= 0:
                continue
        item = {
            "id": aid,
            "name": meta.get("name") or aid,
            "source": "factory",
            "domain": meta.get("domain") or "",
            "modality": fact_modality,
            "kind": meta.get("kind") or "",
            "category": meta.get("category") or "",
            "category_label": meta.get("category_label") or "",
            "tags": list(meta.get("tags") or []),
            "use_cases": list(meta.get("use_cases") or []),
            "description": meta.get("description") or "",
            "pack_id": meta.get("pack_id") or "",
            "pack_name": meta.get("pack_name") or "",
            "license": "MIT",
            "hero": bool(meta.get("hero")),
            "palette": meta.get("palette") or "",
            "preview_url": f"/api/v1/showcase/previews/{aid}",
            "pattern_id": None,
            "logical_id": None,
            "project_id": None,
            "exported": False,
            "score": score,
            "why": "匹配资产目录" if parts else "资产目录",
        }
        out.append(item)
    out.sort(key=lambda x: (-int(x.get("score") or 0), 0 if x.get("hero") else 1, x["id"]))
    return out
