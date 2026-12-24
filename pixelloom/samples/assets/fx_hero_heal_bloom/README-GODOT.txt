Godot 4 导入说明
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
