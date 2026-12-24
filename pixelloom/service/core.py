"""服务层核心操作：被 FastAPI、MCP 与 CLI 共用，保证三种入口行为一致。"""
from __future__ import annotations

import base64
import copy
import json

import numpy as np
from pathlib import Path

from .. import ENGINE_VERSION, __version__
from ..catalog import db, get_asset, index_generated, search_assets, sync_library
from ..check import check_spec
from ..compose import apply_source_asset, compose_effect, lint_frames
from ..export import build_export_zip, render_to_asset
from ..palettes import load_palettes, load_palettes_for
from ..recipes import deep_merge
from ..render import frame_stats, render_frames
from ..spec import model
from ..spec.validate import validate_spec

AUTO_FIX_CODES = {"E_SCHEMA_MIN", "E_SCHEMA_MAX"}


def resolve_spec(
    settings,
    *,
    recipe_id: str | None = None,
    slots: dict | None = None,
    spec: dict | None = None,
    spec_hash: str | None = None,
    palettes: dict | None = None,
    source_asset_id: str | None = None,
) -> dict:
    """解析输入为规范化 spec，并执行结构/语义校验（含安全自动修复）。"""
    palettes = palettes or load_palettes_for(settings)
    recipe_info = None
    if spec_hash and not recipe_id and spec is None:
        conn = db.connect(settings.db_path)
        try:
            row = conn.execute("SELECT normalized_json FROM fx_specs WHERE spec_hash=?", (spec_hash,)).fetchone()
        finally:
            conn.close()
        if not row:
            return {
                "ok": False,
                "diagnostics": [{"path": "", "code": "E_SPEC_HASH_UNKNOWN", "message": f"spec_hash「{spec_hash}」未缓存", "hint": "先调用 compose_effect 或直接传入 spec"}],
                "warnings": [],
                "spec": None,
                "spec_hash": spec_hash,
            }
        raw = json.loads(row["normalized_json"])
        raw, _ = apply_source_asset(raw, source_asset_id)
        recipe_info = None
    elif recipe_id:
        composed = compose_effect(settings, recipe_id=recipe_id, slots=slots, spec=spec, preview=False, palettes=palettes, lint=False, source_asset_id=source_asset_id)
        if not composed.get("ok"):
            return {
                "ok": False,
                "diagnostics": composed.get("diagnostics", []),
                "warnings": composed.get("warnings", []),
                "spec": composed.get("spec"),
                "spec_hash": composed.get("spec_hash", ""),
                "recipe": composed.get("recipe"),
            }
        raw = composed["spec"]
        recipe_info = composed.get("recipe")
    elif spec is not None:
        raw, _ = apply_source_asset(spec, source_asset_id)
    else:
        return {
            "ok": False,
            "diagnostics": [{"path": "", "code": "E_INPUT", "message": "需要 recipe_id+slots、spec 或 spec_hash 之一", "hint": "例如 {recipe_id:\"hit_slash_impact\", slots:{palette:\"fire_ember\"}}"}],
            "warnings": [],
            "spec": None,
            "spec_hash": "",
        }

    result = validate_spec(raw, palettes=palettes, settings=settings)
    auto_fixed: list[str] = []
    warnings = list(result["warnings"])
    if not result["ok"]:
        error_codes = {e["code"] for e in result["errors"]}
        if error_codes and error_codes <= AUTO_FIX_CODES and isinstance(raw, dict):
            clamped = model.normalize(raw, clamp=True)
            retry = validate_spec(clamped, palettes=palettes, settings=settings, clamp=True)
            if retry["ok"]:
                auto_fixed = [f"{e['path']}: {e['code']} {e['message']}" for e in result["errors"]]
                warnings.append(
                    {
                        "path": "",
                        "code": "W_AUTO_FIXED",
                        "message": f"自动钳制了 {len(auto_fixed)} 处超界数值：{'; '.join(auto_fixed[:3])}",
                        "hint": "如需严格拒绝超界，请修正 spec 后重试",
                    }
                )
                result = retry
    return {
        "ok": result["ok"],
        "diagnostics": result["errors"],
        "warnings": warnings,
        "spec": result["spec"],
        "spec_hash": result["spec_hash"],
        "recipe": recipe_info,
        "auto_fixed": auto_fixed,
    }


def _apply_export_override(spec: dict, export_override: dict | None) -> dict:
    if not export_override:
        return spec
    spec = copy.deepcopy(spec)
    spec["export"] = deep_merge(spec.get("export", {}), export_override)
    return spec


def _check_export_override(spec: dict) -> list[dict]:
    errors = []
    export = spec.get("export", {})
    scale = export.get("scale", 1)
    if not isinstance(scale, int) or isinstance(scale, bool) or not (1 <= scale <= 8):
        errors.append({"path": "/export/scale", "code": "E_SCHEMA_MAX", "message": f"export.scale={scale} 超出 1..8", "hint": "取 1..8 的整数", "allowed": [1, 8]})
    if export.get("formats"):
        for i, f in enumerate(export["formats"]):
            if f not in model.EXPORT_FORMATS:
                errors.append({"path": f"/export/formats/{i}", "code": "E_SCHEMA_ENUM", "message": f"未知导出格式「{f}」", "hint": f"可选：{', '.join(model.EXPORT_FORMATS)}", "allowed": list(model.EXPORT_FORMATS)})
    return errors


def render_effect(
    settings,
    *,
    recipe_id: str | None = None,
    slots: dict | None = None,
    spec: dict | None = None,
    spec_hash: str | None = None,
    export_override: dict | None = None,
    palette_override: str | None = None,
    logical_id: str | None = None,
    project_id: str | None = None,
    allow_outside_style: bool = False,
    source_asset_id: str | None = None,
) -> dict:
    palettes = load_palettes_for(settings)
    # art 配方/ArtSpec 自动路由到美术管线
    from ..recipes import get_recipe as _get_recipe

    is_art_recipe = bool(recipe_id and (str((_get_recipe(recipe_id) or {}).get("kind", "")).startswith("art.")))
    is_art_spec = isinstance(spec, dict) and (spec.get("domain") == "art" or str(spec.get("kind", "")).startswith("art."))
    if is_art_recipe or (is_art_spec and not recipe_id):
        from .art import render_art_service

        return render_art_service(
            settings,
            recipe_id=recipe_id,
            slots=slots,
            spec=spec,
            spec_hash=spec_hash,
            project_id=project_id,
            logical_id=logical_id,
            palette=palette_override,
            export_override=export_override,
            source_asset_id=source_asset_id,
        )
    if palette_override:
        if palette_override not in palettes:
            return {
                "ok": False,
                "diagnostics": [{"path": "/palette_override", "code": "E_SEM_PALETTE_UNKNOWN", "message": f"调色板「{palette_override}」不存在", "hint": f"可选：{', '.join(sorted(palettes))}", "allowed": sorted(palettes)}],
                "warnings": [],
            }
        if recipe_id and slots is not None:
            slots = {**slots, "palette": palette_override}
        elif isinstance(spec, dict):
            spec = {**spec, "palette": palette_override}
        elif spec_hash and spec is None:
            resolved = resolve_spec(settings, spec_hash=spec_hash, palettes=palettes)
            if not resolved.get("ok"):
                return resolved
            spec = {**resolved["spec"], "palette": palette_override}
            spec_hash = None
        elif recipe_id and slots is None:
            slots = {"palette": palette_override}

    resolved = resolve_spec(settings, recipe_id=recipe_id, slots=slots, spec=spec, spec_hash=spec_hash, palettes=palettes, source_asset_id=source_asset_id)
    if not resolved.get("ok"):
        return {
            "ok": False,
            "diagnostics": resolved.get("diagnostics", []),
            "warnings": resolved.get("warnings", []),
            "spec": resolved.get("spec"),
            "spec_hash": resolved.get("spec_hash", ""),
        }
    normalized = _apply_export_override(resolved["spec"], export_override)
    if export_override:
        override_errors = _check_export_override(normalized)
        if override_errors:
            return {"ok": False, "diagnostics": override_errors, "warnings": resolved.get("warnings", []), "spec": normalized}
        normalized = model.normalize(normalized)

    # 项目上下文绑定：风格家族强制 + style_hash/logical_id 写入
    project_root = None
    project_cfg = None
    project_style = None
    if project_id or getattr(settings, "current_project_id", "") or getattr(settings, "project_root", ""):
        try:
            from ..project import ProjectError, _resolve_project

            project_root, project_cfg, project_style = _resolve_project(settings, project_id)
        except ProjectError as exc:
            if project_id:
                return exc.to_result()
        except Exception:  # noqa: BLE001
            project_root = project_cfg = project_style = None
    pid = (project_cfg or {}).get("project_id", "")
    if project_style is not None:
        from ..style import allowed_palette_ids

        allowed = allowed_palette_ids(project_style)
        if allowed and normalized.get("palette") not in allowed and not allow_outside_style:
            return {
                "ok": False,
                "diagnostics": [{"path": "/palette", "code": "E_STYLE_PALETTE", "message": f"调色板 {normalized.get('palette')} 不在当前风格 palette_family 内", "hint": f"改用：{', '.join(sorted(allowed))}", "allowed": sorted(allowed)}],
                "warnings": resolved.get("warnings", []),
                "spec": normalized,
                "spec_hash": resolved.get("spec_hash", ""),
            }
        normalized.setdefault("style_id", project_style.get("id"))
        normalized.setdefault("style_hash", project_style.get("hash"))
    lid = logical_id
    if pid:
        if not lid:
            nm = str(normalized.get("name", "effect"))
            lid = f"vfx/{normalized.get('kind', 'ambient')}/{nm}"
        from ..art.export import valid_logical_id

        if not valid_logical_id(lid):
            return {
                "ok": False,
                "diagnostics": [{"path": "/logical_id", "code": "E_SCHEMA_PATTERN", "message": f"logical_id「{lid}」非法", "hint": "使用小写 snake_case 分段路径，如 vfx/hit/fireball_impact"}],
                "warnings": resolved.get("warnings", []),
            }
        normalized["logical_id"] = lid
        normalized["project_id"] = pid
    elif logical_id:
        from ..art.export import valid_logical_id

        if not valid_logical_id(logical_id):
            return {"ok": False, "diagnostics": [{"path": "/logical_id", "code": "E_SCHEMA_PATTERN", "message": f"logical_id「{logical_id}」非法", "hint": "使用小写 snake_case 分段路径，如 vfx/hit/fireball_impact"}], "warnings": []}
        normalized["logical_id"] = logical_id
        lid = logical_id

    # C-26 换皮：渲染前校验 local_asset 引用（只读引用，不复制用户素材）
    if any((l.get("atom") or {}).get("type") == "local_asset" for l in normalized.get("layers", [])):
        from ..patterns.swap import check_local_refs

        ref_errors, ref_warnings, _refs = check_local_refs(settings, normalized)
        resolved_warnings = list(resolved.get("warnings", [])) + ref_warnings
        if ref_errors:
            return {
                "ok": False,
                "diagnostics": ref_errors,
                "warnings": resolved_warnings,
                "spec": normalized,
                "spec_hash": resolved.get("spec_hash", ""),
            }
        resolved = {**resolved, "warnings": resolved_warnings}

    conn = db.connect(settings.db_path)
    try:
        palette = palettes[normalized["palette"]]
        recipe_info = resolved.get("recipe")
        asset = render_to_asset(settings, normalized, palettes, recipe_info=recipe_info)
        recipe_row = None
        if recipe_info and recipe_info.get("id"):
            from ..recipes import get_recipe

            recipe_row = get_recipe(recipe_info["id"])
        indexed = index_generated(settings, conn, asset, normalized, palette, recipe_row)
        if pid and lid:
            from ..project import _bump_asset_version

            _bump_asset_version(
                conn, pid, lid, asset["asset_id"], normalized.get("kind", "ambient"),
                normalized.get("title") or normalized.get("name", ""), "vfx",
                asset.get("spec_hash", ""), (project_style or {}).get("hash", normalized.get("style_hash", "")),
            )
        preview_path = Path(asset["files"]["preview"])
        preview_png_b64 = ""
        if preview_path.exists():
            preview_png_b64 = base64.b64encode(preview_path.read_bytes()).decode("ascii")
        abs_paths = {
            "dir": asset["files"]["dir"],
            "spritesheet": asset["files"]["spritesheet"],
            "metadata": asset["files"]["metadata"],
            "effect": asset["files"]["effect"],
            "preview": asset["files"]["preview"],
            "preview_path": asset["files"]["preview"],
            "frames_dir": asset["files"]["frames_dir"],
            "abs_path": asset["files"]["spritesheet"],
        }
        if asset["files"].get("parts_dir"):
            abs_paths["parts_dir"] = asset["files"]["parts_dir"]
        if asset["files"].get("audio_dir"):
            abs_paths["audio_dir"] = asset["files"]["audio_dir"]
        if asset["files"].get("license"):
            abs_paths["license"] = asset["files"]["license"]
        if asset["files"].get("godot_tres"):
            abs_paths["godot_tres"] = asset["files"]["godot_tres"]
        base = settings.base_url
        files = {
            "spritesheet": asset["files"]["rel_spritesheet"],
            "metadata": asset["files"]["rel_spritesheet"].replace("spritesheet.png", "metadata.json"),
            "preview_url": f"{base}/api/v1/assets/{asset['asset_id']}/preview",
            "spritesheet_url": f"{base}/api/v1/assets/{asset['asset_id']}/spritesheet",
            "player_url": f"{base}/api/v1/assets/{asset['asset_id']}/player.json",
            "export_url": f"{base}/api/v1/assets/{asset['asset_id']}/export?format=zip",
            "godot_export_url": f"{base}/api/v1/assets/{asset['asset_id']}/export?format=godot",
        }
        files.update(abs_paths)
        warnings = list(resolved.get("warnings", []))
        if asset.get("cached"):
            warnings.append({"path": "", "code": "W_CACHE_HIT", "message": "命中内容缓存，未重复渲染", "hint": ""})
        result = {
            "ok": True,
            "asset_id": asset["asset_id"],
            "spec_hash": asset["spec_hash"],
            "cached": bool(asset.get("cached")),
            "effect": {
                "name": normalized["name"],
                "title": normalized.get("title", ""),
                "kind": normalized["kind"],
                "palette_id": normalized["palette"],
                "frames": asset["frames"],
                "fps": asset["fps"],
                "loop": asset["loop"],
                "pivot": asset["pivot"],
                "anchors": asset["anchors"],
                "events": asset["events"],
                "canvas": normalized["canvas"],
                "scale": normalized["export"].get("scale", 1),
                "trim": bool(normalized["export"].get("trim", False)),
                "pattern": asset.get("pattern", ""),
                "element": asset.get("element", ""),
                "license": asset.get("license", "system"),
                "user_owned": bool(asset.get("user_owned")),
                "external_refs": asset.get("external_refs", []),
                "traits": asset.get("traits", []),
                "engine_hints": asset.get("engine_hints", {}),
                "act": asset.get("act") or normalized.get("act"),
                "parts": asset.get("parts", []),
                "parts_info": asset.get("parts_info", []),
                "audio": asset.get("audio", []),
                "license_id": asset.get("license_id", ""),
                "license_file": asset.get("license_file", "LICENSE.txt"),
                "godot_tres": asset.get("godot_tres", ""),
            },
            "files": files,
            "license": asset.get("license", normalized.get("license", "system")),
            "user_owned": bool(asset.get("user_owned")),
            "external_refs": asset.get("external_refs", []),
            "provenance": asset.get("provenance", {}),
            "source_asset_id": asset.get("source_asset_id", ""),
            "width": asset["width"],
            "height": asset["height"],
            "events": asset["events"],
            "act": asset.get("act") or normalized.get("act"),
            "pattern": asset.get("pattern", ""),
            "element": asset.get("element", ""),
            "license": asset.get("license", "system"),
            "user_owned": bool(asset.get("user_owned")),
            "external_refs": asset.get("external_refs", []),
            "parts": asset.get("parts", []),
            "parts_info": asset.get("parts_info", []),
            "audio": asset.get("audio", []),
            "license_id": asset.get("license_id", ""),
            "license_file": asset.get("license_file", "LICENSE.txt"),
            "godot_tres": asset.get("godot_tres", ""),
            "preview_path": files.get("preview_path", ""),
            "preview_png_b64": preview_png_b64,
            "engine_version": ENGINE_VERSION,
            "rel_path": indexed["rel_path"],
            "recipe": recipe_info,
            "warnings": warnings,
            "diagnostics": [],
            "next": f"需要下载导出包可调用 export_asset(asset_id='{asset['asset_id']}', format='zip')",
            "logical_id": lid or "",
            "project_id": pid or "",
            "domain": "vfx",
            "spec": normalized,
        }
        return result
    finally:
        conn.close()


def asset_dir_from_row(settings, row) -> Path:
    rel = row["rel_path"] or ""
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == "out":
        return Path(settings.out_dir) / parts[1] / parts[2]
    abs_path = row["abs_path"] or ""
    if abs_path:
        return Path(abs_path).parent
    raise ValueError("无法定位资产目录")


def export_asset(
    settings,
    asset_id: str,
    fmt: str = "zip",
    scale: int | None = None,
    trim: bool | None = None,
    *,
    target: str = "archive",
    project_id: str | None = None,
    logical_id: str | None = None,
    overwrite: str = "safe",
    dry_run: bool = False,
) -> dict:
    if target not in ("archive", "project"):
        allowed_t = ["archive", "project"]
        return {"ok": False, "error": {"code": "E_SCHEMA_ENUM", "message": f"未知导出目标「{target}」", "hint": f"可选：{', '.join(allowed_t)}", "retryable": False, "allowed": allowed_t}}
    if target == "project":
        from ..project import ProjectError, _bump_asset_version, _load_asset_payload, _resolve_project, export_project as export_project_service

        try:
            root, cfg, style = _resolve_project(settings, project_id)
        except ProjectError as exc:
            return exc.to_result()
        conn = db.connect(settings.db_path)
        try:
            row = conn.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                return {"ok": False, "error": {"code": "E_ASSET_NOT_FOUND", "message": f"资产「{asset_id}」不存在", "hint": "先 render_art / render_effect 获取 asset_id", "retryable": False}}
            if row["source"] != "generated":
                return {"ok": False, "error": {"code": "E_NOT_GENERATED", "message": "用户素材不支持项目资产导出", "hint": "仅 source=generated 的生成资产可导出", "retryable": False}}
            payload = _load_asset_payload(settings, conn, asset_id)
            if not payload:
                return {"ok": False, "error": {"code": "E_EXPORT_FAILED", "message": "资产文件缺失", "hint": "重新渲染该资产", "retryable": False}}
            spec = payload["spec"]
            kind = spec.get("kind") or row["kind"] or "art.icon"
            domain = row["domain"] or ("art" if str(kind).startswith("art.") else "vfx")
            if not logical_id:
                from ..art.export import default_logical_id

                logical_id = default_logical_id(spec) if domain == "art" else f"vfx/{kind}/{spec.get('name', 'effect')}"
            from ..art.export import valid_logical_id

            if not valid_logical_id(logical_id):
                return {"ok": False, "error": {"code": "E_SCHEMA_PATTERN", "message": f"logical_id「{logical_id}」非法", "hint": "使用小写 snake_case 分段路径", "path": "/logical_id", "retryable": False}}
            style_hash = payload["loom_meta"].get("style_hash") or row["style_hash"] or style.get("hash", "")
            _bump_asset_version(conn, cfg["project_id"], logical_id, asset_id, kind, spec.get("title") or spec.get("name", ""), domain, payload["loom_meta"].get("spec_hash", row["spec_hash"] or ""), style_hash)
            conn.execute("UPDATE fx_assets SET project_id=?, logical_id=? WHERE id=?", (cfg["project_id"], logical_id, asset_id))
            conn.commit()
        finally:
            conn.close()
        res = export_project_service(
            settings, project_id=cfg["project_id"], mode="incremental", dry_run=bool(dry_run),
            overwrite=overwrite, logical_ids=[logical_id], limit=20,
        )
        if res.get("ok"):
            res["target"] = "project"
            res["asset_id"] = asset_id
            res["logical_id"] = logical_id
            first = next((c for c in res.get("changes") or [] if c.get("logical_id") == logical_id), None)
            if first:
                res["path"] = first.get("path", "")
                res["res_path"] = f"res://{cfg.get('asset_root', 'assets/pixelloom')}/{first.get('path', '')}"
        return res
    allowed = ["zip", "spritesheet", "png_sequence", "godot"]
    if fmt not in allowed:
        return {
            "ok": False,
            "error": {
                "code": "E_SCHEMA_ENUM",
                "message": f"未知导出格式「{fmt}」",
                "hint": f"可选：{', '.join(allowed)}",
                "retryable": False,
                "allowed": allowed,
            },
        }
    conn = db.connect(settings.db_path)
    try:
        row = conn.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            # 资产扩展 v2 试点资产：直接从 factory_v2 目录打包（不修改源目录/不扣费）
            try:
                from ..expansion.service import export_pilot_asset

                pilot_export = export_pilot_asset(str(asset_id), fmt=fmt, scale=scale, trim=trim, settings=settings)
                if pilot_export is not None:
                    return pilot_export
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "error": {"code": "E_ASSET_NOT_FOUND", "message": f"资产「{asset_id}」不存在", "hint": "先用 search_assets 或 render_effect 获取 asset_id", "retryable": False}}
        if row["source"] != "generated":
            return {"ok": False, "error": {"code": "E_NOT_GENERATED", "message": "用户素材不支持特效导出", "hint": "只有 source=generated 的资产可以导出", "retryable": False}}
        try:
            asset_dir = asset_dir_from_row(settings, row)
            info = build_export_zip(asset_dir, fmt=fmt, scale=scale, trim=trim)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": {"code": "E_EXPORT_FAILED", "message": str(exc), "hint": "检查资产文件是否完整", "retryable": False}}
        base = settings.base_url
        q = [f"format={fmt}"]
        if scale is not None:
            q.append(f"scale={int(scale)}")
        if trim is not None:
            q.append(f"trim={'true' if trim else 'false'}")
        payload = {
            "ok": True,
            "asset_id": asset_id,
            "format": fmt,
            "scale": info["scale"],
            "trim": info["trim"],
            "trim_rect": info["trim_rect"],
            "filename": info["filename"],
            "zip_bytes": info["zip_bytes"],
            "entries": info["entries"],
            "manifest": info["manifest"],
            "pattern": info["manifest"].get("pattern", ""),
            "element": info["manifest"].get("element", ""),
            "license": info["manifest"].get("license", "system"),
            "user_owned": bool(info["manifest"].get("user_owned")),
            "external_refs": info["manifest"].get("external_refs", []),
            "copied_user_assets": False,
            "parts": info["manifest"].get("parts", []),
            "audio": info.get("audio", []),
            "godot_tres": info.get("godot_tres", ""),
            "license_id": info.get("license_id", ""),
            "license_file": info.get("license_file", "LICENSE.txt"),
            "download_url": f"{base}/api/v1/assets/{asset_id}/export?{'&'.join(q)}",
        }
        payload["abs_path"] = info["zip_path"]
        payload["zip_path"] = info["zip_path"]
        return payload
    finally:
        conn.close()


_SEARCH_COMPACT_KEYS = (
    "id", "name", "title", "source", "domain", "modality", "kind", "type", "category", "category_label",
    "effect_family", "family", "element", "style", "palette", "frames", "fps", "hero", "target",
    "attach_mode", "genres", "license", "preview_url", "score", "why", "logical_id", "project_id", "exported", "format",
)


def _compact_search_item(item: dict) -> dict:
    out = {k: item.get(k) for k in _SEARCH_COMPACT_KEYS if k in item and item.get(k) is not None}
    genres = out.get("genres")
    if isinstance(genres, list) and len(genres) > 6:
        out["genres"] = genres[:6]
    return out


def search_assets_service(settings, query: str = "", **filters) -> dict:
    from .. import asset_catalog

    conn = db.connect(settings.db_path)
    try:
        flt = dict(filters)
        compact = bool(flt.pop("compact", False))
        src = str(flt.get("source") or "").strip().lower()
        offset = max(0, int(flt.get("offset") or 0))
        limit = max(1, min(int(flt.get("limit") or 20), 100))
        exp_only = ("type", "family", "effect_family", "element", "genre", "target", "attach_mode", "style", "hero")
        # 语义过滤字段（target/family/type 等）只存在于扩展资产：传了这些过滤项就只检索扩展目录
        only_expansion = any(flt.get(k) is not None and flt.get(k) != "" for k in exp_only)
        include_db = src not in ("factory", "expansion") and not only_expansion
        include_factory = src in ("", "all", "factory") and not only_expansion and not any(flt.get(k) for k in ("pattern", "logical_id", "project_id"))
        factory_items: list[dict] = []
        if include_factory:
            factory_items = asset_catalog.search_factory_assets(
                query or "",
                kind=flt.get("kind"),
                palette=flt.get("palette"),
                source=src or None,
                modality=flt.get("modality"),
                domain=flt.get("domain"),
            )
        if include_db:
            db_flt = {k: v for k, v in flt.items() if k not in exp_only and k not in ("compact", "limit", "offset")}
            db_flt.update({"limit": min(offset + limit, 1000), "offset": 0})
            base = search_assets(settings, conn, query, **db_flt)
            db_items = list(base.get("results") or [])
            db_total = int(base.get("total") or 0)
        else:
            base = {"query": (query or "").strip(), "total": 0, "results": [], "terms": [], "approximate": False}
            db_items = []
            db_total = 0
        # 合并分页：DB → factory（旧 324/本地工厂）→ 扩展目录 3,240 套（含 locked/free）
        pre_total = db_total + len(factory_items)
        results: list[dict] = []
        if offset < db_total:
            results.extend(db_items[offset : offset + limit])
        if len(results) < limit:
            need = limit - len(results)
            f_start = max(0, offset - db_total)
            results.extend(factory_items[f_start : f_start + need])
        exp_total = 0
        want_exp = src in ("", "all", "factory", "expansion") and not any(flt.get(k) for k in ("pattern", "logical_id", "project_id"))
        if want_exp:
            exp_offset = max(0, offset - pre_total)
            exp_need = max(0, limit - len(results))
            try:
                from ..expansion.catalog import catalog_ready, search_expansion_page

                if catalog_ready():
                    exp_page, exp_total = search_expansion_page(
                        query or "",
                        type=flt.get("type"),
                        domain=flt.get("domain"),
                        kind=flt.get("kind"),
                        effect_family=flt.get("effect_family") or flt.get("family"),
                        family=flt.get("family"),
                        element=flt.get("element"),
                        genre=flt.get("genre"),
                        target=flt.get("target"),
                        attach_mode=flt.get("attach_mode"),
                        style=flt.get("style"),
                        hero=flt.get("hero"),
                        palette=flt.get("palette"),
                        modality=flt.get("modality"),
                        limit=exp_need,
                        offset=exp_offset,
                        settings=settings,
                    )
                    if exp_need > 0:
                        results.extend(exp_page[:exp_need])
            except Exception:  # noqa: BLE001
                exp_total = 0
        total = pre_total + exp_total
        res = {
            "query": base.get("query", (query or "").strip()),
            "total": total,
            "results": results,
            "terms": base.get("terms", []),
            "approximate": base.get("approximate", False),
            "offset": offset,
            "limit": limit,
            "count": len(results),
            "has_more": offset + len(results) < total,
        }
        # 标记已导出到项目 manifest/state 的资产
        try:
            exported: set[tuple[str, str]] = set()
            for prow in conn.execute("SELECT project_id, root FROM fx_projects").fetchall():
                sp = Path(prow["root"]) / ".pixelloom" / "export_state.json"
                if not sp.is_file():
                    continue
                try:
                    state = json.loads(sp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                for rel, info in (state.get("files") or {}).items():
                    lid = info.get("logical_id")
                    if lid:
                        exported.add((prow["project_id"], lid))
            for item in res.get("results", []):
                item["exported"] = bool(item.get("logical_id") and item.get("project_id") and (item.get("project_id"), item.get("logical_id")) in exported)
        except Exception:  # noqa: BLE001
            pass
        # 用户源可用性标记
        src_row = conn.execute("SELECT last_result_json FROM fx_sources WHERE id='src_library'").fetchone()
        if src_row:
            try:
                last = json.loads(src_row["last_result_json"] or "{}")
                res["user_source"] = last.get("user_source", "ok")
            except json.JSONDecodeError:
                res["user_source"] = "ok"
        else:
            res["user_source"] = "not_synced"
        if compact:
            res["results"] = [_compact_search_item(it) for it in res.get("results", [])]
            res["detail"] = "compact"
        else:
            res["detail"] = "full"
        return res
    finally:
        conn.close()


def sync_library_service(settings, force: bool = False) -> dict:
    conn = db.connect(settings.db_path)
    try:
        return sync_library(settings, conn, force=force)
    finally:
        conn.close()


def validate_service(settings, spec: dict, *, lint: bool = True) -> dict:
    palettes = load_palettes_for(settings)
    result = validate_spec(spec, palettes=palettes, settings=settings)
    warnings = list(result["warnings"])
    lint_stats = None
    if result["ok"] and lint:
        ns = result["spec"]
        is_art = ns.get("domain") == "art" or str(ns.get("kind", "")).startswith("art.")
        if is_art:
            from ..art.render import art_frame_stats, render_art_with_meta

            frames, art_meta = render_art_with_meta(ns, palettes)
            lint_stats = art_frame_stats(frames)
            lint_stats["colors"] = art_meta.get("colors", lint_stats.get("colors"))
            lint_stats["outline"] = art_meta.get("outline")
            if lint_stats.get("empty_frames"):
                warnings.append({"path": "", "code": "W_LINT_EMPTY_FRAME", "message": f"{lint_stats['empty_frames']} 帧为空白", "hint": "检查图层坐标或 at/duration"})
        else:
            resolver = None
            if any((l.get("atom") or {}).get("type") == "local_asset" for l in ns.get("layers", [])):
                from ..patterns.swap import make_local_resolver

                resolver = make_local_resolver(settings)
            frames = render_frames(ns, palettes, local_resolver=resolver)
            lint_stats = frame_stats(frames)
            warnings.extend(lint_frames(frames, ns))
    return {
        "ok": result["ok"],
        "normalized": result["spec"],
        "spec_hash": result["spec_hash"],
        "diagnostics": result["errors"],
        "warnings": warnings,
        "lint": lint_stats,
        "act": result["spec"].get("act") if isinstance(result.get("spec"), dict) else None,
    }


def _is_art_target(recipe_id: str | None, spec: dict | None) -> bool:
    from ..recipes import get_recipe
    if recipe_id is not None:
        rec = get_recipe(recipe_id)
        return bool(rec and (rec.get("domain") == "art" or str(rec.get("kind", "")).startswith("art.")))
    if isinstance(spec, dict):
        return spec.get("domain") == "art" or str(spec.get("kind", "")).startswith("art.")
    return False


def check_art_service(settings, *, recipe_id: str | None = None, slots: dict | None = None, spec: dict | None = None) -> dict:
    """美术资产质量门禁：compose_art → 美术校验 → 渲染统计（空帧/过曝/色数/边缘/接缝/确定性）。"""
    import time

    from ..art.render import render_art_with_meta
    from .art import _load_spec_hash, compose_art_service, resolve_style_for_art

    palettes = load_palettes_for(settings)
    if recipe_id is None and spec is None:
        diag = {"path": "", "code": "E_INPUT_MISSING", "message": "需要 recipe_id 或 spec 之一", "hint": '例如 {"recipe_id":"art_ui_panel_hud"}', "severity": "error"}
        return {"ok": False, "domain": "art", "diagnostics": [diag], "errors": [diag], "warnings": [], "checks": [], "act": None, "stats": None}
    composed = compose_art_service(settings, recipe_id=recipe_id, slots=slots, spec=spec, preview="none", allow_outside_style=True)
    base_fail = {
        "ok": False, "domain": "art", "mode": composed.get("mode", ""), "recipe": composed.get("recipe"),
        "diagnostics": list(composed.get("diagnostics", [])), "warnings": list(composed.get("warnings", [])),
        "checks": [_check := {"id": "validate", "status": "error", "message": "美术配方组合/校验失败"}], "act": None, "stats": None,
    }
    if not composed.get("ok"):
        base_fail["errors"] = base_fail["diagnostics"]
        return base_fail
    spec_hash = composed.get("spec_hash", "")
    normalized = _load_spec_hash(settings, spec_hash)
    if not normalized:
        diag = {"path": "", "code": "E_SPEC_HASH_UNKNOWN", "message": f"无法取回已组合的美术 spec：{spec_hash}", "hint": "重新调用 compose_art 或直接传入 spec", "severity": "error"}
        return {**base_fail, "diagnostics": [diag], "errors": [diag]}
    v = validate_spec(normalized, palettes=palettes, settings=settings)
    errors = list(v.get("errors", []))
    warnings = list(v.get("warnings", []))
    if not v.get("ok"):
        return {**base_fail, "ok": False, "errors": errors, "warnings": warnings, "diagnostics": errors, "spec_hash": spec_hash}
    normalized = v["spec"]
    _root, _cfg, style = resolve_style_for_art(settings)
    t0 = time.perf_counter()
    try:
        frames, art_meta = render_art_with_meta(normalized, palettes, style=style)
        frames2, _meta2 = render_art_with_meta(normalized, palettes, style=style)
    except Exception as exc:  # noqa: BLE001
        diag = {"path": "", "code": "E_CHECK_RENDER", "message": f"美术渲染失败：{exc.__class__.__name__}: {exc}", "hint": "检查美术图层与原子参数", "severity": "error"}
        return {**base_fail, "errors": [diag], "warnings": warnings, "diagnostics": [diag], "spec_hash": spec_hash}
    render_ms = (time.perf_counter() - t0) * 1000.0
    n_frames = len(frames)
    fs = frame_stats(frames)
    deterministic = len(frames) == len(frames2) and all(bool(np.array_equal(a, b)) for a, b in zip(frames, frames2))
    edge_max, edge_frames = 0, 0
    for fr in frames:
        alpha = fr[..., 3] > 0
        cnt = int(alpha[0, :].sum() + alpha[-1, :].sum() + alpha[:, 0].sum() + alpha[:, -1].sum())
        if cnt > 0:
            edge_frames += 1
        edge_max = max(edge_max, cnt)
    seam_vals = [t.get("seam_ratio") for t in (art_meta.get("tiles") or []) if isinstance(t, dict) and t.get("seam_ratio") is not None]
    seam_ratio = round(max(seam_vals), 4) if seam_vals else None
    kind = str(normalized.get("kind", ""))
    is_tileset = kind == "art.tileset"
    timing = normalized.get("timing") or {}
    effect = {"name": normalized.get("name", ""), "title": normalized.get("title", ""), "kind": kind, "pattern": normalized.get("pattern", ""), "frames": int(timing.get("frames", 0) or 0), "fps": timing.get("fps", 24), "loop": bool(timing.get("loop", False))}
    checks = [{"id": "validate", "status": "ok", "message": "美术 spec 校验通过"}]
    if not deterministic:
        diag = {"path": "", "code": "E_CHECK_NONDETERMINISTIC", "message": "同一美术 spec 两次渲染像素不一致", "hint": "检查是否使用了未受 seed 控制的随机源", "severity": "error"}
        errors.append(diag)
        checks.append({"id": "determinism", "status": "error", "message": "二次渲染结果不一致"})
    else:
        checks.append({"id": "determinism", "status": "ok", "message": "二次渲染逐像素一致"})
    if is_tileset:
        checks.append({"id": "edge", "status": "ok", "message": "地砖按 tileable 接缝检查"})
    elif edge_max >= 1:
        diag = {"path": "/canvas", "code": "W_CHECK_EDGE", "message": f"{edge_frames}/{n_frames} 帧有像素触及画布边缘（最多 {edge_max} 像素/帧），可能被裁切", "hint": "增大 canvas 或把图形往内收，留出 1–2px 安全边", "severity": "warning"}
        warnings.append(diag)
        checks.append({"id": "edge", "status": "warn", "message": f"{edge_frames} 帧触边，最多 {edge_max} 像素/帧"})
    else:
        checks.append({"id": "edge", "status": "ok", "message": "无边缘溢出"})
    empty = int(fs.get("empty_frames", 0))
    over = float(fs.get("overexposed_ratio", 0.0))
    if empty > 0 or over > 0:
        checks.append({"id": "frames", "status": "warn", "message": f"空帧 {empty}/{n_frames}，过曝帧比例 {over:.2f}"})
    else:
        checks.append({"id": "frames", "status": "ok", "message": f"{n_frames} 帧无空帧、无过曝"})
    colors = int(fs.get("colors", 0)); max_frame_colors = int(fs.get("max_frame_colors", 0))
    if colors > 6 or max_frame_colors > 6:
        checks.append({"id": "colors", "status": "warn", "message": f"整段 {colors} 色 / 单帧最多 {max_frame_colors} 色，超出 ≤6 色规格"})
    else:
        checks.append({"id": "colors", "status": "ok", "message": f"单帧最多 {max_frame_colors} 色（≤6）"})
    stats = {
        "frames": n_frames, "fps": effect["fps"], "render_ms": round(render_ms, 2),
        "ms_per_frame": round(render_ms / max(1, n_frames), 2), "colors": colors,
        "max_frame_colors": max_frame_colors, "empty_frames": empty, "overexposed_ratio": over,
        "edge_pixels_max": edge_max, "edge_frames": edge_frames, "tileable": is_tileset,
        "seam_ratio": seam_ratio, "deterministic": deterministic,
        "bytes": int(sum(fr.nbytes for fr in frames)),
    }
    out = {
        "ok": not errors, "domain": "art", "spec_hash": spec_hash, "mode": composed.get("mode", ""),
        "recipe": composed.get("recipe"), "effect": effect, "act": None, "checks": checks,
        "errors": errors, "warnings": warnings, "stats": stats, "art": composed.get("art") or art_meta.get("summary"),
    }
    return out


def check_effect_service(settings, *, recipe_id: str | None = None, slots: dict | None = None, spec: dict | None = None) -> dict:
    """质量门禁：compose → 校验 → 渲染检查（确定性/边缘/循环接缝/性能/act）。"""
    if _is_art_target(recipe_id, spec):
        return check_art_service(settings, recipe_id=recipe_id, slots=slots, spec=spec)
    palettes = load_palettes_for(settings)
    if recipe_id is None and spec is None:
        diag = {"path": "", "code": "E_INPUT_MISSING", "message": "需要 recipe_id 或 spec 之一", "hint": '例如 {"recipe_id":"hit_react_heavy","slots":{"power":0.6}}'}
        return {"ok": False, "diagnostics": [diag], "errors": [diag], "warnings": [], "checks": [], "act": None, "stats": None}
    composed = compose_effect(settings, recipe_id=recipe_id, slots=slots, spec=spec, preview=False, palettes=palettes, lint=False)
    if not composed.get("ok"):
        diags = list(composed.get("diagnostics", []))
        return {
            "ok": False,
            "mode": composed.get("mode", ""),
            "recipe": composed.get("recipe"),
            "diagnostics": diags,
            "errors": diags,
            "warnings": list(composed.get("warnings", [])),
            "checks": [],
            "act": None,
            "stats": None,
        }
    normalized = composed["spec"]
    resolver = None
    if any((l.get("atom") or {}).get("type") == "local_asset" for l in normalized.get("layers", [])):
        from ..patterns.swap import make_local_resolver

        resolver = make_local_resolver(settings)
    res = check_spec(normalized, palettes=palettes, settings=settings, local_resolver=resolver)
    res["mode"] = composed.get("mode", "")
    if composed.get("recipe"):
        res["recipe"] = composed["recipe"]
    return res


def act_timing_service(settings, *, recipe_id: str | None = None, slots: dict | None = None, spec: dict | None = None) -> dict:
    """返回特效的动作时序（windup/recovery/hits/targets）与 spec_hash。"""
    palettes = load_palettes_for(settings)
    if recipe_id is None and spec is None:
        diag = {"path": "", "code": "E_INPUT_MISSING", "message": "需要 recipe_id 或 spec 之一", "hint": '例如 {"recipe_id":"hit_react_heavy"}'}
        return {"ok": False, "diagnostics": [diag], "errors": [diag]}
    composed = compose_effect(settings, recipe_id=recipe_id, slots=slots, spec=spec, preview=False, palettes=palettes, lint=False)
    if not composed.get("ok"):
        return {"ok": False, "mode": composed.get("mode", ""), "diagnostics": list(composed.get("diagnostics", [])), "warnings": list(composed.get("warnings", []))}
    normalized = composed["spec"]
    out = {
        "ok": True,
        "mode": composed.get("mode", ""),
        "spec_hash": composed.get("spec_hash", ""),
        "act": normalized.get("act"),
        "effect": {
            "name": normalized.get("name", ""),
            "kind": normalized.get("kind", ""),
            "frames": normalized["timing"]["frames"],
            "fps": normalized["timing"]["fps"],
            "loop": bool(normalized["timing"].get("loop", False)),
        },
    }
    if composed.get("recipe"):
        out["recipe"] = composed["recipe"]
    return out


def palette_list_payload(*, intent=None, tag=None, element=None, detail=False, settings=None) -> list[dict]:
    from ..palettes import list_palettes, user_palette_dir

    extra = [user_palette_dir(settings)] if settings is not None else None
    return list_palettes(intent=intent, tag=tag, element=element, extra_dirs=extra, detail=detail)


def atoms_payload(atype: str | None = None, detail: str = "brief", domain: str | None = None) -> dict:
    from ..spec import ATOM_SPECS, model

    def atom_domain(name: str) -> str:
        return "art" if name in model.DOMAIN_ATOM_TYPES.get("art", ()) else "vfx"

    def brief(name: str, meta: dict) -> dict:
        required_fields = {k: v for k, v in meta["fields"].items() if v.get("required")}
        keys = ["count", "role", "speed", "radius", "life", "name", "rows", "x", "y", "w", "h", "points", "pattern", "ref", "text", "mirror", "role_light"]
        params = {k: {"type": meta["fields"][k]["type"], "default": meta["fields"][k].get("default"), "min": meta["fields"][k].get("min"), "max": meta["fields"][k].get("max"), "desc": meta["fields"][k]["desc"]} for k in keys if k in meta["fields"]}
        return {"type": name, "name": meta["name"], "domain": atom_domain(name), "intent": meta["intent"], "usage": meta["usage"], "key_params": params, "required_fields": list(required_fields.keys())}

    dom = (domain or "").lower()
    names = [k for k in ATOM_SPECS if not dom or dom == "all" or atom_domain(k) == dom]
    if atype:
        meta = ATOM_SPECS.get(atype)
        if not meta:
            return {"ok": False, "error": {"code": "E_ATOM_UNKNOWN", "message": f"未知原子类型「{atype}」", "hint": f"可选：{', '.join(ATOM_SPECS)}"}}
        if detail == "full":
            return {"ok": True, "atom": {"type": atype, "domain": atom_domain(atype), **meta}}
        return {"ok": True, "atom": brief(atype, meta)}
    if detail == "full":
        return {"atoms": [{"type": k, "domain": atom_domain(k), **ATOM_SPECS[k]} for k in names]}
    return {"atoms": [brief(k, ATOM_SPECS[k]) for k in names], "total": len(names), "hint": "detail=\"full\" 可查看完整参数表；原子颜色只能用角色名，颜色来自 palette。"}


def status_payload(settings, protocol: str = "") -> dict:
    conn = db.connect(settings.db_path)
    try:
        jobs = conn.execute("SELECT COUNT(*) AS n FROM fx_jobs WHERE status IN ('queued','running')").fetchone()["n"]
        assets = conn.execute("SELECT COUNT(*) AS n FROM fx_assets").fetchone()["n"]
    finally:
        conn.close()
    return {
        "product": "PixelLoom",
        "version": __version__,
        "engine_version": ENGINE_VERSION,
        "base_url": settings.base_url,
        "db": str(settings.db_path),
        "out_dir": str(settings.out_dir),
        "library_root": str(settings.library_root),
        "assets": assets,
        "active_jobs": jobs,
        "mcp_protocol": protocol or "2024-11-05",
        "palettes": len(load_palettes_for(settings)),
        "recipes": len(__import__("pixelloom.recipes", fromlist=["load_recipes"]).load_recipes()),
        "patterns": len(__import__("pixelloom.patterns", fromlist=["list_patterns"]).list_patterns()),
    }


# ---------------------------------------------------------------- P0 资产模式服务包装
def patterns_payload() -> list[dict]:
    from ..patterns import list_patterns

    return list_patterns()


def pattern_payload(pattern_id: str) -> dict | None:
    from ..patterns import get_pattern

    return get_pattern(pattern_id)


def element_themes_payload(settings=None) -> list[dict]:
    from ..patterns.element import list_element_themes

    return list_element_themes(load_palettes_for(settings))


def element_variants_service(
    settings,
    *,
    recipe_id: str,
    slots: dict | None = None,
    elements: list[str] | None = None,
    spec_patch: dict | None = None,
    render: bool = False,
    export_override: dict | None = None,
) -> dict:
    from ..patterns.element import compose_element_variants

    return compose_element_variants(
        settings,
        recipe_id=recipe_id,
        slots=slots,
        elements=elements,
        spec_patch=spec_patch,
        render=render,
        export_override=export_override,
    )


def inspect_swap_service(settings, *, asset_id: str | None = None, path: str | None = None) -> dict:
    from ..patterns.swap import inspect_user_asset

    return inspect_user_asset(settings, asset_id=asset_id, path=path)


def register_user_palette_service(
    settings,
    *,
    palette: dict | None = None,
    asset_id: str | None = None,
    palette_id: str | None = None,
    name: str | None = None,
    force: bool = False,
) -> dict:
    from ..patterns.swap import save_user_palette

    return save_user_palette(settings, palette=palette, asset_id=asset_id, palette_id=palette_id, name=name, force=force)


def list_user_palettes_service(settings) -> dict:
    from ..palettes import load_palettes_for
    from ..patterns.swap import list_user_palettes

    return {"user_palettes": list_user_palettes(settings), "all_palette_ids": sorted(load_palettes_for(settings).keys())}


def swap_user_asset_service(
    settings,
    *,
    user_asset: str | None = None,
    asset_id: str | None = None,
    recipe_id: str = "local_swap_hit",
    slots: dict | None = None,
    spec_patch: dict | None = None,
    preview: bool = True,
    lint: bool = True,
) -> dict:
    from ..patterns.swap import swap_user_asset

    return swap_user_asset(
        settings,
        user_asset=user_asset,
        asset_id=asset_id,
        recipe_id=recipe_id,
        slots=slots,
        spec_patch=spec_patch,
        preview=preview,
        lint=lint,
    )
