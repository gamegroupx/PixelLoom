"""缓动曲线、脉冲曲线与关键帧插值（全部白名单命名，无表达式）。"""
from __future__ import annotations

import math
from typing import Any

import numpy as np


def clamp01(t: Any):
    if isinstance(t, np.ndarray):
        return np.clip(t, 0.0, 1.0)
    return max(0.0, min(1.0, float(t)))


def ease(name: str | None, t: Any):
    t = clamp01(t)
    if name in (None, "", "linear"):
        return t
    if name == "hold":
        return 0.0 if float(np.asarray(t).reshape(-1)[0] if isinstance(t, np.ndarray) else t) < 1.0 else 1.0
    if name == "ease_in_quad":
        return t * t
    if name == "ease_out_quad":
        return 1.0 - (1.0 - t) ** 2
    if name == "ease_out_cubic":
        return 1.0 - (1.0 - t) ** 3
    if name == "ease_out_expo":
        if isinstance(t, np.ndarray):
            return 1.0 - np.power(2.0, -10.0 * t)
        return 1.0 if t >= 1.0 else 1.0 - 2.0 ** (-10.0 * t)
    if name == "ease_in_out_sine":
        return 0.5 - 0.5 * np.cos(np.pi * t)
    if name == "elastic_out":
        if isinstance(t, np.ndarray):
            return 1.0 + np.power(2.0, -10.0 * t) * np.sin((t * 10.0 - 0.75) * (2.0 * math.pi / 3.0))
        if t <= 0 or t >= 1:
            return float(t >= 1)
        return 1.0 + 2.0 ** (-10.0 * t) * math.sin((t * 10.0 - 0.75) * (2.0 * math.pi / 3.0))
    if name == "bounce_out":
        n1, d1 = 7.5625, 2.75
        if isinstance(t, np.ndarray):
            x = t
            out = n1 * x * x
            x2 = x - 1.5 / d1
            out = np.where(x > 2.5 / d1, n1 * x2 * x2 + 0.984375, out)
            x2 = x - 2.25 / d1
            out = np.where(x > 2.25 / d1, n1 * x2 * x2 + 0.9375, out)
            x2 = x - 2.625 / d1
            out = np.where(x > 1.5 / d1, n1 * x2 * x2 + 0.75, out)
            return out
        if t < 1 / d1:
            return n1 * t * t
        if t < 2 / d1:
            t -= 1.5 / d1
            return n1 * t * t + 0.75
        if t < 2.5 / d1:
            t -= 2.25 / d1
            return n1 * t * t + 0.9375
        t -= 2.625 / d1
        return n1 * t * t + 0.984375
    return t


def pulse(name: str | None, p: float) -> float:
    p = max(0.0, min(1.0, float(p)))
    if name in (None, "", "steady"):
        return 1.0
    if name == "ease_out_quad":
        return (1.0 - p) ** 2
    if name == "ease_in_out_sine":
        return 0.5 - 0.5 * math.cos(2.0 * math.pi * p)
    if name == "pulse":
        return 0.65 + 0.35 * math.sin(2.0 * math.pi * 3.0 * p)
    return 1.0


def eval_opacity(opacity: Any, local_frame: int) -> float:
    """opacity 支持数字或 [[frame, value], ...] 关键帧（帧号局部，线性插值、端点钳制）。"""
    if isinstance(opacity, (int, float)) and not isinstance(opacity, bool):
        return max(0.0, min(1.0, float(opacity)))
    if not isinstance(opacity, list) or not opacity:
        return 1.0
    pairs = []
    for pair in opacity:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            try:
                pairs.append((float(pair[0]), float(pair[1])))
            except (TypeError, ValueError):
                continue
    if not pairs:
        return 1.0
    pairs.sort(key=lambda kv: kv[0])
    if local_frame <= pairs[0][0]:
        return max(0.0, min(1.0, pairs[0][1]))
    if local_frame >= pairs[-1][0]:
        return max(0.0, min(1.0, pairs[-1][1]))
    for (f0, v0), (f1, v1) in zip(pairs, pairs[1:]):
        if f0 <= local_frame <= f1:
            if f1 == f0:
                return max(0.0, min(1.0, v1))
            ratio = (local_frame - f0) / (f1 - f0)
            return max(0.0, min(1.0, v0 + (v1 - v0) * ratio))
    return 1.0


def as_ab(value: Any, default_a: float = 1.0, default_b: float = 1.0) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return float(value[0]), float(value[1])
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), float(value)
    return default_a, default_b
