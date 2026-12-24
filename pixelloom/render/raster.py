"""10 类原子的 numpy 向量化光栅化实现。

每个原子是一个纯函数：`render(atom, ctx, t, p) -> dict[role, float32[H,W]]`。
能量缓冲取值约 0..1（允许少量过冲），颜色由 palette 量化阶段决定。
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..spec.validate import event_frames, resolve_at
from . import curves

ATOM_SALT_BASE = int.from_bytes(hashlib.sha256(b"pixelloom-atoms").digest()[:4], "little")


@dataclass
class RenderContext:
    spec: dict
    layer: dict
    atom: dict
    palette: dict
    width: int
    height: int
    fps: float
    seed: int
    xx: np.ndarray
    yy: np.ndarray
    origin: tuple[float, float]
    angle_deg: float
    start: int
    duration: int
    frame_total: int
    cache: dict = field(default_factory=dict)
    local_resolver: Any = None

    def rng(self, extra: int = 0) -> np.random.Generator:
        lid = str(self.layer.get("id", ""))
        digest = hashlib.sha256(lid.encode("utf-8")).digest()
        l1 = int.from_bytes(digest[:4], "little")
        l2 = int.from_bytes(digest[4:8], "little")
        atype = str(self.atom.get("type", ""))
        salt = int.from_bytes(hashlib.sha256(atype.encode("utf-8")).digest()[:4], "little")
        ss = np.random.SeedSequence([int(self.seed) & 0xFFFFFFFF, l1, l2, salt, int(extra)])
        return np.random.Generator(np.random.PCG64(ss))


def _smoothstep(edge0: float, edge1: float, x):
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rot_local(dx, dy, deg: float):
    """世界偏移 → 局部坐标（屏幕坐标系，顺时针为正）。"""
    if not deg:
        return dx, dy
    a = math.radians(-deg)
    c, s = math.cos(a), math.sin(a)
    return dx * c - dy * s, dx * s + dy * c


def _rot_world(lx: float, ly: float, deg: float) -> tuple[float, float]:
    if not deg:
        return lx, ly
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return lx * c - ly * s, lx * s + ly * c


def _origin_of(layer: dict, spec: dict) -> tuple[float, float]:
    origin = layer.get("origin", "pivot")
    if isinstance(origin, dict):
        return float(origin.get("x", 0)), float(origin.get("y", 0))
    if origin == "pivot" or not origin:
        pv = spec.get("pivot", {"x": spec["canvas"]["width"] // 2, "y": spec["canvas"]["height"] // 2})
        return float(pv.get("x", 0)), float(pv.get("y", 0))
    anchors = spec.get("anchors", {})
    if origin in anchors:
        a = anchors[origin]
        return float(a.get("x", 0)), float(a.get("y", 0))
    pv = spec.get("pivot", {"x": spec["canvas"]["width"] // 2, "y": spec["canvas"]["height"] // 2})
    return float(pv.get("x", 0)), float(pv.get("y", 0))


def _seg_dist(xx: np.ndarray, yy: np.ndarray, a: tuple[float, float], b: tuple[float, float]) -> np.ndarray:
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    l2 = vx * vx + vy * vy
    if l2 <= 1e-9:
        return np.sqrt((xx - ax) ** 2 + (yy - ay) ** 2)
    t = np.clip(((xx - ax) * vx + (yy - ay) * vy) / l2, 0.0, 1.0)
    px = ax + t * vx
    py = ay + t * vy
    return np.sqrt((xx - px) ** 2 + (yy - py) ** 2)


def _stamp_points(buf: np.ndarray, ix: np.ndarray, iy: np.ndarray, energy: np.ndarray, W: int, H: int) -> None:
    if ix.size == 0:
        return
    valid = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
    if not np.any(valid):
        return
    np.add.at(buf, (iy[valid], ix[valid]), energy[valid])


def _stamp_blocks(buf: np.ndarray, ix: np.ndarray, iy: np.ndarray, widths: np.ndarray, heights: np.ndarray, energy: np.ndarray, W: int, H: int) -> None:
    if ix.size == 0:
        return
    keys = widths.astype(np.int64) * 100 + heights.astype(np.int64)
    for key in np.unique(keys):
        mask = keys == key
        w = int(widths[mask][0])
        h = int(heights[mask][0])
        xs = ix[mask]
        ys = iy[mask]
        e = energy[mask]
        ox0 = -(w // 2)
        oy0 = -(h // 2)
        for dy in range(h):
            for dx in range(w):
                tx = xs + ox0 + dx
                ty = ys + oy0 + dy
                _stamp_points(buf, tx, ty, e, W, H)


def _simulate(ctx: RenderContext, *, count: int, speed_range, angle_deg: float, spread: float, life_range, gravity: float, drag: float, jitter: float, key: str) -> dict:
    if key in ctx.cache:
        return ctx.cache[key]
    rng = ctx.rng(1)
    n = int(max(0, count))
    s_a, s_b = curves.as_ab(speed_range, 1.0, 1.0)
    l_a, l_b = curves.as_ab(life_range, 8.0, 8.0)
    l_lo, l_hi = int(min(l_a, l_b)), int(max(l_a, l_b))
    lifetimes = rng.integers(l_lo, l_hi + 1, size=n).astype(np.float32) if n else np.zeros(0, np.float32)
    max_life = int(max(l_hi, 1))
    if n:
        speeds = rng.uniform(min(s_a, s_b), max(s_a, s_b), size=n).astype(np.float32) / max(ctx.fps, 1.0)
        ang = np.deg2rad(angle_deg + rng.uniform(-spread / 2.0, spread / 2.0, size=n)).astype(np.float32)
        vx = speeds * np.cos(ang)
        vy = speeds * np.sin(ang)
    else:
        vx = vy = np.zeros(0, np.float32)
    dt = 1.0 / max(ctx.fps, 1.0)
    g_pf = float(gravity) * dt * dt
    drag_f = 1.0 / (1.0 + max(0.0, float(drag)) * dt)

    px = np.zeros((max_life, n), np.float32)
    py = np.zeros((max_life, n), np.float32)
    pvx = np.zeros((max_life, n), np.float32)
    pvy = np.zeros((max_life, n), np.float32)
    x = np.zeros(n, np.float32)
    y = np.zeros(n, np.float32)
    for t in range(max_life):
        px[t] = x
        py[t] = y
        pvx[t] = vx
        pvy[t] = vy
        vy = vy + g_pf
        vx = vx * drag_f
        vy = vy * drag_f
        x = x + vx
        y = y + vy
    if jitter and n:
        jx = rng.uniform(-jitter, jitter, size=(max_life, n)).astype(np.float32)
        jy = rng.uniform(-jitter, jitter, size=(max_life, n)).astype(np.float32)
    else:
        jx = jy = np.zeros((max_life, n), np.float32)

    data = {
        "n": n,
        "life": lifetimes,
        "max_life": max_life,
        "px": px,
        "py": py,
        "vx": pvx,
        "vy": pvy,
        "jx": jx,
        "jy": jy,
        "rng": rng,
    }
    ctx.cache[key] = data
    return data


def _draw_trail_line(buf: np.ndarray, xs: np.ndarray, ys: np.ndarray, dirx: np.ndarray, diry: np.ndarray, lengths: np.ndarray, energy: np.ndarray, W: int, H: int, decay: float = 0.4, spark_buf: np.ndarray | None = None) -> None:
    max_len = int(np.ceil(np.max(lengths))) if lengths.size else 0
    max_len = min(max(max_len, 1), 32)
    for k in range(max_len + 1):
        valid = k <= lengths
        if not np.any(valid):
            continue
        ix = np.floor(xs - dirx * k).astype(np.int64)
        iy = np.floor(ys - diry * k).astype(np.int64)
        fade = 1.0 - decay * (k / max_len)
        e = energy * max(fade, 0.2)
        _stamp_points(buf, ix[valid], iy[valid], e[valid], W, H)
        if spark_buf is not None and k == 0:
            _stamp_points(spark_buf, ix[valid], iy[valid], e[valid] * 0.9, W, H)


# ---------------------------------------------------------------- 原子实现
def render_glow(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    r = np.sqrt(dx * dx + dy * dy)
    radius = max(float(atom["radius"]), 0.5)
    u = np.clip(1.0 - r / radius, 0.0, 1.0)
    falloff = atom.get("falloff", "quad")
    if falloff == "linear":
        f = u
    elif falloff == "invquad":
        f = np.sqrt(u)
    else:
        f = u * u
    env = curves.pulse(atom.get("pulse", "steady"), p)
    buf = (float(atom["intensity"]) * env * f).astype(np.float32)
    return {atom.get("role", "hot"): buf}


def render_flash(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    radius = max(float(atom["radius"]), 0.5)
    shape = atom.get("shape", "circle")
    r = np.sqrt(dx * dx + dy * dy)
    if shape in ("circle", "fullscreen"):
        mask = np.ones_like(r)
    elif shape == "rect":
        mask = ((np.abs(dx) <= radius) & (np.abs(dy) <= max(radius * 0.6, 1.0))).astype(np.float32)
    else:  # star
        theta = np.arctan2(dy, dx)
        limit = radius * (0.32 + 0.68 * np.abs(np.cos(theta * 4.0)) ** 2.5)
        mask = (r <= limit).astype(np.float32)
    # 注意方向：t=0 时 p=0，ease(ease, 1-p) 在 p=0 为 1，末尾为 0
    env = float(curves.ease(atom.get("ease", "ease_out_quad"), max(0.0, 1.0 - p)))
    if shape == "circle":
        radial = np.clip(1.0 - 0.35 * (r / radius), 0.0, 1.0) * (r <= radius)
        buf = (radial * env * float(atom["intensity"])).astype(np.float32)
    else:
        buf = (mask * env * float(atom["intensity"])).astype(np.float32)
    return {atom.get("role", "core"): buf}


def render_shockwave(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    lx, ly = _rot_local(dx, dy, ctx.angle_deg + float(atom.get("rotation", 0) or 0))
    aspect = max(float(atom.get("aspect", 1.0)), 0.05)
    ry = ly / aspect
    rr = np.sqrt(lx * lx + ry * ry)
    r_a, r_b = curves.as_ab(atom["radius"], 3.0, 20.0)
    th_a, th_b = curves.as_ab(atom["thickness"], 3.0, 1.0)
    prog = float(curves.ease(atom.get("ease", "ease_out_quad"), p))
    cur = r_a + (r_b - r_a) * prog
    th = max(th_a + (th_b - th_a) * p, 0.5)
    half = th / 2.0
    band = np.clip(1.0 - np.abs(rr - cur) / (half + 0.5), 0.0, 1.0)
    buf = band * (0.85 + 0.15 * (1.0 - p))
    arc = float(atom.get("arc", 360) or 360)
    if arc < 360:
        theta = np.degrees(np.arctan2(ry, lx))
        dtheta = (theta + 180.0) % 360.0 - 180.0
        buf = buf * (np.abs(dtheta) <= arc / 2.0)
    return {atom.get("role", "edge"): buf.astype(np.float32)}


def render_impact_star(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    lx, ly = _rot_local(dx, dy, ctx.angle_deg)
    rr = np.sqrt(lx * lx + ly * ly)
    inner = max(float(atom.get("inner_radius", 2) or 0), 0.0)
    outer_final = max(float(atom["outer_radius"]), 1.0)
    prog = float(curves.ease(atom.get("ease", "ease_out_expo"), p))
    outer = max(inner + (outer_final - inner) * prog, 0.75)
    rays = int(atom.get("rays", 8))
    rotation = float(atom.get("rotation", 0) or 0) + ctx.angle_deg
    theta = np.arctan2(ly, lx) - math.radians(rotation)
    phase = (theta * rays / (2.0 * math.pi)) % 1.0
    d = np.minimum(phase, 1.0 - phase) * 2.0
    taper = float(atom.get("taper", 0.6))
    limit = outer * (1.0 - taper * np.power(d, 0.7))
    edge = np.clip((limit - rr) / max(0.75, 0.25 * outer), 0.0, 1.0)
    radial = np.clip(1.0 - 0.35 * rr / max(outer, 1.0), 0.0, 1.0)
    env = min(1.0, max(0.0, (1.0 - p) * 5.0))
    buf = edge * radial * env
    return {atom.get("role", "core"): buf.astype(np.float32)}


def render_particle_burst(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    W, H = ctx.width, ctx.height
    data = _simulate(
        ctx,
        count=int(atom.get("count", 20)),
        speed_range=atom["speed"],
        angle_deg=float(atom.get("angle", 0) or 0) + ctx.angle_deg,
        spread=float(atom.get("spread", 90) or 0),
        life_range=atom["life"],
        gravity=float(atom.get("gravity", 0) or 0),
        drag=float(atom.get("drag", 1) or 0),
        jitter=float(atom.get("jitter", 0) or 0),
        key="sim_particle_burst",
    )
    role = atom.get("role", "hot")
    spark_role = atom.get("spark_role")
    out: dict[str, np.ndarray] = {role: np.zeros((H, W), np.float32)}
    if spark_role:
        out[spark_role] = np.zeros((H, W), np.float32)
    if data["n"] == 0 or t >= data["max_life"]:
        return out
    life = data["life"]
    alive = t < life
    if not np.any(alive):
        return out
    env = np.clip(1.0 - t / np.maximum(life, 1.0), 0.0, 1.0) ** 0.55
    xs = data["px"][t] + ctx.origin[0] + data["jx"][t] + 0.5
    ys = data["py"][t] + ctx.origin[1] + data["jy"][t] + 0.5
    vx = data["vx"][t]
    vy = data["vy"][t]
    speed = np.sqrt(vx * vx + vy * vy)
    base_angle = math.radians(float(atom.get("angle", 0) or 0) + ctx.angle_deg)
    dirx = np.where(speed > 1e-6, vx / np.maximum(speed, 1e-6), math.cos(base_angle))
    diry = np.where(speed > 1e-6, vy / np.maximum(speed, 1e-6), math.sin(base_angle))
    s_a, s_b = curves.as_ab(atom.get("size", [2, 1]), 2.0, 1.0)
    prog = np.clip(t / np.maximum(life, 1.0), 0.0, 1.0)
    sizes = np.clip(np.round(s_a + (s_b - s_a) * prog), 1, 8).astype(np.int64)
    shape = atom.get("shape", "dot")
    ix = np.floor(xs).astype(np.int64)
    iy = np.floor(ys).astype(np.int64)
    buf = out[role]
    if shape == "dot":
        _stamp_points(buf, ix[alive], iy[alive], env[alive], W, H)
        if spark_role:
            _stamp_points(out[spark_role], ix[alive], iy[alive], env[alive] * 0.85, W, H)
    elif shape == "square":
        _stamp_blocks(buf, ix[alive], iy[alive], sizes[alive], sizes[alive], env[alive] * 0.9, W, H)
    else:  # streak
        spark_buf = out[spark_role] if spark_role else None
        _draw_trail_line(buf, xs[alive], ys[alive], dirx[alive], diry[alive], sizes[alive].astype(np.float32), env[alive] * 0.95, W, H, decay=0.35, spark_buf=spark_buf)
    for k in out:
        np.clip(out[k], 0.0, 1.3, out=out[k])
    return out


def render_spark(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    W, H = ctx.width, ctx.height
    data = _simulate(
        ctx,
        count=int(atom.get("count", 8)),
        speed_range=atom["speed"],
        angle_deg=float(atom.get("angle", 0) or 0) + ctx.angle_deg,
        spread=float(atom.get("spread", 90) or 0),
        life_range=atom["life"],
        gravity=float(atom.get("gravity", 0) or 0),
        drag=float(atom.get("drag", 1) or 0),
        jitter=0.0,
        key="sim_spark",
    )
    role = atom.get("role", "spark")
    out = np.zeros((H, W), np.float32)
    if data["n"] == 0 or t >= data["max_life"]:
        return {role: out}
    life = data["life"]
    alive = t < life
    if not np.any(alive):
        return {role: out}
    env = np.clip(1.0 - t / np.maximum(life, 1.0), 0.0, 1.0) ** 0.5
    xs = data["px"][t] + ctx.origin[0] + 0.5
    ys = data["py"][t] + ctx.origin[1] + 0.5
    vx = data["vx"][t]
    vy = data["vy"][t]
    speed = np.sqrt(vx * vx + vy * vy)
    base_angle = math.radians(float(atom.get("angle", 0) or 0) + ctx.angle_deg)
    dirx = np.where(speed > 1e-6, vx / np.maximum(speed, 1e-6), math.cos(base_angle))
    diry = np.where(speed > 1e-6, vy / np.maximum(speed, 1e-6), math.sin(base_angle))
    l_a, l_b = curves.as_ab(atom.get("length", [4, 2]), 4.0, 2.0)
    prog = np.clip(t / np.maximum(life, 1.0), 0.0, 1.0)
    lengths = np.clip(l_a + (l_b - l_a) * prog, 0.0, 32.0)
    _draw_trail_line(out, xs[alive], ys[alive], dirx[alive], diry[alive], lengths[alive], env[alive], W, H, decay=0.55)
    np.clip(out, 0.0, 1.3, out=out)
    return {role: out}


def render_debris(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    W, H = ctx.width, ctx.height
    data = _simulate(
        ctx,
        count=int(atom.get("count", 8)),
        speed_range=atom["speed"],
        angle_deg=float(atom.get("angle", 0) or 0) + ctx.angle_deg,
        spread=float(atom.get("spread", 90) or 0),
        life_range=atom["life"],
        gravity=float(atom.get("gravity", 120) or 0),
        drag=float(atom.get("drag", 1) or 0),
        jitter=0.0,
        key="sim_debris",
    )
    role = atom.get("role", "dark")
    out = np.zeros((H, W), np.float32)
    if data["n"] == 0 or t >= data["max_life"]:
        return {role: out}
    life = data["life"]
    alive = t < life
    if not np.any(alive):
        return {role: out}
    env = np.minimum(1.0, np.clip(1.0 - t / np.maximum(life, 1.0), 0.0, 1.0) * 4.0) * 0.95
    xs = data["px"][t] + ctx.origin[0] + 0.5
    ys = data["py"][t] + ctx.origin[1] + 0.5
    shape = atom.get("shape", "px2")
    w_map = {"px1": 1, "px2": 2, "px3": 3, "rect": 3}
    h_map = {"px1": 1, "px2": 2, "px3": 3, "rect": 2}
    w0, h0 = w_map.get(shape, 2), h_map.get(shape, 2)
    if atom.get("spin"):
        idx = np.arange(data["n"])
        flip = ((idx + t) // 2) % 2 == 1
        shift = np.where(flip, 1.0, -1.0)
        xs = xs + shift * 0.5
    ix = np.floor(xs).astype(np.int64)
    iy = np.floor(ys).astype(np.int64)
    widths = np.full(data["n"], w0, np.int64)
    heights = np.full(data["n"], h0, np.int64)
    _stamp_blocks(out, ix[alive], iy[alive], widths[alive], heights[alive], env[alive], W, H)
    np.clip(out, 0.0, 1.3, out=out)
    return {role: out}


def _midpoint_displace(p0: tuple[float, float], p1: tuple[float, float], disp: float, depth: int, rng: np.random.Generator) -> list[tuple[float, float]]:
    points = [p0, p1]
    for level in range(depth):
        nxt = [points[0]]
        amp = disp * (0.5 ** (level + 1))
        for a, b in zip(points, points[1:]):
            mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
            vx, vy = b[0] - a[0], b[1] - a[1]
            seg = math.hypot(vx, vy)
            if seg > 1e-6:
                nx, ny = -vy / seg, vx / seg
            else:
                nx, ny = 0.0, 0.0
            off = float(rng.uniform(-1.0, 1.0)) * amp
            nxt.append((mx + nx * off, my + ny * off))
            nxt.append(b)
        points = nxt
    return points


def render_lightning(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    H, W = ctx.height, ctx.width
    core_role = atom.get("core_role", "core")
    glow_role = atom.get("glow_role", "glow")
    core = np.zeros((H, W), np.float32)
    glow = np.zeros((H, W), np.float32)
    flicker = max(1, int(atom.get("flicker", 3) or 1))
    bucket = t // flicker
    rng = ctx.rng(1000 + bucket)
    frm = atom.get("from", {"x": -10, "y": 0})
    to = atom.get("to", {"x": 10, "y": 0})
    ox, oy = ctx.origin
    fx0, fy0 = _rot_world(float(frm.get("x", -10)), float(frm.get("y", 0)), ctx.angle_deg)
    tx0, ty0 = _rot_world(float(to.get("x", 10)), float(to.get("y", 0)), ctx.angle_deg)
    a = (ox + fx0, oy + fy0)
    b = (ox + tx0, oy + ty0)
    disp = float(atom.get("displacement", 10) or 0)
    main = _midpoint_displace(a, b, disp, 4, rng)
    width = max(float(atom.get("width", 2) or 1), 1.0)
    segments: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    for s0, s1 in zip(main, main[1:]):
        segments.append((s0, s1, width))
    branches = int(atom.get("branches", 3) or 0)
    branch_len = float(atom.get("branch_length", 14) or 0)
    if branches > 0 and branch_len > 0 and len(main) >= 3:
        for _ in range(branches):
            idx = int(rng.integers(1, len(main) - 1))
            base = main[idx]
            vx, vy = main[idx + 1][0] - main[idx - 1][0], main[idx + 1][1] - main[idx - 1][1]
            ang = math.atan2(vy, vx) + float(rng.uniform(0.5, 1.2)) * (1 if rng.uniform() > 0.5 else -1)
            end = (base[0] + math.cos(ang) * branch_len, base[1] + math.sin(ang) * branch_len)
            br = _midpoint_displace(base, end, disp * 0.55, 2, rng)
            for s0, s1 in zip(br, br[1:]):
                segments.append((s0, s1, max(1.0, width * 0.65)))
    for s0, s1, sw in segments:
        dist = _seg_dist(ctx.xx, ctx.yy, s0, s1)
        core = np.maximum(core, np.clip(sw / 2.0 + 0.5 - dist, 0.0, 1.0))
        gw = max(sw * 3.2, 2.5)
        glow = np.maximum(glow, np.clip(1.0 - dist / (gw / 2.0 + 0.5), 0.0, 1.0) ** 2 * 0.75)
    env = 1.0 if p < 0.75 else max(0.0, (1.0 - p) / 0.25)
    flick = 0.85 + 0.15 * float(ctx.rng(2000 + bucket).uniform())
    core = np.clip(core * env * flick, 0.0, 1.3)
    glow = np.clip(glow * env * flick * 0.9, 0.0, 1.3)
    if core_role == glow_role:
        return {core_role: np.maximum(core, glow)}
    return {core_role: core, glow_role: glow}


def render_beam(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    H, W = ctx.height, ctx.width
    core_role = atom.get("core_role", "core")
    glow_role = atom.get("glow_role", "glow")
    o = atom.get("origin", {"x": 0, "y": 0})
    ox_l, oy_l = _rot_world(float(o.get("x", 0)), float(o.get("y", 0)), ctx.angle_deg)
    ox = ctx.origin[0] + ox_l
    oy = ctx.origin[1] + oy_l
    angle = float(atom.get("angle", 0) or 0) + ctx.angle_deg + float(atom.get("sweep", 0) or 0) * p
    rad = math.radians(angle)
    dirx, diry = math.cos(rad), math.sin(rad)
    dx = ctx.xx - ox
    dy = ctx.yy - oy
    along = dx * dirx + dy * diry
    perp = np.abs(-dx * diry + dy * dirx)
    length = max(float(atom.get("length", 96) or 1), 1.0)
    along_mask = ((along >= 0.0) & (along <= length)).astype(np.float32)
    w_a, w_b = curves.as_ab(atom.get("width", [6, 2]), 6.0, 2.0)
    width_cur = max(w_a + (w_b - w_a) * p, 1.0)
    taper = float(atom.get("taper", 0.6) or 0)
    along_prog = np.clip(along / length, 0.0, 1.0)
    core_w = width_cur * (1.0 - taper * 0.8 * along_prog)
    glow_w = np.maximum(core_w * 2.6, width_cur * 2.6)
    pulse_val = curves.pulse(atom.get("pulse", "steady"), p)
    env = 1.0 if p <= 0.85 else max(0.0, (1.0 - p) / 0.15)
    flick = 1.0
    flicker = int(atom.get("flicker", 0) or 0)
    if flicker > 0:
        bucket = t // flicker
        flick = 0.84 + 0.16 * float(ctx.rng(3000 + bucket).uniform())
    factor = pulse_val * env * flick
    core = np.clip(core_w / 2.0 + 0.5 - perp, 0.0, 1.0) * along_mask * factor
    glow = np.clip(1.0 - perp / (glow_w / 2.0 + 0.5), 0.0, 1.0) ** 2 * 0.7 * along_mask * factor
    core = np.clip(core, 0.0, 1.3).astype(np.float32)
    glow = np.clip(glow, 0.0, 1.3).astype(np.float32)
    if core_role == glow_role:
        return {core_role: np.maximum(core, glow)}
    return {core_role: core, glow_role: glow}


def _layer_motion(layer: dict) -> tuple[float, float]:
    motion = layer.get("motion") or {"x": 0, "y": 0}
    mx, my = float(motion.get("x", 0) or 0), float(motion.get("y", 0) or 0)
    return _rot_world(mx, my, float(layer.get("angle_deg", 0) or 0))


def _emitter_pos(layer: dict, spec: dict, frame: int) -> tuple[float, float]:
    origin = _origin_of(layer, spec)
    mx, my = _layer_motion(layer)
    start = resolve_at(layer.get("at", 0), event_frames(spec))
    rel = frame - start
    return origin[0] + mx * rel, origin[1] + my * rel


def render_trail(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    H, W = ctx.height, ctx.width
    role = atom.get("role", "hot")
    out = np.zeros((H, W), np.float32)
    length_frames = max(1, int(atom.get("length_frames", 8) or 1))
    taper = float(atom.get("taper", 0.6) or 0)
    jitter = float(atom.get("jitter", 1) or 0)
    w_a, w_b = curves.as_ab(atom.get("width", [4, 1]), 4.0, 1.0)
    speed = float(atom.get("speed", 6) or 0)
    frame_world = ctx.start + t
    follow_id = atom.get("follow")
    layers_by_id = {l.get("id"): l for l in ctx.spec.get("layers", []) if isinstance(l, dict)}
    # 头部位置（世界坐标）
    if follow_id and follow_id in layers_by_id:
        head = _emitter_pos(layers_by_id[follow_id], ctx.spec, frame_world)
        fmx, fmy = _layer_motion(layers_by_id[follow_id])
        has_motion = abs(fmx) + abs(fmy) > 1e-6
        points = []
        for k in range(min(length_frames, t + 1)):
            if has_motion:
                points.append(_emitter_pos(layers_by_id[follow_id], ctx.spec, frame_world - k))
            else:
                rad = math.radians(ctx.angle_deg)
                points.append((head[0] - math.cos(rad) * speed * k, head[1] - math.sin(rad) * speed * k))
    else:
        rad = math.radians(ctx.angle_deg)
        dirx, diry = math.cos(rad), math.sin(rad)
        head = (ctx.origin[0] + dirx * speed * t, ctx.origin[1] + diry * speed * t)
        mx, my = _layer_motion(ctx.layer)
        head = (head[0] + mx * t, head[1] + my * t)
        points = [(head[0] - dirx * speed * k, head[1] - diry * speed * k) for k in range(min(length_frames, t + 1))]
    if len(points) < 2:
        points.append((points[0][0] - 0.01, points[0][1]))
    # 抖动（确定性）
    if jitter > 0:
        jittered = []
        for k, (px, py) in enumerate(points):
            if k + 1 < len(points):
                nx, ny = -(points[k + 1][1] - py), (points[k + 1][0] - px)
                seg = math.hypot(nx, ny) or 1.0
                nx, ny = nx / seg, ny / seg
            else:
                nx, ny = 0.0, 0.0
            wob = jitter * 0.5 * math.sin((t - k) * 1.3 + k * 1.7)
            jittered.append((px + nx * wob, py + ny * wob))
        points = jittered
    total = max(len(points) - 1, 1)
    for k in range(len(points) - 1):
        a, b = points[k], points[k + 1]
        dist = _seg_dist(ctx.xx, ctx.yy, a, b)
        frac = k / max(1, total - 1) if total > 1 else 0.0
        w = max(w_a + (w_b - w_a) * frac, 0.75)
        energy = max(0.0, 1.0 - frac) ** 0.85 * (1.0 - taper * frac)
        band = np.clip(w / 2.0 + 0.5 - dist, 0.0, 1.0)
        out = np.maximum(out, band * energy)
    env = 1.0 if p <= 0.85 else max(0.0, (1.0 - p) / 0.15)
    out = np.clip(out * env, 0.0, 1.3).astype(np.float32)
    return {role: out}


# ---------------------------------------------------------------- P0 资产模式新增原子
def render_hit_arc(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """受击弧光：绕锚点的月牙弧（C-01 方向提示）。"""
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    r = np.sqrt(dx * dx + dy * dy)
    theta = np.arctan2(dy, dx)
    rot = math.radians(ctx.angle_deg + float(atom.get("rotation", 0) or 0))
    dth = (theta - rot + math.pi) % (2.0 * math.pi) - math.pi
    half = math.radians(float(atom.get("arc", 120) or 120)) / 2.0
    inside = (np.abs(dth) <= half).astype(np.float32)
    edge_fade = np.clip((half - np.abs(dth)) / max(half, 1e-3), 0.0, 1.0)
    taper = float(atom.get("taper", 0.7) or 0)
    ang_weight = np.clip(1.0 - taper * (1.0 - edge_fade), 0.0, 1.0)
    r_a, r_b = curves.as_ab(atom.get("radius", [10, 22]), 10.0, 22.0)
    prog = float(curves.ease(atom.get("ease", "ease_out_quad"), p))
    cur = r_a + (r_b - r_a) * prog
    th_a, th_b = curves.as_ab(atom.get("thickness", [4, 1]), 4.0, 1.0)
    th = max(th_a + (th_b - th_a) * p, 0.5)
    band = np.clip(1.0 - np.abs(r - cur) / (th / 2.0 + 0.5), 0.0, 1.0)
    env = 1.0 if p < 0.7 else max(0.0, (1.0 - p) / 0.3)
    buf = np.clip(band * inside * ang_weight * env, 0.0, 1.3).astype(np.float32)
    return {atom.get("role", "core"): buf}


def render_hit_star(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """眩晕星：绕锚点椭圆轨道旋转的小星星（C-01 重击/破防）。"""
    W, H = ctx.width, ctx.height
    role = atom.get("role", "spark")
    count = int(atom.get("count", 3) or 1)
    size = max(1, int(atom.get("size", 2) or 1))
    r_a, r_b = curves.as_ab(atom.get("radius", [7, 11]), 7.0, 11.0)
    rad = r_a + (r_b - r_a) * min(1.0, p * 1.4)
    spin = float(atom.get("spin", 18) or 0)
    squash = float(atom.get("squash", 0.55) or 0.55)
    phase = float(atom.get("phase", 0) or 0) + spin * t
    env = min(1.0, max(0.0, (1.0 - p) * 3.0)) * (0.78 + 0.22 * ((t % 2) == 0))
    buf = np.zeros((H, W), np.float32)
    for i in range(count):
        ang = math.radians(phase + i * 360.0 / max(count, 1))
        cx = int(math.floor(ctx.origin[0] + math.cos(ang) * rad))
        cy = int(math.floor(ctx.origin[1] + math.sin(ang) * rad * squash))
        for ddy in range(-size, size + 1):
            for ddx in range(-size, size + 1):
                if abs(ddx) + abs(ddy) <= size:
                    X, Y = cx + ddx, cy + ddy
                    if 0 <= X < W and 0 <= Y < H:
                        buf[Y, X] = max(float(buf[Y, X]), float(env))
    return {role: np.clip(buf, 0.0, 1.3).astype(np.float32)}


def render_muzzle_flash(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """发射口闪光：沿朝向喷出的锥形枪口焰（C-06 cast 阶段）。"""
    role = atom.get("role", "core")
    glow_role = atom.get("glow_role")
    length = max(float(atom.get("length", 12) or 12), 1.0)
    spread = math.radians(float(atom.get("spread", 55) or 55))
    w_a, w_b = curves.as_ab(atom.get("width", [5, 1]), 5.0, 1.0)
    cur_len = length * (0.55 + 0.45 * float(curves.ease("ease_out_quad", p)))
    rad = math.radians(ctx.angle_deg)
    dx = ctx.xx - ctx.origin[0]
    dy = ctx.yy - ctx.origin[1]
    along = dx * math.cos(rad) + dy * math.sin(rad)
    perp = np.abs(-dx * math.sin(rad) + dy * math.cos(rad))
    theta = np.arctan2(perp, along)
    inside = (along >= 0.0) & (along <= cur_len) & (theta <= spread / 2.0)
    frac = np.clip(along / max(cur_len, 1e-3), 0.0, 1.0)
    w = np.maximum(w_a + (w_b - w_a) * frac, 0.75)
    env = max(0.0, 1.0 - p) ** 0.7
    cone = inside.astype(np.float32) * np.clip(1.0 - 0.4 * frac, 0.0, 1.0)
    shaft = np.clip(1.0 - perp / (w * 0.6 + 0.5), 0.0, 1.0) * ((along >= 0.0) & (along <= cur_len))
    core = np.clip(np.maximum(cone, shaft * 1.15) * env, 0.0, 1.3).astype(np.float32)
    out: dict[str, np.ndarray] = {role: core}
    if glow_role:
        out[glow_role] = np.clip(cone * 0.55 * env, 0.0, 1.3).astype(np.float32)
    return out


def render_bullet_core(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """程序化像素弹体：orb / arrow / dart / bullet / shuriken，锚点即弹体中心（C-06）。"""
    W, H = ctx.width, ctx.height
    core_role = atom.get("core_role", "core")
    edge_role = atom.get("edge_role", "mid")
    glow_role = atom.get("glow_role", "glow")
    shape = atom.get("shape", "orb")
    size = max(float(atom.get("size", 5) or 5), 2.0)
    speed = float(atom.get("speed", 3) or 0)
    rad = math.radians(ctx.angle_deg)
    head_x = ctx.origin[0] + math.cos(rad) * speed * t
    head_y = ctx.origin[1] + math.sin(rad) * speed * t
    dx = ctx.xx - head_x
    dy = ctx.yy - head_y
    lx, ly = _rot_local(dx, dy, ctx.angle_deg)
    ax = np.abs(lx)
    ay = np.abs(ly)
    r = np.sqrt(dx * dx + dy * dy)
    if shape == "arrow":
        half = size / 2.0
        base = np.clip((half - lx) / max(size, 1e-3), 0.0, 1.0)
        tri = (lx >= -half) & (lx <= half) & (ay <= (size * 0.28) * base + 0.5)
        inner = (lx >= -half * 0.45) & (lx <= half * 0.8) & (ay <= (size * 0.14) * base + 0.2)
    elif shape == "dart":
        tri = (ax / (size * 0.65) + ay / (size * 0.28 + 1e-6)) <= 1.0
        inner = (ax / (size * 0.34) + ay / (size * 0.13 + 1e-6)) <= 1.0
    elif shape == "bullet":
        tri = (ax <= size * 0.62) & (ay <= size * 0.32 + 0.5)
        tip = (lx > size * 0.25) & (lx <= size * 0.72) & (ay <= size * 0.32 * np.clip((size * 0.72 - lx) / (size * 0.47), 0.0, 1.0) + 0.35)
        tri = tri | tip
        inner = (ax <= size * 0.36) & (ay <= size * 0.14 + 0.3)
    elif shape == "shuriken":
        theta = np.arctan2(ly, lx)
        limit = size * 0.5 * (0.42 + 0.58 * np.abs(np.cos(theta * 2.0)) ** 1.2)
        tri = r <= limit
        inner = r <= size * 0.16
    else:  # orb
        tri = r <= size / 2.0
        inner = r <= size * 0.24
    edge_mask = tri & (~inner)
    core_mask = inner
    out: dict[str, np.ndarray] = {}
    if glow_role:
        halo = np.clip(1.0 - r / (size * 1.15 + 1.0), 0.0, 1.0) ** 2 * 0.65
        out[glow_role] = np.clip(halo, 0.0, 1.3).astype(np.float32)
    out[edge_role] = np.where(edge_mask, 1.0, 0.0).astype(np.float32)
    out[core_role] = np.where(core_mask, 1.0, 0.0).astype(np.float32)
    return out


def render_trail_ribbon(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """拖尾带：跟随弹体的渐细拖尾（带摆动与可选外辉光），与弹体分层导出（C-06）。"""
    W, H = ctx.width, ctx.height
    role = atom.get("role", "hot")
    glow_role = atom.get("glow_role")
    length_frames = max(1, int(atom.get("length_frames", 7) or 1))
    taper = float(atom.get("taper", 0.7) or 0)
    wobble = float(atom.get("wobble", 1.2) or 0)
    w_a, w_b = curves.as_ab(atom.get("width", [5, 1]), 5.0, 1.0)
    speed = float(atom.get("speed", 3) or 0)
    frame_world = ctx.start + t
    follow_id = atom.get("follow")
    layers_by_id = {l.get("id"): l for l in ctx.spec.get("layers", []) if isinstance(l, dict)}
    if follow_id and follow_id in layers_by_id:
        follower = layers_by_id[follow_id]
        head = _emitter_pos(follower, ctx.spec, frame_world)
        fmx, fmy = _layer_motion(follower)
        has_motion = abs(fmx) + abs(fmy) > 1e-6
        points = []
        for k in range(min(length_frames, t + 1)):
            if has_motion:
                points.append(_emitter_pos(follower, ctx.spec, frame_world - k))
            else:
                rad = math.radians(ctx.angle_deg)
                points.append((head[0] - math.cos(rad) * speed * k, head[1] - math.sin(rad) * speed * k))
    else:
        rad = math.radians(ctx.angle_deg)
        dirx, diry = math.cos(rad), math.sin(rad)
        head = (ctx.origin[0] + dirx * speed * t, ctx.origin[1] + diry * speed * t)
        mx, my = _layer_motion(ctx.layer)
        head = (head[0] + mx * t, head[1] + my * t)
        points = [(head[0] - dirx * speed * k, head[1] - diry * speed * k) for k in range(min(length_frames, t + 1))]
    if not points:
        points = [(ctx.origin[0], ctx.origin[1])]
    if len(points) < 2:
        points.append((points[0][0] - 0.01, points[0][1]))
    if wobble > 0:
        jittered = []
        for k, (px, py) in enumerate(points):
            if k + 1 < len(points):
                nx, ny = -(points[k + 1][1] - py), (points[k + 1][0] - px)
            else:
                nx, ny = -(points[k][1] - points[k - 1][1]), (points[k][0] - points[k - 1][0])
            seg = math.hypot(nx, ny) or 1.0
            nx, ny = nx / seg, ny / seg
            wv = wobble * math.sin((t - k) * 1.1 + k * 0.9) * (k / max(1, len(points) - 1))
            jittered.append((px + nx * wv, py + ny * wv))
        points = jittered
    total = max(len(points) - 1, 1)
    out = np.zeros((H, W), np.float32)
    glow = np.zeros((H, W), np.float32) if glow_role else None
    for k in range(len(points) - 1):
        a, b = points[k], points[k + 1]
        dist = _seg_dist(ctx.xx, ctx.yy, a, b)
        frac = k / max(1, total - 1) if total > 1 else 0.0
        w = max(w_a + (w_b - w_a) * frac, 0.75)
        energy = max(0.0, 1.0 - frac) ** 0.85 * (1.0 - taper * frac)
        band = np.clip(w / 2.0 + 0.5 - dist, 0.0, 1.0) * energy
        out = np.maximum(out, band)
        if glow is not None:
            gw = w * 2.2 + 1.0
            glow = np.maximum(glow, np.clip(1.0 - dist / (gw / 2.0 + 0.5), 0.0, 1.0) ** 2 * energy * 0.6)
    env = 1.0 if p <= 0.85 else max(0.0, (1.0 - p) / 0.15)
    result: dict[str, np.ndarray] = {role: np.clip(out * env, 0.0, 1.3).astype(np.float32)}
    if glow is not None:
        result[glow_role] = np.clip(glow * env, 0.0, 1.3).astype(np.float32)
    return result


# 内置 3×5 可商用像素字模（0-9），避免引入第三方字体授权问题（C-09）
DIGITS_3X5: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def _stamp_digit(buf: np.ndarray, text: str, x0: int, y0: int, px: int, tracking: int, W: int, H: int, energy: float = 1.0) -> None:
    total_w = len(text) * 3 * px + max(0, len(text) - 1) * tracking * px
    x = x0 - total_w // 2
    for ch in text:
        glyph = DIGITS_3X5.get(ch)
        if glyph is None:
            x += 4 * px + tracking * px
            continue
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    X0 = x + gx * px
                    Y0 = y0 + gy * px
                    for dy in range(px):
                        for dx in range(px):
                            X, Y = X0 + dx, Y0 + dy
                            if 0 <= X < W and 0 <= Y < H:
                                buf[Y, X] = max(float(buf[Y, X]), energy)
        x += 3 * px + tracking * px


def render_combo_number(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, np.ndarray]:
    """连击数字：程序化 3×5 像素字体 + 弹出缩放 + 硬阴影（C-09）。"""
    W, H = ctx.width, ctx.height
    role = atom.get("role", "core")
    shadow_role = atom.get("shadow_role")
    value = max(1, min(9999, int(atom.get("value", 1) or 1)))
    text = str(value)
    base_px = max(1, int(atom.get("pixel_size", 2) or 1))
    s_from = float(atom.get("scale_from", 1.6) or 1.0)
    s_to = float(atom.get("scale_to", 1.0) or 1.0)
    pop_frames = max(1, int(atom.get("pop_frames", 3) or 1))
    prog = min(1.0, t / max(1, pop_frames - 1 if pop_frames > 1 else 1))
    pop = float(curves.ease("ease_out_cubic", prog))
    scale = s_from + (s_to - s_from) * pop
    px = max(1, int(round(base_px * scale)))
    tracking = max(0, int(atom.get("tracking", 1) or 0))
    jitter = float(atom.get("jitter", 0) or 0)
    jx = jy = 0
    if jitter > 0 and t <= pop_frames:
        rng = ctx.rng(9000 + (t // 2))
        jx = int(round(float(rng.uniform(-jitter, jitter)) * max(0.0, 1.0 - t / max(1, pop_frames))))
        jy = int(round(float(rng.uniform(-jitter, jitter)) * max(0.0, 1.0 - t / max(1, pop_frames))))
    text_h = 5 * px
    cx = int(round(ctx.origin[0])) + jx
    cy = int(round(ctx.origin[1])) - text_h // 2 + jy
    env = 1.0 if p <= 0.8 else max(0.0, (1.0 - p) / 0.2) ** 0.6
    main = np.zeros((H, W), np.float32)
    _stamp_digit(main, text, cx, cy, px, tracking, W, H, energy=1.0)
    main = np.clip(main * env, 0.0, 1.3)
    out: dict[str, np.ndarray] = {role: main.astype(np.float32)}
    if shadow_role:
        shadow = np.zeros((H, W), np.float32)
        off = max(1, px)
        _stamp_digit(shadow, text, cx + off, cy + off, px, tracking, W, H, energy=1.0)
        out[shadow_role] = np.clip(shadow * env, 0.0, 1.3).astype(np.float32)
    return out


def render_local_asset(atom: dict, ctx: RenderContext, t: int, p: float) -> dict[str, Any]:
    """用户素材槽：读取本地素材库用户素材帧并适配到画布；返回 __rgba__ 直通缓冲（C-26）。"""
    H, W = ctx.height, ctx.width
    empty_rgb = np.zeros((H, W, 3), np.float32)
    empty_a = np.zeros((H, W), np.float32)
    asset_id = str(atom.get("asset_id", "") or "")
    if not ctx.local_resolver or not asset_id:
        return {"__rgba__": (empty_rgb, empty_a)}
    frames = ctx.local_resolver(asset_id)
    if not frames:
        return {"__rgba__": (empty_rgb, empty_a)}
    src = frames[t % len(frames)] if len(frames) > 1 else frames[0]
    sh, sw = src.shape[:2]
    fit = atom.get("fit", "contain")
    if fit == "stretch":
        nw, nh = W, H
    elif fit == "native":
        nw, nh = sw, sh
    else:
        scale = min(1.0, W / max(sw, 1), H / max(sh, 1))
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    if (nw, nh) != (sw, sh):
        from PIL import Image

        src = np.array(Image.fromarray(src, "RGBA").resize((nw, nh), Image.NEAREST), dtype=np.uint8)
    anchor = atom.get("anchor", "center")
    ox, oy = ctx.origin
    if anchor == "top":
        x0 = int(round(ox - nw / 2.0))
        y0 = int(round(oy))
    elif anchor == "bottom":
        x0 = int(round(ox - nw / 2.0))
        y0 = int(round(oy - nh))
    else:
        x0 = int(round(ox - nw / 2.0))
        y0 = int(round(oy - nh / 2.0))
    rgb = np.zeros((H, W, 3), np.float32)
    alpha = np.zeros((H, W), np.float32)
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    cw = min(nw - sx0, W - dx0)
    ch = min(nh - sy0, H - dy0)
    if cw <= 0 or ch <= 0:
        return {"__rgba__": (empty_rgb, empty_a)}
    patch = src[sy0 : sy0 + ch, sx0 : sx0 + cw]
    prgb = patch[..., :3].astype(np.float32)
    pa = patch[..., 3].astype(np.float32) / 255.0
    tone = atom.get("tone", "none")
    if tone in ("silhouette", "tint"):
        role = atom.get("tint_role", "core")
        pal = ctx.palette.get("roles", {})
        hex_color = pal.get(role) or pal.get("core") or "#ffffff"
        from .colorize import hex_to_rgb

        tr, tg, tb = hex_to_rgb(hex_color)
        tint = np.array([float(tr), float(tg), float(tb)], np.float32)
        if tone == "silhouette":
            prgb = np.broadcast_to(tint, prgb.shape).copy()
        else:
            strength = float(atom.get("tint_strength", 0.5) or 0.0)
            prgb = prgb * (1.0 - strength) + tint * strength
    rgb[dy0 : dy0 + ch, dx0 : dx0 + cw] = prgb
    alpha[dy0 : dy0 + ch, dx0 : dx0 + cw] = pa
    return {"__rgba__": (rgb, alpha)}


ATOM_RENDERERS = {
    "particle_burst": render_particle_burst,
    "spark": render_spark,
    "glow": render_glow,
    "flash": render_flash,
    "shockwave": render_shockwave,
    "impact_star": render_impact_star,
    "lightning": render_lightning,
    "beam": render_beam,
    "trail": render_trail,
    "debris": render_debris,
    "hit_arc": render_hit_arc,
    "hit_star": render_hit_star,
    "muzzle_flash": render_muzzle_flash,
    "bullet_core": render_bullet_core,
    "trail_ribbon": render_trail_ribbon,
    "combo_number": render_combo_number,
    "local_asset": render_local_asset,
}
