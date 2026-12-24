"""导出：PNG 序列、Aseprite 兼容 spritesheet + metadata、zip 包与 manifest。"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .. import ENGINE_VERSION, __version__
from ..act import build_act
from ..audio import build_audio_assets, write_audio_assets
from ..compose import preview_strip
from ..render.pipeline import render_frames
from ..spec import model
from .godot import GODOT_README_TEXT, build_godot_tres
from .license import LICENSE_ID, build_license_text

_SAFE_RE = re.compile(r"[^a-z0-9_-]+")
EXPORT_ACTION_FORMATS = ("zip", "spritesheet", "png_sequence", "godot")


def slugify(name: str) -> str:
    slug = _SAFE_RE.sub("-", (name or "").lower()).strip("-")
    return slug or "effect"


def cache_key(spec_hash: str, palette: dict, export_profile: dict | None = None) -> str:
    profile = json.dumps(export_profile or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    raw = f"{spec_hash}|{model.palette_digest(palette)}|{ENGINE_VERSION}|{profile}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def asset_id_for(spec_hash: str, palette: dict) -> str:
    raw = f"{spec_hash}|{model.palette_digest(palette)}".encode("utf-8")
    return "fx_" + hashlib.sha256(raw).hexdigest()[:12]


def asset_dir_for(out_dir: Path, spec: dict, spec_hash: str) -> Path:
    return Path(out_dir) / spec.get("kind", "ambient") / f"{slugify(spec.get('name', 'effect'))}-{spec_hash[:8]}"


def local_refs_of(spec: dict) -> list[str]:
    """spec 中 local_asset 图层的只读引用（local:a_xxx），用于 external_refs。"""
    refs: list[str] = []
    for layer in spec.get("layers", []) or []:
        atom = layer.get("atom") or {}
        if atom.get("type") == "local_asset":
            ref = str(atom.get("asset_id") or "")
            if ref and ref not in refs:
                refs.append(ref if ref.startswith("local:") else f"local:{ref}")
    return refs


def _resolver_for(settings, spec: dict):
    if not local_refs_of(spec):
        return None
    from ..patterns.swap import make_local_resolver

    return make_local_resolver(settings)


def _frame_duration_ms(fps: float) -> int:
    return int(round(1000.0 / max(float(fps), 1.0)))


def _scale_img(arr: np.ndarray, scale: int) -> Image.Image:
    im = Image.fromarray(arr, "RGBA")
    if scale > 1:
        im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
    return im


def build_spritesheet(frames: list[np.ndarray], scale: int, columns: int | None = None, padding: int = 0) -> tuple[Image.Image, int, int]:
    n = len(frames)
    h, w = frames[0].shape[:2]
    cols = int(columns) if columns else max(1, int(math.ceil(math.sqrt(n))))
    cols = min(cols, n)
    rows = int(math.ceil(n / cols))
    cw, ch = w * scale, h * scale
    sheet_w = cols * cw + max(0, cols - 1) * padding
    sheet_h = rows * ch + max(0, rows - 1) * padding
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        im = _scale_img(fr, scale)
        x = (i % cols) * (cw + padding)
        y = (i // cols) * (ch + padding)
        sheet.paste(im, (x, y))
    return sheet, cols, rows


def build_metadata(
    spec: dict,
    palette: dict,
    spec_hash: str,
    cache_key_value: str,
    *,
    scale: int,
    columns: int,
    padding: int,
    sheet_size: tuple[int, int],
    trim_rect: dict | None = None,
    asset_id: str = "",
    recipe_info: dict | None = None,
    image_name: str = "spritesheet.png",
    parts_info: list[dict] | None = None,
    part_info: dict | None = None,
    audio_info: list[dict] | None = None,
) -> dict:
    frames_n = int(spec["timing"]["frames"])
    w = int(spec["canvas"]["width"])
    h = int(spec["canvas"]["height"])
    cw, ch = (trim_rect["w"], trim_rect["h"]) if trim_rect else (w, h)
    fw, fh = cw * scale, ch * scale
    duration = _frame_duration_ms(spec["timing"]["fps"])
    frames_meta = []
    for i in range(frames_n):
        x = (i % columns) * (fw + padding)
        y = (i // columns) * (fh + padding)
        frames_meta.append(
            {
                "filename": str(i),
                "frame": {"x": x, "y": y, "w": fw, "h": fh},
                "duration": duration,
                "trimmed": bool(trim_rect),
            }
        )
    events = spec.get("events", [])
    sorted_events = sorted(events, key=lambda e: e["frame"])
    tags = []
    for idx, ev in enumerate(sorted_events):
        from_f = max(0, min(int(ev["frame"]), frames_n - 1))
        next_f = int(sorted_events[idx + 1]["frame"]) if idx + 1 < len(sorted_events) else frames_n
        # 同帧事件（如 release 与 impact 同为第 6 帧）时前一标签退化为单帧，保证 from ≤ to
        to = max(from_f, next_f - 1)
        tags.append(
            {
                "name": ev["name"],
                "from": from_f,
                "to": max(from_f, min(to, frames_n - 1)),
                "direction": "forward",
            }
        )
    pivot = spec.get("pivot", {"x": w // 2, "y": h // 2})
    off_x = trim_rect["x"] if trim_rect else 0
    off_y = trim_rect["y"] if trim_rect else 0
    pivot_scaled = {"x": int(round((float(pivot["x"]) - off_x) * scale)), "y": int(round((float(pivot["y"]) - off_y) * scale))}
    anchors_scaled = {
        name: {
            "x": int(round((float(vec["x"]) - off_x) * scale)),
            "y": int(round((float(vec["y"]) - off_y) * scale)),
        }
        for name, vec in spec.get("anchors", {}).items()
    }
    loom_meta = {
        "spec_version": spec.get("spec_version", 1),
        "engine_version": ENGINE_VERSION,
        "spec_hash": spec_hash,
        "cache_key": cache_key_value,
        "asset_id": asset_id,
        "kind": spec.get("kind", "ambient"),
        "fps": spec["timing"]["fps"],
        "frame_count": frames_n,
        "loop": bool(spec["timing"].get("loop", False)),
        "canvas": {"width": cw, "height": ch},
        "pivot": pivot_scaled,
        "anchors": anchors_scaled,
        "palette": {
            "id": palette["id"],
            "version": palette.get("version", 1),
            "ramp": palette.get("ramp", []),
            "ramp_roles": palette.get("ramp_roles", []),
            "roles": palette.get("roles", {}),
        },
        "events": events,
        "columns": int(columns),
        "frame_size": {"w": fw, "h": fh},
        "source": "generated",
    }
    # 动作时序（act）：起手/命中停顿/震屏/收招；分层 parts 不继承整段 act
    if not part_info:
        loom_meta["act"] = spec.get("act") or build_act(spec)
    if trim_rect:
        loom_meta["trim_rect"] = trim_rect
    if recipe_info:
        loom_meta["recipe"] = recipe_info
    if spec.get("pattern"):
        loom_meta["pattern"] = spec["pattern"]
    if spec.get("element"):
        loom_meta["element"] = spec["element"]
    if spec.get("traits"):
        loom_meta["traits"] = list(spec["traits"])
    hints = copy.deepcopy(spec.get("engine_hints") or {})
    hints.setdefault("hitstop_ms", 0)
    hints.setdefault("screen_shake_px", 0)
    hints.setdefault("flash_max_per_second", 3)
    hints.setdefault("play_mode", "loop" if bool(spec["timing"].get("loop", False)) else "once")
    if events:
        hints.setdefault("event_frames", {str(e.get("name", "")): int(e.get("frame", 0)) for e in sorted_events})
    impact_ev = next((e for e in sorted_events if e.get("name") == "impact"), None)
    if impact_ev is not None:
        hints.setdefault("impact_frame", int(impact_ev["frame"]))
    loom_meta["engine_hints"] = hints
    loom_meta["license_id"] = LICENSE_ID
    loom_meta["license_file"] = "LICENSE.txt"
    loom_meta["godot_tres"] = f"{slugify(spec.get('name', 'effect'))}.tres"
    loom_meta["license"] = spec.get("license", "system")
    local_refs = local_refs_of(spec)
    if local_refs:
        loom_meta["external_refs"] = local_refs
        loom_meta["user_owned"] = True
        loom_meta["license"] = "user_owned"
        loom_meta["copied_user_assets"] = False
    elif spec.get("license") == "user_owned":
        loom_meta["user_owned"] = True
    source_ref = str(hints.get("source_asset_id") or (local_refs[0] if local_refs else ""))
    if source_ref:
        loom_meta["source_asset_id"] = source_ref
    loom_meta["provenance"] = {
        "graphics": "procedural (numpy+Pillow)",
        "font": "pixelloom 3x5 digits (original)",
        "audio": "procedural synthesized PCM (no third-party samples)",
        "user_assets_copied": False,
        "user_owned": bool(loom_meta.get("user_owned")),
        "source_asset_id": source_ref,
        "external_refs": local_refs,
    }
    if audio_info:
        loom_meta["audio"] = audio_info
    if parts_info:
        loom_meta["parts"] = parts_info
    if part_info:
        loom_meta["part"] = part_info
    return {
        "frames": frames_meta,
        "meta": {
            "app": "pixelloom",
            "version": __version__,
            "image": image_name,
            "format": "RGBA8888",
            "size": {"w": sheet_size[0], "h": sheet_size[1]},
            "scale": scale,
            "frameTags": tags,
            "pixelloom": loom_meta,
        },
    }


README_TEXT = """PixelLoom 像素特效导出包
========================

文件说明：
- spritesheet.png     所有帧拼合而成的图集（RGBA 8-bit，最近邻放大）
- metadata.json       Aseprite 兼容帧表 + PixelLoom 扩展块（pixelloom）
- <asset>.tres        Godot 4 SpriteFrames 资源（AtlasTexture + 事件帧动画）
- frames/frame_*.png  逐帧 PNG 序列
- audio/*.wav         3 个程序合成骨架音（cast/impact/tail，峰值对齐事件帧 ≤16ms）
- LICENSE.txt         素材来源与授权清单（MIT）
- effect.json         规范化 EffectSpec（可重新导入/渲染）
- preview.png         抽帧预览条

接入建议：
1. 按 metadata.json 的 frames[].frame 裁切 spritesheet（帧色数已收口到 ≤6 色）；
2. 帧间隔 duration 为毫秒（1000 / fps，默认 24fps）；
3. meta.pixelloom.events 给出事件帧（impact / release / fade_start 等），
   碰撞判定、震屏、hitstop 读取 meta.pixelloom.engine_hints；
4. meta.pixelloom.pivot 与 anchors 已按导出 scale 换算，可直接用于对齐；
5. meta.pixelloom.audio 给出音效文件、触发事件帧与峰值偏移；Godot 4 直接使用 .tres；
6. meta.pixelloom.act 给出动作时序：windup/recovery 帧与毫秒、hits[].frame/t_ms/freeze_ms/
   shake_ms/shake_px/push_px/target，可直接驱动命中停顿、震屏与击退；
7. meta.pixelloom.columns 与 frame_size 描述图集列数与单帧像素尺寸，便于按格裁切。
"""


def trim_rect_for_frames(frames: list[np.ndarray]) -> dict | None:
    union = np.zeros(frames[0].shape[:2], dtype=bool)
    for fr in frames:
        union |= fr[..., 3] > 0
    ys, xs = np.where(union)
    if xs.size == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return {"x": x0, "y": y0, "w": x1 - x0 + 1, "h": y1 - y0 + 1}


def crop_frames(frames: list[np.ndarray], rect: dict) -> list[np.ndarray]:
    x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
    return [np.ascontiguousarray(fr[y : y + h, x : x + w]) for fr in frames]


def frames_to_png_bytes(frames: list[np.ndarray], scale: int = 1) -> list[bytes]:
    out = []
    for fr in frames:
        buf = io.BytesIO()
        _scale_img(fr, scale).save(buf, format="PNG")
        out.append(buf.getvalue())
    return out


def render_to_asset(
    settings,
    normalized: dict,
    palettes: dict,
    *,
    recipe_info: dict | None = None,
    frames: list[np.ndarray] | None = None,
    palette_override: str | None = None,
) -> dict:
    """渲染并原子落盘到 <out>/<kind>/<slug>-<hash8>/；同 cache_key 直接复用。"""
    spec = normalized
    if palette_override:
        spec = {**spec, "palette": palette_override}
    palette = palettes.get(spec["palette"])
    if palette is None:
        raise ValueError(f"palette not found: {spec['palette']}")
    export = spec.get("export", {})
    scale = int(export.get("scale", spec["canvas"].get("scale", 1)) or 1)
    trim = bool(export.get("trim", False))
    export_parts = export.get("parts") or []
    sh = model.spec_hash(spec)
    ck = cache_key(
        sh,
        palette,
        {
            "export": {
                "scale": scale,
                "trim": trim,
                "padding": export.get("padding", 0),
                "columns": export.get("columns"),
                "outline": export.get("outline", "none"),
                "parts": export_parts,
            }
        },
    )
    aid = asset_id_for(sh, palette)
    target = asset_dir_for(settings.out_dir, spec, sh)

    meta_path = target / "metadata.json"
    if meta_path.exists():
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            if existing.get("meta", {}).get("pixelloom", {}).get("cache_key") == ck and (target / "spritesheet.png").exists():
                return _describe_asset(target, aid, sh, ck, spec, palette, cached=True, recipe_info=recipe_info)
        except (OSError, json.JSONDecodeError):
            pass

    resolver = None
    if frames is None or export_parts:
        resolver = _resolver_for(settings, spec)
    if frames is None:
        frames = render_frames(spec, palettes, local_resolver=resolver)
    base_frames = frames
    trim_rect = None
    if trim:
        trim_rect = trim_rect_for_frames(base_frames)
        if trim_rect:
            base_frames = crop_frames(base_frames, trim_rect)
    columns = export.get("columns") or max(1, int(math.ceil(math.sqrt(len(base_frames)))))
    padding = int(export.get("padding", 0) or 0)

    # 导出分层（C-06 弹体/拖尾/发射口/命中分离；C-09 数字/底板分层）
    parts_rendered: list[dict] = []
    for part in export_parts:
        layer_ids = set(part.get("layers") or [])
        full = render_frames(spec, palettes, local_resolver=resolver, layer_ids=layer_ids)
        src_frames = part.get("frames")
        if src_frames:
            idxs = [min(max(0, int(f)), max(0, len(full) - 1)) for f in src_frames]
        else:
            idxs = list(range(len(full)))
            # 未显式指定帧时，自动裁掉首尾连续全空帧（如 impact 从 impact 事件帧起、cast 仅 2–4 帧）
            while len(idxs) > 1 and not np.any(full[idxs[-1]][..., 3] > 0):
                idxs.pop()
            while len(idxs) > 1 and not np.any(full[idxs[0]][..., 3] > 0):
                idxs.pop(0)
        pframes = [full[i] for i in idxs]
        if not pframes:
            continue
        parts_rendered.append({"name": part["name"], "layers": sorted(layer_ids), "source_frames": idxs, "frames": pframes})
    parts_meta = [
        {
            "name": p["name"],
            "layers": p["layers"],
            "source_frames": p["source_frames"],
            "frame_count": len(p["frames"]),
            "spritesheet": f"parts/{p['name']}/spritesheet.png",
            "metadata": f"parts/{p['name']}/metadata.json",
            "frames_dir": f"parts/{p['name']}/frames",
            "anchor": "full_canvas",
            "trimmed": False,
        }
        for p in parts_rendered
    ]

    audio_meta, audio_files = build_audio_assets(spec)
    sheet, cols_used, rows_used = build_spritesheet(base_frames, scale, columns, padding)
    metadata = build_metadata(
        spec,
        palette,
        sh,
        ck,
        scale=scale,
        columns=cols_used,
        padding=padding,
        sheet_size=(sheet.width, sheet.height),
        trim_rect=trim_rect,
        asset_id=aid,
        recipe_info=recipe_info,
        parts_info=parts_meta,
        audio_info=audio_meta,
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".tmp-{aid}-", dir=str(target.parent)))
    try:
        (tmp / "frames").mkdir()
        # frames/ 始终保存完整画布帧（未裁剪）；trim 只作用于 spritesheet 与重导出时的 PNG 序列
        for i, fr in enumerate(frames):
            _scale_img(fr, 1).save(tmp / "frames" / f"frame_{i:03d}.png")
        sheet.save(tmp / "spritesheet.png")
        preview_png, _, _ = preview_strip(base_frames)
        (tmp / "preview.png").write_bytes(preview_png)
        (tmp / "effect.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (tmp / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (tmp / "README.txt").write_text(README_TEXT, encoding="utf-8")
        (tmp / "README-GODOT.txt").write_text(GODOT_README_TEXT, encoding="utf-8")
        # 3 个程序合成骨架音 + 素材来源清单
        for rel, data in audio_files.items():
            ap = tmp / rel
            ap.parent.mkdir(parents=True, exist_ok=True)
            ap.write_bytes(data)
        loom_meta = metadata["meta"]["pixelloom"]
        (tmp / "LICENSE.txt").write_text(build_license_text(spec, loom_meta, audio_meta), encoding="utf-8")
        # D-03：Godot 4 SpriteFrames 资源
        tres_name = f"{slugify(spec.get('name', 'effect'))}.tres"
        (tmp / tres_name).write_text(build_godot_tres(metadata), encoding="utf-8")
        for p in parts_rendered:
            pname = p["name"]
            pdir = tmp / "parts" / pname
            (pdir / "frames").mkdir(parents=True)
            for i, fr in enumerate(p["frames"]):
                _scale_img(fr, 1).save(pdir / "frames" / f"frame_{i:03d}.png")
            pframes = p["frames"]
            pcols = export.get("columns") or max(1, int(math.ceil(math.sqrt(len(pframes)))))
            psheet, pcols_used, _ = build_spritesheet(pframes, scale, pcols, padding)
            psheet.save(pdir / "spritesheet.png")
            part_spec = copy.deepcopy(spec)
            part_spec["timing"] = {**spec["timing"], "frames": len(pframes)}
            part_spec["events"] = []
            part_info = {
                "name": pname,
                "source_layers": p["layers"],
                "source_frames": p["source_frames"],
                "anchor": "full_canvas",
                "trimmed": False,
                "of": spec["name"],
            }
            pmeta = build_metadata(
                part_spec,
                palette,
                sh,
                ck,
                scale=scale,
                columns=pcols_used,
                padding=padding,
                sheet_size=(psheet.width, psheet.height),
                trim_rect=None,
                asset_id=aid,
                recipe_info=recipe_info,
                part_info=part_info,
            )
            (pdir / "metadata.json").write_text(json.dumps(pmeta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        files = []
        for p in sorted(tmp.rglob("*")):
            if p.is_file():
                files.append({"rel": p.relative_to(tmp).as_posix(), "bytes": p.stat().st_size})
        local_refs = local_refs_of(spec)
        manifest = {
            "asset_id": aid,
            "spec_hash": sh,
            "cache_key": ck,
            "engine_version": ENGINE_VERSION,
            "kind": spec["kind"],
            "name": spec["name"],
            "pattern": spec.get("pattern", ""),
            "element": spec.get("element", ""),
            "act": metadata.get("meta", {}).get("pixelloom", {}).get("act"),
            "columns": cols_used,
            "license": "user_owned" if local_refs else spec.get("license", "system"),
            "user_owned": bool(local_refs) or spec.get("license") == "user_owned",
            "external_refs": local_refs,
            "copied_user_assets": False,
            "scale": scale,
            "trim": trim,
            "trim_rect": trim_rect,
            "frames": len(base_frames),
            "parts": [p["name"] for p in parts_rendered],
            "audio": audio_meta,
            "godot_tres": tres_name,
            "license_id": LICENSE_ID,
            "license_file": "LICENSE.txt",
            "provenance": {
                "graphics": "procedural (numpy+Pillow)",
                "font": "pixelloom 3x5 digits (original)",
                "audio": "procedural synthesized PCM (no third-party samples)",
                "user_assets_copied": False,
                "user_owned": bool(metadata.get("meta", {}).get("pixelloom", {}).get("user_owned")),
                "source_asset_id": metadata.get("meta", {}).get("pixelloom", {}).get("source_asset_id", ""),
            },
            "files": files,
        }
        (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        os.replace(tmp, target)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return _describe_asset(target, aid, sh, ck, spec, palette, cached=False, recipe_info=recipe_info)


def _describe_asset(
    target: Path,
    asset_id: str,
    spec_hash: str,
    cache_key_value: str,
    spec: dict,
    palette: dict,
    *,
    cached: bool,
    recipe_info: dict | None = None,
) -> dict:
    meta = {}
    try:
        meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    loom_meta = meta.get("meta", {}).get("pixelloom", {})
    sheet_size = meta.get("meta", {}).get("size", {})
    files = {
        "dir": str(target),
        "spritesheet": str(target / "spritesheet.png"),
        "metadata": str(target / "metadata.json"),
        "effect": str(target / "effect.json"),
        "preview": str(target / "preview.png"),
        "frames_dir": str(target / "frames"),
        "rel_spritesheet": f"out/{spec.get('kind', 'ambient')}/{target.name}/spritesheet.png",
    }
    parts_dir = target / "parts"
    if parts_dir.is_dir():
        files["parts_dir"] = str(parts_dir)
    audio_dir = target / "audio"
    if audio_dir.is_dir():
        files["audio_dir"] = str(audio_dir)
    license_path = target / "LICENSE.txt"
    if license_path.is_file():
        files["license"] = str(license_path)
    tres_path = target / f"{slugify(spec.get('name', 'effect'))}.tres"
    if tres_path.is_file():
        files["godot_tres"] = str(tres_path)
    local_refs = local_refs_of(spec)
    return {
        "asset_id": asset_id,
        "spec_hash": spec_hash,
        "cache_key": cache_key_value,
        "cached": cached,
        "kind": spec.get("kind", "ambient"),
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
        "trim_rect": loom_meta.get("trim_rect"),
        "palette": {
            "id": palette.get("id"),
            "version": palette.get("version", 1),
            "ramp": palette.get("ramp", []),
        },
        "pattern": spec.get("pattern", ""),
        "element": spec.get("element", ""),
        "license": loom_meta.get("license", "user_owned" if local_refs else spec.get("license", "system")),
        "user_owned": bool(loom_meta.get("user_owned")) or bool(local_refs),
        "external_refs": loom_meta.get("external_refs", local_refs),
        "traits": spec.get("traits", []),
        "engine_hints": loom_meta.get("engine_hints", spec.get("engine_hints", {})),
        "act": loom_meta.get("act") if "act" in loom_meta else spec.get("act"),
        "columns": loom_meta.get("columns"),
        "frame_size": loom_meta.get("frame_size"),
        "parts": [p.get("name") for p in loom_meta.get("parts", [])],
        "parts_info": loom_meta.get("parts", []),
        "audio": loom_meta.get("audio", []),
        "license_id": loom_meta.get("license_id", LICENSE_ID),
        "license_file": loom_meta.get("license_file", "LICENSE.txt"),
        "godot_tres": loom_meta.get("godot_tres", f"{slugify(spec.get('name', 'effect'))}.tres"),
        "files": files,
        "metadata": meta,
        "provenance": loom_meta.get("provenance") or {},
        "source_asset_id": loom_meta.get("source_asset_id", (local_refs[0] if local_refs else "")),
        "engine_version": ENGINE_VERSION,
    }


# ---------------------------------------------------------------- 资产重导出 / zip
def load_asset_frames(asset_dir: Path) -> list[np.ndarray]:
    frames_dir = asset_dir / "frames"
    paths = sorted(frames_dir.glob("frame_*.png"))
    frames = []
    for p in paths:
        with Image.open(p) as im:
            frames.append(np.array(im.convert("RGBA"), dtype=np.uint8))
    return frames


def build_export_zip(
    asset_dir: Path,
    *,
    fmt: str = "zip",
    scale: int | None = None,
    trim: bool | None = None,
) -> dict:
    """按指定格式/缩放/裁剪重新打包 zip（不重复模拟渲染）。"""
    if fmt not in EXPORT_ACTION_FORMATS:
        raise ValueError(f"unsupported export format: {fmt}; allowed: {', '.join(EXPORT_ACTION_FORMATS)}")
    asset_dir = Path(asset_dir)
    spec = json.loads((asset_dir / "effect.json").read_text(encoding="utf-8"))
    metadata = json.loads((asset_dir / "metadata.json").read_text(encoding="utf-8"))
    loom_meta = metadata["meta"]["pixelloom"]
    palette = loom_meta["palette"]
    frames = load_asset_frames(asset_dir)
    if not frames:
        raise ValueError(f"asset frames missing: {asset_dir}")
    orig_scale = int(metadata["meta"].get("scale", 1))
    use_scale = int(scale) if scale is not None else orig_scale
    use_trim = bool(trim) if trim is not None else (loom_meta.get("trim_rect") is not None)
    # frames/ 保存的是完整画布帧；trim 在重导出时重新计算并裁切
    rect = None
    if use_trim:
        rect = trim_rect_for_frames(frames)
        if rect:
            frames = crop_frames(frames, rect)
    columns = int(spec.get("export", {}).get("columns") or max(1, int(math.ceil(math.sqrt(len(frames))))))
    padding = int(spec.get("export", {}).get("padding", 0) or 0)
    sheet, cols_used, _ = build_spritesheet(frames, use_scale, columns, padding)
    sh = loom_meta.get("spec_hash", model.spec_hash(spec))
    # 音频：优先复用资产目录内已有骨架音；旧资产则按 spec 现合成补齐
    audio_meta = list(loom_meta.get("audio") or [])
    audio_blobs: dict[str, bytes] = {}
    if audio_meta:
        for item in audio_meta:
            rel = str(item.get("file", "") or "")
            ap = asset_dir / rel
            if rel and ap.is_file():
                audio_blobs[rel] = ap.read_bytes()
    if not audio_blobs:
        audio_meta, audio_blobs = build_audio_assets(spec)
    meta = build_metadata(
        spec,
        {"id": palette.get("id", ""), "version": palette.get("version", 1), "ramp": palette.get("ramp", []), "ramp_roles": palette.get("ramp_roles", []), "roles": palette.get("roles", {})},
        sh,
        loom_meta.get("cache_key", ""),
        scale=use_scale,
        columns=cols_used,
        padding=padding,
        sheet_size=(sheet.width, sheet.height),
        trim_rect=rect if use_trim else None,
        asset_id=loom_meta.get("asset_id", ""),
        recipe_info=loom_meta.get("recipe"),
        parts_info=loom_meta.get("parts"),
        audio_info=audio_meta,
    )
    meta["meta"]["pixelloom"]["events"] = loom_meta.get("events", [])
    meta["meta"]["pixelloom"]["license"] = loom_meta.get("license", spec.get("license", "system"))
    meta["meta"]["pixelloom"]["license_id"] = loom_meta.get("license_id", LICENSE_ID)
    meta["meta"]["pixelloom"]["license_file"] = loom_meta.get("license_file", "LICENSE.txt")
    for key in ("user_owned", "external_refs", "copied_user_assets"):
        if key in loom_meta:
            meta["meta"]["pixelloom"][key] = loom_meta[key]

    tag = "zip" if fmt == "zip" else fmt
    zip_name = f"export-{tag}-s{use_scale}{'-trim' if use_trim else ''}.zip"
    zip_path = asset_dir / zip_name
    tmp_path = asset_dir / f".{zip_name}.{os.getpid()}.tmp"
    entries: list[tuple[str, bytes]] = []
    frame_pngs = frames_to_png_bytes(frames, use_scale)
    if fmt in ("zip", "png_sequence"):
        for i, png in enumerate(frame_pngs):
            entries.append((f"frames/frame_{i:03d}.png", png))
    if fmt in ("zip", "spritesheet", "godot"):
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        entries.append(("spritesheet.png", buf.getvalue()))
        meta_for_zip = json.loads(json.dumps(meta))
        meta_for_zip["frames"] = meta["frames"]
        entries.append(("metadata.json", json.dumps(meta_for_zip, ensure_ascii=False, indent=2).encode("utf-8")))
    # 分层产物（弹道/连击等）：按 part 独立打包，始终使用完整画布、不裁剪
    part_entries: list[str] = []
    for pinfo in loom_meta.get("parts", []) or []:
        pname = pinfo.get("name", "")
        pdir = asset_dir / "parts" / pname
        if not pname or not pdir.is_dir():
            continue
        pframes = load_asset_frames(pdir)
        if not pframes:
            continue
        part_entries.append(pname)
        if fmt in ("zip", "png_sequence"):
            for i, png in enumerate(frames_to_png_bytes(pframes, use_scale)):
                entries.append((f"parts/{pname}/frames/frame_{i:03d}.png", png))
        if fmt in ("zip", "spritesheet"):
            pcols = int(spec.get("export", {}).get("columns") or max(1, int(math.ceil(math.sqrt(len(pframes))))))
            psheet, pcols_used, _ = build_spritesheet(pframes, use_scale, pcols, padding)
            pbuf = io.BytesIO()
            psheet.save(pbuf, format="PNG")
            entries.append((f"parts/{pname}/spritesheet.png", pbuf.getvalue()))
            part_spec = copy.deepcopy(spec)
            part_spec["timing"] = {**spec["timing"], "frames": len(pframes)}
            part_spec["events"] = []
            part_info = {
                "name": pname,
                "source_layers": pinfo.get("layers", []),
                "source_frames": pinfo.get("source_frames", list(range(len(pframes)))),
                "anchor": "full_canvas",
                "trimmed": False,
                "of": spec["name"],
            }
            pmeta = build_metadata(
                part_spec,
                {"id": palette.get("id", ""), "version": palette.get("version", 1), "ramp": palette.get("ramp", []), "ramp_roles": palette.get("ramp_roles", []), "roles": palette.get("roles", {})},
                sh,
                loom_meta.get("cache_key", ""),
                scale=use_scale,
                columns=pcols_used,
                padding=padding,
                sheet_size=(psheet.width, psheet.height),
                trim_rect=None,
                asset_id=loom_meta.get("asset_id", ""),
                recipe_info=loom_meta.get("recipe"),
                part_info=part_info,
            )
            entries.append((f"parts/{pname}/metadata.json", json.dumps(pmeta, ensure_ascii=False, indent=2).encode("utf-8")))
    if fmt in ("zip", "godot"):
        # D-03 Godot 4 SpriteFrames 资源；D-04 音频骨架音与商用授权清单
        tres_name = f"{slugify(spec.get('name', 'effect'))}.tres"
        entries.append((tres_name, build_godot_tres(meta).encode("utf-8")))
        for rel, data in audio_blobs.items():
            entries.append((rel, data))
        loom_for_license = {**loom_meta, **meta["meta"]["pixelloom"]}
        entries.append(("LICENSE.txt", build_license_text(spec, loom_for_license, audio_meta).encode("utf-8")))
        entries.append(("README-GODOT.txt", GODOT_README_TEXT.encode("utf-8")))
    if fmt == "zip":
        entries.append(("effect.json", json.dumps(spec, ensure_ascii=False, indent=2).encode("utf-8")))
        prev, _, _ = preview_strip(frames)
        entries.append(("preview.png", prev))
        entries.append(("README.txt", README_TEXT.encode("utf-8")))
    manifest = {
        "asset_id": loom_meta.get("asset_id", ""),
        "format": fmt,
        "scale": use_scale,
        "trim": use_trim,
        "trim_rect": rect if use_trim else None,
        "spec_hash": sh,
        "engine_version": ENGINE_VERSION,
        "pattern": spec.get("pattern", ""),
        "element": spec.get("element", ""),
        "license": loom_meta.get("license", spec.get("license", "system")),
        "license_id": loom_meta.get("license_id", LICENSE_ID),
        "license_file": loom_meta.get("license_file", "LICENSE.txt"),
        "user_owned": bool(loom_meta.get("user_owned")),
        "external_refs": loom_meta.get("external_refs", local_refs_of(spec)),
        "copied_user_assets": False,
        "parts": part_entries,
        "audio": audio_meta,
        "godot_tres": f"{slugify(spec.get('name', 'effect'))}.tres",
        "provenance": {
            "graphics": "procedural (numpy+Pillow)",
            "font": "pixelloom 3x5 digits (original)",
            "audio": "procedural synthesized PCM (no third-party samples)",
            "user_assets_copied": False,
        },
        "entries": [{"name": name, "bytes": len(data)} for name, data in entries],
    }
    entries.append(("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")))
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    try:
        os.replace(tmp_path, zip_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return {
        "zip_path": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "filename": zip_name,
        "scale": use_scale,
        "trim": use_trim,
        "trim_rect": rect if use_trim else None,
        "entries": [name for name, _ in entries],
        "audio": audio_meta,
        "godot_tres": f"{slugify(spec.get('name', 'effect'))}.tres",
        "license_id": loom_meta.get("license_id", LICENSE_ID),
        "license_file": loom_meta.get("license_file", "LICENSE.txt"),
        "manifest": manifest,
    }


def build_contact_sheet(items: list[dict], out_path: Path, cols: int = 4, cell: int = 128) -> Path:
    """批量变体联络表：每个变体一张代表帧缩略图 + 名称标签。"""
    if not items:
        raise ValueError("no items for contact sheet")
    label_h = 16
    rows = int(math.ceil(len(items) / cols))
    sheet = Image.new("RGBA", (cols * cell, rows * (cell + label_h)), (20, 22, 30, 255))
    draw = ImageDraw.Draw(sheet)
    for idx, item in enumerate(items):
        cx = (idx % cols) * cell
        cy = (idx // cols) * (cell + label_h)
        preview_path = Path(item["preview_path"]) if item.get("preview_path") else None
        if preview_path and preview_path.exists():
            with Image.open(preview_path) as im:
                im = im.convert("RGBA")
                # 取预览条的第一帧近似：按比例缩放到 cell 内
                ratio = min(cell / max(im.width, 1), cell / max(im.height, 1))
                nw, nh = max(1, int(im.width * ratio)), max(1, int(im.height * ratio))
                im = im.resize((nw, nh), Image.NEAREST)
                sheet.paste(im, (cx + (cell - nw) // 2, cy + (cell - nh) // 2), im)
        label = str(item.get("label", ""))[:22]
        draw.text((cx + 4, cy + cell + 2), label, fill=(220, 228, 240, 255))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path
