"""伴随/挂载特效族 Spec 构建（24 族：UI / 文字 / 边框 / 挂载 / 像素专属 / 屏幕 / 环境）。

元数据 target（ui/text/sprite/screen/environment）与 attach_mode（follow/pinned/event）在
taxonomy.OVERLAY_FAMILIES 中定义；本模块只负责生成帧序列。
"""
from __future__ import annotations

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
    safe_radius,
    shockwave,
    spark,
    trail,
)

ROLE_CYCLE = ("hot", "mid", "edge", "glow", "spark", "core")


def build_overlay_spec(cand: dict) -> dict:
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
    target = cand.get("target") or "ui"
    attach = cand.get("attach_mode") or "pinned"
    loop = False
    evs = events_for(n, loop=False, impact_ratio=0.25)
    impact = n // 4
    layers: list[dict] = []

    def spd(lo: float, hi: float, max_life: int, frac: float = 0.68) -> tuple[float, float]:
        hi_c = clamp_speed(hi * q, max_life, W, fps, frac)
        return (min(lo * q, hi_c * 0.75), hi_c)

    if fam in ("ui_button_hover", "ui_button_press", "ui_button_click_spark"):
        if fam == "ui_button_hover":
            loop = True
            layers = [
                layer("hover_glow", glow(R * 0.62, intensity=0.7, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
                layer("hover_ring", shockwave((R * 0.6, R * 0.7), (2, 1), aspect=0.42, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
                layer("hover_sheen", spark(int(6 + v), spd(8, 20, 9, 0.5), angle=0, spread=22, length=(4, 1), life=(5, 9), gravity=0, role="spark"), at=0, duration=n, blend="add"),
            ]
        elif fam == "ui_button_press":
            layers = [
                layer("press_flash", flash("circle", R * 0.42, intensity=0.9, role="core"), at="impact", duration=3, blend="add"),
                layer("press_ring", shockwave((R * 0.38, R * 0.78), (3, 1), aspect=0.42, role="edge"), at="impact", duration=min(11, n - impact), blend="normal"),
                layer("press_sparks", spark(int(9 + v), spd(14, 32, 7, 0.58), angle=v * 40, spread=110, length=(3, 1), life=(4, 7), gravity=30, role="spark"), at="impact", duration=8, blend="add"),
                layer("press_glow", glow(R * 0.4, intensity=0.55, role="hot"), at=0, duration=max(4, impact + 1), blend="add"),
            ]
        else:  # click spark
            layers = [
                layer("click_star", impact_star(int(6 + v % 2), R * 0.56, rotation=v * 30, taper=0.7, role="core"), at="impact", duration=min(9, n - impact), blend="add"),
                layer("click_flash", flash("star", R * 0.3, intensity=0.95, role="core"), at="impact", duration=3, blend="add"),
                layer("click_sparks", spark(int(12 + v * 2), spd(16, 38, 8, 0.6), angle=v * 35, spread=160, length=(4, 1), life=(5, 8), gravity=55, role="spark"), at="impact", duration=9, blend="add"),
                layer("click_ring", shockwave((R * 0.14, R * 0.52), (2, 1), aspect=0.6, role="hot"), at="impact", duration=min(9, n - impact), blend="add"),
            ]
    elif fam == "ui_bar_fill":
        loop = True
        layers = [
            layer("bar_beam", beam(R * 1.7, (4, 2), origin=(-R * 0.92, 0), angle=0, taper=0.35, pulse="ease_in_out_sine", flicker=1, core_role="hot", glow_role="glow"), at=0, duration=n, blend="add"),
            layer("bar_glow", glow(R * 0.5, intensity=0.45, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("bar_sparks", spark(int(6 + v % 3), spd(8, 18, 8, 0.5), angle=0, spread=18, length=(3, 1), life=(4, 8), gravity=0, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "ui_cooldown_sweep":
        layers = [
            layer("sweep_beam", beam(R * 1.35, (8, 2), origin=(-R * 0.5, -R * 0.1), angle=-55 + v * 20, taper=0.55, sweep=110, pulse="steady", flicker=2, core_role="core", glow_role="glow"), at=0, duration=n - 2, blend="add"),
            layer("sweep_ring", shockwave((R * 0.42, R * 0.66), (2, 1), aspect=0.5, role="hot"), at="impact", duration=min(10, n - impact), blend="add"),
            layer("sweep_glint", glow(R * 0.36, intensity=0.55, role="hot", pulse="pulse"), at=0, duration=n - 2, blend="add"),
        ]
    elif fam == "ui_toast":
        layers = [
            layer("toast_ring", shockwave((R * 0.4, R * 0.76), (3, 1), aspect=0.38, role="edge"), at="impact", duration=min(12, n - impact), blend="normal"),
            layer("toast_glow", glow(R * 0.46, intensity=0.6, role="hot"), at="impact", duration=max(6, n - impact - 1), blend="add"),
            layer("toast_motes", spark(int(8 + v), spd(7, 18, 11, 0.55), angle=-90, spread=55, length=(3, 1), life=(7, 11), gravity=-10, role="spark"), at="impact", duration=max(8, n - impact - 1), blend="add"),
            layer("toast_flash", flash("star", R * 0.24, intensity=0.85, role="core"), at="impact", duration=3, blend="add"),
        ]
    elif fam == "text_outline":
        loop = True
        rot = v * 15
        layers = [
            layer("outline_t", hit_arc((R * 0.56, R * 0.66), (2, 1), arc=88, rotation=rot, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("outline_r", hit_arc((R * 0.6, R * 0.7), (2, 1), arc=88, rotation=rot + 90, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("outline_b", hit_arc((R * 0.56, R * 0.66), (2, 1), arc=88, rotation=rot + 180, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("outline_l", hit_arc((R * 0.6, R * 0.7), (2, 1), arc=88, rotation=rot + 270, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("outline_glow", glow(R * 0.42, intensity=0.4, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
        ]
    elif fam == "text_outer_glow":
        loop = True
        layers = [
            layer("glow_wide", glow(R * 0.6, intensity=0.75, role="hot"), at=0, duration=n, blend="add", opacity=[[0, 0.45], [n // 2, 0.95], [n - 1, 0.45]]),
            layer("glow_core", glow(R * 0.4, intensity=0.85, role="core"), at=0, duration=n, blend="add", opacity=[[0, 0.5], [n // 3, 0.9], [2 * n // 3, 0.55], [n - 1, 0.5]]),
            layer("glow_motes", spark(int(6 + v), spd(5, 13, 10, 0.5), angle=-90, spread=120, length=(2, 1), life=(7, 10), gravity=-6, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "text_shake":
        layers = [
            layer("shake_arcs", hit_arc((R * 0.4, R * 0.62), (3, 1), arc=120, rotation=v * 35, role="hot"), at="impact", duration=min(9, n - impact), blend="add"),
            layer("shake_sparks", spark(int(9 + v), spd(14, 32, 7, 0.56), angle=v * 45, spread=150, length=(3, 1), life=(4, 7), gravity=25, role="spark"), at="impact", duration=8, blend="add"),
            layer("shake_flash", flash("star", R * 0.24, intensity=0.9, role="core"), at="impact", duration=3, blend="add"),
            layer("shake_glow", glow(R * 0.34, intensity=0.45, role="hot"), at=0, duration=max(4, impact + 1), blend="add"),
        ]
    elif fam == "text_typewriter":
        origin_x = -R * 0.72
        layers = [
            layer("type_trail", trail(6, (3, 1), speed=round(1.25 * q, 3), origin=(origin_x * 1.15, 0), angle=0, jitter=0.9, taper=0.55, role="hot"), at=0, duration=n, blend="add"),
            layer("type_cursor", glow(R * 0.16, intensity=0.9, role="core"), at=0, origin="pivot", duration=n, blend="add"),
            layer("type_sparks", spark(int(4 + v % 2), spd(6, 14, 8, 0.5), angle=0, spread=20, length=(2, 1), life=(4, 7), gravity=0, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "text_damage_pop":
        layers = [
            layer("pop_star", impact_star(int(6 + v % 2), R * 0.58, rotation=v * 25, taper=0.66, role="core"), at="impact", duration=min(10, n - impact), blend="add"),
            layer("pop_flash", flash("star", R * 0.3, intensity=0.95, role="core"), at="impact", duration=3, blend="add"),
            layer("pop_sparks", spark(int(9 + v), spd(14, 34, 8, 0.58), angle=-90 + v * 20, spread=130, length=(3, 1), life=(5, 8), gravity=60, role="spark"), at="impact", duration=9, blend="add"),
            layer("pop_ring", shockwave((R * 0.16, R * 0.52), (2, 1), aspect=0.72, role="hot"), at="impact", duration=min(9, n - impact), blend="add"),
        ]
    elif fam == "border_rarity":
        loop = True
        layers = [
            layer("rarity_ring", shockwave((R * 0.62, R * 0.72), (2, 1), aspect=0.8, rotation=v * 10, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("rarity_orbit", hit_star(int(4 + v % 2), (R * 0.62, R * 0.72), size=2, spin=12 + v * 3, squash=0.72, phase=v * 30, role="spark"), at=0, duration=n, blend="add"),
            layer("rarity_glow", glow(R * 0.46, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
        ]
    elif fam == "border_pixel":
        loop = True
        cx, cy = W / 2, W / 2
        off = R * 0.58
        layers = [
            layer("pixel_ring", shockwave((R * 0.6, R * 0.66), (2, 2), aspect=0.78, rotation=0, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("corner_tl", glow(R * 0.14, intensity=0.95, role="hot"), at=0, origin={"x": cx - off, "y": cy - off * 0.78}, duration=n, blend="add", opacity=[[0, 0.4], [n // 4, 1], [n // 2, 0.4], [3 * n // 4, 1], [n - 1, 0.4]]),
            layer("corner_br", glow(R * 0.14, intensity=0.95, role="hot"), at=0, origin={"x": cx + off, "y": cy + off * 0.78}, duration=n, blend="add", opacity=[[0, 0.4], [n // 4, 1], [n // 2, 0.4], [3 * n // 4, 1], [n - 1, 0.4]]),
            layer("corner_tr", glow(R * 0.12, intensity=0.85, role="spark"), at=0, origin={"x": cx + off, "y": cy - off * 0.78}, duration=n, blend="add", opacity=[[0, 1], [n // 2, 0.35], [n - 1, 1]]),
            layer("corner_bl", glow(R * 0.12, intensity=0.85, role="spark"), at=0, origin={"x": cx - off, "y": cy + off * 0.78}, duration=n, blend="add", opacity=[[0, 1], [n // 2, 0.35], [n - 1, 1]]),
        ]
    elif fam == "attach_aura":
        loop = True
        layers = [
            layer("aura_glow", glow(R * 0.62, intensity=0.65, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("aura_ring", shockwave((R * 0.56, R * 0.68), (2, 1), aspect=0.76, rotation=v * 15, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("aura_motes", spark(int(8 + v), spd(6, 15, 12, 0.55), angle=-90, spread=95, length=(3, 1), life=(8, 12), gravity=-10, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "attach_trail":
        layers = [
            layer("trail_body", trail(9, (4, 1), speed=round(1.12 * q, 3), origin=(-R * 0.88, 0), angle=0, jitter=1.0, taper=0.6, role="hot"), at=0, duration=n, blend="add"),
            layer("trail_sparks", spark(int(7 + v), spd(8, 20, 8, 0.5), angle=0, spread=35, length=(3, 1), life=(4, 8), gravity=0, role="spark"), at=0, origin={"x": W / 2 - R * 0.62, "y": W / 2}, duration=n, blend="add"),
            layer("trail_glow", glow(R * 0.3, intensity=0.4, role="hot", pulse="ease_out_quad"), at=0, duration=n - 2, blend="add"),
        ]
    elif fam == "attach_shield":
        loop = True
        layers = [
            layer("bubble_outer", shockwave((R * 0.7, R * 0.76), (2, 1), aspect=1.0, rotation=v * 12, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("bubble_inner", shockwave((R * 0.5, R * 0.56), (1.5, 1), aspect=1.0, rotation=-v * 12, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("bubble_glow", glow(R * 0.54, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("bubble_orbit", hit_star(int(3 + v % 2), (R * 0.52, R * 0.6), size=2, spin=8 + v * 2, squash=0.72, role="spark"), at=0, duration=n, blend="add"),
        ]
    elif fam == "attach_enchant":
        loop = True
        max_life = 10
        layers = [
            layer("enchant_glow", glow(R * 0.52, intensity=0.6, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("enchant_swirl", burst(int(12 + v * 2), spd(7, 18, max_life, 0.55), angle=v * 45, spread=360, life=(7, max_life), size=(2, 1), shape="dot", role="hot", spark_role="spark", gravity=0, drag=2.0), at=0, duration=n, blend="add"),
            layer("enchant_orbit", hit_star(int(3 + v % 2), (R * 0.44, R * 0.56), size=2, spin=15 + v * 3, squash=0.66, phase=v * 40, role="spark"), at=0, duration=n, blend="add"),
            layer("enchant_ring", shockwave((R * 0.5, R * 0.62), (2, 1), aspect=0.9, rotation=v * 20, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
        ]
    elif fam == "pixel_palette_cycle":
        loop = True
        layers = [layer("cycle_glow", glow(R * 0.4, intensity=0.4, role="hot", pulse="steady"), at=0, duration=n, blend="add")]
        for f in range(n):
            role = ROLE_CYCLE[(f + v) % len(ROLE_CYCLE)]
            layers.append(layer(f"cycle_{f}", shockwave((R * 0.44, R * 0.58), (3, 2), aspect=0.86, rotation=f * 8, role=role, ease="linear"), at=f, duration=1, blend="add"))
    elif fam == "pixel_scanline":
        loop = True
        y0, y1 = -R * 0.82, R * 0.82
        for f in range(n):
            yy = y0 + (y1 - y0) * (f / max(1, n - 1))
            layers.append(layer(f"scan_{f}", beam(R * 2.1, (1, 1), origin=(-R * 1.02, yy), angle=0, taper=0.0, pulse="steady", flicker=0, core_role="hot", glow_role="glow"), at=f, duration=1, blend="add"))
        layers.append(layer("scan_glow", glow(R * 0.5, intensity=0.25, role="hot", pulse="steady"), at=0, duration=n, blend="add"))
    elif fam == "pixel_dissolve":
        max_life = 12
        layers = [
            layer("dissolve_bits", debris(int(16 + v * 2), shape="px2", speed=spd(10, 26, max_life, 0.55), angle=v * 35, spread=360, gravity=35, drag=1.5, life=(7, max_life), spin=True, role="dark"), at="impact", duration=max_life + 2, blend="normal"),
            layer("dissolve_sparks", burst(int(10 + v), spd(8, 20, 10, 0.52), angle=v * 45, spread=360, life=(6, 10), size=(2, 1), shape="dot", role="hot", spark_role="spark", gravity=20, drag=1.8), at="impact", duration=12, blend="add"),
            layer("dissolve_flash", flash("circle", R * 0.3, intensity=0.75, role="core"), at="impact", duration=3, blend="add"),
            layer("dissolve_glow", glow(R * 0.36, intensity=0.45, role="hot"), at=0, duration=max(5, impact + 2), blend="add"),
        ]
    elif fam == "screen_hit_flash":
        layers = [
            layer("flash_white", flash("fullscreen", R, intensity=0.85, role="core"), at="impact", duration=3, blend="add"),
            layer("flash_glow", glow(R * 0.62, intensity=0.65, role="hot", pulse="ease_out_quad"), at="impact", duration=max(6, n - impact - 1), blend="add"),
            layer("flash_ring", shockwave((R * 0.3, R * 0.84), (3, 1), aspect=1.0, role="hot"), at="impact", duration=min(12, n - impact), blend="add"),
            layer("pre_glow", glow(R * 0.3, intensity=0.35, role="hot", pulse="pulse"), at=0, duration=max(3, impact + 1), blend="add"),
        ]
    elif fam == "screen_vignette":
        loop = True
        layers = [
            layer("vignette_ring", shockwave((R * 0.82, R * 0.9), (7, 5), aspect=1.0, rotation=0, role="dark", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("vignette_inner", shockwave((R * 0.45, R * 0.55), (3, 2), aspect=1.0, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("vignette_motes", spark(int(6 + v), spd(4, 12, 10, 0.5), angle=180, spread=40, length=(2, 1), life=(7, 10), gravity=0, role="hot"), at=0, duration=n, blend="add"),
        ]
    elif fam in ("env_ambient_motes", "env_light_ray"):
        loop = True
        if fam == "env_ambient_motes":
            layers = [
                layer("motes_a", debris(int(12 + v % 4), shape="px1", speed=spd(4, 12, 16, 0.56), angle=-90, spread=140, gravity=-6, drag=1.8, life=(10, min(16, n - 2)), spin=False, role="spark"), at=0, duration=n, blend="add"),
                layer("motes_b", debris(int(7 + v % 3), shape="px2", speed=spd(5, 13, 15, 0.52), angle=-90, spread=120, gravity=-8, drag=1.6, life=(9, min(15, n - 2)), spin=True, role="smoke"), at=0, duration=n, blend="normal"),
                layer("motes_glow", glow(R * 0.38, intensity=0.35, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            ]
        else:
            layers = [
                layer("light_ray", beam(R * 1.65, (7, 2), origin=(-R * 0.35, -R * 0.72), angle=62 + v * 8, taper=0.55, pulse="ease_in_out_sine", flicker=1, core_role="hot", glow_role="glow"), at=0, duration=n, blend="add"),
                layer("ray_glow", glow(R * 0.42, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
                layer("ray_motes", spark(int(5 + v % 3), spd(4, 10, 12, 0.5), angle=70, spread=35, length=(2, 1), life=(8, 12), gravity=-4, role="spark"), at=0, duration=n, blend="add"),
            ]
    elif fam == "ui_panel_open":
        # 面板开合：横向展开光束（逐帧加长）+ 四角/冲击星芒 + 上下弧光
        layers = [
            layer("open_glow", glow(R * 0.46, intensity=0.62, role="hot", pulse="ease_out_quad"), at="impact", duration=max(6, n - impact), blend="add"),
            layer("open_star", impact_star(int(6 + v % 3), R * 0.6, rotation=v * 22, taper=0.62, role="core"), at="impact", duration=min(10, n - impact), blend="add"),
            layer("open_arc_t", hit_arc((R * 0.48, R * 0.72), (2, 1), arc=96, rotation=v * 25, role="edge"), at="impact", duration=min(12, n - impact), blend="normal"),
            layer("open_arc_b", hit_arc((R * 0.48, R * 0.72), (2, 1), arc=96, rotation=v * 25 + 180, role="hot"), at="impact", duration=min(12, n - impact), blend="add"),
            layer("open_sparks", spark(int(8 + v), spd(8, 22, 9, 0.55), angle=-90, spread=120, length=(3, 1), life=(5, 9), gravity=18, role="spark"), at="impact", duration=min(10, n - impact), blend="add"),
        ]
        for f in range(n):
            t = f / max(1, n - 1)
            length = R * (0.45 + 0.85 * t)
            layers.append(
                layer(
                    f"open_scan_{f}",
                    beam(length, (3, 1), origin=(-length / 2.0, 0.0), angle=0.0, taper=0.2, pulse="steady", flicker=0, core_role="hot", glow_role="glow"),
                    at=f,
                    duration=1,
                    blend="add",
                )
            )
    elif fam == "ui_cooldown_radial":
        # 径向冷却遮罩：旋转扇形随帧推进 + 内环/辐条
        layers = [
            layer("radial_glow", glow(R * 0.4, intensity=0.5, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("radial_ring", shockwave((R * 0.56, R * 0.64), (2, 1), aspect=0.94, rotation=v * 18, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("radial_spokes", hit_star(int(5 + v % 3), (R * 0.34, R * 0.52), size=2, spin=14 + v * 2, squash=0.72, phase=v * 30, role="spark"), at=0, duration=n, blend="add"),
            layer("radial_motes", spark(int(6 + v % 3), spd(6, 14, 10, 0.5), angle=v * 40, spread=80, length=(2, 1), life=(6, 10), gravity=0, role="spark"), at=0, duration=n, blend="add"),
        ]
        for f in range(n):
            phase = f / max(1, n)
            layers.append(
                layer(
                    f"radial_sweep_{f}",
                    hit_arc((R * 0.38, R * 0.56), (6, 2), arc=66, rotation=round(v * 25 + phase * 360.0, 2), taper=0.55, role=ROLE_CYCLE[f % len(ROLE_CYCLE)], ease="linear"),
                    at=f,
                    duration=1,
                    blend="add",
                )
            )
    elif fam == "border_ornate":
        loop = True
        layers = [
            layer("ornate_outer", shockwave((R * 0.62, R * 0.72), (2, 1), aspect=0.8, rotation=v * 8, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="normal"),
            layer("ornate_inner", shockwave((R * 0.46, R * 0.54), (1.5, 1), aspect=0.8, rotation=v * 8, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("ornate_c0", hit_arc((R * 0.52, R * 0.64), (3, 1), arc=88, rotation=45 + v * 6, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("ornate_c1", hit_arc((R * 0.52, R * 0.64), (3, 1), arc=88, rotation=135 + v * 6, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("ornate_c2", hit_arc((R * 0.52, R * 0.64), (3, 1), arc=88, rotation=225 + v * 6, role="hot", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("ornate_c3", hit_arc((R * 0.52, R * 0.64), (3, 1), arc=88, rotation=315 + v * 6, role="edge", ease="ease_in_out_sine"), at=0, duration=n, blend="add"),
            layer("ornate_gems", hit_star(int(4 + v % 2), (R * 0.58, R * 0.68), size=2, spin=10 + v * 3, squash=0.74, phase=v * 45, role="spark"), at=0, duration=n, blend="add"),
            layer("ornate_core", glow(R * 0.34, intensity=0.42, role="hot", pulse="ease_in_out_sine"), at=0, duration=n, blend="add"),
        ]
    elif fam == "screen_chromatic":
        loop = True
        # 全屏色差：三层错位环 + 上下色散带 + 逐帧水平故障条
        layers = [
            layer("chroma_r", shockwave((R * 0.56, R * 0.84), (3, 1), aspect=1.0, rotation=v * 10, role="hot", ease="ease_in_out_sine"), at=0, origin={"x": W / 2 + 2.0, "y": W / 2}, duration=n, blend="add"),
            layer("chroma_g", shockwave((R * 0.54, R * 0.82), (3, 1), aspect=1.0, rotation=v * 10, role="edge", ease="ease_in_out_sine"), at=0, origin={"x": W / 2, "y": W / 2}, duration=n, blend="add"),
            layer("chroma_b", shockwave((R * 0.56, R * 0.84), (3, 1), aspect=1.0, rotation=v * 10, role="spark", ease="ease_in_out_sine"), at=0, origin={"x": W / 2 - 2.0, "y": W / 2}, duration=n, blend="add"),
            layer("chroma_band_t", beam(R * 1.92, (2, 1), origin=(-R * 0.96, -R * 0.62), angle=0.0, taper=0.0, pulse="pulse", flicker=2, core_role="hot", glow_role="glow"), at=0, duration=n, blend="add"),
            layer("chroma_band_b", beam(R * 1.92, (2, 1), origin=(-R * 0.96, R * 0.62), angle=0.0, taper=0.0, pulse="pulse", flicker=2, core_role="spark", glow_role="glow"), at=0, duration=n, blend="add"),
        ]
        for f in range(n):
            yy = (((seed + f * 7) % 11) - 5) * R * 0.14
            end_x = R * (1.7 + ((seed + f) % 3) * 0.12)
            layers.append(
                layer(
                    f"chroma_glitch_{f}",
                    beam(end_x, (1, 1), origin=(-end_x / 2.0, yy), angle=0.0, taper=0.0, pulse="steady", flicker=0, core_role=ROLE_CYCLE[f % len(ROLE_CYCLE)], glow_role="glow"),
                    at=f,
                    duration=1,
                    blend="add",
                )
            )
    elif fam == "screen_dissolve":
        max_life = 14
        layers = [
            layer("sdissolve_flash", flash("fullscreen", R, intensity=0.78, role="core"), at="impact", duration=3, blend="add"),
            layer("sdissolve_glow", glow(R * 0.56, intensity=0.5, role="hot", pulse="ease_out_quad"), at="impact", duration=max(6, n - impact - 1), blend="add"),
            layer("sdissolve_ring", shockwave((R * 0.32, R * 0.88), (3, 1), aspect=1.0, role="edge"), at="impact", duration=min(12, n - impact), blend="normal"),
            layer("sdissolve_blocks", debris(int(22 + v * 2), shape="px3", speed=spd(10, 26, max_life, 0.58), angle=v * 35, spread=360, gravity=42, drag=1.4, life=(8, min(max_life, n - impact)), spin=True, role="dark"), at="impact", duration=min(max_life + 1, n - impact), blend="normal"),
            layer("sdissolve_bits", debris(int(16 + v), shape="px2", speed=spd(12, 30, max_life, 0.56), angle=v * 50, spread=360, gravity=30, drag=1.5, life=(7, min(12, n - impact)), spin=True, role="smoke"), at="impact", duration=min(13, n - impact), blend="normal"),
            layer("sdissolve_sparks", burst(int(12 + v), spd(9, 22, 10, 0.52), angle=v * 45, spread=360, life=(6, 10), size=(2, 1), shape="dot", role="hot", spark_role="spark", gravity=22, drag=1.8), at="impact", duration=min(11, n - impact), blend="add"),
        ]
    else:
        layers = [layer("glow", glow(R * 0.5, intensity=0.6, role="hot"), at=0, duration=n, blend="add")]

    if cand.get("p2"):
        layers = apply_p2_variation(layers, cand)
    layers = apply_stage_variation(layers, cand)
    layers = layers + cover_ring_layer(W, n, target, v, seed=seed)
    kind = {
        "ui_button_hover": "ui", "ui_button_press": "ui", "ui_button_click_spark": "hit", "ui_bar_fill": "ui",
        "ui_cooldown_sweep": "ui", "ui_toast": "ui", "text_outline": "ui", "text_outer_glow": "ui",
        "text_shake": "hit", "text_typewriter": "ui", "text_damage_pop": "hit", "border_rarity": "ui",
        "border_pixel": "ui", "attach_aura": "glow", "attach_trail": "trail", "attach_shield": "glow",
        "attach_enchant": "glow", "pixel_palette_cycle": "glow", "pixel_scanline": "ambient",
        "pixel_dissolve": "ambient", "screen_hit_flash": "ui", "screen_vignette": "ui",
        "env_ambient_motes": "ambient", "env_light_ray": "glow",
        "ui_panel_open": "ui", "ui_cooldown_radial": "ui", "border_ornate": "ui",
        "screen_chromatic": "ui", "screen_dissolve": "ambient",
    }.get(fam, "glow")
    if loop:
        evs = [{"name": "impact", "frame": impact}]
    hints = {
        "body": fam,
        "target": target,
        "attach_mode": attach,
        "sfx_variant": f"v2_ovl_{fam}_{v}",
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
