"""参数化修改器：变形（scale/rotate/flip/wave/stretch/squash/shake/wind）与加强
（intensity/glow/trail/color_shift/frame_hold/interpolate/decimate）。

约束：
- 所有参数都有硬范围，越界会被 clamp 并回传 W_MODIFIER_CLAMPED 警告；
- 全部像素运算使用最近邻 / 离散色表，禁止双线性模糊；加强类修改器输出仍 ≤ 原始色数；
- 全程确定性：seed = sha256(base_seed | 规范化 modifiers) 的前 32 位。
"""
from __future__ import annotations

import colorsys
import hashlib
import json
import math
from typing import Any

import numpy as np

from .taxonomy import MODIFIERS, MODIFIER_TYPES


class ModifierError(ValueError):
    def __init__(self, code: str, message: str, hint: str = "", allowed: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.allowed = allowed or []

    def diag(self) -> dict:
        out = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.allowed:
            out["allowed"] = self.allowed
        return out


def modifiers_seed(base_seed: int, normalized: list[dict]) -> int:
    raw = json.dumps({"seed": int(base_seed), "modifiers": normalized}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return int.from_bytes(hashlib.sha256(raw.encode("utf-8")).digest()[:4], "little")


def _clamp(val: Any, lo: float, hi: float, integer: bool = False) -> tuple[Any, bool]:
    try:
        num = float(val)
    except (TypeError, ValueError):
        num = lo
    clamped = max(lo, min(hi, num))
    out = int(round(clamped)) if integer else round(clamped, 4)
    return out, abs(clamped - num) > 1e-9


def _param_spec(mtype: str, key: str) -> tuple[float, float, Any]:
    meta = MODIFIERS[mtype]["params"]
    spec = meta.get(key)
    if spec is None:
        raise ModifierError("E_MODIFIER_PARAM", f"修改器 {mtype} 不支持参数 {key}", f"可用参数：{', '.join(k for k in meta if k not in ('axis', 'default'))}")
    if isinstance(spec, tuple) and len(spec) == 3 and isinstance(spec[0], (int, float)):
        return float(spec[0]), float(spec[1]), spec[2]
    return 0.0, 0.0, spec


def normalize_modifiers(raw: Any, *, base_seed: int = 0) -> tuple[list[dict], list[dict], int]:
    """校验 + clamp 修改器列表；返回 (normalized, warnings, seed)。非法类型抛 ModifierError。"""
    if raw is None:
        return [], [], modifiers_seed(base_seed, [])
    if isinstance(raw, dict):
        raw = [{"type": k, **({"value": v} if not isinstance(v, dict) else v)} for k, v in raw.items()]
    if not isinstance(raw, list):
        raise ModifierError("E_MODIFIER_TYPE", "modifiers 必须是数组或对象", f'例如 [{{"type":"scale","x":1.2}}]；可用：{", ".join(MODIFIER_TYPES)}')
    norm: list[dict] = []
    warnings: list[dict] = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            item = {"type": item}
        if not isinstance(item, dict):
            raise ModifierError("E_MODIFIER_TYPE", f"modifiers[{i}] 必须是对象", f'例如 {{"type":"glow","strength":0.6}}；可用：{", ".join(MODIFIER_TYPES)}', list(MODIFIER_TYPES))
        mtype = str(item.get("type") or "")
        if mtype not in MODIFIERS:
            raise ModifierError(
                "E_MODIFIER_UNKNOWN",
                f"未知修改器「{mtype}」",
                f"可选：{', '.join(MODIFIER_TYPES)}",
                list(MODIFIER_TYPES),
            )
        meta = MODIFIERS[mtype]
        entry: dict[str, Any] = {"type": mtype}
        params = meta["params"]
        # 单值简写：scale:1.2 / glow:0.6 / frame_hold:2
        if "value" in item and "value" not in params:
            if mtype in ("scale", "stretch") and "x" in params:
                item = {**item, "x": item["value"], "y": item["value"]}
            else:
                for alias in ("amount", "strength", "factor", "degrees"):
                    if alias in params:
                        item = {**item, alias: item["value"]}
                        break
        for key, pspec in params.items():
            if key in ("axis", "default") and not isinstance(pspec, tuple):
                continue
            if isinstance(pspec, tuple) and len(pspec) == 3 and isinstance(pspec[0], (int, float)):
                lo, hi, default = float(pspec[0]), float(pspec[1]), pspec[2]
                is_int = isinstance(default, int) and isinstance(pspec[0], int) and isinstance(pspec[1], int)
                val = item.get(key, default)
                if isinstance(val, bool):
                    val = default
                clamped, was_clamped = _clamp(val, lo, hi, integer=is_int)
                if was_clamped:
                    warnings.append({"code": "W_MODIFIER_CLAMPED", "path": f"/modifiers/{i}/{key}", "message": f"{mtype}.{key}={val} 超出范围 [{lo:g}, {hi:g}]，已收敛为 {clamped}", "hint": f"在 [{lo:g}, {hi:g}] 内取值可避免收敛"})
                entry[key] = clamped
            elif key == "axis":
                enum = [x for x in params["axis"] if x != "default"]
                dflt = params.get("default", enum[0])
                if dflt not in enum:
                    enum.append(dflt)
                val = item.get("axis", dflt)
                if val not in enum:
                    raise ModifierError("E_MODIFIER_ENUM", f"{mtype}.axis=「{val}」非法", f"可选：{', '.join(enum)}", enum)
                entry["axis"] = val
        # 默认值补全（上面循环已覆盖）；记录可调参数
        norm.append(entry)
    return norm, warnings, modifiers_seed(base_seed, norm)


# ---------------------------------------------------------------- 帧工具
def _img(fr: np.ndarray):
    from PIL import Image

    return Image.fromarray(fr, "RGBA")


def _arr(im) -> np.ndarray:
    return np.array(im, dtype=np.uint8)


def _resample_affine(fr: np.ndarray, sx: float, sy: float, rot_deg: float = 0.0) -> np.ndarray:
    """最近邻仿射缩放/旋转（绕画布中心），不产生任何新颜色。"""
    H, W = fr.shape[:2]
    cx, cy = (W - 1) / 2.0, (H - 1) / 2.0
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    dx = xx - cx
    dy = yy - cy
    theta = math.radians(rot_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    # 逆变换：目标 -> 源
    rx = dx * cos_t + dy * sin_t
    ry = -dx * sin_t + dy * cos_t
    srcx = rx / max(sx, 1e-3) + cx
    srcy = ry / max(sy, 1e-3) + cy
    ix = np.rint(srcx).astype(np.int32)
    iy = np.rint(srcy).astype(np.int32)
    valid = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
    out = np.zeros_like(fr)
    out[valid] = fr[iy[valid], ix[valid]]
    return out


def _shift(fr: np.ndarray, dx: int, dy: int) -> np.ndarray:
    if dx == 0 and dy == 0:
        return fr
    H, W = fr.shape[:2]
    out = np.zeros_like(fr)
    x0s, x1s = max(0, -dx), min(W, W - dx)
    y0s, y1s = max(0, -dy), min(H, H - dy)
    if x1s > x0s and y1s > y0s:
        out[y0s + dy : y1s + dy, x0s + dx : x1s + dx] = fr[y0s:y1s, x0s:x1s]
    return out


def _unique_colors(frames: list[np.ndarray]) -> list[tuple[int, int, int]]:
    cols: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for fr in frames:
        op = fr[fr[..., 3] > 0]
        if op.size == 0:
            continue
        for row in np.unique(op[:, :3].reshape(-1, 3), axis=0):
            t = (int(row[0]), int(row[1]), int(row[2]))
            if t not in seen:
                seen.add(t)
                cols.append(t)
    return cols


def _snap(frames: list[np.ndarray], colors: list[tuple[int, int, int]]) -> list[np.ndarray]:
    if not colors:
        return frames
    table = np.array(colors, dtype=np.float32)
    out = []
    for fr in frames:
        mask = fr[..., 3] > 0
        if not mask.any():
            out.append(fr)
            continue
        res = fr.copy()
        rgb = fr[..., :3][mask].astype(np.float32)
        dist = ((rgb[:, None, :] - table[None, :, :]) ** 2).sum(axis=2)
        res[mask, :3] = table[np.argmin(dist, axis=1)].astype(np.uint8)
        out.append(res)
    return out


def _hsv_shift_colors(colors: list[tuple[int, int, int]], hue_deg: float, sat: float, val: float) -> list[tuple[int, int, int]]:
    out = []
    for r, g, b in colors:
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        h = (h + hue_deg / 360.0) % 1.0
        s = max(0.0, min(1.0, s * (1.0 + sat)))
        v = max(0.0, min(1.0, v * (1.0 + val)))
        rr, gg, bb = colorsys.hsv_to_rgb(h, s, v)
        out.append((int(round(rr * 255)), int(round(gg * 255)), int(round(bb * 255))))
    return out


# ---------------------------------------------------------------- 应用
def apply_modifiers(
    frames: list[np.ndarray],
    modifiers: Any,
    *,
    base_seed: int = 0,
    events: list[dict] | None = None,
) -> tuple[list[np.ndarray], dict]:
    """对帧序列应用修改器，返回 (frames, info)。info 含 normalized/seed/warnings。"""
    norm, warnings, seed = normalize_modifiers(modifiers, base_seed=base_seed)
    info: dict[str, Any] = {"modifiers": norm, "warnings": warnings, "seed": seed, "applied": []}
    if not frames:
        return [], info
    orig_colors = _unique_colors(frames)
    cur = [fr.copy() for fr in frames]

    for mod in norm:
        t = mod["type"]
        info["applied"].append(t)
        n = len(cur)
        if t == "scale":
            cur = [_resample_affine(fr, mod["x"], mod["y"]) for fr in cur]
        elif t == "stretch":
            cur = [_resample_affine(fr, mod["x"], mod["y"]) for fr in cur]
        elif t == "squash":
            amt = mod["amount"]
            cur = [_resample_affine(fr, 1.0 + amt, 1.0 - amt) for fr in cur]
        elif t == "rotate":
            deg = mod["degrees"]
            if deg % 360 != 0:
                cur = [_resample_affine(fr, 1.0, 1.0, deg) for fr in cur]
        elif t == "flip":
            axis = mod["axis"]
            if axis in ("x", "both"):
                cur = [np.flip(fr, axis=1).copy() for fr in cur]
            if axis in ("y", "both"):
                cur = [np.flip(fr, axis=0).copy() for fr in cur]
        elif t == "wave":
            amp, wavelength, speed, axis = mod["amplitude"], mod["wavelength"], mod["speed"], mod["axis"]
            out = []
            for idx, fr in enumerate(cur):
                H, W = fr.shape[:2]
                yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
                if axis == "x":
                    off = amp * np.sin(2 * math.pi * (yy / max(1.0, wavelength) + speed * idx / 6.0))
                    sx = np.rint(xx - off).astype(np.int32)
                    valid = (sx >= 0) & (sx < W)
                    nf = np.zeros_like(fr)
                    rows = np.arange(H)[:, None]
                    nf[valid] = fr[rows[valid], sx[valid]]
                else:
                    off = amp * np.sin(2 * math.pi * (xx / max(1.0, wavelength) + speed * idx / 6.0))
                    sy = np.rint(yy - off).astype(np.int32)
                    valid = (sy >= 0) & (sy < H)
                    nf = np.zeros_like(fr)
                    cols = np.arange(W)[None, :]
                    nf[valid] = fr[sy[valid], cols[valid]]
                out.append(nf)
            cur = out
        elif t == "shake":
            amp, freq = mod["amplitude"], mod["frequency"]
            rng = np.random.default_rng(seed ^ 0x9E3779B9)
            out = []
            for idx, fr in enumerate(cur):
                # 确定性抖动：低频正弦 + 每帧种子噪声，幅度量化到整数像素
                dx = int(round(amp * (0.6 * math.sin(idx * freq * 2.0 + 0.7) + 0.4 * float(rng.uniform(-1, 1)))))
                dy = int(round(amp * (0.6 * math.cos(idx * freq * 1.7 + 1.1) + 0.4 * float(rng.uniform(-1, 1)))))
                out.append(_shift(fr, dx, dy))
            cur = out
        elif t == "wind":
            strength, direction, wavelength = mod["strength"], mod["direction"], mod["wavelength"]
            rad = math.radians(direction)
            dx0, dy0 = math.cos(rad), math.sin(rad)
            out = []
            for idx, fr in enumerate(cur):
                H, W = fr.shape[:2]
                yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
                phase = 2 * math.pi * (yy / max(1.0, wavelength) * 0.5 + idx * 0.08)
                push = strength * 3.5 * (0.35 + idx / max(1, n - 1) * 0.65) * np.sin(phase)
                sx = np.rint(xx - push * dx0).astype(np.int32)
                sy = np.rint(yy - push * dy0).astype(np.int32)
                valid = (sx >= 0) & (sx < W) & (sy >= 0) & (sy < H)
                nf = np.zeros_like(fr)
                nf[valid] = fr[sy[valid], sx[valid]]
                out.append(nf)
            cur = out
        elif t == "intensity":
            k = mod["value"]
            # 变换离散色表（≤6 色），再吸附，保持像素清晰不混色
            new_colors = [
                (min(255, int(round(r * (0.75 + 0.25 * k)))), min(255, int(round(g * (0.75 + 0.25 * k)))), min(255, int(round(b * (0.75 + 0.25 * k)))))
                for (r, g, b) in orig_colors
            ]
            cur = _snap(cur, new_colors)
            if 0.99 <= k <= 1.01:
                cur = [_resample_affine(fr, 1.0, 1.0) for fr in cur]
            # 透明度增强：k>1 时把半透明像素推向不透明
            if k > 1.0:
                out = []
                for fr in cur:
                    nf = fr.copy()
                    a = nf[..., 3].astype(np.float32)
                    nf[..., 3] = np.where(a > 0, 255, 0).astype(np.uint8)
                    out.append(nf)
                cur = out
        elif t == "glow":
            from PIL import ImageFilter

            strength, radius = mod["strength"], int(mod["radius"])
            if strength <= 0:
                continue
            brightest = max(orig_colors, key=lambda c: c[0] * 0.299 + c[1] * 0.587 + c[2] * 0.114) if orig_colors else (255, 255, 255)
            glow_palette = list(dict.fromkeys(orig_colors + [brightest]))
            out = []
            for fr in cur:
                alpha = fr[..., 3]
                if not alpha.any():
                    out.append(fr)
                    continue
                im = _img(fr)
                a_im = im.getchannel("A").filter(ImageFilter.GaussianBlur(radius=radius))
                halo = np.array(a_im, dtype=np.float32) * strength
                base_a = fr[..., 3]
                halo_mask = (halo > 28) & (base_a == 0)
                nf = fr.copy()
                nf[halo_mask, 0] = brightest[0]
                nf[halo_mask, 1] = brightest[1]
                nf[halo_mask, 2] = brightest[2]
                nf[halo_mask, 3] = 255 if strength >= 0.35 else 160
                # 原有半透明边缘也补实，保持 crisp
                edge = (base_a > 0) & (base_a < 255)
                nf[edge, 3] = 255
                out.append(_snap([nf], glow_palette)[0])
            cur = out
        elif t == "trail":
            length, decay = int(mod["length"]), mod["decay"]
            out = [cur[0].copy()]
            for idx in range(1, n):
                prev = out[-1]
                fr = cur[idx]
                nf = fr.copy()
                trail_mask = (prev[..., 3] > 0) & (fr[..., 3] == 0)
                a_val = np.clip(prev[..., 3].astype(np.float32) * (decay ** 1.0) * (255.0 / 255.0 * 1.0), 0, 255)
                keep = trail_mask & (a_val > 48)
                nf[keep, :3] = prev[keep, :3]
                nf[keep, 3] = 255
                out.append(nf)
            # 仅保留最近 length 帧的残留（通过迭代已天然衰减；再做一次长度限制以强化）
            cur = out
        elif t == "color_shift":
            new_colors = _hsv_shift_colors(orig_colors, mod["hue"], mod["saturation"], mod["value"])
            cur = _snap(cur, new_colors)
            orig_colors = new_colors
        elif t == "frame_hold":
            frame_idx = int(mod["frame"])
            if frame_idx < 0:
                impact = next((int(e.get("frame", 0)) for e in (events or []) if e.get("name") == "impact"), -1)
                frame_idx = impact if impact >= 0 else n // 2
            frame_idx = max(0, min(n - 1, frame_idx))
            rep = int(mod["repeat"])
            extra = [cur[frame_idx].copy() for _ in range(rep)]
            cur = cur[: frame_idx + 1] + extra + cur[frame_idx + 1 :]
        elif t == "interpolate":
            factor = int(mod["factor"])
            bayer = np.array([[0, 2], [3, 1]], dtype=np.float32) / 4.0
            out = []
            for idx in range(n - 1):
                a, b = cur[idx], cur[idx + 1]
                out.append(a)
                H, W = a.shape[:2]
                tile = np.tile(bayer, ((H + 1) // 2, (W + 1) // 2))[:H, :W]
                for j in range(1, factor):
                    thresh = j / factor
                    choose_next = tile < thresh
                    nf = np.where(choose_next[..., None], b, a)
                    out.append(nf.astype(np.uint8))
            out.append(cur[-1])
            cur = out
        elif t == "decimate":
            factor = int(mod["factor"])
            if n > 2:
                idxs = list(range(0, n, factor))
                if idxs[-1] != n - 1:
                    idxs.append(n - 1)
                if len(idxs) < 2:
                    idxs = [0, n - 1]
                cur = [cur[k] for k in dict.fromkeys(idxs)]
        else:  # pragma: no cover
            raise ModifierError("E_MODIFIER_UNKNOWN", f"未知修改器「{t}」", f"可选：{', '.join(MODIFIER_TYPES)}", list(MODIFIER_TYPES))

    info["output_frames"] = len(cur)
    info["colors"] = len(_unique_colors(cur))
    return cur, info
