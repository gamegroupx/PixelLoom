"""动作时序（Act）数据层。

从 EffectSpec 的 events / engine_hints / anchors 派生引擎可直接消费的动作时序：
- windup_frames / recovery_frames：起手与收招帧（含毫秒换算）
- hits：命中帧、命中停顿（freeze_ms）、震屏时长/幅度、击退像素、目标标记
- targets / on_body：受击目标点与是否作用于身体
也接受 spec.act 显式覆盖部分字段（windup_frames / recovery_frames / on_body / targets / hits）。

设计参考 patch-gg/pixelfx（MIT）的 act 时序模型，本模块为独立 Python 实现，
不包含任何上游 JavaScript 源码或素材。
"""
from __future__ import annotations

from typing import Any

MAX_HITSTOP_MS = 300
DEFAULT_SHAKE_MS_MIN = 80

# 显式覆盖可写入的键
ACT_OVERRIDE_KEYS = ("windup_frames", "recovery_frames", "on_body", "targets", "hits")
# 派生结果的全部键（校验时允许出现，保证规范化后的 spec 再次校验/规范化幂等）
ACT_DERIVED_KEYS = (
    "fps",
    "total_frames",
    "duration_ms",
    "loop",
    "windup_frames",
    "windup_ms",
    "recovery_frames",
    "recovery_ms",
    "hit_frames",
    "hits",
    "on_body",
    "targets",
    "phases",
)
ACT_ALLOWED_KEYS = tuple(dict.fromkeys(ACT_OVERRIDE_KEYS + ACT_DERIVED_KEYS))
ACT_HIT_KEYS = ("frame", "t_ms", "freeze_ms", "shake_ms", "shake_px", "push_px", "target")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _round1(v: float) -> float:
    return round(float(v) + 1e-9, 1)


def _num_norm(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else round(v, 6)
    return v


def _int_of(v: Any, default: int = 0) -> int:
    if _is_int(v):
        return int(v)
    if _is_num(v):
        return int(round(float(v)))
    return default


def _first_event(events: Any, name: str) -> int | None:
    if not isinstance(events, list):
        return None
    for ev in events:
        if isinstance(ev, dict) and ev.get("name") == name and _is_num(ev.get("frame")):
            return int(ev["frame"])
    return None


def _clean_targets(raw: Any) -> list[dict] | None:
    if not isinstance(raw, list):
        return None
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if _is_num(item.get("x")) and _is_num(item.get("y")):
            out.append({"x": _num_norm(float(item["x"])), "y": _num_norm(float(item["y"]))})
    return out


def clean_act_override(raw: Any) -> dict:
    """从 spec.act 中提取显式覆盖字段（忽略派生字段，保证 normalize 幂等）。"""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("windup_frames", "recovery_frames"):
        if key in raw and _is_num(raw[key]):
            out[key] = max(0, _int_of(raw[key]))
    if isinstance(raw.get("on_body"), bool):
        out["on_body"] = bool(raw["on_body"])
    targets = _clean_targets(raw.get("targets"))
    if targets is not None and ("targets" in raw):
        out["targets"] = targets
    hits_raw = raw.get("hits")
    if isinstance(hits_raw, list):
        hits: list[dict] = []
        for item in hits_raw:
            if not isinstance(item, dict) or not _is_num(item.get("frame")):
                continue
            frame = max(0, _int_of(item["frame"]))
            freeze = max(0, _int_of(item.get("freeze_ms"), 0))
            shake_px = max(0, _int_of(item.get("shake_px"), 0))
            shake_ms = item.get("shake_ms")
            if _is_num(shake_ms):
                shake_ms = max(0, _int_of(shake_ms))
            else:
                shake_ms = _derive_shake_ms(freeze, shake_px)
            hit: dict[str, Any] = {
                "frame": frame,
                "freeze_ms": freeze,
                "shake_ms": shake_ms,
                "shake_px": shake_px,
                "push_px": max(0, _int_of(item.get("push_px"), 0)),
                "target": bool(item.get("target", False)),
            }
            if _is_num(item.get("t_ms")):
                hit["t_ms"] = _round1(float(item["t_ms"]))
            hits.append(hit)
        hits.sort(key=lambda h: h["frame"])
        if hits_raw == []:
            out["hits"] = []
        elif hits:
            out["hits"] = hits
    return out


def _derive_shake_ms(freeze_ms: int, shake_px: int) -> int:
    if shake_px <= 0:
        return 0
    return min(MAX_HITSTOP_MS, max(DEFAULT_SHAKE_MS_MIN, int(round(freeze_ms * 2))))


def _normalize_hits(hits: list[dict], fps: float, on_body: bool, has_target: bool) -> list[dict]:
    out: list[dict] = []
    for h in hits:
        frame = max(0, _int_of(h.get("frame"), 0))
        freeze = max(0, _int_of(h.get("freeze_ms"), 0))
        shake_px = max(0, _int_of(h.get("shake_px"), 0))
        shake_ms = h.get("shake_ms")
        shake_ms = max(0, _int_of(shake_ms)) if _is_num(shake_ms) else _derive_shake_ms(freeze, shake_px)
        t_ms = _round1(float(h["t_ms"])) if _is_num(h.get("t_ms")) else _round1(frame / max(fps, 1e-6) * 1000.0)
        out.append(
            {
                "frame": frame,
                "t_ms": t_ms,
                "freeze_ms": freeze,
                "shake_ms": shake_ms,
                "shake_px": shake_px,
                "push_px": max(0, _int_of(h.get("push_px"), 0)),
                "target": bool(h.get("target", on_body or has_target)),
            }
        )
    out.sort(key=lambda h: h["frame"])
    return out


def build_act(spec: dict, explicit: Any = None) -> dict:
    """由规范化前的 spec 片段派生 act；explicit 提供时覆盖对应字段（幂等）。"""
    timing = spec.get("timing") if isinstance(spec.get("timing"), dict) else {}
    fps = float(timing.get("fps", 24) or 24)
    total_frames = max(1, int(timing.get("frames", 24) or 24))
    loop = bool(timing.get("loop", False))
    hints = spec.get("engine_hints") if isinstance(spec.get("engine_hints"), dict) else {}
    anchors = spec.get("anchors") if isinstance(spec.get("anchors"), dict) else {}
    events = spec.get("events") or []
    pattern = str(spec.get("pattern") or "")

    override = clean_act_override(explicit)

    release = _first_event(events, "release")
    impact_ev = _first_event(events, "impact")
    impact_hint = hints.get("impact_frame")
    impact = impact_ev if impact_ev is not None else (int(impact_hint) if _is_int(impact_hint) and impact_hint >= 0 else None)
    active_frames = [f for f in (release, impact) if f is not None]

    target_anchor = anchors.get("target")
    has_target = isinstance(target_anchor, dict) and _is_num(target_anchor.get("x")) and _is_num(target_anchor.get("y"))
    default_targets = [{"x": _num_norm(float(target_anchor["x"])), "y": _num_norm(float(target_anchor["y"]))}] if has_target else []
    targets = override.get("targets", default_targets)
    on_body = bool(override.get("on_body", pattern == "hit_react"))

    if "hits" in override:
        hits = _normalize_hits(override["hits"], fps, on_body, has_target)
        # 显式命中列表即权威 active 帧；保留 release 作为可选的发射帧
        active_frames = sorted(set([h["frame"] for h in hits] + ([release] if release is not None else [])))
    elif impact is not None:
        freeze = max(0, _int_of(hints.get("hitstop_ms"), 0))
        shake_px = max(0, _int_of(hints.get("screen_shake_px"), 0))
        push_px = max(0, _int_of(hints.get("knockback_px", hints.get("push_px", 0)), 0))
        derived_hit = {
            "frame": impact,
            "freeze_ms": freeze,
            "shake_ms": _derive_shake_ms(freeze, shake_px),
            "shake_px": shake_px,
            "push_px": push_px,
            "target": bool(has_target or on_body),
        }
        hits = _normalize_hits([derived_hit], fps, on_body, has_target)
    else:
        hits = []

    if "windup_frames" in override:
        windup_frames = override["windup_frames"]
    else:
        windup_frames = min(active_frames) if active_frames else 0
    if "recovery_frames" in override:
        recovery_frames = override["recovery_frames"]
    else:
        recovery_frames = max(0, total_frames - 1 - max(active_frames)) if active_frames else 0

    windup_frames = max(0, min(int(windup_frames), total_frames))
    recovery_frames = max(0, min(int(recovery_frames), total_frames))

    phases: list[dict] = []
    if windup_frames > 0:
        phases.append(
            {
                "name": "windup",
                "from_frame": 0,
                "to_frame": windup_frames - 1,
                "ms": _round1(windup_frames / fps * 1000.0),
            }
        )
    if active_frames:
        a_from = min(active_frames)
        a_to = max(active_frames)
        if a_to >= a_from:
            phases.append(
                {
                    "name": "active",
                    "from_frame": a_from,
                    "to_frame": a_to,
                    "ms": _round1((a_to - a_from + 1) / fps * 1000.0),
                }
            )
    if recovery_frames > 0:
        r_from = max(0, total_frames - recovery_frames)
        phases.append(
            {
                "name": "recovery",
                "from_frame": r_from,
                "to_frame": total_frames - 1,
                "ms": _round1(recovery_frames / fps * 1000.0),
            }
        )

    return {
        "fps": _num_norm(fps),
        "total_frames": total_frames,
        "duration_ms": _round1(total_frames / fps * 1000.0),
        "loop": loop,
        "windup_frames": windup_frames,
        "windup_ms": _round1(windup_frames / fps * 1000.0),
        "recovery_frames": recovery_frames,
        "recovery_ms": _round1(recovery_frames / fps * 1000.0),
        "hit_frames": [h["frame"] for h in hits],
        "hits": hits,
        "on_body": on_body,
        "targets": targets,
        "phases": phases,
    }


def format_act_line(act: dict) -> str:
    """CLI 文本摘要。"""
    hits = act.get("hits") or []
    if hits:
        hit_s = ", ".join(
            f"h{f['frame']}@{f['t_ms']}ms freeze={f['freeze_ms']}ms shake={f['shake_px']}px/{f['shake_ms']}ms push={f['push_px']}px"
            for f in hits
        )
    else:
        hit_s = "无命中事件"
    return (
        f"{act.get('total_frames')}f/{act.get('duration_ms')}ms @ {act.get('fps')}fps | "
        f"windup={act.get('windup_frames')}f({act.get('windup_ms')}ms) "
        f"recovery={act.get('recovery_frames')}f({act.get('recovery_ms')}ms) | {hit_s}"
    )
