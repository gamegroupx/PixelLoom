"""试点资产渲染与落盘：帧 PNG、图集、预览、独立音效、asset.json / recipe.json / effect.json。"""
from __future__ import annotations

import io
import json
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from ..art.render import render_art_with_meta
from ..palettes import load_palettes
from ..render.colorize import limited_palette, snap_frames_to_palette
from ..render.pipeline import render_frames
from .audio import build_unique_audio
from .quality import analyze_frames, sha256_bytes
from . import SCHEMA_VERSION

FACTORY_V2_DIR = Path(__file__).resolve().parent.parent / "factory_v2"


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def frame_to_png(fr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(fr, "RGBA").save(buf, format="PNG")
    return buf.getvalue()


def make_spritesheet(frames: list[np.ndarray]) -> tuple[bytes, dict]:
    n = len(frames)
    H, W = frames[0].shape[:2]
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    sheet = Image.new("RGBA", (cols * W, rows * H), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        x = (i % cols) * W
        y = (i // cols) * H
        sheet.paste(Image.fromarray(fr, "RGBA"), (x, y))
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    return buf.getvalue(), {"width": cols * W, "height": rows * H, "columns": cols, "rows": rows}


def make_preview(frames: list[np.ndarray], *, keys: int = 6, gap: int = 4) -> bytes:
    n = len(frames)
    H, W = frames[0].shape[:2]
    k = min(keys, n)
    idxs = sorted(dict.fromkeys(int(round(i * (n - 1) / max(1, k - 1))) for i in range(k)))
    strip = Image.new("RGBA", (len(idxs) * W + (len(idxs) - 1) * gap, H), (14, 16, 22, 255))
    for j, idx in enumerate(idxs):
        strip.paste(Image.fromarray(frames[idx], "RGBA"), (j * (W + gap), 0))
    buf = io.BytesIO()
    strip.save(buf, format="PNG")
    return buf.getvalue()


def render_candidate_frames(cand: dict, palettes: dict | None = None) -> list[np.ndarray]:
    palettes = palettes or load_palettes()
    spec = cand["spec"]
    if cand["domain"] == "art":
        frames, _meta = render_art_with_meta(spec, palettes)
    else:
        frames = render_frames(spec, palettes)
    pal = palettes.get(spec.get("palette", "fire_ember"))
    if pal is None:
        raise ValueError(f"palette not found: {spec.get('palette')}")
    frames = snap_frames_to_palette(frames, limited_palette(pal, 6))
    return frames


def perturb_frames(frames: list[np.ndarray]) -> list[np.ndarray]:
    """对近似重复候选做极轻微像素扰动（不改轮廓/哈希结构），用于验证近似去重门禁。"""
    out: list[np.ndarray] = []
    for idx, fr in enumerate(frames):
        nf = fr.copy()
        H, W = nf.shape[:2]
        alpha = nf[..., 3]
        ys, xs = np.where(alpha > 0)
        if len(xs) == 0:
            out.append(nf)
            continue
        cx, cy = float(xs.mean()), float(ys.mean())
        # 选最接近质心的不透明像素，改成该帧中颜色距离最大的另一种已有颜色（保持 ≤6 色）
        dist2 = (xs - cx) ** 2 + (ys - cy) ** 2
        k = int(np.argmin(dist2))
        px, py = int(xs[k]), int(ys[k])
        colors = np.unique(nf[alpha > 0][:, :3].reshape(-1, 3), axis=0)
        if len(colors) >= 2:
            src = nf[py, px, :3].astype(np.int32)
            diffs = ((colors.astype(np.int32) - src) ** 2).sum(axis=1)
            dst = colors[int(np.argmax(diffs))]
            x0 = min(max(0, px - 1), W - 2)
            y0 = min(max(0, py - 1), H - 2)
            block = nf[y0 : y0 + 2, x0 : x0 + 2].copy()
            mask = block[..., 3] > 0
            block[mask, :3] = dst
            nf[y0 : y0 + 2, x0 : x0 + 2] = block
        out.append(nf)
    return out


def silent_audio_files(asset_id: str, fps: float, events: list[dict]) -> dict[str, bytes]:
    import wave

    files: dict[str, bytes] = {}
    for sfx in ("cast", "impact", "tail"):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(22050)
            wf.writeframes(b"\x00\x00" * 2205)
        files[f"audio/{sfx}.wav"] = buf.getvalue()
    return files


def prepare_audio(cand: dict) -> tuple[dict | None, dict[str, bytes]]:
    if cand["type"] == "art":
        return None, {}
    override = cand.get("audio_override")
    if override == "missing":
        return None, {}
    if override == "silent":
        files = silent_audio_files(cand["id"], float(cand.get("fps", 24)), cand["spec"].get("events") or [])
        files_meta = []
        for rel, data in files.items():
            files_meta.append({"id": Path(rel).stem, "file": rel, "sha256": sha256_bytes(data), "bytes": len(data), "event": Path(rel).stem, "peak_ms": 0.0, "aligned": False, "asset_id": cand["id"]})
        return {"files": files_meta, "unique": False, "signature_sha256": sha256_bytes(b"".join(sorted(sha256_bytes(d).encode() for d in files.values()))), "count": len(files)}, files
    meta_list, files = build_unique_audio(
        cand["id"],
        seed=int(cand["seed"]),
        element=cand["element"],
        family=cand["effect_family"],
        events=cand["spec"].get("events") or [],
        fps=float(cand.get("fps", 24)),
        variant=int(cand.get("variant", 0)),
    )
    shas = [m["sha256"] for m in meta_list]
    unique = len(set(shas)) == len(shas) and len(files) == 3
    sig = sha256_bytes("|".join(sorted(shas)).encode("utf-8"))
    return {"files": meta_list, "unique": unique, "signature_sha256": sig, "count": len(meta_list), "all_aligned": all(m["aligned"] for m in meta_list)}, files


def finalize_meta(
    cand: dict,
    meta: dict,
    fa: dict,
    audio_info: dict | None,
    sheet_info: dict,
    info_score: float,
) -> dict:
    meta = json.loads(json.dumps(meta, ensure_ascii=False))  # deep copy
    meta["schema_version"] = SCHEMA_VERSION
    meta["dimensions"]["sheet"] = sheet_info
    meta["anchor"] = {
        "x": float(cand["width"]) / 2.0,
        "y": float(cand["height"]) / 2.0,
        "space": "canvas_px",
        "normalized": {"x": 0.5, "y": 0.5},
        "pivot": {"x": float(cand["width"]) / 2.0, "y": float(cand["height"]) / 2.0},
        "align": "center",
    }
    if cand["type"] in ("vfx", "overlay"):
        meta["audio"] = audio_info
    else:
        meta["audio"] = None
    meta["quality"] = {
        "colors": fa.get("colors"),
        "max_frame_colors": fa.get("max_frame_colors"),
        "duplicate_frame_ratio": fa.get("duplicate_frame_ratio"),
        "unique_frames": fa.get("unique_frames"),
        "mean_coverage": fa.get("mean_coverage"),
        "max_coverage": fa.get("max_coverage"),
        "bbox_min_dim": fa.get("bbox_min_dim"),
        "border_touch_pixels_max": fa.get("border_touch_pixels_max"),
        "anchor_drift": fa.get("anchor_drift"),
        "info_score": info_score,
    }
    meta["events"] = [dict(e) for e in (cand["spec"].get("events") or [])]
    meta["preview"] = "preview.png"
    meta["spritesheet"] = "spritesheet.png"
    meta["recipe"] = "recipe.json"
    meta["effect"] = "effect.json"
    meta["created_by"] = "pixelloom-expansion-v2"
    return meta


def write_candidate_dir(
    dest: Path,
    cand: dict,
    frames: list[np.ndarray],
    meta: dict,
    audio_files: dict[str, bytes],
    *,
    sheet_bytes: bytes,
    preview_bytes: bytes,
) -> dict[str, Any]:
    """写入单个资产目录（frames/spritesheet/preview/audio/asset.json/effect.json/recipe.json）。"""
    if dest.exists():
        shutil.rmtree(dest)
    ensure_dir(dest)
    frames_dir = ensure_dir(dest / "frames")
    frame_bytes: list[bytes] = []
    for i, fr in enumerate(frames):
        b = frame_to_png(fr)
        frame_bytes.append(b)
        (frames_dir / f"frame_{i:03d}.png").write_bytes(b)
    (dest / "spritesheet.png").write_bytes(sheet_bytes)
    (dest / "preview.png").write_bytes(preview_bytes)
    for rel, data in audio_files.items():
        p = dest / rel
        ensure_dir(p.parent)
        p.write_bytes(data)
    (dest / "effect.json").write_text(json.dumps(cand["spec"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dest / "recipe.json").write_text(json.dumps(cand["recipe"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dest / "asset.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"frame_bytes": frame_bytes}


def make_contact_sheet(items: list[dict], out_path: Path, *, cols: int = 10, thumb: int = 72, pad: int = 6, label_h: int = 14) -> Path:
    """生成资产总览预览图（items: [{id, preview: Path}]）。"""
    if not items:
        raise ValueError("no items")
    rows = int(math.ceil(len(items) / cols))
    cell_w = thumb + pad
    cell_h = thumb + label_h + pad
    W = cols * cell_w + pad
    H = rows * cell_h + pad
    img = Image.new("RGB", (W, H), (14, 16, 22))
    draw = ImageDraw.Draw(img)
    for idx, it in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * cell_w
        y = pad + r * cell_h
        try:
            with Image.open(it["preview"]) as im:
                im = im.convert("RGBA")
                # 用中间关键帧代表
                fw = it.get("frame_w", im.height)
                crop = im.crop((0, 0, min(fw, im.width), im.height)) if it.get("first_frame_only") else im
                crop.thumbnail((thumb, thumb), Image.NEAREST)
                bg = Image.new("RGBA", (thumb, thumb), (24, 27, 36, 255))
                bg.paste(crop, ((thumb - crop.width) // 2, (thumb - crop.height) // 2), crop)
                img.paste(bg.convert("RGB"), (x, y))
        except Exception:  # noqa: BLE001
            draw.rectangle([x, y, x + thumb, y + thumb], outline=(80, 80, 80))
        draw.text((x, y + thumb + 1), str(it["id"])[:12], fill=(190, 196, 210))
    ensure_dir(out_path.parent)
    img.save(out_path)
    return out_path
