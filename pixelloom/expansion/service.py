"""Agent 调用面服务：search/describe/recommend/compose/apply_modifiers/render/export 的扩展实现。

全部返回结构化结果；错误包含 code / message / hint / allowed，方便 Agent 自行纠正后重试。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .. import ENGINE_VERSION
from ..art.export import default_logical_id, render_art_to_asset, valid_logical_id
from ..catalog import db, index_generated
from ..export import render_to_asset
from ..palettes import load_palettes, load_palettes_for
from ..spec import model
from ..style import DEFAULT_STYLE_ID, build_style
from . import EXPANSION_VERSION
from .catalog import (
    ASSETS_DIR,
    FACTORY_V2_DIR,
    asset_dir,
    describe_meta,
    get_asset,
    get_composite_recipe,
    load_catalog,
    meta_events,
    preview_file,
    recommend,
    search_expansion,
    semantic_summary,
    suggest_ids,
)
from .compose import (
    ComposeError,
    TARGET_FOR_KIND,
    TARGET_KINDS,
    attach_overlays,
    compose_frames,
    load_asset_frames,
    normalize_plan,
    render_target_base,
    resolve_attach_recipe,
)
from .modifiers import ModifierError, apply_modifiers, normalize_modifiers
from .render import make_preview


def _fail(code: str, message: str, hint: str = "", *, allowed: list | None = None, **extra) -> dict:
    err: dict[str, Any] = {"code": code, "message": message, "hint": hint, "retryable": False}
    if allowed:
        err["allowed"] = allowed
    err.update(extra)
    return {"ok": False, "error": err, "diagnostics": [{"path": "", "code": code, "message": message, "hint": hint}]}


def _preview_b64(frames: list[np.ndarray]) -> str:
    if not frames:
        return ""
    return base64.b64encode(make_preview(frames, keys=min(8, len(frames)), gap=2)).decode("ascii")


def _tokens_ok(*parts: Any) -> dict:
    return {"asset_count": len([p for p in parts if p])}


# ---------------------------------------------------------------- search/describe/recommend
def search_items(query: str = "", settings=None, **filters) -> list[dict]:
    """供 core.search_assets_service 合并的扩展资产条目（带语义字段）。"""
    limit = int(filters.get("limit") or 20)
    offset = int(filters.get("offset") or 0)
    return search_expansion(
        query,
        type=filters.get("type"),
        domain=filters.get("domain"),
        kind=filters.get("kind"),
        effect_family=filters.get("effect_family") or filters.get("family"),
        element=filters.get("element"),
        genre=filters.get("genre"),
        target=filters.get("target"),
        attach_mode=filters.get("attach_mode"),
        style=filters.get("style"),
        hero=filters.get("hero"),
        limit=limit,
        offset=offset,
        settings=settings,
    )


def describe_tool(asset_id: str, *, include_preview: bool = True, settings=None) -> dict:
    aid = str(asset_id or "").strip()
    meta = get_asset(aid)
    if meta is None:
        sug = suggest_ids(aid)
        return _fail("E_ASSET_UNKNOWN", f"未知资产「{aid}」", f"用 search_assets 或 recommend_assets 检索；相近 id：{', '.join(sug) or '无'}", allowed=sug, suggestions=sug)
    res = describe_meta(meta, include_preview=include_preview, settings=settings)
    res["params"] = meta.get("params")
    tips = [
        "params 中给出范围/默认值；apply_modifiers 会 clamp 越界参数并返回 W_MODIFIER_CLAMPED",
        "compatible_assets 可直接作为拼接候选；compatible_slots 表示可填槽位",
    ]
    if meta.get("type") == "overlay":
        tips.append(f'该资产 target={meta.get("target")}、attach_mode={meta.get("attach_mode")}；挂载渲染用 render_effect(asset_id="{aid}", target_kind=..., target_params=...)')
    res["tips"] = tips
    return res


def recommend_tool(scene: str = "", brief: str = "", *, domain: str | None = None, target: str | None = None, genre: str | None = None, element: str | None = None, limit: int = 8, settings=None) -> dict:
    if target and target not in ("ui", "text", "sprite", "screen", "environment"):
        return _fail("E_TARGET_UNKNOWN", f"未知 target「{target}」", "可选：ui / text / sprite / screen / environment", allowed=["ui", "text", "sprite", "screen", "environment"])
    return recommend(scene=scene, brief=brief, domain=domain, target=target, genre=genre, element=element, limit=limit, settings=settings)


# ---------------------------------------------------------------- compose
def _extract_composition(args: dict) -> dict:
    comp = args.get("composition") or args.get("plan") or {}
    if not isinstance(comp, dict):
        return {}
    return comp


def compose_tool(args: dict, settings=None) -> dict:
    """compose_effect / compose_art 的扩展实现（支持多资产拼接 + 目标挂载预览）。"""
    t0 = time.perf_counter()
    comp = _extract_composition(args)
    asset_ids = args.get("asset_ids") or comp.get("asset_ids")
    assets = args.get("assets") or comp.get("assets")
    layers = args.get("layers") or comp.get("layers")
    slots = args.get("slots") or comp.get("slots") or {}
    modifiers = args.get("modifiers") if args.get("modifiers") is not None else comp.get("modifiers")
    canvas = args.get("canvas") or comp.get("canvas")
    frames = args.get("frames") or comp.get("frames")
    fps = args.get("fps") or comp.get("fps")
    domain = args.get("domain") or comp.get("domain") or "vfx"
    recipe_id = args.get("recipe_id")
    target_kind = args.get("target_kind") or comp.get("target_kind")
    target_params = args.get("target_params") or comp.get("target_params") or {}
    preview = args.get("preview", True)

    try:
        recipe = get_composite_recipe(recipe_id) if recipe_id else None
        if recipe_id and recipe is None and get_asset(recipe_id) and not (asset_ids or assets or layers):
            asset_ids = [recipe_id]
            recipe_id = None
        # 挂载型 composition recipe：按 slots 解析 overlays，并合并目标/帧数/修改器默认值
        if recipe and (recipe.get("target_kind") or recipe.get("mode") == "attach") and not args.get("asset_id") and not asset_ids and not assets:
            comp_cfg = recipe.get("composition") or {}
            target_kind = target_kind or recipe.get("target_kind")
            target_params = {**(comp_cfg.get("target_params") or {}), **(target_params or {})}
            frames = frames or comp_cfg.get("frames")
            if modifiers is None:
                modifiers = comp_cfg.get("modifiers")
            layers = resolve_attach_recipe(recipe, slots)
            slots = {}
        if target_kind:
            overlays: list[dict] = []
            if args.get("asset_id"):
                overlays.append({"asset_id": args["asset_id"], "attach_mode": args.get("attach_mode"), "params": args.get("params")})
            if layers:
                for l in layers:
                    if isinstance(l, dict) and (l.get("asset_id") or l.get("id")):
                        overlays.append(l)
            for a in assets or []:
                overlays.append(a if isinstance(a, dict) else {"asset_id": a})
            for a in asset_ids or []:
                overlays.append({"asset_id": a})
            if not overlays:
                return _fail("E_ATTACH_EMPTY", "挂载组合没有特效", f'传入 asset_id 或 layers，例如 {{"asset_id":"..."}}；可选 target={target_kind}', allowed=TARGET_KINDS)
            frames_list, ainfo = attach_overlays(
                target_kind=target_kind,
                target_params=target_params,
                overlays=overlays,
                attach_mode=args.get("attach_mode"),
                params=args.get("params"),
                frames=frames,
                modifiers=modifiers,
                seed=int(args.get("seed", 0) or 0),
            )
            replay = {
                "target_kind": target_kind,
                "target_params": target_params,
                "layers": [{k: v for k, v in l.items() if k in ("asset_id", "param", "params", "attach_mode", "event", "blend", "opacity", "mask", "slot")} for l in overlays],
                "modifiers": ainfo.get("modifiers") or modifiers or [],
                "frames": len(frames_list),
            }
            if recipe_id:
                replay["recipe_id"] = recipe_id
            result: dict[str, Any] = {
                "ok": True,
                "mode": "attach",
                "target": ainfo["target"],
                "overlays": ainfo["overlays"],
                "canvas": {"width": ainfo["target"]["width"], "height": ainfo["target"]["height"]},
                "frames": len(frames_list),
                "fps": ainfo["fps"],
                "modifiers": ainfo.get("modifiers", []),
                "modifier_warnings": ainfo.get("modifier_warnings") or ainfo.get("attach_warnings") or [],
                "seed": ainfo.get("modifier_seed", ainfo.get("seed")),
                "attach_warnings": ainfo.get("attach_warnings") or [],
                "layers": [{k: ov[k] for k in ("asset_id", "family", "attach_mode", "blend", "opacity", "scale", "event_start", "slot")} for ov in ainfo["overlays"]],
                "replay": replay,
                "hints": [
                    f'render_effect(composition={json.dumps(replay, ensure_ascii=False)}) 可渲染并入库',
                    "apply_modifiers 可单独预览修改器；params 支持 attach_scale/attach_opacity/attach_offset_x/attach_offset_y/repeat/event_frame",
                ],
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "expansion_version": EXPANSION_VERSION,
            }
            if preview:
                result["preview_png_b64"] = _preview_b64(frames_list)
                result["preview_format"] = "strip_png_base64"
            return result

        plan = normalize_plan(
            asset_ids=asset_ids,
            assets=assets,
            layers=layers,
            slots=slots,
            recipe=recipe,
            canvas=canvas,
            frames=frames,
            fps=fps,
            domain=domain,
            modifiers=modifiers,
            seed=args.get("seed"),
        )
        frames_list, info = compose_frames(plan)
        replay = {
            "asset_ids": [l["asset_id"] for l in plan["layers"]],
            "layers": [
                {
                    "asset_id": l["asset_id"],
                    "blend": l["blend"],
                    "opacity": l["opacity"],
                    "mask": l["mask"],
                    "anchor": l["anchor"],
                    "target_anchor": l["target_anchor"],
                    "offset_frames": l["offset_frames"],
                    "align_event": l["align_event"],
                    "duration": l["duration"],
                    "scale": l["scale"],
                }
                for l in plan["layers"]
            ],
            "slots": plan["slots"],
            "canvas": plan["canvas"],
            "frames": plan["frames"],
            "fps": plan["fps"],
            "domain": plan["domain"],
            "modifiers": plan["modifiers"],
        }
        asset_summaries = []
        for aid in dict.fromkeys(l["asset_id"] for l in plan["layers"]):
            m = get_asset(aid)
            if m:
                asset_summaries.append({"id": aid, "title": m.get("title"), "type": m["type"], "effect_family": m["effect_family"], "element": m["element"], "target": m.get("target"), "attach_mode": m.get("attach_mode"), "blend_mode": m.get("blend_mode"), "frames": m["frames"]})
        result = {
            "ok": True,
            "mode": "compose",
            "domain": plan["domain"],
            "canvas": plan["canvas"],
            "frames": len(frames_list),
            "fps": plan["fps"],
            "layers": info["layers"],
            "slots": plan["slots"],
            "modifiers": info.get("modifiers", []),
            "modifier_warnings": info.get("modifier_warnings") or plan.get("modifier_warnings") or [],
            "seed": info.get("modifier_seed", plan["seed"]),
            "base_seed": plan["seed"],
            "impact_frame": plan["impact_frame"],
            "assets": asset_summaries,
            "replay": replay,
            "hints": [
                f'render_effect(composition={json.dumps(replay, ensure_ascii=False)}) 可渲染并入库',
                "layers 支持 blend(normal/add/multiply/screen)、mask(circle/ellipse/diamond/rect/left_half/... /{type,...})、anchor/target_anchor、align_event/offset_frames、opacity、scale",
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "expansion_version": EXPANSION_VERSION,
        }
        if preview:
            result["preview_png_b64"] = _preview_b64(frames_list)
            result["preview_format"] = "strip_png_base64"
        return result
    except ComposeError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except ModifierError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except Exception as exc:  # noqa: BLE001
        return _fail("E_COMPOSE_FAILED", f"{type(exc).__name__}: {exc}", "检查 asset_ids / layers / modifiers 参数；可先调用 recommend_assets")


# ---------------------------------------------------------------- apply_modifiers
def apply_modifiers_tool(args: dict, settings=None) -> dict:
    """校验 + clamp + 应用到试点资产/组合/挂载，返回预览与确定性 seed。"""
    t0 = time.perf_counter()
    try:
        modifiers = args.get("modifiers")
        if modifiers is None:
            return _fail("E_MODIFIER_MISSING", "缺少 modifiers", '例如 [{"type":"glow","strength":0.6,"radius":2},{"type":"color_shift","hue":30}]', allowed=["scale", "rotate", "flip", "wave", "stretch", "squash", "shake", "wind", "intensity", "glow", "trail", "color_shift", "frame_hold", "interpolate", "decimate"])
        comp = _extract_composition(args)
        recipe_id = args.get("recipe_id") or comp.get("recipe_id")
        recipe = get_composite_recipe(recipe_id) if recipe_id else None
        # 目标来源：args 优先，其次 composition（composition 为可选包装，可与 layers/asset_ids 二选一或同时提供）
        asset_id = args.get("asset_id") or comp.get("asset_id")
        target_kind = args.get("target_kind") or comp.get("target_kind")
        raw_layers = args.get("layers")
        if raw_layers is None:
            raw_layers = comp.get("layers")
        if raw_layers is None and isinstance(comp.get("assets"), list):
            raw_layers = comp.get("assets")
        raw_asset_ids = args.get("asset_ids")
        if raw_asset_ids is None:
            raw_asset_ids = comp.get("asset_ids")
        layers = raw_layers if isinstance(raw_layers, list) else None
        asset_ids = raw_asset_ids if isinstance(raw_asset_ids, list) else None
        base_frames: list[np.ndarray]
        meta = None
        base_seed = int(args.get("seed", comp.get("seed", 0)) or 0)
        info: dict[str, Any] = {}
        if target_kind:
            overlays = [{"asset_id": asset_id, "attach_mode": args.get("attach_mode") or comp.get("attach_mode"), "params": args.get("params") or comp.get("params")}] if asset_id else (layers or [])
            base_frames, ainfo = attach_overlays(target_kind=target_kind, target_params=args.get("target_params") or comp.get("target_params") or {}, overlays=overlays, modifiers=None)
            base_seed = int(args.get("seed", ainfo["seed"]) or 0)
            info["target"] = ainfo["target"]
            info["overlays"] = ainfo["overlays"]
            meta = get_asset(asset_id) if asset_id else None
        elif asset_id:
            meta = get_asset(asset_id)
            if meta is None:
                sug = suggest_ids(asset_id)
                return _fail("E_ASSET_UNKNOWN", f"未知资产「{asset_id}」", f"用 search_assets 检索；相近 id：{', '.join(sug) or '无'}", allowed=sug, suggestions=sug)
            base_frames = load_asset_frames(asset_id)
            base_seed = int(args.get("seed", meta.get("seed", 0)) or 0)
        elif asset_ids or layers:
            if layers:
                bad_layers = [i for i, it in enumerate(layers) if not ((isinstance(it, str) and it.strip()) or (isinstance(it, dict) and (it.get("asset_id") or it.get("id") or it.get("recipe_id"))))]
                if bad_layers:
                    return _fail(
                        "E_MODIFIER_TARGET_MISSING",
                        f"缺少目标层资产：layers[{bad_layers[0]}] 未提供 asset_id（共 {len(bad_layers)} 层无效）",
                        '目标层写法：layers=[{"asset_id":"fxv2_...","at":0}]；或改用 asset_ids=["fxv2_..."] / asset_id="fxv2_..."',
                        missing="layer_asset",
                        bad_layers=bad_layers,
                    )
            elif asset_ids is not None and len(asset_ids) == 0:
                return _fail(
                    "E_MODIFIER_TARGET_MISSING",
                    "缺少目标资产：asset_ids 为空数组",
                    '提供至少一个目标资产，例如 asset_ids=["fxv2_..."] 或 asset_id="fxv2_..."；或提供目标层 layers=[{"asset_id":"fxv2_..."}]',
                    missing="target_asset",
                )
            plan = normalize_plan(
                asset_ids=asset_ids or comp.get("asset_ids"),
                layers=layers or comp.get("layers") or comp.get("assets"),
                slots=args.get("slots") or comp.get("slots") or {},
                recipe=recipe,
                canvas=args.get("canvas") or comp.get("canvas"),
                frames=args.get("frames") or comp.get("frames"),
                fps=args.get("fps") or comp.get("fps"),
                domain=args.get("domain") or comp.get("domain"),
                modifiers=None,
                seed=args.get("seed", comp.get("seed")),
            )
            base_frames, info = compose_frames(plan, apply_mods=False)
            base_seed = plan["seed"]
        else:
            if raw_asset_ids is not None and isinstance(raw_asset_ids, list) and len(raw_asset_ids) == 0:
                msg, hint, missing = (
                    "缺少目标资产：asset_ids 为空数组",
                    '提供至少一个目标资产，例如 asset_ids=["fxv2_..."] 或 asset_id="fxv2_..."；或提供目标层 layers=[{"asset_id":"fxv2_..."}]',
                    "target_asset",
                )
            elif raw_layers is not None and isinstance(raw_layers, list) and len(raw_layers) == 0:
                msg, hint, missing = (
                    "缺少目标层：layers 为空数组（也没有 asset_id/asset_ids）",
                    '提供目标层 layers=[{"asset_id":"fxv2_..."}]，或直接提供目标资产 asset_id="fxv2_..." / asset_ids=["fxv2_..."]',
                    "target_layer",
                )
            else:
                msg, hint, missing = (
                    "缺少修改器目标：未提供目标资产（asset_id/asset_ids）或目标层（layers），也未提供 target_kind",
                    '仅传 composition 时请在 composition 内提供 asset_ids 或 layers（如 {"composition":{"asset_ids":["fxv2_..."]}}）；也可直接传 asset_id="fxv2_..."、layers=[{"asset_id":"fxv2_..."}] 或 target_kind="ui"',
                    "target",
                )
            return _fail("E_MODIFIER_TARGET_MISSING", msg, hint, missing=missing)
        out_frames, mi = apply_modifiers(base_frames, modifiers, base_seed=base_seed, events=meta_events(meta) if meta else info.get("events") or [])
        result: dict[str, Any] = {
            "ok": True,
            "asset_id": asset_id,
            "modifiers": mi["modifiers"],
            "warnings": mi["warnings"],
            "seed": mi["seed"],
            "base_seed": base_seed,
            "applied": mi["applied"],
            "input_frames": len(base_frames),
            "output_frames": len(out_frames),
            "colors": mi["colors"],
            "canvas": {"width": int(out_frames[0].shape[1]), "height": int(out_frames[0].shape[0])} if out_frames else info.get("canvas"),
            "deterministic": True,
            "notes": [
                "缩放/旋转/拉伸/挤压/波浪均为最近邻采样，不引入新颜色",
                "加强类修改器输出仍保持 ≤ 原始色数（色表变换后吸附）",
                "越界参数已 clamp 并返回 W_MODIFIER_CLAMPED，可据此修正后重试",
            ],
            "hints": [
                f'渲染并用修改器：render_effect(asset_id="{asset_id or ""}", modifiers={json.dumps(mi["modifiers"], ensure_ascii=False)})',
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        if info.get("overlays"):
            result["overlays"] = info["overlays"]
            result["target"] = info.get("target")
        if args.get("preview", True):
            result["preview_png_b64"] = _preview_b64(out_frames)
            result["preview_format"] = "strip_png_base64"
        return result
    except ModifierError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except ComposeError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except Exception as exc:  # noqa: BLE001
        return _fail("E_MODIFIER_APPLY_FAILED", f"{type(exc).__name__}: {exc}", "检查 asset_id 与 modifiers 参数")


# ---------------------------------------------------------------- render
def _synthetic_spec(*, name: str, title: str, kind: str, domain: str, palette: str, frames: int, width: int, height: int, fps: float, seed: int, element: str = "", events: list[dict] | None = None, description: str = "", hints: dict | None = None) -> dict:
    n = max(1, int(frames))
    cw, ch = max(16, int(width)), max(16, int(height))
    cx, cy = cw // 2, ch // 2
    impact = max(1, min(n - 1, int(round(n * 0.25)))) if n > 1 else 0
    layer_atom = {"type": "glow", "radius": max(2.0, min(cw, ch) * 0.1), "intensity": 0.1, "falloff": "quad", "pulse": "steady", "role": "hot"}
    raw = {
        "spec_version": 1,
        "name": name,
        "title": title or name,
        "kind": kind,
        "domain": domain,
        "description": description or title or name,
        "tags": ["expansion", "composite"],
        "canvas": {"width": cw, "height": ch, "scale": 1},
        "timing": {"fps": float(fps), "frames": n, "loop": False},
        "pivot": {"x": cx, "y": cy},
        "anchors": {"origin": {"x": cx, "y": cy}, "target": {"x": cx, "y": cy}},
        "palette": palette,
        "seed": int(seed),
        "events": events or [{"name": "impact", "frame": impact}],
        "layers": [{"id": "composite", "at": 0, "duration": n, "origin": "pivot", "blend": "normal", "opacity": 1, "angle_deg": 0, "atom": layer_atom}],
        "triggers": [],
        "element": element,
        "engine_hints": {"body": "composite", **(hints or {})},
        "export": {"formats": ["spritesheet", "png_sequence"], "trim": False, "metadata": "pixelloom", "padding": 0, "outline": "none"},
    }
    if domain == "art":
        raw["art"] = {"quality": "final", "usage": "composite"}
        raw["post"] = {"outline": "none", "shade": False}
        raw["authored"] = {"glyph": "composite", "blocks": []}
    return raw


def _write_and_index(settings, normalized: dict, palettes: dict, frames_list: list[np.ndarray], *, logical_id: str = "", project_id: str = "") -> dict:
    domain = "art" if normalized.get("domain") == "art" or str(normalized.get("kind", "")).startswith("art.") else "vfx"
    palette = palettes.get(normalized.get("palette", "fire_ember"))
    if palette is None:
        raise ComposeError("E_PALETTE_UNKNOWN", f"调色板「{normalized.get('palette')}」不存在", f"可选：{', '.join(sorted(palettes))}", sorted(palettes))
    if domain == "art":
        style = build_style(DEFAULT_STYLE_ID, None, palettes)
        lid = logical_id or default_logical_id(normalized)
        if not valid_logical_id(lid):
            lid = f"art/composite/{normalized.get('name', 'asset')}"
            lid = lid if valid_logical_id(lid) else default_logical_id(normalized)
        asset = render_art_to_asset(settings, normalized, palettes, style=style, frames=frames_list, art_meta=normalized.get("art") or {"quality": "final", "usage": "composite"}, logical_id=lid, project_id=project_id)
        recipe_info = None
    else:
        asset = render_to_asset(settings, normalized, palettes, frames=frames_list, recipe_info=None)
        lid = logical_id or ""
        recipe_info = None
    conn = db.connect(settings.db_path)
    try:
        indexed = index_generated(settings, conn, asset, normalized, palette, recipe_info)
    finally:
        conn.close()
    return {"asset": asset, "indexed": indexed, "domain": domain, "logical_id": lid}


def render_tool(settings, args: dict) -> dict:
    """render_effect / render_art 的扩展实现：支持试点资产、拼接、挂载、修改器。"""
    t0 = time.perf_counter()
    palettes = load_palettes_for(settings)
    comp = _extract_composition(args)
    asset_id = args.get("asset_id") or comp.get("asset_id")
    asset_ids = args.get("asset_ids") or comp.get("asset_ids")
    assets = args.get("assets") or comp.get("assets")
    layers = args.get("layers") or comp.get("layers")
    slots = args.get("slots") or comp.get("slots") or {}
    modifiers = args.get("modifiers") if args.get("modifiers") is not None else comp.get("modifiers")
    canvas = args.get("canvas") or comp.get("canvas")
    frames_arg = args.get("frames") or comp.get("frames")
    fps_arg = args.get("fps") or comp.get("fps")
    domain_arg = args.get("domain") or comp.get("domain")
    recipe_id = args.get("recipe_id")
    target_kind = args.get("target_kind") or comp.get("target_kind")
    target_params = args.get("target_params") or comp.get("target_params") or {}
    attach_mode = args.get("attach_mode")
    params = args.get("params")
    logical_id = str(args.get("logical_id") or "")
    seed_arg = args.get("seed")
    try:
        warnings: list[dict] = []
        layers_info: list[dict] = []
        overlays_info: list[dict] = []
        target_info = None
        events = None
        recipe_meta = get_composite_recipe(recipe_id) if recipe_id else None
        # 挂载型 composition recipe：解析 slots 为 overlays，并合并默认 target_params/frames/modifiers
        if recipe_meta and (recipe_meta.get("target_kind") or recipe_meta.get("mode") == "attach") and not asset_id and not asset_ids and not assets and not layers:
            comp_cfg = recipe_meta.get("composition") or {}
            target_kind = target_kind or recipe_meta.get("target_kind")
            target_params = {**(comp_cfg.get("target_params") or {}), **(target_params or {})}
            frames_arg = frames_arg or comp_cfg.get("frames")
            if modifiers is None:
                modifiers = comp_cfg.get("modifiers")
            layers = resolve_attach_recipe(recipe_meta, slots)
            slots = {}
        if target_kind:
            overlays: list[dict] = []
            if asset_id:
                overlays.append({"asset_id": asset_id, "attach_mode": attach_mode, "params": params})
            if layers:
                for l in layers:
                    if isinstance(l, dict) and l.get("asset_id"):
                        overlays.append(l)
                    elif isinstance(l, str):
                        overlays.append({"asset_id": l})
            for a in assets or []:
                overlays.append(a if isinstance(a, dict) else {"asset_id": a})
            for a in asset_ids or []:
                overlays.append({"asset_id": a})
            frames_list, ainfo = attach_overlays(target_kind=target_kind, target_params=target_params, overlays=overlays, attach_mode=attach_mode, params=params, frames=frames_arg, modifiers=modifiers, seed=int(seed_arg if seed_arg is not None else 0))
            warnings.extend(ainfo.get("modifier_warnings") or [])
            warnings.extend(ainfo.get("attach_warnings") or [])
            overlays_info = ainfo["overlays"]
            target_info = ainfo["target"]
            base_meta = get_asset(overlays[0]["asset_id"])
            domain = "vfx"
            kind = base_meta.get("kind", "ui") if base_meta else "ui"
            palette = base_meta.get("palette", "pal_ui_neutral") if base_meta else "pal_ui_neutral"
            element = base_meta.get("element", "neutral") if base_meta else "neutral"
            W, H = target_info["width"], target_info["height"]
            ev_frame = max(1, min(len(frames_list) - 1, int(overlays_info[0].get("event_start", 0) or len(frames_list) // 4))) if len(frames_list) > 1 else 0
            events = [{"name": "impact", "frame": ev_frame}]
            fps_val = 24.0
            name = logical_id or f"attach_{target_kind}_{overlays_info[0]['asset_id']}"
            title = f"挂载 {target_kind} · " + " + ".join(o["asset_id"] for o in overlays_info)
            seed_val = int(ainfo.get("modifier_seed", ainfo.get("seed", 0)) or 0)
            spec_raw = _synthetic_spec(name=name, title=title, kind=kind, domain="vfx", palette=palette, frames=len(frames_list), width=W, height=H, fps=fps_val, seed=seed_val, element=element, events=events, description=f"挂载目标 {target_kind}，特效 {[o['asset_id'] for o in overlays_info]}", hints={"source_assets": [o["asset_id"] for o in overlays_info], "target_kind": target_kind, "attach_mode": overlays_info[0].get("attach_mode")})
            layers_info = [{"asset_id": o["asset_id"], "attach_mode": o["attach_mode"], "blend": o["blend"], "opacity": o["opacity"], "scale": o["scale"], "slot": o.get("slot")} for o in overlays_info]
        elif recipe_id and get_composite_recipe(recipe_id) is None and get_asset(recipe_id) is None and (FACTORY_V2_DIR / "recipes" / f"{recipe_id}.json").is_file():
            # 直接用试点 recipes/<id>.json（与现有食谱格式兼容）
            rec = json.loads((FACTORY_V2_DIR / "recipes" / f"{recipe_id}.json").read_text(encoding="utf-8"))
            from ..compose import compose_recipe as _compose_recipe
            from ..recipes import get_recipe as _get_recipe
            from ..spec.validate import validate_spec

            raw_spec = None
            try:
                composed = _compose_recipe(rec, slots or {})
                raw_spec = composed.get("spec") or composed.get("template") if isinstance(composed, dict) else None
            except Exception:  # noqa: BLE001
                raw_spec = None
            if raw_spec is None:
                tpl = json.loads(json.dumps(rec.get("template") or {}, ensure_ascii=False).replace('"${palette}"', json.dumps(slots.get("palette", rec["slots"]["palette"]["default"]))).replace('"${seed}"', str(int(slots.get("seed", rec["slots"]["seed"]["default"])))))
                raw_spec = tpl
            res_v = validate_spec(raw_spec, palettes=palettes, settings=settings)
            if not res_v.get("ok"):
                return {"ok": False, "error": {"code": "E_SPEC_INVALID", "message": "试点 recipe 校验失败", "hint": "; ".join(e.get("message", "") for e in res_v.get("errors", [])[:3]), "retryable": False}, "diagnostics": res_v.get("errors", [])}
            normalized_base = res_v["spec"]
            from ..art.render import render_art_with_meta
            from ..render.pipeline import render_frames
            from ..render.colorize import limited_palette, snap_frames_to_palette

            if normalized_base.get("domain") == "art":
                base_frames, _am = render_art_with_meta(normalized_base, palettes)
            else:
                base_frames = render_frames(normalized_base, palettes)
            pal_obj = palettes[normalized_base["palette"]]
            base_frames = snap_frames_to_palette(base_frames, limited_palette(pal_obj, 6))
            if modifiers:
                base_frames, mi = apply_modifiers(base_frames, modifiers, base_seed=int(seed_arg if seed_arg is not None else normalized_base.get("seed", 0)), events=normalized_base.get("events") or [])
                warnings.extend(mi["warnings"])
            frames_list = base_frames
            W, H = frames_list[0].shape[1], frames_list[0].shape[0]
            meta0 = None
            base_meta = None
            domain = "art" if normalized_base.get("domain") == "art" else "vfx"
            base_events = normalized_base.get("events") or []
            impact_src = next((int(e.get("frame", 0)) for e in base_events if e.get("name") == "impact"), len(frames_list) // 4)
            impact_new = max(1, min(len(frames_list) - 1, impact_src)) if len(frames_list) > 1 else 0
            spec_raw = _synthetic_spec(
                name=normalized_base.get("name") or recipe_id,
                title=normalized_base.get("title") or recipe_id,
                kind=normalized_base["kind"],
                domain=domain,
                palette=normalized_base["palette"],
                frames=len(frames_list),
                width=W,
                height=H,
                fps=float(normalized_base.get("timing", {}).get("fps", 24)),
                seed=int(seed_arg if seed_arg is not None else normalized_base.get("seed", 0)),
                element=normalized_base.get("element", ""),
                events=[{"name": "impact", "frame": impact_new}],
                description=normalized_base.get("description", ""),
            )
            layers_info = [{"asset_id": recipe_id, "family": normalized_base.get("engine_hints", {}).get("body", normalized_base["kind"]), "blend": "normal", "opacity": 1.0}]
            palette = normalized_base["palette"]
            element = normalized_base.get("element", "")
            base_meta = {"palette": palette, "element": element}
            kind = normalized_base["kind"]
        else:
            recipe = get_composite_recipe(recipe_id) if recipe_id else None
            if recipe_id and recipe is None and get_asset(recipe_id) and not (asset_ids or assets or layers or asset_id):
                asset_id = recipe_id
            plan = normalize_plan(
                asset_ids=([asset_id] if asset_id else None) or asset_ids,
                assets=assets,
                layers=layers,
                slots=slots,
                recipe=recipe,
                canvas=canvas,
                frames=frames_arg,
                fps=fps_arg,
                domain=domain_arg or ("art" if (recipe or {}).get("domain") == "art" else None),
                modifiers=modifiers,
                seed=seed_arg,
            )
            if modifiers and plan["modifiers"]:
                pass
            frames_list, info = compose_frames(plan)
            warnings.extend(info.get("modifier_warnings") or [])
            layers_info = info["layers"]
            first_meta = get_asset(plan["layers"][0]["asset_id"])
            domain = "art" if plan["domain"] == "art" or str((recipe or {}).get("kind", "")).startswith("art.") or frames_list[0].shape[0] == frames_list[0].shape[1] and first_meta and first_meta["type"] == "art" and plan["domain"] == "art" else "vfx"
            if plan["domain"] == "art" or (first_meta and first_meta["type"] == "art" and all((get_asset(l["asset_id"]) or {}).get("type") == "art" for l in plan["layers"])):
                domain = "art"
            kind = (recipe or {}).get("kind") or (first_meta or {}).get("kind", "explosion")
            palette = first_meta.get("palette", "fire_ember") if first_meta else "fire_ember"
            element = first_meta.get("element", "") if first_meta else ""
            W, H = frames_list[0].shape[1], frames_list[0].shape[0]
            fps_val = float(plan.get("fps") or 24)
            seed_val = int(info.get("modifier_seed", plan["seed"]))
            name = logical_id or f"composite_{plan['layers'][0]['asset_id']}_{plan['seed'] % 100000}"
            title = " + ".join(dict.fromkeys(l["asset_id"] for l in plan["layers"]))
            events = [{"name": "impact", "frame": plan["impact_frame"]}]
            spec_raw = _synthetic_spec(name=name, title=title, kind=kind, domain=domain, palette=palette, frames=len(frames_list), width=W, height=H, fps=fps_val, seed=seed_val, element=element, events=events, description=f"组合资产：{title}", hints={"source_assets": [l["asset_id"] for l in plan["layers"]], "domain": domain})
        # 归一化并落盘入库
        normalized = model.normalize(spec_raw)
        normalized["timing"]["frames"] = len(frames_list)
        normalized["canvas"]["width"] = int(frames_list[0].shape[1])
        normalized["canvas"]["height"] = int(frames_list[0].shape[0])
        normalized["timing"]["fps"] = float(fps_val if "fps_val" in locals() else normalized["timing"].get("fps", 24))
        if not logical_id:
            logical_id = ""
        wrote = _write_and_index(settings, normalized, palettes, frames_list, logical_id=logical_id, project_id=str(args.get("project_id") or ""))
        asset = wrote["asset"]
        preview_path = Path(asset["files"]["preview"])
        preview_b64 = base64.b64encode(preview_path.read_bytes()).decode("ascii") if preview_path.exists() else _preview_b64(frames_list)
        result: dict[str, Any] = {
            "ok": True,
            "asset_id": asset["asset_id"],
            "cached": bool(asset.get("cached")),
            "domain": wrote["domain"],
            "kind": normalized["kind"],
            "frames": len(frames_list),
            "fps": normalized["timing"]["fps"],
            "canvas": normalized["canvas"],
            "warnings": warnings,
            "layers": layers_info,
            "logical_id": logical_id,
            "expanded": {"asset_json": f"factory_v2/assets/{asset_id}/asset.json"} if asset_id and get_asset(asset_id) else None,
            "preview_png_b64": preview_b64,
            "preview_format": "png_base64",
            "files": {
                "dir": asset["files"]["dir"],
                "spritesheet": asset["files"]["spritesheet"],
                "preview": asset["files"]["preview"],
                "metadata": asset["files"]["metadata"],
                "frames_dir": asset["files"]["frames_dir"],
            },
            "rel_path": wrote["indexed"].get("rel_path", ""),
            "next": f"export_asset(asset_id=\"{asset['asset_id']}\", format=\"zip\")",
            "hints": [
                f'export_asset(asset_id="{asset["asset_id"]}", format="zip") 导出 zip',
                "该结果已写入 DB 与 out_dir，兼容现有 preview/export/player 接口",
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "expansion_version": EXPANSION_VERSION,
        }
        if target_info:
            result["target"] = target_info
            result["overlays"] = overlays_info
        if "plan" in locals():
            result["composition"] = {
                "canvas": plan["canvas"],
                "frames": plan["frames"],
                "fps": plan["fps"],
                "impact_frame": plan["impact_frame"],
                "seed": plan["seed"],
                "modifier_seed": plan["modifier_seed"],
                "layers": plan["layers"],
                "modifiers": info.get("modifiers", []),
            }
        return result
    except ComposeError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except ModifierError as exc:
        return _fail(exc.code, exc.message, exc.hint, allowed=exc.allowed)
    except Exception as exc:  # noqa: BLE001
        return _fail("E_RENDER_FAILED", f"{type(exc).__name__}: {exc}", "检查资产/组合/修改器参数；可先用 compose_effect 或 apply_modifiers 预览")


# ---------------------------------------------------------------- pilot asset export
def export_pilot_asset(asset_id: str, fmt: str = "zip", *, scale: int | None = None, trim: bool | None = None, settings=None) -> dict | None:
    """试点资产直接从 factory_v2/assets/<id> 打包 zip（不改写源目录）。"""
    meta = get_asset(asset_id)
    if meta is None:
        return None
    if fmt not in ("zip", "spritesheet", "png_sequence", "godot"):
        return {"ok": False, "error": {"code": "E_SCHEMA_ENUM", "message": f"未知导出格式「{fmt}」", "hint": "可选：zip, spritesheet, png_sequence, godot", "retryable": False, "allowed": ["zip", "spritesheet", "png_sequence", "godot"]}}
    d = asset_dir(asset_id)
    if d is None:
        return {"ok": False, "error": {"code": "E_EXPORT_FAILED", "message": "试点资产目录缺失", "hint": "重新运行试点管线", "retryable": False}}
    out_dir = (Path(settings.out_dir) / "expansion_exports") if settings is not None and getattr(settings, "out_dir", None) else (FACTORY_V2_DIR / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = fmt if fmt != "zip" else "zip"
    zip_name = f"{asset_id}-{tag}.zip"
    zip_path = out_dir / zip_name
    entries: list[tuple[str, bytes]] = []
    include_frames = fmt in ("zip", "png_sequence")
    include_sheet = fmt in ("zip", "spritesheet", "godot")
    if include_frames:
        for p in sorted((d / "frames").glob("frame_*.png")):
            entries.append((f"frames/{p.name}", p.read_bytes()))
    if include_sheet:
        entries.append(("spritesheet.png", (d / "spritesheet.png").read_bytes()))
    if fmt in ("zip", "godot"):
        entries.append(("preview.png", (d / "preview.png").read_bytes()))
        entries.append(("effect.json", (d / "effect.json").read_bytes()))
        entries.append(("recipe.json", (d / "recipe.json").read_bytes()))
        for p in sorted((d / "audio").glob("*.wav")) if (d / "audio").is_dir() else []:
            entries.append((f"audio/{p.name}", p.read_bytes()))
        entries.append(("LICENSE.txt", f"PixelLoom Asset Provenance\nasset_id: {asset_id}\nlicense: {meta.get('license', 'system')}\nprovenance: procedural (numpy + Pillow)\nproject_license: MIT\n".encode("utf-8")))
    entries.append(("asset.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8")))
    manifest = {
        "asset_id": asset_id,
        "format": fmt,
        "scale": int(scale or 1),
        "trim": bool(trim or False),
        "engine_version": ENGINE_VERSION,
        "expansion_version": EXPANSION_VERSION,
        "license": meta.get("license", "system"),
        "entries": [{"name": n, "bytes": len(b)} for n, b in entries],
        "source": "pixelloom-expansion-v2",
    }
    entries.append(("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")))
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return {
        "ok": True,
        "asset_id": asset_id,
        "format": fmt,
        "scale": int(scale or 1),
        "trim": bool(trim or False),
        "trim_rect": None,
        "filename": zip_name,
        "zip_bytes": zip_path.stat().st_size,
        "entries": [n for n, _ in entries],
        "manifest": manifest,
        "pattern": "",
        "element": meta.get("element", ""),
        "license": meta.get("license", "system"),
        "user_owned": False,
        "external_refs": [],
        "copied_user_assets": False,
        "parts": [],
        "audio": (meta.get("audio") or {}).get("files", []),
        "godot_tres": "",
        "license_id": "PXL-OPEN-1.0",
        "license_file": "LICENSE.txt",
        "download_url": f"/api/v1/expansion/assets/{asset_id}/export?format={fmt}",
        "abs_path": str(zip_path),
        "zip_path": str(zip_path),
    }
