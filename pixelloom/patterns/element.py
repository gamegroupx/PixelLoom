"""C-22 元素主题变体：8 元素主题、色板质量校验与同形换色派生。"""
from __future__ import annotations

import copy
import math

from ..spec import model

# 8 元素主题：palette + 少量形态参数 + 骨架音变体名（音色参数由引擎/DSP 侧实现）
ELEMENT_THEMES: list[dict] = [
    {"element": "fire", "label": "火", "palette": "fire_ember", "sfx_variant": "fire_crackle", "intent": ["火焰", "灼烧", "暖色"], "style_note": "拖尾摆动更卷、粒子扩散略大"},
    {"element": "ice", "label": "冰", "palette": "frost_azure", "sfx_variant": "ice_crystal", "intent": ["冰", "霜", "寒冷"], "style_note": "星芒更少更硬朗、弧光更短、火花更慢"},
    {"element": "thunder", "label": "雷", "palette": "volt_cyan", "sfx_variant": "thunder_zap", "intent": ["雷电", "感电", "高能"], "style_note": "火花/粒子更密、张角更大"},
    {"element": "wind", "label": "风", "palette": "gale_jade", "sfx_variant": "wind_whoosh", "intent": ["风", "疾风", "速度"], "style_note": "拖尾摆动明显、拖尾更宽、粒子更散"},
    {"element": "poison", "label": "毒", "palette": "toxic_lime", "sfx_variant": "poison_bubble", "intent": ["毒", "腐蚀", "酸液"], "style_note": "碎片/粒子受重力下坠"},
    {"element": "holy", "label": "圣", "palette": "holy_gold", "sfx_variant": "holy_chime", "intent": ["圣光", "神圣", "治疗"], "style_note": "辉光更亮、火花更收束"},
    {"element": "dark", "label": "暗", "palette": "void_crimson", "sfx_variant": "dark_rumble", "intent": ["暗影", "虚空", "暗"], "style_note": "闪白范围略大、辉光更压抑"},
    {"element": "neon", "label": "霓虹", "palette": "neon_magenta", "sfx_variant": "neon_synth", "intent": ["霓虹", "赛博", "霓虹粉"], "style_note": "弧光更粗、火花略密"},
]
ELEMENT_IDS = tuple(t["element"] for t in ELEMENT_THEMES)

# 元素形态微调：对指定原子字段做 乘/加 变换，随后按原子字段上下限钳制
_ELEMENT_STYLE: dict[str, dict[str, dict[str, tuple[str, float]]]] = {
    "fire": {"trail_ribbon": {"wobble": ("mul", 1.5)}, "particle_burst": {"spread": ("mul", 1.1)}},
    "ice": {
        "impact_star": {"rays": ("add", -2), "rotation": ("add", 30)},
        "hit_arc": {"arc": ("mul", 0.8)},
        "spark": {"speed": ("mul", 0.85)},
    },
    "thunder": {
        "spark": {"count": ("mul", 1.3), "spread": ("mul", 1.15)},
        "particle_burst": {"count": ("mul", 1.2)},
    },
    "wind": {
        "trail_ribbon": {"wobble": ("mul", 2.2), "width": ("mul", 1.2)},
        "particle_burst": {"spread": ("mul", 1.3)},
        "trail": {"jitter": ("mul", 1.8)},
    },
    "poison": {"debris": {"gravity": ("add", 60)}, "particle_burst": {"gravity": ("add", 80)}},
    "holy": {"glow": {"intensity": ("mul", 1.15)}, "spark": {"speed": ("mul", 0.9)}},
    "dark": {"flash": {"radius": ("mul", 1.1)}, "glow": {"intensity": ("mul", 0.9)}},
    "neon": {"hit_arc": {"thickness": ("mul", 1.2)}, "spark": {"count": ("mul", 1.15)}},
}


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = str(color or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (0, 0, 0)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def relative_luminance(color: str) -> float:
    """WCAG 相对亮度（0..1）。"""
    r, g, b = _hex_to_rgb(color)
    vals = []
    for v in (r, g, b):
        s = v / 255.0
        vals.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def contrast_ratio(c1: str, c2: str) -> float:
    l1, l2 = relative_luminance(c1), relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def palette_checks(palette: dict) -> dict:
    """色板质量检查：角色完整性、色数、ramp 亮度单调、core/dark 对比度。"""
    errors: list[dict] = []
    warnings: list[dict] = []
    roles = palette.get("roles") or {}
    ramp = palette.get("ramp") or []
    ramp_roles = palette.get("ramp_roles") or []
    missing = [r for r in model.REQUIRED_ROLES if r not in roles or not model.COLOR_RE.match(str(roles.get(r, "")))]
    if missing:
        errors.append({"path": "/roles", "code": "E_PALETTE_REQUIRED", "message": f"缺少必需角色：{', '.join(missing)}", "hint": "至少补齐 core/hot/mid/edge/dark 的 #RRGGBB"})
    if not ramp or len(ramp) != len(ramp_roles):
        errors.append({"path": "/ramp", "code": "E_PALETTE_TYPE", "message": "ramp 与 ramp_roles 必须等长且非空", "hint": "按亮→暗列出 5 档色阶"})
    lums = [relative_luminance(c) for c in ramp]
    monotonic = True
    for a, b in zip(lums, lums[1:]):
        if b > a + 0.02:
            monotonic = False
            break
    if not monotonic:
        errors.append({"path": "/ramp", "code": "E_PALETTE_LUMINANCE", "message": "ramp 亮度不是从亮到暗单调递减", "hint": "按亮度降序排列 ramp（core→hot→mid→edge→dark）"})
    core_hex = roles.get("core") or (ramp[0] if ramp else "#ffffff")
    dark_hex = roles.get("dark") or (ramp[-1] if ramp else "#000000")
    ratio = contrast_ratio(str(core_hex), str(dark_hex))
    if ratio < 3.0:
        errors.append({"path": "/roles", "code": "E_PALETTE_CONTRAST", "message": f"core 与 dark 对比度 {ratio:.2f}:1 低于门槛 3.0:1", "hint": "提亮 core 或压暗 dark，保证主体在深底上可读"})
    colors = set(str(c).upper() for c in list(roles.values()) + list(ramp) if isinstance(c, str))
    if len(colors) > 12:
        warnings.append({"path": "/roles", "code": "W_PALETTE_COLORS", "message": f"调色板包含 {len(colors)} 种颜色，超过典型像素色板 12 色", "hint": "合并相近色阶，保持像素风色数紧凑"})
    accent = palette.get("accent") or roles.get("spark") or roles.get("hot") or ""
    return {
        "ok": not errors,
        "roles_complete": not missing,
        "color_count": len(colors),
        "ramp_luminance": [round(x, 4) for x in lums],
        "luminance_monotonic": monotonic,
        "core_dark_contrast": round(ratio, 2),
        "contrast_ok": ratio >= 3.0,
        "accent": accent,
        "errors": errors,
        "warnings": warnings,
    }


def list_element_themes(palettes: dict[str, dict] | None = None) -> list[dict]:
    if palettes is None:
        from ..palettes import load_palettes

        palettes = load_palettes()
    out = []
    for theme in ELEMENT_THEMES:
        pal = palettes.get(theme["palette"], {})
        out.append(
            {
                **theme,
                "palette_name": pal.get("name", ""),
                "accent": pal.get("accent", ""),
                "ramp": pal.get("ramp", []),
                "tags": list(pal.get("tags", [])),
                "palette_checks": palette_checks(pal) if pal else {"ok": False, "errors": [{"code": "E_PALETTE_UNKNOWN"}]},
            }
        )
    return out


def _clamp_value(value, meta: dict, integer: bool):
    lo, hi = meta.get("min", -1e9), meta.get("max", 1e9)
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return [
            int(round(max(lo, min(hi, float(v))))) if integer else round(max(lo, min(hi, float(v))), 4)
            for v in value
        ]
    if integer:
        return int(round(max(lo, min(hi, float(value)))))
    return round(max(lo, min(hi, float(value))), 4)


def apply_element_style(spec: dict, element: str) -> dict:
    """只调整少量形态参数（乘以/加上系数），其余结构保持不变；结果按原子字段上下限钳制。"""
    out = copy.deepcopy(spec)
    style = _ELEMENT_STYLE.get(element, {})
    for layer in out.get("layers", []):
        atom = layer.get("atom") or {}
        atype = atom.get("type")
        fmeta_all = model.ATOM_SPECS.get(atype, {}).get("fields", {})
        for fname, (op, amount) in style.get(atype, {}).items():
            if fname not in fmeta_all or fname not in atom or atom[fname] is None:
                continue
            meta = fmeta_all[fname]
            integer = meta["type"] in ("int", "int_range")
            cur = atom[fname]
            if isinstance(cur, (list, tuple)) and len(cur) == 2:
                if op == "mul":
                    val = [float(cur[0]) * amount, float(cur[1]) * amount]
                else:
                    val = [float(cur[0]) + amount, float(cur[1]) + amount]
            else:
                val = float(cur) * amount if op == "mul" else float(cur) + amount
            atom[fname] = _clamp_value(val, meta, integer)
    return out


def compose_element_variants(
    settings,
    *,
    recipe_id: str,
    slots: dict | None = None,
    elements: list[str] | None = None,
    spec_patch: dict | None = None,
    render: bool = False,
    export_override: dict | None = None,
) -> dict:
    """同一 Recipe 派生 8 元素变体（只替换 palette / element 标签 / 少量形态参数）。"""
    from ..compose import compose_effect
    from ..palettes import load_palettes_for
    from ..spec.validate import validate_spec

    palettes = load_palettes_for(settings)
    wanted = [e for e in (elements or list(ELEMENT_IDS)) if e in ELEMENT_IDS]
    unknown = [e for e in (elements or []) if e not in ELEMENT_IDS]
    if unknown:
        return {
            "ok": False,
            "diagnostics": [{"path": "/elements", "code": "E_ELEMENT_UNKNOWN", "message": f"未知元素「{unknown[0]}」", "hint": f"可选：{', '.join(ELEMENT_IDS)}", "allowed": list(ELEMENT_IDS)}],
        }
    base_slots = dict(slots or {})
    # 避免因传入 palette 或未知槽位影响母版拼装：palette 在变体阶段替换
    composed = compose_effect(settings, recipe_id=recipe_id, slots=base_slots, spec=spec_patch, preview=False, lint=False, palettes=palettes)
    if not composed.get("ok"):
        return {"ok": False, "diagnostics": composed.get("diagnostics", []), "warnings": composed.get("warnings", [])}
    base_spec = composed["spec"]
    variants = []
    for theme in ELEMENT_THEMES:
        if theme["element"] not in wanted:
            continue
        pal = palettes.get(theme["palette"])
        if not pal:
            continue
        checks = palette_checks(pal)
        variant = copy.deepcopy(base_spec)
        variant["palette"] = theme["palette"]
        variant["element"] = theme["element"]
        if not variant.get("pattern"):
            variant["pattern"] = "element_variant"
        tags = list(variant.get("tags") or [])
        for t in ["元素变体", "element_variant", theme["label"], theme["element"]] + list(theme["intent"]):
            if t not in tags:
                tags.append(t)
        variant["tags"] = tags
        hints = dict(variant.get("engine_hints") or {})
        hints["element"] = theme["element"]
        hints["element_label"] = theme["label"]
        hints["sfx_variant"] = theme["sfx_variant"]
        hints["style_note"] = theme["style_note"]
        variant["engine_hints"] = hints
        variant = apply_element_style(variant, theme["element"])
        res = validate_spec(variant, palettes=palettes, settings=settings)
        entry = {
            "element": theme["element"],
            "label": theme["label"],
            "palette": theme["palette"],
            "palette_name": theme["palette_name"] if "palette_name" in theme else pal.get("name", ""),
            "accent": pal.get("accent", ""),
            "sfx_variant": theme["sfx_variant"],
            "style_note": theme["style_note"],
            "ok": res["ok"] and checks["ok"],
            "diagnostics": res["errors"] + checks["errors"],
            "warnings": res["warnings"] + checks["warnings"],
            "palette_checks": checks,
            "spec": res["spec"],
            "spec_hash": res["spec_hash"],
        }
        variants.append(entry)
    rendered = []
    if render:
        from ..service.core import render_effect

        for entry in variants:
            if not entry["ok"]:
                continue
            r = render_effect(settings, spec=entry["spec"], export_override=export_override)
            rendered.append(
                {
                    "element": entry["element"],
                    "ok": bool(r.get("ok")),
                    "asset_id": r.get("asset_id"),
                    "spec_hash": r.get("spec_hash"),
                    "cached": r.get("cached"),
                    "error": r.get("error"),
                    "diagnostics": r.get("diagnostics") if not r.get("ok") else [],
                }
            )
    out = {
        "ok": all(v["ok"] for v in variants) and bool(variants),
        "recipe_id": recipe_id,
        "base_slots": composed.get("slots") or base_slots,
        "total": len(variants),
        "ok_count": sum(1 for v in variants if v["ok"]),
        "variants": variants,
        "recipe": composed.get("recipe"),
    }
    if render:
        out["rendered"] = rendered
    return out
