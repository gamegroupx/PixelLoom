# 第三方声明与许可（THIRD-PARTY NOTICES）

PixelLoom 在设计与能力集成阶段参考了开源项目 **patch-gg/pixelfx**（https://github.com/patch-gg/pixelfx ，MIT License）的公开思路，包括：

- 动作时序（act）数据模型：windup / recovery、命中停顿（hit-stop / freeze）、震屏幅度与时长、击退位移、目标锚点；
- 质量门禁（check）思路：确定性复渲染、画布边缘溢出、循环接缝、性能预算、元信息完整性、act 合理性；
- 图集元信息约定：`columns`、`frame_size` 与 Aseprite 兼容字段；
- 播放器交互思路：命中停顿、震屏与水平翻转预览。

**实现方式**：上述能力全部由 PixelLoom 团队使用 Python 独立重写（`pixelloom/act.py`、`pixelloom/check.py`、`pixelloom/export/__init__.py`、`pixelloom/web/`、`pixelloom/service/`、`pixelloom/mcp/`），**未复制**上游的任何 JavaScript 源码、特效文件、角色骨架/稻草人素材、画廊页面、字体或图片资源；未使用上游品牌名 "Patch"、"Patch Pixel"、logo 或域名素材。PixelLoom 的产品名称与界面均为团队既有实现。

## 上游许可原文（MIT）

```text
MIT License

Copyright (c) 2026 Patch
Copyright (c) 2026 Hugo Duprez

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 上游 NOTICE 转述

- **Hugo Duprez**：上游 `src/core/sim.js` 与部分特效改编自 Sprite Fusion 开源像素特效（https://www.spritefusion.com/pixel-art-vfx ），Copyright (c) 2026 Hugo Duprez，MIT License。本仓库未复制该部分代码。
- **Hollow Crown**：上游 `src/core/act.js` 的 12fps 姿势节奏、命中停顿与弹性目标设计参考自 https://github.com/rehan-remade/hollow-crown ，Copyright (c) 2026 rehan-remade，MIT License。本仓库仅吸收 act 时序数据设计并独立实现，未复制代码或角色素材。
- **Patch Pixel 字体**：上游画廊字体为 Patch 自有、**不在 MIT 许可范围内**。本仓库**未包含、未使用**该字体；连击数字使用 PixelLoom 自研 3×5 点阵字模。
