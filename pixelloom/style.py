"""StyleProfile：项目级美术风格档（4 预设 + patch、哈希、生成期与项目级风格检查）。"""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from . import __version__
from .palettes import load_palettes

STYLE_SCHEMA_VERSION = 1
STYLE_PRESETS: dict[str, dict] = {
    "dark_fantasy_16": {
        "name": "暗黑奇幻 16",
        "master_palette": "steel_ash",
        "palette_family": {
            "ui": ["pal_ui_neutral", "steel_ash", "holy_gold"],
            "fire": ["fire_ember", "void_crimson", "pal_hit_danger_red"],
            "ice": ["frost_azure"],
            "lightning": ["volt_cyan"],
            "magic": ["arcane_violet", "toxic_lime", "neon_magenta"],
            "nature": ["gale_jade"],
        },
        "rules": {
            "outline": {"mode": "outer1", "role": "outline"},
            "shading": {"tones": 3, "light_dir": "top_left", "dither": False},
            "alpha": {"mode": "crisp"},
            "max_colors_per_asset": 12,
            "sizes": {"icon": [16, 24], "prop": [16, 24], "tile": [16], "ui": [16, 24, 32, 48, 64]},
            "prop_ui_border": 4,
            "allow_placeholder_export": False,
        },
    },
    "bright_cartoon_16": {
        "name": "明亮卡通 16",
        "master_palette": "holy_gold",
        "palette_family": {
            "ui": ["pal_ui_neutral", "holy_gold", "gale_jade"],
            "fire": ["fire_ember", "holy_gold"],
            "ice": ["frost_azure"],
            "lightning": ["volt_cyan"],
            "magic": ["gale_jade", "arcane_violet", "neon_magenta"],
            "nature": ["gale_jade", "toxic_lime"],
        },
        "rules": {
            "outline": {"mode": "outer1", "role": "outline"},
            "shading": {"tones": 2, "light_dir": "top_left", "dither": False},
            "alpha": {"mode": "crisp"},
            "max_colors_per_asset": 12,
            "sizes": {"icon": [16, 24], "prop": [16, 24], "tile": [16], "ui": [16, 24, 32, 48, 64]},
            "prop_ui_border": 4,
            "allow_placeholder_export": False,
        },
    },
    "neon_scifi_16": {
        "name": "霓虹科幻 16",
        "master_palette": "volt_cyan",
        "palette_family": {
            "ui": ["pal_ui_neutral", "neon_magenta", "volt_cyan"],
            "fire": ["neon_magenta", "void_crimson"],
            "ice": ["frost_azure"],
            "lightning": ["volt_cyan"],
            "magic": ["arcane_violet", "toxic_lime"],
            "nature": ["gale_jade"],
        },
        "rules": {
            "outline": {"mode": "outer1", "role": "outline"},
            "shading": {"tones": 3, "light_dir": "top_left", "dither": False},
            "alpha": {"mode": "crisp"},
            "max_colors_per_asset": 12,
            "sizes": {"icon": [16, 24], "prop": [16, 24], "tile": [16], "ui": [16, 24, 32, 48, 64]},
            "prop_ui_border": 4,
            "allow_placeholder_export": False,
        },
    },
    "mono_1bit_16": {
        "name": "单色 1-bit 16",
        "master_palette": "steel_ash",
        "palette_family": {
            "ui": ["pal_ui_neutral", "steel_ash"],
            "fire": ["steel_ash"],
            "ice": ["steel_ash"],
            "lightning": ["steel_ash"],
            "magic": ["steel_ash"],
            "nature": ["steel_ash"],
        },
        "rules": {
            "outline": {"mode": "outer1", "role": "outline"},
            "shading": {"tones": 2, "light_dir": "top_left", "dither": True},
            "alpha": {"mode": "crisp"},
            "max_colors_per_asset": 2,
            "sizes": {"icon": [16, 24], "prop": [16, 24], "tile": [16], "ui": [16, 24, 32, 48, 64]},
            "prop_ui_border": 4,
            "allow_placeholder_export": False,
        },
    },
}
DEFAULT_STYLE_ID = "dark_fantasy_16"


class StyleError(ValueError):
    def __init__(self, code: str, message: str, hint: str = "", path: str = ""):
        super().__init__(message)
        self.diag = {"path": path, "code": code, "message": message, "hint": hint}


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def palette_snapshot_for(style: dict, palettes: dict[str, dict] | None = None) -> dict:
    palettes = palettes or load_palettes()
    out = {}
    for pid in sorted(allowed_palette_ids(style)):
        if pid in palettes:
            out[pid] = palettes[pid]
    return out


def allowed_palette_ids(style: dict | None) -> set[str]:
    if not style:
        return set()
    ids: set[str] = set()
    family = style.get("palette_family") or {}
    if isinstance(family, dict):
        for vals in family.values():
            if isinstance(vals, list):
                ids.update(str(v) for v in vals)
    return ids


def compute_style_hash(style: dict) -> str:
    payload = {k: v for k, v in style.items() if k not in ("hash", "created_at", "updated_at")}
    return "s_" + hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()[:12]


def _validate_palette_family(family: Any, palettes: dict[str, dict]) -> dict:
    if not isinstance(family, dict) or not family:
        raise StyleError("E_STYLE_PARSE", "palette_family 必须是非空对象", '如 {"ui":["pal_ui_neutral"],"fire":["fire_ember"]}', "/palette_family")
    out = {}
    for key, vals in family.items():
        if not isinstance(key, str) or not isinstance(vals, list) or not vals or not all(isinstance(v, str) for v in vals):
            raise StyleError("E_STYLE_PARSE", f"palette_family.{key} 必须是非空色板 id 数组", "每项为已有色板 id", f"/palette_family/{key}")
        missing = [v for v in vals if v not in palettes]
        if missing:
            raise StyleError("E_STYLE_PALETTE_UNKNOWN", f"调色板不存在：{', '.join(missing)}", "检查拼写或先注册用户色板", f"/palette_family/{key}")
        out[key] = list(dict.fromkeys(vals))
    return out


def _validate_rules(rules: Any) -> dict:
    if not isinstance(rules, dict):
        raise StyleError("E_STYLE_PARSE", "rules 必须是对象", "", "/rules")
    base_keys = {"outline", "shading", "alpha", "max_colors_per_asset", "sizes", "prop_ui_border", "allow_placeholder_export"}
    unknown = set(rules) - base_keys
    if unknown:
        raise StyleError("E_STYLE_UNKNOWN_FIELD", f"rules 不支持的字段：{', '.join(sorted(unknown))}", f"允许：{', '.join(sorted(base_keys))}", "/rules")
    out: dict[str, Any] = {}
    if "outline" in rules:
        o = rules["outline"]
        if not isinstance(o, dict) or o.get("mode") not in ("none", "outer1", "inner1"):
            raise StyleError("E_STYLE_PARSE", "rules.outline.mode 仅支持 none / outer1 / inner1", '如 {"mode":"outer1","role":"outline"}', "/rules/outline")
        role = o.get("role", "outline")
        if not isinstance(role, str):
            raise StyleError("E_STYLE_PARSE", "rules.outline.role 必须是字符串", "", "/rules/outline/role")
        out["outline"] = {"mode": o["mode"], "role": role}
    if "shading" in rules:
        s = rules["shading"]
        if not isinstance(s, dict):
            raise StyleError("E_STYLE_PARSE", "rules.shading 必须是对象", "", "/rules/shading")
        tones = s.get("tones", 3)
        if tones not in (2, 3, 4):
            raise StyleError("E_STYLE_VALUE", "rules.shading.tones 仅支持 2 / 3 / 4", "", "/rules/shading/tones")
        light = s.get("light_dir", "top_left")
        if light not in ("top_left", "top_right", "bottom_left", "bottom_right"):
            raise StyleError("E_STYLE_VALUE", "rules.shading.light_dir 取值非法", "top_left/top_right/bottom_left/bottom_right", "/rules/shading/light_dir")
        out["shading"] = {"tones": tones, "light_dir": light, "dither": bool(s.get("dither", False))}
    if "alpha" in rules:
        a = rules["alpha"]
        if not isinstance(a, dict) or a.get("mode") not in ("crisp", "soft"):
            raise StyleError("E_STYLE_PARSE", "rules.alpha.mode 仅支持 crisp / soft", "", "/rules/alpha")
        out["alpha"] = {"mode": a["mode"]}
    if "max_colors_per_asset" in rules:
        v = rules["max_colors_per_asset"]
        if not isinstance(v, int) or isinstance(v, bool) or not (2 <= v <= 24):
            raise StyleError("E_STYLE_VALUE", "rules.max_colors_per_asset 需为 2..24 的整数", "", "/rules/max_colors_per_asset")
        out["max_colors_per_asset"] = v
    if "sizes" in rules:
        sizes = rules["sizes"]
        if not isinstance(sizes, dict):
            raise StyleError("E_STYLE_PARSE", "rules.sizes 必须是对象", "", "/rules/sizes")
        allowed_sizes = {"icon", "prop", "tile", "ui"}
        unknown_s = set(sizes) - allowed_sizes
        if unknown_s:
            raise StyleError("E_STYLE_UNKNOWN_FIELD", f"rules.sizes 不支持：{', '.join(sorted(unknown_s))}", f"允许：{', '.join(sorted(allowed_sizes))}", "/rules/sizes")
        out_sizes = {}
        for k, vals in sizes.items():
            if not isinstance(vals, list) or not vals or not all(isinstance(n, int) and not isinstance(n, bool) and 8 <= n <= 256 for n in vals):
                raise StyleError("E_STYLE_VALUE", f"rules.sizes.{k} 需为 8..256 的整数数组", "", f"/rules/sizes/{k}")
            out_sizes[k] = sorted(dict.fromkeys(vals))
        out["sizes"] = out_sizes
    if "prop_ui_border" in rules:
        v = rules["prop_ui_border"]
        if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 32):
            raise StyleError("E_STYLE_VALUE", "rules.prop_ui_border 需为 1..32 的整数", "", "/rules/prop_ui_border")
        out["prop_ui_border"] = v
    if "allow_placeholder_export" in rules:
        out["allow_placeholder_export"] = bool(rules["allow_placeholder_export"])
    return out


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def build_style(preset_id: str = DEFAULT_STYLE_ID, patch: dict | None = None, palettes: dict | None = None, *, version: int = 1) -> dict:
    palettes = palettes or load_palettes()
    if preset_id not in STYLE_PRESETS:
        raise StyleError("E_STYLE_UNKNOWN_PRESET", f"未知风格预设：{preset_id}", f"可用：{', '.join(STYLE_PRESETS)}", "/style_id")
    preset = copy.deepcopy(STYLE_PRESETS[preset_id])
    style = {
        "schema_version": STYLE_SCHEMA_VERSION,
        "id": preset_id,
        "name": preset["name"],
        "version": version,
        "reference_resolution": {"width": 640, "height": 360},
        "base_unit": 16,
        "pixel_scale": 4,
        "master_palette": preset.get("master_palette") or preset["palette_family"].get("ui", [DEFAULT_STYLE_ID])[0],
        "palette_family": preset["palette_family"],
        "rules": preset["rules"],
    }
    if patch:
        style = apply_style_patch(style, patch, palettes, bump_version=False)
        if style["id"] != preset_id:
            pass
    style["palette_family"] = _validate_palette_family(style.get("palette_family"), palettes)
    style["rules"] = _validate_rules(style.get("rules"))
    style["palette_snapshot"] = palette_snapshot_for(style, palettes)
    style["hash"] = compute_style_hash(style)
    return style


def apply_style_patch(style: dict, patch: dict, palettes: dict | None = None, *, bump_version: bool = True) -> dict:
    palettes = palettes or load_palettes()
    if not isinstance(patch, dict):
        raise StyleError("E_STYLE_PATCH", "patch 必须是对象", "只允许修改 id/name/reference_resolution/base_unit/pixel_scale/palette_family/rules", "/patch")
    allowed = {"id", "name", "reference_resolution", "base_unit", "pixel_scale", "master_palette", "palette_family", "rules"}
    unknown = set(patch) - allowed
    if unknown:
        raise StyleError("E_STYLE_UNKNOWN_FIELD", f"patch 不支持字段：{', '.join(sorted(unknown))}", f"允许：{', '.join(sorted(allowed))}", "/patch")
    if patch.get("id") is not None:
        if not isinstance(patch["id"], str) or not patch["id"].strip():
            raise StyleError("E_STYLE_PATCH", "style id 必须是非空字符串", "", "/patch/id")
    if patch.get("name") is not None and not isinstance(patch["name"], str):
        raise StyleError("E_STYLE_PATCH", "style name 必须是字符串", "", "/patch/name")
    if "master_palette" in patch:
        if not isinstance(patch["master_palette"], str) or patch["master_palette"] not in palettes:
            raise StyleError("E_STYLE_PALETTE_UNKNOWN", f"master_palette「{patch.get('master_palette')}」不存在", "改为已有色板 id", "/patch/master_palette")
    if "base_unit" in patch and (not isinstance(patch["base_unit"], int) or isinstance(patch["base_unit"], bool) or not (8 <= patch["base_unit"] <= 64)):
        raise StyleError("E_STYLE_VALUE", "base_unit 需为 8..64 的整数", "", "/patch/base_unit")
    if "pixel_scale" in patch and (not isinstance(patch["pixel_scale"], int) or isinstance(patch["pixel_scale"], bool) or not (1 <= patch["pixel_scale"] <= 16)):
        raise StyleError("E_STYLE_VALUE", "pixel_scale 需为 1..16 的整数", "", "/patch/pixel_scale")
    if "reference_resolution" in patch:
        rr = patch["reference_resolution"]
        if not isinstance(rr, dict) or not all(isinstance(rr.get(k), int) and not isinstance(rr.get(k), bool) and 64 <= rr[k] <= 4096 for k in ("width", "height")):
            raise StyleError("E_STYLE_VALUE", "reference_resolution 需为 {width,height}（64..4096）", "", "/patch/reference_resolution")
    new = copy.deepcopy(style)
    if "id" in patch:
        new["id"] = patch["id"].strip()
    if "name" in patch:
        new["name"] = patch["name"]
    if "master_palette" in patch:
        new["master_palette"] = patch["master_palette"]
    if "base_unit" in patch:
        new["base_unit"] = patch["base_unit"]
    if "pixel_scale" in patch:
        new["pixel_scale"] = patch["pixel_scale"]
    if "reference_resolution" in patch:
        new["reference_resolution"] = {"width": patch["reference_resolution"]["width"], "height": patch["reference_resolution"]["height"]}
    if "palette_family" in patch:
        if not isinstance(patch["palette_family"], dict):
            raise StyleError("E_STYLE_PARSE", "palette_family 必须是对象", "", "/patch/palette_family")
        merged_family = copy.deepcopy(new.get("palette_family") or {})
        for key, vals in patch["palette_family"].items():
            merged_family[key] = vals
        new["palette_family"] = _validate_palette_family(merged_family, palettes)
    if "rules" in patch:
        if not isinstance(patch["rules"], dict):
            raise StyleError("E_STYLE_PARSE", "rules patch 必须是对象", "", "/patch/rules")
        # keys omitted in patch keep old value; validate full merged subset
        merged_rules = _deep_merge(new.get("rules") or {}, patch["rules"])
        validated = _validate_rules(merged_rules)
        new["rules"] = {**(new.get("rules") or {}), **validated}
        # ensure defaults untouched for keys not present
        for k, v in merged_rules.items():
            if k not in validated:
                new["rules"][k] = v
    if bump_version:
        new["version"] = int(new.get("version", 1)) + 1
    new["palette_family"] = _validate_palette_family(new.get("palette_family"), palettes)
    new["rules"] = _validate_rules(new.get("rules"))
    new["palette_snapshot"] = palette_snapshot_for(new, palettes)
    new.pop("hash", None)
    new["hash"] = compute_style_hash(new)
    return new


def style_summary(style: dict | None) -> dict | None:
    if not style:
        return None
    rules = style.get("rules") or {}
    return {
        "id": style.get("id"),
        "name": style.get("name"),
        "version": style.get("version"),
        "hash": style.get("hash"),
        "base_unit": style.get("base_unit"),
        "pixel_scale": style.get("pixel_scale"),
        "master_palette": style.get("master_palette"),
        "reference_resolution": style.get("reference_resolution"),
        "palette_family": style.get("palette_family"),
        "outline": (rules.get("outline") or {}).get("mode", "none"),
        "max_colors_per_asset": rules.get("max_colors_per_asset"),
        "sizes": rules.get("sizes"),
    }


def style_presets_payload() -> list[dict]:
    out = []
    for sid, preset in STYLE_PRESETS.items():
        out.append({"id": sid, "name": preset["name"], "master_palette": preset.get("master_palette", ""), "rules": preset["rules"], "palette_family": preset["palette_family"]})
    return out


def size_rule_for_kind(style: dict | None, kind: str, art: dict | None = None) -> list[int]:
    rules = (style or {}).get("rules") or {}
    sizes = rules.get("sizes") or {}
    if str(kind).startswith("art.tileset"):
        if art and isinstance(art.get("tile"), dict) and art["tile"].get("size") is not None:
            return [int(art["tile"]["size"])]
        return list(sizes.get("tile") or [])
    if str(kind) == "art.icon":
        return list(sizes.get("icon") or [])
    if str(kind) == "art.prop":
        return list(sizes.get("prop") or [])
    if str(kind).startswith("art.ui"):
        return list(sizes.get("ui") or [])
    return []


def check_asset_against_style(style: dict, spec: dict, frames: list, palettes: dict | None = None, art_meta: dict | None = None) -> list[dict]:
    """生成产物 versus 风格档：返回 issues 列表（code/severity/message/hint）。"""
    issues: list[dict] = []
    rules = style.get("rules") or {}
    kind = spec.get("kind", "")
    domain = spec.get("domain") or ("art" if str(kind).startswith("art.") else "vfx")
    art = art_meta or spec.get("art") or {}
    palettes = palettes or load_palettes()
    palette = palettes.get(spec.get("palette")) or {}
    role_colors = palette.get("roles") or {}

    def add(code: str, severity: str, message: str, hint: str = "") -> None:
        issues.append({"code": code, "severity": severity, "message": message, "hint": hint})

    # 1) 调色板必须在 palette_family
    allowed = allowed_palette_ids(style)
    if allowed and spec.get("palette") not in allowed:
        add("W_COLOR_OUTSIDE_PALETTE", "warning", f"调色板 {spec.get('palette')} 不在当前风格 palette_family 中", f"改用：{', '.join(sorted(allowed))}")
    # 2) 颜色数
    max_colors = int(rules.get("max_colors_per_asset") or 12)
    colors = set()
    for fr in frames or []:
        if fr is None or getattr(fr, "size", 0) == 0:
            continue
        rgba = fr.reshape(-1, 4)
        opaque = rgba[rgba[:, 3] > 0]
        for row in opaque:
            colors.add((int(row[0]), int(row[1]), int(row[2])))
    if len(colors) > max_colors:
        add("W_COLOR_OUTSIDE_PALETTE", "warning", f"实际颜色数 {len(colors)} 超出风格上限 {max_colors}", "收敛调色板或减少角色映射")
    if domain != "art":
        return issues
    # 3) 描边
    outline_rule = rules.get("outline") or {}
    if outline_rule.get("mode", "none") != "none":
        outline_meta = (spec.get("post") or {}).get("outline") or art.get("outline") or (art.get("post") or {}).get("outline")
        outline_pixels = int(art.get("outline_pixels") or 0) if art.get("outline_pixels") is not None else None
        missing = not outline_meta or str(outline_meta).lower() in ("none", "false")
        if outline_pixels is not None and outline_pixels <= 0:
            missing = True
        if missing:
            add("W_MISSING_OUTLINE", "warning", "美术资产缺少风格要求的描边", f"按风格 rules.outline.mode={outline_rule.get('mode')} 渲染")
    # 4) 透明通道
    if (rules.get("alpha") or {}).get("mode") == "crisp":
        soft = 0
        for fr in frames or []:
            if fr is None:
                continue
            a = fr[..., 3]
            soft += int(((a > 0) & (a < 255)).sum())
        if soft > 0:
            add("W_ALPHA_SOFT", "warning", f"存在 {soft} 个半透明像素，不符合 crisp alpha 规则", "使用硬边像素或按风格量化透明度")
    # 5) 尺寸
    allowed_sizes = size_rule_for_kind(style, kind, art)
    if allowed_sizes:
        if str(kind).startswith("art.tileset"):
            tile = art.get("tile") or {}
            size_val = int(tile.get("size") or spec.get("canvas", {}).get("width", 0))
            unit_name = "tile"
        else:
            size_val = int(spec.get("canvas", {}).get("width", 0))
            unit_name = "canvas"
        h_val = int(spec.get("canvas", {}).get("height", 0))
        bad = size_val not in allowed_sizes or (not str(kind).startswith("art.tileset") and h_val != size_val and h_val not in allowed_sizes)
        if bad:
            add("W_SIZE_NOT_IN_STYLE", "warning", f"{unit_name} 尺寸 {size_val}×{h_val} 不在风格允许尺寸 {allowed_sizes} 中", "切换到规则允许的尺寸或 patch style.rules.sizes")
    # 6) 地砖接缝
    if str(kind).startswith("art.tileset"):
        ts = art.get("tiles") or []
        seam_issues = 0
        for t in ts:
            if t.get("mask") == 15 and t.get("seam_ratio") is not None and float(t.get("seam_ratio")) > 0.35:
                seam_issues += 1
        if seam_issues:
            add("W_TILE_SEAM", "warning", f"{seam_issues} 块内部地砖存在明显接缝", "检查 pattern_fill 的 tileable 周期与边缘处理")
    # 7) 九宫格
    ns = art.get("nine_slice")
    if ns is not None:
        if not isinstance(ns, dict) or not all(isinstance(ns.get(k), int) and not isinstance(ns.get(k), bool) and ns.get(k) >= 0 for k in ("left", "top", "right", "bottom")):
            add("W_NINE_SLICE_MISMATCH", "warning", "nine_slice 边距格式非法", "应为 {left,top,right,bottom} 非负整数")
        else:
            w = int(spec.get("canvas", {}).get("width", 0))
            h = int(spec.get("canvas", {}).get("height", 0))
            if ns["left"] + ns["right"] >= w or ns["top"] + ns["bottom"] >= h:
                add("W_NINE_SLICE_MISMATCH", "warning", f"nine_slice 边距 {ns} 与画布 {w}×{h} 冲突", "左右/上下边距之和需小于对应尺寸")
    # 8) placeholder
    if art.get("quality") == "placeholder":
        add("E_PLACEHOLDER_BLOCKED", "error", "资产标记为 placeholder，禁止作为最终交付导出", "替换为 final 资产或显式 allow_placeholder")
    return issues


def describe_style_result(style: dict, issues: list[dict], scope: str, *, checked: int = 1, strict: bool = False, truncated: bool = False) -> dict:
    out: list[dict] = []
    for it in issues:
        it = dict(it)
        if strict and it.get("severity") == "warning":
            it = dict(it)
            it["severity"] = "error"
            it["strict_upgraded"] = True
        out.append(it)
    issues = out
    errors = sum(1 for i in issues if i.get("severity") == "error")
    warnings = sum(1 for i in issues if i.get("severity") == "warning")
    return {
        "ok": errors == 0,
        "scope": scope,
        "strict": strict,
        "style": {"id": style.get("id"), "version": style.get("version"), "hash": style.get("hash")},
        "summary": {"checked": checked, "errors": errors, "warnings": warnings, "issues": len(issues)},
        "issues": issues,
        "truncated": truncated,
    }
