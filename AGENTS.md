# AGENTS.md — PixelLoom 项目指引

本文件面向读取本仓库的 AI Agent：如何帮用户安装、启动并使用 PixelLoom。

## 这个仓库是什么

PixelLoom 是一个免费开源的像素美术与特效资产库（MIT）：程序化生成像素特效/图标/道具/地砖/UI，支持本地素材管理与 AI Agent（MCP / REST）接入。核心入口：

- `python -m pixelloom serve` — 启动本地服务（页面 + 本地素材库 + REST API + `/mcp`）
- `python -m pixelloom mcp` — 启动 stdio MCP Server
- `python -m pixelloom demo` — 最小可运行演示（会生成并导出示例特效）
- 配置默认在 `~/PixelLoom/pixelloom.toml`（首次启动自动生成，仓库根 `pixelloom.toml` 为示例）

## 帮用户安装并启动

1. 确认 Python 3.10+。在仓库根目录运行 `python3 install.py`（自动创建 `.venv` 并安装依赖），或手动 `python3 -m venv .venv` → 激活 → `pip install -r requirements.txt && pip install -e .`。
2. 启动服务：`python3 -m pixelloom serve`（后台保持运行），检查 `GET http://localhost:3000/api/v1/health` 返回 `ok: true`。
3. 告诉用户两个页面：资产库 `http://localhost:3000/`，本地素材库 `http://localhost:3000/library/`。
4. 如果用户要接入 AI 助手：HTTP 配置填 `http://localhost:3000/mcp`；或 stdio 配置 `command: python3, args: ["-m", "pixelloom", "mcp"]`（虚拟环境用 `.venv/bin/python` 的绝对路径）。示例配置在 `examples/mcp-configs/`。

## 在对话中使用能力

先调用 `describe_capabilities`（或 `GET /api/v1/discovery`）了解当前工具面与调用链，再按需使用：

| 目标 | 调用链 |
| --- | --- |
| 特效生成 | `list_recipes(domain="vfx")` → `get_recipe` → `compose_effect` → `render_effect` → `export_asset` |
| 美术生成 | `list_recipes(domain="art")` → `get_recipe` → `compose_art` → `render_art` → `export_project` / `export_asset` |
| 项目导出 | `init_project` → `get_project` → `export_project(dry_run=true → false)` → `check_style` |
| 素材检索 | `search_assets` / `library_stats` / `sync_library`（同步本地素材库） |
| 扩展资产 | `describe_asset` / `recommend_assets` / `apply_modifiers`（扩展目录存在时可用） |

约定：

- 默认工具面为 `core`（15 个工具）；设置 `PIXELLOOM_TOOLSET=full` 或启动参数 `--toolset full` 可获得更多工具（批量、风格更新、统计等）。全部可用工具面：`core` / `full` / `expansion` / `all`。
- 生成结果默认写入 `~/PixelLoom/out/`；不会写入仓库目录。
- 所有素材免费开源（MIT），无需注册，开箱即用。
- 本地素材库的用户素材只读引用，不复制、不修改原文件。
- 详细文档：`README.md`、`docs/使用指南.md`、`docs/MCP接入.md`、`docs/资产与生成.md`、`docs/贡献指南.md`。

## 在本仓库中开发

- 测试：`python -m pip install -e ".[test]" && python -m pytest -q`
- 生成产物（`output/`、`pixelloom/factory_v1/`、`pixelloom/factory_v2/`）不入库。
- 修改代码后运行测试；不要提交本地私有配置或个人数据。
