---
name: pixelloom
description: PixelLoom 开源像素美术与特效资产库：生成、导出与本地素材库管理，提供 MCP / REST / CLI 三种入口。
---

# PixelLoom 技能卡

面向 Agent 的完整指引见 [AGENTS.md](AGENTS.md)，文档索引见 [README.md](README.md)。

- 引擎无关：任何支持 MCP 的客户端或 Agent 均可接入；导出以通用 PNG 序列 / Aseprite 兼容图集 + metadata / zip 为标准，项目上下文（`init_project` / `export_project`，按工具 schema 支持范围）为可选集成
- 使用流程：定风格（`list_palettes` / 用户色板）→ 查配方（`list_recipes` → `get_recipe`，不猜 id）→ 出样张（`compose_*` → `render_*`，给用户看预览确认）→ 导出（`export_asset` 通用导出；需要项目上下文时可选 `export_project` 先 dry-run 再落盘）→ 门禁检查；详见 AGENTS.md「标准工作流」
- 启动服务：`python -m pixelloom serve`（页面 + 素材库 + `/mcp`）；stdio MCP：`python -m pixelloom mcp`
- 自描述：`describe_capabilities` / `GET /api/v1/discovery`
- 生成链路：`list_recipes` → `compose_effect` / `compose_art` → `render_effect` / `render_art` → `export_asset` / `export_project`
- 用户色板：`~/PixelLoom/user_palettes/`（`register_user_palette` / `swap-palette` 创建；需 `core/hot/mid/edge/dark/outline` + `usage`，否则被跳过）
- 素材库管理：页面 `/library/` 或 REST `/library/api/v1/*`（登记目录 `/sources`、`/scan`、`/upload`、`/assets/{id}/tags`、直查 `/search`；自描述 `/library/api/v1/discovery`），Agent 可用终端/HTTP 调用
- 统一检索与同步：`search_assets`（core）/ `library_stats` / `sync_library`（full，同步后本地素材才能被 `search_assets` 搜到）
- 美术专项工作流：[skills/pixelloom-art/SKILL.md](skills/pixelloom-art/SKILL.md)
