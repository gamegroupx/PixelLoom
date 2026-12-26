---
name: pixelloom-art
description: 使用 PixelLoom MCP 为像素游戏生成并导出一致风格的图标、道具、地砖、UI 与特效资产（不含角色成品美术）；引擎无关，Godot 4 项目上下文可选。
---

# PixelLoom 美术 / 特效工作流（通用 Agent Skill）

只通过 PixelLoom MCP 工具操作本机工程；**不发明** recipe / slot / palette / atom / stencil，**不改** `project.godot`、`*.tscn`、`*.gd`、`.git`、`.env` 与已导出的 `assets/pixelloom/` 文件。

**引擎无关**：以下第 0 节与 `export_project` 只适用于用户明确使用 Godot 4 并需要项目上下文的情况。其他引擎或普通项目：跳过第 0 节，直接 `list_recipes → get_recipe → compose_* → render_* → export_asset(format="png_sequence" | "spritesheet" | "zip")`，把导出物交给用户或放进其指定目录即可，不要要求用户绑定引擎。

## 0. 进入工程（可选，仅 Godot 4）

1. 若尚未初始化：`init_project(project_root="/abs/YourGame", name="...", style="dark_fantasy_16")`。
   - 幂等；只写 `.pixelloom/{project.json,style.json,SKILL.md}` 与 `assets/pixelloom/{icons,props,tiles,ui,vfx}/`。
   - 只读探测 Godot 4（`config_version=5`、`features 4.x`、视口、texture filter 建议），返回 `engine.hints`。
2. 已初始化：`get_project(include=["status","counts","style","drift"])` 查看风格版本、资产计数、stale 与漂移。
3. 需要换整体风格：`update_style(patch={...})`（full 档，也可直接 tools/call）；先看 `stale_assets`，**不会自动重渲染**。

## 1. 查目录（禁止猜测）

- `list_recipes(domain="art", kind="art.icon" | "art.prop" | "art.tileset" | "art.ui_panel" | "art.ui_button" | "art.ui_bar" | "art.ui_cursor")`
- `get_recipe(id)` → 看 `slots` 默认值/枚举、`example`。
- `list_recipes(domain="vfx")` → 特效配方；`list_atoms(domain="art"|"vfx")` → 原子（默认分页简要，detail="full" 看字段）。
- `list_palettes(detail="brief")` 或 `get_palette(id)`；仅使用风格 `palette_family` 内的色板。用户色板（`~/PixelLoom/user_palettes/`，用 `register_user_palette` 或 `pixelloom swap-palette` 创建）需先用 `update_style` 加入 `palette_family` 才能通过门禁；`allow_outside_style=true` 仅用于预览。

## 2. 组合 → 渲染（只入库，不写工程）

```text
compose_art(recipe_id="icon_fireball", slots={"palette":"fire_ember","size":24})
  → 检查 diagnostics、style.ok / violations、preview（预览图）
render_art(spec_hash="...", logical_id="icons/skills/fireball_24")
  → 返回 asset_id、files、style_check、godot hints；写 out/art/<name>-<hash>/，不写工程
```

- `compose_art` 规格非法返回 `ok:false` + `diagnostics[{path,code,message,hint,allowed?}]`，按 hint 修槽位，别硬试。
- `style.ok=false`：先换家族内色板或 `update_style` 扩展 `palette_family`；渲染阶段对家族外色板会直接 `E_STYLE_PALETTE`（除 `allow_outside_style=true`）。
- 图标 `size` 只取 16 或 24（独立配方，不做粗暴缩放）；道具/UI/地砖用配方默认尺寸。
- `compose_effect` / `render_effect` 走 VFX 配方；`render_effect` 同样支持 `logical_id` 绑定导出名（如 `vfx/hit/fireball_impact`）。
- `validate_spec(spec, lint=true)` 可随时离线校验与 lint；`render_batch(suite)`（full 档）+ `get_job(job_id)` 批量出变体。

## 3. 导出工程（安全覆盖 + 增量）

1. 先 `export_project(dry_run=true)`（默认即 dry-run）：
   - 看 `summary{added,updated,unchanged,conflict,removed,skipped_stale,skipped_placeholder}`、`changes`、`conflicts`。
   - `skipped_stale`：风格已更新但资产未重渲染 → 重新 `render_*` 或 `export_project(include_stale=true)`。
   - `skipped_placeholder`：`quality=placeholder` 默认拒绝导出；替换为 final。
2. 无冲突后 `export_project(dry_run=false)`：原子写入 `assets/pixelloom/`、`manifest.json`、`.pixelloom/export_state.json`、`history.jsonl`，递增 `export_revision`。
3. 出现 `conflict`（磁盘文件被手改或未登记）：**不要直接覆盖**；先向用户确认，必要时 `overwrite="force"` 或换 `logical_id`；`overwrite="fail"` 会整批中止。
4. 单资产即时落盘：`export_asset(asset_id=..., target="project", logical_id="...")`。

## 4. 交付门禁

- `check_style(scope="project", strict=true)` 必须 `ok=true`；失败按 `issues[{target,code,severity,message,hint}]` 修复后重新导出。
- `check_style(scope="asset", asset_id|logical_id=...)` 单资产检查；`strict=true` 把 warning 升级为 error。
- `check_style(scope="user_assets", source="project_dir"|"library")` 审计用户素材（非家族配色/半透明）。
- 用户素材统一配色用 `reskin_asset(source={path|asset_id|logical_id}, palette=..., action="preview")` 看对比图；确认后 `action="save", logical_id="icons/reskin/..."` 入库。**不改用户原文件、不把用户素材当程序生成。**

## 5. 资产命名与目录（`logical_id`）

| 类型 | logical_id 示例 | 导出布局（`res://assets/pixelloom/`） |
|---|---|---|
| 图标 16/24 | `icons/skills/fireball`、`icons/skills/fireball_24` | `<logical_id>.png` |
| 道具单帧 / 动画 | `props/dungeon/barrel` / `props/dungeon/torch` | `.png` / `spritesheet.png + metadata.json` |
| 地砖 16-tile | `tiles/dungeon/stone_floor` | `tileset.png + tileset.json + metadata.json` |
| UI 面板/按钮/条/光标 | `ui/panels/hud`、`ui/buttons/primary_normal`、`ui/cursor/pointer` | `<logical_id>.png`（九宫格/hotspot 见 manifest `metadata/godot`） |
| 特效 / 环境循环 | `vfx/skill/fireball`、`vfx/hit/fireball_impact`、`vfx/ambient/ember_drift` | `spritesheet.png + metadata.json + effect.json` |

manifest 条目含 `godot` hints（`texture / nine_patch / cursor / sprite_frames / tile_set`，`texture_filter:"nearest"`、`pivot`、`nine_slice`、`content_margin`、`hotspot`、`fps/loop/frame_count/columns`、`tile_size/autotile/tiles`）。

## 6. 绝对禁止 / 留给人手

- ❌ 生成或声称生成角色、Boss、NPC 立绘、行走/战斗动画、正式字体（标 `human-todo`；P0 的 `text_glyph` 仅调试点阵）。
- ❌ 复制上游品牌 / 第三方字体 / 网络素材；只用内置原创色板、Stencil 与程序化图形。
- ❌ 手改 `assets/pixelloom/` 已导出文件（会被 `E_FILE_SHA_MISMATCH` / conflict 拦截）。
- ❌ 把 `quality="placeholder"` 资产带入最终交付（门禁 `E_PLACEHOLDER_BLOCKED`）。

## 7. 验收清单

- [ ] `get_project` 风格版本/hash 与预期一致；`counts.stale == 0`（或已显式重渲染）。
- [ ] 每类资产 logical_id 稳定、无重复路径；图标核心项 16/24 双尺寸各自独立渲染。
- [ ] `export_project(dry_run=true)` 第二次全部 `unchanged`（幂等）。
- [ ] `check_style(scope="project")` → `ok=true`、`errors=0`、`warnings=0`（交付建议 `strict=true`）。
- [ ] manifest `conflicts=[]`；`assets/pixelloom/` 无孤儿文件；角色/字体等已标 `human-todo`。
- [ ] 向用户汇报：导出修订号、资产清单、Godot hints 用法、未生成项与后续人工项。
