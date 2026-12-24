"""渲染管线：EffectSpec（已校验/规范化）→ RGBA uint8 帧序列。"""
from __future__ import annotations

from typing import Iterable

import numpy as np

from ..spec import model
from ..spec.validate import event_frames, resolve_at
from . import colorize, raster
from .raster import ATOM_RENDERERS, RenderContext
from .curves import eval_opacity


def effective_duration(layer: dict, spec: dict) -> int:
    """图层实际播放帧数：显式 duration > 原子 life / flash.duration > 剩余总帧数。"""
    frames = int(spec["timing"]["frames"])
    if layer.get("duration") is not None:
        return max(1, int(layer["duration"]))
    atom = layer.get("atom", {})
    atype = atom.get("type")
    meta = model.ATOM_SPECS.get(atype, {}).get("fields", {})
    if atype in ("particle_burst", "spark", "debris"):
        life = atom.get("life", meta.get("life", {}).get("default", [8, 16]))
        if isinstance(life, (list, tuple)):
            return max(1, int(max(life)))
        return max(1, int(life))
    if atype == "flash" and atom.get("duration") is not None:
        return max(1, int(atom["duration"]))
    start = resolve_at(layer.get("at", 0), event_frames(spec))
    return max(1, frames - max(0, start))


def _resolve_palette_for_layer(spec: dict, layer: dict, palettes: dict[str, dict]) -> dict:
    pid = layer.get("palette") or spec["palette"]
    pal = palettes.get(pid)
    if pal is None:
        raise ValueError(f"palette not found: {pid}")
    return pal


def render_frames(
    spec: dict,
    palettes: dict[str, dict] | None = None,
    *,
    palette_override: str | None = None,
    outline: bool | None = None,
    dither: bool = False,
    local_resolver=None,
    layer_ids: set[str] | None = None,
) -> list[np.ndarray]:
    """按规范化 EffectSpec 渲染全部帧，返回 list[uint8 H×W×4]。

    确定性：给定 seed、spec 与 engine_version，同输入必得同像素。
    layer_ids 非空时只渲染这些图层（用于导出分层 parts）。
    """
    if palettes is None:
        from ..palettes import load_palettes

        palettes = load_palettes()
    if palette_override:
        spec = {**spec, "palette": palette_override}
    W = int(spec["canvas"]["width"])
    H = int(spec["canvas"]["height"])
    total_frames = int(spec["timing"]["frames"])
    fps = float(spec["timing"]["fps"])
    seed = int(spec.get("seed", 0))
    yy, xx = np.mgrid[0:H, 0:W]
    yy = yy.astype(np.float32)
    xx = xx.astype(np.float32)
    evs = event_frames(spec)
    layers = spec.get("layers", [])
    if layer_ids is not None:
        layers = [l for l in layers if l.get("id") in layer_ids]
    layer_palettes = [ _resolve_palette_for_layer(spec, l, palettes) for l in layers ]
    starts = [resolve_at(l.get("at", 0), evs) for l in layers]
    durations = [effective_duration(l, spec) for l in layers]

    frames_out: list[np.ndarray] = []
    contexts: dict[int, RenderContext] = {}
    for f in range(total_frames):
        canvas_rgb = np.zeros((H, W, 3), np.float32)
        canvas_a = np.zeros((H, W), np.float32)
        for i, layer in enumerate(layers):
            start = starts[i]
            dur = durations[i]
            t = f - start
            if t < 0 or t >= dur:
                continue
            atom = layer.get("atom", {})
            renderer = ATOM_RENDERERS.get(atom.get("type"))
            if renderer is None:
                continue
            if i not in contexts:
                ox, oy = raster._origin_of(layer, spec)
                contexts[i] = RenderContext(
                    spec=spec,
                    layer=layer,
                    atom=atom,
                    palette=layer_palettes[i],
                    width=W,
                    height=H,
                    fps=fps,
                    seed=seed,
                    xx=xx,
                    yy=yy,
                    origin=(ox, oy),
                    angle_deg=float(layer.get("angle_deg", 0) or 0),
                    start=start,
                    duration=dur,
                    frame_total=total_frames,
                    local_resolver=local_resolver,
                )
            ctx = contexts[i]
            p = t / (dur - 1) if dur > 1 else 0.0
            opacity = eval_opacity(layer.get("opacity", 1.0), t)
            if opacity <= 0.0:
                continue
            energy = renderer(atom, ctx, t, p)
            if not energy:
                continue
            rgba_direct = energy.pop("__rgba__", None) if isinstance(energy, dict) else None
            if rgba_direct is not None:
                rgb_u8, alpha_direct = rgba_direct
                a = np.clip(alpha_direct.astype(np.float32), 0.0, 1.0) * opacity
                if not np.any(a > 0):
                    continue
                rgb = np.clip(rgb_u8.astype(np.float32), 0.0, 255.0)
            else:
                rgb, a = colorize.quantize_layer(
                    energy,
                    layer_palettes[i],
                    layer.get("role_map"),
                    dither=dither,
                )
                a = a * opacity
            blend = layer.get("blend", "normal")
            if blend == "add":
                canvas_rgb, canvas_a = colorize.composite_add(canvas_rgb, canvas_a, rgb, a)
            else:
                canvas_rgb, canvas_a = colorize.composite_over(canvas_rgb, canvas_a, rgb, a)
        frames_out.append(colorize.to_rgba8(canvas_rgb, canvas_a, crisp=True))

    outline_enabled = outline if outline is not None else (spec.get("export", {}).get("outline") == "outer")
    if outline_enabled:
        pal = palettes.get(spec["palette"], {})
        outline_hex = pal.get("roles", {}).get("outline", "#000000")
        colorize.apply_outline(frames_out, colorize.hex_to_rgb(outline_hex))
    # A3 像素规格收口：系统生成素材统一吸附到 ≤6 色离散色表；local_asset 用户原画保留原色不重绘
    has_local_asset = any((l.get("atom") or {}).get("type") == "local_asset" for l in spec.get("layers", []) or [])
    if not has_local_asset:
        base_pal = palettes.get(spec["palette"], {})
        colors = colorize.limited_palette(base_pal, colorize.DEFAULT_COLOR_LIMIT)
        frames_out = colorize.snap_frames_to_palette(frames_out, colors)
    return frames_out


def frame_stats(frames: Iterable[np.ndarray]) -> dict:
    """渲染统计：空帧比例、过曝比例、覆盖率等（给 lint 用）。"""
    frames = list(frames)
    n = len(frames)
    if n == 0:
        return {"frames": 0, "empty_frames": 0, "empty_ratio": 1.0, "overexposed_ratio": 0.0, "max_coverage": 0.0, "mean_coverage": 0.0, "colors": 0, "max_frame_colors": 0, "rgba_colors": 0}
    empty = 0
    over = 0
    covs = []
    color_set: set[tuple[int, int, int]] = set()
    rgba_set: set[tuple[int, int, int, int]] = set()
    max_frame_colors = 0
    for fr in frames:
        alpha = fr[..., 3]
        opaque = alpha > 0
        cov = float(opaque.mean())
        covs.append(cov)
        if cov == 0.0:
            empty += 1
        rgb = fr[..., :3][opaque]
        if rgb.size:
            bright = (rgb.min(axis=1) >= 250).mean()
            if bright > 0.25:
                over += 1
            uniq_rgb = np.unique(fr[..., :3][opaque], axis=0)
            max_frame_colors = max(max_frame_colors, int(len(uniq_rgb)))
            for row in uniq_rgb:
                color_set.add((int(row[0]), int(row[1]), int(row[2])))
            uniq_rgba = np.unique(fr.reshape(-1, 4), axis=0)
            for row in uniq_rgba:
                if row[3] > 0:
                    rgba_set.add((int(row[0]), int(row[1]), int(row[2]), int(row[3])))
    return {
        "frames": n,
        "empty_frames": empty,
        "empty_ratio": round(empty / n, 3),
        "overexposed_ratio": round(over / n, 3),
        "max_coverage": round(max(covs), 3),
        "mean_coverage": round(sum(covs) / n, 3),
        "colors": len(color_set),
        "max_frame_colors": max_frame_colors,
        "rgba_colors": len(rgba_set),
    }
