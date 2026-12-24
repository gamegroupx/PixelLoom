"""导出包素材来源与授权清单。"""
from __future__ import annotations

from .. import ENGINE_VERSION, __version__

LICENSE_ID = "PX-OPEN-1.0"


def build_license_text(spec: dict, loom_meta: dict | None = None, audio: list[dict] | None = None) -> str:
    """生成每个导出包的 LICENSE.txt：授权说明 + 逐项素材来源清单。"""
    loom_meta = loom_meta or {}
    audio = audio if audio is not None else (loom_meta.get("audio") or [])
    license_name = loom_meta.get("license") or spec.get("license", "system")
    external_refs = loom_meta.get("external_refs") or []
    user_owned = bool(loom_meta.get("user_owned")) or license_name == "user_owned"
    lines: list[str] = [
        "PixelLoom 素材来源与授权清单 / Provenance & License",
        "================================================================",
        f"License-ID: {LICENSE_ID}",
        f"Asset: {spec.get('name', '')}",
        f"Asset-ID: {loom_meta.get('asset_id', '')}",
        f"Kind / Pattern: {spec.get('kind', '')} / {spec.get('pattern', '') or '-'}",
        f"Engine: PixelLoom {__version__} / {ENGINE_VERSION}",
        f"License: {license_name}",
        f"User-owned content: {'yes' if user_owned else 'no'}",
        "",
        "一、授权说明（license=system 的系统生成素材）",
        "1. 本素材由 PixelLoom 程序化生成，随 PixelLoom 项目以 MIT License 开源。",
        "2. 可在商业与非商业项目中自由使用、修改、裁切、换色与再分发。",
        "3. 本素材按“现状”提供，不附带任何明示或暗示担保。",
        "",
        "二、用户素材（license=user_owned）",
        "1. 使用本地素材库的素材时，本包不复制、不重新分发用户原始文件，仅在 metadata/manifest 中记录 external_refs。",
        "2. 用户素材的著作权归用户或原权利人所有；用户需自行确认对素材拥有相应使用授权。",
        f"3. external_refs: {', '.join(external_refs) if external_refs else '（无）'}",
        "",
        "三、逐项素材来源清单",
        "| 类别 | 文件/项 | 来源 | 授权 |",
        "|---|---|---|---|",
        "| 图形（spritesheet/frames/preview） | spritesheet.png, frames/, preview.png | 程序化生成（numpy + Pillow，确定性 seed） | MIT |",
        "| 分层图形（parts） | parts/<name>/... | 程序化生成（同源图层子集） | MIT |",
        "| 字体 | combo_number 3×5 数字字模 | PixelLoom 自研像素字模（原创，无第三方字体文件） | MIT |",
    ]
    if audio:
        for item in audio:
            lines.append(
                f"| 音频骨架音 | {item.get('file', '')} | 程序合成 PCM（{item.get('synth', '')}，无第三方采样） | MIT |"
            )
    else:
        lines.append("| 音频骨架音 | audio/*.wav | 程序合成 PCM（numpy/wave，无第三方采样） | MIT |")
    if user_owned:
        lines.append("| 用户素材 | " + (", ".join(external_refs) if external_refs else "local:a_xxx") + " | 本地素材库用户素材只读引用（未复制进本包） | 归用户/原权利人所有 |")
    else:
        lines.append("| 用户素材 | - | 无 | - |")
    lines.extend(
        [
            "| 运行依赖 | Python/numpy/Pillow/FastAPI | 不随素材包分发，仅运行时依赖 | 各自开源许可 |",
            "",
            "四、音频-事件对齐",
        ]
    )
    if audio:
        for item in audio:
            lines.append(
                f"- {item.get('id')}: {item.get('file')} → event={item.get('event')}@frame={item.get('frame')} "
                f"time={item.get('event_time_ms')}ms peak_offset={item.get('peak_offset_ms')}ms (≤16ms: {item.get('aligned')})"
            )
    else:
        lines.append("- （无音频轨）")
    lines.extend(
        [
            "",
            "五、生成说明",
            "- 本包图形/音频由确定性程序化流程生成；未使用任何第三方素材、采样、字体或受版权保护的参考图。",
            "",
        ]
    )
    return "\n".join(lines)
