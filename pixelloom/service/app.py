"""FastAPI 服务：/api/v1/*、/mcp（Streamable HTTP）、本地素材库与静态预览页。"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import ENGINE_VERSION, PROTOCOL_VERSION, __version__
from .. import mcp as mcp_mod
from .. import showcase as showcase_mod
from ..catalog import db, get_asset, library_bridge, library_stats, search_assets
from ..catalog import row_to_asset
from ..library.api import create_library_router
from ..compose import compose_effect
from ..config import Settings, load as load_settings
from ..export import EXPORT_ACTION_FORMATS, build_export_zip
from ..jobs import get_job
from ..palettes import load_palettes_for
from ..patterns import get_pattern, list_patterns
from ..patterns.element import list_element_themes
from ..project import (
    check_style as check_style_service,
    export_project as export_project_service,
    get_project as get_project_service,
    init_project as init_project_service,
    reskin_asset as reskin_asset_service,
    update_style as update_style_service,
)
from .. import asset_catalog
from ..recipes import get_recipe, list_recipes, load_recipes
from ..spec import model
from ..style import style_presets_payload
from .art import compose_art_service, render_art_service
from .core import (
    act_timing_service,
    asset_dir_from_row,
    atoms_payload,
    check_effect_service,
    element_variants_service,
    inspect_swap_service,
    list_user_palettes_service,
    palette_list_payload,
    pattern_payload,
    patterns_payload,
    register_user_palette_service,
    render_effect,
    search_assets_service,
    status_payload,
    swap_user_asset_service,
    sync_library_service,
    validate_service,
)

SERVER_STARTED_AT = time.time()
_MCP_SESSIONS: set[str] = set()


class ApiError(Exception):
    """统一结构化错误：HTTP 响应体固定为 {ok:false,error:{code,message,hint,retryable,...}}。"""

    def __init__(self, status_code: int, code: str, message: str, hint: str = "", retryable: bool = False, extra: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable
        self.extra = extra or {}


def _error_body(code: str, message: str, hint: str = "", retryable: bool = False, extra: dict | None = None) -> dict:
    err = {"code": code, "message": message, "hint": hint, "retryable": bool(retryable)}
    if extra:
        err.update(extra)
    return {"ok": False, "error": err}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(
        title="PixelLoom API",
        version=__version__,
        description="程序化像素特效生成器：素材语法 + 确定性渲染 + 独立 MCP Server。",
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def conn():
        return db.connect(settings.db_path)

    # ---------------------------------------------------------------- 静态页
    web_dir = settings.web_dir

    @app.get("/", include_in_schema=False)
    def index():
        idx = web_dir / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>PixelLoom</h1><p>预览页资源缺失</p>")
        return FileResponse(idx)

    if web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    # ---------------------------------------------------------------- 本地素材库
    app.include_router(create_library_router(settings))
    lib_web = settings.library_web_dir
    if lib_web.is_dir():
        app.mount("/library/static", StaticFiles(directory=str(lib_web)), name="library-static")

    # ---------------------------------------------------------------- 系统
    @app.get("/api/v1/health", tags=["system"])
    def health():
        return {"ok": True, "product": "PixelLoom", "version": __version__, "engine_version": ENGINE_VERSION}

    @app.get("/api/v1/status", tags=["system"])
    def status():
        return status_payload(settings, protocol=PROTOCOL_VERSION)

    @app.get("/api/v1/discovery", tags=["system"])
    def discovery():
        palettes = palette_list_payload(settings=settings)
        recipes = list_recipes()
        base = settings.base_url
        return {
            "product": "PixelLoom",
            "version": __version__,
            "engine_version": ENGINE_VERSION,
            "summary": "开源像素美术与特效资产库：程序化生成像素特效/图标/道具/地砖/UI，支持声明式配方与原子编辑、确定性渲染导出、本地素材管理，以及 REST + MCP 接入。",
            "mcp": {
                "endpoint": f"{base}/mcp",
                "protocol": PROTOCOL_VERSION,
                "stdio": "python -m pixelloom mcp",
                "toolsets": list(mcp_mod.TOOLSETS) if hasattr(mcp_mod, "TOOLSETS") else [mcp_mod._toolset(settings)],
                "tools": [t["name"] for t in mcp_mod.tools_for(settings)],
                "tools_full": [t["name"] for t in mcp_mod.TOOLS],
                "legacy_tools": list(mcp_mod.LEGACY_NAMES),
            },
            "api": {
                "base": f"{base}/api/v1",
                "library_base": f"{base}/library/api/v1",
                "library_ui": f"{base}/library/",
                "endpoints": [
                    {"method": "GET", "path": "/api/v1/palettes", "desc": "列出调色板"},
                    {"method": "GET", "path": "/api/v1/palettes/{id}", "desc": "完整 PaletteUnit"},
                    {"method": "GET", "path": "/api/v1/atoms", "desc": "原子类型与参数（?detail=full）"},
                    {"method": "GET", "path": "/api/v1/recipes", "desc": "列出配方（?kind=hit&pattern=hit_react&query=斩击）"},
                    {"method": "GET", "path": "/api/v1/recipes/{id}", "desc": "完整配方"},
                    {"method": "GET", "path": "/api/v1/patterns", "desc": "资产模式目录"},
                    {"method": "GET", "path": "/api/v1/elements", "desc": "8 元素主题与色板"},
                    {"method": "POST", "path": "/api/v1/element-variants", "desc": "同一配方派生 8 元素变体（可 render=true 落盘）"},
                    {"method": "POST", "path": "/api/v1/compose", "desc": "组合 recipe/spec → 规范化 spec + 诊断 + 预览"},
                    {"method": "POST", "path": "/api/v1/compose/art", "desc": "组合美术配方 → spec + 预览"},
                    {"method": "POST", "path": "/api/v1/validate", "desc": "校验 EffectSpec/ArtSpec"},
                    {"method": "POST", "path": "/api/v1/check", "desc": "质量门禁：确定性/边缘溢出/循环接缝/性能/色数/act"},
                    {"method": "POST", "path": "/api/v1/act", "desc": "动作时序：windup/recovery 与命中停顿/震屏/击退"},
                    {"method": "POST", "path": "/api/v1/render", "desc": "渲染特效并入库"},
                    {"method": "POST", "path": "/api/v1/render/art", "desc": "渲染美术资产入库"},
                    {"method": "POST", "path": "/api/v1/batch", "desc": "批量生成 Suite（异步）"},
                    {"method": "GET", "path": "/api/v1/jobs/{id}", "desc": "批量任务状态"},
                    {"method": "GET", "path": "/api/v1/search", "desc": "统一目录检索（生成素材 + 本地素材库）"},
                    {"method": "GET", "path": "/api/v1/assets/{id}", "desc": "资产详情"},
                    {"method": "GET", "path": "/api/v1/assets/{id}/preview", "desc": "预览图"},
                    {"method": "GET", "path": "/api/v1/assets/{id}/player.json", "desc": "播放器帧表与事件"},
                    {"method": "GET", "path": "/api/v1/assets/{id}/export", "desc": "导出 zip（?format=zip|spritesheet|png_sequence|godot）"},
                    {"method": "GET", "path": "/api/v1/library/stats", "desc": "统一目录统计"},
                    {"method": "POST", "path": "/api/v1/library/sync", "desc": "只读同步本地素材库用户素材到统一目录"},
                    {"method": "GET", "path": "/api/v1/showcase", "desc": "资产橱窗目录：统计、分类、套件与资产卡片数据"},
                    {"method": "GET", "path": "/api/v1/showcase/assets/{id}", "desc": "资产橱窗详情"},
                    {"method": "GET", "path": "/library/", "desc": "本地素材管理页面（识别文件夹/扫描/上传/标签/检索）"},
                    {"method": "GET", "path": "/library/api/v1/discovery", "desc": "素材库能力发现"},
                ],
            },
            "palettes": [{"id": p["id"], "name": p["name"], "intent": p["intent"], "usage": p["usage"], "element": p.get("element", ""), "accent": p.get("accent", "")} for p in palettes],
            "recipes": [{"id": r["id"], "name": r["name"], "kind": r["kind"], "pattern": r.get("pattern", ""), "intent": r["intent"]} for r in recipes],
            "patterns": [{"id": p["id"], "code": p["code"], "name": p["name"], "priority": p["priority"], "generation": p["generation"], "recipes": p["recipes"]} for p in list_patterns()],
            "elements": [{"element": t["element"], "label": t["label"], "palette": t["palette"], "sfx_variant": t["sfx_variant"]} for t in list_element_themes(load_palettes_for(settings))],
            "kinds": dict(model.KIND_LABELS),
            "library": library_bridge.library_state(settings),
        }

    # ---------------------------------------------------------------- 目录查询
    @app.get("/api/v1/palettes", tags=["catalog"])
    def api_palettes(intent: str | None = None, tag: str | None = None, element: str | None = None, detail: bool = False):
        return {"palettes": palette_list_payload(intent=intent, tag=tag, element=element, detail=detail, settings=settings)}

    @app.get("/api/v1/palettes/{palette_id}", tags=["catalog"])
    def api_palette(palette_id: str):
        pal = load_palettes_for(settings).get(palette_id)
        if not pal:
            raise ApiError(404, "E_PALETTE_NOT_FOUND", f"palette not found: {palette_id}", "用 GET /api/v1/palettes 查看可用 id")
        return {"palette": pal}

    # ---------------------------------------------------------------- 资产橱窗（只读展示）
    @app.get("/api/v1/showcase", tags=["catalog"])
    def api_showcase():
        return showcase_mod.showcase_payload(settings)

    @app.get("/api/v1/showcase/previews/{asset_id}", tags=["catalog"])
    def api_showcase_preview(asset_id: str):
        path = showcase_mod.preview_path(asset_id)
        if not path:
            raise ApiError(404, "E_SHOWCASE_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "用 GET /api/v1/showcase 查看可用资产")
        return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/v1/showcase/assets/{asset_id}", tags=["catalog"])
    def api_showcase_asset(asset_id: str):
        res = showcase_mod.asset_detail(settings, asset_id)
        if not res:
            raise ApiError(404, "E_SHOWCASE_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "用 GET /api/v1/showcase 查看可用资产")
        return res

    @app.get("/api/v1/showcase/assets/{asset_id}/spritesheet", tags=["catalog"])
    def api_showcase_spritesheet(asset_id: str):
        path = showcase_mod.spritesheet_path(asset_id)
        if not path:
            raise ApiError(404, "E_SHOWCASE_SPRITESHEET_NOT_FOUND", f"spritesheet not found: {asset_id}", "该资产没有可播放的 spritesheet")
        return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    # 扩展 v2 资产（factory_v2，全量开放）
    @app.get("/api/v1/expansion/assets", tags=["catalog"])
    def api_expansion_assets(type: str | None = None, target: str | None = None, effect_family: str | None = None, element: str | None = None, limit: int = 100):
        from ..expansion.catalog import load_catalog, semantic_summary

        metas, order = load_catalog()
        items = []
        for aid in order:
            meta = metas[aid]
            if type and meta.get("type") != type:
                continue
            if target and meta.get("target") != target:
                continue
            if effect_family and meta.get("effect_family") != effect_family:
                continue
            if element and meta.get("element") != element:
                continue
            items.append(semantic_summary(meta))
            if len(items) >= max(1, min(int(limit), 500)):
                break
        return {"ok": True, "total": len(order), "count": len(items), "assets": items}

    @app.get("/api/v1/expansion/assets/{asset_id}", tags=["catalog"])
    def api_expansion_asset(asset_id: str):
        from ..expansion.catalog import describe_meta, get_asset

        meta = get_asset(asset_id)
        if meta is None:
            raise ApiError(404, "E_ASSET_UNKNOWN", f"asset not found: {asset_id}", "用 GET /api/v1/expansion/assets 查看可用资产")
        detail = describe_meta(meta, include_preview=False)
        return {
            "ok": True,
            "asset": meta,
            "semantic": detail["semantic"],
            "preview_url": f"/api/v1/expansion/assets/{asset_id}/preview",
        }

    @app.get("/api/v1/expansion/assets/{asset_id}/preview", tags=["catalog"])
    def api_expansion_preview(asset_id: str):
        from ..expansion.catalog import get_asset, preview_file

        if get_asset(asset_id) is None:
            raise ApiError(404, "E_ASSET_UNKNOWN", f"asset not found: {asset_id}", "用 GET /api/v1/expansion/assets 查看可用资产")
        p = preview_file(asset_id)
        if p is None or not p.is_file():
            raise ApiError(404, "E_ASSET_NOT_FOUND", "preview missing", "重新运行 python -m pixelloom.expansion.pipeline")
        return FileResponse(str(p), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/v1/expansion/assets/{asset_id}/spritesheet", tags=["catalog"])
    def api_expansion_spritesheet(asset_id: str):
        from ..expansion.catalog import asset_dir, get_asset

        if get_asset(asset_id) is None:
            raise ApiError(404, "E_ASSET_UNKNOWN", f"asset not found: {asset_id}", "用 GET /api/v1/expansion/assets 查看可用资产")
        p = asset_dir(asset_id)
        if p is None or not (p / "spritesheet.png").is_file():
            raise ApiError(404, "E_SHOWCASE_SPRITESHEET_NOT_FOUND", "spritesheet missing", "重新运行 python -m pixelloom.expansion.pipeline")
        return FileResponse(str(p / "spritesheet.png"), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/v1/expansion/assets/{asset_id}/export", tags=["catalog"])
    def api_expansion_export(asset_id: str, format: str = "zip", scale: int | None = None, trim: bool | None = None):
        from ..expansion.service import export_pilot_asset

        res = export_pilot_asset(asset_id, fmt=format, scale=scale, trim=trim, settings=settings)
        if res is None:
            raise ApiError(404, "E_ASSET_UNKNOWN", f"asset not found: {asset_id}", "用 GET /api/v1/expansion/assets 查看可用资产")
        if not res.get("ok"):
            err = res.get("error") or {}
            code = err.get("code", "E_EXPORT_FAILED")
            raise ApiError(400, code, err.get("message", "export failed"), err.get("hint", ""), extra={k: v for k, v in err.items() if k not in ("code", "message", "hint")})
        return FileResponse(res["abs_path"], media_type="application/zip", filename=res["filename"])

    @app.get("/api/v1/atoms", tags=["catalog"])
    def api_atoms(type: str | None = None, detail: str = "brief", domain: str | None = None):
        res = atoms_payload(type, detail=detail, domain=domain)
        if res.get("ok") is False:
            err = res.get("error", {})
            raise ApiError(404, err.get("code", "E_ATOM_UNKNOWN"), err.get("message", "atom not found"), err.get("hint", "用 GET /api/v1/atoms 查看可用类型"))
        return res

    @app.get("/api/v1/recipes", tags=["catalog"])
    def api_recipes(kind: str | None = None, pattern: str | None = None, query: str | None = None, tag: str | None = None, detail: bool = False, domain: str | None = None):
        recs = asset_catalog.merged_list_recipes(domain=domain, kind=kind, query=query, tag=tag, detail=detail)
        if pattern:
            recs = [r for r in recs if r.get("pattern") == pattern]
        return {"recipes": recs, "total": len(recs)}

    @app.get("/api/v1/recipes/{recipe_id}", tags=["catalog"])
    def api_recipe(recipe_id: str):
        rec = get_recipe(recipe_id)
        catalog_rec = asset_catalog.merged_recipe_detail(recipe_id)
        if not rec and not catalog_rec:
            raise ApiError(404, "E_RECIPE_NOT_FOUND", f"recipe not found: {recipe_id}", "用 GET /api/v1/recipes 查看可用 id")
        if catalog_rec:
            rec = {**catalog_rec, **rec} if rec else catalog_rec
        rec.pop("locked", None)
        rec.pop("pack_id", None)
        rec.pop("pack_name", None)
        rec.pop("pack_price", None)
        return {"recipe": rec}

    # ---------------------------------------------------------------- P0 资产模式
    @app.get("/api/v1/patterns", tags=["patterns"])
    def api_patterns():
        return {"ok": True, "patterns": patterns_payload()}

    @app.get("/api/v1/patterns/{pattern_id}", tags=["patterns"])
    def api_pattern(pattern_id: str):
        pat = pattern_payload(pattern_id)
        if not pat:
            raise ApiError(404, "E_PATTERN_NOT_FOUND", f"pattern not found: {pattern_id}", "用 GET /api/v1/patterns 查看可用 id")
        return {"ok": True, "pattern": pat}

    @app.get("/api/v1/elements", tags=["patterns"])
    def api_elements():
        return {"ok": True, "themes": list_element_themes(load_palettes_for(settings))}

    @app.post("/api/v1/element-variants", tags=["patterns"])
    def api_element_variants(payload: dict = Body(...)):
        return element_variants_service(
            settings,
            recipe_id=payload.get("recipe_id", ""),
            slots=payload.get("slots"),
            elements=payload.get("elements"),
            spec_patch=payload.get("spec"),
            render=bool(payload.get("render", False)),
            export_override=payload.get("export"),
        )

    @app.post("/api/v1/swap/inspect", tags=["patterns"])
    def api_swap_inspect(payload: dict = Body(...)):
        return inspect_swap_service(settings, asset_id=payload.get("asset_id"), path=payload.get("path"))

    @app.post("/api/v1/swap/palette", tags=["patterns"])
    def api_swap_palette(payload: dict = Body(...)):
        return register_user_palette_service(
            settings,
            palette=payload.get("palette"),
            asset_id=payload.get("asset_id"),
            palette_id=payload.get("palette_id"),
            name=payload.get("name"),
            force=bool(payload.get("force", False)),
        )

    @app.get("/api/v1/swap/palettes", tags=["patterns"])
    def api_swap_palettes():
        return {"ok": True, **list_user_palettes_service(settings)}

    @app.post("/api/v1/swap/apply", tags=["patterns"])
    def api_swap_apply(payload: dict = Body(...)):
        return swap_user_asset_service(
            settings,
            user_asset=payload.get("user_asset"),
            asset_id=payload.get("asset_id"),
            recipe_id=payload.get("recipe_id", "local_swap_hit"),
            slots=payload.get("slots"),
            spec_patch=payload.get("spec"),
            preview=bool(payload.get("preview", True)),
        )

    # ---------------------------------------------------------------- 组合/校验/渲染
    def _maybe_expansion_render(payload: dict, *, domain_hint: str | None = None) -> dict | None:
        """REST /api/v1/render(/art) 自动识别扩展 v2 资产/组合/挂载/修改器请求并路由到 expansion 服务。"""
        try:
            from ..expansion.catalog import FACTORY_V2_DIR, get_asset, get_composite_recipe

            exp_keys = ("asset_id", "asset_ids", "assets", "layers", "modifiers", "composition", "plan", "target_kind", "target_params", "attach_mode")
            use_exp = any(k in payload and payload.get(k) is not None for k in exp_keys)
            rid = payload.get("recipe_id")
            if not use_exp and rid:
                srid = str(rid)
                if get_composite_recipe(srid) is not None:
                    use_exp = True
                elif domain_hint != "art" and get_asset(srid) is not None:
                    use_exp = True
                elif (FACTORY_V2_DIR / "recipes" / f"{srid}.json").is_file():
                    use_exp = True
            if not use_exp:
                return None
            from ..expansion import service as expansion_service

            exp_args = dict(payload)
            if domain_hint == "art" and not exp_args.get("domain"):
                exp_args["domain"] = "art"
            res = expansion_service.render_tool(settings, exp_args)
            res.pop("preview_png_b64", None)
            return res
        except Exception:  # noqa: BLE001
            return None

    def _expansion_http_response(res: dict):
        return res

    @app.post("/api/v1/expansion/compose", tags=["render"])
    def api_expansion_compose(payload: dict = Body(...)):
        from ..expansion import service as expansion_service

        res = expansion_service.compose_tool(payload, settings=settings)
        res.pop("preview_png_b64", None)
        return _expansion_http_response(res)

    @app.post("/api/v1/expansion/modifiers", tags=["render"])
    def api_expansion_modifiers(payload: dict = Body(...)):
        from ..expansion import service as expansion_service

        res = expansion_service.apply_modifiers_tool(payload, settings=settings)
        res.pop("preview_png_b64", None)
        return _expansion_http_response(res)

    @app.post("/api/v1/compose", tags=["render"])
    def api_compose(payload: dict = Body(...)):
        rec_id = payload.get("recipe_id")
        spec = payload.get("spec")
        is_art = bool(isinstance(spec, dict) and (spec.get("domain") == "art" or str(spec.get("kind", "")).startswith("art."))) or bool(rec_id and str((get_recipe(rec_id) or {}).get("kind", "")).startswith("art."))
        if is_art:
            res = compose_art_service(
                settings,
                recipe_id=rec_id,
                slots=payload.get("slots"),
                spec=spec,
                palette=payload.get("palette"),
                size=payload.get("size"),
                project_id=payload.get("project_id"),
                preview=bool(payload.get("preview", True)),
                allow_outside_style=bool(payload.get("allow_outside_style", False)),
                source_asset_id=payload.get("source_asset_id"),
            )
        else:
            res = compose_effect(
                settings,
                recipe_id=rec_id,
                slots=payload.get("slots"),
                spec=spec,
                brief=payload.get("brief"),
                preview=bool(payload.get("preview", True)),
                source_asset_id=payload.get("source_asset_id"),
            )
        return res

    @app.post("/api/v1/compose/art", tags=["render"])
    def api_compose_art(payload: dict = Body(...)):
        res = compose_art_service(
            settings,
            recipe_id=payload.get("recipe_id"),
            slots=payload.get("slots"),
            spec=payload.get("spec"),
            palette=payload.get("palette"),
            size=payload.get("size"),
            project_id=payload.get("project_id"),
            preview=payload.get("preview", "strip"),
            allow_outside_style=bool(payload.get("allow_outside_style", False)),
            source_asset_id=payload.get("source_asset_id"),
        )
        return res

    # ---------------------------------------------------------------- 项目 / 风格
    @app.post("/api/v1/project/init", tags=["project"])
    def api_project_init(payload: dict = Body(...)):
        return init_project_service(
            settings,
            project_root=payload.get("project_root"),
            name=payload.get("name"),
            engine=payload.get("engine", "godot4"),
            style=payload.get("style"),
            pixel_scale=payload.get("pixel_scale"),
            icon_size=payload.get("icon_size"),
            tile_size=payload.get("tile_size"),
            user_asset_dirs=payload.get("user_asset_dirs"),
            overwrite=bool(payload.get("overwrite", False)),
        )

    @app.get("/api/v1/project", tags=["project"])
    def api_project_get(project_id: str | None = None, include: str | None = None, project_root: str | None = None):
        inc = [x.strip() for x in include.split(",")] if include else None
        return get_project_service(settings, project_id=project_id, include=inc, project_root=project_root)

    @app.post("/api/v1/style/update", tags=["project"])
    def api_style_update(payload: dict = Body(...)):
        return update_style_service(settings, patch=payload.get("patch") or {k: v for k, v in payload.items() if k not in ("project_id", "label")}, label=payload.get("label"), project_id=payload.get("project_id"))

    @app.post("/api/v1/style/check", tags=["project"])
    def api_style_check(payload: dict = Body(...)):
        return check_style_service(
            settings,
            scope=payload.get("scope", "asset"),
            asset_id=payload.get("asset_id"),
            logical_id=payload.get("logical_id"),
            project_id=payload.get("project_id"),
            project_root=payload.get("project_root"),
            source=payload.get("source"),
            limit=int(payload.get("limit", 10) or 10),
            strict=bool(payload.get("strict", False)),
            spec=payload.get("spec"),
        )

    @app.get("/api/v1/style/presets", tags=["project"])
    def api_style_presets():
        return {"ok": True, "presets": style_presets_payload()}

    @app.post("/api/v1/project/export", tags=["project"])
    def api_project_export(payload: dict = Body(...)):
        return export_project_service(
            settings,
            project_id=payload.get("project_id"),
            project_root=payload.get("project_root"),
            mode=payload.get("mode", "incremental"),
            dry_run=bool(payload.get("dry_run", True)),
            prune=bool(payload.get("prune", False)),
            include_stale=bool(payload.get("include_stale", False)),
            categories=payload.get("categories"),
            limit=int(payload.get("limit", 20) or 20),
            overwrite=payload.get("overwrite", "safe"),
            logical_ids=payload.get("logical_ids"),
            asset_ids=payload.get("asset_ids"),
            allow_placeholder=payload.get("allow_placeholder"),
        )

    @app.post("/api/v1/render/art", tags=["render"])
    def api_render_art(payload: dict = Body(...)):
        exp_res = _maybe_expansion_render(payload, domain_hint="art")
        if exp_res is not None:
            return _expansion_http_response(exp_res)
        res = render_art_service(
            settings,
            recipe_id=payload.get("recipe_id"),
            slots=payload.get("slots"),
            spec=payload.get("spec"),
            spec_hash=payload.get("spec_hash"),
            project_id=payload.get("project_id"),
            logical_id=payload.get("logical_id"),
            palette=payload.get("palette"),
            seed=payload.get("seed"),
            export_override=payload.get("export"),
            source_asset_id=payload.get("source_asset_id"),
        )
        res.pop("preview_png_b64", None)
        return res

    @app.post("/api/v1/reskin", tags=["project"])
    def api_reskin(payload: dict = Body(...)):
        res = reskin_asset_service(
            settings,
            source=payload.get("source"),
            palette=payload.get("palette"),
            mode=payload.get("mode", "auto"),
            mapping=payload.get("mapping"),
            frames=payload.get("frames"),
            action=payload.get("action", "preview"),
            logical_id=payload.get("logical_id"),
            project_id=payload.get("project_id"),
            allow_outside_style=bool(payload.get("allow_outside_style", False)),
        )
        res.pop("preview_png_b64", None)
        return res

    @app.post("/api/v1/validate", tags=["render"])
    def api_validate(payload: dict = Body(...)):
        spec = payload.get("spec")
        rid = payload.get("recipe_id")
        if spec is None and not rid:
            raise ApiError(400, "E_INPUT_MISSING", "missing spec or recipe_id", '请求体需形如 {"spec": {...}, "lint": true} 或 {"recipe_id": "frost_nova", "slots": {...}}')
        if spec is None:
            rec = get_recipe(rid) or {}
            if str(rec.get("kind", "")).startswith("art.") or payload.get("domain") == "art":
                composed = compose_art_service(
                    settings,
                    recipe_id=rid,
                    slots=payload.get("slots"),
                    spec=payload.get("patch") or payload.get("spec_patch"),
                    palette=payload.get("palette"),
                    size=payload.get("size"),
                    project_id=payload.get("project_id"),
                    preview="none",
                    allow_outside_style=bool(payload.get("allow_outside_style", False)),
                )
            else:
                composed = compose_effect(
                    settings,
                    recipe_id=rid,
                    slots=payload.get("slots"),
                    spec=payload.get("patch") or payload.get("spec_patch"),
                    brief=payload.get("brief"),
                    preview=False,
                )
            if not composed.get("ok"):
                return {
                    "ok": False,
                    "normalized": composed.get("spec"),
                    "spec_hash": composed.get("spec_hash", ""),
                    "diagnostics": composed.get("diagnostics", []),
                    "warnings": composed.get("warnings", []),
                    "lint": None,
                    "act": None,
                    "recipe_id": rid,
                }
            spec = composed.get("spec")
            if spec is None:
                # 大 spec 未内联（spec_stored）：直接返回组合成功与校验摘要
                return {"ok": True, "normalized": None, "spec_hash": composed.get("spec_hash", ""), "diagnostics": [], "warnings": composed.get("warnings", []), "lint": None, "act": None, "recipe_id": rid, "spec_stored": True}
        res = validate_service(settings, spec, lint=bool(payload.get("lint", True)))
        if rid:
            res["recipe_id"] = rid
        return res

    @app.post("/api/v1/check", tags=["render"])
    def api_check(payload: dict = Body(...)):
        if not payload.get("recipe_id") and payload.get("spec") is None:
            raise ApiError(400, "E_INPUT_MISSING", "missing recipe_id or spec", '请求体需形如 {"recipe_id": "frost_nova", "slots": {"seed": 1}} 或 {"spec": {...}}')
        return check_effect_service(
            settings,
            recipe_id=payload.get("recipe_id"),
            slots=payload.get("slots"),
            spec=payload.get("spec"),
        )

    @app.post("/api/v1/act", tags=["render"])
    def api_act(payload: dict = Body(...)):
        if not payload.get("recipe_id") and payload.get("spec") is None:
            raise ApiError(400, "E_INPUT_MISSING", "missing recipe_id or spec", '请求体需形如 {"recipe_id": "hit_react_heavy"} 或 {"spec": {...}}')
        return act_timing_service(
            settings,
            recipe_id=payload.get("recipe_id"),
            slots=payload.get("slots"),
            spec=payload.get("spec"),
        )

    @app.post("/api/v1/render", tags=["render"])
    def api_render(payload: dict = Body(...)):
        exp_res = _maybe_expansion_render(payload)
        if exp_res is not None:
            return _expansion_http_response(exp_res)
        res = render_effect(
            settings,
            recipe_id=payload.get("recipe_id"),
            slots=payload.get("slots"),
            spec=payload.get("spec"),
            spec_hash=payload.get("spec_hash"),
            export_override=payload.get("export"),
            palette_override=payload.get("palette_override"),
            logical_id=payload.get("logical_id"),
            project_id=payload.get("project_id"),
            source_asset_id=payload.get("source_asset_id"),
        )
        res.pop("preview_png_b64", None)
        return res

    @app.post("/api/v1/batch", tags=["render"])
    def api_batch(payload: dict = Body(...)):
        suite = payload.get("suite", payload)
        return mcp_mod._tool_render_batch(settings, {"suite": suite})

    @app.get("/api/v1/jobs/{job_id}", tags=["render"])
    def api_job(job_id: str):
        conn_ = conn()
        try:
            job = get_job(conn_, job_id)
        finally:
            conn_.close()
        if not job:
            raise ApiError(404, "E_JOB_NOT_FOUND", f"job not found: {job_id}", "检查 job_id 或调用 POST /api/v1/batch 创建任务")
        return {"ok": True, "job": job}

    # ---------------------------------------------------------------- 资产与导出
    @app.get("/api/v1/assets", tags=["assets"])
    def api_assets(
        source: str | None = None,
        kind: str | None = None,
        palette: str | None = None,
        pattern: str | None = None,
        modality: str | None = None,
        limit: int = 30,
        offset: int = 0,
    ):
        conn_ = conn()
        try:
            return search_assets(settings, conn_, "", kind=kind, palette=palette, source=source, modality=modality, pattern=pattern, limit=limit, offset=offset)
        finally:
            conn_.close()

    @app.get("/api/v1/assets/{asset_id}", tags=["assets"])
    def api_asset(asset_id: str):
        conn_ = conn()
        try:
            asset = get_asset(conn_, asset_id, settings)
            if not asset:
                raise ApiError(404, "E_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "先用 GET /api/v1/search 或 POST /api/v1/render 获取 asset_id")
            return {"ok": True, "asset": asset}
        finally:
            conn_.close()

    def _asset_row(asset_id: str):
        conn_ = conn()
        try:
            row = conn_.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
        finally:
            conn_.close()
        if not row:
            raise ApiError(404, "E_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "先用 GET /api/v1/search 或 POST /api/v1/render 获取 asset_id")
        return row

    @app.get("/api/v1/assets/{asset_id}/preview", tags=["assets"])
    def api_asset_preview(asset_id: str):
        row = _asset_row(asset_id)
        if row["source"] == "generated":
            d = asset_dir_from_row(settings, row)
            p = d / "preview.png"
            if p.exists():
                return FileResponse(str(p), media_type="image/png")
        abs_path = row["abs_path"]
        if abs_path and Path(abs_path).is_file():
            return FileResponse(abs_path)
        raise ApiError(404, "E_ASSET_NOT_FOUND", "preview not found", "该资产没有预览图；用户素材请确认源文件仍存在")

    @app.get("/api/v1/assets/{asset_id}/spritesheet", tags=["assets"])
    def api_asset_spritesheet(asset_id: str):
        row = _asset_row(asset_id)
        if row["source"] != "generated":
            raise ApiError(400, "E_NOT_GENERATED", "not a generated asset", "仅 source=generated 的资产有 spritesheet；用户素材请访问 /file")
        p = asset_dir_from_row(settings, row) / "spritesheet.png"
        if not p.exists():
            raise ApiError(404, "E_ASSET_NOT_FOUND", "spritesheet missing", "重新渲染该资产或检查导出目录")
        return FileResponse(str(p), media_type="image/png")

    @app.get("/api/v1/assets/{asset_id}/player.json", tags=["assets"])
    def api_asset_player(asset_id: str):
        row = _asset_row(asset_id)
        asset = row_to_asset(row, settings)
        if row["source"] != "generated":
            return {"ok": True, "asset": asset, "player": None, "note": "用户素材无帧表，直接访问 file/preview URL"}
        d = asset_dir_from_row(settings, row)
        metadata = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
        try:
            spec = json.loads((d / "effect.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            spec = None
        return {
            "ok": True,
            "asset": asset,
            "spec": spec,
            "metadata": metadata,
            "frames": metadata.get("frames", []),
            "meta": metadata.get("meta", {}),
            "act": metadata.get("meta", {}).get("pixelloom", {}).get("act"),
            "spritesheet_url": f"{settings.base_url}/api/v1/assets/{asset_id}/spritesheet",
            "preview_url": f"{settings.base_url}/api/v1/assets/{asset_id}/preview",
        }

    @app.get("/api/v1/assets/{asset_id}/file", tags=["assets"])
    def api_asset_file(asset_id: str):
        row = _asset_row(asset_id)
        abs_path = row["abs_path"]
        if not abs_path or not Path(abs_path).is_file():
            raise ApiError(404, "E_ASSET_NOT_FOUND", f"file not found: {asset_id}", "用户素材源文件可能已移动，请重新同步本地素材库")
        return FileResponse(abs_path)

    @app.get("/api/v1/assets/{asset_id}/export", tags=["assets"])
    def api_asset_export(asset_id: str, format: str = "zip", scale: int | None = None, trim: bool | None = None):
        if format not in EXPORT_ACTION_FORMATS:
            raise ApiError(
                400,
                "E_SCHEMA_ENUM",
                f"未知导出格式「{format}」",
                f"可选：{', '.join(EXPORT_ACTION_FORMATS)}",
                extra={"allowed": list(EXPORT_ACTION_FORMATS)},
            )
        try:
            row = _asset_row(asset_id)
        except ApiError:
            row = None
        if row is None:
            from ..expansion.service import export_pilot_asset

            exp_res = export_pilot_asset(asset_id, fmt=format, scale=scale, trim=trim, settings=settings)
            if exp_res is None:
                raise ApiError(404, "E_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "先用 GET /api/v1/search 或 POST /api/v1/render 获取 asset_id")
            if not exp_res.get("ok"):
                err = exp_res.get("error") or {}
                code = err.get("code", "E_EXPORT_FAILED")
                raise ApiError(400, code, err.get("message", "export failed"), err.get("hint", ""), extra={k: v for k, v in err.items() if k not in ("code", "message", "hint")})
            return FileResponse(exp_res["abs_path"], media_type="application/zip", filename=exp_res["filename"])
        if row["source"] != "generated":
            raise ApiError(400, "E_NOT_GENERATED", "only generated assets can be exported", "仅 source=generated 的资产支持导出")
        d = asset_dir_from_row(settings, row)
        try:
            info = build_export_zip(d, fmt=format, scale=scale, trim=trim)
        except ValueError as exc:
            raise ApiError(400, "E_SCHEMA_ENUM", str(exc), f"可选：{', '.join(EXPORT_ACTION_FORMATS)}", extra={"allowed": list(EXPORT_ACTION_FORMATS)}) from exc
        except Exception as exc:  # noqa: BLE001
            raise ApiError(500, "E_EXPORT_FAILED", str(exc), "检查资产文件是否完整（frames/、metadata.json）", retryable=True) from exc
        return FileResponse(info["zip_path"], media_type="application/zip", filename=info["filename"])

    @app.post("/api/v1/assets/{asset_id}/tags", tags=["assets"])
    def api_asset_tags(asset_id: str, payload: dict = Body(...)):
        tags = payload.get("tags")
        if not isinstance(tags, list):
            raise ApiError(400, "E_BODY_INVALID", "tags must be array", '请求体形如 {"tags": ["标签1", "标签2"]}')
        conn_ = conn()
        try:
            row = conn_.execute("SELECT * FROM fx_assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                raise ApiError(404, "E_ASSET_NOT_FOUND", f"asset not found: {asset_id}", "先用 GET /api/v1/search 获取 asset_id")
            conn_.execute("UPDATE fx_assets SET manual_tags=? WHERE id=?", (json.dumps(tags, ensure_ascii=False), asset_id))
            # 手动标签参与检索（2.4 权重）
            weights: dict[str, float] = {}
            from ..catalog.library_bridge import token_weights

            for tag in tags:
                for tok, w in token_weights(str(tag)).items():
                    if weights.get(tok, 0.0) < w * 2.4:
                        weights[tok] = w * 2.4
            for tok, w in weights.items():
                conn_.execute(
                    "INSERT INTO fx_asset_terms(term, asset_id, w) VALUES(?,?,?) "
                    "ON CONFLICT(term, asset_id) DO UPDATE SET w=MAX(w, excluded.w)",
                    (tok, asset_id, round(w, 3)),
                )
            conn_.commit()
            return {"ok": True, "asset_id": asset_id, "manual_tags": tags}
        finally:
            conn_.close()

    # ---------------------------------------------------------------- 检索 / 目录 / 同步
    @app.get("/api/v1/search", tags=["library"])
    def api_search(
        q: str = "",
        kind: str | None = None,
        palette: str | None = None,
        pattern: str | None = None,
        source: str | None = None,
        modality: str | None = None,
        domain: str | None = None,
        logical_id: str | None = None,
        project_id: str | None = None,
        type: str | None = None,
        family: str | None = None,
        effect_family: str | None = None,
        element: str | None = None,
        genre: str | None = None,
        target: str | None = None,
        attach_mode: str | None = None,
        style: str | None = None,
        hero: bool | None = None,
        limit: int = 20,
        offset: int = 0,
        compact: bool = True,
        verbose: bool = False,
    ):
        res = search_assets_service(
            settings,
            query=q,
            kind=kind,
            palette=palette,
            pattern=pattern,
            source=source,
            modality=modality,
            domain=domain,
            logical_id=logical_id,
            project_id=project_id,
            type=type,
            family=family,
            effect_family=effect_family,
            element=element,
            genre=genre,
            target=target,
            attach_mode=attach_mode,
            style=style,
            hero=hero,
            limit=limit,
            offset=offset,
            compact=bool(compact and not verbose),
        )
        return {"ok": True, **res}

    @app.get("/api/v1/library/stats", tags=["library"])
    def api_library_stats():
        conn_ = conn()
        try:
            st = library_stats(conn_, settings)
            return {"ok": True, **st}
        finally:
            conn_.close()

    @app.post("/api/v1/library/sync", tags=["library"])
    def api_library_sync(payload: dict = Body(default={})):
        return sync_library_service(settings, force=bool((payload or {}).get("force", False)))

    # ---------------------------------------------------------------- MCP（Streamable HTTP）
    @app.post("/mcp", include_in_schema=False)
    async def mcp_post(request: Request):
        header_project = request.headers.get("x-pixelloom-project") or None
        raw = await request.body()
        try:
            msg = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            # Streamable HTTP 畸形 JSON：HTTP 400 + JSON-RPC Parse error（不落入 500）
            return JSONResponse(mcp_mod.parse_error_response(), status_code=400)
        if isinstance(msg, list):
            out = []
            for item in msg:
                if not isinstance(item, dict):
                    out.append(mcp_mod.invalid_request_response())
                    continue
                r = mcp_mod.handle_message(settings, item, header_project)
                if r is not None:
                    out.append(r)
            return JSONResponse(out) if out else Response(status_code=202)
        if not isinstance(msg, dict):
            return JSONResponse(mcp_mod.invalid_request_response(), status_code=400)
        method = msg.get("method", "")
        if method == "initialize":
            sid = uuid.uuid4().hex
            _MCP_SESSIONS.add(sid)
            return JSONResponse(mcp_mod.handle_message(settings, msg, header_project), headers={"Mcp-Session-Id": sid})
        if msg.get("id") is None:
            return Response(status_code=202)
        resp = mcp_mod.handle_message(settings, msg, header_project)
        return JSONResponse(resp)

    @app.get("/mcp", include_in_schema=False)
    def mcp_get():
        raise ApiError(405, "E_METHOD_NOT_ALLOWED", "this MCP server does not offer a server-initiated stream", "请使用 POST /mcp 发送 JSON-RPC 请求")

    @app.delete("/mcp", include_in_schema=False)
    def mcp_delete(request: Request):
        sid = request.headers.get("mcp-session-id", "")
        _MCP_SESSIONS.discard(sid)
        return Response(status_code=200)

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return JSONResponse(_error_body(exc.code, exc.message, exc.hint, exc.retryable, exc.extra), status_code=exc.status_code)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        code_map = {
            400: "E_BAD_REQUEST",
            401: "E_UNAUTHORIZED",
            403: "E_FORBIDDEN",
            404: "E_NOT_FOUND",
            405: "E_METHOD_NOT_ALLOWED",
            409: "E_CONFLICT",
            413: "PAYLOAD_TOO_LARGE",
            422: "E_BODY_INVALID",
            429: "QUOTA_EXCEEDED",
        }
        if exc.status_code == 404:
            hint = "检查路径前缀 /api/v1/；可用接口见 GET /api/v1/discovery"
        elif exc.status_code == 405:
            hint = "检查 HTTP 方法；可用接口见 GET /api/v1/discovery"
        else:
            hint = "检查请求方法与参数；可用接口见 GET /api/v1/discovery"
        headers = dict(getattr(exc, "headers", None) or {})
        if exc.status_code == 429 and "Retry-After" not in headers:
            headers["Retry-After"] = "3600"
        return JSONResponse(
            _error_body(code_map.get(exc.status_code, "E_HTTP_ERROR"), detail, hint),
            status_code=exc.status_code,
            headers=headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        details = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(x) for x in err.get("loc", []))
            details.append({"loc": loc, "type": err.get("type", ""), "msg": str(err.get("msg", ""))})
        first = details[0] if details else {"loc": "body", "type": "invalid", "msg": "invalid request"}
        message = f"请求体/参数校验失败：{first['loc']} {first['msg']}"
        # REST 畸形 JSON 固定 400 E_BODY_INVALID；其余字段校验仍 422
        invalid_json = any(d.get("type") == "json_invalid" for d in details)
        return JSONResponse(
            _error_body(
                "E_BODY_INVALID",
                message,
                "请提交合法 JSON 对象并检查字段类型/必填项；字段说明见 /openapi.json 或 /api/v1/discovery",
                retryable=False,
                extra={"details": details},
            ),
            status_code=400 if invalid_json else 422,
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        return JSONResponse(
            _error_body("INTERNAL_ERROR", str(exc), "查看服务日志或检查参数后重试", retryable=True),
            status_code=500,
        )

    return app


app = create_app()


def serve(host: str | None = None, port: int | None = None) -> None:
    import uvicorn

    settings = app.state.settings
    uvicorn.run(app, host=host or settings.host, port=port or settings.port, log_level="info")
