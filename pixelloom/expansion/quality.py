"""质量/去重门禁：精确去重（sha256）、近似去重（dHash + SSIM）、垃圾判定。

阈值集中定义在 THRESHOLDS，报告与文档必须与该表一致。
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .schema import validate_asset_metadata

THRESHOLDS: dict[str, Any] = {
    # 规格硬门槛
    "vfx_frames": [16, 24],
    "art_frames": [6, 12],
    "min_canvas": 64,
    "hero_canvas": [96, 128],
    "max_colors": 6,
    "min_colors": 2,
    # 垃圾判定
    "max_duplicate_frame_ratio": 0.10,
    "max_blank_frame_ratio": 0.0,
    "max_single_color_frame_ratio": 0.20,
    "min_mean_coverage": 0.015,
    "min_max_coverage": 0.04,
    "min_silhouette_bbox_dim": 12,
    "max_border_touch_pixels": 0,
    "anchor_drift_max_art": 0.38,
    "anchor_drift_max_vfx": 0.50,
    "audio_peak_min": 0.02,
    "audio_rms_min": 0.002,
    # 近似去重（汉明距离 ≤5 或 SSIM ≥0.98 判近似重复）
    "near_dup_dhash_hamming": 5,
    "near_dup_ssim": 0.98,
    "near_dup_ssim_with_hash": 0.97,
    "near_dup_prefilter_hamming": 16,
}

JUNK_REASON_LABELS = {
    "E_UNRENDERABLE": "渲染失败/无法渲染",
    "E_ZERO_BYTE": "存在 0 字节文件",
    "E_PLACEHOLDER": "占位符/缺少关键文件",
    "E_METADATA_INVALID": "元数据缺失或 Schema 校验失败",
    "E_BLANK_FRAMES": "空白帧",
    "E_SINGLE_COLOR_FRAME": "单色帧占比过高",
    "E_TOO_FEW_COLORS": "颜色数 <2",
    "E_TOO_MANY_COLORS": "颜色数 >6",
    "E_DUP_FRAMES": "套内重复帧 >10%",
    "E_CLIPPED_OUTLINE": "轮廓/像素被画布裁切",
    "E_ANCHOR_DRIFT": "锚点漂移或锚点越界",
    "E_SILHOUETTE_TOO_SMALL": "有效轮廓面积过小",
    "E_AUDIO_MISSING": "VFX 缺少音效",
    "E_AUDIO_SILENT": "静音音效",
    "E_AUDIO_DUPLICATE": "音频 sha256 复用",
    "E_FRAME_EXACT_DUP": "存在跨资产精确重复帧",
    "E_PREVIEW_EXACT_DUP": "预览/图集/文件精确重复",
    "E_FRAMES_SPEC": "帧数不符合规格",
    "E_CANVAS_SPEC": "尺寸不符合规格",
    "E_NEAR_DUPLICATE": "跨资产近似重复（合并）",
    "E_DUPLICATE_MERGED": "精确重复已合并",
    "E_OVER_QUOTA": "超出试点配额（保留为后备）",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 感知哈希 / SSIM
def _gray32(fr: np.ndarray) -> np.ndarray:
    """RGBA -> 32×32×3 RGB（透明像素按黑底合成），用于颜色感知的 SSIM。"""
    im = Image.fromarray(fr, "RGBA")
    bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
    comp = Image.alpha_composite(bg, im).convert("RGB").resize((32, 32), Image.BOX)
    return np.asarray(comp, dtype=np.float32)


def dhash_rgba(fr: np.ndarray) -> int:
    """64-bit 差值哈希（dHash）：先按非透明轮廓裁切并等比居中归一化到 32×32，再取 9×8 灰度邻差。

    先裁切归一化可避免「黑底 + 小主体」导致不同特效哈希碰撞。
    """
    h, w = fr.shape[:2]
    alpha = fr[..., 3]
    ys, xs = np.where(alpha > 0)
    square = Image.new("L", (32, 32), 0)
    if len(xs) > 0:
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        crop = Image.fromarray(fr[y0:y1, x0:x1], "RGBA")
        bg = Image.new("RGBA", crop.size, (0, 0, 0, 255))
        comp = Image.alpha_composite(bg, crop).convert("L")
        bw, bh = comp.size
        scale = max(1, 30 // max(1, max(bw, bh)))
        nw, nh = max(1, bw * scale), max(1, bh * scale)
        if nw > 30 or nh > 30:
            ratio = 30.0 / max(nw, nh)
            nw, nh = max(1, int(nw * ratio)), max(1, int(nh * ratio))
        comp = comp.resize((nw, nh), Image.NEAREST)
        square.paste(comp, ((32 - nw) // 2, (32 - nh) // 2))
    arr = np.asarray(square.resize((9, 8), Image.BILINEAR), dtype=np.float32)
    bits = (arr[:, 1:] > arr[:, :-1]).flatten()
    out = 0
    for b in bits:
        out = (out << 1) | int(bool(b))
    return out


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


_SSIM_K = 7
_SSIM_N = float(_SSIM_K * _SSIM_K)
_SSIM_C1 = (0.01 * 255) ** 2
_SSIM_C2 = (0.03 * 255) ** 2


def _box_mean(x: np.ndarray) -> np.ndarray:
    """前缀和（积分图）求 7×7 滑窗均值（O(HW)）。"""
    k = _SSIM_K
    pad = np.pad(x.astype(np.float64, copy=False), ((1, 0), (1, 0)), mode="constant")
    cs = np.cumsum(np.cumsum(pad, axis=0), axis=1)
    return (cs[k:, k:] - cs[:-k, k:] - cs[k:, :-k] + cs[:-k, :-k]) / _SSIM_N


def prep_gray32(ga: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """预计算 32×32 RGB 帧的逐窗均值/方差/标准差（形状 3×26×26，float32）。

    供近似重复判定复用，避免每对帧重复做积分图；结果与 ssim_frames 完全一致。
    """
    mus: list[np.ndarray] = []
    vas: list[np.ndarray] = []
    svs: list[np.ndarray] = []
    for ch in range(3):
        ca = ga[..., ch].astype(np.float64, copy=False)
        mu = _box_mean(ca)
        var = np.maximum(0.0, _box_mean(ca * ca) - mu * mu)
        mus.append(mu)
        vas.append(var)
        svs.append(np.sqrt(var))
    return (
        np.stack(mus).astype(np.float32),
        np.stack(vas).astype(np.float32),
        np.stack(svs).astype(np.float32),
    )


def ssim_upper_prep(pa: tuple[np.ndarray, np.ndarray, np.ndarray], pb: tuple[np.ndarray, np.ndarray, np.ndarray]) -> float:
    """SSIM 的严格上界（用 cov ≤ √(var_a·var_b)），仅用于快速预筛，不改变判定结果。"""
    mua, vaa, sva = pa
    mub, vbb, svb = pb
    lum = (2 * mua * mub + _SSIM_C1) / (mua * mua + mub * mub + _SSIM_C1)
    struct = (2 * sva * svb + _SSIM_C2) / (vaa + vbb + _SSIM_C2)
    return float((lum * struct).mean())


def ssim_prepped(ga: np.ndarray, gb: np.ndarray, pa: tuple[np.ndarray, np.ndarray, np.ndarray], pb: tuple[np.ndarray, np.ndarray, np.ndarray]) -> float:
    """与 ssim_frames 同一公式的快速实现（复用预计算逐窗均值/方差）。"""
    mua, vaa, _ = pa
    mub, vbb, _ = pb
    total = 0.0
    for ch in range(3):
        ca = ga[..., ch].astype(np.float64, copy=False)
        cb = gb[..., ch].astype(np.float64, copy=False)
        ma = mua[ch].astype(np.float64)
        mb = mub[ch].astype(np.float64)
        va = vaa[ch].astype(np.float64)
        vb = vbb[ch].astype(np.float64)
        cov = _box_mean(ca * cb) - ma * mb
        sm = ((2 * ma * mb + _SSIM_C1) * (2 * cov + _SSIM_C2)) / ((ma * ma + mb * mb + _SSIM_C1) * (va + vb + _SSIM_C2))
        total += float(sm.mean())
    return float(total / 3.0)


def ssim_frames(a: np.ndarray, b: np.ndarray) -> float:
    """RGBA 帧的彩色 SSIM（32×32 RGB，alpha 合成黑底，7×7 均匀窗，逐通道均值）。"""
    ga, gb = _gray32(a), _gray32(b)
    if ga.shape != gb.shape:
        return 0.0
    return ssim_prepped(ga, gb, prep_gray32(ga), prep_gray32(gb))


def keyframe_indices(n: int, impact: int | None = None) -> list[int]:
    if n <= 0:
        return []
    if n == 1:
        return [0]
    pts = [0, n // 3, (2 * n) // 3, n - 1]
    if impact is not None and 0 <= impact < n:
        pts.append(impact)
    return sorted(dict.fromkeys(pts))


def frame_signature(frames: list[np.ndarray], impact: int | None = None) -> dict:
    idxs = keyframe_indices(len(frames), impact)
    grays = [_gray32(frames[i]) for i in idxs]
    return {
        "indices": idxs,
        "dhash": [dhash_rgba(frames[i]) for i in idxs],
        "grays": grays,
        "preps": [prep_gray32(g) for g in grays],
    }


def asset_similarity(sig_a: dict, sig_b: dict) -> dict:
    """比较两个资产的近似度：任一关键帧 dHash 汉明 ≤5 且 SSIM ≥0.97，或 SSIM ≥0.98 判近似重复。

    加速：dHash 先预筛（汉明 ≤16），像素平均绝对差做二次预筛（≤48），
    SSIM 前再用逐窗方差上界（cov ≤ √(va·vb)）跳过明显不相似的帧对；
    上界是严格上界，因此判定结果与逐帧精确 SSIM 完全一致。
    """
    best_h = 64
    best_s = 0.0
    ha, hb = sig_a.get("dhash") or [], sig_b.get("dhash") or []
    ga, gb = sig_a.get("grays") or [], sig_b.get("grays") or []
    pa_list = sig_a.get("preps")
    pb_list = sig_b.get("preps")
    prefilter_h = THRESHOLDS["near_dup_prefilter_hamming"]
    ub_min = THRESHOLDS["near_dup_ssim_with_hash"] - 1e-3
    for i in range(min(len(ha), len(hb))):
        h = (ha[i] ^ hb[i]).bit_count()
        if h < best_h:
            best_h = h
        if h <= prefilter_h:
            # 先做灰度差快速预筛（SSIM ≥0.97 要求像素值高度接近），再计算精确 SSIM
            if float(np.abs(ga[i] - gb[i]).mean()) <= 48.0:
                pa = pa_list[i] if pa_list else prep_gray32(ga[i])
                pb = pb_list[i] if pb_list else prep_gray32(gb[i])
                if ssim_upper_prep(pa, pb) >= ub_min:
                    s = ssim_prepped(ga[i], gb[i], pa, pb)
                    if s > best_s:
                        best_s = s
    near = (best_h <= THRESHOLDS["near_dup_dhash_hamming"] and best_s >= THRESHOLDS["near_dup_ssim_with_hash"]) or best_s >= THRESHOLDS["near_dup_ssim"]
    return {
        "min_hamming": best_h,
        "max_ssim": round(best_s, 4),
        "near_dup": bool(near),
    }


def count_near_pairs(sigs: list[dict]) -> tuple[int, int]:
    """全量复核：返回 (near_pairs, total_pairs)，语义与 asset_similarity 完全一致但内联加速。"""
    prefilter_h = THRESHOLDS["near_dup_prefilter_hamming"]
    h_hash = THRESHOLDS["near_dup_dhash_hamming"]
    s_with = THRESHOLDS["near_dup_ssim_with_hash"]
    s_full = THRESHOLDS["near_dup_ssim"]
    ub_min = s_with - 1e-3
    n = len(sigs)
    near_pairs = 0
    for i in range(n):
        a = sigs[i]
        ha = a.get("dhash") or []
        ga = a.get("grays") or []
        pa_list = a.get("preps")
        for j in range(i):
            b = sigs[j]
            hb = b.get("dhash") or []
            gb = b.get("grays") or []
            pb_list = b.get("preps")
            best_h = 64
            best_s = 0.0
            ln = min(len(ha), len(hb))
            for k in range(ln):
                h = (ha[k] ^ hb[k]).bit_count()
                if h < best_h:
                    best_h = h
                if h <= prefilter_h:
                    if float(np.abs(ga[k] - gb[k]).mean()) <= 48.0:
                        pa = pa_list[k] if pa_list else prep_gray32(ga[k])
                        pb = pb_list[k] if pb_list else prep_gray32(gb[k])
                        if ssim_upper_prep(pa, pb) >= ub_min:
                            s = ssim_prepped(ga[k], gb[k], pa, pb)
                            if s > best_s:
                                best_s = s
            if (best_h <= h_hash and best_s >= s_with) or best_s >= s_full:
                near_pairs += 1
    total = n * (n - 1) // 2
    return near_pairs, total


def _gray_to_rgba(gray: np.ndarray) -> np.ndarray:
    # ssim_frames 读取 32×32×3 RGB；转成 RGBA 以复用同一路径
    g = np.clip(gray, 0, 255).astype(np.uint8)
    if g.ndim == 2:
        g = np.dstack([g, g, g])
    return np.dstack([g[..., 0], g[..., 1], g[..., 2], np.full(g.shape[:2], 255, np.uint8)])


# ---------------------------------------------------------------- 候选指标
def analyze_frames(frames: list[np.ndarray], *, anchor: dict | None = None, target: str = "environment") -> dict:
    n = len(frames)
    if n == 0:
        return {"frames": 0, "empty": True}
    H, W = frames[0].shape[:2]
    frame_hashes: list[str] = []
    colors: set[tuple[int, int, int]] = set()
    max_frame_colors = 0
    blank = 0
    single_color = 0
    covs: list[float] = []
    border_pixels_max = 0
    bbox_min_dim = min(W, H)
    centroids: list[tuple[float, float]] = []
    for fr in frames:
        frame_hashes.append(sha256_bytes(fr.tobytes()))
        alpha = fr[..., 3]
        opaque = alpha > 0
        cov = float(opaque.mean())
        covs.append(cov)
        if not opaque.any():
            blank += 1
            continue
        op_rgb = fr[..., :3][opaque]
        uniq = np.unique(op_rgb.reshape(-1, 3), axis=0)
        max_frame_colors = max(max_frame_colors, int(len(uniq)))
        if len(uniq) == 1:
            single_color += 1
        for row in uniq:
            colors.add((int(row[0]), int(row[1]), int(row[2])))
        ys, xs = np.where(opaque)
        bbox_min_dim = min(bbox_min_dim, int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
        centroids.append((float(xs.mean()), float(ys.mean())))
        border = int(opaque[0, :].sum() + opaque[-1, :].sum() + opaque[:, 0].sum() + opaque[:, -1].sum())
        # 角落被重复统计时去掉重复角点计数误差（仅用于判断是否触碰边框）
        if border > 0:
            corners = int(opaque[0, 0]) + int(opaque[0, -1]) + int(opaque[-1, 0]) + int(opaque[-1, -1])
            border -= corners
        border_pixels_max = max(border_pixels_max, border)
    unique_hashes = len(set(frame_hashes))
    dup_ratio = round((n - unique_hashes) / max(1, n), 4)
    mean_cov = float(sum(covs) / q if (q := max(1, len(covs))) else 0.0)
    max_cov = float(max(covs) if covs else 0.0)
    cx = sum(c[0] for c in centroids) / max(1, len(centroids))
    cy = sum(c[1] for c in centroids) / max(1, len(centroids))
    anchor_xy = (float((anchor or {}).get("x", W / 2)), float((anchor or {}).get("y", H / 2)))
    drift = math.hypot(cx - anchor_xy[0], cy - anchor_xy[1]) / max(1, min(W, H))
    return {
        "frames": n,
        "width": W,
        "height": H,
        "frame_hashes": frame_hashes,
        "unique_frames": unique_hashes,
        "duplicate_frame_ratio": dup_ratio,
        "colors": len(colors),
        "max_frame_colors": max_frame_colors,
        "blank_frames": blank,
        "blank_ratio": round(blank / n, 4),
        "single_color_frames": single_color,
        "single_color_ratio": round(single_color / n, 4),
        "mean_coverage": round(mean_cov, 4),
        "max_coverage": round(max_cov, 4),
        "bbox_min_dim": int(bbox_min_dim),
        "border_touch_pixels_max": int(border_pixels_max),
        "centroid": [round(cx, 2), round(cy, 2)],
        "anchor_drift": round(drift, 4),
        "anchor": {"x": anchor_xy[0], "y": anchor_xy[1]},
        "target": target,
    }


def analyze_audio(audio_files: dict[str, bytes] | list[Path]) -> dict:
    """audio_files: {rel: bytes} 或路径列表；返回峰值/RMS/sha256。"""
    items = []
    seq = audio_files.items() if isinstance(audio_files, dict) else [(p.name, Path(p).read_bytes()) for p in audio_files]
    for rel, data in seq:
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
                sw = wf.getsampwidth()
                if sw == 2:
                    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                else:
                    pcm = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 128.0 - 1.0
            peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
            rms = float(np.sqrt(np.mean(np.square(pcm)))) if pcm.size else 0.0
        except Exception:  # noqa: BLE001
            peak, rms = 0.0, 0.0
        items.append({"file": rel, "bytes": len(data), "sha256": sha256_bytes(data), "peak": round(peak, 4), "rms": round(rms, 5)})
    return {"files": items, "count": len(items)}


# ---------------------------------------------------------------- 单候选门禁
def check_junk(metrics: dict, *, domain: str, hero: bool, meta: dict | None = None) -> list[dict]:
    """返回不合格原因列表（空 = 通过）。"""
    reasons: list[dict] = []
    T = THRESHOLDS

    def add(code: str, detail: str) -> None:
        reasons.append({"code": code, "label": JUNK_REASON_LABELS.get(code, code), "detail": detail})

    f = metrics.get("frames_analysis") or {}
    if metrics.get("render_error"):
        add("E_UNRENDERABLE", str(metrics["render_error"]))
        return reasons
    if not f or f.get("frames", 0) == 0:
        add("E_PLACEHOLDER", "没有渲染出任何帧")
        return reasons
    n = int(f.get("frames", 0))
    W, H = int(f.get("width", 0)), int(f.get("height", 0))
    if min(W, H) < T["min_canvas"]:
        add("E_CANVAS_SPEC", f"画布 {W}×{H} < {T['min_canvas']}×{T['min_canvas']}")
    if hero and not ({W, H} & set(T["hero_canvas"])):
        add("E_CANVAS_SPEC", f"hero 画布 {W}×{H} 不是 96/128")
    if domain == "art":
        lo, hi = T["art_frames"]
    else:
        lo, hi = T["vfx_frames"]
    if not (lo <= n <= hi):
        add("E_FRAMES_SPEC", f"{n} 帧不在 [{lo},{hi}]")
    if f.get("colors", 0) > T["max_colors"]:
        add("E_TOO_MANY_COLORS", f"{f.get('colors')} 色 > {T['max_colors']}")
    if f.get("colors", 0) < T["min_colors"]:
        add("E_TOO_FEW_COLORS", f"仅 {f.get('colors')} 色 < 2")
    if f.get("duplicate_frame_ratio", 0) > T["max_duplicate_frame_ratio"]:
        add("E_DUP_FRAMES", f"套内重复帧率 {f.get('duplicate_frame_ratio')} > {T['max_duplicate_frame_ratio']}")
    if f.get("blank_ratio", 0) > T["max_blank_frame_ratio"]:
        add("E_BLANK_FRAMES", f"{f.get('blank_frames')} 帧空白")
    if f.get("single_color_ratio", 0) > T["max_single_color_frame_ratio"]:
        add("E_SINGLE_COLOR_FRAME", f"单色帧占比 {f.get('single_color_ratio')} > {T['max_single_color_frame_ratio']}")
    if f.get("mean_coverage", 0) < T["min_mean_coverage"] or f.get("max_coverage", 0) < T["min_max_coverage"] or f.get("bbox_min_dim", 0) < T["min_silhouette_bbox_dim"]:
        add(
            "E_SILHOUETTE_TOO_SMALL",
            f"mean_cov={f.get('mean_coverage')} max_cov={f.get('max_coverage')} bbox_min={f.get('bbox_min_dim')}px",
        )
    # screen 类整屏特效（闪白/暗角）允许铺满画布，不做裁切判定
    if f.get("target") != "screen" and f.get("border_touch_pixels_max", 0) > T["max_border_touch_pixels"]:
        add("E_CLIPPED_OUTLINE", f"有 {f.get('border_touch_pixels_max')} 个像素触达画布边缘（轮廓被裁）")
    drift = float(f.get("anchor_drift", 0))
    limit = T["anchor_drift_max_art"] if domain == "art" else T["anchor_drift_max_vfx"]
    anchor = f.get("anchor") or {}
    if drift > limit:
        add("E_ANCHOR_DRIFT", f"视觉质心距声明锚点 {drift:.3f}×min(W,H) > {limit}")
    if anchor and (anchor["x"] < 0 or anchor["y"] < 0 or anchor["x"] > W or anchor["y"] > H):
        add("E_ANCHOR_DRIFT", "声明锚点越界")
    # 音频
    if domain != "art":
        audio = metrics.get("audio_analysis") or {}
        if not audio.get("count"):
            add("E_AUDIO_MISSING", "VFX 没有音频文件")
        else:
            for item in audio.get("files", []):
                if item.get("peak", 0) < T["audio_peak_min"] or item.get("rms", 0) < T["audio_rms_min"]:
                    add("E_AUDIO_SILENT", f"{item['file']} peak={item.get('peak')} rms={item.get('rms')}")
                    break
                if item.get("bytes", 0) <= 0:
                    add("E_ZERO_BYTE", f"{item['file']} 为 0 字节")
                    break
    # 文件/占位符
    if metrics.get("zero_byte_files"):
        add("E_ZERO_BYTE", f"0 字节文件：{metrics['zero_byte_files']}")
    if metrics.get("missing_files"):
        add("E_PLACEHOLDER", f"缺少关键文件：{metrics['missing_files']}")
    if meta is not None:
        errs = validate_asset_metadata(meta)
        if errs:
            add("E_METADATA_INVALID", "; ".join(errs[:4]))
    return reasons


def check_audio_exact_duplicates(candidates: list[dict]) -> dict:
    """审计候选音频 sha256 复用；返回 {sha: [ids]} 仅冲突项。"""
    seen: dict[str, list[str]] = {}
    for c in candidates:
        for item in ((c.get("metrics") or {}).get("audio_analysis") or {}).get("files", []):
            seen.setdefault(item["sha256"], []).append(c["id"])
    return {k: v for k, v in seen.items() if len(v) > 1}


def info_score(f: dict) -> float:
    """信息量评分：覆盖率 × 颜色多样性 × 唯一帧率 × 轮廓尺寸；用于近似重复时保留信息量最高者。"""
    cov = float(f.get("mean_coverage") or 0.0)
    colors = float(f.get("colors") or 0)
    uniq = 1.0 - float(f.get("duplicate_frame_ratio") or 0.0)
    bbox = min(1.0, float(f.get("bbox_min_dim") or 0) / 48.0)
    return round(cov * colors * uniq * bbox * 1000.0, 4)


def summarize_reasons(rejected: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in rejected:
        for r in item.get("reasons") or []:
            code = r.get("code", "UNKNOWN")
            counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
