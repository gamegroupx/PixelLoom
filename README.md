# PixelLoom

**免费开源（MIT）的像素美术与特效创作工具，同时提供本地素材管理**

PixelLoom 用于制作像素风格的特效、技能表现、图标、道具、地砖和 UI，也能管理本地的图片、音频、视频、3D 模型和动作文件。内置 396 个程序化生成配方（178 个特效 + 218 个美术素材）、12 套配色方案、324 套展示资产和 24 套完整样例，配色与参数可调整，生成结果可导出为 PNG 序列帧、Aseprite 兼容图集和元数据，直接用于任意游戏引擎、Web 或小游戏项目。

工具提供本地页面、命令行、REST 接口和 MCP 服务：既可独立使用，也可通过标准 MCP 协议接入任意支持 MCP 的 AI 工具或 Agent（不限定客户端）。全部代码和生成素材采用 MIT 许可证，可免费商用；运行只需要 Python 3.10 或更高版本，不需要 GPU、Node 或 ffmpeg。

## 功能

### 像素特效
内置 178 个特效配方，覆盖战斗反馈与技能演出：爆炸、火球、新星、命中、斩击、重击、处决、弹道、拖尾、激光、雷电、护盾、治疗、Boss 技能预警、冲击波、连击计数、环境氛围、天气、转场和 UI 提示等。每个特效由配色、原子图层和时序事件组成，支持 8 种元素变体（火、冰、雷、风、毒、圣、暗、霓虹），可批量生成不同强度、尺寸和方向的版本。

### 像素美术
内置 218 个美术配方，覆盖技能、物品、装备、状态图标，武器、药水、宝箱、材料等道具，地砖，以及 UI 面板、按钮、进度条和光标。图标支持 16px 和 24px 两种原生尺寸，配方基于字符网格模板绘制。

### 本地素材库
可以识别任意素材文件夹并原地建立索引，不移动、不复制、不修改原文件。支持图片、音频（音效、人声、背景音乐）、视频、3D 模型和动作文件，支持中文自然语言检索、分类筛选、手动标签、上传和音频波形查看。素材库中的图片可以作为用户素材参与特效换皮，也可以从中提取主色生成专用配色。生成的素材与已有素材可在同一个检索入口中找到。

### 配色与风格
提供 12 套内置配色方案，覆盖火、冰、雷、风、毒、圣、暗、霓虹及常用 UI 配色。支持创建自定义配色（手动填写或从图片自动取色），让生成结果贴合已有美术风格。另有 4 套风格预设，可以通过可选的项目上下文统一管理整套素材的配色与风格，并检查是否存在风格偏离（Godot 4 工程可直接绑定为项目，其他引擎可只使用配色与门禁）。

### 导出与使用
生成结果以通用格式输出：PNG 序列帧、Aseprite 兼容图集（spritesheet + metadata）、zip 包，以及程序合成的起手、命中、收尾三类音效，并附带来源与授权清单。输出与引擎无关，任何游戏引擎、Web 或小游戏都能直接使用，不需要绑定引擎或安装插件。

导出的 `metadata.json` 记录播放帧率（`meta.pixelloom.fps`）、事件帧（`meta.pixelloom.events` 与 `meta.frameTags`）、动作时序（`meta.pixelloom.act`，含命中停顿、震屏、击退等参数）和音效位置，可用于对齐游戏内的动作节奏与打击反馈。

如果使用 Godot 4，还可以可选地把工程绑定为项目上下文：导出时按清单增量同步到 `assets/pixelloom/`，每个特效附带可直接拖入场景的 `.tres`（SpriteFrames）；重复执行不会重复写入，风格更新后可重新生成并同步，不会改动工程原有的场景、脚本和资源文件。其他引擎不需要这一步，直接使用通用导出物即可。

### AI 工具接入
通过 MCP 协议（stdio 或 HTTP）接入 AI 工具，也可以用 REST 接口和命令行完成同样的操作。AI 可以查询配方与配色、生成预览、按需调整参数、检索和整理本地素材、同步素材库、导出素材、检查风格以及批量生成。默认提供 15 个核心工具，可切换为 23 个工具的完整工具集，另有扩展工具集用于扩展资产的查看、推荐与调整；具体工具清单可通过自描述接口查询。

## 素材管理

面对已有素材，PixelLoom 只建立索引，不移动、不复制、不修改原文件。

- **登记**：打开本地素材库页面（`http://localhost:3000/library/`），点「识别文件夹」选择电脑里的素材文件夹；也可以把文件放进 `~/PixelLoom/library/assets/` 并在页面拖拽上传，或运行 `python -m pixelloom register-library --path <目录> --label <名称>`。登记后自动在后台扫描，不需要搬动原文件。
- **查找与整理**：扫描完成后即可在页面搜索框用中文检索（如「男声 洞穴 战斗」「命中 音效」），也支持按类型与目录筛选、手动标签和音频波形查看；音频会自动区分音效、人声和背景音乐。
- **检索范围**：素材库页面和 `/library/api/v1/search` 直接检索本地素材；统一检索（`/api/v1/search`、`pixelloom search`、MCP `search_assets`）合并生成素材与本地素材，本地素材运行一次 `python -m pixelloom sync`（或调用 `sync_library`）同步后即可查到。
- **复用**：素材可作为用户素材参与特效换皮，也可从图片自动取色生成配色；换皮产物是新的生成素材，原图保持不变。
- **维护**：索引位于 `~/PixelLoom/library/.index/`，可以随时删除后重新扫描，不影响原始文件。

## 自定义与扩展

- **调整参数**：同一配方修改配色、强度、尺寸、方向或随机种子即可得到不同效果；8 元素变体可一次生成整套主题。
- **素材换皮**：基于已有图片生成叠加系统特效的版本，或将素材配色统一到指定配色。
- **新增特效与图标**：复制最接近的配方 JSON，调整槽位、时序事件和图层，或新增美术字符模板；用 `validate`、`check`、`render` 逐步验证。自定义配方目录可通过环境变量 `PIXELLOOM_RECIPE_DIR` 指定。
- **自定义配色**：在 `~/PixelLoom/user_palettes/` 放置配色文件，或运行 `python -m pixelloom swap-palette` 注册（支持从图片自动取色），生成时通过 `--palette <id>` 使用。配色校验规则见 [docs/使用指南.md](docs/使用指南.md) 第 5 节。
- **批量与扩展**：内置批量任务一次最多生成 64 个变体；扩展管线 `pixelloom/expansion` 可在本地生成 3,240 套扩展资产目录。仓库附带 24 套完整样例和 324 套展示资产，可作为参考。

## 第一次使用

整个流程不需要写代码，也不需要安装 Git。

### 准备工作：确认 Python 版本

PixelLoom 需要 **Python 3.10 或更高版本**。打开终端（Windows 用 PowerShell 或 cmd），输入 `python3 --version`（Windows 输入 `python --version`）：

```bash
python3 --version
```

- 显示 3.10 及以上：可以直接进入下一步。
- 显示 3.9 或更低，或者提示找不到命令：先到 [python.org/downloads](https://www.python.org/downloads/) 下载 Python 3.11 或更新版本安装（Windows 安装时勾选 **Add python.exe to PATH**）；使用 macOS 也可以运行 `brew install python@3.12`。装好后再用新版本重新打开终端操作。

### 第 1 步：下载 PixelLoom

两种方式任选其一：

- **浏览器下载**：打开 [GitHub 仓库页面](https://github.com/gamegroupx/PixelLoom)，点击绿色 **Code** 按钮 → **Download ZIP**，不需要安装 Git。
- **压缩包**：如果已经拿到 `pixelloom-0.2.0.zip`，直接保存即可。

把压缩包解压到一个固定文件夹（例如「文档 / PixelLoom」），后面所有操作都在这个文件夹里进行。

### 第 2 步：让 AI 助手安装、启动并连接

如果使用支持 MCP 的 AI 工具（任意兼容 MCP 的客户端、IDE 助手、桌面助手或自建 Agent 均可，不限定具体产品），这一步可以完全交给它完成：

1. 用 AI 助手打开刚解压出来的 PixelLoom 文件夹。
2. 新建对话，发送下面这段话：

```text
请帮我安装并启动 PixelLoom：进入当前 PixelLoom 文件夹，安装依赖并启动本地服务（启用完整工具集 --toolset full），确认 http://localhost:3000/api/v1/health 返回正常；然后把 PixelLoom 接入当前 AI 工具的 MCP，地址是 http://localhost:3000/mcp。完成后告诉我资产库页面和素材库页面的地址。
```

AI 会检查 Python 版本、运行安装脚本、启动本地服务，并给出 MCP 配置。成功后：

- 资产库页面：`http://localhost:3000/`（可以看到 324 套展示资产）
- 本地素材库：`http://localhost:3000/library/`

### 第 3 步：在游戏工程里做第一件特效

1. 用同一个 AI 助手打开自己的游戏工程文件夹（任意引擎或项目目录均可），新建对话。
2. 发送下面这句话：

```text
用 PixelLoom 给这个游戏工程做一个火焰爆炸特效。先给我看预览，我确认后再导出并放进这个工程，然后告诉我怎么在游戏里使用。
```

3. AI 会先查询配方、生成预览；确认后把导出物放进工程（通用 PNG 序列 / 图集 / metadata / zip 可直接用于任何引擎；Godot 4 工程还会同时得到可拖入场景的 `.tres`）。如果工程绑定了项目上下文，文件会出现在 `assets/pixelloom/`；其他引擎可以放到任意资源目录。如果不满意，可以让它换配色、换配方或调整大小后重新生成。

也可以在对话里直接提高要求，例如：「做一个冰霜大范围的技能冲击波，配色参考 `fire_ember`」「给我的技能栏生成 16px 的图标」「把爆炸的震屏和停顿时长调强一点」。所有生成结果都可以在 `http://localhost:3000/` 里浏览和播放。

### 第 4 步：管理已有的美术、音效素材

1. 打开 `http://localhost:3000/library/`，点「识别文件夹」选择存放素材的文件夹（例如游戏的 `assets/` 目录）。
2. 等页面提示扫描完成后，在搜索框输入中文，例如「火」「命中」「按钮」，就能找到自己的图片或音效，页面会给出本地路径并支持播放预览。
3. 需要时可以让 AI 助手用这些素材做特效换皮，或从图片中提取配色生成专用配色。

### 手动启动（不使用 AI 助手时）

在解压后的 PixelLoom 文件夹里运行：

```bash
# macOS / Linux
python3 install.py
.venv/bin/python -m pixelloom serve --open

# Windows PowerShell
python install.py
.venv\Scripts\python.exe -m pixelloom serve --open
```

也可以直接双击文件夹里的启动脚本：macOS 双击 `start.command`，Windows 双击 `start.bat`（首次使用前仍需先运行一次 `install.py` 安装依赖）。

服务默认监听 `http://127.0.0.1:3000`。如果端口被占用，可以加 `--port 3100` 换一个端口；需要完整工具集（素材库同步、批量、换皮、更新风格等）时，在启动命令后加 `--toolset full`，例如 `.venv/bin/python -m pixelloom serve --open --toolset full`。

### 常见卡点

- **运行 `python3 install.py` 提示需要 Python 3.10 或更高版本**：按上面的「准备工作」安装新版 Python，再用新版重新运行。安装脚本会自动重新创建虚拟环境。
- **启动后浏览器打不开页面**：确认终端里服务仍在运行，并检查地址和端口是否与启动时输出的一致（默认 `http://127.0.0.1:3000`）。
- **AI 助手里看不到 PixelLoom 工具**：确认本地服务正在运行，然后重启 AI 工具或重新加载 MCP 配置；stdio 方式需要把配置里的 `python3` 换成装好依赖的解释器绝对路径（例如 `.venv/bin/python`）。
- **想同步素材库、批量生成或换皮**：这些功能在完整工具集里，用 `--toolset full` 启动服务即可。

## 接入 AI 工具（MCP）

**HTTP 方式**（先启动本地服务）：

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

**stdio 方式**（不需要预先启动服务；把 `command` 换成 `.venv` 解释器的绝对路径）：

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

把上面的 JSON 放进 AI 工具的 MCP 设置中并重启客户端。`command` 不能只写 `python3`：系统里的 `python3` 可能没装 PixelLoom 依赖，也可能版本低于 3.10。在 macOS / Linux 上，先进入 PixelLoom 文件夹运行 `pwd` 查看文件夹路径，再把 `command` 写成 `<该路径>/.venv/bin/python`；Windows 写成 `<该路径>\.venv\Scripts\python.exe`。`--toolset full` 可省略，省略时提供 15 个核心工具。更多客户端配置见 [examples/mcp-configs](examples/mcp-configs/) 与 [docs/MCP接入.md](docs/MCP接入.md)。

## 命令行常用命令

以下命令都在 PixelLoom 文件夹里执行；`python` 指装好依赖的解释器（激活虚拟环境后用 `python`，或直接写 `.venv/bin/python`）。

```bash
python -m pixelloom serve                                   # 本地服务 + 页面 + 素材库 + /mcp
python -m pixelloom serve --toolset full                    # 同上，HTTP MCP 启用完整工具集
python -m pixelloom mcp --toolset full                      # stdio MCP 服务（完整工具集）
python -m pixelloom register-library --path assets --label my_assets   # 登记素材目录
python -m pixelloom search "火焰 爆炸"                       # 统一检索
python -m pixelloom sync                                    # 同步本地素材库到统一检索
python -m pixelloom palettes                                # 查看配色方案
python -m pixelloom recipes --domain vfx                    # 查看特效配方（--domain art 为美术配方）
python -m pixelloom render --recipe explosion_core --palette fire_ember
python -m pixelloom export <asset_id> --format zip          # zip / spritesheet / png_sequence / godot
python -m pixelloom swap-palette --asset-id a_xxx --palette-id user_my_style --name "画面风格"
```

配置在 `~/PixelLoom/pixelloom.toml`，首次启动自动生成；生成产物默认在 `~/PixelLoom/out/`；素材库默认目录为 `~/PixelLoom/library/assets/`。更多命令见 [docs/使用指南.md](docs/使用指南.md)。

## 文档与许可

- [docs/使用指南.md](docs/使用指南.md) — 页面功能、命令行、素材库、自定义配色与常见问题
- [docs/MCP接入.md](docs/MCP接入.md) — MCP 配置、工具集与素材库调用方式
- [docs/资产与生成.md](docs/资产与生成.md) — 生成原理、配方编写与批量扩展
- [docs/贡献指南.md](docs/贡献指南.md) — 开发环境、测试与发布流程
- [AGENTS.md](AGENTS.md) — 面向 AI 工具的完整使用指引
- [CHANGELOG.md](CHANGELOG.md) — 版本变更

全部代码与生成的美术、音效素材采用 **MIT** 许可证，可免费商用，详见 [LICENSE](LICENSE)。
