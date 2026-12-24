"""候选 Spec 构造公共工具（VFX / 美术 / 挂载共用）。"""
from __future__ import annotations

import copy
import math
from typing import Any


def layer(
    lid: str,
    atom: dict,
    *,
    at: Any = 0,
    duration: int | None = None,
    blend: str = "normal",
    origin: Any = "pivot",
    opacity: Any = 1,
    angle_deg: float = 0,
    palette: str | None = None,
    motion: dict | None = None,
) -> dict:
    out: dict[str, Any] = {
        "id": lid,
        "at": at,
        "origin": origin,
        "blend": blend,
        "opacity": opacity,
        "angle_deg": angle_deg,
        "atom": atom,
    }
    if duration is not None:
        out["duration"] = max(1, int(duration))
    if palette:
        out["palette"] = palette
    if motion:
        out["motion"] = motion
    return out


def glow(radius: float, *, intensity: float = 0.7, role: str = "hot", falloff: str = "quad", pulse: str = "steady") -> dict:
    return {"type": "glow", "radius": round(radius, 2), "falloff": falloff, "intensity": intensity, "pulse": pulse, "role": role}


def flash(shape: str = "circle", radius: float = 8, *, intensity: float = 0.9, role: str = "core", ease: str = "ease_out_quad", duration: int | None = None) -> dict:
    out = {"type": "flash", "shape": shape, "radius": round(radius, 2), "intensity": intensity, "role": role, "ease": ease}
    if duration is not None:
        out["duration"] = int(duration)
    return out


def shockwave(radius: tuple[float, float], thickness: tuple[float, float], *, aspect: float = 1.0, rotation: float = 0, arc: float = 360, ease: str = "ease_out_quad", role: str = "edge") -> dict:
    return {
        "type": "shockwave",
        "radius": [round(max(1.0, radius[0]), 2), round(radius[1], 2)],
        "thickness": [round(thickness[0], 2), round(thickness[1], 2)],
        "aspect": round(aspect, 3),
        "rotation": round(rotation, 2),
        "arc": round(arc, 2),
        "ease": ease,
        "role": role,
    }


def impact_star(rays: int = 8, outer: float = 12, *, inner: float = 2, rotation: float = 0, taper: float = 0.65, role: str = "core", ease: str = "ease_out_expo") -> dict:
    return {
        "type": "impact_star",
        "rays": rays,
        "inner_radius": round(inner, 2),
        "outer_radius": round(outer, 2),
        "rotation": round(rotation, 2),
        "taper": taper,
        "role": role,
        "ease": ease,
    }


def spark(count: int, speed: tuple[float, float], *, angle: float = 0, spread: float = 90, length: tuple[float, float] = (4, 2), life: tuple[int, int] = (5, 8), gravity: float = 30, drag: float = 1.0, role: str = "spark", ease: str | None = None) -> dict:
    out = {
        "type": "spark",
        "count": int(count),
        "speed": [round(speed[0], 2), round(speed[1], 2)],
        "angle": round(angle, 2),
        "spread": round(spread, 2),
        "length": [round(length[0], 2), round(length[1], 2)],
        "life": [int(life[0]), int(life[1])],
        "gravity": gravity,
        "drag": drag,
        "role": role,
    }
    if ease:
        out["ease"] = ease
    return out


def burst(count: int, speed: tuple[float, float], *, angle: float = 0, spread: float = 360, life: tuple[int, int] = (7, 11), size: tuple[int, int] = (2, 1), shape: str = "dot", role: str = "hot", spark_role: str | None = None, gravity: float = 0, drag: float = 1.2, jitter: float = 1.0) -> dict:
    out = {
        "type": "particle_burst",
        "count": int(count),
        "speed": [round(speed[0], 2), round(speed[1], 2)],
        "angle": round(angle, 2),
        "spread": round(spread, 2),
        "gravity": gravity,
        "drag": drag,
        "life": [int(life[0]), int(life[1])],
        "size": [int(size[0]), int(size[1])],
        "shape": shape,
        "role": role,
        "jitter": jitter,
    }
    if spark_role:
        out["spark_role"] = spark_role
    return out


def debris(count: int, *, shape: str = "px2", speed: tuple[float, float] = (10, 24), angle: float = -90, spread: float = 80, gravity: float = -18, drag: float = 1.6, life: tuple[int, int] = (9, 14), spin: bool = True, role: str = "smoke") -> dict:
    return {
        "type": "debris",
        "count": int(count),
        "shape": shape,
        "speed": [round(speed[0], 2), round(speed[1], 2)],
        "angle": round(angle, 2),
        "spread": round(spread, 2),
        "gravity": gravity,
        "drag": drag,
        "life": [int(life[0]), int(life[1])],
        "spin": spin,
        "role": role,
    }


def hit_arc(radius: tuple[float, float], thickness: tuple[float, float], *, arc: float = 110, rotation: float = 0, taper: float = 0.7, role: str = "hot", ease: str = "ease_out_quad") -> dict:
    return {
        "type": "hit_arc",
        "radius": [round(radius[0], 2), round(radius[1], 2)],
        "thickness": [round(thickness[0], 2), round(thickness[1], 2)],
        "arc": round(arc, 2),
        "rotation": round(rotation, 2),
        "taper": taper,
        "role": role,
        "ease": ease,
    }


def hit_star(count: int = 4, radius: tuple[float, float] = (10, 14), *, size: int = 2, spin: float = 12, squash: float = 0.6, phase: float = 0, role: str = "spark") -> dict:
    return {
        "type": "hit_star",
        "count": int(count),
        "radius": [round(radius[0], 2), round(radius[1], 2)],
        "size": int(size),
        "spin": spin,
        "squash": squash,
        "phase": phase,
        "role": role,
    }


def hit_star_ring(count: int = 4, radius: tuple[float, float] = (10, 14), *, size: int = 2, spin: float = 12, squash: float = 0.6, phase: float = 0, role: str = "spark") -> dict:
    return hit_star(count, radius, size=size, spin=spin, squash=squash, phase=phase, role=role)


def beam(length: float, width: tuple[float, float], *, origin: tuple[float, float] = (0, 0), angle: float = 0, taper: float = 0.5, sweep: float = 0, pulse: str = "steady", flicker: int = 1, core_role: str = "core", glow_role: str = "glow") -> dict:
    return {
        "type": "beam",
        "origin": {"x": round(origin[0], 2), "y": round(origin[1], 2)},
        "angle": round(angle, 2),
        "length": round(length, 2),
        "width": [round(width[0], 2), round(width[1], 2)],
        "taper": taper,
        "sweep": sweep,
        "pulse": pulse,
        "flicker": flicker,
        "core_role": core_role,
        "glow_role": glow_role,
    }


def lightning(frm: tuple[float, float], to: tuple[float, float], *, disp: float = 8, branches: int = 3, branch_length: float = 10, width: float = 2, flicker: int = 2, core_role: str = "core", glow_role: str = "glow") -> dict:
    return {
        "type": "lightning",
        "from": {"x": round(frm[0], 2), "y": round(frm[1], 2)},
        "to": {"x": round(to[0], 2), "y": round(to[1], 2)},
        "displacement": disp,
        "branches": int(branches),
        "branch_length": branch_length,
        "width": width,
        "flicker": int(flicker),
        "core_role": core_role,
        "glow_role": glow_role,
    }


def trail(length_frames: int = 7, width: tuple[float, float] = (4, 1), *, speed: float = 2.2, origin: tuple[float, float] = (0, 0), angle: float = 0, jitter: float = 1.0, taper: float = 0.6, role: str = "hot", follow: str | None = None) -> dict:
    out = {
        "type": "trail",
        "length_frames": int(length_frames),
        "width": [round(width[0], 2), round(width[1], 2)],
        "taper": taper,
        "jitter": jitter,
        "speed": speed,
        "role": role,
    }
    if follow:
        out["follow"] = follow
    return out


def events_for(frames: int, *, loop: bool = False, impact_ratio: float = 0.25) -> list[dict]:
    impact = max(2, min(frames - 2, int(round(frames * impact_ratio))))
    evs = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": max(1, impact - 2)},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": max(impact + 2, frames - 5)},
    ]
    if loop:
        evs = [{"name": "impact", "frame": impact}]
    return evs


def base_spec(*, name: str, title: str, kind: str, domain: str, palette: str, width: int, height: int, frames: int, fps: float, layers: list[dict], events: list[dict], seed: int, loop: bool = False, element: str = "", tags: list[str] | None = None, engine_hints: dict | None = None, anchors: dict | None = None) -> dict:
    c = width // 2
    spec: dict[str, Any] = {
        "spec_version": 1,
        "name": name,
        "title": title,
        "kind": kind,
        "domain": domain,
        "description": title,
        "tags": tags or [],
        "canvas": {"width": width, "height": height, "scale": 1},
        "timing": {"fps": fps, "frames": frames, "loop": loop},
        "pivot": {"x": c, "y": height // 2},
        "anchors": anchors or {"origin": {"x": c, "y": height // 2}, "target": {"x": c, "y": height // 2}},
        "palette": palette,
        "seed": seed,
        "events": events,
        "layers": layers,
        "triggers": [],
        "element": element,
        "engine_hints": engine_hints or {},
        "export": {"formats": ["spritesheet", "png_sequence"], "trim": False, "metadata": "pixelloom", "padding": 0, "outline": "none"},
    }
    return spec


def safe_radius(width: int) -> float:
    return round(width * 0.34, 2)


def clamp_speed(max_speed: float, max_life: int, width: int, fps: float = 24.0, fraction: float = 0.72) -> float:
    """根据寿命与画布安全半径限制最大速度，避免粒子出画被裁切。"""
    r = safe_radius(width) * fraction
    return max(4.0, min(max_speed, r * fps / max(1, max_life) * 0.9))


def alt_palette(palette: str) -> str:
    """调色板循环用的备选色板（同亮度气质、不同色相，且都在内置 12 色板中）。"""
    mapping = {
        "fire_ember": "arcane_violet",
        "arcane_violet": "neon_magenta",
        "neon_magenta": "volt_cyan",
        "volt_cyan": "gale_jade",
        "gale_jade": "holy_gold",
        "holy_gold": "fire_ember",
        "frost_azure": "arcane_violet",
        "poison": "toxic_lime",
        "toxic_lime": "gale_jade",
        "void_crimson": "arcane_violet",
        "steel_ash": "pal_ui_neutral",
        "pal_ui_neutral": "frost_azure",
        "pal_hit_danger_red": "fire_ember",
    }
    return mapping.get(palette, "arcane_violet")


P2_STYLE_PROFILES: dict[str, dict] = {
    "crisp_classic": {"aspect": 1.0, "spread": 1.0, "density": 1.0, "glow_mul": 1.0, "flash_mul": 1.0, "rot_step": 9.0},
    "bold_arcade": {"aspect": 0.92, "spread": 1.08, "density": 1.12, "glow_mul": 1.06, "flash_mul": 1.06, "rot_step": 15.0},
    "dark_gothic": {"aspect": 0.86, "spread": 0.9, "density": 0.9, "glow_mul": 0.94, "flash_mul": 0.94, "rot_step": 12.0},
    "pastel_fable": {"aspect": 0.97, "spread": 1.18, "density": 1.0, "glow_mul": 1.04, "flash_mul": 1.0, "rot_step": 18.0},
    "neon_cyber": {"aspect": 1.0, "spread": 1.24, "density": 1.08, "glow_mul": 1.0, "flash_mul": 1.08, "rot_step": 21.0},
    "minimal_flat": {"aspect": 0.94, "spread": 0.8, "density": 0.78, "glow_mul": 0.9, "flash_mul": 0.92, "rot_step": 6.0},
}
_PULSE_CYCLE = ("steady", "pulse", "ease_in_out_sine", "ease_out_quad")


def apply_p2_variation(layers: list[dict], cand: dict) -> list[dict]:
    """P2 新候选的确定性视觉差异化：按 style + seed 调整主图层几何/密度/脉动。

    仅作用于 P2 新候选（pool 以 p2 开头），不改变已交付的 P1 100 套像素；
    cover_ring/cover_glow 保持不变以保证覆盖率/防裁切。旧态为 suffixed 参数不变，
    因此确定性、可复现（同 seed + style 输出一致）。
    """
    style = str(cand.get("style") or "crisp_classic")
    prof = P2_STYLE_PROFILES.get(style, P2_STYLE_PROFILES["crisp_classic"])
    seed = int(cand.get("seed") or 0)
    rot = ((seed % 9) - 4) * float(prof.get("rot_step", 10.0))
    out: list[dict] = []
    for ly in layers:
        if ly.get("id") in ("cover_ring", "cover_glow"):
            out.append(ly)
            continue
        ly = copy.deepcopy(ly)
        atom = ly.get("atom") or {}
        t = atom.get("type")
        centered = ly.get("origin") in (None, "pivot")
        if centered and t in ("shockwave", "hit_arc", "impact_star", "hit_star", "spark", "particle_burst", "debris"):
            if "rotation" in atom:
                atom["rotation"] = round(float(atom.get("rotation", 0)) + rot, 2)
            elif "angle" in atom:
                atom["angle"] = round(float(atom.get("angle", 0)) + rot, 2)
            elif "phase" in atom:
                atom["phase"] = round((float(atom.get("phase", 0)) + rot) % 360.0, 2)
        if centered and t == "shockwave" and "aspect" in atom:
            asp = float(atom["aspect"]) * float(prof.get("aspect", 1.0))
            atom["aspect"] = round(min(1.0, max(0.55, asp)), 3)
        if centered and t in ("spark", "particle_burst", "debris") and "spread" in atom:
            atom["spread"] = round(min(360.0, max(8.0, float(atom["spread"]) * float(prof.get("spread", 1.0)))), 2)
        if t in ("spark", "particle_burst", "debris") and "count" in atom:
            atom["count"] = max(2, int(round(int(atom["count"]) * float(prof.get("density", 1.0)))))
        if t == "glow":
            mul = float(prof.get("glow_mul", 1.0)) * (0.94 + ((seed >> 5) % 13) / 100.0)
            if not centered:
                mul = min(1.0, mul)
            atom["radius"] = round(max(1.5, float(atom.get("radius", 4)) * mul), 2)
            if "pulse" in atom:
                atom["pulse"] = _PULSE_CYCLE[(seed >> 9) % len(_PULSE_CYCLE)]
        if t == "flash":
            atom["radius"] = round(max(2.0, float(atom.get("radius", 8)) * float(prof.get("flash_mul", 1.0))), 2)
        if centered and t == "impact_star" and "rays" in atom:
            atom["rays"] = max(3, min(16, int(atom["rays"]) + ((seed >> 7) % 3) - 1))
        out.append(ly)
    return out


def apply_stage_variation(layers: list[dict], cand: dict) -> list[dict]:
    """P3/P4 新候选的二级确定性差异化（仅作用于 stage=p3/p4，P1/P2 输出不变）。

    在 P2 style 差异化之上，再按 seed 做一轮旋转/密度/半径/厚度/脉动的确定性调整，
    扩大同族同元素组合的视觉空间并降低近似重复风险；cover_ring/cover_glow 保持不变。
    """
    stage = str(cand.get("stage") or "")
    if stage not in ("p3", "p4"):
        return layers
    seed = int(cand.get("seed") or 0)
    rot = ((((seed >> 17) % 9) - 4) * (13.0 if stage == "p3" else 17.0))
    mul_range = 0.9 if stage == "p3" else 0.84
    out: list[dict] = []
    for ly in layers:
        if ly.get("id") in ("cover_ring", "cover_glow"):
            out.append(ly)
            continue
        ly = copy.deepcopy(ly)
        atom = ly.get("atom") or {}
        t = atom.get("type")
        centered = ly.get("origin") in (None, "pivot")
        if centered and t in ("shockwave", "hit_arc", "impact_star", "hit_star", "spark", "particle_burst", "debris"):
            if "rotation" in atom:
                atom["rotation"] = round(float(atom.get("rotation", 0)) + rot, 2)
            elif "angle" in atom:
                atom["angle"] = round(float(atom.get("angle", 0)) + rot, 2)
            elif "phase" in atom:
                atom["phase"] = round((float(atom.get("phase", 0)) + rot) % 360.0, 2)
        if centered and t == "shockwave" and "aspect" in atom:
            asp = float(atom["aspect"]) * mul_range
            atom["aspect"] = round(min(1.0, max(0.55, asp)), 3)
        if t in ("spark", "particle_burst", "debris") and "count" in atom:
            mul = 0.9 + ((seed >> 19) % 25) / 100.0
            atom["count"] = max(2, int(round(int(atom["count"]) * mul)))
        if t == "glow":
            mul = 0.88 + ((seed >> 23) % 21) / 100.0
            if not centered:
                mul = min(1.0, mul)
            atom["radius"] = round(max(1.5, float(atom.get("radius", 4)) * mul), 2)
            if "pulse" in atom:
                atom["pulse"] = _PULSE_CYCLE[(seed >> 27) % len(_PULSE_CYCLE)]
        if t == "flash":
            atom["radius"] = round(max(2.0, float(atom.get("radius", 8)) * (0.9 + ((seed >> 29) % 21) / 100.0)), 2)
        if centered and t == "shockwave" and "thickness" in atom:
            th = atom["thickness"]
            atom["thickness"] = [round(max(1.0, float(th[0]) * mul_range), 2), round(max(1.0, float(th[1])), 2)]
        out.append(ly)
    return out


def cover_ring_layer(width: int, frames: int, target: str = "environment", variant: int = 0, seed: int = 0) -> list[dict]:
    """全时长覆盖环形底衬：保证每一帧非空、≥2 色、轮廓面积达标且逐帧变化（避免空白/重复帧）。
    半径/椭圆度/厚度/初始角度均受 seed 影响，避免不同资产帧字节完全一致。"""
    R = safe_radius(width)
    aspect = (0.72 if target in ("ui", "text") else 0.86) + (((seed >> 11) % 5) - 2) * 0.012
    r0 = R * (0.50 + ((seed >> 3) % 11) / 100.0)
    r1 = R * (0.84 + ((seed >> 7) % 9) / 100.0)
    if r1 <= r0 + 1:
        r1 = r0 + R * 0.3
    rot = (seed + variant * 23) % 360
    t0 = 3 + (seed % 2)
    return [
        layer(
            "cover_ring",
            shockwave((r0, r1), (t0, max(1, t0 - 1)), aspect=min(0.95, max(0.6, aspect)), rotation=rot, role="edge", ease="linear"),
            at=0,
            duration=frames,
            blend="normal",
        ),
        layer(
            "cover_glow",
            glow(R * (0.42 + ((seed >> 13) % 7) / 100.0), intensity=0.42, role="hot", pulse="ease_in_out_sine"),
            at=0,
            duration=frames,
            blend="add",
        ),
    ]
