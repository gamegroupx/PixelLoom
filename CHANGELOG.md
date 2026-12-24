# 更新日志

## 0.2.0 — 2026-12-24

首个开源版本（MIT）。

- 开源全部生成器、配方与素材：396 个内置配方（178 特效 + 218 美术）、12 套调色板、5 种资产模式、24 套完整样例、324 套展示目录与预览。
- 本地素材库合并进主服务：`/library/` 页面 + `/library/api/v1/*`，支持识别文件夹、上传、标签与中文检索；不再需要单独启动资料库。
- 接入 Agent：MCP（stdio + Streamable HTTP）工具面为 core 15 / full 23 / expansion 3；REST 自描述接口 `/api/v1/discovery`。
- 导出：PNG 序列、Aseprite 兼容 spritesheet + metadata、Godot 4 `.tres`、程序合成骨架音与 MIT 来源清单。
- 扩展管线 `pixelloom/expansion` 支持本地生成更大规模资产集（含 3,240 套矩阵）；全量产物可通过 Release 分发。
- 精简项目结构，统一为一套开源发行：单服务入口、单一 MIT 许可证，文档面向使用者。
