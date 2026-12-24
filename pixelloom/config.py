"""PixelLoom 配置加载与目录解析。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib

PKG_DIR = Path(__file__).resolve().parent
APP_NAME = "PixelLoom"
CONFIG_NAME = "pixelloom.toml"

DEFAULT_TOML = """# PixelLoom 配置文件
# 相对路径都相对于本文件所在目录。

[storage]
# 目录库（SQLite WAL），可随时删掉重建
index = ".pixelloom"
# 产物输出根目录（生成素材落在 <out>/<kind>/<slug>-<hash8>/）
out = "out"

[library]
# 素材库主目录：把你自己的图片/音频/视频/模型素材放进来（或通过界面注册任意文件夹）
root = "library/assets"
# 素材库索引目录：可随时删掉，下次扫描重建
index = "library/.index"

[server]
host = "127.0.0.1"
# 本地服务默认端口 3000；可用 --port 或 PIXELLOOM_PORT 改任意空闲端口
port = 3000
# 对外展示的访问地址（经反向代理或局域网访问时填写）；留空按 host:port 推导
public_url = ""

[render]
concurrency = 2
max_frames = 128
max_layers = 32
max_particles = 20000
timeout_seconds = 10
batch_max_variants = 64

[search]
# 素材库检索每页条数
page_size = 30
# 查询词自动带上内置同义词，按较低权重参与打分
synonyms_enabled = true

[llm]
# 可选：云端大模型做素材库检索的查询理解（任意 OpenAI / Anthropic 兼容接口）。
# 留空则全程本地规则、不联网；模型只收到你的查询文字，不会收到素材文件。
protocol = "openai"
base_url = ""
api_key = ""
model = ""
"""


@dataclass
class Settings:
    home: Path
    index_dir: Path
    out_dir: Path
    library_root: Path
    library_index_dir: Path
    host: str = "127.0.0.1"
    port: int = 3000
    public_url: str = ""
    render_concurrency: int = 2
    max_frames: int = 128
    max_layers: int = 32
    max_particles: int = 20000
    timeout_seconds: float = 10.0
    batch_max_variants: int = 64
    page_size: int = 30
    synonyms_enabled: bool = True
    llm_protocol: str = "openai"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_source: str = "config"
    toolset: str = "core"
    project_root: str = ""
    allowed_project_roots: str = ""
    current_project_id: str = ""
    created: bool = field(default=False)

    @property
    def db_path(self) -> Path:
        return self.index_dir / "pixelloom.db"

    @property
    def library_db_path(self) -> Path:
        return self.library_index_dir / "index.db"

    @property
    def library_wave_dir(self) -> Path:
        return self.library_index_dir / "waveforms"

    @property
    def library_web_dir(self) -> Path:
        return PKG_DIR / "library" / "web"

    @property
    def base_url(self) -> str:
        if self.public_url:
            return self.public_url.rstrip("/")
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"http://{host}:{self.port}"

    @property
    def web_dir(self) -> Path:
        return PKG_DIR / "web"

    def ensure_dirs(self) -> None:
        self.index_dir.mkdir(parents=True, exist_ok=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.library_root.mkdir(parents=True, exist_ok=True)
        self.library_index_dir.mkdir(parents=True, exist_ok=True)
        self.library_wave_dir.mkdir(parents=True, exist_ok=True)


def resolve_home(explicit: str | Path | None = None) -> Path:
    """默认 home 固定为用户目录 ~/PixelLoom，避免污染仓库或安装包。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("PIXELLOOM_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return Path.home() / APP_NAME


def _resolve_path(home: Path, value: str, default: str) -> Path:
    p = Path(value or default).expanduser()
    if not p.is_absolute():
        p = home / p
    return p.resolve()


def _llm_env(name: str) -> str:
    return os.environ.get(f"PIXELLOOM_LLM_{name}", "").strip()


def load(home: str | Path | None = None) -> Settings:
    home_path = resolve_home(home)
    home_path.mkdir(parents=True, exist_ok=True)
    toml_path = home_path / CONFIG_NAME
    created = False
    if not toml_path.exists():
        toml_path.write_text(DEFAULT_TOML, encoding="utf-8")
        created = True

    with toml_path.open("rb") as fh:
        raw = tomllib.load(fh)

    storage = raw.get("storage", {})
    srv = raw.get("server", {})
    rend = raw.get("render", {})
    lib = raw.get("library", {})
    srch = raw.get("search", {})
    llm = raw.get("llm", {})

    settings = Settings(
        home=home_path,
        index_dir=_resolve_path(home_path, storage.get("index", ".pixelloom"), ".pixelloom"),
        out_dir=_resolve_path(home_path, storage.get("out", "out"), "out"),
        library_root=_resolve_path(home_path, lib.get("root", "library/assets"), "library/assets"),
        library_index_dir=_resolve_path(home_path, lib.get("index", "library/.index"), "library/.index"),
        host=os.environ.get("PIXELLOOM_HOST", srv.get("host", "127.0.0.1")),
        port=int(os.environ.get("PIXELLOOM_PORT", srv.get("port", 3000))),
        public_url=os.environ.get("PIXELLOOM_PUBLIC_URL", srv.get("public_url", "")),
        render_concurrency=max(1, int(rend.get("concurrency", 2))),
        max_frames=int(rend.get("max_frames", 128)),
        max_layers=int(rend.get("max_layers", 32)),
        max_particles=int(rend.get("max_particles", 20000)),
        timeout_seconds=float(rend.get("timeout_seconds", 10)),
        batch_max_variants=int(rend.get("batch_max_variants", 64)),
        page_size=int(srch.get("page_size", 30)),
        synonyms_enabled=bool(srch.get("synonyms_enabled", True)),
        llm_protocol=_llm_env("PROTOCOL") or str(llm.get("protocol", "openai")),
        llm_base_url=_llm_env("BASE_URL") or str(llm.get("base_url", "")),
        llm_api_key=_llm_env("API_KEY") or str(llm.get("api_key", "")),
        llm_model=_llm_env("MODEL") or str(llm.get("model", "")),
        llm_source="env" if _llm_env("API_KEY") else "config",
        toolset=str(os.environ.get("PIXELLOOM_TOOLSET", srv.get("toolset", "core")) or "core").lower(),
        project_root=str(os.environ.get("PIXELLOOM_PROJECT_ROOT", "") or ""),
        allowed_project_roots=str(os.environ.get("PIXELLOOM_ALLOWED_ROOTS", "") or ""),
        created=created,
    )
    settings.ensure_dirs()
    return settings
