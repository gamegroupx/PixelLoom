"""拼装（Recipe/Spec）→ 校验 → lint → 建议 → 预览条。"""
from __future__ import annotations

import base64
import copy
import io
from typing import Any

from PIL import Image

from ..palettes import load_palettes, load_palettes_for
from ..recipes import (
    RecipeError,
    compose_recipe,
    deep_merge,
    get_recipe,
    list_recipes,
)
from ..render.pipeline import frame_stats, render_frames
from ..spec import model
from ..spec.validate import validate_spec


def _diag(path: str, code: str, message: str, hint: str = "", allowed=None) -> dict:
    out = {"path": path, "code": code, "message": message, "hint": hint}
    if allowed is not None:
        out["allowed"] = allowed
    return out


def preview_strip(frames: list, max_width: int = 512, max_frames: int = 8) -> tuple[bytes, int, int]:
    """把抽帧拼成一条横向预览联络表（PNG bytes）。"""
    if not frames:
        return b"", 0, 0
    n = len(frames)
    step = max(1, n // max_frames)
    picked = frames[::step][:max_frames]
    h, w = picked[0].shape[0], picked[0].shape[1]
    gap = 2
    total_w = w * len(picked) + gap * (len(picked) - 1)
    scale = max(1, min(4, max_width // max(1, total_w)))
    if scale > 1:
        ow, oh = w * scale, h * scale
        strip = Image.new("RGBA", (ow * len(picked) + gap * (len(picked) - 1), oh), (0, 0, 0, 0))
        for i, fr in enumerate(picked):
            im = Image.fromarray(fr, "RGBA").resize((ow, oh), Image.NEAREST)
            strip.paste(im, (i * (ow + gap), 0))
    else:
        strip = Image.new("RGBA", (total_w, h), (0, 0, 0, 0))
        for i, fr in enumerate(picked):
            strip.paste(Image.fromarray(fr, "RGBA"), (i * (w + gap), 0))
    buf = io.BytesIO()
    strip.save(buf, format="PNG")
    return buf.getvalue(), strip.width, strip.height


def lint_frames(frames: list, spec: dict | None = None) -> list[dict]:
    from ..render.colorize import DEFAULT_COLOR_LIMIT

    st = frame_stats(frames)
    warnings: list[dict] = []
    has_local_asset = any((l.get("atom") or {}).get("type") == "local_asset" for l in (spec or {}).get("layers", []) or [])
    if st["empty_ratio"] > 0.3:
        warnings.append(
            {
                "path": "/timing/frames",
                "code": "W_LINT_EMPTY_FRAMES",
                "message": f"{st['empty_frames']}/{st['frames']} 帧为空（{round(st['empty_ratio'] * 100)}%）",
                "hint": "检查图层 at/duration 是否错位，或缩短总帧数",
            }
        )
    if st["overexposed_ratio"] > 0.3:
        warnings.append(
            {
                "path": "/layers",
                "code": "W_LINT_OVEREXPOSED",
                "message": f"{round(st['overexposed_ratio'] * 100)}% 的帧过曝（大面积接近纯白）",
                "hint": "调低 flash/glow 的 intensity 或减少 blend=add 图层叠加",
            }
        )
    if st["max_coverage"] > 0.85:
        warnings.append(
            {
                "path": "/layers",
                "code": "W_LINT_COVERAGE",
                "message": f"单帧最大不透明覆盖率 {round(st['max_coverage'] * 100)}%，画面几乎被填满",
                "hint": "调小 radius 或减少 debris/烟尘数量，留出像素呼吸空间",
            }
        )
    if st["mean_coverage"] < 0.005:
        warnings.append(
            {
                "path": "/layers",
                "code": "W_LINT_LOW_COVERAGE",
                "message": "画面平均覆盖率极低，可能几乎看不见",
                "hint": "增大 size/radius 或确认 origin 锚点在画布内",
            }
        )
    if not has_local_asset and (st["colors"] > DEFAULT_COLOR_LIMIT or st.get("max_frame_colors", 0) > DEFAULT_COLOR_LIMIT):
        warnings.append(
            {
                "path": "/palette",
                "code": "W_LINT_TOO_MANY_COLORS",
                "message": f"整段 {st['colors']} 种 / 单帧最多 {st.get('max_frame_colors', 0)} 种颜色，超出 A3 像素规格 ≤{DEFAULT_COLOR_LIMIT} 色",
                "hint": "系统渲染会自动收口到 6 色；若自定义渲染请减少 blend=add 图层或换更紧凑的 palette",
            }
        )
    return warnings


def lint_spec(normalized: dict, palettes: dict | None = None) -> list[dict]:
    palettes = palettes or load_palettes()
    try:
        frames = render_frames(normalized, palettes)
    except Exception as exc:  # noqa: BLE001
        return [
            {
                "path": "",
                "code": "W_LINT_RENDER_FAILED",
                "message": f"预检渲染失败：{exc.__class__.__name__}: {exc}",
                "hint": "检查原子参数与引用关系",
            }
        ]
    return lint_frames(frames)


def suggestions_for(spec: dict, normalized: dict, palettes: dict) -> list[str]:
    out: list[str] = []
    kind = normalized.get("kind", "")
    atom_types = [l.get("atom", {}).get("type") for l in normalized.get("layers", [])]
    if kind == "hit":
        if "impact_star" not in atom_types:
            out.append("命中类效果常配 impact_star（星芒）+ shockwave（冲击波）来增强打击感，可考虑补充。")
        if "shockwave" not in atom_types:
            out.append("缺少 shockwave 冲击波环，打击反馈可能偏弱。")
    if kind in ("explosion", "lightning") and "flash" not in atom_types:
        out.append("爆炸/雷电类效果在第 1–3 帧加一层 flash（blend=add）会更醒目。")
    if kind == "laser" and "beam" not in atom_types:
        out.append("激光类效果应以 beam 原子为主体，配合枪口闪光或 glow。")
    ev_names = {e["name"] for e in normalized.get("events", [])}
    if kind in ("hit", "explosion", "laser", "lightning") and "impact" not in ev_names:
        out.append("建议声明 impact 事件并让核心图层 at=\"impact\"，方便游戏引擎对齐碰撞/震屏帧。")
    for i, layer in enumerate(normalized.get("layers", [])):
        atom = layer.get("atom", {})
        if atom.get("type") in ("particle_burst", "spark") and float(atom.get("spread", 0) or 0) >= 120 and layer.get("at") in ("windup", "release"):
            out.append(
                f"图层 \"{layer.get('id')}\" 的 spread={atom.get('spread')} 很大，若锚点在施法者一侧会打到自身；可把 origin 改到 target，或把 spread 降到 60–90。"
            )
            break
    if normalized["timing"]["frames"] > 32:
        out.append("总帧数超过 32 帧，考虑缩短到 16–24 帧以适配常见像素游戏节奏。")
    pattern = normalized.get("pattern", "")
    if pattern == "projectile":
        out.append("弹道类默认 direction=right；引擎侧可水平翻转，路径由引擎驱动，拖尾与弹体请用 export.parts 分离使用。")
    elif pattern == "combo":
        out.append("连击计数默认按 parts=plate/digits 分层导出；高连击里程碑请使用 combo_milestone 配方。")
    elif pattern == "local_swap":
        out.append("换皮特效只读引用用户素材（license=user_owned），导出包不复制用户文件；建议先 register_user_palette 绑定用户色板。")
    elif pattern == "hit_react":
        out.append("受击反馈使用 impact 事件对齐 hitstop/震屏；重击/破防档已内置在 engine_hints。")
    pal = palettes.get(normalized.get("palette", ""), {})
    if pal.get("blend_hints", {}).get("glow") == "add":
        for layer in normalized.get("layers", []):
            if layer.get("atom", {}).get("role") == "glow" and layer.get("blend") != "add":
                out.append(f"图层 \"{layer.get('id')}\" 使用 glow 角色，建议 blend=\"add\" 以发挥调色板辉光。")
                break
    return out


def normalize_source_asset_id(value) -> str:
    """把 UI/接口传入的本机素材 id 规范成 local:a_xxx；空值返回空串。"""
    s = str(value or "").strip()
    if not s:
        return ""
    if s.startswith("local:"):
        return s
    if s.startswith("a_"):
        return f"local:{s}"
    return s


def apply_source_asset(draft: dict, source_asset_id=None) -> tuple[dict, str]:
    """把本地素材绑定到 spec：替换/注入 local_asset 图层，写 license=user_owned 与 provenance 提示。"""
    ref = normalize_source_asset_id(source_asset_id)
    if not ref or not isinstance(draft, dict):
        return draft, ""
    draft = copy.deepcopy(draft)
    layers = draft.get("layers") if isinstance(draft.get("layers"), list) else []
    found = False
    for layer in layers:
        atom = layer.get("atom") if isinstance(layer, dict) else None
        if isinstance(atom, dict) and atom.get("type") == "local_asset":
            atom["asset_id"] = ref
            found = True
    if not found:
        timing = draft.get("timing") if isinstance(draft.get("timing"), dict) else {}
        frames = int(timing.get("frames", 16) or 16)
        layer = {
            "id": "user_source",
            "at": 0,
            "origin": "origin",
            "duration": max(1, frames),
            "blend": "normal",
            "atom": {"type": "local_asset", "asset_id": ref, "fit": "contain", "tone": "none", "anchor": "center"},
        }
        draft["layers"] = [layer] + layers
    draft["license"] = "user_owned"
    hints = draft.get("engine_hints")
    if not isinstance(hints, dict):
        hints = {}
        draft["engine_hints"] = hints
    hints["source_asset_id"] = ref
    hints["license"] = "user_owned"
    hints["user_owned"] = True
    hints["reskin_supported"] = True
    return draft, ref


def compose_effect(
    settings=None,
    *,
    recipe_id: str | None = None,
    slots: dict | None = None,
    spec: dict | None = None,
    brief: str | None = None,
    preview: bool = True,
    palettes: dict | None = None,
    lint: bool = True,
    source_asset_id: str | None = None,
) -> dict:
    """Recipe 优先、EffectSpec 兜底；两者都给时 spec 作为 patch 深合并。"""
    palettes = palettes or (load_palettes_for(settings) if settings is not None else load_palettes())
    # art 域（配方或 ArtSpec）走美术组合管线，返回兼容 compose 的字段
    _is_art_recipe = bool(recipe_id and str((get_recipe(recipe_id) or {}).get("kind", "")).startswith("art."))
    _is_art_spec = isinstance(spec, dict) and (spec.get("domain") == "art" or str(spec.get("kind", "")).startswith("art."))
    if _is_art_recipe or (_is_art_spec and not recipe_id):
        from ..service.art import compose_art_service

        res = compose_art_service(settings, recipe_id=recipe_id, slots=slots, spec=spec, preview="strip" if preview else "none", source_asset_id=source_asset_id)
        res.setdefault("mode", "recipe" if recipe_id else "spec")
        return res
    source_ref = normalize_source_asset_id(source_asset_id)
    local_resolver = None
    if settings is not None and any((l.get("atom") or {}).get("type") == "local_asset" for l in (spec or {}).get("layers", []) if isinstance(l, dict)):
        from ..patterns.swap import make_local_resolver

        local_resolver = make_local_resolver(settings)
    if recipe_id:
        recipe = get_recipe(recipe_id)
        if recipe is None:
            from ..recipes import load_recipes

            ids = sorted(load_recipes().keys())
            return {
                "ok": False,
                "diagnostics": [_diag("/recipe_id", "E_RECIPE_UNKNOWN", f"配方「{recipe_id}」不存在", f"可选配方：{', '.join(ids)}", ids)],
                "warnings": [],
                "suggestions": [],
                "mode": "recipe",
            }
        bound_slots = slots
        if source_ref:
            recipe_slots = recipe.get("slots") if isinstance(recipe.get("slots"), dict) else {}
            if "user_asset" in recipe_slots:
                bound_slots = dict(slots or {})
                bound_slots["user_asset"] = source_ref
        try:
            composed = compose_recipe(recipe, bound_slots, palettes)
        except RecipeError as exc:
            return {
                "ok": False,
                "diagnostics": [exc.diag],
                "warnings": [],
                "suggestions": [],
                "mode": "recipe",
                "recipe": {"id": recipe["id"], "recipe_version": recipe.get("recipe_version", 1)},
            }
        draft = composed["draft"]
        if spec:
            draft = deep_merge(draft, spec)
        draft, _ = apply_source_asset(draft, source_ref)
        mode = "recipe+spec" if spec else "recipe"
        recipe_info = {
            "id": recipe["id"],
            "name": recipe.get("name", ""),
            "recipe_version": recipe.get("recipe_version", 1),
            "slots": composed["slots"],
        }
    elif spec is not None:
        draft = spec
        draft, _ = apply_source_asset(draft, source_ref)
        mode = "spec"
        recipe_info = None
    elif brief is not None:
        recs = list_recipes(query=brief)
        if not recs:
            # 按空格分词逐个尝试
            seen = {}
            for word in brief.split():
                for item in list_recipes(query=word):
                    seen[item["id"]] = item
            recs = list(seen.values())
        return {
            "ok": True,
            "mode": "brief",
            "brief": brief,
            "recommendations": recs[:6],
            "note": "brief 仅用于返回候选配方；服务端不调用 LLM。请选一个 recipe_id 传入 slots，或直接提供 spec。",
            "spec": None,
            "spec_hash": "",
            "diagnostics": [],
            "warnings": [],
            "suggestions": [],
        }
    else:
        return {
            "ok": False,
            "diagnostics": [_diag("", "E_COMPOSE_INPUT", "需要 recipe_id、spec 或 brief 之一", "例如 {recipe_id:\"hit_slash_impact\", slots:{palette:\"fire_ember\"}}")],
            "warnings": [],
            "suggestions": [],
            "mode": "none",
        }

    result = validate_spec(draft, palettes=palettes, settings=settings)
    normalized = result["spec"]
    if settings is not None and local_resolver is None and any((l.get("atom") or {}).get("type") == "local_asset" for l in normalized.get("layers", [])):
        from ..patterns.swap import make_local_resolver

        local_resolver = make_local_resolver(settings)
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    out: dict[str, Any] = {
        "ok": result["ok"],
        "mode": mode,
        "spec": normalized,
        "spec_hash": result["spec_hash"],
        "diagnostics": errors,
        "warnings": warnings,
        "suggestions": [],
    }
    if recipe_info:
        out["recipe"] = recipe_info
    local_refs = [str((l.get("atom") or {}).get("asset_id")) for l in normalized.get("layers", []) if (l.get("atom") or {}).get("type") == "local_asset"]
    source_ref_out = str((normalized.get("engine_hints") or {}).get("source_asset_id") or (local_refs[0] if local_refs else ""))
    out["license"] = normalized.get("license", "user_owned" if local_refs else "system")
    out["user_owned"] = bool(local_refs or out["license"] == "user_owned")
    out["external_refs"] = local_refs
    out["source_asset_id"] = source_ref_out
    out["provenance"] = {
        "graphics": "procedural (numpy+Pillow)",
        "font": "pixelloom 3x5 digits (original)",
        "audio": "procedural synthesized PCM (no third-party samples)",
        "user_assets_copied": False,
        "user_owned": out["user_owned"],
        "source_asset_id": source_ref_out,
        "external_refs": local_refs,
    }
    if not result["ok"]:
        return out

    frames = None
    if lint or preview:
        frames = render_frames(normalized, palettes, local_resolver=local_resolver)
    if lint and frames is not None:
        existing_codes = {w.get("code") for w in warnings}
        for w in lint_frames(frames, normalized):
            if w["code"] not in existing_codes:
                warnings.append(w)
    out["suggestions"] = suggestions_for(draft if isinstance(draft, dict) else normalized, normalized, palettes)
    if preview and frames is not None:
        png, pw, ph = preview_strip(frames)
        out["preview"] = {
            "png_b64": base64.b64encode(png).decode("ascii"),
            "width": pw,
            "height": ph,
            "sampled_frames": min(8, max(1, len(frames) // max(1, len(frames) // 8))),
        }
    return out


def compose_public(result: dict, *, keep_preview: bool = True) -> dict:
    """去掉二进制字段，得到可直接 JSON 序列化的结果。"""
    out = dict(result)
    if not keep_preview:
        out.pop("preview", None)
    return out
