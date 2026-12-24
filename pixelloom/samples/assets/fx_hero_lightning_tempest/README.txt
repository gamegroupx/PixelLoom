PixelLoom 像素特效导出包
========================

文件说明：
- spritesheet.png     所有帧拼合而成的图集（RGBA 8-bit，最近邻放大）
- metadata.json       Aseprite 兼容帧表 + PixelLoom 扩展块（pixelloom）
- <asset>.tres        Godot 4 SpriteFrames 资源（AtlasTexture + 事件帧动画）
- frames/frame_*.png  逐帧 PNG 序列
- audio/*.wav         3 个程序合成骨架音（cast/impact/tail，峰值对齐事件帧 ≤16ms）
- LICENSE.txt         素材来源与授权清单（MIT）
- effect.json         规范化 EffectSpec（可重新导入/渲染）
- preview.png         抽帧预览条

接入建议：
1. 按 metadata.json 的 frames[].frame 裁切 spritesheet（帧色数已收口到 ≤6 色）；
2. 帧间隔 duration 为毫秒（1000 / fps，默认 24fps）；
3. meta.pixelloom.events 给出事件帧（impact / release / fade_start 等），
   碰撞判定、震屏、hitstop 读取 meta.pixelloom.engine_hints；
4. meta.pixelloom.pivot 与 anchors 已按导出 scale 换算，可直接用于对齐；
5. meta.pixelloom.audio 给出音效文件、触发事件帧与峰值偏移；Godot 4 直接使用 .tres；
6. meta.pixelloom.act 给出动作时序：windup/recovery 帧与毫秒、hits[].frame/t_ms/freeze_ms/
   shake_ms/shake_px/push_px/target，可直接驱动命中停顿、震屏与击退；
7. meta.pixelloom.columns 与 frame_size 描述图集列数与单帧像素尺寸，便于按格裁切。
