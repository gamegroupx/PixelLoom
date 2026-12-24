"""美术域服务：compose_art / render_art（与 REST、MCP、CLI 共用）。"""
from __future__ import annotations

import base64
import copy
import json
from pathlib import Path

from .. import ENGINE_VERSION
from ..art.export import default_logical_id, render_art_to_asset, valid_logical_id
from ..art.render import render_art_with_meta
from ..catalog import db, index_generated
from ..compose import normalize_source_asset_id, preview_strip
from ..export import load_asset_frames
from ..palettes import load_palettes_for
from ..project import ProjectError, _bump_asset_version, _resolve_project
from ..recipes import RecipeError, compose_recipe, deep_merge, get_recipe
from ..spec import model
from ..spec.validate import validate_spec
from ..style import (
    DEFAULT_STYLE_ID,
    allowed_palette_ids,
    build_style,
    check_asset_against_style,
    style_summary,
)


def _diag(path: str, code: str, message: str, hint: str = "", allowed=None) -> dict:
    out = {"path": path, "code": code, "message": message, "hint": hint}
    if allowed is not None:
        out["allowed"] = allowed
    return out


def _fail(code: str, message: str, hint: str = "", path: str = "") -> dict:
    return {"ok": False, "diagnostics": [_diag(path, code, message, hint)], "warnings": [], "suggestions": []}


def resolve_style_for_art(settings, project_id: str | None = None) -> tuple[Path | None, dict | None, dict]:
    """返回 (project_root, project_cfg, style)；未绑定项目时用默认预设风格。"""
    palettes = load_palettes_for(settings)
    want_project = bool(project_id or getattr(settings, "current_project_id", "") or getattr(settings, "project_root", ""))
    if want_project:
        root, cfg, style = _resolve_project(settings, project_id)
        return root, cfg, style
    return None, None, build_style(DEFAULT_STYLE_ID, None, palettes)


def _store_spec(settings, spec: dict, spec_hash: str) -> None:
    conn = db.connect(settings.db_path)
    try:
        norm_json = model.canonical_json(spec)
        conn.execute(
            """INSERT INTO fx_specs(spec_hash, spec_json, normalized_json, palette_id, seed, created_at, hit_count)
               VALUES(?,?,?,?,?,?,0)
               ON CONFLICT(spec_hash) DO UPDATE SET normalized_json=excluded.normalized_json, palette_id=excluded.palette_id, seed=excluded.seed""",
            (spec_hash, norm_json, norm_json, spec.get("palette"), spec.get("seed", 0), db.now()),
        )
        conn.commit()
    finally:
        conn.close()


def _load_spec_hash(settings, spec_hash: str) -> dict | None:
    conn = db.connect(settings.db_path)
    try:
        row = conn.execute("SELECT normalized_json FROM fx_specs WHERE spec_hash=?", (spec_hash,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    try:
        return json.loads(row["normalized_json"])
    except json.JSONDecodeError:
        return None


def _apply_style_defaults(spec: dict, style: dict) -> dict:
    out = copy.deepcopy(spec)
    out.setdefault("domain", "art")
    out["style_id"] = style.get("id", "")
    out["style_hash"] = style.get("hash", "")
    post = dict(out.get("post") or {})
    rules = style.get("rules") or {}
    outline = (rules.get("outline") or {}).get("mode", "none")
    if "outline" not in post or post.get("outline") is None:
        if outline != "none":
            post["outline"] = outline
            post["outline_role"] = (rules.get("outline") or {}).get("role", "outline")
    if "shade" not in post:
        post["shade"] = bool((rules.get("shading") or {}).get("tone_enabled", False))
    out["post"] = post
    return out


def _style_violations(style: dict, spec: dict, frames: list, palettes: dict, art_meta: dict, allow_outside_style: bool) -> list[dict]:
    issues = check_asset_against_style(style, spec, frames, palettes, art_meta)
    if allow_outside_style:
        issues = [i for i in issues if i.get("code") != "W_COLOR_OUTSIDE_PALETTE"]
    # 生成期 placeholder 检查属于策略而非渲染缺陷，compose 阶段保留给导出/check_style
    return issues


def _palette_suggestions(style: dict, palettes: dict, current: str) -> list[str]:
    allowed = sorted(allowed_palette_ids(style))
    out = [f"可用色板：{', '.join(allowed[:8])}"]
    if current not in allowed:
        out.insert(0, "改用风格家族内色板，或调用 update_style(patch={'palette_family': ...}) 扩展家族")
    return out


def _apply_art_source_asset(draft: dict, source_asset_id) -> tuple[dict, str]:
    """美术域绑定本地素材：不复制原图，仅在 spec 中写 provenance 与 license=user_owned。"""
    ref = normalize_source_asset_id(source_asset_id)
    if not ref or not isinstance(draft, dict):
        return draft, ""
    draft = copy.deepcopy(draft)
    draft["license"] = "user_owned"
    hints = draft.get("engine_hints")
    if not isinstance(hints, dict):
        hints = {}
        draft["engine_hints"] = hints
    hints["source_asset_id"] = ref
    hints["license"] = "user_owned"
    hints["user_owned"] = True
    return draft, ref


def compose_art_service(
    settings,
    *,
    recipe_id: str | None = None,
    slots: dict | None = None,
    spec: dict | None = None,
    palette: str | None = None,
    size: int | None = None,
    project_id: str | None = None,
    preview: str | bool = "strip",
    allow_outside_style: bool = False,
    source_asset_id: str | None = None,
) -> dict:
    palettes = load_palettes_for(settings)
    try:
        _root, _cfg, style = resolve_style_for_art(settings, project_id)
    except ProjectError as exc:
        return _fail(exc.code, exc.message, exc.hint, exc.path)
    recipe_info = None
    warnings: list[dict] = []
    if recipe_id:
        recipe = get_recipe(recipe_id)
        if recipe is None:
            return _fail("/recipe_id", "E_RECIPE_UNKNOWN", f"配方「{recipe_id}」不存在", "用 list_recipes(domain='art') 查看可用 id")
        if recipe.get("domain") != "art":
            return _fail("/recipe_id", "E_RECIPE_DOMAIN", f"配方「{recipe_id}」不是 art 配方", f"改用 compose_effect 或 list_recipes(domain='art')", )
        bound_slots = dict(slots or {})
        if palette is not None:
            bound_slots["palette"] = palette
        if size is not None:
            if "size" not in (recipe.get("slots") or {}):
                return _fail("/size", "E_RECIPE_UNKNOWN_SLOT", f"配方「{recipe_id}」不支持 size 槽位", f"可用槽位：{', '.join(recipe.get('slots', {}).keys())}")
            bound_slots["size"] = int(size)
        try:
            composed = compose_recipe(recipe, bound_slots, palettes)
        except RecipeError as exc:
            return {"ok": False, "diagnostics": [exc.diag], "warnings": [], "suggestions": [], "mode": "recipe", "recipe": {"id": recipe["id"]}}
        draft = composed["draft"]
        warnings.extend(composed.get("warnings") or [])
        if spec:
            draft = deep_merge(draft, spec)
        mode = "recipe+spec" if spec else "recipe"
        recipe_info = {"id": recipe["id"], "name": recipe.get("name", ""), "recipe_version": recipe.get("recipe_version", 1), "slots": composed["slots"]}
    elif spec is not None:
        draft = copy.deepcopy(spec)
        if palette is not None:
            draft["palette"] = palette
        if size is not None:
            draft.setdefault("canvas", {})["width"] = int(size)
            draft.setdefault("canvas", {})["height"] = int(size)
        mode = "spec"
    else:
        return _fail("", "E_COMPOSE_INPUT", "需要 recipe_id 或 spec 之一", "例如 {recipe_id:'icon_sword_iron', slots:{palette:'steel_ash'}}")
    draft.setdefault("domain", "art")
    if draft.get("domain") != "art":
        return _fail("/domain", "E_DOMAIN_MISMATCH", "compose_art 仅支持 domain=art", "特效请使用 compose_effect")
    draft, source_ref = _apply_art_source_asset(draft, source_asset_id)
    draft = _apply_style_defaults(draft, style)
    # 预处理 palette 家族检查：compose 返回 style.ok=false，不直接判 spec 非法
    result = validate_spec(draft, palettes=palettes, settings=settings)
    errors = list(result["errors"])
    warnings.extend(result["warnings"])
    if not result["ok"]:
        return {"ok": False, "mode": mode, "spec": result["spec"], "spec_hash": result["spec_hash"], "diagnostics": errors[:8], "warnings": warnings[:8], "suggestions": [], "recipe": recipe_info}
    normalized = result["spec"]
    spec_hash = result["spec_hash"]
    _store_spec(settings, normalized, spec_hash)
    frames, art_meta = render_art_with_meta(normalized, palettes, style=style)
    violations = _style_violations(style, normalized, frames, palettes, art_meta, allow_outside_style)
    style_block = {"ok": len(violations) == 0, "violations": violations[:5]}
    suggestions: list[str] = []
    if any(v.get("code") == "W_COLOR_OUTSIDE_PALETTE" for v in violations):
        suggestions.extend(_palette_suggestions(style, palettes, normalized.get("palette", "")))
    if any(v.get("code") == "W_SIZE_NOT_IN_STYLE" for v in violations):
        suggestions.append(f"按风格 sizes 规则选择尺寸：{json.dumps((style.get('rules') or {}).get('sizes') or {}, ensure_ascii=False)}")
    if any(v.get("code") == "W_MISSING_OUTLINE" for v in violations):
        suggestions.append("在 spec.post.outline 声明 outer1/inner1 或使用风格默认")
    if style_block["ok"]:
        suggestions.append("可调用 render_art(spec_hash=..., logical_id=...) 入库")
    out: dict = {
        "ok": True,
        "mode": mode,
        "spec_hash": spec_hash,
        "diagnostics": [],
        "warnings": warnings[:8],
        "style": style_block,
        "style_id": style.get("id"),
        "style_version": style.get("version"),
        "style_hash": style.get("hash"),
        "art": {k: art_meta.get(k) for k in ("kind", "canvas", "frames", "colors", "outline", "outline_pixels", "quality", "nine_slice", "content_margin", "hotspot", "state") if art_meta.get(k) is not None},
        "suggestions": suggestions[:3],
        "next": [f"render_art(spec_hash='{spec_hash}', logical_id='{default_logical_id(normalized)}')"] if style_block["ok"] else suggestions[:1],
    }
    if source_ref:
        out["source_asset_id"] = source_ref
    out["license"] = normalized.get("license", "user_owned" if source_ref else "system")
    out["user_owned"] = bool(out["license"] == "user_owned" or source_ref)
    out["external_refs"] = [source_ref] if source_ref else []
    if recipe_info:
        out["recipe"] = recipe_info
    pretty = json.dumps(normalized, ensure_ascii=False, indent=1)
    if len(pretty.splitlines()) > 120 or len(pretty) > 4200:
        out["spec_stored"] = True
        out["spec_note"] = "规范化 spec 已按 spec_hash 缓存；渲染时直接传 spec_hash 即可"
    else:
        out["spec"] = normalized
    if preview not in (False, "none", None):
        png, pw, ph = preview_strip(frames)
        out["preview"] = {"png_b64": base64.b64encode(png).decode("ascii"), "width": pw, "height": ph, "sampled_frames": min(8, len(frames)), "url": ""}
    return out


def render_art_service(
    settings,
    *,
    recipe_id: str | None = None,
    slots: dict | None = None,
    spec: dict | None = None,
    spec_hash: str | None = None,
    project_id: str | None = None,
    logical_id: str | None = None,
    palette: str | None = None,
    seed: int | None = None,
    export_override: dict | None = None,
    preview_mode: str = "strip",
    allow_outside_style: bool = False,
    source_asset_id: str | None = None,
) -> dict:
    palettes = load_palettes_for(settings)
    try:
        root, cfg, style = resolve_style_for_art(settings, project_id)
    except ProjectError as exc:
        return _fail(exc.code, exc.message, exc.hint, exc.path)
    pid = (cfg or {}).get("project_id", "")
    recipe_info = None
    if recipe_id:
        composed = compose_art_service(
            settings, recipe_id=recipe_id, slots=slots, spec=spec, palette=palette, size=None,
            project_id=project_id, preview="none", allow_outside_style=True,
            source_asset_id=source_asset_id,
        )
        if not composed.get("ok"):
            return {"ok": False, "diagnostics": composed.get("diagnostics", []), "warnings": composed.get("warnings", [])}
        normalized = composed.get("spec")
        if normalized is None:
            normalized = _load_spec_hash(settings, composed.get("spec_hash", ""))
        if normalized is None:
            return _fail("", "E_SPEC_HASH_UNKNOWN", "无法取回已组合的 spec", "直接传入 spec 或重新 compose_art")
        spec_hash = composed.get("spec_hash", "")
        recipe_info = composed.get("recipe")
    elif spec_hash and spec is None and recipe_id is None:
        normalized = _load_spec_hash(settings, spec_hash)
        if normalized is None:
            return _fail("", "E_SPEC_HASH_UNKNOWN", f"spec_hash「{spec_hash}」未缓存", "先调用 compose_art 或直接传入 spec")
        if source_asset_id:
            normalized, _ = _apply_art_source_asset(normalized, source_asset_id)
            result = validate_spec(normalized, palettes=palettes, settings=settings)
            if not result["ok"]:
                return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
            normalized, spec_hash = result["spec"], result["spec_hash"]
    elif spec is not None:
        raw = copy.deepcopy(spec)
        if palette is not None:
            raw["palette"] = palette
        if seed is not None:
            raw["seed"] = int(seed)
        if export_override:
            raw["export"] = deep_merge(raw.get("export") or {}, export_override)
        if str(raw.get("kind", "")).startswith("art.") or raw.get("domain") == "art":
            raw["domain"] = "art"
            raw = _apply_style_defaults(raw, style)
        if source_asset_id:
            raw, _ = _apply_art_source_asset(raw, source_asset_id)
        result = validate_spec(raw, palettes=palettes, settings=settings)
        if not result["ok"]:
            return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
        normalized = result["spec"]
        spec_hash = result["spec_hash"]
    else:
        return _fail("", "E_INPUT", "需要 spec_hash、spec 或 recipe_id+slots 之一", "例如 {spec_hash:'...'} 或 {recipe_id:'icon_sword_iron'}")
    if normalized.get("domain") != "art" and not str(normalized.get("kind", "")).startswith("art."):
        return _fail("/kind", "E_DOMAIN_MISMATCH", "render_art 仅支持美术资产（domain=art）", "特效请调用 render_effect")
    if palette is not None and palette != normalized.get("palette"):
        normalized = {**normalized, "palette": palette}
        result = validate_spec(normalized, palettes=palettes, settings=settings)
        if not result["ok"]:
            return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
        normalized, spec_hash = result["spec"], result["spec_hash"]
    if seed is not None and int(seed) != int(normalized.get("seed", 0)):
        normalized = {**normalized, "seed": int(seed)}
        result = validate_spec(normalized, palettes=palettes, settings=settings)
        if not result["ok"]:
            return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
        normalized, spec_hash = result["spec"], result["spec_hash"]
    if export_override:
        normalized = {**normalized, "export": deep_merge(normalized.get("export") or {}, export_override)}
        result = validate_spec(normalized, palettes=palettes, settings=settings)
        if not result["ok"]:
            return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
        normalized, spec_hash = result["spec"], result["spec_hash"]
    normalized = _apply_style_defaults(normalized, style)
    if normalized.get("style_hash") != style.get("hash") or normalized.get("style_id") != style.get("id"):
        result = validate_spec(normalized, palettes=palettes, settings=settings)
        if not result["ok"]:
            return {"ok": False, "diagnostics": result["errors"][:8], "warnings": result["warnings"][:8]}
        normalized, spec_hash = result["spec"], result["spec_hash"]
    # 生成期强制：调色板必须属于风格家族
    allowed = allowed_palette_ids(style)
    if allowed and normalized.get("palette") not in allowed and not allow_outside_style:
        return {
            "ok": False,
            "diagnostics": [_diag("/palette", "E_STYLE_PALETTE", f"调色板 {normalized.get('palette')} 不在当前风格 palette_family 内", f"改用：{', '.join(sorted(allowed))}", sorted(allowed))],
            "warnings": [],
            "style_check": {"ok": False, "issues": [{"code": "W_COLOR_OUTSIDE_PALETTE", "severity": "error", "message": "palette 不在风格家族内"}]},
        }
    lid = logical_id or default_logical_id(normalized)
    if not valid_logical_id(lid):
        return _fail("/logical_id", "E_SCHEMA_PATTERN", f"logical_id「{lid}」非法", "使用小写 snake_case 分段路径，如 icons/items/sword_iron")
    normalized["logical_id"] = lid
    if pid:
        normalized["project_id"] = pid
    if recipe_info is None:
        recipe_info = normalized.get("_recipe_info")
    conn = db.connect(settings.db_path)
    try:
        try:
            asset = render_art_to_asset(
                settings, normalized, palettes, style=style, recipe_info=recipe_info,
                logical_id=lid, project_id=pid,
            )
        except Exception as exc:  # noqa: BLE001
            return _fail("", "E_RENDER_FAILED", f"{exc.__class__.__name__}: {exc}", "检查 ArtSpec 或查看 validate_spec 诊断")
        indexed = index_generated(settings, conn, asset, normalized, palettes[normalized["palette"]], get_recipe(recipe_info["id"]) if recipe_info and recipe_info.get("id") else None)
        if pid and lid:
            _bump_asset_version(conn, pid, lid, asset["asset_id"], normalized.get("kind", "art.icon"), normalized.get("title") or normalized.get("name", ""), "art", asset["spec_hash"], style.get("hash", ""))
        # 入库后风格复检
        try:
            frames = load_asset_frames(Path(asset["files"]["dir"]))
        except Exception:  # noqa: BLE001
            frames = []
        issues = check_asset_against_style(style, normalized, frames, palettes, asset.get("art") or {})
        if allow_outside_style:
            issues = [i for i in issues if i.get("code") != "W_COLOR_OUTSIDE_PALETTE"]
        style_check = {"ok": not any(i["severity"] == "error" for i in issues), "issues": issues[:3]}
        preview_path = Path(asset["files"]["preview"])
        preview_b64 = base64.b64encode(preview_path.read_bytes()).decode("ascii") if preview_path.exists() else ""
        base = settings.base_url
        files = {
            "spritesheet": asset["files"]["rel_spritesheet"],
            "metadata": asset["files"]["rel_spritesheet"].replace("spritesheet.png", "metadata.json"),
            "preview_url": f"{base}/api/v1/assets/{asset['asset_id']}/preview",
            "spritesheet_url": f"{base}/api/v1/assets/{asset['asset_id']}/spritesheet",
            "export_url": f"{base}/api/v1/assets/{asset['asset_id']}/export?format=zip",
        }
        files.update({
            "dir": asset["files"]["dir"],
            "spritesheet_path": asset["files"]["spritesheet"],
            "metadata_path": asset["files"]["metadata"],
            "effect_path": asset["files"]["effect"],
            "preview_path": asset["files"]["preview"],
            "abs_path": asset["files"]["spritesheet"],
        })
        warnings = []
        if asset.get("cached"):
            warnings.append({"path": "", "code": "W_CACHE_HIT", "message": "命中内容缓存，未重复渲染", "hint": ""})
        result = {
            "ok": True,
            "asset_id": asset["asset_id"],
            "logical_id": lid,
            "project_id": pid,
            "spec_hash": asset["spec_hash"],
            "kind": normalized.get("kind", "art.icon"),
            "domain": "art",
            "size": [asset.get("width", 0), asset.get("height", 0)],
            "canvas": [normalized["canvas"]["width"], normalized["canvas"]["height"]],
            "frames": asset["frames"],
            "fps": asset["fps"],
            "loop": asset["loop"],
            "palette_id": normalized.get("palette"),
            "colors": (asset.get("art") or {}).get("colors"),
            "files": files,
            "style_check": style_check,
            "cached": bool(asset.get("cached")),
            "engine_version": ENGINE_VERSION,
            "rel_path": indexed["rel_path"],
            "recipe": recipe_info,
            "warnings": warnings,
            "preview_png_b64": preview_b64 if preview_mode != "none" else "",
            "next": [f"export_project(dry_run=true) 预览导出，或 export_asset(asset_id='{asset['asset_id']}', target='project', logical_id='{lid}')"],
            "width": asset.get("width", 0),
            "height": asset.get("height", 0),
            "godot": (asset.get("art") or {}).get("godot") or {},
            "license": asset.get("license", normalized.get("license", "system")),
            "user_owned": bool(asset.get("user_owned")),
            "external_refs": asset.get("external_refs", []),
            "provenance": asset.get("provenance", {}),
        }
        return result
    finally:
        conn.close()
