"""美术域语义校验：Stencil 引用、网格/几何参数、地砖与九宫格元数据。"""
from __future__ import annotations

from typing import Any

from .stencils import get_stencil
from .atoms import PATTERN_NAMES


def _diag(path: str, code: str, message: str, hint: str = "") -> dict:
    return {"path": path, "code": code, "message": message, "hint": hint}


def validate_art_spec(normalized: dict, palettes: dict | None = None) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    canvas = normalized.get("canvas") or {}
    cw = int(canvas.get("width", 0) or 0)
    ch = int(canvas.get("height", 0) or 0)
    kind = normalized.get("kind", "")
    frames = int((normalized.get("timing") or {}).get("frames", 1) or 1)
    art = normalized.get("art") if isinstance(normalized.get("art"), dict) else {}

    for i, layer in enumerate(normalized.get("layers") or []):
        lp = f"/layers/{i}"
        atom = layer.get("atom") if isinstance(layer.get("atom"), dict) else {}
        atype = atom.get("type", "")
        if atype == "stencil":
            name = atom.get("name", "")
            st = get_stencil(name)
            if st is None:
                errors.append(_diag(f"{lp}/atom/name", "E_ART_STENCIL_UNKNOWN", f"Stencil 部件「{name}」不存在", "从 list_atoms(domain=art) / 部件库选择已有 id"))
            else:
                w, h = st["size"]["w"], st["size"]["h"]
                x = int(atom.get("x", 0) or 0)
                y = int(atom.get("y", 0) or 0)
                if x + w > cw or y + h > ch:
                    warnings.append(_diag(f"{lp}/atom", "W_ART_OUT_OF_BOUNDS", f"Stencil「{name}」({x},{y},{w}×{h}) 超出画布 {cw}×{ch}", "调整 x/y 或画布尺寸，超出部分会被裁切"))
        elif atype == "pixel_grid":
            rows = atom.get("rows")
            if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
                errors.append(_diag(f"{lp}/atom/rows", "E_ART_GRID", "pixel_grid.rows 必须是非空字符串数组", '如 ["..OO..","..MM.."]'))
            else:
                width = max((len(r) for r in rows), default=0)
                if width == 0 or width > 128 or len(rows) > 128:
                    errors.append(_diag(f"{lp}/atom/rows", "E_ART_GRID", "pixel_grid 尺寸非法", "宽高需在 1..128"))
                chars = atom.get("chars")
                if chars is not None and not isinstance(chars, dict):
                    errors.append(_diag(f"{lp}/atom/chars", "E_ART_GRID", "pixel_grid.chars 必须是字符→角色对象", "如 {\"X\":\"hot\"}"))
        elif atype == "polygon":
            pts = atom.get("points")
            ok = isinstance(pts, list) and len(pts) >= 3
            if ok:
                for p in pts:
                    if not (isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in p)):
                        ok = False
                        break
            if not ok:
                errors.append(_diag(f"{lp}/atom/points", "E_ART_POLYGON", "polygon.points 必须是至少 3 个 [x,y] 数字点", "例如 [[8,1],[14,8],[8,14],[2,8]]"))
        elif atype == "pattern_fill":
            if atom.get("pattern") not in PATTERN_NAMES:
                errors.append(_diag(f"{lp}/atom/pattern", "E_ART_PATTERN", f"未知图案「{atom.get('pattern')}」", f"可选：{', '.join(PATTERN_NAMES)}", ))
            if atom.get("autotile") and kind != "art.tileset":
                errors.append(_diag(f"{lp}/atom/autotile", "E_ART_AUTOTILE", "autotile 仅可用于 art.tileset", "或改用 tileable 普通平铺"))
        elif atype == "ornament":
            ref = atom.get("ref", "")
            if get_stencil(ref) is None:
                errors.append(_diag(f"{lp}/atom/ref", "E_ART_STENCIL_UNKNOWN", f"装饰 Stencil「{ref}」不存在", "改为已有 Stencil 部件 id"))
            if atom.get("corners") and (int(atom.get("w", 0) or 0) <= 0 or int(atom.get("h", 0) or 0) <= 0):
                errors.append(_diag(f"{lp}/atom", "E_ART_ORNAMENT", "ornament.corners=true 时必须提供 w/h 区域", "如 w=48,h=48"))
        elif atype == "text_glyph":
            text = atom.get("text", "")
            if not isinstance(text, str) or not text:
                errors.append(_diag(f"{lp}/atom/text", "E_ART_TEXT", "text_glyph.text 不能为空", "填写 1..32 个字符"))
            elif len(text) > 32:
                errors.append(_diag(f"{lp}/atom/text", "E_ART_TEXT", "text_glyph.text 过长（>32）", "拆成多个图层"))
        elif atype == "rect":
            if int(atom.get("w", 0) or 0) < 1 or int(atom.get("h", 0) or 0) < 1:
                errors.append(_diag(f"{lp}/atom", "E_ART_GEOMETRY", "rect 的 w/h 必须 >= 1", ""))
        elif atype == "ellipse":
            if float(atom.get("rx", 0) or 0) <= 0 or float(atom.get("ry", 0) or 0) <= 0:
                errors.append(_diag(f"{lp}/atom", "E_ART_GEOMETRY", "ellipse 的 rx/ry 必须 > 0", ""))

    # nine_slice
    ns = art.get("nine_slice")
    if isinstance(ns, dict):
        try:
            l, t, r, b = (int(ns.get(k, 0)) for k in ("left", "top", "right", "bottom"))
            if min(l, t, r, b) < 0 or l + r >= cw or t + b >= ch:
                errors.append(_diag("/art/nine_slice", "E_ART_NINE_SLICE", f"nine_slice 边距 ({l},{t},{r},{b}) 与画布 {cw}×{ch} 冲突", "左右/上下边距之和需小于对应尺寸"))
        except (TypeError, ValueError):
            errors.append(_diag("/art/nine_slice", "E_ART_NINE_SLICE", "nine_slice 边距必须是整数", ""))

    # tileset 规格
    if kind == "art.tileset":
        tile = art.get("tile") if isinstance(art.get("tile"), dict) else {}
        tsize = int(tile.get("size", 0) or art.get("tile_size", 0) or 16)
        if frames != 16:
            errors.append(_diag("/timing/frames", "E_ART_TILESET_FRAMES", f"art.tileset 需要 16 帧（4×4 tiles），当前 {frames}", "设置 timing.frames=16"))
        if tsize <= 0 or cw != tsize or ch != tsize:
            errors.append(_diag("/canvas", "E_ART_TILESET_SIZE", f"art.tileset 单帧画布需为 {tsize}×{tsize}（由 16 帧拼成 4×4 图集），当前 {cw}×{ch}", "调整 canvas 或 art.tile.size"))
        if int(tile.get("columns", 4) or 4) != 4:
            errors.append(_diag("/art/tile", "E_ART_TILESET_COLUMNS", "tileset 需为 4 列（4×4 布局）", "art.tile.columns=4"))
        has_tileable = any(
            isinstance(l.get("atom"), dict) and l["atom"].get("type") == "pattern_fill" and l["atom"].get("tileable", True)
            for l in normalized.get("layers") or []
        )
        if not has_tileable and not tile.get("tileable"):
            errors.append(_diag("/layers", "E_ART_TILESET_TILEABLE", "art.tileset 至少需要一个 tileable 的 pattern_fill 图层", "为地面图层开启 tileable=true"))
    elif art.get("nine_slice") is None and kind.startswith("art.ui"):
        warnings.append(_diag("/art", "W_ART_UI_FIXED", f"{kind} 未声明 nine_slice，将按固定尺寸贴图使用", "可伸缩面板请声明 art.nine_slice"))
    return errors, warnings
