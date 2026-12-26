"""可选项目上下文：.pixelloom/ 配置、StyleProfile、风格审计、项目导出与换皮。"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from . import ENGINE_VERSION, __version__
from .catalog import db
from .palettes import load_palettes_for
from .style import (
    DEFAULT_STYLE_ID,
    STYLE_PRESETS,
    StyleError,
    apply_style_patch,
    build_style,
    check_asset_against_style,
    describe_style_result,
    palette_snapshot_for,
    style_summary,
)

MAX_ASSETS = 2000
MAX_EXPORT_MB = 64
SKILL_FILENAME = "SKILL.md"


class ProjectError(Exception):
    def __init__(self, code: str, message: str, hint: str = "", path: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.path = path

    def to_result(self) -> dict:
        return error_result(self.code, self.message, self.hint, path=self.path)


def error_result(code: str, message: str, hint: str = "", *, path: str = "", **extra) -> dict:
    err = {"code": code, "message": message, "hint": hint, "retryable": False}
    if path:
        err["path"] = path
    err.update(extra)
    return {"ok": False, "error": err}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{secrets.token_hex(4)}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _atomic_write_json(path: Path, obj: Any) -> None:
    _atomic_write(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _now() -> float:
    return round(time.time(), 3)


def _within(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _allowed_root(settings, root: Path) -> bool:
    raw = getattr(settings, "allowed_project_roots", "") or ""
    if not raw:
        return True
    roots = [p for p in raw.replace(";", os.pathsep).split(os.pathsep) if p.strip()]
    if not roots:
        return True
    return any(_within(Path(r).expanduser().resolve(), root) or root.resolve() == Path(r).expanduser().resolve() for r in roots)


# ---------------------------------------------------------------- 工程文件与上下文
def _pixelloom_dir(root: Path) -> Path:
    return root / ".pixelloom"


def _assets_dir(root: Path, asset_root: str = "assets/pixelloom") -> Path:
    return root / asset_root


def _write_skill_md(loom_dir: Path) -> Path:
    path = loom_dir / SKILL_FILENAME
    text = SKILL_TEXT
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        _atomic_write(path, text.encode("utf-8"))
    return path


SKILL_TEXT = """# PixelLoom 美术与特效（项目 Skill）
0. 接入：宿主已调用 init_project；工程上下文在 .pixelloom/（project.json / style.json），只读，不手改。
1. 先查后做：get_project → list_recipes(domain="art"|"vfx") / get_recipe；禁止发明 recipe/palette/atom/slot。
2. 工程已绑定：资产继承 .pixelloom/style.json；风格级改动只用 update_style(patch)。
3. 标准链路：compose_art/effect → 看 diagnostics 与预览 → render_art/effect(spec_hash, logical_id)。
4. render_* 只入库；每批末尾 export_project(dry_run=true) 看 summary/conflicts → 无冲突再 dry_run=false。
5. 角色、Boss、立绘、字体不由程序化生成：在 asset-plan 标 user / human-todo；用户占位只用 reskin_asset 统一配色。
6. 交付门禁：check_style(scope="project").ok=true；不要手改 assets/pixelloom/ 已导出文件（会被判 conflict）。
7. 只读 manifest.json 的引擎 hints 供工程接线；不触碰用户工程配置、场景、脚本与 .git。
"""


def detect_godot(root: Path) -> dict:
    """只读探测 Godot 4 工程（不读取脚本、密钥或任意文件内容）。"""
    pg = root / "project.godot"
    det = {
        "name": "godot4",
        "detected": False,
        "version": "",
        "viewport": None,
        "texture_filter": "",
        "res_root": "res://assets/pixelloom",
        "existing_assets": [],
        "hints": [],
    }
    if not pg.is_file():
        det["hints"] = ["texture_filter=nearest", "tile_size=16"]
        return det
    try:
        text = pg.read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        return det
    config_version = ""
    features: list[str] = []
    viewport_w = viewport_h = None
    filter_val = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("config_version="):
            config_version = line.split("=", 1)[1].strip()
        elif line.startswith("config/features="):
            for token in line.split("=", 1)[1].strip().strip("PackedStringArray()").split(","):
                t = token.strip().strip('"').strip("'")
                if t:
                    features.append(t)
        elif line.startswith("window/size/viewport_width="):
            try:
                viewport_w = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("window/size/viewport_height="):
            try:
                viewport_h = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif "default_texture_filter=" in line:
            filter_val = line.split("=", 1)[1].strip()
    det["detected"] = config_version == "5"
    gv = next((f for f in features if f[:1].isdigit()), "")
    det["version"] = gv
    if viewport_w and viewport_h:
        det["viewport"] = {"width": viewport_w, "height": viewport_h}
    det["texture_filter"] = filter_val
    assets = root / "assets"
    if assets.is_dir():
        try:
            det["existing_assets"] = sorted([p.name for p in assets.iterdir() if p.is_dir()])[:12]
        except OSError:
            pass
    hints: list[str] = []
    if filter_val != "0":
        hints.append("texture_filter=nearest")
    if viewport_w and viewport_h:
        hints.append(f"viewport={viewport_w}x{viewport_h}")
    hints.append("tile_size=16")
    if det["detected"] and gv:
        hints.append(f"godot={gv}")
    det["hints"] = hints[:4]
    return det


def detect_library(settings) -> dict:
    try:
        from .catalog import library_bridge

        state = library_bridge.library_state(settings)
        return {
            "mode": "linked" if state.get("available") else "standalone",
            "configured": bool(state.get("configured")),
            "available": bool(state.get("available")),
            "reason": state.get("reason", ""),
            "user_sources": int(state.get("user_assets", 0) or 0),
        }
    except Exception as exc:  # noqa: BLE001
        return {"mode": "standalone", "configured": False, "available": False, "reason": str(exc), "user_sources": 0}


def _project_config(root: Path) -> dict | None:
    return _read_json(_pixelloom_dir(root) / "project.json")


def _load_style_file(root: Path) -> dict | None:
    return _read_json(_pixelloom_dir(root) / "style.json")


def _style_from_arg(settings, style_arg: Any, *, pixel_scale: int | None = None, icon_size: int | None = None, tile_size: int | None = None) -> dict:
    palettes = load_palettes_for(settings)
    preset = DEFAULT_STYLE_ID
    patch: dict | None = None
    if isinstance(style_arg, str) and style_arg:
        if style_arg in STYLE_PRESETS:
            preset = style_arg
        else:
            # 允许用户自定义 style id：以默认预设 + patch.id 生成
            patch = {"id": style_arg, "name": style_arg}
            preset = DEFAULT_STYLE_ID
    elif isinstance(style_arg, dict):
        data = copy.deepcopy(style_arg)
        preset = str(data.pop("preset", data.pop("base", DEFAULT_STYLE_ID)) or DEFAULT_STYLE_ID)
        if "style_id" in data and "id" not in data:
            data["id"] = data.pop("style_id")
        if "style_version" in data and "version" not in data:
            data.pop("style_version", None)
        patch = data
    style = build_style(preset, patch, palettes, version=1)
    if pixel_scale is not None or icon_size is not None or tile_size is not None:
        sp = pixel_scale if pixel_scale is not None else style.get("pixel_scale", 4)
        sizes = dict(style["rules"].get("sizes") or {})
        if icon_size is not None:
            sizes["icon"] = sorted({int(icon_size), 16, 24})
        if tile_size is not None:
            sizes["tile"] = [int(tile_size)]
        style = apply_style_patch(style, {"pixel_scale": int(sp), "rules": {"sizes": sizes}}, palettes, bump_version=False)
        style["version"] = 1
        style["hash"] = __import__("pixelloom.style", fromlist=["compute_style_hash"]).compute_style_hash(style)
    return style


def _save_style_db(conn, style: dict) -> None:
    conn.execute(
        """INSERT INTO fx_styles(style_hash, style_id, version, json, created_at) VALUES(?,?,?,?,?)
           ON CONFLICT(style_hash) DO UPDATE SET version=excluded.version, json=excluded.json""",
        (style.get("hash", ""), style.get("id", ""), int(style.get("version", 1)), json.dumps(style, ensure_ascii=False), _now()),
    )
    conn.commit()


def _save_project_db(conn, cfg: dict, root: Path) -> None:
    st = cfg.get("style") or {}
    now = _now()
    conn.execute(
        """INSERT INTO fx_projects(project_id, root, name, engine, style_id, style_version, style_hash, export_revision, created_at, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(project_id) DO UPDATE SET root=excluded.root, name=excluded.name, engine=excluded.engine,
             style_id=excluded.style_id, style_version=excluded.style_version, style_hash=excluded.style_hash,
             export_revision=excluded.export_revision, updated_at=excluded.updated_at""",
        (
            cfg["project_id"], str(root), cfg.get("name", ""), cfg.get("engine", "godot4"),
            st.get("id", ""), int(st.get("version", 1)), st.get("hash", ""),
            int(cfg.get("export_revision", 0)), float(cfg.get("created_at", now)), float(cfg.get("updated_at", now)),
        ),
    )
    conn.commit()


def _rebuild_ledger_from_manifest(conn, root: Path, cfg: dict) -> int:
    """从既有 manifest 重建项目台账（fx_project_assets）。

    全新 PIXELLOOM_HOME 解压带 manifest.json 的工程时，DB 中没有该项目的资产行；
    以 manifest 条目补登记，使 get_project 计数与 export_project 汇总反映实际资产。
    """
    pid = cfg.get("project_id")
    if not pid:
        return 0
    assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
    manifest = _read_json(assets_root / "manifest.json") or {}
    entries = [e for e in (manifest.get("assets") or []) if e.get("logical_id")]
    if not entries:
        return 0
    existing = {
        r["logical_id"]
        for r in conn.execute("SELECT logical_id FROM fx_project_assets WHERE project_id=?", (pid,)).fetchall()
    }
    if existing:
        # 台账已存在时不补写：已删除的台账行（如 full+prune 前的手动移除）不应被 manifest 复活
        return 0
    now = _now()
    added = 0
    for e in entries:
        lid = e.get("logical_id")
        if not lid:
            continue
        status = "deprecated" if e.get("status") == "deprecated" else "active"
        conn.execute(
            """INSERT OR IGNORE INTO fx_project_assets(project_id, logical_id, asset_id, kind, title, domain, version, spec_hash, style_hash, status, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid, lid, e.get("asset_id", ""), e.get("kind", ""), e.get("title", lid),
                e.get("domain", "art"), int(e.get("version", 1) or 1), e.get("spec_hash", ""),
                e.get("style_hash", ""), status, float(e.get("updated_at", now) or now),
            ),
        )
        added += 1
    if added:
        conn.commit()
    return added


def _ensure_project_registered(settings, root: Path, cfg: dict, style: dict) -> None:
    """按 .pixelloom/project.json 自动登记/重绑工程根：DB 缺行或路径变化（复制/迁移）时以当前 root 为准。"""
    pid = cfg.get("project_id")
    if not pid:
        return
    conn = db.connect(settings.db_path)
    try:
        row = conn.execute("SELECT root FROM fx_projects WHERE project_id=?", (pid,)).fetchone()
        same_root = bool(row and row["root"] and Path(row["root"]).resolve() == root.resolve())
        if not same_root:
            _save_style_db(conn, style)
            _save_project_db(conn, cfg, root)
        _rebuild_ledger_from_manifest(conn, root, cfg)
    finally:
        conn.close()


def _project_root_arg(settings, project_root: str | None) -> Path:
    raw = project_root or getattr(settings, "project_root", "") or ""
    if not raw:
        raise ProjectError("E_PROJECT_REQUIRED", "缺少 project_root", "传入工程根目录绝对路径（含工程配置文件的目录）", "/project_root")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (Path.cwd() / p)
    p = p.resolve()
    if not p.exists() or not p.is_dir():
        raise ProjectError("E_ROOT_NOT_ALLOWED", f"工程目录不存在：{p}", "先创建工程目录或检查路径", "/project_root")
    if not _allowed_root(settings, p):
        raise ProjectError("E_ROOT_NOT_ALLOWED", "工程根不在允许的 allowed_project_roots 白名单内", "在配置/环境变量 PIXELLOOM_ALLOWED_ROOTS 中加入该目录", "/project_root")
    return p


def _resolve_project(settings, project_id: str | None = None, project_root: str | None = None) -> tuple[Path, dict, dict]:
    """解析项目并自动登记/重绑根目录（返回 root, cfg, style）。

    优先级：显式 project_root → 显式 project_id（若 settings.project_root 是同一项目的副本则用副本）
    → settings.project_root → settings.current_project_id（DB）。
    """
    pid_arg = project_id or ""
    pid = pid_arg or getattr(settings, "current_project_id", "") or ""
    cfg: dict | None = None
    root: Path | None = None

    explicit_root = project_root or ""
    settings_root_s = getattr(settings, "project_root", "") or ""
    settings_root = Path(settings_root_s).expanduser().resolve() if settings_root_s else None
    settings_cfg = _project_config(settings_root) if settings_root and settings_root.is_dir() else None

    if explicit_root:
        root = Path(explicit_root).expanduser().resolve()
        cfg = _project_config(root) if root.is_dir() else None
        if not cfg:
            raise ProjectError("E_PROJECT_REQUIRED", f"目录 `{root}` 尚未初始化 PixelLoom 项目", "先调用 init_project(project_root=...)", "/project_root")
        cfg_pid = cfg.get("project_id", "")
        if pid_arg and cfg_pid and pid_arg != cfg_pid:
            raise ProjectError("E_PROJECT_MISMATCH", f"目录 `{root}` 属于项目 {cfg_pid}，与 project_id={pid_arg} 不一致", "确认复制/迁移后的工程目录与 project_id", "/project_root")
        pid = cfg_pid or pid
    elif pid_arg:
        # 显式 project_id：若会话 project_root 指向同一项目的新副本，以新路径为准
        if settings_cfg and settings_cfg.get("project_id") == pid_arg:
            root, cfg = settings_root, settings_cfg
        else:
            conn = db.connect(settings.db_path)
            try:
                row = conn.execute("SELECT root FROM fx_projects WHERE project_id=?", (pid_arg,)).fetchone()
            finally:
                conn.close()
            if not row or not row["root"]:
                raise ProjectError("E_PROJECT_NOT_FOUND", f"项目「{pid_arg}」不存在", "调用 init_project 或 get_project 确认 project_id", "/project_id")
            root = Path(row["root"]).resolve()
            cfg = _project_config(root)
            if not cfg:
                raise ProjectError("E_PROJECT_REQUIRED", f"工程目录 `{root}` 缺少 .pixelloom/project.json", "确认工程目录存在或重新 init_project", "/project_root")
    elif settings_root and settings_cfg:
        root, cfg = settings_root, settings_cfg
        pid = cfg.get("project_id") or pid
    elif pid:
        conn = db.connect(settings.db_path)
        try:
            row = conn.execute("SELECT root FROM fx_projects WHERE project_id=?", (pid,)).fetchone()
        finally:
            conn.close()
        if not row or not row["root"]:
            raise ProjectError("E_PROJECT_NOT_FOUND", f"项目「{pid}」不存在", "调用 init_project 或 get_project 确认 project_id", "/project_id")
        root = Path(row["root"]).resolve()
        cfg = _project_config(root)
        if not cfg:
            raise ProjectError("E_PROJECT_REQUIRED", f"工程目录 `{root}` 缺少 .pixelloom/project.json", "确认工程目录存在或重新 init_project", "/project_root")
    else:
        raise ProjectError("E_PROJECT_REQUIRED", "尚未绑定项目", "先调用 init_project(project_root=...) 绑定工程", "/project_id")

    style = _load_style_file(root)
    if not style:
        try:
            style = build_style(str((cfg.get("style") or {}).get("id") or DEFAULT_STYLE_ID), None, load_palettes_for(settings))
        except StyleError:
            style = build_style(DEFAULT_STYLE_ID, None, load_palettes_for(settings))
    # 自动登记/重绑：全新 HOME 解压或复制/迁移后，DB 以当前 .pixelloom/project.json 路径为准
    _ensure_project_registered(settings, root, cfg, style)
    if cfg.get("project_id"):
        settings.current_project_id = cfg["project_id"]
    settings.project_root = str(root)
    return root, cfg, style


def init_project(
    settings,
    *,
    project_root: str | None = None,
    name: str | None = None,
    engine: str = "godot4",
    style: Any = None,
    pixel_scale: int | None = None,
    icon_size: int | None = None,
    tile_size: int | None = None,
    user_asset_dirs: list[str] | None = None,
    overwrite: bool = False,
) -> dict:
    try:
        root = _project_root_arg(settings, project_root)
    except ProjectError as exc:
        return exc.to_result()
    if engine != "godot4":
        return error_result(
            "E_SCHEMA_ENUM",
            f"暂不支持引擎「{engine}」",
            "项目上下文目前仅支持 schema 中列出的 engine 取值；当前引擎不在支持范围，无需调用 init_project，直接 render_* → export_asset(format=\"png_sequence\" | \"spritesheet\" | \"zip\") 即可",
            path="/engine",
        )
    palettes = load_palettes_for(settings)
    existing_cfg = _project_config(root)
    existing_style = _load_style_file(root)
    created = False
    if existing_cfg and not overwrite:
        cfg = existing_cfg
        st = existing_style or build_style(DEFAULT_STYLE_ID, None, palettes)
        created = False
        loom_meta = _pixelloom_dir(root)
        loom_meta.mkdir(parents=True, exist_ok=True)
        assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
        for sub in ("icons", "props", "tiles", "ui", "vfx"):
            (assets_root / sub).mkdir(parents=True, exist_ok=True)
        if not existing_style:
            st["palette_snapshot"] = palette_snapshot_for(st, palettes)
            _atomic_write_json(loom_meta / "style.json", st)
        if not (loom_meta / "SKILL.md").is_file():
            _write_skill_md(loom_meta)
        # 幂等登记/重绑：全新 PIXELLOOM_HOME 解压或复制/迁移后在 DB 中登记当前 root（旧根不再写入）
        conn = db.connect(settings.db_path)
        try:
            _save_style_db(conn, st)
            _save_project_db(conn, cfg, root)
            _rebuild_ledger_from_manifest(conn, root, cfg)
        finally:
            conn.close()
    else:
        now = _now()
        if existing_cfg:
            cfg = copy.deepcopy(existing_cfg)
            if style is not None:
                try:
                    st = _style_from_arg(settings, style, pixel_scale=pixel_scale, icon_size=icon_size, tile_size=tile_size)
                    st["version"] = int((existing_style or {}).get("version", 1)) + 1
                    from .style import compute_style_hash

                    st["hash"] = compute_style_hash(st)
                except StyleError as exc:
                    return {"ok": False, "error": {"code": exc.diag.get("code", "E_STYLE_PARSE"), "message": exc.diag.get("message", str(exc)), "hint": exc.diag.get("hint", ""), "retryable": False}}
            else:
                st = existing_style or build_style(DEFAULT_STYLE_ID, None, palettes)
            cfg["project_version"] = int(cfg.get("project_version", 1)) + 1
            if name:
                cfg["name"] = name
            if user_asset_dirs is not None:
                cfg["user_asset_dirs"] = [str(d) for d in user_asset_dirs]
            render = cfg.setdefault("render", {})
            if pixel_scale is not None:
                render["pixel_scale"] = int(pixel_scale)
            if icon_size is not None:
                render["icon_size"] = int(icon_size)
            if tile_size is not None:
                render["tile_size"] = int(tile_size)
            cfg["updated_at"] = now
        else:
            try:
                st = _style_from_arg(settings, style, pixel_scale=pixel_scale, icon_size=icon_size, tile_size=tile_size)
            except StyleError as exc:
                return {"ok": False, "error": {"code": exc.diag.get("code", "E_STYLE_PARSE"), "message": exc.diag.get("message", str(exc)), "hint": exc.diag.get("hint", ""), "retryable": False}}
            pid = "prj_" + secrets.token_hex(5)
            cfg = {
                "project_version": 1,
                "project_id": pid,
                "name": name or root.name,
                "engine": engine,
                "asset_root": "assets/pixelloom",
                "style": {"id": st["id"], "version": st["version"], "hash": st["hash"]},
                "render": {
                    "pixel_scale": int(pixel_scale if pixel_scale is not None else st.get("pixel_scale", 4)),
                    "icon_size": int(icon_size if icon_size is not None else 16),
                    "tile_size": int(tile_size if tile_size is not None else 16),
                },
                "user_asset_dirs": [str(d) for d in (user_asset_dirs or [])],
                "export": {"manifest": "assets/pixelloom/manifest.json", "texture_filter_hint": "nearest"},
                "created_at": now,
                "updated_at": now,
            }
            created = True
        cfg["style"] = {"id": st["id"], "version": st["version"], "hash": st["hash"]}
        loom_meta = _pixelloom_dir(root)
        loom_meta.mkdir(parents=True, exist_ok=True)
        assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
        for sub in ("icons", "props", "tiles", "ui", "vfx"):
            (assets_root / sub).mkdir(parents=True, exist_ok=True)
        st["palette_snapshot"] = palette_snapshot_for(st, palettes)
        _atomic_write_json(loom_meta / "project.json", cfg)
        _atomic_write_json(loom_meta / "style.json", st)
        _write_skill_md(loom_meta)
        conn = db.connect(settings.db_path)
        try:
            _save_style_db(conn, st)
            _save_project_db(conn, cfg, root)
        finally:
            conn.close()
    settings.current_project_id = cfg["project_id"]
    settings.project_root = str(root)
    return _init_payload(settings, root, cfg, st, created=created)


def _init_payload(settings, root: Path, cfg: dict, style: dict, *, created: bool) -> dict:
    det = detect_godot(root)
    rx = detect_library(settings)
    allowed = sorted(__import__("pixelloom.style", fromlist=["allowed_palette_ids"]).allowed_palette_ids(style))
    next_steps = [
        "list_recipes(domain='art', kind='icon')",
        "compose_art(recipe_id='icon_sword_iron')",
    ]
    if not det["detected"]:
        next_steps.insert(0, "在工程根放置受支持的工程配置文件（不修改工程设置）")
    return {
        "ok": True,
        "created": created,
        "project_id": cfg["project_id"],
        "project_root": str(root),
        "files": {"project": ".pixelloom/project.json", "style": ".pixelloom/style.json", "skill": ".pixelloom/SKILL.md"},
        "engine": {
            "name": cfg.get("engine", "godot4"),
            "detected": det["detected"],
            "version": det["version"],
            "viewport": det["viewport"],
            "res_root": det["res_root"],
            "hints": det["hints"],
        },
        "style": {"id": style["id"], "name": style.get("name", ""), "version": style["version"], "hash": style["hash"], "palette_family": allowed},
        "asset_root": cfg.get("asset_root", "assets/pixelloom"),
        "render": cfg.get("render", {}),
        "library": {"mode": rx["mode"], "configured": rx["configured"], "available": rx["available"], "reason": rx["reason"], "user_sources": rx["user_sources"]},
        "budgets": {"max_assets": MAX_ASSETS, "max_export_mb": MAX_EXPORT_MB},
        "next": next_steps[:3],
    }


def get_project(settings, *, project_id: str | None = None, include: list[str] | None = None, project_root: str | None = None) -> dict:
    include = list(include or ["status", "counts"])
    try:
        root, cfg, style = _resolve_project(settings, project_id, project_root)
    except ProjectError as exc:
        return exc.to_result()
    assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
    manifest = _read_json(assets_root / "manifest.json") or {}
    state = _read_json(_pixelloom_dir(root) / "export_state.json") or {}
    export_rev = int(state.get("export_revision", cfg.get("export_revision", manifest.get("export_revision", 0))) or 0)
    conn = db.connect(settings.db_path)
    try:
        rows = conn.execute("SELECT * FROM fx_project_assets WHERE project_id=? AND status!='deprecated'", (cfg["project_id"],)).fetchall()
    finally:
        conn.close()
    by_domain: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    stale_ids: list[str] = []
    for row in rows:
        by_domain[row["domain"] or "-"] = by_domain.get(row["domain"] or "-", 0) + 1
        by_kind[row["kind"] or "-"] = by_kind.get(row["kind"] or "-", 0) + 1
        if row["style_hash"] and row["style_hash"] != style.get("hash"):
            stale_ids.append(row["asset_id"])
    out: dict[str, Any] = {
        "ok": True,
        "project_id": cfg["project_id"],
        "name": cfg.get("name", ""),
        "engine": cfg.get("engine", "godot4"),
        "style": {"id": style.get("id"), "version": style.get("version"), "hash": style.get("hash"), "name": style.get("name", "")},
        "asset_root": cfg.get("asset_root", "assets/pixelloom"),
        "counts": {"total": len(rows), "by_domain": by_domain, "by_kind": by_kind, "stale": len(stale_ids)},
        "export": {"revision": export_rev, "last_export_at": state.get("updated_at", manifest.get("generated_at", 0))},
        "library": {k: v for k, v in detect_library(settings).items() if k != "user_sources"},
        "project_root": str(root),
    }
    if "style" in include:
        out["style_detail"] = style_summary(style)
    if "drift" in include:
        out["drift"] = _compute_drift(root, assets_root, manifest, state)
    next_steps = []
    if stale_ids:
        next_steps.append("update_style 后存在 stale 资产：export_project(include_stale=true) 或重新 render_*")
    if not manifest.get("assets"):
        next_steps.append("compose_art(recipe_id='icon_sword_iron') 生成首个资产")
    else:
        next_steps.append("export_project(dry_run=true) 预览增量导出")
    if "status" in include or True:
        next_steps.append("check_style(scope='project') 交付前门禁")
    out["next"] = next_steps[:3]
    return out


def _project_files(root: Path, assets_root: Path, manifest: dict) -> dict[str, dict]:
    files: dict[str, dict] = {}
    for asset in manifest.get("assets") or []:
        for f in asset.get("files") or []:
            rel = f.get("path")
            if rel:
                files[rel] = {"logical_id": asset.get("logical_id", ""), "sha256": f.get("sha256", ""), "bytes": f.get("bytes", 0)}
    return files


def _compute_drift(root: Path, assets_root: Path, manifest: dict, state: dict) -> dict:
    modified, missing = [], []
    tracked = _project_files(root, assets_root, manifest)
    for rel, info in tracked.items():
        p = assets_root / rel
        if not p.is_file():
            missing.append(rel)
        elif info.get("sha256") and _sha256_file(p) != info["sha256"]:
            modified.append(rel)
    orphans = []
    if assets_root.is_dir():
        for p in sorted(assets_root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(assets_root).as_posix()
            if rel == "manifest.json" or p.name.startswith("."):
                continue
            if rel not in tracked:
                orphans.append(rel)
    items = ([{"type": "modified", "path": x} for x in modified] + [{"type": "missing", "path": x} for x in missing] + [{"type": "orphan", "path": x} for x in orphans])[:5]
    return {"modified": len(modified), "missing": len(missing), "orphan": len(orphans), "items": items}


def update_style(settings, *, patch: dict | None = None, label: str | None = None, project_id: str | None = None) -> dict:
    try:
        root, cfg, style = _resolve_project(settings, project_id)
    except ProjectError as exc:
        return exc.to_result()
    palettes = load_palettes_for(settings)
    patch = patch or {}
    if not isinstance(patch, dict):
        return error_result("E_STYLE_PATCH", "patch 必须是对象", "传入 StyleProfile 子集", path="/patch")
    try:
        new_style = apply_style_patch(style, patch, palettes, bump_version=True)
    except StyleError as exc:
        return {"ok": False, "error": {"code": exc.diag.get("code", "STYLE_ERROR"), "message": exc.diag.get("message", str(exc)), "hint": exc.diag.get("hint", ""), "path": exc.diag.get("path", ""), "retryable": False}}
    if label:
        new_style["label"] = str(label)
    new_style["palette_snapshot"] = palette_snapshot_for(new_style, palettes)
    from .style import compute_style_hash

    new_style["hash"] = compute_style_hash(new_style)
    now = _now()
    cfg = {**cfg, "style": {"id": new_style["id"], "version": new_style["version"], "hash": new_style["hash"]}, "updated_at": now}
    loom_meta = _pixelloom_dir(root)
    _atomic_write_json(loom_meta / "style.json", new_style)
    _atomic_write_json(loom_meta / "project.json", cfg)
    conn = db.connect(settings.db_path)
    try:
        _save_style_db(conn, new_style)
        _save_project_db(conn, cfg, root)
        rows = conn.execute("SELECT asset_id, logical_id, style_hash FROM fx_project_assets WHERE project_id=? AND status!='deprecated'", (cfg["project_id"],)).fetchall()
    finally:
        conn.close()
    stale = [r["asset_id"] for r in rows if (r["style_hash"] or "") != new_style["hash"]]
    warnings: list[dict] = []
    if stale:
        warnings.append({"code": "W_STALE_ASSETS", "message": f"{len(stale)} 个资产仍引用旧风格版本，未自动重渲染", "hint": "重新 render_* 或 export_project(include_stale=true)"})
    return {
        "ok": True,
        "style": {"id": new_style["id"], "name": new_style.get("name", ""), "version": new_style["version"], "hash": new_style["hash"], "palette_family": sorted(__import__("pixelloom.style", fromlist=["allowed_palette_ids"]).allowed_palette_ids(new_style))},
        "stale_assets": {"count": len(stale), "asset_ids": stale[:10]},
        "warnings": warnings,
        "next": ["查看 preview：compose_art 验证样张", "确认后 export_project(include_stale=true) 重渲染并导出"] if stale else ["用 compose_art 出风格样张确认"],
    }


def _asset_dir(settings, row) -> Path:
    rel = row["rel_path"] or ""
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == "out":
        return Path(settings.out_dir) / parts[1] / parts[2]
    abs_path = row["abs_path"] or ""
    if abs_path:
        return Path(abs_path).parent
    raise ValueError("无法定位资产目录")


def _load_asset_payload(settings, conn, asset_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
    if not row:
        return None
    try:
        adir = _asset_dir(settings, row)
    except ValueError:
        return None
    spec = _read_json(adir / "effect.json") or {}
    meta = _read_json(adir / "metadata.json") or {}
    loom_meta = meta.get("meta", {}).get("pixelloom", {})
    art = copy.deepcopy(loom_meta.get("art") or {})
    frames = []
    try:
        from .export import load_asset_frames

        frames = load_asset_frames(adir)
    except Exception:  # noqa: BLE001
        frames = []
    return {"row": row, "dir": adir, "spec": spec, "meta": meta, "loom_meta": loom_meta, "art": art, "frames": frames}


def _issue(issues: list[dict], target: str, code: str, severity: str, message: str, hint: str = "") -> None:
    issues.append({"target": target, "code": code, "severity": severity, "message": message, "hint": hint})


def check_style(
    settings,
    *,
    scope: str = "asset",
    asset_id: str | None = None,
    logical_id: str | None = None,
    project_id: str | None = None,
    project_root: str | None = None,
    source: str | None = None,
    limit: int = 10,
    strict: bool = False,
    spec: dict | None = None,
    frames: list | None = None,
) -> dict:
    scope = scope or "asset"
    limit = max(1, min(50, int(limit or 10)))
    palettes = load_palettes_for(settings)
    if scope not in ("asset", "project", "user_assets"):
        return error_result("E_SCHEMA_ENUM", f"未知 scope「{scope}」", "可选：asset / project / user_assets", path="/scope")
    try:
        root, cfg, style = _resolve_project(settings, project_id, project_root)
    except ProjectError:
        root, cfg, style = None, None, build_style(DEFAULT_STYLE_ID, None, palettes)
    if scope == "asset":
        return _check_asset_scope(settings, style, palettes, asset_id=asset_id, logical_id=logical_id, spec=spec, frames=frames, limit=limit, strict=strict, project_id=project_id)
    if scope == "project":
        if root is None or cfg is None:
            return error_result("E_PROJECT_REQUIRED", "scope=project 需要已绑定的项目", "先调用 init_project", path="/project_id")
        return _check_project_scope(settings, root, cfg, style, palettes, limit=limit, strict=strict)
    return _check_user_assets_scope(settings, root, cfg, style, palettes, source=source, limit=limit, strict=strict)


def _check_asset_scope(settings, style, palettes, *, asset_id, logical_id, spec, frames, limit, strict, project_id) -> dict:
    narrow = __import__("pixelloom.style", fromlist=["allowed_palette_ids"]).allowed_palette_ids
    issues: list[dict] = []
    target = asset_id or logical_id or "inline"
    art_meta = None
    if spec is None and (asset_id or logical_id):
        conn = db.connect(settings.db_path)
        try:
            aid = asset_id
            if not aid and logical_id:
                pid = project_id or settings.current_project_id
                row = conn.execute("SELECT asset_id FROM fx_project_assets WHERE project_id=? AND logical_id=?", (pid, logical_id)).fetchone()
                if row:
                    aid = row["asset_id"]
            payload = _load_asset_payload(settings, conn, aid) if aid else None
        finally:
            conn.close()
        if not payload:
            return error_result("E_ASSET_NOT_FOUND", f"资产「{aid or logical_id}」不存在", "检查 asset_id / logical_id")
        spec = payload["spec"]
        frames = payload["frames"]
        art_meta = payload["art"]
        target = logical_id or payload["row"]["logical_id"] or aid
        style_hash = payload["loom_meta"].get("style_hash") or payload["row"]["style_hash"] or ""
        if style_hash and style_hash != style.get("hash"):
            _issue(issues, target, "W_STYLE_STALE", "warning", f"资产 style_hash={style_hash} 与当前风格 {style.get('hash')} 不一致", "重新 render_* 或 update_style 后重渲染")
    elif spec is None:
        return error_result("E_INPUT", "需要 asset_id、logical_id/spec 或 spec+frames", "例如 {scope:'asset', asset_id:'fx_...'}")
    if spec is not None and frames is None and str(spec.get("kind", "")).startswith("art."):
        try:
            from .art.render import render_art_with_meta

            frames, art_meta = render_art_with_meta(spec, palettes, style=style)
        except Exception:  # noqa: BLE001
            frames, art_meta = [], None
    if spec is not None:
        for it in check_asset_against_style(style, spec, frames or [], palettes, art_meta):
            _issue(issues, target, it["code"], it["severity"], it["message"], it.get("hint", ""))
    total = len(issues)
    res = describe_style_result(style, issues[:limit], scope="asset", checked=1, strict=strict, truncated=total > limit)
    conforming = 0 if any(i["severity"] == "error" for i in res["issues"]) else 1
    res.update({"checked": 1, "conforming": conforming})
    res["summary"].update({"style_id": style.get("id"), "style_version": style.get("version"), "percent": int(round(100 * conforming)), "total_issues": total})
    if spec is not None and str(spec.get("kind", "")) == "art.ui_button" and isinstance(spec.get("art"), dict) and spec["art"].get("state"):
        pass
    return res


def _check_project_scope(settings, root: Path, cfg: dict, style: dict, palettes: dict, *, limit: int, strict: bool) -> dict:
    assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
    manifest = _read_json(assets_root / "manifest.json") or {}
    assets = manifest.get("assets") or []
    issues: list[dict] = []
    tracked: set[str] = set()
    bad_targets: set[str] = set()
    conn = db.connect(settings.db_path)
    try:
        for asset in assets:
            lid = asset.get("logical_id", "?")
            files = asset.get("files") or []
            asset_bad = False
            for f in files:
                rel = f.get("path", "")
                tracked.add(rel)
                p = assets_root / rel
                if not p.is_file():
                    _issue(issues, lid, "E_FILE_MISSING", "error", f"manifest 记录的文件缺失：{rel}", "重新 export_project 或恢复文件")
                    asset_bad = True
                elif f.get("sha256") and _sha256_file(p) != f["sha256"]:
                    _issue(issues, lid, "E_FILE_SHA_MISMATCH", "error", f"磁盘文件 sha256 与 manifest 不一致：{rel}", "文件可能被外部修改；确认后用 export_project 覆盖或恢复")
                    asset_bad = True
            sh = asset.get("style_hash", "")
            if sh and sh != style.get("hash"):
                _issue(issues, lid, "W_STYLE_STALE", "warning", f"资产 style_hash={sh} 已过期（当前 {style.get('hash')}）", "export_project(include_stale=true) 重渲染或重新 render_*")
            art = asset.get("art") or {}
            if art.get("quality") == "placeholder":
                _issue(issues, lid, "E_PLACEHOLDER_BLOCKED", "error", "placeholder 资产不应处于交付 manifest 中", "替换为 final 或从 manifest 移除")
                asset_bad = True
            # 对生成资产做像素级风格审计（源仍存在于内容存储时）
            payload = _load_asset_payload(settings, conn, asset.get("asset_id", "")) if asset.get("asset_id") else None
            if payload and payload.get("spec") and payload.get("frames"):
                for it in check_asset_against_style(style, payload["spec"], payload["frames"], palettes, payload["art"]):
                    _issue(issues, lid, it["code"], it["severity"], it["message"], it.get("hint", ""))
                    if it["severity"] == "error":
                        asset_bad = True
            elif str(asset.get("kind", "")).startswith("art."):
                ns = art.get("nine_slice")
                if isinstance(ns, dict):
                    l, t, r, b = (int(ns.get(k, 0)) for k in ("left", "top", "right", "bottom"))
                    w, h = (asset.get("metadata") or {}).get("canvas") or [0, 0]
                    if w and h and (l + r >= w or t + b >= h):
                        _issue(issues, lid, "W_NINE_SLICE_MISMATCH", "warning", "nine_slice 边距与画布冲突", "检查九宫格边距")
                if art.get("outline") and int(art.get("outline_pixels") or 0) <= 0:
                    _issue(issues, lid, "W_MISSING_OUTLINE", "warning", "美术资产缺少风格要求的描边", "重新渲染并补齐 post.outline")
            if asset_bad:
                bad_targets.add(lid)
        # 未导出的项目资产：placeholder 禁止交付（必须报错，不能因不在 manifest 而漏检）
        manifest_lids = {a.get("logical_id", "?") for a in assets}
        proj_rows = conn.execute(
            "SELECT asset_id, logical_id, kind, style_hash FROM fx_project_assets WHERE project_id=? AND status!='deprecated'",
            (cfg.get("project_id", ""),),
        ).fetchall()
        for prow in proj_rows:
            plid = prow["logical_id"] or prow["asset_id"]
            if plid in manifest_lids:
                continue
            payload_p = _load_asset_payload(settings, conn, prow["asset_id"])
            quality = ""
            if payload_p:
                quality = (
                    (payload_p.get("art") or {}).get("quality")
                    or ((payload_p.get("spec") or {}).get("art") or {}).get("quality")
                    or ((payload_p.get("loom_meta") or {}).get("art") or {}).get("quality")
                    or ""
                )
            if quality == "placeholder":
                _issue(issues, plid, "E_PLACEHOLDER_BLOCKED", "error", "未导出的 placeholder 资产不可作为最终交付", "渲染 final 资产替换，或从项目中移除")
                bad_targets.add(plid)
                manifest_lids.add(plid)
        # manifest 冲突
        for c in manifest.get("conflicts") or []:
            _issue(issues, c.get("logical_id", "?"), "E_EXPORT_CONFLICT", "error", f"上次导出存在未解决冲突：{c.get('reason', '')}", "处理冲突后重新 export_project")
            bad_targets.add(c.get("logical_id", "?"))
        lids_all = manifest_lids
    finally:
        conn.close()
    # 孤儿文件
    if assets_root.is_dir():
        for p in sorted(assets_root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(assets_root).as_posix()
            if rel == "manifest.json" or p.name.startswith("."):
                continue
            if rel not in tracked:
                _issue(issues, rel, "W_ORPHAN_FILE", "warning", f"目录中存在未被 manifest 引用的孤儿文件：{rel}", "移除非托管文件或重新 export_project")
    lids = lids_all
    checked = len(lids)
    bad_lids = {i["target"] for i in issues if i["severity"] in ("error", "warning") and i["target"] in lids}
    conforming = max(0, checked - len(bad_lids))
    total = len(issues)
    res = describe_style_result(style, issues[:limit], scope="project", checked=checked, strict=strict, truncated=total > limit)
    res.update({"checked": checked, "conforming": conforming})
    percent = int(round(100 * conforming / checked)) if checked else 100
    res["summary"].update({"style_id": style.get("id"), "style_version": style.get("version"), "percent": percent, "total_issues": total})
    if total > limit:
        res["truncated"] = True
    if res["summary"]["errors"] == 0:
        res["next"] = ["核对 manifest 与 asset-plan 后交付", "可执行 get_project(include=['status','counts','drift','style']) 查看漂移摘要"]
    else:
        res["next"] = ["按 issues 修复（重新 render_* / export_project）", "有冲突时先与用户确认 force 或更换 logical_id"]
    return res


def _audit_image_against_style(style: dict, palettes: dict, img, target: str) -> list[dict]:
    issues: list[dict] = []
    rgba = img.convert("RGBA")
    arr = __import__("numpy").array(rgba, dtype="uint8")
    if arr.size == 0:
        return issues
    flat = arr.reshape(-1, 4)
    opaque = flat[flat[:, 3] > 0]
    if opaque.size:
        allowed_colors: set[tuple[int, int, int]] = set()
        for pid in __import__("pixelloom.style", fromlist=["allowed_palette_ids"]).allowed_palette_ids(style):
            pal = palettes.get(pid) or {}
            for hexv in list((pal.get("roles") or {}).values()) + list(pal.get("ramp") or []):
                if isinstance(hexv, str) and len(hexv) == 7 and hexv.startswith("#"):
                    allowed_colors.add((int(hexv[1:3], 16), int(hexv[3:5], 16), int(hexv[5:7], 16)))
        cols, counts = __import__("numpy").unique(opaque[:, :3], axis=0, return_counts=True)
        outside_px = 0
        for row, cnt in zip(cols, counts):
            if (int(row[0]), int(row[1]), int(row[2])) not in allowed_colors:
                outside_px += int(cnt)
        if allowed_colors and outside_px > 0:
            ratio = outside_px / max(1, len(opaque))
            _issue(issues, target, "W_COLOR_OUTSIDE_PALETTE", "warning", f"{int(round(ratio * 100))}% 的不透明像素颜色不在风格色板家族内", "可用 reskin_asset 统一配色")
    a = arr[..., 3]
    soft = int(((a > 0) & (a < 255)).sum())
    if soft > 0 and (style.get("rules") or {}).get("alpha", {}).get("mode") == "crisp":
        _issue(issues, target, "W_ALPHA_SOFT", "warning", f"存在 {soft} 个半透明像素（非 crisp）", "像素素材建议硬边透明或换皮时保持原始 alpha")
    return issues


def _check_user_assets_scope(settings, root, cfg, style, palettes, *, source, limit, strict) -> dict:
    files: list[Path] = []
    base: Path | None = None
    src = source or ("project_dir" if root is not None else "library")
    if src == "library":
        try:
            from .catalog import library_bridge

            snap = library_bridge.read_user_source(settings)
        except Exception:  # noqa: BLE001
            snap = None
        if snap:
            base = Path(snap.get("library_root") or "")
            for item in snap.get("assets") or []:
                ext = str(item.get("ext") or Path(item.get("rel_path", "")).suffix).lower()
                if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                    files.append(base / item.get("rel_path", ""))
    elif root is not None and cfg is not None:
        for rel_dir in cfg.get("user_asset_dirs") or []:
            d = (root / rel_dir).resolve()
            if not _within(root, d) or not d.is_dir():
                continue
            for p in sorted(d.rglob("*")):
                if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                    files.append(p)
        base = root
    files = [p for p in files if p.is_file()][:50]
    issues: list[dict] = []
    conforming = 0
    from PIL import Image

    for p in files:
        target = p.relative_to(base).as_posix() if base and _within(base, p) else p.name
        try:
            with Image.open(p) as im:
                im.load()
                found = _audit_image_against_style(style, palettes, im, target)
        except Exception as exc:  # noqa: BLE001
            found = [{"target": target, "code": "W_IMAGE_UNREADABLE", "severity": "warning", "message": f"无法读取图片：{exc}", "hint": "跳过该文件"}]
        issues.extend(found)
        if not any(i["severity"] in ("error", "warning") for i in found):
            conforming += 1
    checked = len(files)
    total = len(issues)
    res = describe_style_result(style, issues[:limit], scope="user_assets", checked=checked, strict=strict, truncated=total > limit)
    res.update({"checked": checked, "conforming": conforming, "source": src})
    percent = int(round(100 * conforming / checked)) if checked else 100
    res["summary"].update({"style_id": style.get("id"), "style_version": style.get("version"), "percent": percent, "total_issues": total})
    if total > limit:
        res["truncated"] = True
    res["next"] = ["对不合规素材调用 reskin_asset(source={path}, palette=...) preview 后 save"] if issues else ["用户素材配色与风格一致"]
    return res


# ---------------------------------------------------------------- 项目导出
class _SimpleLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(self.fd, f"{os.getpid()}:{_now()}".encode())
                os.close(self.fd)
                self.fd = None
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 300:
                        self.path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                raise ProjectError("E_EXPORT_BUSY", "项目导出正被其他进程占用（.pixelloom/export.lock）", "稍后重试")
        raise ProjectError("E_EXPORT_BUSY", "项目导出正被其他进程占用（.pixelloom/export.lock）", "稍后重试")

    def __exit__(self, exc_type, exc, tb):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.path.unlink(missing_ok=True)
        return False


def _bump_asset_version(conn, project_id: str, logical_id: str, asset_id: str, kind: str, title: str, domain: str, spec_hash: str, style_hash: str) -> int:
    prev = conn.execute("SELECT asset_id, version FROM fx_project_assets WHERE project_id=? AND logical_id=?", (project_id, logical_id)).fetchone()
    version = 1
    if prev:
        version = int(prev["version"] or 1) + (1 if prev["asset_id"] != asset_id else 0)
        if version < 1:
            version = 1
    conn.execute(
        """INSERT INTO fx_project_assets(project_id, logical_id, asset_id, kind, title, domain, version, spec_hash, style_hash, status, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'active',?)
           ON CONFLICT(project_id, logical_id) DO UPDATE SET asset_id=excluded.asset_id, kind=excluded.kind,
             title=excluded.title, domain=excluded.domain, version=excluded.version, spec_hash=excluded.spec_hash,
             style_hash=excluded.style_hash, status='active', updated_at=excluded.updated_at""",
        (project_id, logical_id, asset_id, kind, title, domain, version, spec_hash, style_hash, _now()),
    )
    conn.commit()
    return version


def _compact_art(art: dict, kind: str) -> dict:
    out = {k: art.get(k) for k in ("quality", "nine_slice", "content_margin", "hotspot", "outline", "outline_role", "outline_pixels", "colors", "state", "shade") if k in art and art.get(k) is not None}
    if kind == "art.tileset":
        out["tile"] = art.get("tile")
        out["autotile"] = art.get("autotile")
        out["tiles"] = [{"index": t.get("index"), "mask": t.get("mask"), "solid": bool(t.get("solid")), "seam_ratio": t.get("seam_ratio")} for t in (art.get("tiles") or [])]
    if isinstance(art.get("seam_ratio"), (int, float)):
        out["seam_ratio"] = art["seam_ratio"]
    return out


def _vfx_godot_hints(loom_meta: dict) -> dict:
    pivot = loom_meta.get("pivot") or {}
    fs = loom_meta.get("frame_size") or {}
    hints = {
        "usage": "sprite_frames",
        "texture_filter": "nearest",
        "fps": loom_meta.get("fps", 24),
        "loop": bool(loom_meta.get("loop", False)),
        "frame_count": loom_meta.get("frame_count", 1),
        "frame_size": [fs.get("w", 0), fs.get("h", 0)],
        "columns": loom_meta.get("columns", 1),
        "pivot": [pivot.get("x", 0), pivot.get("y", 0)],
    }
    events = loom_meta.get("events") or []
    if events:
        hints["events"] = [{"name": e.get("name", ""), "frame": int(e.get("frame", 0))} for e in events]
    return hints


def _prepare_export_asset(settings, conn, row, cfg: dict, style: dict, *, include_stale: bool, allow_placeholder: bool) -> dict:
    """为单个项目资产准备导出文件（返回 bytes 映射与 manifest 基础字段）。"""
    logical_id = row["logical_id"]
    asset_id = row["asset_id"]
    payload = _load_asset_payload(settings, conn, asset_id)
    if not payload:
        return {"skip": "missing_asset"}
    spec, meta, loom_meta, art = payload["spec"], payload["meta"], payload["loom_meta"], payload["art"]
    kind = spec.get("kind") or row["kind"] or "art.icon"
    domain = row["domain"] or ("art" if str(kind).startswith("art.") else "vfx")
    quality = art.get("quality") or "final"
    if quality == "placeholder" and not allow_placeholder:
        return {"skip": "placeholder"}
    style_hash = loom_meta.get("style_hash") or row["style_hash"] or ""
    if style_hash and style_hash != style.get("hash"):
        if not include_stale:
            return {"skip": "stale"}
        try:
            spec2 = copy.deepcopy(spec)
            spec2["style_id"] = style.get("id")
            spec2["style_hash"] = style.get("hash")
            spec2["project_id"] = cfg["project_id"]
            spec2["logical_id"] = logical_id
            from .service import core as core_mod
            from .service.art import render_art_service

            if domain == "art" or str(kind).startswith("art."):
                rr = render_art_service(
                    settings,
                    spec=spec2,
                    project_id=cfg["project_id"],
                    logical_id=logical_id,
                    preview_mode="none",
                )
            else:
                rr = core_mod.render_effect(
                    settings,
                    spec=spec2,
                    logical_id=logical_id,
                    project_id=cfg["project_id"],
                )
            if not rr.get("ok"):
                return {"skip": "stale"}
            payload = _load_asset_payload(settings, conn, rr["asset_id"])
            if not payload:
                return {"skip": "stale"}
            spec, meta, loom_meta, art = payload["spec"], payload["meta"], payload["loom_meta"], payload["art"]
            asset_id = rr["asset_id"]
            style_hash = style.get("hash")
            kind = spec.get("kind") or kind
            domain = "art" if str(kind).startswith("art.") else "vfx"
            row = {**dict(row), "asset_id": asset_id, "style_hash": style_hash}
        except Exception as exc:  # noqa: BLE001
            if os.environ.get("PIXELLOOM_DEBUG_EXPORT"):
                raise
            return {"skip": "stale"}
    adir: Path = payload["dir"]
    scale = int(meta.get("meta", {}).get("scale", payload["loom_meta"].get("engine_hints", {}).get("scale", 1)) or 1)
    title = spec.get("title") or row["title"] or spec.get("name") or logical_id
    try:
        tags = list(spec.get("tags") or json.loads((conn.execute("SELECT tags FROM fx_assets WHERE id=?", (asset_id,)).fetchone() or {"tags": "[]"})["tags"] or "[]"))[:12]
    except Exception:  # noqa: BLE001
        tags = []
    files: dict[str, bytes] = {}
    art_meta = copy.deepcopy(meta)
    pxf2 = art_meta.setdefault("meta", {}).setdefault("pixelloom", {})
    pxf2["logical_id"] = logical_id
    pxf2["project_id"] = cfg["project_id"]
    pxf2["style_hash"] = style_hash or style.get("hash")
    godot: dict
    if kind == "art.tileset":
        img_bytes = (adir / "spritesheet.png").read_bytes()
        tile = art.get("tile") or {}
        tsize = int(tile.get("size", int(spec["canvas"]["width"])) or 16) * scale
        tileset_json = {
            "tile_size": tsize,
            "columns": 4,
            "rows": 4,
            "image": "tileset.png",
            "res_path": f"res://{cfg.get('asset_root', 'assets/pixelloom')}/{logical_id}/tileset.png",
            "autotile": art.get("autotile") or {"scheme": "bitmask4", "bits": ["N", "E", "S", "W"], "bit_order": "LSB", "interior_mask": 15},
            "tiles": [
                {"index": t.get("index"), "mask": t.get("mask"), "neighbors": t.get("neighbors"), "solid": bool(t.get("solid"))}
                for t in (art.get("tiles") or [])
            ],
            "palette": loom_meta.get("palette", {}).get("id", ""),
            "style_hash": style_hash or style.get("hash", ""),
        }
        files[f"{logical_id}/tileset.png"] = img_bytes
        files[f"{logical_id}/tileset.json"] = (json.dumps(tileset_json, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        files[f"{logical_id}/metadata.json"] = (json.dumps(art_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        primary = f"{logical_id}/tileset.png"
        godot = loom_meta.get("godot") or art.get("godot") or {}
        if not godot:
            from .art.export import godot_hints_for_art

            godot = godot_hints_for_art(spec, art, scale=scale)
    elif domain == "art":
        frames = int((spec.get("timing") or {}).get("frames", 1) or 1)
        if frames > 1:
            files[f"{logical_id}/spritesheet.png"] = (adir / "spritesheet.png").read_bytes()
            files[f"{logical_id}/metadata.json"] = (json.dumps(art_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            primary = f"{logical_id}/spritesheet.png"
        else:
            files[f"{logical_id}.png"] = (adir / "spritesheet.png").read_bytes()
            primary = f"{logical_id}.png"
        godot = loom_meta.get("godot") or art.get("godot") or {}
        if not godot:
            from .art.export import godot_hints_for_art

            godot = godot_hints_for_art(spec, art, scale=scale)
    else:
        files[f"{logical_id}/spritesheet.png"] = (adir / "spritesheet.png").read_bytes()
        files[f"{logical_id}/metadata.json"] = (json.dumps(art_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        eff = adir / "effect.json"
        files[f"{logical_id}/effect.json"] = eff.read_bytes() if eff.is_file() else (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        from .export import slugify
        from .export.godot import build_godot_tres

        tres_name = str(pxf2.get("godot_tres") or f"{slugify(spec.get('name') or 'effect')}.tres")
        asset_root_rel = str(cfg.get("asset_root", "assets/pixelloom")).strip("/")
        files[f"{logical_id}/{tres_name}"] = build_godot_tres(
            art_meta,
            texture_path=f"res://{asset_root_rel}/{logical_id}/spritesheet.png",
        ).encode("utf-8")
        for audio in pxf2.get("audio") or []:
            rel_audio = str(audio.get("file") or "")
            if rel_audio:
                src_audio = adir / rel_audio
                if src_audio.is_file():
                    files[f"{logical_id}/{rel_audio}"] = src_audio.read_bytes()
        primary = f"{logical_id}/spritesheet.png"
        godot = _vfx_godot_hints(loom_meta)
    license_name = str(pxf2.get("license_file") or "")
    if license_name:
        src_license = adir / license_name
        target_license = f"{logical_id}/{license_name}"
        if src_license.is_file() and target_license not in files:
            files[target_license] = src_license.read_bytes()
    pivot = loom_meta.get("pivot") or {}
    meta_compact = {
        "pivot": [pivot.get("x", 0), pivot.get("y", 0)],
        "canvas": [int(spec.get("canvas", {}).get("width", 0)), int(spec.get("canvas", {}).get("height", 0))],
        "frame_count": int((spec.get("timing") or {}).get("frames", 1) or 1),
        "fps": float((spec.get("timing") or {}).get("fps", 1) or 1),
        "loop": bool((spec.get("timing") or {}).get("loop", False)),
        "scale": scale,
    }
    if domain == "art":
        for k in ("nine_slice", "content_margin", "hotspot", "quality"):
            if art.get(k) is not None:
                meta_compact[k] = art[k]
    return {
        "logical_id": logical_id,
        "asset_id": asset_id,
        "row": dict(row),
        "kind": kind,
        "domain": domain,
        "title": title,
        "tags": tags,
        "primary": primary,
        "files": files,
        "godot": godot,
        "art": _compact_art(art, kind) if domain == "art" else None,
        "metadata": meta_compact,
        "spec_hash": loom_meta.get("spec_hash") or row["spec_hash"] or "",
        "style_hash": style_hash or style.get("hash"),
    }


def export_project(
    settings,
    *,
    project_id: str | None = None,
    project_root: str | None = None,
    mode: str = "incremental",
    dry_run: bool = True,
    prune: bool = False,
    include_stale: bool = False,
    categories: list[str] | None = None,
    limit: int = 20,
    overwrite: str = "safe",
    logical_ids: list[str] | None = None,
    asset_ids: list[str] | None = None,
    allow_placeholder: bool | None = None,
) -> dict:
    if mode not in ("incremental", "full"):
        return error_result("E_SCHEMA_ENUM", f"未知导出模式「{mode}」", "可选 incremental / full", path="/mode")
    if overwrite not in ("safe", "force", "fail"):
        return error_result("E_SCHEMA_ENUM", f"未知覆盖策略「{overwrite}」", "可选 safe / force / fail", path="/overwrite")
    limit = max(1, min(50, int(limit or 20)))
    try:
        root, cfg, style = _resolve_project(settings, project_id, project_root)
    except ProjectError as exc:
        return exc.to_result()
    pid = cfg["project_id"]
    loom_meta = _pixelloom_dir(root)
    assets_root = _assets_dir(root, cfg.get("asset_root", "assets/pixelloom"))
    manifest_path = assets_root / "manifest.json"
    state_path = loom_meta / "export_state.json"
    if allow_placeholder is None:
        allow_placeholder = bool((style.get("rules") or {}).get("allow_placeholder_export", False))
    try:
        with _SimpleLock(loom_meta / "export.lock"):
            return _export_project_locked(
                settings, root, cfg, style, assets_root, manifest_path, state_path,
                mode=mode, dry_run=dry_run, prune=prune, include_stale=include_stale,
                categories=categories, limit=limit, overwrite=overwrite,
                logical_ids=logical_ids, asset_ids=asset_ids, allow_placeholder=allow_placeholder,
            )
    except ProjectError as exc:
        return exc.to_result()


def _export_project_locked(
    settings, root, cfg, style, assets_root, manifest_path, state_path, *,
    mode, dry_run, prune, include_stale, categories, limit, overwrite, logical_ids, asset_ids, allow_placeholder,
) -> dict:
    pid = cfg["project_id"]
    old_manifest = _read_json(manifest_path) or {}
    old_state = _read_json(state_path) or {}
    old_entries = {e.get("logical_id"): e for e in (old_manifest.get("assets") or []) if e.get("logical_id")}
    old_deprecated = list(old_manifest.get("deprecated") or [])
    state_files: dict[str, dict] = dict(old_state.get("files") or {})
    if not state_files and old_entries:
        # 全新 HOME 缺少 export_state.json：从既有 manifest 重建导出基线（sha256）
        for lid, entry in old_entries.items():
            for f in entry.get("files") or []:
                rel = f.get("path")
                if not rel:
                    continue
                state_files[rel] = {
                    "logical_id": lid,
                    "asset_id": entry.get("asset_id", ""),
                    "version": int(entry.get("version", 1) or 1),
                    "export_revision": int(entry.get("export_revision", old_manifest.get("export_revision", 0)) or 0),
                    "sha256": f.get("sha256", ""),
                    "bytes": int(f.get("bytes", 0) or 0),
                }
    conn = db.connect(settings.db_path)
    try:
        rows = conn.execute("SELECT * FROM fx_project_assets WHERE project_id=? AND status!='deprecated' ORDER BY logical_id", (pid,)).fetchall()
        if not rows:
            # 兼容：DB 未登记但 manifest 已存在的资产（读取 manifest 条目继续维护）
            rows = []
        candidates = []
        for r in rows:
            lid = r["logical_id"]
            if logical_ids is not None and lid not in logical_ids:
                continue
            if asset_ids is not None and r["asset_id"] not in asset_ids:
                continue
            if categories:
                cat = lid.split("/")[0]
                if cat not in categories and not any(lid.startswith(c + "/") for c in categories):
                    continue
            candidates.append(r)
        now = _now()
        summary = {"added": 0, "updated": 0, "unchanged": 0, "conflict": 0, "conflicts": 0, "removed": 0, "stale_skipped": 0, "placeholder_skipped": 0, "stale_skipped_alias": 0}
        changes: list[dict] = []
        conflicts: list[dict] = []
        pending_writes: dict[str, bytes] = {}
        new_entries: dict[str, dict] = {}
        candidate_ids = {r["logical_id"] for r in candidates}
        for row in candidates:
            lid = row["logical_id"]
            prep = _prepare_export_asset(settings, conn, row, cfg, style, include_stale=include_stale, allow_placeholder=allow_placeholder)
            prev_entry = old_entries.get(lid)
            if prep.get("skip"):
                reason = prep["skip"]
                if reason == "placeholder":
                    summary["placeholder_skipped"] += 1
                    continue
                if reason == "missing_asset" and prev_entry:
                    # 全新 HOME 无内容存储：以既有 manifest 为基线核对磁盘文件，保持台账与汇总有效
                    manifest_conflicts: list[dict] = []
                    for f in prev_entry.get("files") or []:
                        rel = f.get("path", "")
                        if not rel:
                            continue
                        expected = f.get("sha256", "")
                        dst = assets_root / rel
                        if not dst.is_file():
                            manifest_conflicts.append({"logical_id": lid, "path": rel, "reason": "missing_on_disk", "current_sha256": "", "expected_sha256": expected})
                            continue
                        cur_sha = _sha256_file(dst)
                        if expected and cur_sha != expected:
                            manifest_conflicts.append({"logical_id": lid, "path": rel, "reason": "modified_on_disk", "current_sha256": cur_sha, "expected_sha256": expected})
                    if manifest_conflicts:
                        if overwrite == "fail":
                            res_err = error_result("E_EXPORT_CONFLICT", "导出遇到文件冲突，已按 overwrite=fail 中止", "先 dry_run 查看 conflicts，确认后使用 force 或更换 logical_id")
                            res_err["conflicts"] = manifest_conflicts
                            return res_err
                        conflicts.extend(manifest_conflicts)
                        summary["conflict"] += 1
                        new_entries[lid] = prev_entry
                        changes.append({"logical_id": lid, "action": "conflict", "version": int(prev_entry.get("version", 1)), "bytes": 0, "path": prev_entry.get("path", "")})
                        continue
                    new_entries[lid] = prev_entry
                    summary["unchanged"] += 1
                    for f in prev_entry.get("files") or []:
                        rel = f.get("path", "")
                        if rel and rel not in state_files:
                            state_files[rel] = {
                                "logical_id": lid,
                                "asset_id": prev_entry.get("asset_id", ""),
                                "version": int(prev_entry.get("version", 1) or 1),
                                "export_revision": int(prev_entry.get("export_revision", old_manifest.get("export_revision", 0)) or 0),
                                "sha256": f.get("sha256", ""),
                                "bytes": int(f.get("bytes", 0) or 0),
                            }
                    continue
                if reason == "placeholder":
                    summary["placeholder_skipped"] += 1
                else:
                    summary["stale_skipped"] += 1
                continue
            # 逐文件安全评估
            entry_conflicts: list[dict] = []
            needs_write: list[str] = []
            file_records = []
            for rel, data in prep["files"].items():
                new_sha = _sha256_bytes(data)
                file_records.append({"path": rel, "sha256": new_sha, "bytes": len(data)})
                dst = assets_root / rel
                if not dst.exists():
                    needs_write.append(rel)
                    continue
                cur_sha = _sha256_file(dst)
                if cur_sha == new_sha:
                    continue
                expected = (state_files.get(rel) or {}).get("sha256", "")
                if expected and cur_sha == expected:
                    needs_write.append(rel)
                elif overwrite == "force":
                    needs_write.append(rel)
                else:
                    entry_conflicts.append({"logical_id": lid, "path": rel, "reason": "modified_on_disk" if expected else "unregistered_file", "current_sha256": cur_sha, "expected_sha256": expected})
            if entry_conflicts:
                if overwrite == "fail":
                    res_err = error_result("E_EXPORT_CONFLICT", "导出遇到文件冲突，已按 overwrite=fail 中止", "先 dry_run 查看 conflicts，确认后使用 force 或更换 logical_id")
                    res_err["conflicts"] = entry_conflicts
                    return res_err
                conflicts.extend(entry_conflicts)
                summary["conflict"] += 1
                # 保留旧 manifest 条目（若存在），不写入
                if prev_entry:
                    new_entries[lid] = prev_entry
                changes.append({"logical_id": lid, "action": "conflict", "version": int(prev_entry.get("version", 1)) if prev_entry else 1, "bytes": sum(len(v) for v in prep["files"].values()), "path": prep["primary"]})
                continue
            old_shas = {f.get("path"): f.get("sha256") for f in (prev_entry or {}).get("files", [])}
            new_shas = {f["path"]: f["sha256"] for f in file_records}
            if prev_entry is None:
                action = "added"
                version = 1
            else:
                old_set_paths = {f.get("path") for f in prev_entry.get("files", [])}
                if old_shas == new_shas and set(new_shas) == old_set_paths and prev_entry.get("asset_id") == prep["asset_id"]:
                    action = "unchanged"
                    version = int(prev_entry.get("version", 1))
                else:
                    action = "updated"
                    version = int(prev_entry.get("version", 1)) + (1 if prev_entry.get("asset_id") != prep["asset_id"] else 0)
                    if version == int(prev_entry.get("version", 1)) and old_shas != new_shas:
                        # 同 asset_id 但内容或元数据变化（例如重新导出）仍视为版本保持；版本由入库资产版本管理
                        version = int(prev_entry.get("version", 1))
            created_at = prev_entry.get("created_at", now) if prev_entry else now
            entry = {
                "logical_id": lid,
                "asset_id": prep["asset_id"],
                "kind": prep["kind"],
                "domain": prep["domain"],
                "title": prep["title"],
                "tags": prep["tags"],
                "path": prep["primary"],
                "res_path": f"res://{cfg.get('asset_root', 'assets/pixelloom')}/{prep['primary']}",
                "files": file_records,
                "version": version,
                "export_revision": int(old_state.get("export_revision", old_manifest.get("export_revision", 0)) or 0),
                "spec_hash": prep["spec_hash"],
                "style_hash": prep["style_hash"],
                "status": "active",
                "godot": prep["godot"],
                "metadata": prep["metadata"],
                "created_at": created_at,
                "updated_at": now,
            }
            if prep["art"] is not None:
                entry["art"] = prep["art"]
            new_entries[lid] = entry
            if action == "added":
                summary["added"] += 1
            elif action == "updated":
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
            if action != "unchanged":
                changes.append({"logical_id": lid, "action": action, "version": version, "bytes": sum(len(v) for v in prep["files"].values()), "path": prep["primary"]})
            for rel in needs_write:
                pending_writes[rel] = prep["files"][rel]
        # 合并旧 manifest 中未涉及的条目
        archived_entries: dict[str, dict] = {}
        for lid, entry in old_entries.items():
            if lid in new_entries or lid in candidate_ids:
                continue
            if logical_ids is not None or asset_ids is not None or categories:
                new_entries[lid] = entry
                continue
            if mode == "full":
                archived_entries[lid] = entry
            else:
                new_entries[lid] = entry
        deprecated_entries: list[dict] = []
        if mode == "full":
            for lid, entry in archived_entries.items():
                if prune:
                    archived_entries[lid] = {**entry, "status": "deprecated"}
                else:
                    new_entries[lid] = {**entry, "status": "deprecated"}
                    if lid not in old_deprecated:
                        old_deprecated.append(lid)
        if prune:
            for lid, entry in archived_entries.items():
                removable = True
                for f in entry.get("files") or []:
                    rel = f.get("path", "")
                    dst = assets_root / rel
                    if dst.exists():
                        expected = (state_files.get(rel) or {}).get("sha256", "")
                        if expected and _sha256_file(dst) == expected:
                            if not dry_run:
                                trash = Path(settings.home) / "trash" / pid / str(int(now * 1000)) / rel
                                trash.parent.mkdir(parents=True, exist_ok=True)
                                shutil.move(str(dst), str(trash))
                            state_files.pop(rel, None)
                        else:
                            removable = False
                            conflicts.append({"logical_id": lid, "path": rel, "reason": "prune_modified", "current_sha256": _sha256_file(dst), "expected_sha256": expected})
                            summary["conflict"] += 1
                if removable:
                    summary["removed"] += 1
                    changes.append({"logical_id": lid, "action": "removed", "version": int(entry.get("version", 1)), "bytes": 0, "path": entry.get("path", "")})
                    old_deprecated = [x for x in old_deprecated if x != lid]
                    idx = 0
            # 清理旧 deprecated 列表（不在新 assets 中的强制 prune）
        # 目标文件列表（用于清理旧 state 记录）
        archived = sorted(set(old_deprecated) - {lid for lid, e in new_entries.items() if e.get("status") != "deprecated"})
        if mode == "full":
            archived = sorted({lid for lid, e in new_entries.items() if e.get("status") == "deprecated"})
        summary["conflicts"] = len(conflicts)
        has_changes = any(summary[k] > 0 for k in ("added", "updated", "removed"))
        old_rev = int(old_state.get("export_revision", old_manifest.get("export_revision", cfg.get("export_revision", 0))) or 0)
        predicted_rev = old_rev + (1 if has_changes else 0)
        summary_view = {
            "added": summary["added"],
            "updated": summary["updated"],
            "unchanged": summary["unchanged"],
            "conflict": summary["conflict"],
            "conflicts": len(conflicts),
            "removed": summary["removed"],
            "stale_skipped": summary["stale_skipped"],
            "skipped_stale": summary["stale_skipped"],
            "skipped_placeholder": summary["placeholder_skipped"],
        }
        changes_sorted = sorted(changes, key=lambda c: c["logical_id"])
        truncated = len(changes_sorted) > limit
        changes_view = changes_sorted[:limit]
        if dry_run:
            return {
                "ok": True,
                "project_id": pid,
                "project_root": str(root),
                "dry_run": True,
                "export_revision": predicted_rev,
                "summary": summary_view,
                "changes": changes_view,
                "truncated": truncated,
                "conflicts": conflicts,
                "manifest_path": f"{cfg.get('asset_root', 'assets/pixelloom')}/manifest.json",
                "next": ["无冲突后调用 export_project(dry_run=false) 正式写入"] if not conflicts else ["先解决 conflicts（force / 更换 logical_id / 手动合并）"],
            }
        # 正式写入
        new_rev = predicted_rev
        for rel, data in pending_writes.items():
            _atomic_write(assets_root / rel, data)
        # 更新 state 记录
        new_state_files: dict[str, dict] = {}
        for lid, entry in new_entries.items():
            for f in entry.get("files") or []:
                rel = f["path"]
                new_state_files[rel] = {
                    "logical_id": lid,
                    "asset_id": entry.get("asset_id", ""),
                    "version": entry.get("version", 1),
                    "export_revision": new_rev,
                    "sha256": f.get("sha256", ""),
                    "bytes": f.get("bytes", 0),
                }
            entry["export_revision"] = new_rev if entry.get("status") != "deprecated" else entry.get("export_revision", new_rev)
        history = list(old_manifest.get("revision_history") or [])
        if has_changes:
            history.append({"revision": new_rev, "added": summary["added"], "updated": summary["updated"], "removed": summary["removed"], "at": now})
            history = history[-20:]
        assets_sorted = sorted(new_entries.values(), key=lambda e: e.get("logical_id", ""))
        manifest = {
            "manifest_version": 1,
            "project_id": pid,
            "project_name": cfg.get("name", ""),
            "engine": cfg.get("engine", "godot4"),
            "res_root": f"res://{cfg.get('asset_root', 'assets/pixelloom')}",
            "export_revision": new_rev,
            "generated_at": now,
            "generator": {"pixelloom": __version__, "engine": ENGINE_VERSION, "spec_schema": 1},
            "style": {"id": style.get("id"), "version": style.get("version"), "hash": style.get("hash")},
            "assets": assets_sorted,
            "deprecated": sorted(archived),
            "conflicts": conflicts,
            "revision_history": history,
        }
        _atomic_write_json(manifest_path, manifest)
        manifest_sha = _sha256_file(manifest_path)
        state = {
            "project_id": pid,
            "export_revision": new_rev,
            "updated_at": now,
            "manifest_sha256": manifest_sha,
            "files": new_state_files if mode != "incremental" else {**{k: v for k, v in state_files.items() if k in new_state_files or k not in pending_writes}, **new_state_files},
        }
        # 仅保留仍被 manifest 引用的 state 记录
        ref_paths = {f["path"] for e in assets_sorted for f in (e.get("files") or [])}
        state["files"] = {k: v for k, v in state["files"].items() if k in ref_paths}
        _atomic_write_json(state_path, state)
        history_line = {"type": "export", "project_id": pid, "revision": new_rev, "at": now, "summary": summary_view, "mode": mode, "conflicts": len(conflicts)}
        hist_path = _pixelloom_dir(root) / "history.jsonl"
        with open(hist_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(history_line, ensure_ascii=False) + "\n")
        cfg_new = {**cfg, "export_revision": new_rev, "updated_at": now, "export": {**(cfg.get("export") or {}), "manifest": f"{cfg.get('asset_root', 'assets/pixelloom')}/manifest.json", "texture_filter_hint": "nearest"}}
        _atomic_write_json(_pixelloom_dir(root) / "project.json", cfg_new)
        for lid, entry in new_entries.items():
            if entry.get("status") == "deprecated":
                conn.execute("UPDATE fx_project_assets SET status='deprecated', updated_at=? WHERE project_id=? AND logical_id=?", (now, pid, lid))
            else:
                conn.execute(
                    "UPDATE fx_project_assets SET version=?, asset_id=?, style_hash=?, updated_at=?, status='active' WHERE project_id=? AND logical_id=?",
                    (entry.get("version", 1), entry.get("asset_id", ""), entry.get("style_hash", ""), now, pid, lid),
                )
        _save_project_db(conn, cfg_new, root)
        conn.commit()
        return {
            "ok": True,
            "project_id": pid,
            "project_root": str(root),
            "dry_run": False,
            "export_revision": new_rev,
            "summary": summary_view,
            "changes": changes_view,
            "truncated": truncated,
            "conflicts": conflicts,
            "manifest_path": f"{cfg.get('asset_root', 'assets/pixelloom')}/manifest.json",
            "manifest_sha256": manifest_sha,
            "exported": len([e for e in assets_sorted if e.get("status") != "deprecated"]),
            "next": ["运行 check_style(scope='project') 作为交付门禁", "读取 manifest.json 的引擎 hints 接入工程"],
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- 用户素材换皮
def reskin_asset(
    settings,
    *,
    source: dict | None = None,
    palette: str | None = None,
    mode: str = "auto",
    mapping: dict | None = None,
    frames: dict | None = None,
    action: str = "preview",
    logical_id: str | None = None,
    project_id: str | None = None,
    allow_outside_style: bool = False,
) -> dict:
    if action not in ("preview", "save"):
        return error_result("E_SCHEMA_ENUM", f"未知 action「{action}」", "可选 preview / save", path="/action")
    palettes = load_palettes_for(settings)
    if not palette or palette not in palettes:
        return error_result("E_PALETTE_UNKNOWN", f"调色板「{palette}」不存在", "用 list_palettes 查看可用 id", path="/palette")
    try:
        root, cfg, style = _resolve_project(settings, project_id)
    except ProjectError:
        root, cfg, style = None, None, None
    if style is not None and not allow_outside_style:
        allowed = __import__("pixelloom.style", fromlist=["allowed_palette_ids"]).allowed_palette_ids(style)
        if palette not in allowed:
            return error_result("E_STYLE_PALETTE", f"调色板 {palette} 不在当前风格 palette_family 内", f"改用：{', '.join(sorted(allowed))} 或设置 allow_outside_style=true", path="/palette")
    src = source or {}
    if not isinstance(src, dict):
        return error_result("E_INPUT", "source 必须是对象", "形如 {path:'assets/raw/hero.png'} 或 {asset_id:'fx_...'} 或 {logical_id:'...'}")
    conn = db.connect(settings.db_path)
    try:
        src_path: Path | None = None
        src_label = ""
        derived_from = ""
        if src.get("path"):
            p = Path(str(src["path"])).expanduser()
            if not p.is_absolute():
                if root is None:
                    return error_result("E_PATH_FORBIDDEN", "相对路径需要已绑定项目", "先 init_project 或传绝对路径")
                p = root / p
            p = p.resolve()
            if root is not None and not _within(root, p):
                return error_result("E_PATH_FORBIDDEN", "源文件必须在项目根内", "将用户素材放在项目 user_asset_dirs 中", path="/source/path")
            if getattr(settings, "allowed_project_roots", "") and not _allowed_root(settings, p.parent):
                return error_result("E_ROOT_NOT_ALLOWED", "源路径不在允许根内", "")
            src_path = p
            src_label = str(src["path"])
        elif src.get("asset_id"):
            payload = _load_asset_payload(settings, conn, src["asset_id"])
            if not payload:
                return error_result("E_ASSET_NOT_FOUND", f"素材「{src['asset_id']}」不存在", "")
            src_path = payload["dir"] / "spritesheet.png"
            derived_from = src["asset_id"]
            src_label = src["asset_id"]
        elif src.get("logical_id"):
            pid = src.get("project_id") or (cfg or {}).get("project_id") or settings.current_project_id
            row = conn.execute("SELECT asset_id FROM fx_project_assets WHERE project_id=? AND logical_id=?", (pid, src["logical_id"])).fetchone()
            if not row:
                return error_result("E_ASSET_NOT_FOUND", f"项目资产「{src['logical_id']}」不存在", "")
            payload = _load_asset_payload(settings, conn, row["asset_id"])
            if not payload:
                return error_result("E_ASSET_NOT_FOUND", "资产文件缺失", "")
            src_path = payload["dir"] / "spritesheet.png"
            derived_from = row["asset_id"]
            src_label = src["logical_id"]
        if src_path is None or not src_path.is_file():
            return error_result("E_SOURCE_NOT_FOUND", "未找到源素材文件", "检查 source.path / asset_id / logical_id")
        from PIL import Image
        import numpy as np

        with Image.open(src_path) as im:
            im.load()
            src_img = im.convert("RGBA")
        src_sha = _sha256_file(src_path)
        # 切帧
        grid = None
        if isinstance(frames, dict) and frames.get("grid"):
            g = frames["grid"]
            if isinstance(g, list) and len(g) == 2 and all(isinstance(x, int) and x > 0 for x in g):
                grid = (g[0], g[1])
            elif isinstance(g, int) and g > 0:
                grid = (g, g)
        tiles: list[Any] = []
        if grid:
            gw, gh = grid
            cols = max(1, src_img.width // gw)
            rows_n = max(1, src_img.height // gh)
            count = int(frames.get("count") or (cols * rows_n))
            for idx in range(min(count, cols * rows_n)):
                x = (idx % cols) * gw
                y = (idx // cols) * gh
                tiles.append(src_img.crop((x, y, x + gw, y + gh)))
        else:
            tiles = [src_img]
        # 颜色统计与映射
        arr0 = np.array(tiles[0], dtype="uint8") if grid else np.array(src_img, dtype="uint8")
        all_px = []
        for t in tiles:
            a = np.array(t, dtype="uint8").reshape(-1, 4)
            all_px.append(a[a[:, 3] > 0][:, :3])
        stacked = np.concatenate(all_px, axis=0) if all_px else np.zeros((0, 3), dtype="uint8")
        if stacked.size == 0:
            return error_result("E_INPUT", "源素材没有不透明像素", "检查图片是否为空")
        uniq, counts = np.unique(stacked, axis=0, return_counts=True)
        colors = [(tuple(int(v) for v in row), int(cnt)) for row, cnt in zip(uniq, counts)]
        pal = palettes[palette]
        roles = pal.get("roles") or {}
        ramp = pal.get("ramp") or []

        def role_hex(role: str) -> str:
            if role.startswith("#") and len(role) == 7:
                return role.lower()
            if role in roles:
                return roles[role]
            return roles.get("mid") or (ramp[2] if len(ramp) > 2 else "#ffffff")

        mapping_out: list[dict] = []
        lut: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        explicit = {}
        if isinstance(mapping, dict):
            for k, v in mapping.items():
                if isinstance(k, str) and len(k) == 7 and k.startswith("#"):
                    explicit[tuple(int(k[i : i + 2], 16) for i in (1, 3, 5))] = str(v)
        order = sorted(colors, key=lambda c: 0.299 * c[0][0] + 0.587 * c[0][1] + 0.114 * c[0][2], reverse=True)
        n = len(order)
        for idx, (rgb, cnt) in enumerate(order):
            hex_from = "#{:02x}{:02x}{:02x}".format(*rgb)
            if rgb in explicit:
                role = explicit[rgb]
            else:
                lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255.0
                if n > 1:
                    q = idx / (n - 1)
                    if q <= 0.15:
                        role = "core"
                    elif q <= 0.35:
                        role = "hot"
                    elif q <= 0.65:
                        role = "mid"
                    elif q <= 0.85:
                        role = "edge"
                    else:
                        role = "outline" if lum < 0.25 or idx == n - 1 else "dark"
                else:
                    role = "mid"
            to_hex = role_hex(role)
            trgb = tuple(int(to_hex[i : i + 2], 16) for i in (1, 3, 5))
            lut[rgb] = trgb
            mapping_out.append({"from": hex_from, "from_hex": hex_from, "role": role if not role.startswith("#") else "", "to": to_hex, "to_hex": to_hex, "pixels": cnt})
        mapping_out.sort(key=lambda m: m["pixels"], reverse=True)

        def apply_img(img):
            a = np.array(img.convert("RGBA"), dtype="uint8")
            h, w = a.shape[:2]
            out = a.copy()
            flat = out.reshape(-1, 4)
            for rgb, trgb in lut.items():
                mask = (flat[:, 0] == rgb[0]) & (flat[:, 1] == rgb[1]) & (flat[:, 2] == rgb[2]) & (flat[:, 3] > 0)
                if mask.any():
                    flat[mask, 0] = trgb[0]
                    flat[mask, 1] = trgb[1]
                    flat[mask, 2] = trgb[2]
            out = flat.reshape(h, w, 4)
            return Image.fromarray(out, "RGBA")

        out_tiles = [apply_img(t) for t in tiles]
        # 组装输出图（保持原尺寸）
        if grid:
            gw, gh = grid
            cols = max(1, src_img.width // gw)
            out_sheet = Image.new("RGBA", src_img.size, (0, 0, 0, 0))
            for idx, t in enumerate(out_tiles):
                x = (idx % cols) * gw
                y = (idx // cols) * gh
                out_sheet.paste(t, (x, y))
        else:
            out_sheet = out_tiles[0]
        total_px = sum(c for _, c in colors)
        if all(isinstance(m.get("to"), str) and m["to"] != m["from"] for m in mapping_out):
            pass
        # 覆盖率：映射后的像素都算 matched（显式 mapping/luminance 总能映射）
        coverage = 1.0
        collapse = 1 - (len({m["to"] for m in mapping_out}) / max(1, len(mapping_out)))
        warnings: list[dict] = []
        if collapse > 0.5:
            warnings.append({"code": "W_RESKIN_COLLAPSE", "message": f"颜色塌缩比例 {int(round(collapse * 100))}%，多个源色映射到同一目标色", "hint": "改用角色更丰富的 palette 或显式 mapping"})
        if len(colors) > 24:
            warnings.append({"code": "W_RESKIN_LOW_COVERAGE", "message": f"源图含 {len(colors)} 种颜色，可能存在抗锯齿/渐变", "hint": "像素画换皮后仍会保留杂色，可先量化源图"})
        # 对比预览图
        comp = Image.new("RGBA", (out_sheet.width * 2 + 4, out_sheet.height), (0, 0, 0, 0))
        comp.paste(src_img, (0, 0))
        comp.paste(out_sheet, (out_sheet.width + 4, 0))
        import io as _io

        buf = _io.BytesIO()
        comp.save(buf, format="PNG")
        preview_b64 = __import__("base64").b64encode(buf.getvalue()).decode("ascii")
        mapping_view = mapping_out[:12]
        more = max(0, len(mapping_out) - 12)
        style_check = {"ok": True, "issues": []}
        if style is not None:
            issues = _audit_image_against_style(style, palettes, out_sheet, "reskin")
            style_check = {"ok": not any(i["severity"] == "error" for i in issues), "issues": issues[:3]}
        result = {
            "ok": True,
            "action": action,
            "palette": palette,
            "source": src_label,
            "source_sha256": src_sha,
            "mapping": mapping_view,
            "more": more,
            "coverage": round(coverage, 3),
            "collapse_ratio": round(collapse, 3),
            "warnings": warnings,
            "size": [out_sheet.width, out_sheet.height],
            "frames": len(out_tiles),
            "preview": {"image_block": {"mime": "image/png", "width": comp.width, "height": comp.height, "base64_bytes": len(preview_b64)}},
            "preview_png_b64": preview_b64,
            "style_check": style_check,
            "user_owned": True,
            "original_modified": False,
        }
        if action == "preview":
            result["next"] = ["确认对比图后调用 reskin_asset(action='save', logical_id='...') 入库"]
            return result
        # save：派生资产入库（origin=reskin，不改原文件）
        lid = logical_id or ""
        if lid:
            if not __import__("pixelloom.art.export", fromlist=["valid_logical_id"]).valid_logical_id(lid):
                return error_result("E_SCHEMA_PATTERN", "logical_id 非法", "使用小写 snake_case 分段路径，如 icons/reskin/hero", path="/logical_id")
        else:
            stem = Path(src_label).stem.lower()
            stem = __import__("re").sub(r"[^a-z0-9_]+", "_", stem).strip("_") or "asset"
            lid = f"icons/reskin/{stem}"
        out_dir = Path(settings.out_dir) / "art" / f"reskin-{src_sha[:8]}"
        out_dir.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(__import__("tempfile").mkdtemp(prefix=".tmp-reskin-", dir=str(out_dir.parent)))
        try:
            (tmp / "frames").mkdir(parents=True)
            for i, t in enumerate(out_tiles):
                t.save(tmp / "frames" / f"frame_{i:03d}.png")
            out_sheet.save(tmp / "spritesheet.png")
            (tmp / "preview.png").write_bytes(buf.getvalue())
            spec = {
                "spec_version": 1,
                "domain": "art",
                "kind": "art.prop" if len(out_tiles) > 1 else "art.icon",
                "name": lid.split("/")[-1],
                "title": f"换皮素材 {Path(src_label).name}",
                "description": "用户素材按目标调色板换色（origin=reskin，不改原文件）",
                "tags": ["reskin", "user_owned", palette],
                "canvas": {"width": out_tiles[0].width, "height": out_tiles[0].height},
                "timing": {"frames": len(out_tiles), "fps": 8 if len(out_tiles) > 1 else 1, "loop": False},
                "pivot": {"x": out_tiles[0].width // 2, "y": out_tiles[0].height // 2},
                "palette": palette,
                "seed": 0,
                "layers": [],
                "license": "user_owned",
                "style_id": style.get("id") if style else "",
                "style_hash": style.get("hash") if style else "",
                "logical_id": lid,
                "project_id": (cfg or {}).get("project_id", ""),
                "origin": "reskin",
            }
            lut_sig = "|".join(f"{k[0]},{k[1]},{k[2]}>{v[0]},{v[1]},{v[2]}" for k, v in sorted(lut.items()))
            aid = "fx_" + hashlib.sha256(f"reskin|{src_sha}|{palette}|{lut_sig}".encode()).hexdigest()[:12]
            meta = {
                "frames": [{"filename": str(i), "frame": {"x": (i % min(4, len(out_tiles))) * out_tiles[0].width, "y": (i // min(4, len(out_tiles))) * out_tiles[0].height, "w": out_tiles[0].width, "h": out_tiles[0].height}} for i in range(len(out_tiles))],
                "meta": {
                    "app": "pixelloom",
                    "version": __version__,
                    "image": "spritesheet.png",
                    "format": "RGBA8888",
                    "size": {"w": out_sheet.width, "h": out_sheet.height},
                    "scale": 1,
                    "frameTags": [],
                    "pixelloom": {
                        "spec_version": 1,
                        "engine_version": ENGINE_VERSION,
                        "spec_hash": model_hash(spec),
                        "asset_id": aid,
                        "kind": spec["kind"],
                        "domain": "art",
                        "origin": "reskin",
                        "derived_from": derived_from,
                        "source_sha256": src_sha,
                        "palette": {"id": palette, "ramp": pal.get("ramp", []), "roles": pal.get("roles", {})},
                        "style_id": spec["style_id"],
                        "style_hash": spec["style_hash"],
                        "logical_id": lid,
                        "project_id": spec["project_id"],
                        "art": {"quality": "final", "frames": len(out_tiles), "colors": len({m["to"] for m in mapping_out})},
                        "engine_hints": {"texture_filter": "nearest", "origin": "reskin"},
                        "license": "user_owned",
                    },
                },
            }
            (tmp / "effect.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (tmp / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if out_dir.exists():
                shutil.rmtree(out_dir)
            os.replace(tmp, out_dir)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        from .catalog import index_generated
        from .art.export import _describe_art_asset

        asset = _describe_art_asset(out_dir, aid, meta["meta"]["pixelloom"]["spec_hash"], "", spec, pal, cached=False)
        asset["origin"] = "reskin"
        asset["user_owned"] = True
        asset["logical_id"] = lid
        asset["project_id"] = spec["project_id"]
        asset["style_hash"] = spec["style_hash"]
        indexed = index_generated(settings, conn, asset, spec, pal, None)
        if cfg is not None:
            _bump_asset_version(conn, cfg["project_id"], lid, aid, spec["kind"], spec["title"], "art", asset["spec_hash"], spec["style_hash"])
        conn.commit()
        result.update({
            "asset_id": aid,
            "logical_id": lid,
            "files": {
                "spritesheet": str(out_dir / "spritesheet.png"),
                "metadata": str(out_dir / "metadata.json"),
                "preview": str(out_dir / "preview.png"),
                "rel_spritesheet": indexed["rel_path"],
            },
            "origin": "reskin",
            "derived_from": derived_from,
            "source_sha256": src_sha,
            "next": ["export_project(dry_run=true) 预览导出", "check_style(scope='project') 验证风格门禁"],
        })
        result.pop("preview_png_b64", None)
        return result
    finally:
        conn.close()


def model_hash(spec: dict) -> str:
    from .spec import model

    return model.spec_hash(spec)
