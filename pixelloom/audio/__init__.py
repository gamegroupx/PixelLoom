"""程序化骨架音（D-04）：无第三方采样，numpy 合成 16-bit PCM WAV，峰值与事件帧对齐 ≤16ms。

每套特效生成 3 个骨架音：
- cast：起手/释放（上扬合成扫频 + 噪声）
- impact：命中/爆点（低频冲击 + 噪声爆点）
- tail：收尾/衰减（高频衰减泛音）

所有音频均由确定性种子生成，不复制、不引用任何外部音频素材。
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 22050
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit PCM
SKELETON_IDS = ("cast", "impact", "tail")
AUDIO_SPEC = "pixelloom-skeleton-sfx-v1"

_SAFE_RE = re.compile(r"[^a-z0-9_-]+")


def _slug(name: str) -> str:
    slug = _SAFE_RE.sub("-", (name or "").lower()).strip("-")
    return slug or "effect"


def _seed_for(spec: dict, sfx_id: str) -> int:
    """种子包含资产身份（name/logical_id/palette/element/sfx_variant/sfx_id）与 seed，
    保证不同资产即使色板/元素相同也生成各自独立的音效字节，不复用同一段波形。"""
    base = int(spec.get("seed", 0) or 0)
    hints = spec.get("engine_hints") or {}
    identity = "|".join(
        str(x or "")
        for x in (
            spec.get("name", ""),
            spec.get("logical_id", ""),
            spec.get("palette", ""),
            spec.get("element", ""),
            hints.get("sfx_variant", ""),
            sfx_id,
        )
    )
    h = hashlib.sha256(identity.encode("utf-8")).digest()
    return int.from_bytes(h[:4], "little") ^ base


def synth_skeleton(sfx_id: str, *, seed: int = 0, element: str = "", variant: str = "") -> tuple[np.ndarray, dict]:
    """合成单个骨架音波形（float32 [-1,1]），峰值出现在起始 attack 段内（≤8ms）。"""
    rng = np.random.default_rng(seed & 0xFFFFFFFF)
    # 元素微调：不同元素略微改变基频与噪声量，保持同一骨架节奏
    elem_shift = {"ice": 1.12, "thunder": 1.08, "wind": 0.94, "poison": 0.9, "holy": 1.15, "dark": 0.84, "neon": 1.2, "fire": 1.0}.get(element or "", 1.0)
    # 资产身份微调音高（±6%）：同元素/同色板的不同资产听感可区分
    elem_shift *= 0.94 + ((seed >> 8) & 0xFF) / 255.0 * 0.12
    if sfx_id == "cast":
        duration = 0.16
        n = int(SAMPLE_RATE * duration)
        t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
        attack = 0.004
        f0, f1 = 240.0 * elem_shift, 900.0 * elem_shift
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
        tone = np.sin(phase) * 0.55 + np.sin(phase * 0.5) * 0.2
        noise = rng.standard_normal(n).astype(np.float32) * 0.35
        env = np.where(t < attack, t / attack, np.exp(-(t - attack) / 0.045))
        samples = (tone + noise) * env
        desc = "rising sweep + noise burst"
    elif sfx_id == "impact":
        duration = 0.20
        n = int(SAMPLE_RATE * duration)
        t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
        attack = 0.002
        f0, f1 = 120.0 * elem_shift, 44.0 * elem_shift
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
        tone = np.sin(phase) * 0.8
        noise = rng.standard_normal(n).astype(np.float32) * np.exp(-t / 0.018) * 0.5
        env = np.where(t < attack, t / attack, np.exp(-(t - attack) / 0.06))
        samples = (tone * env) + noise * np.exp(-t / 0.03)
        desc = "low thump + transient noise"
    else:  # tail
        duration = 0.14
        n = int(SAMPLE_RATE * duration)
        t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
        attack = 0.006
        f0, f1 = 720.0 * elem_shift, 260.0 * elem_shift
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
        tone = np.sin(phase) * 0.5 + np.sin(phase * 2.0) * 0.18
        noise = rng.standard_normal(n).astype(np.float32) * 0.12
        env = np.where(t < attack, t / attack, np.exp(-(t - attack) / 0.04))
        samples = (tone + noise) * env
        desc = "falling shimmer tail"
    # 在 attack 起点叠加确定性瞬态点击，保证音频峰值精确落在事件触发后 ≤6ms（A3 要求 ≤16ms）
    raw_peak = float(np.max(np.abs(samples))) or 1.0
    samples = samples / raw_peak * 0.55
    click_t = np.exp(-(((t - attack) / 0.0006) ** 2))
    click = click_t / (float(click_t.max()) or 1.0) * 0.9
    samples = (samples.astype(np.float32) + click.astype(np.float32)).astype(np.float32)
    peak_idx = int(np.argmax(np.abs(samples)))
    peak_ms = round(peak_idx / SAMPLE_RATE * 1000.0, 2)
    peak_val = float(np.max(np.abs(samples))) or 1.0
    samples = samples / peak_val * 0.9
    desc_full = desc + (f" [{variant}]" if variant else "")
    return samples, {"synth": desc_full, "peak_ms": peak_ms, "duration_ms": round(n / SAMPLE_RATE * 1000.0, 2)}


def _wav_bytes(samples: np.ndarray) -> bytes:
    pcm = np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _pick_events(spec: dict) -> dict[str, tuple[str, int]]:
    frames = max(1, int(spec.get("timing", {}).get("frames", 24)))
    events = sorted(spec.get("events", []) or [], key=lambda e: int(e.get("frame", 0)))
    by_name = {str(e.get("name", "")): int(e.get("frame", 0)) for e in events}

    def pick(preferred: tuple[str, ...], fallback_name: str, fallback_frame: int) -> tuple[str, int]:
        for name in preferred:
            if name in by_name:
                return name, max(0, min(by_name[name], frames - 1))
        return fallback_name, max(0, min(fallback_frame, frames - 1))

    first_frame = int(events[0]["frame"]) if events else 0
    first_name = str(events[0]["name"]) if events else "start"
    last_frame = int(events[-1]["frame"]) if events else frames - 1
    last_name = str(events[-1]["name"]) if events else "end"
    cast_name, cast_frame = pick(("release", "tick", "windup"), first_name, first_frame)
    impact_name, impact_frame = pick(("impact", "tick", "release"), "impact", min(frames - 1, max(0, frames // 4)))
    tail_name, tail_frame = pick(("fade_start", "end", "sustain"), last_name, last_frame)
    return {
        "cast": (cast_name, cast_frame),
        "impact": (impact_name, impact_frame),
        "tail": (tail_name, tail_frame),
    }


def build_audio_assets(spec: dict) -> tuple[list[dict], dict[str, bytes]]:
    """生成 3 个骨架音的元数据与 WAV 字节；返回 (audio_meta_list, {rel_path: wav_bytes})。"""
    fps = float(spec.get("timing", {}).get("fps", 24) or 24)
    slug = _slug(spec.get("name", "effect"))
    element = str(spec.get("element", "") or "")
    hints = spec.get("engine_hints") or {}
    variant = str(hints.get("sfx_variant", "") or "")
    chosen = _pick_events(spec)
    license_name = "user_owned" if spec.get("license") == "user_owned" else "system"
    meta_list: list[dict] = []
    files: dict[str, bytes] = {}
    for sfx_id in SKELETON_IDS:
        ev_name, frame = chosen[sfx_id]
        seed = _seed_for(spec, sfx_id)
        samples, info = synth_skeleton(sfx_id, seed=seed, element=element, variant=variant)
        wav = _wav_bytes(samples)
        rel = f"audio/{slug}_{sfx_id}.wav"
        event_time_ms = round(frame * 1000.0 / fps, 2)
        peak_ms = float(info["peak_ms"])
        meta = {
            "id": sfx_id,
            "file": rel,
            "event": ev_name,
            "frame": frame,
            "event_time_ms": event_time_ms,
            "peak_ms": peak_ms,
            "peak_time_ms": round(event_time_ms + peak_ms, 2),
            "peak_offset_ms": round(peak_ms, 2),
            "align_tolerance_ms": 16,
            "aligned": peak_ms <= 16.0,
            "duration_ms": info["duration_ms"],
            "sample_rate": SAMPLE_RATE,
            "channels": CHANNELS,
            "bits": SAMPLE_WIDTH * 8,
            "bytes": len(wav),
            "synth": info["synth"],
            "variant": variant or "generic",
            "license": license_name,
            "source": "procedural",
        }
        meta_list.append(meta)
        files[rel] = wav
    return meta_list, files


def write_audio_assets(out_dir: Path, spec: dict) -> tuple[list[dict], dict[str, bytes]]:
    """写入 <out_dir>/audio/*.wav，返回元数据与文件字节。"""
    meta_list, files = build_audio_assets(spec)
    root = Path(out_dir)
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return meta_list, files
