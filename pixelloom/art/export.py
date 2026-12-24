"""美术资产落盘：ArtSpec 渲染 → 内容存储目录（frames/effect/metadata/preview）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from .. import ENGINE_VERSION, __version__
from ..compose import preview_strip
from ..export import asset_id_for, build_spritesheet, cache_key, slugify
from ..palettes import load_palettes_for
from ..spec import model
from .render import render_art_with_meta

LOGICAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")
KIND_DEFAULT_PREFIX = {
    "art.icon": ("icons/items", "icon_"),
    "art.prop": ("props/dungeon", "prop_"),
    "art.tileset": ("tiles/terrain", "tile_"),
    "art.ui_panel": ("ui/panels", "ui_panel_"),
    "art.ui_button": ("ui/buttons", "ui_button_"),
    "art.ui_bar": ("ui/bars", "ui_bar_"),
    "art.ui_cursor": ("ui/cursor", "ui_cursor_"),
}


def valid_logical_id(value: str | None) -> bool:
    if not isinstance(value, str) or not value or len(value) > 120:
        return False
    if ".." in value or value.startswith("/") or value.endswith("/"):
        return False
    return bool(LOGICAL_ID_RE.match(value))


def default_logical_id(spec: dict) -> str:
    kind = spec.get("kind", "art.icon")
    prefix, strip = KIND_DEFAULT_PREFIX.get(kind, ("art/misc", ""))
    name = spec.get("name", "asset")
    if strip and name.startswith(strip):
        name = name[len(strip):]
    name = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_") or "asset"
    return f"{prefix}/{name}"


def godot_hints_for_art(spec: dict, art_meta: dict, *, scale: int = 1) -> dict:
    kind = spec.get("kind", "art.icon")
    canvas = spec.get("canvas") or {}
    w, h = int(canvas.get("width", 16)), int(canvas.get("height", 16))
    pivot = spec.get("pivot") or {"x": w // 2, "y": h // 2}
    pivot_scaled = [int(round(float(pivot.get("x", w / 2)) * scale)), int(round(float(pivot.get("y", h / 2)) * scale))]
    frames = int((spec.get("timing") or {}).get("frames", 1) or 1)
    fps = float((spec.get("timing") or {}).get("fps", 1) or 1)
    loop = bool((spec.get("timing") or {}).get("loop", False))
    if kind == "art.tileset":
        tile = art_meta.get("tile") or {}
        tsize = int(tile.get("size", w)) * scale
        return {
            "usage": "tile_set",
            "texture_filter": "nearest",
            "image": "tileset.png",
            "tile_size": tsize,
            "columns": 4,
            "rows": 4,
            "layout": "4x4",
            "autotile": art_meta.get("autotile") or {"scheme": "bitmask4", "bits": ["N", "E", "S", "W"], "bit_order": "LSB", "interior_mask": 15},
            "tiles": [{"index": t.get("index"), "mask": t.get("mask"), "neighbors": t.get("neighbors"), "solid": bool(t.get("solid"))} for t in (art_meta.get("tiles") or [])],
            "pivot": pivot_scaled,
        }
    usage = "texture"
    if art_meta.get("nine_slice"):
        usage = "nine_patch"
    elif kind == "art.ui_cursor":
        usage = "cursor"
    elif frames > 1:
        usage = "sprite_frames"
    hint: dict[str, Any] = {
        "usage": usage,
        "texture_filter": "nearest",
        "pivot": pivot_scaled,
        "size": [w * scale, h * scale],
    }
    if art_meta.get("nine_slice"):
        hint["nine_slice"] = art_meta["nine_slice"]
        hint["content_margin"] = art_meta.get("content_margin", 0)
    if kind == "art.ui_cursor":
        hotspot = art_meta.get("hotspot") or {"x": pivot.get("x", 0), "y": pivot.get("y", 0)}
        hint["hotspot"] = [int(hotspot.get("x", 0) * scale), int(hotspot.get("y", 0) * scale)]
    if frames > 1:
        cols = int(art_meta.get("columns") or min(frames, 4)) or frames
        hint.update(
            {
                "fps": fps,
                "loop": loop,
                "frame_count": frames,
                "frame_size": [w * scale, h * scale],
                "columns": cols,
            }
        )
    if art_meta.get("quality") == "placeholder":
        hint["quality"] = "placeholder"
    return hint


def build_art_metadata(
    spec: dict,
    palette: dict,
    spec_hash: str,
    ck: str,
    art_meta: dict,
    *,
    asset_id: str,
    scale: int,
    columns: int,
    sheet_size: tuple[int, int],
    style: dict | None = None,
    logical_id: str = "",
    project_id: str = "",
) -> dict:
    w, h = int(spec["canvas"]["width"]), int(spec["canvas"]["height"])
    frames_n = int(spec["timing"]["frames"])
    fw, fh = w * scale, h * scale
    fps = float(spec["timing"]["fps"])
    duration = int(round(1000.0 / max(fps, 1.0)))
    frames_meta = []
    for i in range(frames_n):
        x = (i % max(1, columns)) * fw
        y = (i // max(1, columns)) * fh
        frames_meta.append({"filename": str(i), "frame": {"x": x, "y": y, "w": fw, "h": fh}, "duration": duration, "trimmed": False})
    pivot = spec.get("pivot") or {"x": w // 2, "y": h // 2}
    hints = godot_hints_for_art(spec, art_meta, scale=scale)
    art_meta = {**art_meta, "godot": hints}
    style_summary = None
    if style:
        from ..style import style_summary as _ss

        style_summary = _ss(style)
    hints_spec = spec.get("engine_hints") if isinstance(spec.get("engine_hints"), dict) else {}
    source_ref = str(hints_spec.get("source_asset_id") or "")
    external_refs = [source_ref] if source_ref else []
    user_owned = bool(spec.get("license") == "user_owned" or source_ref or hints_spec.get("user_owned"))
    loom_meta: dict[str, Any] = {
        "spec_version": spec.get("spec_version", 1),
        "engine_version": ENGINE_VERSION,
        "spec_hash": spec_hash,
        "cache_key": ck,
        "asset_id": asset_id,
        "kind": spec.get("kind", "art.icon"),
        "domain": "art",
        "fps": fps,
        "frame_count": frames_n,
        "loop": bool(spec["timing"].get("loop", False)),
        "canvas": {"width": w, "height": h},
        "pivot": {"x": int(round(float(pivot.get("x", w / 2)) * scale)), "y": int(round(float(pivot.get("y", h / 2)) * scale))},
        "anchors": {
            name: {"x": int(round(float(vec.get("x", 0)) * scale)), "y": int(round(float(vec.get("y", 0)) * scale))}
            for name, vec in (spec.get("anchors") or {}).items()
        },
        "palette": {
            "id": palette.get("id"),
            "version": palette.get("version", 1),
            "ramp": palette.get("ramp", []),
            "ramp_roles": palette.get("ramp_roles", []),
            "roles": palette.get("roles", {}),
        },
        "events": spec.get("events", []),
        "columns": columns,
        "frame_size": {"w": fw, "h": fh},
        "source": "generated",
        "art": art_meta,
        "style_id": style.get("id") if style else spec.get("style_id", ""),
        "style_hash": style.get("hash") if style else spec.get("style_hash", ""),
        "logical_id": logical_id or spec.get("logical_id", ""),
        "project_id": project_id or spec.get("project_id", ""),
        "engine_hints": {
            "texture_filter": "nearest",
            "pixel_scale": int((style or {}).get("pixel_scale", 4) or 4),
            "play_mode": "loop" if bool(spec["timing"].get("loop", False)) else "once",
        },
        "license": "user_owned" if user_owned else "system",
        "license_id": "loom-art-original",
        "license_file": "LICENSE.txt",
        "user_owned": user_owned,
        "external_refs": external_refs,
        "source_asset_id": source_ref,
        "copied_user_assets": False,
        "provenance": {
            "graphics": "procedural (numpy+Pillow)" if not source_ref else "procedural overlay + user-owned source reference (not copied)",
            "font": "pixelloom 3x5 digits (original)",
            "audio": "none (procedural sprite; no third-party samples)",
            "user_assets_copied": False,
            "user_owned": user_owned,
            "source_asset_id": source_ref,
            "external_refs": external_refs,
        },
    }
    if style_summary:
        loom_meta["style"] = style_summary
    return {
        "frames": frames_meta,
        "meta": {
            "app": "pixelloom",
            "version": __version__,
            "image": "spritesheet.png",
            "format": "RGBA8888",
            "size": {"w": sheet_size[0], "h": sheet_size[1]},
            "scale": scale,
            "frameTags": [],
            "pixelloom": loom_meta,
        },
    }


ART_LICENSE_TEXT = """PixelLoom 程序化像素美术素材来源与授权说明
====================================
- 图形：由 PixelLoom 程序化渲染（numpy + Pillow），不包含第三方图片素材。
- 字体：无外部字体；text_glyph 使用内置原创 3×5 点阵字形。
- 颜色：来自项目 StyleProfile 引用的内置调色板（原创配色）。
- 授权：本素材随 PixelLoom 以 MIT License 开源，可自由用于商业与非商业项目。
"""


def _classify_columns(spec: dict, art_meta: dict, frames_n: int) -> int:
    if spec.get("kind") == "art.tileset":
        return 4
    cols = art_meta.get("columns")
    if isinstance(cols, int) and cols > 0:
        return min(cols, frames_n)
    if frames_n <= 1:
        return 1
    return min(frames_n, 4)


def render_art_to_asset(
    settings,
    spec: dict,
    palettes: dict | None = None,
    *,
    style: dict | None = None,
    frames: list | None = None,
    art_meta: dict | None = None,
    recipe_info: dict | None = None,
    logical_id: str = "",
    project_id: str = "",
    palette_override: str | None = None,
) -> dict:
    """渲染美术 Spec 并原子落盘到 <out>/art/<slug>-<hash8>/；同 cache_key 复用。"""
    palettes = palettes or load_palettes_for(settings)
    spec = dict(spec)
    if palette_override:
        spec["palette"] = palette_override
    palette = palettes.get(spec.get("palette"))
    if palette is None:
        raise ValueError(f"palette not found: {spec.get('palette')}")
    if style and not spec.get("style_hash"):
        spec["style_hash"] = style.get("hash", "")
    if style and not spec.get("style_id"):
        spec["style_id"] = style.get("id", "")
    if logical_id and not spec.get("logical_id"):
        spec["logical_id"] = logical_id
    if project_id and not spec.get("project_id"):
        spec["project_id"] = project_id
    export = spec.get("export") or {}
    scale = int(export.get("scale", (spec.get("canvas") or {}).get("scale", 1)) or 1)
    sh = model.spec_hash(spec)
    ck = cache_key(
        sh,
        palette,
        {"export": {"scale": scale, "style_hash": (style or {}).get("hash", spec.get("style_hash", ""))}},
    )
    aid = asset_id_for(sh, palette)
    target = Path(settings.out_dir) / "art" / f"{slugify(spec.get('name', 'art'))}-{sh[:8]}"

    meta_path = target / "metadata.json"
    if meta_path.exists() and (target / "spritesheet.png").exists():
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            if existing.get("meta", {}).get("pixelloom", {}).get("cache_key") == ck:
                return _describe_art_asset(target, aid, sh, ck, spec, palette, cached=True, recipe_info=recipe_info, style=style, logical_id=logical_id, project_id=project_id)
        except (OSError, json.JSONDecodeError):
            pass

    if frames is None or art_meta is None:
        frames, art_meta = render_art_with_meta(spec, palettes, style=style)
    frames_n = len(frames)
    columns = _classify_columns(spec, art_meta, frames_n)
    sheet, cols_used, _rows_used = build_spritesheet(frames, scale, columns, 0)
    metadata = build_art_metadata(
        spec,
        palette,
        sh,
        ck,
        art_meta,
        asset_id=aid,
        scale=scale,
        columns=cols_used,
        sheet_size=(sheet.width, sheet.height),
        style=style,
        logical_id=logical_id,
        project_id=project_id,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".tmp-{aid}-", dir=str(target.parent)))
    try:
        (tmp / "frames").mkdir()
        for i, fr in enumerate(frames):
            Image.fromarray(fr, "RGBA").save(tmp / "frames" / f"frame_{i:03d}.png")
        sheet.save(tmp / "spritesheet.png")
        preview_png, _, _ = preview_strip(frames)
        (tmp / "preview.png").write_bytes(preview_png)
        (tmp / "effect.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (tmp / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        license_text = ART_LICENSE_TEXT
        src_ref = str((spec.get("engine_hints") or {}).get("source_asset_id") or "")
        if src_ref or spec.get("license") == "user_owned":
            license_text += (
                "\n\n本机素材声明\n------------\n"
                f"本产物绑定用户自有素材 {src_ref or '(未记录)'}（user_owned），未复制原图；仅引用其 id。\n"
                "对外分发本产物前请确认你拥有该源素材的相应权利。\n"
            )
        (tmp / "LICENSE.txt").write_text(license_text, encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        os.replace(tmp, target)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return _describe_art_asset(target, aid, sh, ck, spec, palette, cached=False, recipe_info=recipe_info, style=style, logical_id=logical_id, project_id=project_id)


def _describe_art_asset(
    target: Path,
    asset_id: str,
    spec_hash: str,
    ck: str,
    spec: dict,
    palette: dict,
    *,
    cached: bool,
    recipe_info: dict | None = None,
    style: dict | None = None,
    logical_id: str = "",
    project_id: str = "",
) -> dict:
    meta: dict = {}
    try:
        meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    loom_meta = meta.get("meta", {}).get("pixelloom", {})
    art = loom_meta.get("art") or {}
    sheet_size = meta.get("meta", {}).get("size", {})
    files = {
        "dir": str(target),
        "spritesheet": str(target / "spritesheet.png"),
        "metadata": str(target / "metadata.json"),
        "effect": str(target / "effect.json"),
        "preview": str(target / "preview.png"),
        "frames_dir": str(target / "frames"),
        "license": str(target / "LICENSE.txt"),
        "rel_spritesheet": f"out/art/{target.name}/spritesheet.png",
    }
    return {
        "asset_id": asset_id,
        "spec_hash": spec_hash,
        "cache_key": ck,
        "cached": cached,
        "kind": spec.get("kind", "art.icon"),
        "domain": "art",
        "kind_dir": "art",
        "name": spec.get("name", ""),
        "palette_id": palette.get("id"),
        "recipe": recipe_info,
        "frames": int(spec["timing"]["frames"]),
        "fps": spec["timing"]["fps"],
        "loop": bool(spec["timing"].get("loop", False)),
        "width": sheet_size.get("w", 0),
        "height": sheet_size.get("h", 0),
        "canvas": spec["canvas"],
        "scale": meta.get("meta", {}).get("scale", 1),
        "pivot": spec.get("pivot", {}),
        "anchors": spec.get("anchors", {}),
        "events": spec.get("events", []),
        "palette": {"id": palette.get("id"), "version": palette.get("version", 1), "ramp": palette.get("ramp", [])},
        "pattern": spec.get("pattern", ""),
        "element": spec.get("element", ""),
        "license": loom_meta.get("license", "user_owned" if loom_meta.get("user_owned") else spec.get("license", "system")),
        "user_owned": bool(loom_meta.get("user_owned")),
        "external_refs": loom_meta.get("external_refs", []),
        "provenance": loom_meta.get("provenance") or {},
        "source_asset_id": loom_meta.get("source_asset_id", ""),
        "traits": spec.get("traits", []),
        "engine_hints": loom_meta.get("engine_hints", {}),
        "act": None,
        "columns": loom_meta.get("columns"),
        "frame_size": loom_meta.get("frame_size"),
        "parts": [],
        "parts_info": [],
        "audio": [],
        "license_id": loom_meta.get("license_id", "loom-art-original"),
        "license_file": "LICENSE.txt",
        "godot_tres": "",
        "files": files,
        "metadata": meta,
        "art": art,
        "style_hash": loom_meta.get("style_hash") or (style or {}).get("hash", ""),
        "style": loom_meta.get("style"),
        "logical_id": logical_id or loom_meta.get("logical_id", ""),
        "project_id": project_id or loom_meta.get("project_id", ""),
        "quality": art.get("quality", "final"),
        "engine_version": ENGINE_VERSION,
    }
