---
name: pixelloom
description: PixelLoom 开源像素美术与特效资产库：生成、导出与本地素材库管理，提供 MCP / REST / CLI 三种入口。
---

# PixelLoom 技能卡

面向 Agent 的完整指引见 [AGENTS.md](AGENTS.md)，文档索引见 [README.md](README.md)。

- 启动服务：`python -m pixelloom serve`（页面 + 素材库 + `/mcp`）；stdio MCP：`python -m pixelloom mcp`
- 自描述：`describe_capabilities` / `GET /api/v1/discovery`
- 生成链路：`list_recipes` → `compose_effect` / `compose_art` → `render_effect` / `render_art` → `export_asset` / `export_project`
- 素材检索：`search_assets` / `library_stats` / `sync_library`（同步本地素材库）
- 美术专项工作流：[skills/pixelloom-art/SKILL.md](skills/pixelloom-art/SKILL.md)
