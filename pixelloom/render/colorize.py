"""调色板量化与图层合成：强度能量 → 索引色 RGBA → normal/add 合成 → 像素色数收口。"""
from __future__ import annotations

import numpy as np

# 2×2 Bayer 矩阵（有序抖动，默认关闭）
_BAYER2 = np.array([[0.0, 2.0], [3.0, 1.0]], dtype=np.float32) / 4.0

# A3 像素规格：每套/每帧最多 6 种可见 RGB 颜色（色板 ramp 5 档 + outline/accent 1 档）
DEFAULT_COLOR_LIMIT = 6


def limited_palette(palette: dict, max_colors: int = DEFAULT_COLOR_LIMIT) -> list[str]:
    """从调色板派生 ≤max_colors 的离散成品色表：ramp 优先，再补 outline/spark/glow 等角色。"""
    colors: list[str] = []
    seen: set[str] = set()

    def add(hex_color: str | None) -> None:
        if not hex_color:
            return
        key = hex_color.lower()
        if key in seen:
            return
        seen.add(key)
        colors.append(hex_color)

    for c in palette.get("ramp", []) or []:
        add(c)
        if len(colors) >= max_colors:
            break
    roles = palette.get("roles", {}) or {}
    for role in ("outline", "spark", "glow", "smoke", "hot", "mid", "edge", "dark", "core"):
        if len(colors) >= max_colors:
            break
        add(roles.get(role))
    return colors[:max_colors]


def snap_frames_to_palette(frames: list[np.ndarray], colors: list[str]) -> list[np.ndarray]:
    """把每帧可见像素的 RGB 吸附到最近邻的有限色表（保留 alpha），消除 add 混色与半透明混色。"""
    if not colors:
        return frames
    table = np.array([hex_to_rgb(c) for c in colors], dtype=np.float32)
    out: list[np.ndarray] = []
    for fr in frames:
        mask = fr[..., 3] > 0
        if not mask.any():
            out.append(fr)
            continue
        snapped = fr.copy()
        rgb = fr[..., :3][mask].astype(np.float32)
        dist = ((rgb[:, None, :] - table[None, :, :]) ** 2).sum(axis=2)
        idx = np.argmin(dist, axis=1)
        snapped[mask, :3] = table[idx].astype(np.uint8)
        out.append(snapped)
    return out


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.strip().lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _bayer_tile(h: int, w: int) -> np.ndarray:
    reps_y = (h + 1) // 2
    reps_x = (w + 1) // 2
    return np.tile(_BAYER2, (reps_y, reps_x))[:h, :w]


def quantize_role_buffer(energy: np.ndarray, role: str, palette: dict, dither: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """单个角色能量缓冲 → (rgb float32[H,W,3] 0..255, alpha float32[H,W], mask bool[H,W])。"""
    h, w = energy.shape
    e = np.clip(energy.astype(np.float32), 0.0, 1.0)
    if dither:
        # Bayer 抖动：在档位边界附近扰动，制造有序抖动过渡
        e = np.clip(e + (_bayer_tile(h, w) - 0.375) * (1.0 / max(len(palette.get("ramp", [1, 1])), 1)), 0.0, 1.0)
    roles = palette.get("roles", {})
    ramp = palette.get("ramp", [])
    ramp_roles = palette.get("ramp_roles", [])
    rgb = np.zeros((h, w, 3), np.float32)
    alpha = np.zeros((h, w), np.float32)

    if role in ramp_roles and ramp and len(ramp) == len(ramp_roles):
        n = len(ramp)
        idx = np.clip(np.floor((1.0 - e) * n).astype(np.int64), 0, n - 1)
        visible = e >= 0.07
        colors = np.array([hex_to_rgb(c) for c in ramp], dtype=np.float32)
        picked = colors[idx]
        rgb[visible] = picked[visible]
        alpha[visible] = 1.0
        return rgb, alpha, visible

    color_hex = roles.get(role)
    if not color_hex:
        # 角色不在调色板里时退到 ramp 最低档，保证不会渲染出错误颜色
        color_hex = ramp[-1] if ramp else "#ffffff"
    r, g, b = hex_to_rgb(color_hex)
    if role == "glow":
        tiers = np.clip(np.floor(e * 4.0).astype(np.int64), 0, 3)
        alpha_map = np.array([0.0, 0.38, 0.62, 0.85, 1.0], dtype=np.float32)
        visible = e >= 0.08
        alpha = np.where(visible, alpha_map[np.clip(tiers + 1, 0, 4)], 0.0)
        rgb[visible] = (r, g, b)
        return rgb, alpha, visible
    visible = e >= 0.12
    rgb[visible] = (r, g, b)
    alpha[visible] = 1.0
    return rgb, alpha, visible


def quantize_layer(energy_by_role: dict[str, np.ndarray], palette: dict, role_map: dict | None = None, dither: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """多层角色能量合成一层 RGBA（直通 alpha，rgb 0..255）。"""
    role_map = role_map or {}
    mapped: dict[str, np.ndarray] = {}
    for role, buf in energy_by_role.items():
        target = role_map.get(role, role)
        if target in mapped:
            mapped[target] = np.maximum(mapped[target], buf)
        else:
            mapped[target] = buf
    order = sorted(mapped.keys(), key=lambda r: (0 if r == "glow" else (1 if r == "smoke" else 2), r))
    shape = next(iter(mapped.values())).shape if mapped else (1, 1)
    premult = np.zeros((shape[0], shape[1], 3), np.float32)
    acc_a = np.zeros((shape[0], shape[1]), np.float32)
    for role in order:
        rgb, a, visible = quantize_role_buffer(mapped[role], role, palette, dither=dither)
        if not np.any(visible):
            continue
        inv = (1.0 - a)[..., None]
        premult = rgb * a[..., None] + premult * inv
        acc_a = a + acc_a * (1.0 - a)
    out_rgb = np.zeros_like(premult)
    nz = acc_a > 1e-6
    out_rgb[nz] = premult[nz] / acc_a[nz][:, None]
    return out_rgb, acc_a


def composite_over(canvas_rgb: np.ndarray, canvas_a: np.ndarray, src_rgb: np.ndarray, src_a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    out_a = src_a + canvas_a * (1.0 - src_a)
    premult = src_rgb * src_a[..., None] + canvas_rgb * (canvas_a * (1.0 - src_a))[..., None]
    out_rgb = np.zeros_like(canvas_rgb)
    nz = out_a > 1e-6
    out_rgb[nz] = premult[nz] / out_a[nz][:, None]
    return out_rgb, out_a


def composite_add(canvas_rgb: np.ndarray, canvas_a: np.ndarray, src_rgb: np.ndarray, src_a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    out_rgb = np.clip(canvas_rgb + src_rgb * src_a[..., None], 0.0, 255.0)
    out_a = np.clip(canvas_a + src_a * (1.0 - canvas_a), 0.0, 1.0)
    return out_rgb, out_a


def to_rgba8(rgb: np.ndarray, alpha: np.ndarray, *, crisp: bool = True) -> np.ndarray:
    h, w = alpha.shape
    out = np.zeros((h, w, 4), np.uint8)
    a8 = alpha * 255.0
    if crisp:
        # crisp alpha 默认开：锁到 0/85/170/255 四档，仅 glow 的半透明档会被保留
        a8 = np.clip(np.round(a8 / 85.0) * 85.0, 0.0, 255.0)
    out[..., :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.round(a8), 0, 255).astype(np.uint8)
    out[out[..., 3] == 0] = 0
    return out


def apply_outline(frames: list[np.ndarray], outline_rgb: tuple[int, int, int]) -> None:
    """对不透明区域外沿 1px 描边（4 邻域）。"""
    for frame in frames:
        a = frame[..., 3]
        opaque = a > 0
        if not np.any(opaque):
            continue
        neighbor = np.zeros_like(opaque)
        neighbor[1:, :] |= opaque[:-1, :]
        neighbor[:-1, :] |= opaque[1:, :]
        neighbor[:, 1:] |= opaque[:, :-1]
        neighbor[:, :-1] |= opaque[:, 1:]
        edge = neighbor & ~opaque
        frame[edge, 0] = outline_rgb[0]
        frame[edge, 1] = outline_rgb[1]
        frame[edge, 2] = outline_rgb[2]
        frame[edge, 3] = 255
