"""ArtSpec 渲染器：美术原子 → 角色掩码 → 调色板角色直涂 → post(描边/明暗/色数限制)。"""
from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from ..palettes import load_palettes
from ..render.colorize import hex_to_rgb
from ..render.curves import eval_opacity
from ..spec.validate import event_frames, resolve_at
from .stencils import DEFAULT_CHARS, get_stencil

GLYPHS_3X5: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"), "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"), "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"), "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"), "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"), "9": ("111", "101", "111", "001", "111"),
    "A": ("010", "101", "111", "101", "101"), "B": ("110", "101", "110", "101", "110"),
    "C": ("011", "100", "100", "100", "011"), "D": ("110", "101", "101", "101", "110"),
    "E": ("111", "100", "110", "100", "111"), "F": ("111", "100", "110", "100", "100"),
    "G": ("011", "100", "101", "101", "011"), "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"), "J": ("001", "001", "001", "101", "010"),
    "K": ("101", "101", "110", "101", "101"), "L": ("100", "100", "100", "100", "111"),
    "M": ("101", "111", "111", "101", "101"), "N": ("101", "111", "111", "111", "101"),
    "O": ("010", "101", "101", "101", "010"), "P": ("110", "101", "110", "100", "100"),
    "Q": ("010", "101", "101", "111", "011"), "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"), "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"), "V": ("101", "101", "101", "101", "010"),
    "W": ("101", "101", "111", "111", "101"), "X": ("101", "101", "010", "101", "101"),
    "Y": ("101", "101", "010", "010", "010"), "Z": ("111", "001", "010", "100", "111"),
    "+": ("000", "010", "111", "010", "000"), "-": ("000", "000", "111", "000", "000"),
    "!": ("010", "010", "010", "000", "010"), "?": ("110", "001", "010", "000", "010"),
    ":": ("000", "010", "000", "010", "000"), "/": ("001", "001", "010", "100", "100"),
    ".": ("000", "000", "000", "000", "010"), " ": ("000", "000", "000", "000", "000"),
}
ROLE_PRIORITY = ["smoke", "dark", "glow", "edge", "mid", "hot", "spark", "core", "outline"]
RAMP_FALLBACK = {"core": 0, "hot": 0, "spark": 0, "glow": 0, "mid": 2, "edge": 3, "dark": 4, "smoke": 4, "outline": 4}


def _palette_color(palette: dict, role: str) -> tuple[int, int, int]:
    hexv = (palette.get("roles") or {}).get(role)
    if not hexv:
        ramp = palette.get("ramp") or []
        if ramp:
            idx = min(RAMP_FALLBACK.get(role, 2), len(ramp) - 1)
            hexv = ramp[idx]
        else:
            hexv = "#000000"
    return hex_to_rgb(hexv)


def _empty_masks() -> dict[str, np.ndarray]:
    return {}


def _add_mask(out: dict[str, np.ndarray], role: str, mask: np.ndarray) -> None:
    if not np.any(mask):
        return
    if role in out:
        out[role] = out[role] | mask
    else:
        out[role] = mask


def _place_grid(rows: list[str], chars: dict[str, str], H: int, W: int, x: int, y: int, mirror: str = "none", role_override: str | None = None) -> dict[str, np.ndarray]:
    h = len(rows)
    w = max((len(r) for r in rows), default=0)
    if w == 0 or h == 0:
        return {}
    grid = np.full((h, w), " ", dtype="<U1")
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            grid[j, i] = ch
    if mirror in ("x", "xy"):
        grid = grid[:, ::-1]
    if mirror in ("y", "xy"):
        grid = grid[::-1, :]
    out: dict[str, np.ndarray] = {}
    for ch in np.unique(grid):
        role = chars.get(str(ch), DEFAULT_CHARS.get(str(ch)))
        if not role or ch in (".", " "):
            continue
        if role_override:
            role = role_override
        sub = grid == ch
        mask = np.zeros((H, W), dtype=bool)
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(W, x + w), min(H, y + h)
        if x1 <= x0 or y1 <= y0:
            continue
        mask[y0:y1, x0:x1] = sub[y0 - y : y1 - y, x0 - x : x1 - x]
        _add_mask(out, role, mask)
    return out


def _shape_shade_masks(base: np.ndarray, role: str, light_role: str = "hot", dark_role: str = "edge") -> dict[str, np.ndarray]:
    """给实心几何体加基础三阶明暗：左上受光、右下背光。"""
    if not np.any(base):
        return {}
    up = np.zeros_like(base); up[1:, :] = base[:-1, :]
    left = np.zeros_like(base); left[:, 1:] = base[:, :-1]
    down = np.zeros_like(base); down[:-1, :] = base[1:, :]
    right = np.zeros_like(base); right[:, :-1] = base[:, 1:]
    tl = base & (~up | ~left)
    br = base & (~down | ~right) & ~tl
    center = base & ~tl & ~br
    out: dict[str, np.ndarray] = {}
    _add_mask(out, light_role, tl)
    _add_mask(out, role, center)
    _add_mask(out, dark_role, br)
    return out


def _outline_mask(mask: np.ndarray, mode: str) -> np.ndarray:
    if mode == "outer1":
        up = np.zeros_like(mask); up[1:, :] = mask[:-1, :]
        down = np.zeros_like(mask); down[:-1, :] = mask[1:, :]
        left = np.zeros_like(mask); left[:, 1:] = mask[:, :-1]
        right = np.zeros_like(mask); right[:, :-1] = mask[:, 1:]
        return (up | down | left | right) & ~mask
    if mode == "inner1":
        up = np.zeros_like(mask); up[1:, :] = mask[:-1, :]
        down = np.zeros_like(mask); down[:-1, :] = mask[1:, :]
        left = np.zeros_like(mask); left[:, 1:] = mask[:, :-1]
        right = np.zeros_like(mask); right[:, :-1] = mask[:, 1:]
        return mask & ~(up & down & left & right)
    return np.zeros_like(mask)


def _bresenham(x1: int, y1: int, x2: int, y2: int):
    dx = abs(x2 - x1)
    dy = abs(y2 - y1)
    sx = 1 if x1 < x2 else -1
    sy = 1 if y1 < y2 else -1
    err = dx - dy
    x, y = x1, y1
    while True:
        yield x, y
        if x == x2 and y == y2:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy


def _hash2(x, y, seed: int) -> np.ndarray:
    s = (int(seed) * 2246822519) & 0xFFFFFFFF
    v = (x.astype(np.int64) * 374761393 + y.astype(np.int64) * 668265263 + s) & 0xFFFFFFFF
    v = ((v ^ (v >> 13)) * 1274126177) & 0xFFFFFFFF
    v = v ^ (v >> 16)
    return (v & 0xFFFF).astype(np.float32) / 65535.0


def _pattern_masks(atom: dict, H: int, W: int, frame: int, is_tileset: bool) -> dict[str, np.ndarray]:
    x = int(atom.get("x", 0) or 0); y = int(atom.get("y", 0) or 0)
    w = int(atom.get("w", 0) or 0); h = int(atom.get("h", 0) or 0)
    if w <= 0:
        w = W - x
    if h <= 0:
        h = H - y
    pattern = atom.get("pattern", "bricks")
    scale = max(1, int(atom.get("scale", 2) or 2))
    seed = int(atom.get("seed", 0) or 0)
    rl = atom.get("role_light", "hot"); rm = atom.get("role_mid", "mid"); rd = atom.get("role_dark", "dark")
    region = np.zeros((H, W), dtype=bool)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return {}
    region[y0:y1, x0:x1] = True
    yy, xx = np.mgrid[0:H, 0:W]
    lx = (xx - x) % 16
    ly = (yy - y) % 16
    light = np.zeros((H, W), dtype=bool)
    mid = np.zeros((H, W), dtype=bool)
    dark = np.zeros((H, W), dtype=bool)
    if pattern == "bricks":
        bh, bw = 4 * scale, 8 * scale
        row = ly // bh
        off = np.where(row % 2 == 0, 0, bw // 2)
        mortar = ((ly % bh) == 0) | (((lx + off) % bw) == 0)
        hi = ((ly % bh) == 1) | (((lx + off) % bw) == 1)
        dark = region & mortar
        light = region & ~mortar & hi & ~dark
        mid = region & ~dark & ~light
    elif pattern == "cobble":
        cell = 4 * scale
        cx = lx // cell; cy = ly // cell
        px = lx % cell; py = ly % cell
        edge = (px == 0) | (py == 0) | (px == cell - 1) | (py == cell - 1)
        hsh = _hash2(cx, cy, seed)
        dark = region & edge
        light = region & ~edge & ((px <= 1) & (py <= 1) | (hsh > 0.78))
        mid = region & ~dark & ~light
    elif pattern == "planks":
        pw = 4 * scale
        seam = (lx % pw == 0) | (ly % (8 * scale) == 0)
        dark = region & seam
        light = region & ~seam & ((lx % pw == 1) | (_hash2(lx // pw, ly // (8 * scale), seed) > 0.82))
        mid = region & ~dark & ~light
    elif pattern == "grass":
        n = _hash2(xx // max(1, scale), yy // max(1, scale), seed)
        dark = region & (n < 0.28)
        light = region & (n > 0.76)
        mid = region & ~dark & ~light
    elif pattern == "water":
        wave = np.sin(lx * (2 * np.pi / 16.0)) + np.sin((ly + lx * 0.5) * (2 * np.pi / 16.0))
        light = region & (wave > 0.6)
        dark = region & (wave < -0.9)
        mid = region & ~light & ~dark
    elif pattern == "dots":
        cell = 4 * scale
        dot = ((lx % cell) == cell // 2) & ((ly % cell) == cell // 2)
        light = region & dot
        dark = region & ~dot & (_hash2(lx // cell, ly // cell, seed) < 0.2)
        mid = region & ~light & ~dark
    elif pattern == "checker":
        cell = 4 * scale
        odd = ((lx // cell) + (ly // cell)) % 2 == 1
        light = region & odd
        mid = region & ~odd
        dark = region & ((lx % cell == 0) & (ly % cell == 0))
    elif pattern == "noise":
        n = _hash2(xx // max(1, scale), yy // max(1, scale), seed)
        dark = region & (n < 0.33)
        light = region & (n > 0.66)
        mid = region & ~dark & ~light
    elif pattern == "lava":
        n = _hash2(xx // max(1, scale), yy // max(1, scale), seed)
        veins = _hash2(xx // 2, yy // 2, seed + 7) < 0.18
        dark = region & ((n < 0.35) & ~veins)
        light = region & (veins | (n > 0.86))
        mid = region & ~dark & ~light
    elif pattern == "moss":
        n = _hash2(xx // max(1, scale), yy // max(1, scale), seed)
        light = region & (n > 0.8)
        dark = region & (n < 0.25)
        mid = region & ~light & ~dark
    else:
        mid = region.copy()
    # 自动地砖：按 frame mask 绘制边缘
    if is_tileset and atom.get("autotile"):
        mask = int(frame) & 15  # bit0=N, bit1=E, bit2=S, bit3=W（置位=同地形相连）
        tl, tt, tr, tb = 0, 0, W - 1, H - 1
        edge = np.zeros((H, W), dtype=bool)
        if not (mask & 1):
            edge[tt, :] = True
        if not (mask & 2):
            edge[:, tr] = True
        if not (mask & 4):
            edge[tb, :] = True
        if not (mask & 8):
            edge[:, tl] = True
        # 未连接边内侧一圈高光/暗部，增加体积感
        dark = np.where(edge, True, dark)
        if not (mask & 1) and H > 2:
            light = light & ~edge
            light[tt + 1, 1:W - 1] = ~dark[tt + 1, 1:W - 1] & ~light[tt + 1, 1:W - 1]
        if not (mask & 4) and H > 2:
            dark[tb - 1, :] = np.where(edge[tb, :], dark[tb - 1, :], dark[tb - 1, :])
    out: dict[str, np.ndarray] = {}
    _add_mask(out, rl, light & region & ~dark)
    _add_mask(out, rm, mid & region & ~dark)
    _add_mask(out, rd, dark & region)
    return out


def _text_mask(atom: dict, H: int, W: int) -> np.ndarray:
    text = str(atom.get("text", ""))
    x = int(atom.get("x", 0) or 0); y = int(atom.get("y", 0) or 0)
    scale = max(1, int(atom.get("scale", 1) or 1))
    spacing = int(atom.get("spacing", 1) or 0)
    mask = np.zeros((H, W), dtype=bool)
    cx = x
    for ch in text.upper():
        glyph = GLYPHS_3X5.get(ch)
        if glyph is None:
            glyph = ("111", "101", "101", "101", "111")
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit != "1":
                    continue
                for sy in range(scale):
                    for sx in range(scale):
                        px = cx + gx * scale + sx
                        py = y + gy * scale + sy
                        if 0 <= px < W and 0 <= py < H:
                            mask[py, px] = True
        cx += (3 + spacing) * scale
    return mask


def _render_atom(atom: dict, H: int, W: int, frame: int, is_tileset: bool) -> dict[str, np.ndarray]:
    atype = atom.get("type", "")
    if atype == "stencil":
        st = get_stencil(atom.get("name", ""))
        if st is None:
            return {}
        return _place_grid(st["grid"], st["chars"], H, W, int(atom.get("x", 0) or 0), int(atom.get("y", 0) or 0), atom.get("mirror", "none"), atom.get("role"))
    if atype == "pixel_grid":
        rows = atom.get("rows") or []
        if not isinstance(rows, list):
            return {}
        chars = dict(DEFAULT_CHARS)
        if isinstance(atom.get("chars"), dict):
            chars.update({str(k): str(v) for k, v in atom["chars"].items()})
        return _place_grid([str(r) for r in rows], chars, H, W, int(atom.get("x", 0) or 0), int(atom.get("y", 0) or 0), atom.get("mirror", "none"))
    if atype == "rect":
        x = int(atom.get("x", 0) or 0); y = int(atom.get("y", 0) or 0)
        w = int(atom.get("w", 16) or 16); h = int(atom.get("h", 16) or 16)
        base = np.zeros((H, W), dtype=bool)
        base[max(0, y):min(H, y + h), max(0, x):min(W, x + w)] = True
        stroke = int(atom.get("stroke", 0) or 0)
        role = atom.get("role", "mid")
        if stroke > 0:
            inner = np.zeros((H, W), dtype=bool)
            ix0, iy0 = max(0, x + stroke), max(0, y + stroke)
            ix1, iy1 = min(W, x + w - stroke), min(H, y + h - stroke)
            if ix1 > ix0 and iy1 > iy0:
                inner[iy0:iy1, ix0:ix1] = True
            border = base & ~inner
            out: dict[str, np.ndarray] = {}
            _add_mask(out, atom.get("stroke_role") or role, border)
            if atom.get("fill", True) and np.any(inner):
                _add_mask(out, role, inner)
            return out
        if atom.get("fill", True) is False:
            return {}
        if atom.get("shade"):
            return _shape_shade_masks(base, role)
        return {role: base}
    if atype == "ellipse":
        cx = float(atom.get("cx", 8) or 0); cy = float(atom.get("cy", 8) or 0)
        rx = max(float(atom.get("rx", 6) or 0), 1e-6); ry = max(float(atom.get("ry", 6) or 0), 1e-6)
        yy, xx = np.mgrid[0:H, 0:W]
        dist = ((xx + 0.5 - cx) / rx) ** 2 + ((yy + 0.5 - cy) / ry) ** 2
        base = dist <= 1.0
        stroke = int(atom.get("stroke", 0) or 0)
        role = atom.get("role", "mid")
        if stroke > 0:
            inner_rx = max(rx - stroke, 1e-6); inner_ry = max(ry - stroke, 1e-6)
            inner = (((xx + 0.5 - cx) / inner_rx) ** 2 + ((yy + 0.5 - cy) / inner_ry) ** 2) <= 1.0
            border = base & ~inner
            out: dict[str, np.ndarray] = {}
            _add_mask(out, atom.get("stroke_role") or role, border)
            if atom.get("fill", True) and np.any(inner):
                _add_mask(out, role, inner)
            return out
        if atom.get("fill", True) is False:
            return {}
        if atom.get("shade"):
            return _shape_shade_masks(base, role)
        return {role: base}
    if atype == "polygon":
        pts = atom.get("points") or []
        if not isinstance(pts, list) or len(pts) < 3:
            return {}
        yy, xx = np.mgrid[0:H, 0:W]
        px = xx.astype(np.float32) + 0.5; py = yy.astype(np.float32) + 0.5
        inside = np.zeros((H, W), dtype=bool)
        n = len(pts)
        for i in range(n):
            x1, y1 = float(pts[i][0]), float(pts[i][1])
            x2, y2 = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
            if y1 == y2:
                continue
            cond = ((y1 > py) != (y2 > py)) & (px < (x2 - x1) * (py - y1) / (y2 - y1) + x1)
            inside ^= cond
        role = atom.get("role", "mid")
        stroke = int(atom.get("stroke", 0) or 0)
        if stroke > 0:
            inner_eroded = inside.copy()
            for _ in range(stroke):
                up = np.ones_like(inner_eroded); up[1:, :] = inner_eroded[:-1, :]
                down = np.ones_like(inner_eroded); down[:-1, :] = inner_eroded[1:, :]
                left = np.ones_like(inner_eroded); left[:, 1:] = inner_eroded[:, :-1]
                right = np.ones_like(inner_eroded); right[:, :-1] = inner_eroded[:, 1:]
                inner_eroded = inner_eroded & up & down & left & right
            border = inside & ~inner_eroded
            out = {}
            _add_mask(out, atom.get("stroke_role") or role, border)
            if atom.get("fill", True) and np.any(inner_eroded):
                _add_mask(out, role, inner_eroded)
            return out
        if atom.get("fill", True) is False:
            return {}
        if atom.get("shade"):
            return _shape_shade_masks(inside, role)
        return {role: inside}
    if atype == "line":
        x1 = int(atom.get("x1", 0) or 0); y1 = int(atom.get("y1", 0) or 0)
        x2 = int(atom.get("x2", 0) or 0); y2 = int(atom.get("y2", 0) or 0)
        width = max(1, int(atom.get("width", 1) or 1))
        mask = np.zeros((H, W), dtype=bool)
        rad = width // 2
        for px, py in _bresenham(x1, y1, x2, y2):
            for dy in range(-rad, width - rad):
                for dx in range(-rad, width - rad):
                    tx, ty = px + dx, py + dy
                    if 0 <= tx < W and 0 <= ty < H:
                        mask[ty, tx] = True
        return {atom.get("role", "mid"): mask}
    if atype == "pattern_fill":
        return _pattern_masks(atom, H, W, frame, is_tileset)
    if atype == "ornament":
        st = get_stencil(atom.get("ref", ""))
        if st is None:
            return {}
        role = atom.get("role")
        rows = st["grid"]; chars = st["chars"]; sw, sh = st["size"]["w"], st["size"]["h"]
        out: dict[str, np.ndarray] = {}
        if atom.get("corners"):
            x = int(atom.get("x", 0) or 0); y = int(atom.get("y", 0) or 0)
            w = int(atom.get("w", 0) or 0); h = int(atom.get("h", 0) or 0)
            places = [
                (x, y, "none"),
                (x + w - sw, y, "x"),
                (x, y + h - sh, "y"),
                (x + w - sw, y + h - sh, "xy"),
            ]
            for px, py, mir in places:
                for role_name, mask in _place_grid(rows, chars, H, W, px, py, mir, role).items():
                    _add_mask(out, role_name, mask)
        else:
            out = _place_grid(rows, chars, H, W, int(atom.get("x", 0) or 0), int(atom.get("y", 0) or 0), "none", role)
        return out
    if atype == "text_glyph":
        return {atom.get("role", "hot"): _text_mask(atom, H, W)}
    return {}


def _mirror_masks(masks: dict[str, np.ndarray], mirror: str) -> dict[str, np.ndarray]:
    if mirror in ("x", "xy"):
        masks = {k: v[:, ::-1] for k, v in masks.items()}
    if mirror in ("y", "xy"):
        masks = {k: v[::-1, :] for k, v in masks.items()}
    return masks


def _paint_layer(canvas_rgb: np.ndarray, canvas_a: np.ndarray, role_masks: dict[str, np.ndarray], palette: dict, role_map: dict | None = None) -> np.ndarray:
    """在画布上涂一层角色掩码，返回本层最终角色ID图（用于 shade，可忽略）。"""
    H, W = canvas_a.shape
    role_map = role_map or {}
    mapped: dict[str, np.ndarray] = {}
    for role, mask in role_masks.items():
        target = role_map.get(role, role)
        if target in mapped:
            mapped[target] = mapped[target] | mask
        else:
            mapped[target] = mask
    # 角色优先级：先画暗部/烟雾，再中间，再亮部，最后 outline
    ordered = [r for r in ROLE_PRIORITY if r in mapped] + [r for r in mapped if r not in ROLE_PRIORITY]
    for role in ordered:
        mask = mapped[role]
        if not np.any(mask):
            continue
        r, g, b = _palette_color(palette, role)
        canvas_rgb[mask] = (r, g, b)
        canvas_a[mask] = 255
    return canvas_a


def _outline_rgba(rgba: np.ndarray, mode: str, color: tuple[int, int, int]) -> tuple[np.ndarray, int]:
    if mode in (None, "", "none"):
        return rgba, 0
    out = rgba.copy()
    opaque = out[..., 3] > 0
    ring = _outline_mask(opaque, mode)
    out[ring, 0] = color[0]; out[ring, 1] = color[1]; out[ring, 2] = color[2]; out[ring, 3] = 255
    outline_pixels = int(np.count_nonzero((out[..., 3] > 0) & (out[..., 0] == color[0]) & (out[..., 1] == color[1]) & (out[..., 2] == color[2])))
    return out, outline_pixels


def _shade_rgba(rgba: np.ndarray, palette: dict) -> np.ndarray:
    opaque = rgba[..., 3] > 0
    if not np.any(opaque):
        return rgba
    out = rgba.copy()
    light_c = _palette_color(palette, "hot")
    dark_c = _palette_color(palette, "edge")
    up = np.zeros_like(opaque); up[1:, :] = opaque[:-1, :]
    left = np.zeros_like(opaque); left[:, 1:] = opaque[:, :-1]
    down = np.zeros_like(opaque); down[:-1, :] = opaque[1:, :]
    right = np.zeros_like(opaque); right[:, :-1] = opaque[:, 1:]
    tl = opaque & (~up | ~left)
    br = opaque & (~down | ~right) & ~tl
    out[tl, 0], out[tl, 1], out[tl, 2] = light_c
    out[br, 0], out[br, 1], out[br, 2] = dark_c
    return out


def _limit_colors(rgba: np.ndarray, palette: dict, max_colors: int) -> np.ndarray:
    if max_colors <= 0:
        return rgba
    opaque = rgba[..., 3] > 0
    if not np.any(opaque):
        return rgba
    rgb = rgba[..., :3]
    uniq = np.unique(rgb[opaque].reshape(-1, 3), axis=0)
    if len(uniq) <= max_colors:
        return rgba
    ramp = palette.get("ramp") or []
    cand_hex = [ramp[0], ramp[-1]] if len(ramp) >= 2 else ["#ffffff", "#000000"]
    candidates = [c for c in ramp]
    outline_hex = (palette.get("roles") or {}).get("outline")
    if outline_hex:
        candidates.append(outline_hex)
    cand_rgb = np.array([hex_to_rgb(c) for c in dict.fromkeys(candidates)], dtype=np.int32)
    if len(cand_rgb) > max_colors:
        # 按亮度等距抽取 max_colors 个
        lum = cand_rgb @ np.array([0.299, 0.587, 0.114])
        order = np.argsort(lum)
        pick = np.linspace(0, len(order) - 1, max_colors).round().astype(int)
        cand_rgb = cand_rgb[order[pick]]
    out = rgba.copy()
    flat = out[opaque][:, :3].astype(np.int32)
    d = ((flat[:, None, :] - cand_rgb[None, :, :]) ** 2).sum(axis=2)
    nearest = cand_rgb[np.argmin(d, axis=1)]
    tmp = out[opaque]
    tmp[:, :3] = nearest
    out[opaque] = tmp
    return out


def _bbox_of(frames: list[np.ndarray]) -> dict:
    xs, ys, xe, ye = [], [], [], []
    for fr in frames:
        cy, cx = np.where(fr[..., 3] > 0)
        if cx.size:
            xs.append(int(cx.min())); xe.append(int(cx.max()) + 1)
            ys.append(int(cy.min())); ye.append(int(cy.max()) + 1)
    if not xs:
        return {"x": 0, "y": 0, "w": 0, "h": 0}
    return {"x": min(xs), "y": min(ys), "w": max(xe) - min(xs), "h": max(ye) - min(ys)}


def _seam_ratio(tile: np.ndarray) -> float:
    """地砖接缝强度（0..1）：将环绕边界的像素差与内部相邻列（行）的最大差值比较，超出才算接缝。"""
    if tile.size == 0:
        return 0.0
    h, w = tile.shape[:2]
    if w < 2 or h < 2:
        return 0.0
    d = tile[..., :3].astype(np.int16)

    def gap(a: np.ndarray, b: np.ndarray) -> float:
        return float(np.abs(a - b).max(axis=-1).mean())

    boundary_lr = gap(d[:, 0, :], d[:, -1, :])
    internal_lr = max((gap(d[:, x, :], d[:, x + 1, :]) for x in range(w - 1)), default=0.0)
    boundary_tb = gap(d[0, :, :], d[-1, :, :])
    internal_tb = max((gap(d[y, :, :], d[y + 1, :, :]) for y in range(h - 1)), default=0.0)
    excess_lr = max(0.0, boundary_lr - max(internal_lr * 1.25, 16.0))
    excess_tb = max(0.0, boundary_tb - max(internal_tb * 1.25, 16.0))
    return float(round((excess_lr + excess_tb) / 2.0 / 255.0, 3))


def render_art_with_meta(spec: dict, palettes: dict | None = None, *, style: dict | None = None) -> tuple[list[np.ndarray], dict]:
    palettes = palettes or load_palettes()
    palettes = {**palettes}
    palette = palettes.get(spec.get("palette", "fire_ember")) or next(iter(palettes.values()))
    canvas = spec.get("canvas") or {}
    W, H = int(canvas.get("width", 16)), int(canvas.get("height", 16))
    timing = spec.get("timing") or {}
    frames_n = max(1, int(timing.get("frames", 1) or 1))
    evs = event_frames(spec)
    layers = spec.get("layers") or []
    kind = spec.get("kind", "")
    is_tileset = kind == "art.tileset" or bool((spec.get("art") or {}).get("autotile"))
    post = spec.get("post") if isinstance(spec.get("post"), dict) else {}
    rules = (style or {}).get("rules") or {}
    outline_mode = post.get("outline")
    if outline_mode is None:
        outline_mode = (rules.get("outline") or {}).get("mode", "none")
    outline_role = post.get("outline_role") or (rules.get("outline") or {}).get("role", "outline")
    art_cfg = spec.get("art") if isinstance(spec.get("art"), dict) else {}
    state = str(art_cfg.get("state") or "normal")
    state_role_map: dict[str, str] = {}
    state_y_shift = 0
    if state == "hover":
        state_role_map = {"mid": "hot", "edge": "mid", "dark": "edge"}
    elif state == "pressed":
        state_role_map = {"mid": "edge", "hot": "mid", "edge": "dark"}
        state_y_shift = 1
    elif state == "disabled":
        neutral = palettes.get("pal_ui_neutral")
        if neutral:
            palette = neutral
        state_role_map = {"core": "mid", "hot": "mid", "spark": "mid", "glow": "mid"}
    outline_color = _palette_color(palette, outline_role) if outline_role else _palette_color(palette, "outline")
    shade_enabled = bool(post.get("shade", False))

    frames: list[np.ndarray] = []
    outline_pixels = 0
    for f in range(frames_n):
        rgb = np.zeros((H, W, 3), dtype=np.uint8)
        alpha = np.zeros((H, W), dtype=np.uint8)
        for layer in layers:
            if not isinstance(layer, dict):
                continue
            atom = layer.get("atom") if isinstance(layer.get("atom"), dict) else {}
            atype = atom.get("type", "")
            start = resolve_at(layer.get("at", 0), evs)
            dur = layer.get("duration")
            dur = int(dur) if dur is not None else max(1, frames_n - max(0, start))
            t = f - start
            if t < 0 or t >= dur:
                continue
            opacity = eval_opacity(layer.get("opacity", 1.0), t)
            if opacity < 0.5:
                continue
            if atype == "symmetry":
                mirror = atom.get("mirror", "x")
                if mirror in ("x", "xy"):
                    rgb = rgb[:, ::-1].copy(); alpha = alpha[:, ::-1].copy()
                if mirror in ("y", "xy"):
                    rgb = rgb[::-1, :].copy(); alpha = alpha[::-1, :].copy()
                continue
            masks = _render_atom(atom, H, W, f, is_tileset)
            mirror = layer.get("mirror", "none")
            if mirror and mirror != "none":
                masks = _mirror_masks(masks, mirror)
            if masks:
                layer_map = dict(state_role_map)
                if isinstance(layer.get("role_map"), dict):
                    layer_map.update(layer["role_map"])
                _paint_layer(rgb, alpha, masks, palette, layer_map or None)
        if state_y_shift:
            rgb = np.roll(rgb, state_y_shift, axis=0)
            alpha = np.roll(alpha, state_y_shift, axis=0)
            rgb[:state_y_shift] = 0
            alpha[:state_y_shift] = 0
        rgba = np.dstack([rgb, alpha])
        if shade_enabled:
            rgba = _shade_rgba(rgba, palette)
        rgba, op = _outline_rgba(rgba, outline_mode, outline_color)
        outline_pixels = max(outline_pixels, op)
        max_colors = int(rules.get("max_colors_per_asset") or 12) if style else 12
        if (style and rules.get("alpha", {}).get("mode") == "crisp") or style:
            # crisp：强制 0/255
            a = rgba[..., 3]
            rgba[..., 3] = np.where(a > 0, 255, 0)
        rgba = _limit_colors(rgba, palette, max_colors)
        frames.append(rgba.astype(np.uint8))

    # 颜色统计
    colors: set[tuple[int, int, int]] = set()
    for fr in frames:
        op = fr[fr[..., 3] > 0]
        for row in np.unique(op[:, :3].reshape(-1, 3), axis=0):
            colors.add((int(row[0]), int(row[1]), int(row[2])))
    art_meta: dict[str, Any] = {
        "kind": kind,
        "canvas": {"width": W, "height": H},
        "frames": frames_n,
        "frame_size": {"w": W, "h": H},
        "colors": len(colors),
        "palette_id": palette.get("id"),
        "outline": outline_mode,
        "outline_role": outline_role,
        "outline_pixels": outline_pixels,
        "alpha": "crisp",
        "shade": shade_enabled,
        "post": {"outline": outline_mode, "shade": shade_enabled},
        "bbox": _bbox_of(frames),
    }
    if art_cfg.get("state"):
        art_meta["state"] = art_cfg["state"]
    for key in ("quality", "nine_slice", "content_margin", "usage", "hotspot", "godot"):
        if key in art_cfg:
            art_meta[key] = art_cfg[key]
    if is_tileset:
        tsize = int((art_cfg.get("tile") or {}).get("size", W) if isinstance(art_cfg.get("tile"), dict) else W)
        layout = {"columns": 4, "rows": 4, "tile_size": tsize}
        explicit_solid = art_cfg.get("solid")
        tiles = []
        for idx in range(min(16, frames_n)):
            mask = idx & 15
            tile = frames[idx]
            seam = _seam_ratio(tile) if mask == 15 else None
            # solid：优先显式配置（bool / 按索引 dict 或数组），否则按图块实际不透明填充率判定
            if isinstance(explicit_solid, bool):
                solid = explicit_solid
            elif isinstance(explicit_solid, dict) and str(idx) in explicit_solid:
                solid = bool(explicit_solid[str(idx)])
            elif isinstance(explicit_solid, (list, tuple)) and idx < len(explicit_solid):
                solid = bool(explicit_solid[idx])
            else:
                solid = float((tile[..., 3] > 0).mean()) >= 0.5
            tiles.append(
                {
                    "index": idx,
                    "mask": mask,
                    "neighbors": {"N": bool(mask & 1), "E": bool(mask & 2), "S": bool(mask & 4), "W": bool(mask & 8)},
                    "solid": solid,
                    "seam_ratio": seam,
                }
            )
        art_meta["tile"] = {"size": tsize, "columns": 4, "rows": 4, "frames": 16, "tileable": True, "layout": "4x4"}
        art_meta["autotile"] = {"scheme": "bitmask4", "bits": ["N", "E", "S", "W"], "bit_order": "LSB", "interior_mask": 15}
        art_meta["tiles"] = tiles
        art_meta["columns"] = 4
    else:
        art_meta["columns"] = min(max(1, frames_n), 4 if frames_n > 1 else 1)
    return frames, art_meta


def render_art_frames(spec: dict, palettes: dict | None = None, *, style: dict | None = None) -> list[np.ndarray]:
    return render_art_with_meta(spec, palettes, style=style)[0]


def art_frame_stats(frames: list[np.ndarray]) -> dict:
    colors = set()
    empty = 0
    for fr in frames:
        op = fr[fr[..., 3] > 0]
        if op.size == 0:
            empty += 1
            continue
        for row in np.unique(op[:, :3].reshape(-1, 3), axis=0):
            colors.add((int(row[0]), int(row[1]), int(row[2])))
    return {"frames": len(frames), "empty_frames": empty, "colors": len(colors)}
