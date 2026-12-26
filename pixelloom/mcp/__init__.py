"""本地 MCP Server（Streamable HTTP 与 stdio 共用同一套工具定义与处理函数）。

工具面按 core(15) / full / expansion 裁剪（PIXELLOOM_TOOLSET=core|full|expansion|all，默认 core）；
既有 9 个 legacy 工具仍可经 tools/call 调用（tools/list 默认隐藏，PIXELLOOM_LEGACY_TOOLS=1 可列出）。
"""
from __future__ import annotations

import base64
import copy
import io
import json
import os
import re
import sys
from pathlib import Path

from .. import ENGINE_VERSION, PROTOCOL_VERSION, __version__
from ..catalog import db, library_stats, library_bridge
from ..compose import compose_effect as compose_effect_service
from ..jobs import get_job, plan_suite, start_batch_job
from ..palettes import load_palettes_for
from ..patterns import get_pattern, list_patterns
from ..project import (
    check_style as check_style_service,
    export_project as export_project_service,
    get_project as get_project_service,
    init_project as init_project_service,
    reskin_asset as reskin_asset_service,
    update_style as update_style_service,
)
from .. import asset_catalog
from ..recipes import get_recipe
from ..service.art import compose_art_service, render_art_service
from ..service.core import (
    atoms_payload,
    check_effect_service,
    element_themes_payload,
    element_variants_service,
    export_asset as export_asset_service,
    inspect_swap_service,
    list_user_palettes_service,
    palette_list_payload,
    patterns_payload,
    register_user_palette_service,
    render_effect as render_effect_service,
    search_assets_service,
    swap_user_asset_service,
    sync_library_service,
    validate_service,
)

CORE_NAMES = [
    "init_project", "get_project", "list_palettes", "list_atoms", "list_recipes", "get_recipe",
    "compose_effect", "compose_art", "validate_spec", "render_effect", "render_art",
    "export_asset", "export_project", "search_assets", "check_style",
]
FULL_NAMES = [
    "get_palette", "update_style", "render_batch", "get_job", "library_stats", "sync_library", "reskin_asset",
    "describe_capabilities",
]
LEGACY_NAMES = [
    "check_effect", "list_patterns", "get_pattern", "list_element_themes", "element_variants",
    "inspect_user_asset", "register_user_palette", "list_user_palettes", "swap_user_asset",
]
# 资产扩展 v2（Agent 可理解/拼接/变形/加强/挂载）：单独 toolset=expansion，不改变 core 15 / full 32 基线
EXPANSION_NAMES = ["describe_asset", "recommend_assets", "apply_modifiers"]

_OBJ = {"type": "object", "properties": {}}


def _approx_tokens(obj) -> float:
    import re as _re

    text = json.dumps(obj, ensure_ascii=False)
    cjk = len(_re.findall(r"[\u3400-\u9fff]", text))
    return cjk + (len(text) - cjk) / 4.0


def _thumb_png_b64(path: str | None, fallback_b64: str = "", max_side: int = 96) -> str:
    """把预览/图集压成小缩略图（最长边 ≤ max_side），避免 MCP 回传整张联络表。"""
    try:
        from PIL import Image

        if path and os.path.isfile(path):
            with Image.open(path) as im:
                im = im.convert("RGBA")
                im.thumbnail((max_side, max_side), Image.NEAREST)
                buf = io.BytesIO()
                im.save(buf, "PNG")
                return base64.b64encode(buf.getvalue()).decode("ascii")
        if fallback_b64:
            with Image.open(io.BytesIO(base64.b64decode(fallback_b64))) as im:
                im = im.convert("RGBA")
                im.thumbnail((max_side, max_side), Image.NEAREST)
                buf = io.BytesIO()
                im.save(buf, "PNG")
                return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return ""
    return ""


_DROP_KEYS = {"abs_path", "preview_abs", "home", "db_path", "out_dir", "index_dir"}
_BASENAME_KEYS = {"license_file"}
_PATHISH_KEYS = {
    "path", "root", "project_root", "project_dir", "library_root", "dir", "preview_path",
    "spritesheet", "spritesheet_path", "metadata", "effect", "preview", "frames_dir",
    "zip_path", "manifest_path", "contact_sheet_path", "parts_dir", "audio_dir", "godot_tres",
    "license", "file",
}
_ABS_PREFIX_RE = re.compile(
    r"^/(?:workspace|tmp|home|trae|Users|root|var|opt|data|mnt|srv|private|app|build|etc|usr|code|dev|run|media|proc|sys)(?:/|$)"
)
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_ABS_EMBED_RE = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s\"'，。；;)\]]+|/(?:workspace|tmp|home|trae|Users|root|var|opt|data|mnt|srv|private|app|build|etc|usr|code|dev|run|media|proc|sys)(?:/[^\s\"'，。；;)\]]*)?)"
)


def _looks_abs_path(value: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if value.startswith(("http://", "https://", "res://", "data:", "file://")):
        return False
    return bool(_ABS_PREFIX_RE.match(value) or _WIN_ABS_RE.match(value))


def _basename(value: str) -> str:
    s = str(value or "").replace("\\", "/").rstrip("/")
    return s.rsplit("/", 1)[-1] if "/" in s else s


def _rel_or_basename(settings, value: str) -> str:
    """把绝对路径转成相对 out_dir/home 的路径（不暴露真实绝对路径）；已是相对路径则原样保留。"""
    s = str(value or "")
    if not s:
        return ""
    if not _looks_abs_path(s):
        return s.replace("\\", "/")
    normalized = s.replace("\\", "/")
    try:
        p = Path(normalized)
        for base in (getattr(settings, "out_dir", None), getattr(settings, "home", None)):
            if not base:
                continue
            try:
                return p.resolve().relative_to(Path(base).resolve()).as_posix()
            except (ValueError, OSError):
                continue
    except OSError:
        pass
    return _basename(normalized)


def _sanitize_string(settings, value: str, key: str = "") -> str:
    if not value or value.startswith(("http://", "https://", "res://", "data:", "file://")):
        return value
    if key in _BASENAME_KEYS:
        return _basename(value)
    if _looks_abs_path(value):
        if key in _PATHISH_KEYS:
            return _rel_or_basename(settings, value)
        return _basename(value)
    if _ABS_EMBED_RE.search(value):
        return _ABS_EMBED_RE.sub(lambda m: _basename(m.group(0)) or "…", value)
    return value


def _sanitize_result(settings, obj, _key: str = ""):
    """递归清理 MCP 响应中的绝对路径（移除 abs_path/home，license_file 仅留文件名，路径改相对）。"""
    # 图片 base64（_images / preview_png_b64 / png_b64）是二进制编码，不能做路径替换，否则会破坏 padding
    if _key in ("_images", "preview_png_b64", "png_b64") or (_key == "data" and isinstance(obj, str) and len(obj) > 128):
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _DROP_KEYS:
                continue
            if k == "local_dev_key" and isinstance(v, dict):
                v = {kk: vv for kk, vv in v.items() if kk != "path"}
            out[k] = _sanitize_result(settings, v, k)
        return out
    if isinstance(obj, list):
        return [_sanitize_result(settings, item, _key) for item in obj]
    if isinstance(obj, str):
        return _sanitize_string(settings, obj, _key)
    return obj


def _compact_render_effect_result(settings, res: dict) -> dict:
    """MCP render_effect 摘要响应：不回显完整 spec/预览，只保留渲染定位与关键元数据（≤300 tokens）。"""
    eff = res.get("effect") if isinstance(res.get("effect"), dict) else {}
    files = res.get("files") if isinstance(res.get("files"), dict) else {}
    asset_id = res.get("asset_id", "")
    frames = eff.get("frames", res.get("frames"))
    fps = eff.get("fps", res.get("fps"))
    loop = eff.get("loop", res.get("loop"))
    canvas = eff.get("canvas", res.get("canvas"))
    kind = res.get("kind") or eff.get("kind", "")
    palette = eff.get("palette_id") or res.get("palette_id") or res.get("palette") or ""
    recipe = res.get("recipe") if isinstance(res.get("recipe"), dict) else {}
    out = {
        "ok": True,
        "asset_id": asset_id,
        "logical_id": res.get("logical_id", ""),
        "project_id": res.get("project_id", ""),
        "domain": res.get("domain", "vfx"),
        "kind": kind,
        "recipe_id": recipe.get("id") or res.get("recipe_id") or "",
        "palette": palette,
        "frames": frames,
        "fps": fps,
        "loop": loop,
        "canvas": canvas,
        "cached": bool(res.get("cached")),
        "license": res.get("license", "system"),
        "user_owned": bool(res.get("user_owned")),
        "pattern": res.get("pattern", ""),
        "element": res.get("element", ""),
        "parts": res.get("parts") or [],
        "external_refs": res.get("external_refs") or [],
        "preview_url": files.get("preview_url") or (f"{settings.base_url}/api/v1/assets/{asset_id}/preview" if asset_id else ""),
        # 兼容旧调用方的最小摘要（不包含完整 spec / act / parts_info / audio / 完整 files）
        "effect": {"kind": kind, "frames": frames, "fps": fps, "loop": loop},
    }
    if res.get("style_check"):
        sc = res["style_check"]
        out["style_check"] = {"ok": bool(sc.get("ok", True)), "issues": len(sc.get("issues") or [])}
    if asset_id:
        out["files"] = {
            "spritesheet_url": f"{settings.base_url}/api/v1/assets/{asset_id}/spritesheet",
            "preview_url": out["preview_url"],
        }
        rel_sheet = _rel_or_basename(settings, files.get("spritesheet") or "")
        if rel_sheet:
            out["files"]["spritesheet"] = rel_sheet
    warnings = [w.get("code") for w in (res.get("warnings") or []) if isinstance(w, dict) and w.get("code")]
    if warnings:
        out["warnings"] = warnings[:4]
    return {k: v for k, v in out.items() if not (isinstance(v, str) and v == "") and v is not None and v != []}


def _compact_render_art_result(settings, res: dict) -> dict:
    """MCP render_art 摘要响应：不回显完整 spec/路径表/大型 godot tiles，保留定位与关键元数据（≤300 tokens）。"""
    files = res.get("files") if isinstance(res.get("files"), dict) else {}
    asset_id = res.get("asset_id", "")
    recipe = res.get("recipe") if isinstance(res.get("recipe"), dict) else {}
    sc = res.get("style_check") if isinstance(res.get("style_check"), dict) else {}
    sc_issues = [i.get("code") for i in (sc.get("issues") or []) if isinstance(i, dict) and i.get("code")]
    out = {
        "ok": True,
        "asset_id": asset_id,
        "logical_id": res.get("logical_id", ""),
        "project_id": res.get("project_id", ""),
        "domain": "art",
        "kind": res.get("kind", ""),
        "recipe_id": recipe.get("id") or res.get("recipe_id") or "",
        "palette": res.get("palette_id") or res.get("palette") or "",
        "frames": res.get("frames"),
        "fps": res.get("fps"),
        "loop": res.get("loop"),
        "canvas": res.get("canvas"),
        "colors": res.get("colors"),
        "cached": bool(res.get("cached")),
        "preview_url": files.get("preview_url") or (f"{settings.base_url}/api/v1/assets/{asset_id}/preview" if asset_id else ""),
    }
    if sc:
        out["style_check"] = {"ok": bool(sc.get("ok", True)), "issues": sc_issues[:3]}
    if asset_id:
        out["files"] = {
            "spritesheet_url": files.get("spritesheet_url") or f"{settings.base_url}/api/v1/assets/{asset_id}/spritesheet",
            "preview_url": out["preview_url"],
        }
        rel_sheet = _rel_or_basename(settings, files.get("spritesheet_path") or files.get("spritesheet") or "")
        if rel_sheet:
            out["files"]["spritesheet"] = rel_sheet
    warnings = [w.get("code") for w in (res.get("warnings") or []) if isinstance(w, dict) and w.get("code")]
    if warnings:
        out["warnings"] = warnings[:4]
    return {k: v for k, v in out.items() if not (isinstance(v, str) and v == "") and v is not None and v != []}


def _schema(props: dict, required: list[str] | None = None) -> dict:
    out = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


_S = {"type": "string"}
_I = {"type": "integer"}
_B = {"type": "boolean"}
_A = {"type": "array", "items": {"type": "string"}}
_O = {"type": "object"}

TOOL_DEFS: dict[str, dict] = {
    "init_project": {"description": "初始化/绑定可选的项目上下文（增量同步导出与风格门禁；仅对 schema 支持的引擎有效；其他引擎请直接用 export_asset 通用导出）", "inputSchema": _schema({"project_root": _S, "name": _S, "engine": {"type": "string", "enum": ["godot4"]}, "style": {}, "pixel_scale": _I, "icon_size": _I, "tile_size": _I, "user_asset_dirs": _A, "overwrite": _B})},
    "get_project": {"description": "读取工程上下文、风格版本、计数与漂移摘要", "inputSchema": _schema({"project_id": _S, "project_root": _S, "include": _A})},
    "list_palettes": {"description": "列调色板（默认精简分页；detail=full 看角色表）", "inputSchema": _schema({"intent": _S, "tag": _S, "element": _S, "detail": {"type": "string", "enum": ["brief", "full"]}, "limit": _I, "offset": _I})},
    "list_atoms": {"description": "列原子（domain=vfx|art；默认精简分页）", "inputSchema": _schema({"domain": {"type": "string", "enum": ["vfx", "art", "all"]}, "type": _S, "detail": {"type": "string", "enum": ["brief", "full"]}, "limit": _I, "offset": _I})},
    "list_recipes": {"description": "列配方（domain 默认 vfx；art=图标/道具/地砖/UI）", "inputSchema": _schema({"domain": {"type": "string", "enum": ["vfx", "art", "all"]}, "kind": _S, "query": _S, "tag": _S, "pattern": _S, "detail": {"type": "string", "enum": ["brief", "full"]}, "limit": _I, "offset": _I})},
    "get_recipe": {"description": "按 id 取完整配方（含槽位、默认值与示例）", "inputSchema": _schema({"id": _S}, ["id"])},
    "compose_effect": {"description": "组合 VFX 配方/EffectSpec → 规范化 spec、诊断与预览", "inputSchema": _schema({"recipe_id": _S, "slots": _O, "spec": _O, "brief": _S, "preview": _B, "source_asset_id": _S})},
    "compose_art": {"description": "组合美术配方/ArtSpec → spec、风格预检与预览", "inputSchema": _schema({"recipe_id": _S, "slots": _O, "spec": _O, "palette": _S, "size": _I, "project_id": _S, "allow_outside_style": _B, "source_asset_id": _S, "preview": {"type": "string", "enum": ["none", "strip", "sheet"]}})},
    "validate_spec": {"description": "校验 AssetSpec（VFX/美术，带 code/path/hint）", "inputSchema": _schema({"spec": _O, "domain": _S, "lint": _B}, ["spec"])},
    "render_effect": {"description": "渲染特效入库（不写工程；logical_id 绑定导出名）", "inputSchema": _schema({"spec": _O, "spec_hash": _S, "recipe_id": _S, "slots": _O, "export": _O, "palette_override": _S, "logical_id": _S, "project_id": _S, "source_asset_id": _S})},
    "render_art": {"description": "渲染美术资产入库（不写工程；绑定 logical_id；返回摘要+缩略图）", "inputSchema": _schema({"spec": _O, "spec_hash": _S, "recipe_id": _S, "slots": _O, "project_id": _S, "logical_id": _S, "palette": _S, "seed": _I, "export": _O, "source_asset_id": _S})},
    "export_asset": {"description": "导出单资产（zip / 图集 / PNG 序列 / 引擎格式，或落盘工程）", "inputSchema": _schema({"asset_id": _S, "target": _S, "project_id": _S, "logical_id": _S, "format": _S, "scale": _I, "trim": _B, "overwrite": _S, "dry_run": _B}, ["asset_id"])},
    "export_project": {"description": "增量导出项目资产（默认 dry_run）", "inputSchema": _schema({"project_id": _S, "project_root": _S, "mode": {"type": "string", "enum": ["incremental", "full"]}, "dry_run": _B, "prune": _B, "include_stale": _B, "categories": _A, "limit": _I, "overwrite": {"type": "string", "enum": ["safe", "force", "fail"]}})},
    "search_assets": {"description": "检索素材/扩展目录（生成素材 + 本地素材库）", "inputSchema": _schema({"query": _S, "domain": _S, "kind": _S, "palette": _S, "pattern": _S, "source": _S, "modality": _S, "logical_id": _S, "project_id": _S, "type": _S, "family": _S, "target": _S, "limit": _I, "offset": _I, "verbose": _B})},
    "check_style": {"description": "风格门禁：asset/project/user_assets 审计", "inputSchema": _schema({"scope": {"type": "string", "enum": ["asset", "project", "user_assets"]}, "asset_id": _S, "logical_id": _S, "project_id": _S, "project_root": _S, "source": {"type": "string", "enum": ["library", "project_dir"]}, "limit": _I, "strict": _B})},
    "get_palette": {"description": "按 id 取调色板 roles/ramp", "inputSchema": _schema({"id": _S}, ["id"])},
    "update_style": {"description": "更新风格档（版本+1，返回 stale）", "inputSchema": _schema({"project_id": _S, "patch": _O, "label": _S})},
    "render_batch": {"description": "提交批量 Suite（≤64 变体，异步）", "inputSchema": _schema({"suite": _O}, ["suite"])},
    "get_job": {"description": "查询批量任务", "inputSchema": _schema({"job_id": _S}, ["job_id"])},
    "library_stats": {"description": "目录统计、配额与项目数", "inputSchema": _schema({"project_id": _S})},
    "sync_library": {"description": "只读同步本地素材库的用户素材到统一目录", "inputSchema": _schema({"force": _B})},
    "reskin_asset": {"description": "用户素材换色（preview/save，不改原图）", "inputSchema": _schema({"source": _O, "palette": _S, "mode": {"type": "string", "enum": ["auto", "luminance"]}, "mapping": _O, "frames": _O, "action": {"type": "string", "enum": ["preview", "save"]}, "logical_id": _S, "project_id": _S, "allow_outside_style": _B}, ["palette"])},
    "describe_capabilities": {"description": "自描述：工具面/调用链/错误码", "inputSchema": _schema({"toolset": {"type": "string", "enum": ["core", "full", "expansion", "all"]}})},
    # 资产扩展 v2（toolset=expansion 时出现在 tools/list；tools/call 始终可调用）
    "describe_asset": {"description": "查看扩展资产详情（asset.json 语义元数据/params/兼容资产/预览）", "inputSchema": _schema({"asset_id": _S, "include_preview": _B}, ["asset_id"])},
    "recommend_assets": {"description": "按场景/目标推荐资产并给出组合/挂载草稿", "inputSchema": _schema({"scene": _S, "brief": _S, "domain": _S, "target": _S, "genre": _S, "element": _S, "limit": _I})},
    "apply_modifiers": {"description": "变形/加强（scale/rotate/flip/wave/stretch/squash/shake/wind/intensity/glow/trail/color_shift/frame_hold/interpolate/decimate），返回预览", "inputSchema": _schema({"asset_id": _S, "asset_ids": _A, "layers": _A, "composition": {"type": "object", "description": "可选"}, "modifiers": _A, "target_kind": _S, "target_params": _O, "attach_mode": _S, "params": _O, "seed": _I, "preview": _B}, ["modifiers"])},
    # legacy（默认不在 tools/list 中，但 tools/call 可调用）
    "check_effect": {"description": "质量门禁：确定性/边缘/接缝/性能/act", "inputSchema": _schema({"recipe_id": _S, "slots": _O, "spec": _O})},
    "list_patterns": {"description": "列 P0 资产模式目录（C-01/06/09/22/26）", "inputSchema": _OBJ},
    "get_pattern": {"description": "按 id 取资产模式", "inputSchema": _schema({"id": _S}, ["id"])},
    "list_element_themes": {"description": "列 8 元素主题与色板校验", "inputSchema": _OBJ},
    "element_variants": {"description": "同一配方派生 8 元素变体", "inputSchema": _schema({"recipe_id": _S, "slots": _O, "elements": _A, "spec": _O, "render": _B, "export": _O}, ["recipe_id"])},
    "inspect_user_asset": {"description": "用户素材换皮适配检查", "inputSchema": _schema({"asset_id": _S, "path": _S})},
    "register_user_palette": {"description": "注册 user_* 用户色板", "inputSchema": _schema({"asset_id": _S, "palette": _O, "palette_id": _S, "name": _S, "force": _B})},
    "list_user_palettes": {"description": "列用户色板", "inputSchema": _OBJ},
    "swap_user_asset": {"description": "用户素材换皮合成（不复制）", "inputSchema": _schema({"user_asset": _S, "asset_id": _S, "recipe_id": _S, "slots": _O, "spec": _O, "preview": _B})},
}

TOOLS: list[dict] = [{"name": n, **TOOL_DEFS[n]} for n in CORE_NAMES + FULL_NAMES]

INSTRUCTIONS = (
    "PixelLoom 像素美术/特效服务。标准链路：get_project → list_recipes(domain='art'|'vfx')/get_recipe → "
    "compose_art/compose_effect → render_art/render_effect(logical_id) → export_project(dry_run=true→false) → "
    "check_style(scope='project')。render 只入库不写工程；风格级改动只用 update_style；"
    "角色/Boss/立绘/字体不由程序化生成（标 user/human-todo，占位仅可 reskin_asset）。"
)


def _err(code: str, message: str, hint: str = "", retryable: bool = False, **extra) -> dict:
    return {"ok": False, "error": {"code": code, "message": message, "hint": hint, "retryable": retryable, **extra}}


def _toolset(settings) -> str:
    ts = str(os.environ.get("PIXELLOOM_TOOLSET", getattr(settings, "toolset", "core")) or "core").lower()
    return ts if ts in ("core", "full", "expansion", "all") else "core"


def resolve_toolset(settings, toolset: str | None = None) -> str:
    """解析实际生效的工具面：core / full / expansion / all。"""
    ts = str(toolset or _toolset(settings)).lower()
    if ts not in ("core", "full", "expansion", "all"):
        return "core"
    return ts


def tools_for(settings, toolset: str | None = None) -> list[dict]:
    ts = resolve_toolset(settings, toolset)
    names = list(CORE_NAMES)
    if ts in ("full", "all"):
        names += list(FULL_NAMES)
    if ts in ("expansion", "all"):
        names += list(EXPANSION_NAMES)
    if os.environ.get("PIXELLOOM_LEGACY_TOOLS", "") in ("1", "true", "yes"):
        names += list(LEGACY_NAMES)
    return [{"name": n, **TOOL_DEFS[n]} for n in names]


class _ArgError(Exception):
    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def _int_arg(args: dict, key: str, default: int, lo: int, hi: int) -> int:
    if key not in args or args.get(key) is None:
        return default
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _ArgError("E_SCHEMA_TYPE", f"参数 {key} 必须为整数", f"{key} 需为 {lo}..{hi} 的整数")
    return max(lo, min(hi, value))


def _detail_arg(args: dict, default: str = "brief") -> str:
    value = args.get("detail")
    if value is None or value == "":
        return default
    if not isinstance(value, str) or value.lower() not in ("brief", "full"):
        raise _ArgError("E_SCHEMA_ENUM", f"参数 detail 取值非法：{value!r}", "可选 brief / full")
    return value.lower()


def _call_tool(settings, name: str, args: dict, project_id: str | None = None) -> dict:
    try:
        res = _call_tool_impl(settings, name, args, project_id=project_id)
    except _ArgError as exc:
        res = _err(exc.code, exc.message, exc.hint)
    return _sanitize_result(settings, res)


def _call_tool_impl(settings, name: str, args: dict, project_id: str | None = None) -> dict:
    args = dict(args or {})
    if project_id and not args.get("project_id"):
        args["project_id"] = project_id
    if name not in TOOL_DEFS:
        return _err("E_TOOL_UNKNOWN", f"未知工具：{name}", "调用 tools/list 查看可用工具")
    if name == "init_project":
        res = init_project_service(
            settings,
            project_root=args.get("project_root"),
            name=args.get("name"),
            engine=args.get("engine", "godot4"),
            style=args.get("style"),
            pixel_scale=args.get("pixel_scale"),
            icon_size=args.get("icon_size"),
            tile_size=args.get("tile_size"),
            user_asset_dirs=args.get("user_asset_dirs"),
            overwrite=bool(args.get("overwrite", False)),
        )
        if res.get("ok"):
            settings.current_project_id = res["project_id"]
        return res
    if name == "get_project":
        include = args.get("include")
        if isinstance(include, str):
            include = [include]
        return get_project_service(settings, project_id=args.get("project_id"), include=include, project_root=args.get("project_root"))
    if name == "update_style":
        return update_style_service(settings, patch=args.get("patch"), label=args.get("label"), project_id=args.get("project_id"))
    if name == "check_style":
        return check_style_service(
            settings,
            scope=args.get("scope", "asset"),
            asset_id=args.get("asset_id"),
            logical_id=args.get("logical_id"),
            project_id=args.get("project_id"),
            project_root=args.get("project_root"),
            source=args.get("source"),
            limit=_int_arg(args, "limit", 10, 1, 50),
            strict=bool(args.get("strict", False)),
        )
    if name == "list_palettes":
        full_list = palette_list_payload(intent=args.get("intent"), tag=args.get("tag"), element=args.get("element"), settings=settings)
        detail = _detail_arg(args)
        limit = _int_arg(args, "limit", 20, 1, 100)
        offset = _int_arg(args, "offset", 0, 0, 100000)
        page = full_list[offset : offset + limit]
        if detail == "full":
            items = page
        else:
            # 预算 ≤500 tokens：省略 ramp（detail=full / get_palette 查看），intent 截断 3 项
            items = [
                {"id": p.get("id"), "name": p.get("name"), "element": p.get("element"), "accent": p.get("accent"), "intent": (p.get("intent") or [])[:3]}
                for p in page
            ]
        return {"ok": True, "total": len(full_list), "offset": offset, "limit": limit, "detail": detail, "palettes": items, "hint": "精简摘要（≤500 tokens）；detail=\"full\" 或 get_palette(id) 查看 ramp/roles"}
    if name == "get_palette":
        pal = load_palettes_for(settings).get(args.get("id", ""))
        if not pal:
            return _err("E_PALETTE_UNKNOWN", f"调色板「{args.get('id')}」不存在", "用 list_palettes 查看可用 id")
        return {"ok": True, "palette": pal}
    if name == "list_atoms":
        atype = args.get("type")
        detail = _detail_arg(args)
        domain = args.get("domain")
        res = atoms_payload(atype, detail=detail, domain=domain)
        if res.get("ok") is False:
            return _err("E_ATOM_UNKNOWN", res["error"]["message"], res["error"]["hint"])
        if atype:
            return {"ok": True, **res}
        all_atoms = res.get("atoms", [])
        limit = _int_arg(args, "limit", 10, 1, 50)
        offset = _int_arg(args, "offset", 0, 0, 100000)
        page = all_atoms[offset : offset + limit]
        if detail == "full":
            return {"ok": True, "total": len(all_atoms), "offset": offset, "limit": limit, "detail": detail, "atoms": page}
        compact = [
            {"type": a["type"], "name": a.get("name", ""), "domain": a.get("domain", "vfx"), "intent": a.get("intent", ""), "required": a.get("required_fields", []), "key_params": list((a.get("key_params") or {}).keys())}
            for a in page
        ]
        return {"ok": True, "total": len(all_atoms), "offset": offset, "limit": limit, "detail": detail, "atoms": compact, "hint": "detail=\"full\"（或 list_atoms(type=...)）查看完整参数与用法"}
    if name == "list_recipes":
        dom = str(args.get("domain", "vfx") or "vfx").lower()
        if dom not in ("vfx", "art", "all"):
            return _err("E_SCHEMA_ENUM", f"未知 domain「{dom}」", "可选 vfx / art / all")
        recipes = asset_catalog.merged_list_recipes(
            domain=None if dom == "all" else dom,
            kind=args.get("kind"),
            query=args.get("query"),
            tag=args.get("tag"),
            detail=True,
            pattern=args.get("pattern"),
        )
        if args.get("pattern"):
            recipes = [r for r in recipes if r.get("pattern") == args["pattern"]]
        total = len(recipes)
        detail = _detail_arg(args)
        limit = _int_arg(args, "limit", 10, 1, 30)
        offset = _int_arg(args, "offset", 0, 0, 100000)
        page = recipes[offset : offset + limit]
        if detail == "full":
            items = page
        else:
            items = []
            for r in page:
                item = {
                    "id": r["id"],
                    "name": r.get("name", ""),
                    "domain": r.get("domain", "vfx"),
                    "kind": r.get("kind", ""),
                    "intent": (r.get("intent") or [])[:3],
                    "slots": list((r.get("slots") or {}).keys()),
                }
                for extra in ("license", "preview_url"):
                    if extra in r:
                        item[extra] = r[extra]
                items.append(item)
        return {"ok": True, "domain": dom, "total": total, "offset": offset, "limit": limit, "detail": detail, "recipes": items, "hint": "get_recipe(id) 查看槽位定义"}
    if name == "get_recipe":
        rid = str(args.get("id", "") or "")
        rec = get_recipe(rid)
        if not rec:
            rec = asset_catalog.merged_recipe_detail(rid)
        if not rec:
            return _err("E_RECIPE_UNKNOWN", f"配方「{rid}」不存在", "用 list_recipes 查看可用 id")
        rec = copy.deepcopy(rec)
        catalog_rec = asset_catalog.merged_recipe_detail(rid)
        if catalog_rec:
            for key in ("license", "preview_url", "category"):
                if key in catalog_rec:
                    rec.setdefault(key, catalog_rec[key])
        for key in ("locked", "pack_id", "pack_name", "pack_price"):
            rec.pop(key, None)
        rec.setdefault("domain", "art" if str(rec.get("kind", "")).startswith("art.") else "vfx")
        slots_default = {k: v.get("default") for k, v in (rec.get("slots") or {}).items() if "default" in v}
        rec.setdefault("example", {"slots": slots_default})
        return {"ok": True, "recipe": rec}
    if name in ("compose_effect", "compose_art"):
        exp_keys = ("asset_id", "asset_ids", "assets", "layers", "modifiers", "composition", "plan", "target_kind")
        use_exp = any(k in args and args.get(k) is not None for k in exp_keys)
        if not use_exp and args.get("recipe_id"):
            from ..expansion.catalog import get_asset as _exp_get_asset, get_composite_recipe as _exp_get_comp
            if _exp_get_comp(str(args["recipe_id"])) is not None:
                use_exp = True
            elif name == "compose_effect" and _exp_get_asset(str(args["recipe_id"])) is not None:
                use_exp = True
        if use_exp:
            from ..expansion import service as expansion_service
            exp_args = dict(args)
            if name == "compose_art" and not exp_args.get("domain"):
                exp_args["domain"] = "art"
            res = expansion_service.compose_tool(exp_args, settings=settings)
            images = []
            if isinstance(res, dict) and res.get("preview_png_b64"):
                images.append(res.pop("preview_png_b64"))
            if isinstance(res, dict):
                res["_images"] = images
            return res
    if name == "compose_effect":
        res = compose_effect_service(
            settings, recipe_id=args.get("recipe_id"), slots=args.get("slots"), spec=args.get("spec"),
            brief=args.get("brief"), preview=bool(args.get("preview", True)),
            source_asset_id=args.get("source_asset_id"),
        )
        images = []
        preview = res.pop("preview", None) if isinstance(res, dict) else None
        if preview and preview.get("png_b64"):
            images.append(preview["png_b64"])
            res["preview"] = {k: v for k, v in preview.items() if k != "png_b64"}
        res["_images"] = images
        return res
    if name == "compose_art":
        res = compose_art_service(
            settings,
            recipe_id=args.get("recipe_id"),
            slots=args.get("slots"),
            spec=args.get("spec"),
            palette=args.get("palette"),
            size=args.get("size"),
            project_id=args.get("project_id"),
            preview=args.get("preview", "strip"),
            allow_outside_style=bool(args.get("allow_outside_style", False)),
            source_asset_id=args.get("source_asset_id"),
        )
        images = []
        preview = res.pop("preview", None) if isinstance(res, dict) else None
        if preview and preview.get("png_b64"):
            images.append(preview["png_b64"])
            res["preview"] = {k: v for k, v in preview.items() if k != "png_b64"}
        if isinstance(res, dict):
            res["_images"] = images
        return res
    if name == "validate_spec":
        spec = args.get("spec")
        if spec is None:
            return _err("E_INPUT", "缺少 spec", "传入完整 AssetSpec")
        return validate_service(settings, spec, lint=bool(args.get("lint", True)))
    if name in ("render_effect", "render_art"):
        exp_keys = ("asset_id", "asset_ids", "assets", "layers", "modifiers", "composition", "target_kind", "target_params", "attach_mode")
        use_exp = any(k in args and args.get(k) is not None for k in exp_keys)
        if not use_exp and args.get("recipe_id"):
            from ..expansion.catalog import get_asset as _exp_get_asset, get_composite_recipe as _exp_get_comp
            rid = str(args.get("recipe_id"))
            if _exp_get_comp(rid) is not None or (name == "render_effect" and _exp_get_asset(rid) is not None):
                use_exp = True
            elif (os.path.join(os.path.dirname(os.path.dirname(__file__)), "factory_v2", "recipes", f"{rid}.json")).replace("\\", "/"):
                from pathlib import Path as _P
                if _P(os.path.join(os.path.dirname(os.path.dirname(__file__)), "factory_v2", "recipes", f"{rid}.json")).is_file():
                    use_exp = True
        if use_exp:
            from ..expansion import service as expansion_service
            exp_args = dict(args)
            if name == "render_art" and not exp_args.get("domain"):
                exp_args["domain"] = "art"
            res = expansion_service.render_tool(settings, exp_args)
            images = []
            if isinstance(res, dict) and res.get("preview_png_b64"):
                images.append(res.pop("preview_png_b64"))
            if isinstance(res, dict):
                res["_images"] = images
            return res
    if name == "render_effect":
        try:
            res = render_effect_service(
                settings,
                recipe_id=args.get("recipe_id"),
                slots=args.get("slots"),
                spec=args.get("spec"),
                spec_hash=args.get("spec_hash"),
                export_override=args.get("export"),
                palette_override=args.get("palette_override"),
                logical_id=args.get("logical_id"),
                project_id=args.get("project_id"),
                source_asset_id=args.get("source_asset_id"),
            )
        except Exception as exc:  # noqa: BLE001
            return _err("E_RENDER_FAILED", f"{exc.__class__.__name__}: {exc}", "检查 spec 或查看 validate_spec 诊断")
        raw_preview = res.pop("preview_png_b64", "")
        if res.get("ok"):
            files = res.get("files") or {}
            thumb_path = files.get("preview_path") or files.get("spritesheet") or files.get("spritesheet_path") or ""
            thumb = _thumb_png_b64(thumb_path, raw_preview)
            res = _compact_render_effect_result(settings, res)
            if _approx_tokens(res) > 300:
                res.pop("files", None)
                res.pop("parts", None)
                res.pop("external_refs", None)
            res["_images"] = [thumb] if thumb else []
            return res
        images = [raw_preview] if raw_preview else []
        res["_images"] = images
        return res
    if name == "render_art":
        try:
            res = render_art_service(
                settings,
                recipe_id=args.get("recipe_id"),
                slots=args.get("slots"),
                spec=args.get("spec"),
                spec_hash=args.get("spec_hash"),
                project_id=args.get("project_id"),
                logical_id=args.get("logical_id"),
                palette=args.get("palette"),
                seed=args.get("seed"),
                export_override=args.get("export"),
                source_asset_id=args.get("source_asset_id"),
            )
        except Exception as exc:  # noqa: BLE001
            return _err("E_RENDER_FAILED", f"{exc.__class__.__name__}: {exc}", "检查 ArtSpec 或先调用 compose_art")
        raw_preview = res.pop("preview_png_b64", "")
        if res.get("ok"):
            files = res.get("files") or {}
            thumb_path = files.get("preview_path") or files.get("spritesheet_path") or files.get("preview") or files.get("spritesheet") or ""
            thumb = _thumb_png_b64(thumb_path, raw_preview)
            res = _compact_render_art_result(settings, res)
            if _approx_tokens(res) > 300:
                res.pop("files", None)
                res.pop("colors", None)
                res.pop("preview_url", None)
            res["_images"] = [thumb] if thumb else []
            return res
        images = [raw_preview] if raw_preview else []
        res["_images"] = images
        return res
    if name == "render_batch":
        return _tool_render_batch(settings, args)
    if name == "get_job":
        conn = db.connect(settings.db_path)
        try:
            job = get_job(conn, args.get("job_id", ""))
        finally:
            conn.close()
        if not job:
            return _err("E_JOB_NOT_FOUND", f"任务「{args.get('job_id')}」不存在", "检查 job_id")
        return {"ok": True, "job": job}
    if name == "export_asset":
        fmt = args.get("format", "zip")
        allowed = ["zip", "spritesheet", "png_sequence", "godot"]
        if fmt not in allowed:
            return _err("E_SCHEMA_ENUM", f"未知导出格式「{fmt}」", f"可选：{', '.join(allowed)}", allowed=allowed)
        try:
            return export_asset_service(
                settings, args.get("asset_id", ""), fmt=fmt, scale=args.get("scale"), trim=args.get("trim"),
                target=args.get("target", "archive"), project_id=args.get("project_id"),
                logical_id=args.get("logical_id"), overwrite=args.get("overwrite", "safe"),
                dry_run=bool(args.get("dry_run", False)),
            )
        except Exception as exc:  # noqa: BLE001
            return _err("E_EXPORT_FAILED", str(exc), "检查 asset_id")
    if name == "export_project":
        cats = args.get("categories")
        if isinstance(cats, str):
            cats = [cats]
        return export_project_service(
            settings,
            project_id=args.get("project_id"),
            project_root=args.get("project_root"),
            mode=args.get("mode", "incremental"),
            dry_run=bool(args.get("dry_run", True)),
            prune=bool(args.get("prune", False)),
            include_stale=bool(args.get("include_stale", False)),
            categories=cats,
            limit=_int_arg(args, "limit", 20, 1, 50),
            overwrite=args.get("overwrite", "safe"),
        )
    if name == "search_assets":
        limit = _int_arg(args, "limit", 5, 1, 50)
        offset = _int_arg(args, "offset", 0, 0, 100000)
        res = search_assets_service(
            settings, query=args.get("query", ""), kind=args.get("kind"), palette=args.get("palette"),
            pattern=args.get("pattern"), source=args.get("source"), modality=args.get("modality"),
            domain=args.get("domain"), logical_id=args.get("logical_id"), project_id=args.get("project_id"),
            limit=limit, offset=offset,
            type=args.get("type"), family=args.get("family") or args.get("effect_family"),
            element=args.get("element"), genre=args.get("genre"), target=args.get("target"),
            attach_mode=args.get("attach_mode"), style=args.get("style"), hero=args.get("hero"),
        )
        if not bool(args.get("verbose", False)):
            compact_keys = ("id", "name", "source", "domain", "modality", "kind", "pattern_id", "logical_id", "project_id", "exported", "score", "why", "license", "palette")
            exp_keys = ("type", "effect_family", "element", "genres", "style", "target", "attach_mode", "frames", "dimensions", "blend_mode", "compatible_slots", "tags", "preview_url", "spritesheet_url")

            def _mcp_compact(item: dict) -> dict:
                return {k: item.get(k) for k in (exp_keys if item.get("source") == "expansion" else ()) + compact_keys if k in item}

            res["results"] = [_mcp_compact(item) for item in res.get("results", [])]
            res["detail"] = "compact"
            res["hint"] = "默认精简分页；verbose=true 可返回 tags/abs_path/preview_url 等完整字段"
        else:
            res["detail"] = "full"
        return {"ok": True, **res}
    if name == "library_stats":
        conn = db.connect(settings.db_path)
        try:
            st = library_stats(conn, settings)
            st["projects"] = conn.execute("SELECT COUNT(*) AS n FROM fx_projects").fetchone()["n"]
            st["by_domain"] = {k: v for k, v in (st.get("by_kind") or {}).items()}
        finally:
            conn.close()
        st["toolset"] = _toolset(settings)
        return {"ok": True, **st}
    if name == "sync_library":
        return sync_library_service(settings, force=bool(args.get("force", False)))
    if name == "describe_capabilities":
        ts = resolve_toolset(settings, args.get("toolset"))
        return {
            "ok": True,
            "product": "PixelLoom",
            "version": __version__,
            "toolset": ts,
            "tools": [t["name"] for t in tools_for(settings, ts)],
            "toolsets": {"core": CORE_NAMES, "full": FULL_NAMES, "expansion": EXPANSION_NAMES, "legacy": LEGACY_NAMES},
            "chains": {
                "vfx": "list_recipes(domain='vfx') -> get_recipe -> compose_effect -> render_effect -> export_asset",
                "art": "list_recipes(domain='art') -> get_recipe -> compose_art -> render_art -> export_project(dry_run=true -> false)",
                "project": "init_project -> get_project -> export_project -> check_style",
                "library": "search_assets / library_stats / sync_library",
                "expansion": "describe_asset / recommend_assets / apply_modifiers",
            },
            "docs": {"discovery": f"{settings.base_url}/api/v1/discovery", "library_ui": f"{settings.base_url}/library/"},
        }
    if name == "reskin_asset":
        res = reskin_asset_service(
            settings,
            source=args.get("source"),
            palette=args.get("palette"),
            mode=args.get("mode", "auto"),
            mapping=args.get("mapping"),
            frames=args.get("frames"),
            action=args.get("action", "preview"),
            logical_id=args.get("logical_id"),
            project_id=args.get("project_id"),
            allow_outside_style=bool(args.get("allow_outside_style", False)),
        )
        images = []
        if res.get("preview_png_b64"):
            images.append(res.pop("preview_png_b64"))
        if isinstance(res, dict):
            res["_images"] = images
        return res
    if name == "describe_asset":
        from ..expansion import service as expansion_service
        res = expansion_service.describe_tool(args.get("asset_id", ""), include_preview=bool(args.get("include_preview", True)), settings=settings)
        images = []
        if isinstance(res, dict) and res.get("preview_png_b64"):
            images.append(res.pop("preview_png_b64"))
        if isinstance(res, dict):
            res["_images"] = images
        return res
    if name == "recommend_assets":
        from ..expansion import service as expansion_service
        limit = _int_arg(args, "limit", 8, 1, 20)
        return expansion_service.recommend_tool(args.get("scene", ""), args.get("brief", ""), domain=args.get("domain"), target=args.get("target"), genre=args.get("genre"), element=args.get("element"), limit=limit, settings=settings)
    if name == "apply_modifiers":
        from ..expansion import service as expansion_service
        res = expansion_service.apply_modifiers_tool(args, settings=settings)
        images = []
        if isinstance(res, dict) and res.get("preview_png_b64"):
            images.append(res.pop("preview_png_b64"))
        if isinstance(res, dict):
            res["_images"] = images
        return res
    # ---- legacy tools（保持兼容）
    if name == "list_patterns":
        return {"ok": True, "patterns": patterns_payload()}
    if name == "get_pattern":
        pat = get_pattern(args.get("id", ""))
        if not pat:
            return _err("E_PATTERN_UNKNOWN", f"资产模式「{args.get('id')}」不存在", "用 list_patterns 查看可用 id")
        return {"ok": True, "pattern": pat}
    if name == "list_element_themes":
        return {"ok": True, "themes": element_themes_payload(settings)}
    if name == "element_variants":
        return element_variants_service(
            settings, recipe_id=args.get("recipe_id", ""), slots=args.get("slots"), elements=args.get("elements"),
            spec_patch=args.get("spec"), render=bool(args.get("render", False)), export_override=args.get("export"),
        )
    if name == "inspect_user_asset":
        return inspect_swap_service(settings, asset_id=args.get("asset_id"), path=args.get("path"))
    if name == "register_user_palette":
        return register_user_palette_service(
            settings, palette=args.get("palette"), asset_id=args.get("asset_id"), palette_id=args.get("palette_id"),
            name=args.get("name"), force=bool(args.get("force", False)),
        )
    if name == "list_user_palettes":
        return {"ok": True, **list_user_palettes_service(settings)}
    if name == "swap_user_asset":
        return swap_user_asset_service(
            settings, user_asset=args.get("user_asset"), asset_id=args.get("asset_id"),
            recipe_id=args.get("recipe_id", "local_swap_hit"), slots=args.get("slots"),
            spec_patch=args.get("spec"), preview=bool(args.get("preview", True)),
        )
    if name == "check_effect":
        return check_effect_service(settings, recipe_id=args.get("recipe_id"), slots=args.get("slots"), spec=args.get("spec"))
    return _err("E_TOOL_UNKNOWN", f"未知工具：{name}", "调用 tools/list 查看可用工具")


def _tool_render_batch(settings, args: dict) -> dict:
    suite = args.get("suite")
    if not isinstance(suite, dict):
        return _err("E_INPUT", "缺少 suite 对象", "形如 {base:{recipe_id,slots}, axes:{palette:[...], seed:[...]}}")
    try:
        plan = plan_suite(suite, settings)
    except ValueError as exc:
        return _err("E_SUITE_INVALID", str(exc), "检查 base.recipe_id、axes 槽位名与变体数上限", retryable=False)
    started = start_batch_job(settings, suite)
    return {**started, "expected_variants": len(plan["variants"]), "next": f"调用 get_job(job_id='{started['job_id']}') 轮询"}


MCP_SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05", "2024-10-07")
MCP_LATEST_VERSION = MCP_SUPPORTED_VERSIONS[0]


def parse_error_response() -> dict:
    """JSON-RPC 2.0 解析错误（畸形 JSON），HTTP 返回 400，stdio 写入一行后继续服务。"""
    return {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}, "id": None}


def invalid_request_response(msg_id=None) -> dict:
    return {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid Request"}, "id": msg_id}


def negotiate_protocol_version(params: dict | None = None) -> str:
    """按客户端请求协商 MCP 协议版本；未请求或不在支持列表时回落到服务端最新支持版本。"""
    params = params if isinstance(params, dict) else {}
    requested = str(params.get("protocolVersion") or "").strip()
    if requested in MCP_SUPPORTED_VERSIONS:
        return requested
    return MCP_LATEST_VERSION


def _normalize_error_result(result) -> dict:
    """统一 MCP 工具错误体为 {ok:false, error:{code,message,hint,retryable,...}}。"""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return result
    out = copy.deepcopy(result)
    err = out.get("error")
    if isinstance(err, dict):
        if not err.get("code"):
            err["code"] = "E_TOOL_FAILED"
        if err.get("message") is None:
            err["message"] = "工具调用失败"
        err.setdefault("hint", "")
        err.setdefault("retryable", False)
        if "retry_after_seconds" in err and "retry_after" not in err:
            err["retry_after"] = err["retry_after_seconds"]
        if "retry_after" in err and "retry_after_seconds" not in err:
            err["retry_after_seconds"] = err["retry_after"]
        out["error"] = err
        return out
    diags = out.get("diagnostics") if isinstance(out.get("diagnostics"), list) else []
    d0 = diags[0] if diags and isinstance(diags[0], dict) else {}
    out["error"] = {
        "code": str(d0.get("code") or out.get("code") or "E_TOOL_FAILED"),
        "message": str(d0.get("message") or out.get("message") or "工具调用失败"),
        "hint": str(d0.get("hint") or ""),
        "retryable": bool(d0.get("retryable", False)),
    }
    for extra_key in ("allowed", "retry_after_seconds", "retry_after"):
        if extra_key in d0:
            out["error"][extra_key] = d0[extra_key]
    return out


def _format_result(result: dict) -> dict:
    result = _normalize_error_result(result)
    images = result.pop("_images", []) if isinstance(result, dict) else []
    is_error = bool(result.get("ok") is False) if isinstance(result, dict) else False
    content: list[dict] = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
    for b64 in images[:1]:
        if b64:
            content.append({"type": "image", "data": b64, "mimeType": "image/png"})
    out: dict = {"content": content}
    if is_error:
        out["isError"] = True
    return out


def handle_message(settings, msg: dict, project_id: str | None = None) -> dict | None:
    if not isinstance(msg, dict):
        return invalid_request_response()
    method = msg.get("method", "")
    msg_id = msg.get("id")
    if msg_id is None:
        return None

    def reply(result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method == "initialize":
        params = msg.get("params") or {}
        protocol_version = negotiate_protocol_version(params)
        client_info = params.get("clientInfo") if isinstance(params, dict) and isinstance(params.get("clientInfo"), dict) else {}
        return reply(
            {
                "protocolVersion": protocol_version,
                "supportedProtocolVersions": list(MCP_SUPPORTED_VERSIONS),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "pixelloom", "version": __version__, "schema_version": 1, "engine_version": ENGINE_VERSION},
                "instructions": INSTRUCTIONS,
                **({"clientInfo": {"name": str(client_info.get("name") or ""), "version": str(client_info.get("version") or "")}} if client_info else {}),
            }
        )
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": tools_for(settings)})
    if method == "tools/call":
        params = msg.get("params", {})
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "Invalid params: params 必须为对象"}}
        name = params.get("name", "")
        if not isinstance(name, str) or not name:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "Invalid params: 缺少工具名 name"}}
        arguments = params.get("arguments", {}) or {}
        if not isinstance(arguments, dict):
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "Invalid params: arguments 必须为对象"}}
        if project_id is None:
            project_id = msg.get("_project_id")
        try:
            result = _call_tool(settings, name, arguments, project_id=project_id)
        except Exception as exc:  # noqa: BLE001
            result = _err("E_TOOL_FAILED", f"{exc.__class__.__name__}: {exc}", "工具执行失败；检查参数或查看 /api/v1/status", retryable=True)
        result = _sanitize_result(settings, result)
        return reply(_format_result(result))
    err_body = {"code": "E_METHOD_UNKNOWN", "message": f"method not found: {method}", "hint": "支持 initialize / ping / tools/list / tools/call", "retryable": False}
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": err_body["message"], "data": {"ok": False, "error": err_body}}}


_handle = handle_message


def _write_json_line(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def run_stdio(settings=None) -> None:
    from ..config import load as load_settings

    if settings is None:
        settings = load_settings()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            # 畸形 JSON：返回 JSON-RPC 解析错误并继续读取后续行，进程不退出
            _write_json_line(parse_error_response())
            continue
        if isinstance(msg, list):
            out = []
            for item in msg:
                if not isinstance(item, dict):
                    out.append(invalid_request_response())
                    continue
                try:
                    r = handle_message(settings, item)
                except Exception as exc:  # noqa: BLE001
                    out.append({"jsonrpc": "2.0", "id": item.get("id"), "error": {"code": -32603, "message": f"Internal error: {exc.__class__.__name__}"}})
                    continue
                if r is not None:
                    out.append(r)
            if out:
                _write_json_line(out)
            continue
        if not isinstance(msg, dict):
            _write_json_line(invalid_request_response())
            continue
        try:
            response = handle_message(settings, msg)
        except Exception as exc:  # noqa: BLE001
            response = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"Internal error: {exc.__class__.__name__}"}}
        if response is not None:
            _write_json_line(response)
