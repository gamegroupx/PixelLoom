# AGENTS.md — PixelLoom 项目指引

本文件面向读取本仓库的 AI Agent：如何帮用户安装、启动并使用 PixelLoom。

## 这个仓库是什么

PixelLoom 是一个免费开源的像素美术与特效资产库（MIT）：程序化生成像素特效/图标/道具/地砖/UI，支持本地素材管理与 AI Agent（MCP / REST）接入。不限定 AI 客户端与游戏引擎：任何支持 MCP 的客户端或自建 Agent 都可用 stdio / HTTP 接入；导出以通用 PNG 序列、Aseprite 兼容图集和 metadata 为标准，可选的工程上下文（`init_project` / `export_project` / `check_style(scope="project")`）只适用于工具 schema 明确支持的工程类型（其他情况用 `export_asset` 的 `png_sequence` / `spritesheet` / `zip`）。核心入口：

- `python -m pixelloom serve` — 启动本地服务（页面 + 本地素材库 + REST API + `/mcp`）
- `python -m pixelloom mcp` — 启动 stdio MCP Server
- `python -m pixelloom demo` — 最小可运行演示（会生成并导出示例特效）
- 配置默认在 `~/PixelLoom/pixelloom.toml`（首次启动自动生成，仓库根 `pixelloom.toml` 为示例）

## 帮用户安装并启动

1. 确认 Python 3.10+（终端运行 `python3 --version`；版本过低时 `install.py` 会在开头给出中文提示并退出，引导用户从 python.org 安装新版 Python）。在仓库根目录运行 `python3 install.py`（自动创建 `.venv` 并安装依赖），或手动 `python3 -m venv .venv` → 激活 → `pip install -r requirements.txt && pip install -e .`。
2. 启动服务：用装好依赖的解释器运行 `-m pixelloom serve`（`install.py` 创建 `.venv` 后为 `.venv/bin/python -m pixelloom serve`，Windows 为 `.venv\Scripts\python.exe`；也可直接运行 `./start.sh` / `start.command` / `start.bat`），后台保持运行，检查 `GET http://localhost:3000/api/v1/health` 返回 `ok: true`。
3. 告诉用户两个页面：资产库 `http://localhost:3000/`，本地素材库 `http://localhost:3000/library/`。
4. 如果用户要接入 AI 助手：HTTP 配置填 `http://localhost:3000/mcp`；或 stdio 配置 `command: <装好依赖的解释器绝对路径>, args: ["-m", "pixelloom", "mcp"]`（虚拟环境用 `.venv/bin/python` 的绝对路径；系统里有多个 Python 时不要写 `python3`）。示例配置在 `examples/mcp-configs/`。

## 标准工作流（按顺序执行）

1. **先自述能力**：调用 `describe_capabilities`（或 `GET /api/v1/discovery`）确认当前工具面、调用链与下一步；客户端工具列表里没有该工具时，用 `tools/call` 调用或直接访问 HTTP。
2. **定风格与素材**：`list_palettes` / `get_palette` 选定色板；用户希望贴合自己的美术时，先看现有用户色板，不够再帮用户建（见「用户色板」）；用户有现成素材时按「素材库」登记目录并同步（见下一节）；仅当用户工程属于 `init_project` schema 支持的引擎且需要项目上下文时，才用 `init_project` / `get_project`（可选，不要假设引擎；非受支持引擎调用会返回 `E_SCHEMA_ENUM`，直接用通用导出即可）。
3. **查目录，不猜 id**：`list_recipes(domain="vfx"|"art", kind=..., query=...)` → `get_recipe(id)` 看 slots 默认值与约束；搜已有素材用 `search_assets`。配方、色板、原子一律以工具返回为准，不编造。
4. **先出样张，再批量**：`compose_effect` / `compose_art` 先看 diagnostics 与预览；`render_effect` / `render_art` 返回 `asset_id` 与缩略图。把预览（缩略图或 `http://localhost:3000/` 资产库页面）与产物路径给用户确认，确认后再导出或 `render_batch`。
5. **导出先确认再落盘**：使用项目上下文时，`export_project(dry_run=true)` 看 `summary` 与 `conflicts`，无冲突再 `dry_run=false`；其他情况直接用 `export_asset(format="png_sequence" | "spritesheet" | "zip")`，把导出物放进用户指定目录或交给用户。出现 `conflict` 不要覆盖，先向用户确认。
6. **交付门禁与回报**：绑定项目上下文时 `check_style(scope="project")` 通过后再交付（通用导出可用 `check_style(scope="asset")` 检查单资产）；向用户说明 `asset_id` / `logical_id`、导出位置，以及 `metadata.json` 里可直接用于手感的字段（`meta.pixelloom.fps`、`events`、`act` 中的 `freeze_ms` / `shake_ms` / `push_px`）。

写入边界：不改用户工程原有配置、场景与脚本、`.git`、`.env`；不手改 `assets/pixelloom/` 已导出文件；不复制或修改用户原始素材。

## 用户色板（贴合用户自己的美术风格）

- 存放目录：`~/PixelLoom/user_palettes/*.json`，会自动并入调色板集合；`list_palettes` / `get_palette` 可见，`slots={"palette": "<id>"}` 或 CLI `--palette <id>` 直接使用。
- **推荐用工具创建**（自动规范字段并校验，失败返回 errors 而不是静默失败）：
  - 从素材库图片自动取色：`register_user_palette(asset_id="a_xxx", palette_id="user_xxx", name="…")`
  - 用户给出色值：`register_user_palette(palette={...}, palette_id="user_xxx", name="…")`
  - 命令行等价：`python -m pixelloom swap-palette --asset-id a_xxx` 或 `--palette-file file.json`
- 色板要求：6 个必需角色 `core / hot / mid / edge / dark / outline`（`#RRGGBB`）；`glow / smoke / spark` 可选，缺失会自动补齐；`ramp` 与 `ramp_roles` 等长且按亮→暗单调递减；`core` 与 `dark` 对比度 ≥ 3.0:1；id 用小写字母/数字/下划线，建议 `user_` 前缀避免与内置冲突。
- 直接手写 JSON 放到 `user_palettes/` 时，`usage` 为必填字段；缺失或任何校验不通过会被静默跳过（后续生成报“调色板不存在”）。写完后务必用 `list_palettes` / `get_palette(id)` 确认已生效。
- `register_user_palette` / `list_user_palettes` 属于 legacy 工具，core 工具面下通过 `tools/call` 调用，或让用户执行上面的命令行。
- 绑定工程风格档后，用户色板也要在 `palette_family` 内才能过风格门禁：用 `update_style(patch={"palette_family": {"fire": ["user_xxx", ...]}})` 把 `<id>` 加进对应键的完整列表（patch 按 key 替换）；或单资产 `allow_outside_style=true` 仅预览。

## 素材库（本地资源管理）

用户要管理自己的图片、音频、视频、3D 模型、动作文件时，按下面操作；全程只读索引，不移动、不复制、不修改原文件。

- **登记任意目录**（原地索引，自动后台扫描）：页面 `/library/`「识别文件夹」；命令行 `python -m pixelloom register-library --path <目录> --label <名称>`；或 REST `POST /library/api/v1/sources`（`{"path": "...", "label": "..."}`，Agent 可用终端 `curl` 或 HTTP 调用）。
- **其他素材库接口**（完整清单自描述在 `GET /library/api/v1/discovery`）：`POST /library/api/v1/scan`（重扫）、`POST /library/api/v1/upload`（multipart 上传）、`POST /library/api/v1/assets/{id}/tags`（设标签）、`GET/POST /library/api/v1/search`（素材库直查）、`GET /library/api/v1/assets/{id}` / `/file` / `/wave`、`GET /library/api/v1/categories`、`GET /library/api/v1/sources`、`DELETE /library/api/v1/sources/{id}`。
- **MCP 工具**：`search_assets`（core，统一检索：生成素材 + 已同步的用户素材，支持 `query` / `modality` / `kind` / `source`）；`library_stats`、`sync_library`（full，目录统计 / 只读同步素材库到统一目录）；`reskin_asset`（full，用户素材换色）；legacy：`inspect_user_asset`、`swap_user_asset`、`register_user_palette`、`list_user_palettes`。
- **两条检索通道**：`/library/api/v1/search` 与 `/library/` 直接查素材库索引（登记扫描后立即可搜）；`search_assets` / `/api/v1/search` 查统一目录，本地素材需先 `sync_library`（或 `python -m pixelloom sync` / `POST /api/v1/library/sync`）同步一次。生成的素材天然在统一目录里。
- **复用用户素材**：先用 `search_assets(source="user")` 或 `/library/api/v1/search` 找到 `a_...` 素材 id，再 `inspect_user_asset` → `swap_user_asset` / `reskin_asset`，或用 `register_user_palette(asset_id="a_...")` 从图片自动取色生成用户色板。不要编造 `a_...` id；换皮产物是新的生成资产，不改用户原图。

## 在对话中使用能力

| 目标 | 调用链 |
| --- | --- |
| 特效生成 | `list_recipes(domain="vfx")` → `get_recipe` → `compose_effect` → `render_effect` → `export_asset` |
| 美术生成 | `list_recipes(domain="art")` → `get_recipe` → `compose_art` → `render_art` → `export_project` / `export_asset` |
| 项目上下文导出（可选，受支持引擎） | `init_project` → `get_project` → `export_project(dry_run=true → false)` → `check_style` |
| 通用导出（任意引擎） | `render_*` → `export_asset(format="png_sequence" \| "spritesheet" \| "zip")`，把导出物交给用户或放进其指定目录即可，无需绑定引擎 |
| 素材检索 | `search_assets` / `library_stats` / `sync_library`（同步本地素材库） |
| 扩展资产 | `describe_asset` / `recommend_assets` / `apply_modifiers`（扩展目录存在时可用） |

约定：

- 默认工具面为 `core`（15 个工具）；设置 `PIXELLOOM_TOOLSET=full`、MCP 启动参数 `--toolset full`，或 HTTP 服务启动参数 `serve --toolset full` 可获得更多工具（批量、风格更新、统计、素材库同步、换皮、自描述等）。全部可用工具面：`core` / `full` / `expansion` / `all`。
- 配方目录：内置配方 396 条（178 特效 + 218 美术），`list_recipes` 按 id 去重后即 396 条；展示目录资产（324 套）通过 `search_assets` 检索，不重复出现在 `list_recipes` 中。
- 素材元数据的关键字段位于 `metadata.json` 的 `meta.pixelloom` 下：`fps`、`events`、`frameTags`、`act`（`hits[].freeze_ms`、`shake_ms`、`push_px` 等）；绑定工程导出时同时写入 `spritesheet.png`、`metadata.json`、`effect.json`、`.tres` 与 `audio/*.wav`。
- 生成结果默认写入 `~/PixelLoom/out/`；不会写入仓库目录。
- 所有素材免费开源（MIT），无需注册，开箱即用。
- 本地素材库的用户素材只读引用，不复制、不修改原文件。
- 详细文档：`README.md`、`docs/使用指南.md`、`docs/MCP接入.md`、`docs/资产与生成.md`、`docs/贡献指南.md`。

## 在本仓库中开发

- 测试：`python -m pip install -e ".[test]" && python -m pytest -q`
- 生成产物（`output/`、`pixelloom/factory_v1/`、`pixelloom/factory_v2/`）不入库。
- 修改代码后运行测试；不要提交本地私有配置或个人数据。
