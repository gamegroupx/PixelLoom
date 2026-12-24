"""VFX 族 Spec 构建（18 族，64/96/128，16-24 帧，≤6 色，轮廓不出画）。"""
from __future__ import annotations

from typing import Any

from .builders_common import (
    apply_p2_variation,
    apply_stage_variation,
    base_spec,
    cover_ring_layer,
    beam,
    burst,
    clamp_speed,
    debris,
    events_for,
    flash,
    glow,
    hit_arc,
    hit_star,
    impact_star,
    layer,
    lightning,
    safe_radius,
    shockwave,
    spark,
    trail,
)


def build_vfx_spec(cand: dict) -> dict:
    fam = cand["family"]
    W = int(cand["width"])
    n = int(cand["frames"])
    fps = float(cand.get("fps", 24))
    pal = cand["palette"]
    elem = cand["element"]
    seed = int(cand["seed"])
    v = int(cand.get("variant", 0))
    R = safe_radius(W)
    q = W / 64.0
    hero = bool(cand.get("hero"))
    loop = False
    impact = max(2, min(n - 2, int(round(n * 0.25))))
    evs = events_for(n, loop=loop, impact_ratio=0.25)
    layers: list[dict] = []
    blend_main = "add"

    def spd(lo: float, hi: float, max_life: int, frac: float = 0.72) -> tuple[float, float]:
        hi_c = clamp_speed(hi * q, max_life, W, fps, frac)
        return (min(lo * q, hi_c * 0.75), hi_c)

    if fam == "explosion":
        max_life = 10
        s = spd(14, 34, max_life, 0.62)
        layers = [
            layer("pre_glow", glow(R * 0.35, intensity=0.55, role="hot", pulse="ease_out_quad"), at=0, duration=impact + 1, blend="add"),
            layer("pre_ring", shockwave((R * 0.08, R * 0.34), (2, 1), aspect=1.0, rotation=v * 20, role="edge", ease="linear"), at=0, duration=impact + 1, blend="normal"),
            layer("impact_flash", flash("star", R * 0.4, intensity=0.9, role="core"), at="impact", duration=3, blend="add"),
            layer("blast_ring", shockwave((R * 0.18, R * 0.85), (3.5, 1), aspect=1.0, rotation=v * 20, role="edge"), at="impact", duration=n - impact, blend="normal"),
            layer("inner_ring", shockwave((R * 0.12, R * 0.62), (2, 1), aspect=1.0, role="hot"), at={"cue": "impact", "offset": 1}, duration=max(4, n - impact - 1), blend="add"),
            layer("burst", burst(int(16 + v * 2), s, angle=v * 30, spread=360, life=(6, max_life), size=(2, 1), shape="streak", role="hot", spark_role="spark", gravity=18, drag=1.5), at="impact", duration=min(max_life + 2, n - impact)),
            layer("debris", debris(int(7 + v % 4), shape="px2", speed=spd(10, 28, 10, 0.55), angle=v * 45, spread=360, gravity=80, drag=1.6, life=(7, 10), spin=True, role="dark"), at="impact", duration=min(11, n - impact)),
            layer("smoke", debris(int(5 + v % 3), shape="px3", speed=spd(6, 16, 13, 0.55), angle=-90, spread=100, gravity=-14, drag=2.0, life=(8, 13), spin=False, role="smoke"), at={"cue": "impact", "offset": 1}, duration=max(4, n - impact - 1)),
        ]
    elif fam == "smoke":
        loop = True
        evs = events_for(n, loop=True, impact_ratio=0.3)
        s = spd(5, 15, 16, 0.62)
        layers = [
            layer("smoke_a", debris(int(9 + v % 5), shape="px3", speed=s, angle=-90, spread=85, gravity=-10, drag=2.0, life=(11, min(16, n - 2)), spin=False, role="smoke"), at=0, duration=n, blend="normal"),
            layer("smoke_b", debris(int(5 + v % 3), shape="px2", speed=spd(4, 11, 14, 0.55), angle=-90, spread=110, gravity=-6, drag=2.2, life=(9, min(14, n - 2)), spin=True, role="dark"), at=0, duration=n, blend="normal"),
            layer("core_glow", glow(R * 0.42, intensity=0.45, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add", opacity=[[0, 0.5], [n // 2, 0.9], [n - 1, 0.5]]),
            layer("ring", shockwave((R * 0.35, R * 0.55), (2, 1), aspect=0.85, rotation=v * 15, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
        ]
    elif fam == "spark":
        max_life = 8
        s = spd(16, 44, max_life, 0.68)
        layers = [
            layer("sparks", spark(int(10 + v * 2), s, angle=v * 28, spread=80, length=(4, 1), life=(4, max_life), gravity=35, role="spark"), at=0, duration=n, blend="add"),
            layer("core", glow(R * 0.28, intensity=0.65, role="hot"), at=0, duration=max(4, n // 2), blend="add"),
            layer("flash", flash("star", R * 0.26, intensity=0.85, role="core", duration=3), at=0, blend="add"),
            layer("ring", shockwave((R * 0.15, R * 0.55), (2, 1), aspect=1.0, role="hot"), at=0, duration=min(10, n), blend="add"),
        ]
    elif fam == "shockwave":
        layers = [
            layer("ring_outer", shockwave((R * 0.2, R * 0.86), (4, 1), aspect=(0.72 if v % 2 else 1.0), rotation=v * 18, role="edge"), at=0, duration=n - 2, blend="normal"),
            layer("ring_inner", shockwave((R * 0.1, R * 0.64), (2, 1), aspect=1.0, role="hot"), at=2, duration=max(6, n - 4), blend="add"),
            layer("glow", glow(R * 0.38, intensity=0.6, role="hot", pulse="ease_out_quad"), at=0, duration=max(6, n // 2), blend="add"),
            layer("sparks", spark(int(6 + v), spd(14, 34, 8, 0.6), angle=v * 30, spread=360, length=(3, 1), life=(4, 8), gravity=10, role="spark"), at="impact", duration=9, blend="add"),
        ]
    elif fam == "fire":
        max_life = 11
        s = spd(12, 30, max_life, 0.62)
        layers = [
            layer("flame_core", glow(R * 0.46, intensity=0.85, role="hot", pulse="ease_out_quad"), at=0, duration=n - 2, blend="add"),
            layer("flame_burst", burst(int(18 + v * 2), s, angle=-90 + v * 12, spread=75, life=(7, max_life), size=(3, 1), shape="streak", role="hot", spark_role="core", gravity=-26, drag=1.7), at=0, duration=max_life + 2, blend="add"),
            layer("flame_tips", spark(int(8 + v), spd(18, 40, 8, 0.6), angle=-90, spread=90, length=(4, 1), life=(4, 8), gravity=-18, role="spark"), at=2, duration=10, blend="add"),
            layer("ember_smoke", debris(int(4 + v % 3), shape="px3", speed=spd(5, 14, 13, 0.55), angle=-90, spread=80, gravity=-10, drag=2.2, life=(9, 13), spin=False, role="smoke"), at=3, duration=max(8, n - 4), blend="normal"),
            layer("base_ring", shockwave((R * 0.2, R * 0.66), (2, 1), aspect=0.62, role="edge"), at=0, duration=min(12, n - 1), blend="normal"),
        ]
    elif fam == "ice":
        layers = [
            layer("crystal_star", impact_star(int(6 + v % 3), R * 0.72, rotation=v * 22, taper=0.72, role="hot"), at="impact", duration=min(12, n - impact), blend="normal"),
            layer("core_flash", flash("star", R * 0.32, intensity=0.9, role="core"), at="impact", duration=3, blend="add"),
            layer("frost_ring", shockwave((R * 0.16, R * 0.78), (3, 1), aspect=0.78, rotation=v * 15, role="edge"), at="impact", duration=min(12, n - impact - 1), blend="normal"),
            layer("shards", spark(int(12 + v), spd(15, 38, 8, 0.62), angle=v * 35, spread=360, length=(4, 1), life=(5, 8), gravity=45, role="spark"), at="impact", duration=9, blend="add"),
            layer("pre_glow", glow(R * 0.34, intensity=0.5, role="hot", pulse="ease_out_quad"), at=0, duration=impact + 1, blend="add"),
        ]
    elif fam == "lightning":
        rot = v * 18
        layers = [
            layer("bolt_main", lightning((-R * 0.55, -R * 0.3), (R * 0.55, R * 0.4), disp=R * 0.36, branches=3, branch_length=R * 0.42, width=2, flicker=2), at="impact", duration=min(11, n - impact), blend="add"),
            layer("bolt_side", lightning((R * 0.3, -R * 0.62), (-R * 0.25, R * 0.5), disp=R * 0.32, branches=2, branch_length=R * 0.36, width=2, flicker=3), at={"cue": "impact", "offset": 1}, duration=min(9, max(4, n - impact - 1)), blend="add"),
            layer("flash", flash("star", R * 0.34, intensity=0.9, role="core"), at="impact", duration=3, blend="add"),
            layer("sparks", spark(int(8 + v), spd(16, 36, 7, 0.6), angle=rot, spread=360, length=(3, 1), life=(4, 7), gravity=25, role="spark"), at="impact", duration=8, blend="add"),
            layer("pre_glow", glow(R * 0.3, intensity=0.45, role="hot", pulse="ease_out_quad"), at=0, duration=impact + 1, blend="add"),
        ]
    elif fam == "poison":
        loop = True
        evs = events_for(n, loop=True, impact_ratio=0.3)
        layers = [
            layer("miasma", debris(int(12 + v % 5), shape="px3", speed=spd(5, 14, 16, 0.62), angle=-90, spread=100, gravity=-12, drag=2.1, life=(11, min(16, n - 2)), spin=False, role="smoke"), at=0, duration=n, blend="normal"),
            layer("bubbles", burst(int(8 + v), spd(6, 16, 11, 0.55), angle=-90, spread=70, life=(7, 11), size=(2, 1), shape="dot", role="hot", gravity=-16, drag=1.8), at=0, duration=n, blend="add"),
            layer("rings", shockwave((R * 0.34, R * 0.62), (2, 1), aspect=0.7, rotation=v * 30, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("glow", glow(R * 0.36, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
        ]
    elif fam == "holy":
        layers = [
            layer("halo", glow(R * 0.52, intensity=0.85, role="hot", pulse="ease_out_quad"), at=0, duration=n - 2, blend="add"),
            layer("rays", impact_star(int(8 + v % 2), R * 0.74, rotation=v * 15, taper=0.6, role="core"), at="impact", duration=min(14, n - impact), blend="add"),
            layer("ring", shockwave((R * 0.2, R * 0.8), (3, 1), aspect=1.0, role="hot"), at=0, duration=min(14, n - 1), blend="add"),
            layer("motes", spark(int(9 + v), spd(8, 20, 12, 0.6), angle=-90, spread=70, length=(3, 1), life=(8, 12), gravity=-12, role="spark"), at=2, duration=max(8, n - 3), blend="add"),
            layer("flash", flash("star", R * 0.3, intensity=0.85, role="core"), at="impact", duration=3, blend="add"),
        ]
    elif fam == "void":
        layers = [
            layer("vortex_outer", shockwave((R * 0.5, R * 0.86), (3, 1), aspect=1.0, rotation=v * 25, role="edge"), at=0, duration=n - 2, blend="normal"),
            layer("vortex_inner", shockwave((R * 0.3, R * 0.62), (2, 1), aspect=1.0, rotation=-v * 25, role="hot"), at=2, duration=max(8, n - 4), blend="add"),
            layer("pull", burst(int(14 + v), spd(8, 22, 12, 0.58), angle=v * 45, spread=360, life=(6, 12), size=(2, 1), shape="dot", role="edge", spark_role="spark", gravity=0, drag=2.2), at=0, duration=n, blend="add"),
            layer("dark_core", glow(R * 0.4, intensity=0.6, role="hot", pulse="pulse"), at=0, duration=n, blend="add"),
            layer("star", impact_star(6 + v % 3, R * 0.42, rotation=v * 30, role="core"), at="impact", duration=min(10, n - impact), blend="add"),
        ]
    elif fam == "wind":
        loop = True
        evs = events_for(n, loop=True, impact_ratio=0.35)
        layers = [
            layer("gust", spark(int(12 + v), spd(16, 36, 8, 0.62), angle=v * 12 - 10, spread=55, length=(5, 2), life=(5, 8), gravity=0, drag=1.4, role="spark"), at=0, duration=n, blend="add"),
            layer("arc", hit_arc((R * 0.4, R * 0.72), (3, 1), arc=140, rotation=v * 20, role="edge"), at=0, duration=n, blend="normal"),
            layer("wisps", debris(int(6 + v % 3), shape="px2", speed=spd(6, 14, 14, 0.55), angle=-5, spread=50, gravity=-4, drag=1.8, life=(9, min(14, n - 2)), spin=False, role="smoke"), at=0, duration=n, blend="normal"),
            layer("glow", glow(R * 0.32, intensity=0.45, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
        ]
    elif fam == "arcane":
        layers = [
            layer("orb", glow(R * 0.46, intensity=0.85, role="hot", pulse="ease_out_quad"), at=0, duration=n - 2, blend="add"),
            layer("star", impact_star(int(7 + v % 3), R * 0.68, rotation=v * 22, role="core"), at="impact", duration=min(12, n - impact), blend="add"),
            layer("orbit", hit_star(int(3 + v % 3), (R * 0.46, R * 0.62), size=2, spin=16 + v * 3, squash=0.62, phase=v * 45, role="spark"), at=0, duration=n, blend="add"),
            layer("ring", shockwave((R * 0.22, R * 0.76), (2, 1), aspect=1.0, rotation=v * 15, role="hot"), at=0, duration=min(13, n - 1), blend="add"),
            layer("flash", flash("star", R * 0.28, intensity=0.85, role="core"), at="impact", duration=3, blend="add"),
        ]
    elif fam == "impact":
        layers = [
            layer("slash", hit_arc((R * 0.28, R * 0.78), (4, 1), arc=120, rotation=v * 45, taper=0.7, role="hot"), at=0, duration=min(10, n - 1), blend="add"),
            layer("star", impact_star(int(8 + v % 2), R * 0.64, rotation=v * 22, taper=0.66, role="core"), at=0, duration=min(9, n), blend="add"),
            layer("flash", flash("star", R * 0.28, intensity=0.95, role="core"), at=0, duration=3, blend="add"),
            layer("sparks", spark(int(10 + v * 2), spd(16, 38, 8, 0.62), angle=v * 40, spread=120, length=(4, 1), life=(4, 8), gravity=45, role="spark"), at=0, duration=9, blend="add"),
            layer("ring", shockwave((R * 0.12, R * 0.56), (2, 1), aspect=0.85, role="edge"), at=0, duration=min(10, n), blend="normal"),
        ]
    elif fam == "laser":
        layers = [
            layer("beam", beam(R * 1.4, (5, 2), origin=(-R * 0.62, 0), angle=v * 14 - 6, taper=0.45, pulse="steady", flicker=2, core_role="core", glow_role="glow"), at="impact", duration=max(8, n - impact - 2), blend="add"),
            layer("muzzle", flash("star", R * 0.34, intensity=0.95, role="core"), at="impact", duration=3, blend="add"),
            layer("glow", glow(R * 0.36, intensity=0.6, role="hot", pulse="ease_out_quad"), at=0, duration=max(5, impact + 2), blend="add"),
            layer("sparks", spark(int(8 + v), spd(14, 32, 7, 0.55), angle=v * 14, spread=55, length=(3, 1), life=(4, 7), gravity=10, role="spark"), at="impact", duration=8, blend="add"),
            layer("ring", shockwave((R * 0.2, R * 0.5), (2, 1), aspect=1.0, role="edge"), at="impact", duration=min(10, n - impact), blend="normal"),
        ]
    elif fam == "projectile":
        origin_x = -R * 0.92
        pspeed = round(1.42 * q, 3)
        layers = [
            layer("trail", trail(7, (5, 1), speed=pspeed, origin=(origin_x, 0), angle=0, jitter=1.0, taper=0.65, role="hot", follow="core"), at=0, duration=n, blend="add"),
            layer("core", {"type": "bullet_core", "shape": ["orb", "arrow", "dart", "bullet", "shuriken"][v % 5], "size": int(5 + (v % 2)), "speed": pspeed, "core_role": "core", "edge_role": "mid", "glow_role": "glow"}, at=0, origin={"x": W / 2 + origin_x, "y": W / 2}, duration=n, blend="add"),
            layer("sparks", spark(int(6 + v), spd(10, 24, 7, 0.5), angle=0, spread=35, length=(3, 1), life=(4, 7), gravity=0, role="spark"), at=0, origin={"x": W / 2 + origin_x, "y": W / 2}, duration=n, blend="add"),
            layer("flash", flash("star", R * 0.26, intensity=0.85, role="core"), at="impact", origin={"x": W / 2 + origin_x + pspeed * impact, "y": W / 2}, duration=3, blend="add"),
        ]
    elif fam == "shield":
        layers = [
            layer("bubble_outer", shockwave((R * 0.74, R * 0.8), (2, 1), aspect=1.0, rotation=v * 12, role="hot"), at=0, duration=n, blend="add"),
            layer("bubble_inner", shockwave((R * 0.52, R * 0.58), (1.5, 1), aspect=1.0, rotation=-v * 12, role="edge"), at=0, duration=n, blend="add"),
            layer("glow", glow(R * 0.58, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("orbit", hit_star(int(3 + v % 2), (R * 0.56, R * 0.64), size=2, spin=8 + v * 2, squash=0.7, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "heal":
        layers = [
            layer("aura", glow(R * 0.5, intensity=0.7, role="hot", pulse="ease_out_quad"), at=0, duration=n - 2, blend="add"),
            layer("ring", shockwave((R * 0.3, R * 0.76), (2, 1), aspect=0.85, role="hot"), at=0, duration=n - 2, blend="add"),
            layer("motes", spark(int(11 + v), spd(7, 18, 12, 0.58), angle=-90, spread=80, length=(3, 1), life=(8, 12), gravity=-10, role="spark"), at=0, duration=n - 2, blend="add"),
            layer("plus_glint", impact_star(4, R * 0.5, rotation=0, taper=0.5, role="core"), at="impact", duration=min(10, n - impact), blend="add"),
            layer("flash", flash("circle", R * 0.26, intensity=0.8, role="core"), at="impact", duration=3, blend="add"),
        ]
    elif fam == "boss_telegraph":
        layers = [
            layer("warn_ring", shockwave((R * 0.66, R * 0.8), (2, 1), aspect=1.0, rotation=v * 15, role="edge", ease="linear"), at=0, duration=n, blend="normal"),
            layer("inner_pulse", shockwave((R * 0.3, R * 0.56), (2, 1), aspect=1.0, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("pulse_glow", glow(R * 0.4, intensity=0.6, role="hot", pulse="pulse"), at=0, duration=n, blend="add"),
            layer("arcs", hit_arc((R * 0.5, R * 0.66), (2, 1), arc=70, rotation=v * 40 + 90, role="hot"), at=0, duration=n, blend="add"),
        ]
    else:  # 兜底：glow
        layers = [layer("glow", glow(R * 0.5, intensity=0.6, role="hot"), at=0, duration=n, blend="add")]

    if cand.get("p2"):
        layers = apply_p2_variation(layers, cand)
    layers = apply_stage_variation(layers, cand)
    layers = layers + cover_ring_layer(W, n, "environment", v, seed=seed)
    kind = "ambient" if fam in ("smoke", "poison", "wind", "boss_telegraph", "heal", "shield") else {
        "explosion": "explosion", "spark": "hit", "shockwave": "explosion", "fire": "explosion", "ice": "explosion",
        "lightning": "lightning", "holy": "glow", "void": "ambient", "arcane": "glow", "impact": "hit",
        "laser": "laser", "projectile": "projectile",
    }.get(fam, "glow")
    hints = {
        "body": fam,
        "hitstop_ms": 40 if fam in ("explosion", "impact", "fire") else 0,
        "screen_shake_px": 3 if fam in ("explosion", "impact") else 0,
        "sfx_variant": f"v2_{fam}_{v}",
    }
    return base_spec(
        name=cand["id"],
        title=cand["title"],
        kind=kind,
        domain="vfx",
        palette=pal,
        width=W,
        height=W,
        frames=n,
        fps=fps,
        layers=layers,
        events=evs,
        seed=seed,
        loop=loop,
        element=elem,
        tags=list(cand.get("synonyms") or []),
        engine_hints=hints,
    )
