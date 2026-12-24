"""波形图渲染：懒生成 + 磁盘缓存。

音频素材靠波形"看一眼就知道是不是想要的那个"，比时长数字有用得多。
"""
from __future__ import annotations

from pathlib import Path

CACHE_VERSION = "v1"


def _peaks(path: Path, columns: int, max_seconds: float = 90.0) -> list[tuple[float, float]] | None:
    try:
        import numpy as np
        import soundfile as sf

        with sf.SoundFile(str(path)) as fh:
            frames = min(int(fh.frames), int(fh.samplerate * max_seconds))
            data = fh.read(frames, dtype="float32", always_2d=True)
            sr = fh.samplerate
    except Exception:
        return None

    if data.size == 0:
        return None
    mono = data.mean(axis=1)
    if sr and len(mono) > 1:
        # 轻微降采样能显著加快超长文件的处理，且不影响波形形状
        step = max(1, len(mono) // 400_000)
        mono = mono[::step]

    buckets = np.array_split(mono, columns)
    out: list[tuple[float, float]] = []
    for b in buckets:
        if b.size == 0:
            out.append((0.0, 0.0))
            continue
        out.append((float(b.min()), float(b.max())))
    return out


def render(path: Path, out_path: Path, width: int = 1200, height: int = 160) -> bool:
    if out_path.exists() and out_path.stat().st_size > 0:
        return True
    peaks = _peaks(path, width)
    if peaks is None:
        return False

    try:
        from PIL import Image, ImageDraw
    except Exception:
        return False

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    mid = height / 2
    amp = height / 2 - 2

    draw.line([(0, mid), (width, mid)], fill=(24, 95, 165, 40), width=1)

    for x, (lo, hi) in enumerate(peaks):
        y0 = mid - max(-1.0, min(1.0, hi)) * amp
        y1 = mid - max(-1.0, min(1.0, lo)) * amp
        if abs(y1 - y0) < 1.0:
            y0, y1 = mid - 0.6, mid + 0.6
        draw.line([(x, y0), (x, y1)], fill=(24, 95, 165, 210), width=1)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG", optimize=True)
    return True
