"""PixelLoom 资产扩展 v2：Agent 可理解 / 可选择 / 可拼接 / 可变形 / 可加强 的生成与组合管线。

模块划分：
- taxonomy：游戏类型、特效/美术族、元素、风格、修改器与场景定义
- schema：asset.json 语义元数据 JSON Schema 与校验器
- builder：候选矩阵生成（VFX + 美术，可扩展到 3,240 全量）
- render：候选渲染落盘（帧/图集/预览/独立音效/metadata）
- quality：精确去重、近似去重（dHash + SSIM）、垃圾判定与 quarantine
- modifiers：参数化变形（scale/rotate/flip/wave/stretch/squash/shake/wind）与加强
- compose：多资产拼接（层/遮罩/混合模式/锚点对齐/时序对齐）与 recipe slots
- catalog：试点资产索引、检索、详情、推荐、兼容关系
- audit：现有 factory_v1 324 套审计与清理/升级清单
- pipeline：命令行入口（build-pilot / audit / acceptance / all）
"""
from __future__ import annotations

EXPANSION_VERSION = "pixelloom-expansion-v2"
SCHEMA_VERSION = "1.0"
PILOT_TOTAL = 100
FULL_SCALE_TARGET = {"total": 3240, "vfx": 1500, "art": 1740, "packs": 300, "heroes": 600}
