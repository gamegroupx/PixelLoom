"""Godot 4 导出（D-03）：生成 SpriteFrames .tres 文本资源 + 接入说明。"""
from __future__ import annotations

from .. import ENGINE_VERSION


GODOT_README_TEXT = """Godot 4 导入说明
================

本包提供 Godot 4 可直接使用的 SpriteFrames 资源：
- spritesheet.png   图集（RGBA 8-bit，最近邻放大）
- <asset>.tres      SpriteFrames 资源（AtlasTexture 子资源 + default 动画 + 各事件帧标签动画）
- metadata.json     Aseprite 兼容帧表 + PixelLoom 扩展（含 engine_hints / audio）

使用步骤：
1. 把 spritesheet.png 与 <asset>.tres 放在 Godot 工程的同一个目录（如 res://fx/<asset>/）；
2. 若不在同一目录，修改 .tres 中 ext_resource 的 path 指向实际 spritesheet.png；
3. 在节点上使用 AnimatedSprite2D / Sprite2D，将 SpriteFrames 设为该 .tres；
4. 动画 "default" 使用 24fps（随 meta.pixelloom.fps）；事件帧动画名与 events 一致
   （windup/release/impact/fade_start 等），可按需播放/跳转；
5. hitstop/震屏/方向翻转等请读取 metadata.json → meta.pixelloom.engine_hints，
   由游戏逻辑在对应事件帧处理。
"""


def _fps_str(fps: float) -> str:
    val = float(fps)
    if val == int(val):
        return f"{int(val)}.0"
    return f"{val:.3f}".rstrip("0").rstrip(".")


def build_godot_tres(metadata: dict, *, texture_path: str = "res://spritesheet.png", resource_name: str | None = None) -> str:
    """按 metadata 生成 Godot 4 SpriteFrames .tres（format=3）文本。"""
    frames = metadata.get("frames", []) or []
    meta = metadata.get("meta", {}) or {}
    loom_meta = meta.get("pixelloom", {}) or {}
    fps = float(loom_meta.get("fps", 24) or 24)
    loop = bool(loom_meta.get("loop", False))
    tags = meta.get("frameTags", []) or []
    n = len(frames)
    anims: list[dict] = []
    # default：全部帧
    anims.append({"name": "default", "indices": list(range(n)), "loop": loop})
    seen = {"default"}
    for tag in tags:
        name = str(tag.get("name", "") or "")
        if not name or name in seen:
            continue
        try:
            frm = max(0, min(n - 1, int(tag.get("from", 0))))
            to = max(frm, min(n - 1, int(tag.get("to", frm))))
        except (TypeError, ValueError):
            continue
        seen.add(name)
        anims.append({"name": name, "indices": list(range(frm, to + 1)), "loop": False})

    load_steps = 1 + n + 1  # ext_resource + N sub_resource + resource
    lines: list[str] = []
    lines.append(f'[gd_resource type="SpriteFrames" load_steps={load_steps} format=3]')
    lines.append("")
    lines.append(f'[ext_resource type="Texture2D" path="{texture_path}" id="1_spritesheet"]')
    lines.append("")
    for i, fr in enumerate(frames):
        rect = fr.get("frame", {}) if isinstance(fr, dict) else {}
        x, y, w, h = rect.get("x", 0), rect.get("y", 0), rect.get("w", 0), rect.get("h", 0)
        lines.append(f'[sub_resource type="AtlasTexture" id="AtlasTexture_frame_{i}"]')
        lines.append('atlas = ExtResource("1_spritesheet")')
        lines.append(f"region = Rect2({x}, {y}, {w}, {h})")
        lines.append("")
    lines.append("[resource]")
    lines.append("animations = [{")
    for ai, anim in enumerate(anims):
        lines.append('"frames": [{')
        for fi, idx in enumerate(anim["indices"]):
            comma = "," if fi < len(anim["indices"]) - 1 else ""
            if fi > 0:
                lines.append("{")
            lines.append('"duration": 1.0,')
            lines.append(f'"texture": SubResource("AtlasTexture_frame_{idx}")')
            lines.append(f"}}{comma}")
        lines.append("}],")
        lines.append(f'"loop": {"true" if anim["loop"] else "false"},')
        lines.append(f'"name": &"{anim["name"]}",')
        lines.append(f'"speed": {_fps_str(fps)}')
        lines.append("}" + ("," if ai < len(anims) - 1 else ""))
    lines.append("}]")
    lines.append("")
    return "\n".join(lines)
