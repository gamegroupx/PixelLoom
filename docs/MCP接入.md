# MCP 接入指南

PixelLoom 内置 MCP（Model Context Protocol）Server，stdio 与 Streamable HTTP 共用同一套工具定义，任何支持 MCP 的 AI 客户端都可以接入。

## 两种连接方式

### Streamable HTTP（先启动本地服务）

```bash
python -m pixelloom serve
```

MCP 端点：`http://localhost:3000/mcp`（地址与端口以实际启动配置为准，页面「接入 Agent」标签会显示当前地址）。

客户端配置示例：

```json
{
  "mcpServers": {
    "pixelloom": {
      "type": "http",
      "url": "http://localhost:3000/mcp"
    }
  }
}
```

### stdio（由客户端拉起进程，不需要预先启动服务）

```json
{
  "mcpServers": {
    "pixelloom": {
      "command": "/path/to/PixelLoom/.venv/bin/python",
      "args": ["-m", "pixelloom", "mcp", "--toolset", "full"]
    }
  }
}
```

`command` 要写成装好依赖的解释器的绝对路径：先进入 PixelLoom 文件夹运行 `pwd` 取得路径，再填 `<路径>/.venv/bin/python`（Windows 为 `<路径>\.venv\Scripts\python.exe`）。系统里有多个 Python 时，`python3` 可能指向没装依赖的解释器（例如系统自带的 3.9），不要直接写 `python3`。`args` 中的 `--toolset full` 可省略，省略时为默认的 core 15 个工具。
各客户端的配置文件示例见仓库 [examples/mcp-configs/](../examples/mcp-configs/)：`workbuddy.json`、`trae.json`、`qoder.json`、`cursor.json`、`claude-desktop.json`、`generic-http.json`、`generic-stdio.json`。

## 工具面（Toolset）

默认 `core`，通过环境变量 `PIXELLOOM_TOOLSET`、MCP 命令参数 `--toolset`，或 HTTP 服务的 `serve --toolset full` 切换：

| 工具面 | 数量 | 包含内容 |
| --- | --- | --- |
| `core`（默认） | 15 | 项目、目录查询、组合/渲染、导出、检索、风格检查 |
| `full` | 23 | core + 调色板详情、风格更新、批量任务、目录统计、素材库同步、换皮、自描述 |
| `expansion` | 3 | 扩展资产：`describe_asset` / `recommend_assets` / `apply_modifiers` |
| `all` | 26 | 以上全部 |

另有 9 个兼容工具（legacy）可用 `tools/call` 直接调用，设置 `PIXELLOOM_LEGACY_TOOLS=1` 可在 `tools/list` 中列出。

## 核心工具与调用链

- 先调用 `describe_capabilities` 获取当前工具面、调用链与文档地址（HTTP 下等价于 `GET /api/v1/discovery`）。
- **特效**：`list_recipes(domain="vfx")` → `get_recipe(id)` → `compose_effect(recipe_id, slots)` → `render_effect(recipe_id, slots, logical_id)` → `export_asset(asset_id, format="zip")`
- **美术**：`list_recipes(domain="art")` → `get_recipe(id)` → `compose_art(recipe_id, slots)` → `render_art(...)` → `export_asset` / `export_project`
- **通用导出（任意引擎）**：`render_effect` / `render_art` → `export_asset(asset_id, format="png_sequence" | "spritesheet" | "zip")`；输出 PNG 序列、Aseprite 兼容图集 + metadata 或 zip，与引擎无关。
- **项目（可选，仅 Godot 4）**：`init_project` → `get_project` → `export_project(dry_run=true)` → `export_project(dry_run=false)` → `check_style`
- **检索**：`search_assets(query, source=...)`、`library_stats`、`sync_library`
- **扩展**（需要生成扩展目录）：`describe_asset`、`recommend_assets`、`apply_modifiers`

### 调用示例

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "compose_effect",
    "arguments": { "recipe_id": "explosion_core", "slots": { "palette": "fire_ember", "power": 0.8 } }
  }
}
```

`render_effect` / `render_art` 返回精简摘要（`asset_id`、帧数、尺寸、预览地址等）与一张缩略图，完整数据可通过 REST 或导出接口获取。

## 素材库能力（本地资源管理）

素材库与生成能力共用同一服务，Agent 可通过 MCP 工具和 REST 共同完成「管理自己的素材」：

- **MCP 工具**：`search_assets`（core，统一检索生成素材 + 已同步的用户素材）、`library_stats` / `sync_library`（full）、`reskin_asset`（full）；legacy：`inspect_user_asset`、`swap_user_asset`、`register_user_palette`、`list_user_palettes`。
- **REST 管理接口**（页面 `/library/` 与 CLI 同源，完整清单见 `GET /library/api/v1/discovery`）：`POST /library/api/v1/sources`（登记目录，原地索引）、`POST /library/api/v1/scan`、`POST /library/api/v1/upload`、`POST /library/api/v1/assets/{id}/tags`、`GET/POST /library/api/v1/search`、`GET /library/api/v1/assets` / `/{id}` / `/file` / `/wave`、`GET /library/api/v1/categories`、`GET /api/v1/library/stats`、`POST /api/v1/library/sync`。
- **搜索范围**：`/library/api/v1/search` 直接查素材库索引（登记扫描后立即可用）；`search_assets` / `GET /api/v1/search` 查统一目录，本地素材需先 `sync_library` 同步一次。生成的素材天然在统一目录里。
- **只读约定**：素材库只建索引，不移动不复制原文件；换皮与取色只读引用，产物是新的生成资产。

## 错误与约定

- 工具业务错误统一返回：`{"ok": false, "error": {"code", "message", "hint", "retryable"}}`（MCP `isError: true`）；协议层错误为标准 JSON-RPC 错误。
- 常见参数错误：`E_SCHEMA_TYPE`（类型不符）、`E_SCHEMA_ENUM`（枚举外取值）、`E_TOOL_UNKNOWN`（未知工具）、`E_RECIPE_UNKNOWN`（配方不存在）；按 `hint` 修正后重试。
- 响应中不含本机绝对路径（`abs_path` 会转换/省略）；预览图以 base64 缩略图返回。
- 同一 `logical_id` + 相同 spec 会命中内容缓存（`W_CACHE_HIT`），不会重复渲染。
- 所有能力免费开放。
- HTTP 的 `Mcp-Session-Id` 为轻量会话标识，`GET /mcp` 不提供服务端推送。

## 快速自检

```bash
# stdio 冒烟：initialize → tools/list → compose → render → export → check_style
python scripts/smoke_mcp.py --transport stdio --toolset core

# HTTP 冒烟（先启动 python -m pixelloom serve）
python scripts/smoke_mcp.py --transport http --url http://localhost:3000/mcp --toolset core

# 校验仓库里的客户端配置示例
python scripts/validate_mcp_configs.py
```
