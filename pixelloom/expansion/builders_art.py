"""美术族 Spec 构建（9 族：图标/道具/UI，64/96/128，6-12 帧，≤6 色）。

统一采用「stencil 像素格（放大）+ 逐帧动画层（环形脉冲 + 移动高光/装饰）」，
保证每帧唯一（重复帧率 0），轮廓留在画布安全边距内。
"""
from __future__ import annotations

import math

from ..art.stencils import load_stencils
from .builders_common import P2_STYLE_PROFILES, base_spec, layer

FAMILY_STENCILS: dict[str, list[str]] = {
    "icon_weapon": ["icon_sword", "icon_axe", "icon_hammer", "icon_bow"],
    "icon_item": ["icon_potion", "icon_coin", "icon_key", "icon_gem", "icon_scroll", "icon_bomb"],
    "icon_status": ["icon_shield", "icon_heart", "icon_fireball", "icon_skull", "icon_star", "icon_boots"],
    "prop_container": ["prop_chest", "prop_barrel", "prop_coin_pile", "prop_crystal_base"],
    "prop_tool": ["prop_torch_base", "prop_crystal_base", "prop_spikes", "prop_sign"],
}


def _scaled_grid(stencil: dict, scale: int, x: int, y: int, mirror: str = "none") -> dict:
    rows = []
    for row in stencil["grid"]:
        r = "".join(ch * scale for ch in row)
        for _ in range(scale):
            rows.append(r)
    if mirror in ("x", "xy"):
        rows = [r[::-1] for r in rows]
    if mirror in ("y", "xy"):
        rows = list(reversed(rows))
    return {"type": "pixel_grid", "rows": rows, "x": int(x), "y": int(y), "mirror": "none"}


def _ring(cx: int, cy: int, rx: float, ry: float, role: str = "hot", stroke: int = 1) -> dict:
    return {"type": "ellipse", "cx": round(cx, 2), "cy": round(cy, 2), "rx": round(max(1.0, rx), 2), "ry": round(max(1.0, ry), 2), "role": role, "stroke": max(1, stroke), "fill": False}


def build_art_spec(cand: dict) -> dict:
    fam = cand["family"]
    W = int(cand["width"])
    n = int(cand["frames"])
    fps = float(cand.get("fps", 12))
    pal = cand["palette"]
    elem = cand["element"]
    seed = int(cand["seed"])
    v = int(cand.get("variant", 0))
    c = W // 2
    margin = max(5, W // 16)
    layers: list[dict] = []
    art_meta: dict = {"quality": "final", "usage": "icon"}
    anchors = {"origin": {"x": c, "y": c}}
    event_frame = max(1, n // 3)

    if fam in FAMILY_STENCILS:
        sids = FAMILY_STENCILS[fam]
        sid = sids[v % len(sids)]
        st = load_stencils().get(sid) or load_stencils()["icon_star"]
        sw, sh = st["size"]["w"], st["size"]["h"]
        max_scale = max(1, min((W - 2 * margin) // max(sw, sh), 5))
        # 图标用更大比例；道具略小以留出光环空间
        if fam == "prop_container":
            scale = max(2, max_scale - 1)
        else:
            scale = max(2, max_scale)
        gw, gh = sw * scale, sh * scale
        gx = c - gw // 2
        gy = c - gh // 2
        ring_pad = max(4, W // 12)
        # 持久底图 + 逐帧环形脉冲 / 移动高光（2n+1 层，≤ schema 上限 32）
        layers.append(layer("base", _scaled_grid(st, scale, gx, gy, "x" if (v % 4 == 3) else "none"), at=0, duration=n))
        for f in range(n):
            phase = f / max(1, n - 1)
            max_rx = c - margin - 1
            base_rx = min(gw * 0.54, max_rx - 3)
            rx = base_rx + 3 * math.sin(math.pi * phase)
            ry = min(base_rx, c - margin - 1) + 3 * math.sin(math.pi * phase)
            layers.append(layer(f"ring_{f}", _ring(c, c, rx, ry, "hot" if f % 2 else "glow", 1), at=f, duration=1))
            # 移动星光：从左上到右下扫过图标（位置随 f 严格变化，保证每帧唯一）
            t = phase
            sx = int(round(c + (t - 0.5) * (gw * 0.7)))
            sy = int(round(c - gh * 0.42 + t * gh * 0.84))
            layers.append(layer(f"glint_{f}", {"type": "ornament", "ref": "orn_spark", "x": max(margin, min(W - 8 - margin, sx)), "y": max(margin, min(W - 8 - margin, sy))}, at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "base": {"x": c, "y": c + gh // 2}}
        art_meta = {"quality": "final", "usage": "prop" if fam.startswith("prop_") else "icon"}
        kind = "art.prop" if fam.startswith("prop_") else "art.icon"
    elif fam == "ui_panel":
        m = max(6, W // 8)
        bw, bh = W - 2 * m, W - 2 * m
        layers.append(layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True, "shade": False}, at=0, duration=n))
        layers.append(layer("panel_inner", {"type": "rect", "x": m + 4, "y": m + 4, "w": bw - 8, "h": bh - 8, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": False}, at=0, duration=n))
        layers.append(layer("panel_corners", {"type": "ornament", "ref": "ui_corner", "x": m, "y": m, "w": bw, "h": bh, "corners": True, "role": "hot"}, at=0, duration=n))
        for f in range(n):
            t = f / max(1, n - 1)
            lx = int(round(m + 4 + t * (bw - 16)))
            ly = int(round(m + 4 + t * (bh - 16)))
            layers.append(layer(f"sheen_{f}", {"type": "line", "x1": lx, "y1": m + 6, "x2": max(m + 6, lx - 8), "y2": max(m + 6, ly), "width": 1, "role": "hot"}, at=f, duration=1))
            layers.append(layer(f"pulse_{f}", _ring(c, c, bw * 0.34 + 2 * math.sin(math.pi * t), bh * 0.34 + 2 * math.sin(math.pi * t), "glow", 1), at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "panel": {"x": m, "y": m}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": min(12, m), "top": min(12, m), "right": min(12, m), "bottom": min(12, m)}, "content_margin": 4}
        kind = "art.ui_panel"
    elif fam == "ui_button":
        bw, bh = W - 2 * margin, max(20, W // 3)
        bx, by = margin, c - bh // 2
        layers.append(layer("btn_bg", {"type": "rect", "x": bx, "y": by, "w": bw, "h": bh, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True, "shade": False}, at=0, duration=n))
        layers.append(layer("btn_gloss", {"type": "line", "x1": bx + 4, "y1": by + 3, "x2": bx + bw - 4, "y2": by + 3, "width": 1, "role": "hot"}, at=0, duration=n))
        tc = "GO" if v % 2 == 0 else "OK"
        layers.append(layer("btn_text", {"type": "text_glyph", "text": tc, "x": c - 8, "y": c - 6, "role": "core", "scale": 2, "spacing": 1}, at=0, duration=n))
        for f in range(n):
            t = f / max(1, n - 1)
            gx = int(round(bx + 4 + t * (bw - 12)))
            layers.append(layer(f"btn_glint_{f}", {"type": "line", "x1": gx, "y1": by + 2, "x2": gx + 3, "y2": by + bh - 3, "width": 1, "role": "spark"}, at=f, duration=1))
            layers.append(layer(f"btn_ring_{f}", _ring(c, c, bw * 0.45 + t * 2.5, bh * 0.5 + t * 1.5, "hot", 1), at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "button": {"x": bx, "y": by}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": 6, "top": 6, "right": 6, "bottom": 6}, "content_margin": 4}
        kind = "art.ui_button"
    elif fam == "ui_bar":
        bw, bh = W - 2 * margin, max(12, W // 5)
        bx, by = margin, c - bh // 2
        layers.append(layer("bar_bg", {"type": "rect", "x": bx, "y": by, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True, "shade": False}, at=0, duration=n))
        layers.append(layer("bar_gloss", {"type": "line", "x1": bx + 4, "y1": by + 3, "x2": bx + bw - 4, "y2": by + 3, "width": 1, "role": "core"}, at=0, duration=n))
        inner_w = bw - 8
        for f in range(n):
            t = f / max(1, n - 1)
            fill_w = max(4, int(round(inner_w * (0.3 + 0.65 * t))))
            layers.append(layer(f"bar_fill_{f}", {"type": "rect", "x": bx + 4, "y": by + 4, "w": fill_w, "h": max(2, bh - 8), "role": "hot", "stroke": 0, "fill": True, "shade": False}, at=f, duration=1))
            layers.append(layer(f"bar_spark_{f}", {"type": "ornament", "ref": "orn_spark", "x": min(W - 10 - margin, bx + 4 + fill_w - 4), "y": by - 4}, at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "bar": {"x": bx, "y": by}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": 6, "top": 4, "right": 6, "bottom": 4}, "content_margin": 2}
        kind = "art.ui_bar"
    elif fam == "ui_cursor":
        st = load_stencils().get("ui_cursor") or load_stencils()["icon_arrow"]
        sw, sh = st["size"]["w"], st["size"]["h"]
        scale = max(2, min((W - 2 * margin) // max(sw, sh), 5))
        gw, gh = sw * scale, sh * scale
        gx = c - gw // 2 - 2
        gy = c - gh // 2 - 2
        layers.append(layer("cursor_base", _scaled_grid(st, scale, gx, gy), at=0, duration=n))
        for f in range(n):
            t = f / max(1, n - 1)
            max_r = c - margin - 1
            base_r = min(gw * 0.52, max_r - 3)
            layers.append(layer(f"cursor_ring_{f}", _ring(c, c, base_r + t * 3, base_r + t * 3, "hot", 1), at=f, duration=1))
            layers.append(layer(f"cursor_glint_{f}", {"type": "ornament", "ref": "orn_spark", "x": max(margin, min(W - 10 - margin, int(c + (t - 0.5) * gw))), "y": max(margin, min(W - 10 - margin, int(c - gh * 0.5 + t * gh)))}, at=f, duration=1))
        anchors = {"origin": {"x": gx, "y": gy}, "hotspot": {"x": gx, "y": gy}}
        art_meta = {"quality": "final", "usage": "cursor", "hotspot": {"x": gx, "y": gy}}
        kind = "art.ui_cursor"
    else:
        layers.append(layer("base", {"type": "ellipse", "cx": c, "cy": c, "rx": W * 0.25, "ry": W * 0.25, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n))
        kind = "art.icon"
        art_meta = {"quality": "final", "usage": "icon"}

    tags = list(cand.get("synonyms") or [])
    hints = {"body": fam, "genre": cand.get("genres", []), "sfx_variant": f"v2_art_{fam}_{v}"}
    return base_spec(
        name=cand["id"],
        title=cand["title"],
        kind=kind,
        domain="art",
        palette=pal,
        width=W,
        height=W,
        frames=n,
        fps=fps,
        layers=layers,
        events=[{"name": "impact", "frame": event_frame}],
        seed=seed,
        loop=True,
        element=elem,
        tags=tags,
        engine_hints=hints,
        anchors=anchors,
    ) | {"art": art_meta, "post": {"outline": "outer1", "shade": False}}


# ---------------------------------------------------------------- P2 美术变体（更大候选池：底衬/布局/文字/刻度差异）
BACKDROP_IDS = ("none", "disc", "diamond", "shield", "rings", "panel", "hex", "diagonal", "frame", "banner")
UI_LAYOUTS = ("framed", "split", "tabs", "banner", "grid", "ornate")
BUTTON_LABELS = ("GO", "OK", "PLAY", "START", "BUY", "NEXT", "BACK", "EXIT", "YES", "NO", "SKIP", "SAVE", "LOAD", "RETRY")
P2_CURSOR_STENCILS = ("ui_cursor", "icon_arrow", "orn_diamond", "icon_star", "icon_heart", "ui_star")

# ---------------------------------------------------------------- P3/P4 扩展美术设计空间（不改动上面 P1/P2 使用的列表/顺序）
STAGE_FAMILY_STENCILS: dict[str, list[str]] = {
    **FAMILY_STENCILS,
    "icon_weapon": [*FAMILY_STENCILS["icon_weapon"], "icon_staff", "icon_arrow"],
    "icon_item": [*FAMILY_STENCILS["icon_item"], "icon_book", "icon_compass", "icon_map", "icon_ring", "icon_lantern"],
    "icon_status": [*FAMILY_STENCILS["icon_status"], "icon_quake", "icon_hourglass", "icon_leaf", "icon_feather"],
    "prop_container": [*FAMILY_STENCILS["prop_container"], "prop_shelf"],
    "prop_tool": [*FAMILY_STENCILS["prop_tool"], "prop_rock", "prop_door", "prop_flame_a", "prop_flame_b"],
}
STAGE_BACKDROPS = BACKDROP_IDS + ("cross", "star", "stripes", "arch", "chevron", "plate")
STAGE_UI_LAYOUTS = UI_LAYOUTS + ("sidebar", "dialog", "hud", "inventory", "ticker")
STAGE_BUTTON_LABELS = BUTTON_LABELS + ("QUIT", "MENU", "APPLY", "DONE", "PREV", "INFO", "SHOP", "USE", "ON", "OFF", "MAX", "AUTO")
STAGE_CURSOR_STENCILS = P2_CURSOR_STENCILS + ("icon_compass", "icon_key", "orn_rune_a", "orn_rune_b", "ui_bolt", "ui_heart", "ui_gem_small")
_STAGE_DECOR_REFS = ("orn_diamond", "orn_rivet", "orn_rune_a", "orn_rune_b", "ui_corner", "orn_spark2")


def _p2_backdrop_layers(W: int, margin: int, backdrop: str, *, frames: int) -> list[dict]:
    c = W / 2.0
    m = margin
    out: list[dict] = []
    if backdrop == "disc":
        out.append(layer("bd_disc", {"type": "ellipse", "cx": c, "cy": c, "rx": round(W * 0.37, 2), "ry": round(W * 0.37, 2), "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "diamond":
        pts = [[c, m + 1], [W - m - 3, c], [c, W - m - 1], [m + 3, c]]
        out.append(layer("bd_diamond", {"type": "polygon", "points": pts, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "shield":
        pts = [[c, m + 1], [W - m - 6, m + 7], [W - m - 8, W - m - 15], [c, W - m - 2], [m + 8, W - m - 15], [m + 6, m + 7]]
        out.append(layer("bd_shield", {"type": "polygon", "points": pts, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "rings":
        out.append(layer("bd_ring_outer", _ring(c, c, W * 0.36, W * 0.36, "edge", 2), at=0, duration=frames))
        out.append(layer("bd_ring_inner", _ring(c, c, W * 0.27, W * 0.27, "mid", 1), at=0, duration=frames))
    elif backdrop == "panel":
        out.append(layer("bd_panel", {"type": "rect", "x": m, "y": m, "w": W - 2 * m, "h": W - 2 * m, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_panel_fig", {"type": "ornament", "ref": "ui_corner", "x": m, "y": m, "w": W - 2 * m, "h": W - 2 * m, "corners": True, "role": "mid"}, at=0, duration=frames))
    elif backdrop == "hex":
        import math as _math

        pts = [[round(c + _math.cos(_math.radians(a)) * W * 0.36, 1), round(c + _math.sin(_math.radians(a)) * W * 0.36, 1)] for a in (0, 60, 120, 180, 240, 300)]
        out.append(layer("bd_hex", {"type": "polygon", "points": pts, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "diagonal":
        out.append(layer("bd_diag_a", {"type": "line", "x1": m + 2, "y1": W - m - 2, "x2": W - m - 2, "y2": m + 2, "width": 3, "role": "mid"}, at=0, duration=frames))
        out.append(layer("bd_diag_b", {"type": "line", "x1": m + 6, "y1": W - m - 2, "x2": W - m - 2, "y2": m + 6, "width": 1, "role": "edge"}, at=0, duration=frames))
    elif backdrop == "frame":
        out.append(layer("bd_frame", {"type": "rect", "x": m, "y": m, "w": W - 2 * m, "h": W - 2 * m, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_frame_corner", {"type": "ornament", "ref": "orn_diamond", "x": m, "y": m, "w": W - 2 * m, "h": W - 2 * m, "corners": True, "role": "hot"}, at=0, duration=frames))
    elif backdrop == "banner":
        out.append(layer("bd_banner", {"type": "rect", "x": m, "y": m + 2, "w": W - 2 * m, "h": max(8, W // 5), "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_banner_tail", {"type": "rect", "x": m + 4, "y": W - m - max(6, W // 7), "w": W - 2 * m - 8, "h": max(5, W // 8), "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    # ---- P3/P4 新增底衬（全部限制在安全边距内，不触边）
    elif backdrop == "cross":
        vert_w = max(4, W // 11)
        hor_h = max(4, W // 11)
        out.append(layer("bd_cross_v", {"type": "rect", "x": int(c - vert_w / 2), "y": m, "w": vert_w, "h": W - 2 * m, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_cross_h", {"type": "rect", "x": m, "y": int(c - hor_h / 2), "w": W - 2 * m, "h": hor_h, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_cross_gem", {"type": "ornament", "ref": "orn_diamond", "x": int(c - 4), "y": int(c - 4)}, at=0, duration=frames))
    elif backdrop == "star":
        import math as _math

        pts = []
        for i in range(16):
            ang = _math.radians(i * 22.5 - 90)
            rad = W * (0.36 if i % 2 == 0 else 0.16)
            pts.append([round(c + _math.cos(ang) * rad, 1), round(c + _math.sin(ang) * rad, 1)])
        out.append(layer("bd_star", {"type": "polygon", "points": pts, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "stripes":
        span = W - 2 * m - 6
        for i, off in enumerate((0, max(3, span // 4), max(6, span // 2))):
            out.append(layer(f"bd_stripe_{i}", {"type": "line", "x1": m + 2 + off, "y1": W - m - 4, "x2": min(W - m - 2, m + 2 + off + span // 2), "y2": max(m + 2, W - m - 4 - span // 2), "width": 2 if i == 1 else 1, "role": "mid" if i % 2 else "edge"}, at=0, duration=frames))
    elif backdrop == "arch":
        aw = max(4, W // 12)
        top_h = max(6, W // 7)
        out.append(layer("bd_arch_l", {"type": "rect", "x": m + 5, "y": m + top_h - 2, "w": aw, "h": W - 2 * m - top_h + 2, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_arch_r", {"type": "rect", "x": W - m - 5 - aw, "y": m + top_h - 2, "w": aw, "h": W - 2 * m - top_h + 2, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_arch_top", {"type": "rect", "x": m + 5, "y": m + 1, "w": W - 2 * m - 10, "h": top_h, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
    elif backdrop == "chevron":
        dy = max(4, W // 12)
        pts = [[m + 4, m + dy], [c, c - dy], [W - m - 4, m + dy], [W - m - 4, m + 2 * dy + 2], [c, c + 2], [m + 4, m + 2 * dy + 2]]
        out.append(layer("bd_chevron", {"type": "polygon", "points": pts, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        pts2 = [[m + 8, W - m - 2 * dy], [c, c + dy], [W - m - 8, W - m - 2 * dy], [W - m - 8, W - m - dy], [c, c + 2 * dy], [m + 8, W - m - dy]]
        out.append(layer("bd_chevron2", {"type": "polygon", "points": pts2, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": False}, at=0, duration=frames))
    elif backdrop == "plate":
        out.append(layer("bd_plate", {"type": "rect", "x": m, "y": m + 3, "w": W - 2 * m, "h": W - 2 * m - 6, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=frames))
        out.append(layer("bd_plate_in", {"type": "rect", "x": m + 4, "y": m + 7, "w": W - 2 * m - 8, "h": W - 2 * m - 14, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": False}, at=0, duration=frames))
        out.append(layer("bd_plate_line", {"type": "line", "x1": m + 8, "y1": W - m - 8, "x2": W - m - 8, "y2": m + 8, "width": 1, "role": "edge"}, at=0, duration=frames))
    return out


def build_art_spec_p2(cand: dict) -> dict:
    """P2 美术候选：在 stencil/UI 基础设计上叠加底衬、布局、文字与 seed 化动画，扩大唯一设计空间。"""
    fam = cand["family"]
    W = int(cand["width"])
    n = int(cand["frames"])
    fps = float(cand.get("fps", 12))
    pal = cand["palette"]
    elem = cand["element"]
    seed = int(cand["seed"])
    v = int(cand.get("variant", 0))
    c = W // 2
    margin = max(5, W // 15)
    layers: list[dict] = []
    art_meta: dict = {"quality": "final", "usage": "icon"}
    anchors = {"origin": {"x": c, "y": c}}
    event_frame = max(1, n // 3)
    max_r = c - margin - 1
    stage = str(cand.get("stage") or "")
    style = str(cand.get("style") or "")
    is_stage = stage in ("p3", "p4")
    is_p4 = stage == "p4"
    prof = P2_STYLE_PROFILES.get(style, P2_STYLE_PROFILES["crisp_classic"])

    def ring_layers(cx: int, cy: int, base_r: float, height_scale: float = 1.0) -> list[dict]:
        out = []
        for f in range(n):
            phase = f / max(1, n - 1)
            wob = math.sin(math.pi * phase + (seed % 360) * math.pi / 180.0)
            rx = min(max_r, max(4.0, base_r + 2.6 * math.sin(math.pi * phase)))
            ry = min(max_r, max(4.0, (base_r + 2.6 * wob) * height_scale))
            role = "hot" if (f + v) % 3 else "glow"
            out.append(layer(f"ring_{f}", _ring(cx, cy, rx, ry, role, 1), at=f, duration=1))
        return out

    def glint_layers(gw: int, gh: int, base_r: float) -> list[dict]:
        out = []
        ang0 = ((seed % 360) * math.pi) / 180.0
        for f in range(n):
            phase = f / max(1, n - 1)
            ang = ang0 + phase * math.pi * 1.6 * (1 if (v % 2 == 0) else -1)
            rad = max(4.0, min(max_r - 4.0, base_r * (0.55 + 0.25 * phase)))
            sx = int(round(c + math.cos(ang) * rad))
            sy = int(round(c + math.sin(ang) * rad * (0.75 + 0.2 * (gh / max(1, gw)))))
            sx = max(margin, min(W - 8 - margin, sx))
            sy = max(margin, min(W - 8 - margin, sy))
            out.append(layer(f"glint_{f}", {"type": "ornament", "ref": "orn_spark" if f % 2 == 0 else "orn_spark2", "x": sx, "y": sy}, at=f, duration=1))
        return out

    if fam in FAMILY_STENCILS:
        sids = FAMILY_STENCILS[fam]
        sid = cand.get("stencil") or sids[v % len(sids)]
        st = load_stencils().get(sid) or load_stencils()["icon_star"]
        sw, sh = st["size"]["w"], st["size"]["h"]
        backdrop = cand.get("backdrop") or BACKDROP_IDS[(v // len(sids)) % len(BACKDROP_IDS)]
        mirror = cand.get("mirror") or ("none", "x", "xy")[((v // len(sids)) + v) % 3]
        if backdrop != "none" and fam != "prop_container":
            avail = W - 2 * margin - 8
        else:
            avail = W - 2 * margin
        scale = max(2, min(avail // max(sw, sh), 5))
        if W >= 96:
            scale = max(2, min(avail // max(sw, sh), 6))
        if is_stage and (((seed >> 4) % 4 == 0) or style in ("minimal_flat", "pastel_fable")) and scale > 2:
            scale -= 1
        gw, gh = sw * scale, sh * scale
        gx = c - gw // 2
        gy = c - gh // 2
        layers = _p2_backdrop_layers(W, margin, backdrop, frames=n)
        layers.append(layer("base", _scaled_grid(st, scale, gx, gy, mirror), at=0, duration=n))
        if backdrop in ("none", "disc", "diamond") and n <= 10:
            decor_ref = _STAGE_DECOR_REFS[(seed >> 11) % len(_STAGE_DECOR_REFS)] if is_stage else "orn_diamond"
            layers.append(layer("decor", {"type": "ornament", "ref": decor_ref, "x": margin + 2, "y": margin + 2, "w": W - 2 * margin - 4, "h": W - 2 * margin - 4, "corners": True, "role": "edge"}, at=0, duration=n))
        base_r = min(max(4.0, min(gw, gh) * 0.56), float(max_r - 3))
        hscale = 1.0
        if is_stage:
            hscale = min(1.0, max(0.72, (0.86 + ((seed >> 7) % 15) / 100.0) * float(prof.get("aspect", 1.0))))
        layers += ring_layers(c, c, base_r, height_scale=hscale)
        layers += glint_layers(gw, gh, base_r)
        anchors = {"origin": {"x": c, "y": c}, "base": {"x": c, "y": c + gh // 2}}
        art_meta = {"quality": "final", "usage": "prop" if fam.startswith("prop_") else "icon"}
        kind = "art.prop" if fam.startswith("prop_") else "art.icon"
    elif fam == "ui_panel":
        layout = cand.get("ui_layout") or UI_LAYOUTS[(v + v // len(UI_LAYOUTS)) % len(UI_LAYOUTS)]
        if is_stage:
            m = margin + ((seed >> 5) % 3) + (0 if W >= 96 else 1)
        else:
            m = margin + (v % 2) + (0 if W >= 96 else 1)
        bw, bh = W - 2 * m, W - 2 * m
        if layout == "framed":
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_inner", {"type": "rect", "x": m + 4, "y": m + 4, "w": bw - 8, "h": bh - 8, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": False}, at=0, duration=n),
                layer("panel_corners", {"type": "ornament", "ref": "ui_corner", "x": m, "y": m, "w": bw, "h": bh, "corners": True, "role": "hot"}, at=0, duration=n),
            ]
        elif layout == "split":
            split_w = max(10, int(bw * (0.34 + (v % 3) * 0.04)))
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_side", {"type": "rect", "x": m + 2, "y": m + 2, "w": split_w, "h": bh - 4, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_line", {"type": "line", "x1": m + 2 + split_w, "y1": m + 2, "x2": m + 2 + split_w, "y2": m + bh - 3, "width": 1, "role": "hot"}, at=0, duration=n),
                layer("panel_slot", {"type": "rect", "x": m + split_w + 7, "y": m + 8, "w": max(4, bw - split_w - 14), "h": max(4, bh // 3), "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
            ]
        elif layout == "tabs":
            tab_h = max(6, bh // 6)
            tw = (bw - 8) // 3
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_body", {"type": "rect", "x": m + 3, "y": m + tab_h + 2, "w": bw - 6, "h": bh - tab_h - 5, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("tab_0", {"type": "rect", "x": m + 3, "y": m + 2, "w": tw, "h": tab_h, "role": "hot", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("tab_1", {"type": "rect", "x": m + 5 + tw, "y": m + 2, "w": tw, "h": tab_h, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("tab_2", {"type": "rect", "x": m + 7 + tw * 2, "y": m + 2, "w": max(4, tw - 4), "h": tab_h, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
            ]
        elif layout == "banner":
            hdr = max(10, bh // 4)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_head", {"type": "rect", "x": m + 2, "y": m + 2, "w": bw - 4, "h": hdr, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_headline", {"type": "line", "x1": m + 5, "y1": m + 2 + hdr // 2, "x2": m + bw - 6, "y2": m + 2 + hdr // 2, "width": 1, "role": "hot"}, at=0, duration=n),
                layer("panel_bodyline", {"type": "line", "x1": m + 6, "y1": m + hdr + 10, "x2": m + bw - 10, "y2": m + hdr + 10, "width": 1, "role": "edge"}, at=0, duration=n),
            ]
        elif layout == "grid":
            half_w, half_h = (bw - 10) // 2, (bh - 10) // 2
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("cell_a", {"type": "rect", "x": m + 4, "y": m + 4, "w": half_w, "h": half_h, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("cell_b", {"type": "rect", "x": m + 8 + half_w, "y": m + 4, "w": half_w - 2, "h": half_h, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("cell_c", {"type": "rect", "x": m + 4, "y": m + 8 + half_h, "w": half_w, "h": half_h - 2, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("cell_d", {"type": "rect", "x": m + 8 + half_w, "y": m + 8 + half_h, "w": half_w - 2, "h": half_h - 2, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
            ]
        elif layout == "sidebar":
            side_w = max(12, int(bw * (0.28 + (v % 3) * 0.04)))
            row_h = max(4, (bh - 22) // 3)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_side", {"type": "rect", "x": m + 2, "y": m + 2, "w": side_w, "h": bh - 4, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_div", {"type": "line", "x1": m + 3 + side_w, "y1": m + 3, "x2": m + 3 + side_w, "y2": m + bh - 4, "width": 1, "role": "hot"}, at=0, duration=n),
                layer("panel_row0", {"type": "rect", "x": m + side_w + 8, "y": m + 8, "w": max(6, bw - side_w - 16), "h": row_h, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("panel_row1", {"type": "rect", "x": m + side_w + 8, "y": m + 13 + row_h, "w": max(6, bw - side_w - 16), "h": row_h, "role": "edge", "stroke": 1, "stroke_role": "edge", "fill": False}, at=0, duration=n),
            ]
        elif layout == "dialog":
            hdr = max(9, bh // 5)
            bw_btn = max(10, (bw - 16) // 2)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_head", {"type": "rect", "x": m + 2, "y": m + 2, "w": bw - 4, "h": hdr, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("dialog_l1", {"type": "line", "x1": m + 7, "y1": m + hdr + 8, "x2": m + bw - 8, "y2": m + hdr + 8, "width": 1, "role": "edge"}, at=0, duration=n),
                layer("dialog_ok", {"type": "rect", "x": m + 5, "y": m + bh - 15, "w": bw_btn, "h": 8, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("dialog_no", {"type": "rect", "x": m + 11 + bw_btn, "y": m + bh - 15, "w": max(6, bw_btn - 1), "h": 8, "role": "edge", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
            ]
        elif layout == "hud":
            mm = max(10, bw // 3)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("hud_map", {"type": "rect", "x": m + 4, "y": m + 4, "w": mm, "h": mm, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("hud_cross", {"type": "line", "x1": m + 4 + mm // 2, "y1": m + 5, "x2": m + 4 + mm // 2, "y2": m + 3 + mm, "width": 1, "role": "hot"}, at=0, duration=n),
                layer("hud_slot0", {"type": "rect", "x": W - m - 22, "y": W - m - 9, "w": 6, "h": 5, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("hud_slot1", {"type": "rect", "x": W - m - 15, "y": W - m - 9, "w": 6, "h": 5, "role": "edge", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("hud_slot2", {"type": "rect", "x": W - m - 8, "y": W - m - 9, "w": 5, "h": 5, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
            ]
        elif layout == "inventory":
            gx0, gy0 = m + 4, m + 4
            cw = max(6, (bw - 12) // 3)
            ch = max(6, (bh - 12) // 2)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("inv_c0", {"type": "rect", "x": gx0, "y": gy0, "w": cw, "h": ch, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("inv_c1", {"type": "rect", "x": gx0 + cw + 2, "y": gy0, "w": cw, "h": ch, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("inv_c2", {"type": "rect", "x": gx0 + 2 * (cw + 2), "y": gy0, "w": cw, "h": ch, "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("inv_c3", {"type": "rect", "x": gx0, "y": gy0 + ch + 2, "w": cw, "h": ch, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("inv_c4", {"type": "rect", "x": gx0 + cw + 2, "y": gy0 + ch + 2, "w": cw, "h": ch, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
            ]
        elif layout == "ticker":
            strip_h = max(7, bh // 5)
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("ticker_top", {"type": "rect", "x": m + 2, "y": m + 2, "w": bw - 4, "h": strip_h, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}, at=0, duration=n),
                layer("ticker_l1", {"type": "line", "x1": m + 6, "y1": m + strip_h + 9, "x2": m + bw - 12, "y2": m + strip_h + 9, "width": 1, "role": "edge"}, at=0, duration=n),
                layer("ticker_l2", {"type": "line", "x1": m + 6, "y1": m + strip_h + 15, "x2": m + bw - 20, "y2": m + strip_h + 15, "width": 1, "role": "edge"}, at=0, duration=n),
                layer("ticker_bar", {"type": "rect", "x": m + 6, "y": m + bh - 11, "w": max(6, bw // 2), "h": 4, "role": "hot", "stroke": 0, "fill": True}, at=0, duration=n),
            ]
        else:  # ornate
            layers = [
                layer("panel_bg", {"type": "rect", "x": m, "y": m, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
                layer("panel_trim", {"type": "rect", "x": m + 4, "y": m + 4, "w": bw - 8, "h": bh - 8, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": False}, at=0, duration=n),
                layer("panel_orn", {"type": "ornament", "ref": "orn_diamond", "x": m, "y": m, "w": bw, "h": bh, "corners": True, "role": "hot"}, at=0, duration=n),
                layer("panel_medal", _ring(c, c, bw * 0.2, bh * 0.2, "hot", 2), at=0, duration=n),
            ]
        base_r = min(max(4.0, min(bw, bh) * 0.42), float(max_r - 3))
        layers += ring_layers(c, c, base_r)
        layers += glint_layers(bw, bh, base_r)
        anchors = {"origin": {"x": c, "y": c}, "panel": {"x": m, "y": m}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": min(12, m), "top": min(12, m), "right": min(12, m), "bottom": min(12, m)}, "content_margin": 4}
        kind = "art.ui_panel"
    elif fam == "ui_button":
        label = cand.get("label") or BUTTON_LABELS[v % len(BUTTON_LABELS)]
        m = margin + (v % 2) * 2
        bh = max(16, int(W * (0.26 + ((v // 2) % 3) * 0.05)))
        vsel = v % 3
        glint_flip = 0
        if is_p4:
            m = margin + ((seed >> 6) % 3)
            bh = max(16, int(W * (0.22 + (((v // 2) + ((seed >> 8) % 4)) % 4) * 0.045)))
            vsel = (v + (seed >> 4)) % 3
            glint_flip = (seed >> 7) % 2
        bw = W - 2 * m
        bx, by = m, c - bh // 2
        layers = [
            layer("btn_shadow", {"type": "rect", "x": bx + 2, "y": by + 3, "w": bw, "h": bh, "role": "dark", "stroke": 0, "fill": True}, at=0, duration=n),
            layer("btn_bg", {"type": "rect", "x": bx, "y": by, "w": bw, "h": bh, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
            layer("btn_gloss", {"type": "line", "x1": bx + 4, "y1": by + 3, "x2": bx + bw - 4, "y2": by + 3, "width": 1, "role": "hot"}, at=0, duration=n),
            layer("btn_text", {"type": "text_glyph", "text": label, "x": c - (len(label) * 4) + 1, "y": c - 7, "role": "core", "scale": 2, "spacing": 1}, at=0, duration=n),
        ]
        if vsel == 1:
            layers.append(layer("btn_stud_l", {"type": "rect", "x": bx + 4, "y": c - 3, "w": 3, "h": 6, "role": "hot", "stroke": 0, "fill": True}, at=0, duration=n))
            layers.append(layer("btn_stud_r", {"type": "rect", "x": bx + bw - 7, "y": c - 3, "w": 3, "h": 6, "role": "hot", "stroke": 0, "fill": True}, at=0, duration=n))
        elif vsel == 2:
            layers.append(layer("btn_inner", {"type": "rect", "x": bx + 4, "y": by + 4, "w": bw - 8, "h": bh - 8, "role": "edge", "stroke": 1, "stroke_role": "hot", "fill": False}, at=0, duration=n))
        for f in range(n):
            t = f / max(1, n - 1)
            if (v + f + glint_flip) % 2 == 0:
                gx = int(round(bx + 4 + t * (bw - 12)))
            else:
                gx = int(round(bx + bw - 12 - t * (bw - 12)))
            layers.append(layer(f"btn_glint_{f}", {"type": "line", "x1": gx, "y1": by + 2, "x2": gx + 3, "y2": by + bh - 3, "width": 1, "role": "spark"}, at=f, duration=1))
            layers.append(layer(f"btn_ring_{f}", _ring(c, c, min(max_r, bw * 0.45 + t * 2.5), min(max_r, bh * 0.5 + t * 1.5), "hot", 1), at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "button": {"x": bx, "y": by}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": 6, "top": 6, "right": 6, "bottom": 6}, "content_margin": 4}
        kind = "art.ui_button"
    elif fam == "ui_bar":
        m = margin
        bh = max(10, int(W * (0.14 + (v // 2) % 3 * 0.045)))
        ticks = 1 + (v % 4)
        fill_start = 0.22
        mark_ref = None
        if is_p4:
            m = margin + ((seed >> 1) % 2)
            bh = max(10, int(W * (0.13 + (((v // 2) + ((seed >> 4) % 5)) % 5) * 0.03)))
            ticks = 1 + ((v + (seed >> 2)) % 4)
            fill_start = 0.16 + ((seed >> 9) % 12) / 100.0
            mark_ref = ("edge", "hot")[(seed >> 19) % 2]
        bw = W - 2 * m
        bx, by = m, c - bh // 2
        layers = [
            layer("bar_bg", {"type": "rect", "x": bx, "y": by, "w": bw, "h": bh, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n),
            layer("bar_track", {"type": "rect", "x": bx + 4, "y": by + 4, "w": bw - 8, "h": max(2, bh - 8), "role": "mid", "stroke": 1, "stroke_role": "edge", "fill": False}, at=0, duration=n),
        ]
        for ti in range(ticks):
            tx = bx + 6 + int((bw - 12) * (ti + 1) / (ticks + 1))
            layers.append(layer(f"bar_tick_{ti}", {"type": "line", "x1": tx, "y1": by + 4, "x2": tx, "y2": by + bh - 5, "width": 1, "role": "edge"}, at=0, duration=n))
        inner_w = bw - 8
        if mark_ref is not None:
            mx = max(bx + 4, min(bx + 4 + inner_w - 3, bx + 4 + int(inner_w * (fill_start + 0.32 + ((seed >> 17) % 25) / 100.0))))
            my = max(m + 1, min(by - 5, W - m - 5))
            layers.append(layer("bar_mark", {"type": "rect", "x": mx, "y": my, "w": 2, "h": 3, "role": mark_ref, "stroke": 0, "fill": True}, at=0, duration=n))
        for f in range(n):
            t = f / max(1, n - 1)
            fill_w = max(4, int(round(inner_w * (fill_start + (1.0 - fill_start - 0.06) * t))))
            layers.append(layer(f"bar_fill_{f}", {"type": "rect", "x": bx + 4, "y": by + 4, "w": fill_w, "h": max(2, bh - 8), "role": "hot", "stroke": 0, "fill": True}, at=f, duration=1))
            sy_off = (((seed >> 14) % 2) if is_p4 else 0)
            layers.append(layer(f"bar_spark_{f}", {"type": "ornament", "ref": "orn_spark" if f % 2 == 0 else "orn_diamond", "x": min(W - 10 - margin, max(margin, bx + 4 + fill_w - 4)), "y": max(margin, by - 4 - sy_off)}, at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "bar": {"x": bx, "y": by}}
        art_meta = {"quality": "final", "usage": "nine_patch", "nine_slice": {"left": 6, "top": 4, "right": 6, "bottom": 4}, "content_margin": 2}
        kind = "art.ui_bar"
    elif fam == "ui_cursor":
        sid = cand.get("stencil") or P2_CURSOR_STENCILS[v % len(P2_CURSOR_STENCILS)]
        st = load_stencils().get(sid) or load_stencils()["ui_cursor"]
        sw, sh = st["size"]["w"], st["size"]["h"]
        scale = max(2, min((W - 2 * margin - 4) // max(sw, sh), 4))
        ring_f = 1.0
        dir_sign = 1
        alt = 0
        if is_p4:
            if ((seed >> 3) % 3 == 0) and scale > 2:
                scale -= 1
            ring_f = 0.82 + ((seed >> 7) % 19) / 100.0
            dir_sign = 1 if (seed >> 5) % 2 == 0 else -1
            alt = (seed >> 3) % 2
        gw, gh = sw * scale, sh * scale
        mx = cand.get("mirror") or ("x" if v % 3 == 2 else "none")
        gx = c - gw // 2 - 1
        gy = c - gh // 2 - 1
        layers = [
            layer("cursor_bd_x", {"type": "line", "x1": margin + 1, "y1": c, "x2": W - margin - 2, "y2": c, "width": 1, "role": "edge"}, at=0, duration=n),
            layer("cursor_bd_y", {"type": "line", "x1": c, "y1": margin + 1, "x2": c, "y2": W - margin - 2, "width": 1, "role": "edge"}, at=0, duration=n),
            layer("cursor_base", _scaled_grid(st, scale, gx, gy, mx), at=0, duration=n),
            layer("cursor_ring_static", _ring(c, c, min(max_r, gw * 0.62 * ring_f), min(max_r, gh * 0.62 * ring_f), "hot", 1), at=0, duration=n),
        ]
        for f in range(n):
            t = f / max(1, n - 1)
            base_r = min(gw * 0.5 * ring_f, max_r - 4)
            layers.append(layer(f"cursor_ring_{f}", _ring(c, c, base_r + t * 4, base_r + t * 4, "glow" if (f + alt) % 2 else "hot", 1), at=f, duration=1))
            sx = max(margin, min(W - 10 - margin, int(c + dir_sign * (t - 0.5) * gw * 1.1)))
            sy = max(margin, min(W - 10 - margin, int(c - gh * 0.5 + t * gh * 1.3)))
            layers.append(layer(f"cursor_glint_{f}", {"type": "ornament", "ref": "orn_spark" if (f + alt) % 2 == 0 else "orn_spark2", "x": sx, "y": sy}, at=f, duration=1))
        anchors = {"origin": {"x": c, "y": c}, "hotspot": {"x": gx, "y": gy}}
        art_meta = {"quality": "final", "usage": "cursor", "hotspot": {"x": gx, "y": gy}}
        kind = "art.ui_cursor"
    else:
        layers.append(layer("base", {"type": "ellipse", "cx": c, "cy": c, "rx": W * 0.25, "ry": W * 0.25, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}, at=0, duration=n))
        kind = "art.icon"
        art_meta = {"quality": "final", "usage": "icon"}

    tags = list(cand.get("synonyms") or [])
    hints = {"body": fam, "genre": cand.get("genres", []), "sfx_variant": f"v2b_art_{fam}_{v}"}
    return base_spec(
        name=cand["id"],
        title=cand["title"],
        kind=kind,
        domain="art",
        palette=pal,
        width=W,
        height=W,
        frames=n,
        fps=fps,
        layers=layers,
        events=[{"name": "impact", "frame": event_frame}],
        seed=seed,
        loop=True,
        element=elem,
        tags=tags,
        engine_hints=hints,
        anchors=anchors,
    ) | {"art": art_meta, "post": {"outline": "outer1", "shade": False}}
