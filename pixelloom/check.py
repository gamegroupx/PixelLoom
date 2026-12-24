"""特效质量门禁（check）。

吸收 patch-gg/pixelfx（MIT）check 工具的质量检查思路，独立用 Python 实现：
校验结构/语义 → 渲染 → 检查确定性、边缘溢出、循环接缝、色数/空帧/过曝、性能预算、
元信息完整性与动作时序（act）合理性，输出结构化 checks / warnings / errors / stats。

不包含任何上游 JavaScript 源码。
"""
from __future__ import annotations

import hashlib
import time
from typing import Any

import numpy as np

from .act import MAX_HITSTOP_MS, build_act
from .compose import lint_frames
from .render.pipeline import frame_stats, render_frames
from .spec import validate_spec

SLOW_MS_PER_FRAME = 80.0
SLOW_TOTAL_MS = 4000.0
LOOP_SEAM_MIN_WARN = 12
EDGE_MIN_WARN = 1


def _diag(path: str, code: str, message: str, hint: str = "") -> dict:
    return {"path": path, "code": code, "message": message, "hint": hint}


def _check(check_id: str, status: str, message: str, **extra) -> dict:
    out = {"id": check_id, "status": status, "message": message}
    out.update(extra)
    return out


def _hash_frames(frames: list[np.ndarray]) -> str:
    h = hashlib.sha256()
    for fr in frames:
        h.update(np.ascontiguousarray(fr).tobytes())
    return h.hexdigest()


def _border_mask(h: int, w: int) -> np.ndarray:
    mask = np.zeros((h, w), dtype=bool)
    mask[0, :] = True
    mask[-1, :] = True
    mask[:, 0] = True
    mask[:, -1] = True
    return mask


def _edge_stats(frames: list[np.ndarray]) -> tuple[int, int]:
    """返回 (单帧最多边缘不透明像素数, 触边帧数)。"""
    if not frames:
        return 0, 0
    h, w = frames[0].shape[:2]
    border = _border_mask(h, w)
    max_edge = 0
    frames_with_edge = 0
    for fr in frames:
        n = int(np.count_nonzero((fr[..., 3] > 0) & border))
        if n > 0:
            frames_with_edge += 1
        if n > max_edge:
            max_edge = n
    return max_edge, frames_with_edge


def _diff_pixels(a: np.ndarray, b: np.ndarray) -> int:
    return int(np.count_nonzero(np.any(a != b, axis=-1)))


def _dedup_warnings(warnings: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    out: list[dict] = []
    for w in warnings:
        key = (w.get("code"), w.get("path"), w.get("message"))
        if key in seen:
            continue
        seen.add(key)
        out.append(w)
    return out


def _act_check(act: dict, frames: int, existing_warnings: list[dict]) -> tuple[dict, list[dict]]:
    warnings: list[dict] = []
    hits = act.get("hits") or []
    if not hits:
        msg = f"无命中事件（windup={act.get('windup_frames', 0)}f / recovery={act.get('recovery_frames', 0)}f）"
        return _check("act", "ok", msg, hits=0), warnings
    has_freeze_warn = any(w.get("code") == "W_SEM_ACT_FREEZE_LONG" for w in existing_warnings)
    bad_range = False
    long_freeze = False
    prev = -1
    for i, h in enumerate(hits):
        f = int(h.get("frame", 0))
        if f < 0 or f >= frames:
            bad_range = True
        if prev > f:
            bad_range = True
        prev = f
        if int(h.get("freeze_ms", 0)) > MAX_HITSTOP_MS:
            long_freeze = True
            if not has_freeze_warn:
                warnings.append(
                    _diag(
                        f"/act/hits/{i}/freeze_ms",
                        "W_CHECK_ACT_FREEZE_LONG",
                        f"命中停顿 {h.get('freeze_ms')}ms 超过 {MAX_HITSTOP_MS}ms",
                        "超过 0.3s 容易读成掉帧/卡顿，建议缩短停顿并延长收招",
                    )
                )
    if bad_range:
        msg = f"{len(hits)} 个命中帧超出总帧数或顺序错误（frames={frames}）"
        return _check("act", "error", msg, hits=len(hits)), warnings
    if long_freeze:
        msg = f"{len(hits)} 次命中，存在超长命中停顿（上限 {MAX_HITSTOP_MS}ms）"
        return _check("act", "warn", msg, hits=len(hits)), warnings
    msg = f"{len(hits)} 次命中 @ {act.get('hit_frames')}；windup={act.get('windup_frames', 0)}f recovery={act.get('recovery_frames', 0)}f"
    return _check("act", "ok", msg, hits=len(hits)), warnings


def check_spec(
    raw: Any,
    *,
    palettes: dict[str, dict] | None = None,
    settings=None,
    local_resolver=None,
    check_determinism: bool = True,
) -> dict:
    """检查一个 EffectSpec / Recipe 组合结果。返回结构化检查报告。"""
    if palettes is None:
        if settings is not None:
            from .palettes import load_palettes_for

            palettes = load_palettes_for(settings)
        else:
            from .palettes import load_palettes

            palettes = load_palettes()

    result = validate_spec(raw, palettes=palettes, settings=settings)
    normalized = result.get("spec")
    spec_hash = result.get("spec_hash", "")
    errors: list[dict] = list(result.get("errors", []))
    warnings: list[dict] = list(result.get("warnings", []))
    checks: list[dict] = []

    effect = {}
    act = None
    if isinstance(normalized, dict):
        timing = normalized.get("timing") or {}
        effect = {
            "name": normalized.get("name", ""),
            "title": normalized.get("title", ""),
            "kind": normalized.get("kind", ""),
            "pattern": normalized.get("pattern", ""),
            "frames": int(timing.get("frames", 0) or 0),
            "fps": timing.get("fps", 24),
            "loop": bool(timing.get("loop", False)),
        }
        act = normalized.get("act") or build_act(normalized)

    if isinstance(normalized, dict) and (str(normalized.get("kind", "")).startswith("art.") or normalized.get("domain") == "art"):
        err = _diag("/kind", "E_KIND", "check_spec 仅检查特效 spec；美术资产请通过 check_effect_service（pixelloom check <art_recipe_id>）执行美术校验", "改用 pixelloom check <art_recipe_id> 或 render_art")
        return {
            "ok": False,
            "spec_hash": spec_hash,
            "effect": effect,
            "act": None,
            "checks": [_check("kind", "error", err["message"])],
            "errors": [err],
            "warnings": [],
            "stats": None,
        }

    if errors or not isinstance(normalized, dict):
        checks.append(_check("validate", "error", f"{len(errors)} 项结构/语义错误"))
        return {
            "ok": False,
            "spec_hash": spec_hash,
            "effect": effect,
            "act": act,
            "checks": checks,
            "errors": errors,
            "warnings": _dedup_warnings(warnings),
            "stats": None,
        }
    checks.append(_check("validate", "ok", "结构/语义校验通过"))

    # 渲染 + 计时
    t0 = time.perf_counter()
    try:
        frames = render_frames(normalized, palettes, local_resolver=local_resolver)
    except Exception as exc:  # noqa: BLE001
        err = _diag("", "E_CHECK_RENDER", f"渲染失败：{exc.__class__.__name__}: {exc}", "检查原子参数、用户素材引用或调色板")
        errors.append(err)
        checks.append(_check("render", "error", err["message"]))
        return {
            "ok": False,
            "spec_hash": spec_hash,
            "effect": effect,
            "act": act,
            "checks": checks,
            "errors": errors,
            "warnings": _dedup_warnings(warnings),
            "stats": None,
        }
    render_ms = (time.perf_counter() - t0) * 1000.0
    n_frames = len(frames)
    ms_per_frame = render_ms / max(1, n_frames)
    stats = frame_stats(frames)

    # 既有 lint（空帧/过曝/覆盖率/色数）
    for w in lint_frames(frames, normalized):
        warnings.append(w)

    # 确定性：同输入二次渲染逐字节一致
    deterministic = True
    if check_determinism:
        t1 = time.perf_counter()
        frames2 = render_frames(normalized, palettes, local_resolver=local_resolver)
        second_ms = (time.perf_counter() - t1) * 1000.0
        deterministic = _hash_frames(frames) == _hash_frames(frames2)
        if not deterministic:
            errors.append(_diag("", "E_CHECK_NONDETERMINISTIC", "同一 spec 两次渲染像素不一致", "检查是否使用了未受 seed 控制的随机源或外部可变素材"))
        checks.append(
            _check(
                "determinism",
                "ok" if deterministic else "error",
                f"二次渲染逐字节一致（{second_ms:.1f}ms）" if deterministic else "二次渲染结果不一致",
            )
        )
    else:
        checks.append(_check("determinism", "ok", "已跳过确定性复渲染"))

    # 边缘溢出（像素触及画布边界，可能被裁切）
    edge_max, edge_frames = _edge_stats(frames)
    if edge_max >= EDGE_MIN_WARN:
        warnings.append(
            _diag(
                "/canvas",
                "W_CHECK_EDGE",
                f"{edge_frames}/{n_frames} 帧有像素触及画布边缘（最多 {edge_max} 像素/帧），可能被裁切",
                "增大 canvas 或把 origin/半径往内收，留出 1–2px 安全边",
            )
        )
        checks.append(_check("edge", "warn", f"{edge_frames} 帧触边，最多 {edge_max} 像素/帧"))
    else:
        checks.append(_check("edge", "ok", "无边缘溢出"))

    # 循环接缝（仅 loop 效果）
    loop_seam = None
    loop_max_adj = None
    if normalized["timing"].get("loop") and n_frames >= 2:
        loop_seam = _diff_pixels(frames[-1], frames[0])
        adj = max(_diff_pixels(frames[i], frames[i + 1]) for i in range(n_frames - 1))
        loop_max_adj = adj
        threshold = max(LOOP_SEAM_MIN_WARN, int(adj * 1.5) + 1)
        if loop_seam > threshold:
            warnings.append(
                _diag(
                    "/timing/loop",
                    "W_CHECK_LOOP_SEAM",
                    f"循环接缝首尾相差 {loop_seam} 像素（相邻帧最大 {adj}），衔接可能跳变",
                    "让首尾帧的透明度/形态闭合，或改用 ease_in_out/pulse 等周期曲线",
                )
            )
            checks.append(_check("loop_seam", "warn", f"接缝 {loop_seam} 像素 > 阈值 {threshold}（相邻最大 {adj}）", seam_pixels=loop_seam, max_adjacent=adj, threshold=threshold))
        else:
            checks.append(_check("loop_seam", "ok", f"接缝 {loop_seam} 像素（相邻最大 {adj}）", seam_pixels=loop_seam, max_adjacent=adj, threshold=threshold))
    else:
        checks.append(_check("loop_seam", "ok", "非循环特效，跳过接缝检查"))

    # 帧/色彩
    empty = int(stats.get("empty_frames", 0))
    over = float(stats.get("overexposed_ratio", 0.0))
    if empty > 0 or over > 0:
        checks.append(_check("frames", "warn", f"空帧 {empty}/{n_frames}，过曝帧比例 {over:.2f}"))
    else:
        checks.append(_check("frames", "ok", f"{n_frames} 帧无空帧、无过曝"))
    colors = int(stats.get("colors", 0))
    max_frame_colors = int(stats.get("max_frame_colors", 0))
    if colors > 6 or max_frame_colors > 6:
        checks.append(_check("colors", "warn", f"整段 {colors} 色 / 单帧最多 {max_frame_colors} 色，超出 ≤6 色规格"))
    else:
        checks.append(_check("colors", "ok", f"单帧最多 {max_frame_colors} 色（≤6）"))

    # 性能预算
    slow = ms_per_frame > SLOW_MS_PER_FRAME or render_ms > SLOW_TOTAL_MS
    perf_msg = f"{ms_per_frame:.1f} ms/帧，共 {render_ms:.0f} ms / {n_frames} 帧"
    if slow:
        warnings.append(
            _diag(
                "",
                "W_CHECK_SLOW",
                f"渲染偏慢：{perf_msg}",
                f"减少粒子数/图层数或降低画布尺寸（预算 {SLOW_MS_PER_FRAME:.0f} ms/帧）",
            )
        )
        checks.append(_check("performance", "warn", perf_msg))
    else:
        checks.append(_check("performance", "ok", perf_msg))

    # 元信息完整性
    meta_missing = []
    if not str(normalized.get("description", "")).strip():
        meta_missing.append("description")
    if not normalized.get("tags"):
        meta_missing.append("tags")
    if not normalized.get("title"):
        meta_missing.append("title")
    if meta_missing:
        warnings.append(
            _diag("", "W_CHECK_META", f"缺少元信息字段：{', '.join(meta_missing)}", "补齐 title/description/tags 便于素材库检索与团队协作")
        )
        checks.append(_check("meta", "warn", f"缺少 {', '.join(meta_missing)}"))
    else:
        checks.append(_check("meta", "ok", "title/description/tags 完整"))

    # 动作时序
    act_result, act_warnings = _act_check(act or {}, n_frames, warnings)
    warnings.extend(act_warnings)
    if act_result["status"] == "error":
        errors.append(_diag("/act/hits", "E_CHECK_ACT_RANGE", act_result["message"], "命中帧需落在 0..frames-1 且升序"))
    checks.append(act_result)

    stats_out = {
        "frames": n_frames,
        "fps": effect.get("fps"),
        "render_ms": round(render_ms, 2),
        "ms_per_frame": round(ms_per_frame, 2),
        "colors": colors,
        "max_frame_colors": max_frame_colors,
        "empty_frames": empty,
        "overexposed_ratio": over,
        "max_coverage": stats.get("max_coverage", 0.0),
        "mean_coverage": stats.get("mean_coverage", 0.0),
        "edge_pixels_max": edge_max,
        "edge_frames": edge_frames,
        "loop_seam": loop_seam,
        "loop_seam_max_adjacent": loop_max_adj,
        "deterministic": deterministic,
        "bytes": int(sum(fr.nbytes for fr in frames)),
    }
    return {
        "ok": not errors,
        "spec_hash": spec_hash,
        "effect": effect,
        "act": act,
        "checks": checks,
        "errors": errors,
        "warnings": _dedup_warnings(warnings),
        "stats": stats_out,
    }
