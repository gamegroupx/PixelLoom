"""试点资产独立音效合成：每个 VFX（含挂载特效）3 个 WAV，全部 sha256 唯一。

与旧 audio 骨架音的区别：种子由资产 id/name/seed/variant 共同决定，且每个资产有独立的
音高、谐波、噪声、包络与调制参数，确保不存在跨资产复用（旧版因仅用 palette|element|seed
导致 92% 重复）。
"""
from __future__ import annotations

import hashlib
import io
import math
import wave
from typing import Any

import numpy as np

SAMPLE_RATE = 22050
CHANNELS = 1
SAMPLE_WIDTH = 2
SFX_IDS = ("cast", "impact", "tail")


def _hash_int(*parts: Any) -> int:
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "little")


def _wav_bytes(samples: np.ndarray) -> bytes:
    pcm = np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


_ELEMENT_PITCH = {
    "fire": 1.0,
    "ice": 1.24,
    "lightning": 1.32,
    "wind": 0.9,
    "earth": 0.72,
    "poison": 0.84,
    "holy": 1.38,
    "void": 0.66,
    "arcane": 1.12,
    "neon": 1.45,
    "blood": 0.8,
    "neutral": 1.0,
}


def synth_sfx(asset_id: str, sfx_id: str, *, seed: int, element: str, family: str, variant: int = 0) -> tuple[np.ndarray, dict]:
    """合成单个音效，返回 (float32 波形, 元信息)。确定性：同输入同输出。"""
    s = _hash_int(asset_id, sfx_id, seed, element, family, variant)
    rng = np.random.default_rng(s & 0xFFFFFFFF)
    pitch = _ELEMENT_PITCH.get(element, 1.0) * (0.86 + (s % 29) / 100.0)
    # 每个资产生成独立的时长/包络/谐波配比（避免统一骨架音）
    dur_table = {"cast": (0.14, 0.24), "impact": (0.18, 0.34), "tail": (0.16, 0.30)}
    lo, hi = dur_table[sfx_id]
    duration = lo + ((s >> 8) % 1000) / 1000.0 * (hi - lo)
    n = int(SAMPLE_RATE * duration)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE

    attack = 0.002 + ((s >> 16) % 60) / 10000.0
    noise_mix = 0.18 + ((s >> 20) % 40) / 100.0
    harm2 = 0.10 + ((s >> 24) % 30) / 100.0
    harm3 = ((s >> 28) % 18) / 100.0
    wobble = 1.0 + ((s >> 32) % 25) / 100.0

    if sfx_id == "cast":
        f0 = (180.0 + (s % 90)) * pitch
        f1 = (620.0 + (s >> 4) % 420) * pitch
        sweep = f0 * t + (f1 - f0) * t * t / (2 * duration)
        phase = 2 * math.pi * sweep + 0.35 * np.sin(2 * math.pi * wobble * t) * np.exp(-t / 0.06)
        tone = np.sin(phase) * 0.55 + np.sin(phase * 2.0) * harm2 + np.sin(phase * 3.0) * harm3
        env = np.where(t < attack, t / attack, np.exp(-(t - attack) / (0.035 + duration * 0.15)))
        noise = rng.standard_normal(n).astype(np.float32) * np.exp(-t / 0.04) * noise_mix
        samples = tone * env + noise
        desc = "rising sweep + shaped noise"
    elif sfx_id == "impact":
        f0 = (140.0 + (s % 70)) * pitch * 0.85
        f1 = (38.0 + (s >> 6) % 26) * pitch
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
        tone = np.sin(phase) * 0.78 + np.sin(phase * 2.0) * harm2 * 0.6 + np.sin(phase * 0.5) * 0.22
        body = np.exp(-t / (0.045 + duration * 0.12))
        noise = rng.standard_normal(n).astype(np.float32) * np.exp(-t / 0.02) * (0.35 + noise_mix)
        # 随机短促颗粒感（每个资产不同）
        grains = np.zeros(n, dtype=np.float32)
        for _ in range(int(2 + (s >> 12) % 4)):
            pos = int(rng.integers(0, max(1, n - 64)))
            grains[pos : pos + 48] += rng.standard_normal(48).astype(np.float32) * 0.18 * (1 - np.linspace(0, 1, 48))
        env = np.where(t < attack, t / attack, body)
        samples = tone * env + noise + grains
        desc = "low thump + transient grains + noise"
    else:
        f0 = (520.0 + (s % 180)) * pitch
        f1 = (180.0 + (s >> 5) % 90) * pitch
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
        tone = np.sin(phase) * 0.46 + np.sin(phase * 2.0) * harm2 + np.sin(phase * 1.5) * harm3
        env = np.where(t < attack, t / attack, np.exp(-(t - attack) / (0.035 + duration * 0.12)))
        noise = rng.standard_normal(n).astype(np.float32) * np.exp(-t / 0.05) * (noise_mix * 0.6)
        trem = 0.85 + 0.15 * np.sin(2 * math.pi * wobble * 6.0 * t)
        samples = (tone + noise) * env * trem
        desc = "falling shimmer + tremolo"
    peak = float(np.max(np.abs(samples))) or 1.0
    samples = samples.astype(np.float32) / peak * 0.55
    click_t = np.exp(-(((t - attack) / 0.0006) ** 2))
    click = click_t / (float(click_t.max()) or 1.0) * 0.85
    samples = (samples + click.astype(np.float32)).astype(np.float32)
    peak = float(np.max(np.abs(samples))) or 1.0
    samples = samples / peak * 0.9
    peak_idx = int(np.argmax(np.abs(samples)))
    return samples, {
        "peak_ms": round(peak_idx / SAMPLE_RATE * 1000.0, 2),
        "duration_ms": round(n / SAMPLE_RATE * 1000.0, 2),
        "rms": round(float(np.sqrt(np.mean(np.square(samples)))), 4),
        "synth": f"{desc} pitch={pitch:.2f} harmonic=({harm2:.2f},{harm3:.2f}) wobble={wobble:.2f}",
    }


def build_unique_audio(asset_id: str, *, seed: int, element: str, family: str, events: list[dict] | None = None, fps: float = 24.0, variant: int = 0) -> tuple[list[dict], dict[str, bytes]]:
    """生成 3 个独立 WAV（cast/impact/tail），返回 (audio_meta, {rel_path: bytes})。"""
    evs = sorted(events or [], key=lambda e: int(e.get("frame", 0)))
    by_name = {str(e.get("name")): int(e.get("frame", 0)) for e in evs}
    frames = max([int(e.get("frame", 0)) for e in evs] or [12]) + 4
    frame_map = {
        "cast": by_name.get("release", by_name.get("windup", 1)),
        "impact": by_name.get("impact", max(1, frames // 4)),
        "tail": by_name.get("fade_start", max(1, frames - 2)),
    }
    meta_list: list[dict] = []
    files: dict[str, bytes] = {}
    for sfx_id in SFX_IDS:
        samples, info = synth_sfx(asset_id, sfx_id, seed=seed, element=element, family=family, variant=variant)
        wav = _wav_bytes(samples)
        sha = hashlib.sha256(wav).hexdigest()
        rel = f"audio/{sfx_id}.wav"
        frame = int(frame_map[sfx_id])
        event_time_ms = round(frame * 1000.0 / max(1.0, fps), 2)
        meta_list.append(
            {
                "id": sfx_id,
                "file": rel,
                "sha256": sha,
                "bytes": len(wav),
                "event": sfx_id,
                "frame": frame,
                "event_time_ms": event_time_ms,
                "peak_ms": info["peak_ms"],
                "peak_time_ms": round(event_time_ms + info["peak_ms"], 2),
                "align_tolerance_ms": 16,
                "aligned": info["peak_ms"] <= 16.0,
                "duration_ms": info["duration_ms"],
                "rms": info["rms"],
                "sample_rate": SAMPLE_RATE,
                "channels": CHANNELS,
                "bits": SAMPLE_WIDTH * 8,
                "synth": info["synth"],
                "license": "system",
                "source": "procedural",
                "asset_id": asset_id,
            }
        )
        files[rel] = wav
    return meta_list, files
