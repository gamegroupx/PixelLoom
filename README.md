# PixelLoom

**免费 · 开源（MIT） · 面向所有做游戏的人**

PixelLoom 是一个像素美术与特效资产库 + 生成工具 + 本地素材管理器：
内置 **396 个程序化生成配方**（178 个特效 + 218 个图标/道具/地砖/UI 美术）、**324 套可浏览资产目录**（30 个主题套件）与 **24 套内置样例**，
可以通过 **AI Agent（MCP）**、命令行或本地页面直接生成、预览并导出你需要的像素素材；
同时可以把电脑里的图片、音频、视频、模型素材扫描索引成本地素材库，用一句中文就能搜到。

全部代码、配方与生成出的素材都以 **MIT** 许可证开源，可免费商用。不需要 GPU、Node 或 ffmpeg，Python 3.10+ 即可运行。

---

## 第一部分：功能与能力

### 1. 像素特效（VFX）

178 个特效配方，覆盖像素游戏最常用的战斗与演出反馈：

- 爆炸 / 火球 / 新星 / 余烬、命中 / 斩击 / 重击 / 处决、激光 / 光束 / 炮击、雷电 / 连锁闪电
- 拖尾 / 弹道 / 抛射物、蓄力 / 护盾 / 治疗 / 增益、Boss 技能预警 / 震屏 / 冲击波
- 环境氛围 / 天气 / 转场 / 位移、UI 提示 / 连击计数 / 按钮反馈

每个特效都是声明式 JSON（调色板 × 原子图层 × 时序事件），支持 **8 种元素变体**（火/冰/雷/风/毒/圣/暗/霓虹）、**用户素材换皮**与 **批量变体生成**。

### 2. 像素美术（Art）

218 个美术配方，覆盖游戏内常见的静态与 UI 素材：

- 图标（技能 / 物品 / 装备 / 状态）、道具（武器 / 药水 / 宝箱 / 材料）
- 地砖与地块、UI 面板 / 按钮 / 进度条 / 光标

带 StyleProfile 风格档与风格门禁，能保证同一项目里生成出来的素材配色和风格统一，并增量导出到 Godot 4 工程。

### 3. 资产目录与样例

- **324 套资产展示目录**：30 个主题套件（战斗反馈、Boss 战、元素技能、UI 套件等），内置 4 帧预览图，可在本地页面按分类/风格/关键词浏览与播放。
- **24 套完整样例**：帧序列、spritesheet、metadata、音效与配方随仓库提供，可直接打开查看或作为样例渲染导出。
- **扩展生成管线**：`pixelloom/expansion` 可按配方矩阵在本地批量生成 3,240 套资产（全量产物体积较大，通过 Release 提供下载，也可以本地一键重新生成）。

### 4. 确定性导出

- PNG 帧序列、Aseprite 兼容的 `spritesheet.png` + `metadata.json`
- Godot 4 `SpriteFrames` `.tres` 资源
- 每套特效自带 3 个程序合成骨架音（cast / impact / tail，峰值对齐事件帧）
- 每个导出包附 `LICENSE.txt`（来源与授权清单）与 `README.txt`

同一份 spec 永远得到完全相同的像素结果（确定性 seed），方便版本管理与回归校验。

### 5. AI Agent 原生接入（MCP + REST）

- **本地 MCP Server**：同时支持 **stdio** 与 **Streamable HTTP**，可接入 WorkBuddy、Trae、Qoder、Cursor、Claude 等 AI 编程助手。
- **REST API + 能力发现**：`GET /api/v1/discovery` 自描述全部能力、配方目录与接入方式；FastAPI 自动文档位于 `/docs`。
- 典型链路：`list_recipes → compose_effect / compose_art → render_effect / render_art → export_asset / export_project`。Agent 只要一句话，就能完成“找素材 → 生成 → 导出到你项目”的全流程。

### 6. 本地素材库（资源管理器）

- 识别任意本地文件夹原地建立索引（不移动、不复制文件），也支持上传素材入库。
- 支持图片、音频（音效/人声/音乐）、视频、3D 模型、动作文件。
- 中文自然语言检索（`"男声 洞穴 战斗"`），内置同义词与手工标签，毫秒级返回本地路径；可选接任意 OpenAI / Anthropic 兼容模型增强查询理解。
- 与资产生成打通：素材库里的图片可以作为“用户素材”参与特效换皮（只读引用，不复制原文件）。

### 7. 风格与工程上下文

- 可选绑定 Godot 4 项目：`init_project → compose/render → export_project`，增量落盘到 `assets/pixelloom/`，自动记录 manifest 与导出状态。
- 4 套内置 StyleProfile 预设，风格变更只走 `update_style`，可检查已有资产是否过期（stale）。

---

## 第二部分：快速开始（安装、配置与使用）

### 方式一：让 AI 帮你安装并启动（推荐）

把整个仓库目录交给能读取文件和运行终端的 AI 工具（或打开准备存放项目的目录），发送下面这段：

```text
请帮我在这台电脑上安装并启动 PixelLoom（一个开源像素美术与特效资产库）。
1. 优先使用当前目录已有的源码；没有的话从 https://github.com/gamegroupx/PixelLoom 下载或 git clone 到新目录。
2. 检查 Python 3.10+；在仓库根目录运行 python3 install.py（会自动创建 .venv 并安装依赖），或手动 pip install -r requirements.txt && pip install -e .。
3. 运行 python3 -m pixelloom serve 启动本地服务，确认 http://localhost:3000/api/v1/health 返回正常并保持运行。
4. 把 PixelLoom 接入我的 MCP 客户端：HTTP 使用 http://localhost:3000/mcp，或 stdio 使用命令 python3 -m pixelloom mcp。
5. 告诉我服务地址、素材库页面（http://localhost:3000/library/）以及如何重启。
```

### 方式二：手动安装

要求：Python 3.10+。

```bash
git clone https://github.com/gamegroupx/PixelLoom
cd PixelLoom

# 创建虚拟环境并安装依赖（推荐）
python3 install.py
# 或手动：
# python3 -m venv .venv && source .venv/bin/activate
# python -m pip install -r requirements.txt && python -m pip install -e .

# 启动本地服务（会自动打开浏览器）
python -m pixelloom serve --open
# 也可以直接用启动脚本：./start.sh（macOS 可双击 start.command，Windows 双击 start.bat）
```

启动后：

- **资产库页面**：`http://localhost:3000/` — 浏览、筛选、播放预览 324 套资产，查看调用示例
- **本地素材库**：`http://localhost:3000/library/` — 识别文件夹、上传、标签、中文检索
- **接入 Agent**：页面顶部「接入 Agent」标签，或下方 MCP 配置
- **REST API 文档**：`http://localhost:3000/docs`

### 接入你的 AI Agent（MCP）

**HTTP 方式**（先启动上面的本地服务）：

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

**stdio 方式**（不需要预先启动服务）：

```json
{
  "mcpServers": {
    "pixelloom": {
      "command": "python3",
      "args": ["-m", "pixelloom", "mcp"]
    }
  }
}
```

> 如果使用虚拟环境，把 `python3` 换成 `.venv/bin/python` 的绝对路径（Windows 为 `.venv\Scripts\python.exe`）。
> 更多客户端配置见 [examples/mcp-configs](examples/mcp-configs/) 与 [docs/MCP接入.md](docs/MCP接入.md)。

连上后可以直接对 Agent 说：

```text
用 PixelLoom 做一个火焰爆炸特效，导出 spritesheet 和 ZIP。
用 PixelLoom 生成一套冰霜主题的技能栏图标，导出到我的 Godot 项目。
```

### 命令行速览

```bash
python -m pixelloom demo                       # 最小可运行演示：生成示例特效、批量、导出、素材库联动
python -m pixelloom project-demo               # 《余烬守望》样例工程：图标/道具/地砖/UI/特效一整套
python -m pixelloom palettes                   # 列出色彩单元（调色板）
python -m pixelloom recipes --domain vfx       # 列出特效配方（--domain art 为美术配方）
python -m pixelloom compose --recipe explosion_core --palette fire_ember
python -m pixelloom render --recipe explosion_core --palette fire_ember
python -m pixelloom export <asset_id> --format zip
python -m pixelloom search "火焰 爆炸"          # 统一检索（生成素材 + 本地素材库）
python -m pixelloom sync                        # 把本地素材库的素材同步进统一检索
python -m pixelloom serve                       # 本地服务 + 预览页 + 素材库 + /mcp
python -m pixelloom mcp                         # stdio MCP Server
```

### 配置

首次启动会在 `~/PixelLoom/pixelloom.toml` 生成配置文件，可以修改：

- `[storage]`：索引与导出产物目录
- `[library]`：本地素材库主目录与索引目录（默认 `~/PixelLoom/library/`）
- `[server]`：本地服务监听地址与端口
- `[render]`：渲染并发、帧数/图层/粒子上限与批量变体上限
- `[search]` / `[llm]`：素材库检索分页与可选的大模型查询理解（任意 OpenAI / Anthropic 兼容接口）

仓库根目录的 [pixelloom.toml](pixelloom.toml) 是配置示例。环境变量 `PIXELLOOM_HOME` 可以指定另一套数据目录（测试或隔离环境）。完整说明见 [docs/使用指南.md](docs/使用指南.md)。

---

## 第三部分：贡献与详情

### 资产是怎么生成的

PixelLoom 不存储大量贴图文件，而是把素材描述成可组合的声明式 JSON，再由纯 numpy + Pillow 确定性渲染：

- **色彩单元（PaletteUnit）**：每个配色定义一组语义角色（主色/高光/阴影/能量色等），单帧严格限制在 6 色以内，天然符合像素画色数约定。
- **原子图层（Atom）**：爆炸、粒子、光线、环、字形、切割等基础绘制单元，由调色板角色驱动颜色。
- **时序事件（Timing / Act）**：帧数、FPS、前摇/命中/消散事件、命中停顿（freeze）、震屏幅度、击退位移。
- **配方（Recipe）**：把上面的参数按槽位（palette/power/size/seed 等）组合成一套完整特效或图标。
- **渲染与导出**：确定性渲染 → 质量门禁（色数/空帧/过曝/边缘溢出/循环接缝/确定性）→ 导出 PNG 序列、spritesheet、Godot `.tres` 与合成音效。
- **资产工厂**：`pixelloom/asset_factory.py` 与 `pixelloom/expansion/` 在配方之上做矩阵化批量生成（元素/尺寸/方向/风格组合），产出主题套件与更大规模的资产库。

完整原理、配方编写示例与批量生成命令见 **[docs/资产与生成.md](docs/资产与生成.md)**。

### 如何贡献

- **提交自己的素材/配方**：新增 `pixelloom/recipes/builtin/*.json` 或 `pixelloom/art/stencils/*.json`，或通过 `compose` / `render` 产出新的样例放到 `pixelloom/samples/`；提 PR 时附上预览图与生成命令。
- **提交你生成的整套资产**：打包脚本可以把全量生成产物打成 zip，上传到 GitHub Release 供直接下载；仓库只保留生成代码、配方、样例与预览图。见 [docs/贡献指南.md](docs/贡献指南.md)。
- **修 Bug / 加能力**：欢迎提 Issue 与 PR；改动后请运行测试：

```bash
python -m pip install -e ".[test]"
python -m pytest -q
```

### 目录结构

```text
pixelloom/                核心包（配方/渲染/导出/素材库/MCP/服务）
  recipes/builtin/      内置配方（特效 + 美术）
  palettes/builtin/     内置调色板
  art/stencils/         美术模板定义
  patterns/             资产模式（受击反馈/弹道/连击/元素变体/换皮）
  expansion/            扩展生成管线（可扩展到 3,240 套）
  library/              本地素材管理器（扫描/索引/检索 + /library 页面）
  samples/              24 套完整样例资产与配方
  showcase_data/        324 套展示目录与预览图
  service/              FastAPI 服务（REST + /mcp + 页面）
  mcp/                  MCP 工具定义与处理
  web/                  资产库页面
  asset_factory.py      批量资产工厂
docs/                   使用、MCP 接入、资产生成与贡献文档
examples/mcp-configs/   常见 MCP 客户端配置示例
tests/                  自动化测试
scripts/                MCP 冒烟测试、发布打包脚本
```

### 文档

- [docs/使用指南.md](docs/使用指南.md) — 页面功能、命令行、素材库、项目上下文与常见问题
- [docs/MCP接入.md](docs/MCP接入.md) — MCP 客户端配置、工具面与 Agent 工作流
- [docs/资产与生成.md](docs/资产与生成.md) — 生成原理、配方编写、批量工厂与扩展管线
- [docs/贡献指南.md](docs/贡献指南.md) — 开发环境、测试、提交 PR 与发布 Release
- [AGENTS.md](AGENTS.md) — 面向 AI Agent 的使用与安装指引
- [CHANGELOG.md](CHANGELOG.md) — 版本变更

### 许可证与致谢

本项目及其生成的美术/音效素材以 **MIT** 许可证开源，详见 [LICENSE](LICENSE)。设计思路参考了部分开源像素特效项目，见 [pixelloom/THIRD_PARTY_NOTICES.md](pixelloom/THIRD_PARTY_NOTICES.md)。
