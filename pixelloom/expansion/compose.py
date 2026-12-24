"""多资产拼接与挂载合成：层、遮罩、混合模式、锚点对齐、时序对齐、目标挂载。

输出帧序列（list[np.ndarray] RGBA）+ 结构化 composition info。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from ..art.render import GLYPHS_3X5
from ..palettes import load_palettes
from ..render.colorize import limited_palette
from .catalog import asset_dir, get_asset, meta_events, suggest_ids
from .modifiers import ModifierError, apply_modifiers, normalize_modifiers
from .taxonomy import ATTACH_MODES, FAMILIES

BLEND_MODES = ("normal", "add", "multiply", "screen")
MASK_PRESETS = ("circle", "ellipse", "diamond", "rect", "left_half", "right_half", "top_half", "bottom_half", "ring", "none")
TARGET_KINDS = ("button", "bar", "panel", "text", "sprite", "screen", "environment")
TARGET_FOR_KIND = {"button": "ui", "bar": "ui", "panel": "ui", "text": "text", "sprite": "sprite", "screen": "screen", "environment": "environment"}
ASSET_ANCHOR_PRESETS = {"center": (0.5, 0.5), "top": (0.5, 0.0), "bottom": (0.5, 1.0), "left": (0.0, 0.5), "right": (1.0, 0.5), "top_left": (0.0, 0.0), "top_right": (1.0, 0.0), "bottom_left": (0.0, 1.0), "bottom_right": (1.0, 1.0)}

_FRAME_CACHE: dict[str, list[np.ndarray]] = {}


class ComposeError(ValueError):
    def __init__(self, code: str, message: str, hint: str = "", allowed: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.allowed = allowed or []

    def diag(self) -> dict:
        out = {"code": self.code, "message": self.message, "hint": self.hint, "retryable": False}
        if self.allowed:
            out["allowed"] = self.allowed
        return out


def load_asset_frames(asset_id: str) -> list[np.ndarray]:
    aid = str(asset_id or "")
    if aid in _FRAME_CACHE:
        return [f.copy() for f in _FRAME_CACHE[aid]]
    d = asset_dir(aid)
    if d is None:
        raise ComposeError("E_ASSET_UNKNOWN", f"未知资产「{aid}」", f"用 search_assets 检索；相近 id：{', '.join(suggest_ids(aid)) or '无'}", suggest_ids(aid))
    paths = sorted((d / "frames").glob("frame_*.png"))
    if not paths:
        raise ComposeError("E_ASSET_NO_FRAMES", f"资产「{aid}」缺少帧文件", "重新运行试点管线或检查 factory_v2/assets/<id>/frames")
    frames = [np.array(Image.open(p).convert("RGBA"), dtype=np.uint8) for p in paths]
    _FRAME_CACHE[aid] = frames
    return [f.copy() for f in frames]


def _pt(spec: Any, w: int, h: int, default=(0.5, 0.5)) -> tuple[float, float]:
    if spec is None:
        nx, ny = default
    elif isinstance(spec, str):
        if spec in ASSET_ANCHOR_PRESETS:
            nx, ny = ASSET_ANCHOR_PRESETS[spec]
        else:
            raise ComposeError("E_ANCHOR_ENUM", f"未知锚点「{spec}」", f"可选：{', '.join(ASSET_ANCHOR_PRESETS)} 或 {{x,y}}", list(ASSET_ANCHOR_PRESETS))
    elif isinstance(spec, dict):
        nx, ny = float(spec.get("x", default[0])), float(spec.get("y", default[1]))
        if abs(nx) > 1 or abs(ny) > 1:
            return float(nx), float(ny)
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        nx, ny = float(spec[0]), float(spec[1])
    else:
        raise ComposeError("E_ANCHOR_TYPE", "锚点必须为预设字符串或 {x,y}", "例如 \"center\" 或 {\"x\":0.5,\"y\":0.5}")
    return nx * w, ny * h


def _scale_frame(fr: np.ndarray, sx: float, sy: float) -> np.ndarray:
    if abs(sx - 1) < 1e-6 and abs(sy - 1) < 1e-6:
        return fr
    h, w = fr.shape[:2]
    nw, nh = max(1, int(round(w * sx))), max(1, int(round(h * sy)))
    return np.array(Image.fromarray(fr, "RGBA").resize((nw, nh), Image.NEAREST), dtype=np.uint8)


def _build_mask(mask: Any, cw: int, ch: int) -> np.ndarray:
    if mask is None or mask == "none":
        return np.ones((ch, cw), dtype=bool)
    params: dict[str, Any] = {}
    if isinstance(mask, str):
        mtype = mask
    elif isinstance(mask, dict):
        mtype = str(mask.get("type") or "ellipse")
        params = mask
    else:
        raise ComposeError("E_MASK_TYPE", "mask 必须为预设字符串或对象", "例如 \"circle\" 或 {\"type\":\"ellipse\",\"rx\":0.3}")
    if mtype not in MASK_PRESETS:
        raise ComposeError("E_MASK_UNKNOWN", f"未知遮罩「{mtype}」", f"可选：{', '.join(MASK_PRESETS)}", list(MASK_PRESETS))
    yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
    xn = (xx + 0.5) / cw
    yn = (yy + 0.5) / ch
    cx, cy = float(params.get("cx", 0.5)), float(params.get("cy", 0.5))
    invert = bool(params.get("invert", False))
    if mtype == "circle":
        r = float(params.get("r", 0.45))
        m = ((xn - cx) ** 2 + (yn - cy) ** 2) <= r * r
    elif mtype == "ellipse":
        rx, ry = float(params.get("rx", 0.45)), float(params.get("ry", 0.35))
        m = (((xn - cx) / max(1e-3, rx)) ** 2 + ((yn - cy) / max(1e-3, ry)) ** 2) <= 1.0
    elif mtype == "diamond":
        rx, ry = float(params.get("rx", 0.45)), float(params.get("ry", 0.45))
        m = (np.abs(xn - cx) / max(1e-3, rx) + np.abs(yn - cy) / max(1e-3, ry)) <= 1.0
    elif mtype == "ring":
        r_out = float(params.get("r", 0.45))
        r_in = float(params.get("inner", 0.65))
        dist = np.sqrt((xn - cx) ** 2 + (yn - cy) ** 2)
        m = (dist <= r_out) & (dist >= r_out * r_in)
    elif mtype == "rect":
        x, y = float(params.get("x", 0.1)), float(params.get("y", 0.1))
        w, h = float(params.get("w", 0.8)), float(params.get("h", 0.8))
        m = (xn >= x) & (xn <= x + w) & (yn >= y) & (yn <= y + h)
    elif mtype == "left_half":
        m = xn <= cx
    elif mtype == "right_half":
        m = xn >= cx
    elif mtype == "top_half":
        m = yn <= cy
    elif mtype == "bottom_half":
        m = yn >= cy
    else:
        m = np.ones((ch, cw), dtype=bool)
    return ~m if invert else m


def _blend(dst: np.ndarray, src: np.ndarray, blend: str, opacity: float) -> np.ndarray:
    """RGBA 帧叠加：支持 normal/add/multiply/screen（预乘 alpha 合成）。"""
    d = dst.astype(np.float32) / 255.0
    s = src.astype(np.float32) / 255.0
    sa = s[..., 3:4] * float(opacity)
    da = d[..., 3:4]
    pd = d[..., :3] * da
    ps = s[..., :3] * sa
    if blend == "normal":
        po = ps + pd * (1.0 - sa)
        ao = sa + da * (1.0 - sa)
    elif blend == "add":
        po = np.clip(pd + ps, 0.0, 1.0)
        ao = np.clip(da + sa * (1.0 - da), 0.0, 1.0)
    elif blend == "screen":
        po = pd + ps - pd * ps
        ao = sa + da - sa * da
    elif blend == "multiply":
        po = pd * (1.0 - sa) + pd * ps
        ao = sa + da - sa * da
    else:
        raise ComposeError("E_BLEND_UNKNOWN", f"未知混合模式「{blend}」", f"可选：{', '.join(BLEND_MODES)}", list(BLEND_MODES))
    rgb = np.where(ao > 1e-5, po / np.maximum(ao, 1e-5), 0.0)
    out = np.concatenate([np.clip(rgb, 0.0, 1.0), np.clip(ao, 0.0, 1.0)], axis=-1)
    return np.rint(out * 255.0).astype(np.uint8)


def _layer_asset_id(layer: dict, slots: dict, recipe: dict | None) -> str:
    aid = layer.get("asset_id") or layer.get("id")
    if not aid and layer.get("slot"):
        slot_name = layer["slot"]
        if slot_name in slots:
            aid = slots[slot_name]
        elif recipe and slot_name in (recipe.get("slots") or {}):
            aid = (recipe["slots"][slot_name] or {}).get("default")
    if not aid:
        raise ComposeError("E_LAYER_ASSET_MISSING", "图层缺少 asset_id 或可解析的 slot", "为每层提供 asset_id，或传入 slots 覆盖 recipe 槽位")
    return str(aid)


def _normalize_layer(layer: dict, slots: dict, recipe: dict | None, meta_cache: dict[str, dict]) -> dict:
    if not isinstance(layer, dict):
        raise ComposeError("E_LAYER_TYPE", "layers 必须为对象数组", '例如 [{"asset_id":"...","blend":"add"}]')
    aid = _layer_asset_id(layer, slots, recipe)
    meta = get_asset(aid)
    if meta is None:
        raise ComposeError("E_ASSET_UNKNOWN", f"未知资产「{aid}」", f"用 search_assets 检索；相近 id：{', '.join(suggest_ids(aid)) or '无'}", suggest_ids(aid))
    if recipe and layer.get("slot"):
        sdef = (recipe.get("slots") or {}).get(layer["slot"]) or {}
        fams = sdef.get("accepts_families")
        if fams and meta.get("effect_family") not in fams:
            raise ComposeError(
                "E_SLOT_ASSET_INCOMPATIBLE",
                f"资产「{aid}」（{meta.get('effect_family')}）不能填入槽位 {layer['slot']}（仅接受 {', '.join(fams)}）",
                f'用 search_assets(effect_family="{fams[0]}") 选择可替换资产，或省略 slots 使用默认值 {sdef.get("default")}',
                list(fams),
            )
    meta_cache[aid] = meta
    blend = str(layer.get("blend", layer.get("blend_mode", meta.get("blend_mode", "normal"))))
    if blend not in BLEND_MODES:
        raise ComposeError("E_BLEND_UNKNOWN", f"未知混合模式「{blend}」", f"可选：{', '.join(BLEND_MODES)}", list(BLEND_MODES))
    mask = layer.get("mask")
    if mask is not None and not isinstance(mask, (str, dict)):
        raise ComposeError("E_MASK_TYPE", "mask 必须为字符串预设或对象", f"可选：{', '.join(MASK_PRESETS)}")
    if isinstance(mask, str) and mask not in MASK_PRESETS:
        raise ComposeError("E_MASK_UNKNOWN", f"未知遮罩「{mask}」", f"可选：{', '.join(MASK_PRESETS)}", list(MASK_PRESETS))
    if isinstance(mask, dict) and str(mask.get("type", "ellipse")) not in MASK_PRESETS:
        raise ComposeError("E_MASK_UNKNOWN", f"未知遮罩「{mask.get('type')}」", f"可选：{', '.join(MASK_PRESETS)}", list(MASK_PRESETS))
    opacity = float(layer.get("opacity", 1.0))
    opacity = max(0.0, min(1.0, opacity))
    scale = float(layer.get("scale", 1.0))
    scale = max(0.5, min(2.0, scale))
    out = {
        "asset_id": aid,
        "asset_type": meta["type"],
        "family": meta["effect_family"],
        "blend": blend,
        "opacity": round(opacity, 4),
        "mask": mask,
        "anchor": layer.get("anchor", layer.get("asset_anchor", "center")),
        "target_anchor": layer.get("target_anchor", layer.get("align", "center")),
        "offset": layer.get("offset") or {"x": 0, "y": 0},
        "offset_frames": int(layer.get("offset_frames", layer.get("offset", 0)) if not isinstance(layer.get("offset"), dict) else layer.get("offset_frames", 0)),
        "align_event": layer.get("align_event") or layer.get("at_event"),
        "to_event": layer.get("to_event", "impact"),
        "duration": layer.get("duration"),
        "repeat": layer.get("repeat", layer.get("repeat_mode")),
        "loop": layer.get("loop"),
        "flip": layer.get("flip"),
        "scale": round(scale, 4),
        "slot": layer.get("slot"),
    }
    if layer.get("modifiers"):
        out["modifiers"] = layer.get("modifiers")
    return out


def normalize_plan(
    *,
    asset_ids: list[str] | None = None,
    assets: list[Any] | None = None,
    layers: list[dict] | None = None,
    slots: dict[str, str] | None = None,
    recipe: dict | None = None,
    canvas: dict | None = None,
    frames: int | None = None,
    fps: float | None = None,
    domain: str | None = None,
    modifiers: Any = None,
    seed: int | None = None,
) -> dict:
    slots = dict(slots or {})
    # recipe slots 默认值 + 校验可替换资产
    if recipe:
        for sname, sdef in (recipe.get("slots") or {}).items():
            if sname in slots and slots[sname] is not None:
                val = slots[sname]
                if isinstance(val, dict):
                    val = val.get("asset_id") or val.get("id")
                slots[sname] = val
            elif sname not in slots and isinstance(sdef, dict) and sdef.get("default") and str(sdef.get("type", "")) in ("asset", "string", "id", "enum"):
                if sdef.get("type") == "asset":
                    slots[sname] = sdef["default"]
    raw_layers: list[dict] = []
    if recipe and recipe.get("layers"):
        raw_layers = [copy.deepcopy(x) for x in recipe["layers"]]
        for layer in raw_layers:
            if layer.get("slot") and layer["slot"] in slots:
                layer["asset_id"] = slots[layer["slot"]]
    if assets:
        for a in assets:
            if isinstance(a, str):
                raw_layers.append({"asset_id": a})
            elif isinstance(a, dict):
                raw_layers.append(dict(a))
    if layers:
        raw_layers.extend([dict(x) for x in layers])
    if not raw_layers and asset_ids:
        for aid in asset_ids:
            raw_layers.append({"asset_id": aid})
    if not raw_layers:
        raise ComposeError("E_COMPOSE_EMPTY", "没有任何可组合的资产/图层", '传入 asset_ids 或 layers，例如 compose_effect(asset_ids=["fxv2_..."])')
    if recipe and recipe.get("composition"):
        comp_cfg = recipe["composition"]
        canvas = canvas or comp_cfg.get("canvas")
        frames = frames or comp_cfg.get("frames")
        fps = fps or comp_cfg.get("fps")
        modifiers = modifiers if modifiers is not None else comp_cfg.get("modifiers")
    meta_cache: dict[str, dict] = {}
    norm_layers = [_normalize_layer(l, slots, recipe, meta_cache) for l in raw_layers]
    # 画布
    if canvas:
        cw, ch = int(canvas.get("width", 64)), int(canvas.get("height", 64))
    else:
        cw = max(int(meta_cache[l["asset_id"]]["dimensions"]["canvas"]["width"]) for l in norm_layers)
        ch = max(int(meta_cache[l["asset_id"]]["dimensions"]["canvas"]["height"]) for l in norm_layers)
    cw, ch = max(16, min(256, cw)), max(16, min(256, ch))
    # 帧数 / fps
    max_assets_frames = max(int(meta_cache[l["asset_id"]]["frames"]) for l in norm_layers)
    total_frames = int(frames or max_assets_frames)
    total_frames = max(1, min(64, total_frames))
    fps_val = float(fps or meta_cache[norm_layers[0]["asset_id"]].get("fps") or 24)
    comp_seed = int(seed if seed is not None else int.from_bytes(hashlib.sha256("|".join(l["asset_id"] for l in norm_layers).encode()).digest()[:4], "little")) & 0x7FFFFFFF
    global_impact = max(1, min(total_frames - 1, int(round(total_frames * 0.25))))
    events_out = [{"name": "impact", "frame": global_impact}]
    # 时序对齐
    for l in norm_layers:
        meta = meta_cache[l["asset_id"]]
        evs = meta_events(meta)
        ev_map = {str(e.get("name")): int(e.get("frame", 0)) for e in evs}
        off = int(l["offset_frames"] or 0)
        if l["align_event"]:
            ev_name = str(l["align_event"])
            if ev_name in ev_map:
                target_frame = global_impact if l["to_event"] == "impact" else int(l.get("to_frame", global_impact))
                off += target_frame - ev_map[ev_name]
        l["effective_offset"] = off
        af = int(meta["frames"])
        span = int(l["duration"]) if l.get("duration") else af
        span = max(1, min(128, span))
        l["span"] = span
        l["asset_frames"] = af
        l["repeat_mode"] = l.get("repeat") or ("loop" if l.get("duration") and span > af else ("hold" if l.get("loop") is False and span > af else ("loop" if l.get("loop") else "once")))
        if l.get("duration") and span < af:
            l["repeat_mode"] = "trim"
    if not frames and not recipe:
        total_frames = max(total_frames, max(l["effective_offset"] + l["span"] for l in norm_layers))
        total_frames = max(1, min(64, total_frames))
    # 统一裁切到 total_frames
    for l in norm_layers:
        l["span"] = min(l["span"], max(1, total_frames - max(0, l["effective_offset"]))) if l["effective_offset"] >= 0 else l["span"]
    try:
        norm_mods, warnings, mod_seed = normalize_modifiers(modifiers, base_seed=comp_seed)
    except ModifierError as exc:
        raise ComposeError(exc.code, exc.message, exc.hint, exc.allowed) from exc
    return {
        "canvas": {"width": cw, "height": ch},
        "frames": total_frames,
        "fps": fps_val,
        "domain": domain or ("art" if all(l["asset_type"] == "art" for l in norm_layers) else "vfx"),
        "layers": norm_layers,
        "slots": slots,
        "modifiers": norm_mods,
        "modifier_warnings": warnings,
        "seed": comp_seed,
        "modifier_seed": mod_seed,
        "impact_frame": global_impact,
        "events": events_out,
        "recipe_id": (recipe or {}).get("id"),
    }


def compose_frames(plan: dict, *, apply_mods: bool = True) -> tuple[list[np.ndarray], dict]:
    cw, ch = plan["canvas"]["width"], plan["canvas"]["height"]
    total = int(plan["frames"])
    out_frames = [np.zeros((ch, cw, 4), dtype=np.uint8) for _ in range(total)]
    layer_info = []
    for layer in plan["layers"]:
        aid = layer["asset_id"]
        meta = get_asset(aid) or {}
        raw_frames = load_asset_frames(aid)
        # 每层独立修改器（可选）
        if layer.get("modifiers"):
            try:
                raw_frames, _mi = apply_modifiers(raw_frames, layer["modifiers"], base_seed=plan["seed"], events=meta_events(meta))
            except ModifierError as exc:
                raise ComposeError(exc.code, exc.message, exc.hint, exc.allowed) from exc
        ah, aw = raw_frames[0].shape[:2]
        # 缩放 + 翻转
        fl = layer.get("flip")
        if fl in ("x", "both"):
            raw_frames = [np.flip(f, axis=1).copy() for f in raw_frames]
        if fl in ("y", "both"):
            raw_frames = [np.flip(f, axis=0).copy() for f in raw_frames]
        s = float(layer.get("scale", 1.0))
        if abs(s - 1.0) > 1e-6:
            raw_frames = [_scale_frame(f, s, s) for f in raw_frames]
        ah2, aw2 = raw_frames[0].shape[:2]
        # 锚点对齐
        if layer.get("anchor") == "asset" and meta.get("anchor"):
            ax, ay = float(meta["anchor"].get("x", aw2 / 2)) * s, float(meta["anchor"].get("y", ah2 / 2)) * s
        else:
            ax, ay = _pt(layer.get("anchor"), aw2, ah2, default=(0.5, 0.5))
        tx, ty = _pt(layer.get("target_anchor"), cw, ch, default=(0.5, 0.5))
        off = layer.get("offset") or {}
        dx = int(round(tx - ax + float(off.get("x", 0))))
        dy = int(round(ty - ay + float(off.get("y", 0))))
        mask = _build_mask(layer.get("mask"), cw, ch)
        offset = int(layer["effective_offset"])
        span = int(layer["span"])
        af = len(raw_frames)
        mode = layer.get("repeat_mode", "once")
        for t in range(total):
            local = t - offset
            if local < 0 or local >= span:
                continue
            if local < af:
                src_idx = local
            elif mode == "trim":
                continue
            elif mode == "hold":
                src_idx = af - 1
            else:
                src_idx = local % af
            src = raw_frames[src_idx]
            if src.shape[0] != ch or src.shape[1] != cw or dx != 0 or dy != 0:
                canvas = np.zeros((ch, cw, 4), dtype=np.uint8)
                x0, y0 = max(0, dx), max(0, dy)
                x1, y1 = min(cw, dx + aw2), min(ch, dy + ah2)
                if x1 > x0 and y1 > y0:
                    canvas[y0:y1, x0:x1] = src[y0 - dy : y1 - dy, x0 - dx : x1 - dx]
                src = canvas
            if layer.get("mask") not in (None, "none"):
                src = src.copy()
                src[..., 3] = np.where(mask, src[..., 3], 0).astype(np.uint8)
            out_frames[t] = _blend(out_frames[t], src, layer["blend"], float(layer["opacity"]))
        layer_info.append(
            {
                "asset_id": aid,
                "family": layer["family"],
                "blend": layer["blend"],
                "opacity": layer["opacity"],
                "mask": layer["mask"],
                "anchor": layer["anchor"],
                "target_anchor": layer["target_anchor"],
                "offset_frames": offset,
                "span": span,
                "repeat_mode": mode,
                "scale": layer["scale"],
                "timing": "aligned" if layer.get("align_event") else "offset",
            }
        )
    info: dict[str, Any] = {
        "canvas": plan["canvas"],
        "frames": total,
        "fps": plan["fps"],
        "layers": layer_info,
        "seed": plan["seed"],
        "impact_frame": plan["impact_frame"],
        "modifiers": plan["modifiers"],
        "modifier_warnings": plan["modifier_warnings"],
        "modifier_seed": plan["modifier_seed"],
        "output_frames": total,
    }
    if apply_mods and plan.get("modifiers"):
        try:
            out_frames, mi = apply_modifiers(out_frames, plan["modifiers"], base_seed=plan["seed"], events=plan["events"])
        except ModifierError as exc:
            raise ComposeError(exc.code, exc.message, exc.hint, exc.allowed) from exc
        info["modifiers"] = mi["modifiers"]
        info["modifier_warnings"] = mi["warnings"]
        info["modifier_seed"] = mi["seed"]
        info["output_frames"] = len(out_frames)
    return out_frames, info


def resolve_attach_recipe(recipe: dict, slots: dict | None = None) -> list[dict]:
    """把挂载型 composition recipe 的 layers 按 slots 默认值/覆盖值解析成 overlays 列表。"""
    slots_arg = dict(slots or {})
    sdefs = recipe.get("slots") or {}
    overlays: list[dict] = []
    for layer in recipe.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        sname = layer.get("slot")
        sdef = sdefs.get(sname) or {}
        override = slots_arg.get(sname)
        aid = None
        extra_params: dict = {}
        if isinstance(override, dict):
            aid = override.get("asset_id") or override.get("id")
            extra_params = dict(override.get("params") or {})
        elif override:
            aid = override
        aid = aid or sdef.get("default") or layer.get("asset_id")
        if not aid:
            continue
        meta = get_asset(str(aid))
        if meta is None:
            raise ComposeError("E_ASSET_UNKNOWN", f"未知资产「{aid}」", f"用 search_assets 检索；相近 id：{', '.join(suggest_ids(str(aid))) or '无'}", suggest_ids(str(aid)))
        fams = sdef.get("accepts_families")
        if fams and meta.get("effect_family") not in fams:
            raise ComposeError(
                "E_SLOT_ASSET_INCOMPATIBLE",
                f"资产「{aid}」（{meta.get('effect_family')}）不能填入槽位 {sname}（仅接受 {', '.join(fams)}）",
                f'槽位 {sname} 默认 {sdef.get("default")}；可替换为同族资产',
                list(fams),
            )
        ov: dict[str, Any] = {"asset_id": str(aid)}
        for k in ("attach_mode", "blend", "opacity", "mask", "slot", "event"):
            if k in layer:
                ov[k] = layer[k]
        params = {**(layer.get("params") or {}), **extra_params}
        if params:
            ov["params"] = params
        overlays.append(ov)
    return overlays


# ---------------------------------------------------------------- 目标挂载
def _palette_colors(palette_id: str, n: int = 6) -> list[tuple[int, int, int]]:
    pal = load_palettes().get(palette_id) or load_palettes()["pal_ui_neutral"]
    hexes = limited_palette(pal, n)
    out = []
    for h in hexes:
        h = h.lstrip("#")
        out.append((int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
    while len(out) < 4:
        out.append(out[-1] if out else (200, 200, 200))
    return out


def _draw_text(draw: ImageDraw.ImageDraw, text: str, cx: int, cy: int, scale: int, color: tuple[int, int, int], spacing: int = 1) -> tuple[int, int, int, int]:
    glyphs = [GLYPHS_3X5.get(ch.upper(), GLYPHS_3X5["?"]) for ch in text]
    w = sum(3 for _ in glyphs) * scale + max(0, len(glyphs) - 1) * spacing * scale
    h = 5 * scale
    x = cx - w // 2
    y = cy - h // 2
    for g in glyphs:
        for gy, row in enumerate(g):
            for gx, chv in enumerate(row):
                if chv == "1":
                    draw.rectangle([x + gx * scale, y + gy * scale, x + gx * scale + scale - 1, y + gy * scale + scale - 1], fill=color + (255,))
        x += (3 + spacing) * scale
    return (cx - w // 2, cy - h // 2, w, h)


def render_target_base(target_kind: str, *, frames: int = 18, text: str = "READY", palette: str | None = None, params: dict | None = None) -> dict:
    if target_kind not in TARGET_KINDS:
        raise ComposeError("E_TARGET_UNKNOWN", f"未知挂载目标「{target_kind}」", f"可选：{', '.join(TARGET_KINDS)}", list(TARGET_KINDS))
    params = params or {}
    W, H = int(params.get("width", 64)), int(params.get("height", 64))
    W, H = max(16, min(256, W)), max(16, min(256, H))
    if palette:
        cols = _palette_colors(palette, 6)
    elif target_kind in ("button", "bar", "panel"):
        cols = _palette_colors(params.get("palette") or ("frost_azure" if params.get("blue") else "pal_ui_neutral"), 6)
    elif target_kind == "sprite":
        cols = _palette_colors("holy_gold", 6)
    else:
        cols = _palette_colors("pal_ui_neutral", 6)
    bg, mid, edge, hot, core, dark = (cols + cols)[:6]
    cx, cy = W // 2, H // 2
    rect = {"x": 0, "y": 0, "w": W, "h": H}
    anchor = {"x": cx, "y": cy}
    base_frames: list[np.ndarray] = []
    motion = params.get("motion") or {}
    amp = float(motion.get("amp_y", 0.0))
    speed = float(motion.get("speed", 0.5))
    for f in range(frames):
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        my = int(round(math.sin(2 * math.pi * speed * f / max(1, frames)) * amp))
        if target_kind == "button":
            bw, bh = W - 16, max(18, H // 3)
            x0, y0 = 8, cy - bh // 2
            rect = {"x": x0, "y": y0, "w": bw, "h": bh}
            draw.rectangle([x0, y0, x0 + bw - 1, y0 + bh - 1], fill=edge + (255,))
            draw.rectangle([x0 + 2, y0 + 2, x0 + bw - 3, y0 + bh - 3], fill=mid + (255,))
            draw.rectangle([x0 + 3, y0 + 3, x0 + bw - 4, y0 + 5], fill=hot + (255,))
            _draw_text(draw, str(params.get("label", "OK")), cx, cy + 1, max(1, min(3, H // 24)), core)
            anchor = {"x": cx, "y": cy}
        elif target_kind == "bar":
            bw, bh = W - 12, max(10, H // 5)
            x0, y0 = 6, cy - bh // 2
            rect = {"x": x0, "y": y0, "w": bw, "h": bh}
            draw.rectangle([x0, y0, x0 + bw - 1, y0 + bh - 1], fill=edge + (255,))
            fill_w = int((bw - 6) * float(params.get("progress", 0.65)))
            draw.rectangle([x0 + 3, y0 + 3, x0 + 3 + fill_w, y0 + bh - 4], fill=hot + (255,))
            draw.rectangle([x0 + 3, y0 + 3, x0 + 3 + fill_w, y0 + 4], fill=core + (255,))
            anchor = {"x": cx, "y": cy}
        elif target_kind == "panel":
            m = max(6, min(W, H) // 12)
            bw, bh = W - 2 * m, H - 2 * m
            x0, y0 = m, m
            rect = {"x": x0, "y": y0, "w": bw, "h": bh}
            draw.rectangle([x0, y0, x0 + bw - 1, y0 + bh - 1], fill=edge + (255,))
            draw.rectangle([x0 + 2, y0 + 2, x0 + bw - 3, y0 + bh - 3], fill=dark + (255,))
            hdr = max(8, bh // 4)
            draw.rectangle([x0 + 2, y0 + 2, x0 + bw - 3, y0 + hdr], fill=mid + (255,))
            draw.rectangle([x0 + 3, y0 + 3, x0 + bw - 4, y0 + 4], fill=hot + (255,))
            title = str(params.get("title", "QUEST"))
            _draw_text(draw, title, cx, y0 + hdr // 2 + 1, max(1, min(2, hdr // 8)), core)
            for li in range(3):
                ly = y0 + hdr + 6 + li * max(6, (bh - hdr - 10) // 3)
                if ly < y0 + bh - 6:
                    draw.rectangle([x0 + 8, ly, x0 + bw - 16 - li * 6, ly + 1], fill=mid + (255,))
            draw.rectangle([x0 + bw - 26, y0 + bh - 18, x0 + bw - 8, y0 + bh - 7], fill=hot + (255,))
            anchor = {"x": cx, "y": cy}
        elif target_kind == "text":
            txt = str(params.get("text", text))
            sc = max(2, min(6, H // 12))
            bx, by, bw, bh = _draw_text(draw, txt, cx, cy + my, sc, core)
            rect = {"x": bx - 2, "y": by - 2, "w": bw + 4, "h": bh + 4}
            anchor = {"x": cx, "y": cy + my}
        elif target_kind == "sprite":
            rows = [
                "....OOOO....",
                "...OMHHMO...",
                "...OMMMMO...",
                "....OEEO....",
                "...OMMMMO...",
                "..OMMMMMMO..",
                "..OMHMMEMO..",
                "...OMMMMO...",
                "...OMMMMO...",
                "..OMMMMMMO..",
                "..OEEOOEEO..",
                "..OEE..OEE..",
            ]
            sc = max(2, min(4, H // 22))
            gw, gh = 12 * sc, len(rows) * sc
            gx, gy = cx - gw // 2, cy - gh // 2 + 2 + my
            cmap = {"O": dark, "M": mid, "E": edge, "H": hot}
            for ry, row in enumerate(rows):
                for rx, chv in enumerate(row):
                    if chv in cmap:
                        draw.rectangle([gx + rx * sc, gy + ry * sc, gx + rx * sc + sc - 1, gy + ry * sc + sc - 1], fill=cmap[chv] + (255,))
            rect = {"x": gx, "y": gy, "w": gw, "h": gh}
            anchor = {"x": gx + gw // 2, "y": gy + gh // 2}
        elif target_kind == "screen":
            draw.rectangle([0, 0, W - 1, H - 1], fill=dark + (255,))
            draw.rectangle([0, int(H * 0.68), W - 1, H - 1], fill=edge + (255,))
            draw.rectangle([0, int(H * 0.68), W - 1, int(H * 0.68) + 1], fill=mid + (255,))
            draw.rectangle([W // 5, int(H * 0.3), W // 5 + 6, int(H * 0.3) + 6], fill=hot + (255,))
            draw.rectangle([int(W * 0.62), int(H * 0.52), int(W * 0.62) + 10, int(H * 0.52) + 10], fill=mid + (255,))
            draw.rectangle([int(W * 0.34), int(H * 0.58), int(W * 0.34) + 8, int(H * 0.58) + 8], fill=core + (255,))
            rect = {"x": 0, "y": 0, "w": W, "h": H}
            anchor = {"x": cx, "y": cy}
        else:  # environment
            draw.rectangle([0, 0, W - 1, H - 1], fill=dark + (255,))
            draw.rectangle([0, int(H * 0.6), W - 1, H - 1], fill=edge + (255,))
            draw.rectangle([int(W * 0.12), int(H * 0.2), int(W * 0.12) + 8, int(H * 0.2) + 8], fill=hot + (255,))
            draw.polygon([(int(W * 0.55), int(H * 0.6)), (int(W * 0.7), int(H * 0.38)), (int(W * 0.85), int(H * 0.6))], fill=mid + (255,))
            rect = {"x": 0, "y": 0, "w": W, "h": H}
            anchor = {"x": cx, "y": cy}
        base_frames.append(np.array(img, dtype=np.uint8))
    return {"kind": target_kind, "frames": base_frames, "width": W, "height": H, "rect": rect, "anchor": anchor, "palette": palette or "pal_ui_neutral"}


def normalize_attach_params(raw: dict | None) -> tuple[dict, list[dict]]:
    raw = raw or {}
    ranges = {
        "attach_scale": (0.5, 2.0, 1.0),
        "attach_opacity": (0.0, 1.0, 1.0),
        "attach_offset_x": (-64.0, 64.0, 0.0),
        "attach_offset_y": (-64.0, 64.0, 0.0),
    }
    out: dict[str, Any] = {}
    warns: list[dict] = []
    for k, (lo, hi, default) in ranges.items():
        val = raw.get(k, default)
        try:
            v = float(val)
        except (TypeError, ValueError):
            v = default
        c = max(lo, min(hi, v))
        if abs(c - v) > 1e-9:
            warns.append({"code": "W_ATTACH_CLAMPED", "path": f"/params/{k}", "message": f"{k}={v} 超出 [{lo:g},{hi:g}]，已收敛为 {c:g}", "hint": f"在 [{lo:g},{hi:g}] 内取值"})
        out[k] = round(c, 4)
    rep = raw.get("repeat", 1)
    try:
        rep_i = int(rep)
    except (TypeError, ValueError):
        rep_i = 1
    rep_i = max(1, min(4, rep_i))
    if rep_i != rep:
        warns.append({"code": "W_ATTACH_CLAMPED", "path": "/params/repeat", "message": f"repeat={rep} 超出 [1,4]，已收敛为 {rep_i}", "hint": "repeat 取值 1..4"})
    out["repeat"] = rep_i
    if "event_frame" in raw:
        try:
            out["event_frame"] = max(0, min(63, int(raw["event_frame"])))
        except (TypeError, ValueError):
            pass
    if "fit" in raw:
        fit = str(raw["fit"])
        if fit not in ("center", "stretch"):
            raise ComposeError("E_ATTACH_PARAM", f"params.fit=「{fit}」非法", "可选：center / stretch", ["center", "stretch"])
        out["fit"] = fit
    return out, warns


def attach_overlays(
    *,
    target_kind: str = "button",
    target_params: dict | None = None,
    overlays: list[dict] | None = None,
    overlay_id: str | None = None,
    attach_mode: str | None = None,
    params: dict | None = None,
    frames: int | None = None,
    modifiers: Any = None,
    seed: int = 0,
) -> tuple[list[np.ndarray], dict]:
    """把 1..N 个挂载特效贴到目标（button/bar/text/sprite/screen/environment）。"""
    if target_kind not in TARGET_KINDS:
        raise ComposeError("E_TARGET_UNKNOWN", f"未知挂载目标「{target_kind}」", f"可选：{', '.join(TARGET_KINDS)}", list(TARGET_KINDS))
    if not overlays and overlay_id:
        overlays = [{"asset_id": overlay_id, "attach_mode": attach_mode, "params": params}]
    if not overlays:
        raise ComposeError("E_ATTACH_EMPTY", "没有要挂载的特效", '传入 overlay_id 或 overlays=[{"asset_id":"..."}]')
    # 计算总帧数：取最大 overlay 帧数（或指定）
    metas: list[dict] = []
    for ov in overlays:
        aid = str(ov.get("asset_id") or ov.get("id") or "")
        meta = get_asset(aid)
        if meta is None:
            raise ComposeError("E_ASSET_UNKNOWN", f"未知挂载特效「{aid}」", f"用 search_assets(target=\"{TARGET_FOR_KIND[target_kind]}\") 检索；相近：{', '.join(suggest_ids(aid)) or '无'}", suggest_ids(aid))
        metas.append(meta)
    total = int(frames or max(int(m["frames"]) for m in metas))
    total = max(1, min(64, total))
    base = render_target_base(target_kind, frames=total, params=target_params or {})
    out_frames = [f.copy() for f in base["frames"]]
    rect, tanchor = base["rect"], base["anchor"]
    info_overlays = []
    warnings: list[dict] = []
    for ov, meta in zip(overlays, metas):
        aid = meta["id"]
        want_target = TARGET_FOR_KIND[target_kind]
        actual_target = meta.get("target", "ui")
        if actual_target != want_target and actual_target != "environment":
            raise ComposeError(
                "E_TARGET_MISMATCH",
                f"特效「{aid}」的 target={actual_target}，不能直接挂到 {target_kind}（{want_target}）",
                f"用 recommend_assets(target=\"{want_target}\") 或 search_assets(target=\"{want_target}\") 选择匹配特效",
                [want_target],
            )
        mode = str(ov.get("attach_mode") or meta.get("attach_mode") or "pinned")
        if mode not in ATTACH_MODES:
            raise ComposeError("E_ATTACH_MODE_UNKNOWN", f"未知 attach_mode「{mode}」", f"可选：{', '.join(ATTACH_MODES)}", list(ATTACH_MODES))
        ov_params, wn = normalize_attach_params(ov.get("params") or (params if len(overlays) == 1 else None))
        warnings.extend(wn)
        ov_frames = load_asset_frames(aid)
        oh, ow = ov_frames[0].shape[:2]
        evs = meta_events(meta)
        ev_map = {str(e.get("name")): int(e.get("frame", 0)) for e in evs}
        # 挂载偏移
        ox = float(ov_params["attach_offset_x"])
        oy = float(ov_params["attach_offset_y"])
        cx, cy = rect["x"] + rect["w"] / 2.0, rect["y"] + rect["h"] / 2.0
        if mode == "follow":
            # 跟随目标锚点；若目标带上下浮动，则逐帧跟随
            tx, ty = float(tanchor["x"] + ox), float(tanchor["y"] + oy)
            scale = float(ov_params["attach_scale"]) * (max(rect["w"], rect["h"]) / 64.0 if target_kind in ("sprite", "text", "screen", "panel") else 1.0)
            event_start = 0
            align_shift = 0
        elif mode == "event":
            event_start = int(ov_params.get("event_frame", 6 if target_kind in ("button", "panel") else max(1, total // 4)))
            event_name = str(ov.get("event") or "impact")
            src_ev = ev_map.get(event_name, ev_map.get("impact", 0))
            align_shift = src_ev
            tx, ty = float(cx + ox), float(cy + oy)
            scale = float(ov_params["attach_scale"]) * (max(rect["w"], rect["h"]) / 64.0 if target_kind in ("button", "bar", "sprite", "text", "panel", "screen") else 1.0)
        else:  # pinned
            tx, ty = float(cx + ox), float(cy + oy)
            if target_kind in ("button", "bar", "text", "panel"):
                fit_base = max(rect["w"], rect["h"]) / 44.0
            elif target_kind == "sprite":
                fit_base = max(rect["w"], rect["h"]) / 52.0
            elif target_kind == "screen":
                fit_base = max(rect["w"], rect["h"]) / 64.0
            else:
                fit_base = 1.0
            scale = float(ov_params["attach_scale"]) * fit_base
            event_start = 0
            align_shift = 0
        scale = max(0.4, min(2.0, scale))
        if abs(scale - 1.0) > 1e-6:
            ov_frames = [_scale_frame(f, scale, scale) for f in ov_frames]
        oh2, ow2 = ov_frames[0].shape[:2]
        spread = int(ov_params.get("repeat", 1))
        if mode in ("follow", "pinned") and spread > 1:
            ov_frames = ov_frames * spread
        blend = str(ov.get("blend") or meta.get("blend_mode") or "add")
        if blend not in BLEND_MODES:
            raise ComposeError("E_BLEND_UNKNOWN", f"未知混合模式「{blend}」", f"可选：{', '.join(BLEND_MODES)}", list(BLEND_MODES))
        opacity = float(ov_params["attach_opacity"]) * float(ov.get("opacity", 1.0))
        mask = _build_mask(ov.get("mask"), base["width"], base["height"])
        # 逐帧目标运动（follow 时同步位移）
        motion = (target_params or {}).get("motion") or {}
        amp = float(motion.get("amp_y", 0.0)) if mode == "follow" else 0.0
        speed = float(motion.get("speed", 0.5))
        for t in range(total):
            if t < event_start:
                continue
            if mode == "event":
                if spread <= 1 and t - event_start >= len(ov_frames):
                    # 事件类特效默认播完即停（可用 repeat 延长）
                    continue
                src_idx = (align_shift + (t - event_start)) % len(ov_frames)
            else:
                src_idx = t % len(ov_frames)
            src = ov_frames[src_idx]
            my = int(round(math.sin(2 * math.pi * speed * t / max(1, total)) * amp)) if amp else 0
            px = int(round(tx - ow2 / 2.0))
            py = int(round(ty - oh2 / 2.0 + my))
            canvas = np.zeros((base["height"], base["width"], 4), dtype=np.uint8)
            x0, y0 = max(0, px), max(0, py)
            x1, y1 = min(base["width"], px + ow2), min(base["height"], py + oh2)
            if x1 > x0 and y1 > y0:
                canvas[y0:y1, x0:x1] = src[y0 - py : y1 - py, x0 - px : x1 - px]
            if mask is not None and np.any(~mask):
                canvas = canvas.copy()
                canvas[..., 3] = np.where(mask, canvas[..., 3], 0).astype(np.uint8)
            out_frames[t] = _blend(out_frames[t], canvas, blend, opacity)
        info_overlays.append(
            {
                "asset_id": aid,
                "family": meta["effect_family"],
                "target": actual_target,
                "attach_mode": mode,
                "blend": blend,
                "opacity": round(opacity, 4),
                "scale": round(scale, 4),
                "event_start": event_start,
                "params": ov_params,
                "slot": ov.get("slot"),
            }
        )
    out_info: dict[str, Any] = {
        "target": {"kind": target_kind, "rect": rect, "anchor": tanchor, "width": base["width"], "height": base["height"]},
        "overlays": info_overlays,
        "frames": total,
        "fps": 24.0,
        "attach_warnings": warnings,
        "output_frames": total,
        "seed": int(seed),
    }
    if modifiers:
        try:
            out_frames, mi = apply_modifiers(out_frames, modifiers, base_seed=int(seed), events=[{"name": "impact", "frame": max(1, total // 4)}])
        except ModifierError as exc:
            raise ComposeError(exc.code, exc.message, exc.hint, exc.allowed) from exc
        out_info["modifiers"] = mi["modifiers"]
        out_info["modifier_warnings"] = mi["warnings"]
        out_info["modifier_seed"] = mi["seed"]
        out_info["output_frames"] = len(out_frames)
    return out_frames, out_info
