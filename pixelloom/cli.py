"""PixelLoom 命令行入口。

    pixelloom serve                启动独立 HTTP 服务（预览页 + REST + /mcp，默认 127.0.0.1:3000）
    pixelloom mcp                  启动 MCP Server（stdio）
    pixelloom demo                 最小可运行演示（生成示例特效并导出到 output 目录）
    pixelloom palettes             列出色彩单元
    pixelloom recipes              列出配方
    pixelloom atoms                列出原子类型
    pixelloom compose ...          组合特效（Recipe/Spec → 规范化 spec + 预览）
    pixelloom validate FILE        校验 EffectSpec JSON
    pixelloom check [ID...]        质量门禁（确定性/边缘/接缝/性能/色数/act）
    pixelloom act --recipe ID      查看动作时序（windup/recovery/hits/freeze/shake/push）
    pixelloom render ...           渲染并导出
    pixelloom batch --suite FILE   批量生成（Suite）
    pixelloom export ASSET_ID      导出资产 zip
    pixelloom search QUERY         统一目录检索
    pixelloom sync                 只读同步本地素材库的用户素材
    pixelloom stats                统一目录统计
    pixelloom register-library     把 out 注册进本地素材库「识别文件夹」
    pixelloom schemas              导出 JSON Schema 文件
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser
from pathlib import Path

def _missing_runtime_dependency(exc: ModuleNotFoundError) -> None:
    """缺少 Python 依赖时输出可读中文提示，而不是裸 traceback。"""
    name = str(getattr(exc, "name", "") or exc)
    root = name.split(".")[0]
    pkg = {
        "PIL": "pillow",
        "numpy": "numpy",
        "fastapi": "fastapi",
        "uvicorn": "uvicorn",
        "soundfile": "soundfile",
        "multipart": "python-multipart",
        "jwt": "PyJWT",
        "keyring": "keyring",
        "tomli": "tomli",
    }.get(root, root)
    print(f"[PixelLoom] 缺少运行依赖：{name}（pip 包：{pkg}）", file=sys.stderr)
    print(
        "请先安装依赖后再启动：\n"
        "  python3 -m pip install -r requirements.txt\n"
        "或运行跨平台安装器（会创建 .venv 并安装依赖）：\n"
        "  python3 install.py\n"
        f"注意使用与当前一致的 Python 解释器/虚拟环境（当前：{sys.executable}）",
        file=sys.stderr,
    )


try:
    from . import __version__
    from .act import format_act_line
    from .catalog import db, get_asset, library_bridge, library_stats
    from .config import load as load_settings
    from .jobs import get_job, start_batch_job
    from .palettes import get_palette, list_palettes, load_palettes_for
    from .patterns import get_pattern, list_patterns
    from .recipes import get_recipe, list_recipes, load_recipes
    from .service import core
    from .spec.schema import write_schemas
except ModuleNotFoundError as _exc:  # 干净 HOME / 未安装依赖时给出可读错误
    _missing_runtime_dependency(_exc)
    raise SystemExit(2) from None


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _slots_from_args(args) -> dict:
    slots: dict = {}
    if getattr(args, "palette", None):
        slots["palette"] = args.palette
    if getattr(args, "power", None) is not None:
        slots["power"] = args.power
    if getattr(args, "size", None) is not None:
        slots["size"] = args.size
    if getattr(args, "seed", None) is not None:
        slots["seed"] = args.seed
    if getattr(args, "direction", None) is not None:
        slots["direction_deg"] = args.direction
    for item in getattr(args, "slot", None) or []:
        if "=" not in item:
            print(f"✘ --slot 需要 key=value 格式：{item}", file=sys.stderr)
            continue
        k, v = item.split("=", 1)
        try:
            slots[k] = json.loads(v)
        except json.JSONDecodeError:
            slots[k] = v
    return slots


def cmd_serve(args) -> int:
    settings = load_settings(args.home)
    if args.port:
        settings.port = args.port
    if getattr(args, "toolset", None):
        settings.toolset = args.toolset
    from .service import app as app_mod

    app_mod.settings = settings
    app_obj = app_mod.create_app(settings)
    if args.open:
        webbrowser.open(f"http://127.0.0.1:{settings.port}")
    print(f"PixelLoom 服务已启动: {settings.base_url}")
    print(f"预览页: {settings.base_url}/    API 文档: {settings.base_url}/docs    MCP: {settings.base_url}/mcp")
    import uvicorn

    uvicorn.run(app_obj, host=args.host or settings.host, port=settings.port, log_level="info")
    return 0


def cmd_mcp(args) -> int:
    from .mcp import run_stdio

    settings = load_settings(args.home)
    if getattr(args, "toolset", None):
        settings.toolset = args.toolset
    if getattr(args, "project", None):
        proj = Path(args.project).expanduser().resolve()
        settings.project_root = str(proj)
        cfgp = proj / ".pixelloom" / "project.json"
        if cfgp.is_file():
            try:
                settings.current_project_id = json.loads(cfgp.read_text(encoding="utf-8")).get("project_id", "")
            except (OSError, json.JSONDecodeError):
                pass
    run_stdio(settings)
    return 0


def cmd_demo(args) -> int:
    from .demo import run_demo

    print("PixelLoom 演示开始 …")
    summary = run_demo(args.out, skip_library=args.skip_library)
    print("\n演示完成：")
    print(f"  产物目录: {summary['out']}")
    print(f"  汇总文件: {summary['summary_path']}")
    print(f"  统计: {summary['stats']}")
    return 0


def cmd_project_demo(args) -> int:
    from .project_demo import run_project_demo

    summary = run_project_demo(args.out)
    _print_json({k: v for k, v in summary.items() if k != "assets"})
    print(f"样例工程包: {summary['zip_path']}", file=sys.stderr)
    return 0


def _load_json_arg(val: str | None) -> dict | None:
    if not val:
        return None
    p = Path(val).expanduser()
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(val)


def _load_style_arg(val: str | None):
    """project init --style：同时接受预设 id（如 dark_fantasy_16）、JSON 文件路径与 JSON 字符串。"""
    if val is None:
        return None
    raw = str(val).strip()
    if not raw:
        return None
    if raw[0] in "{[":
        return json.loads(raw)
    p = Path(raw).expanduser()
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return raw


def _bind_project_args(settings, args, *, auto_cwd: bool = False) -> None:
    if getattr(args, "project_id", None):
        settings.current_project_id = args.project_id
    if getattr(args, "project_root", None):
        settings.project_root = str(Path(args.project_root).expanduser().resolve())
    if auto_cwd and not getattr(args, "project_root", None) and not settings.project_root:
        cfgp = Path.cwd() / ".pixelloom" / "project.json"
        if cfgp.is_file():
            try:
                cfg = json.loads(cfgp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cfg = {}
            cwd_pid = cfg.get("project_id", "")
            if not getattr(args, "project_id", None) or cwd_pid == args.project_id:
                settings.project_root = str(Path.cwd().resolve())
                if cwd_pid:
                    settings.current_project_id = cwd_pid
                if getattr(args, "project_id", None):
                    settings.current_project_id = args.project_id


def cmd_project(args) -> int:
    from . import project as project_mod

    settings = load_settings(args.home)
    if getattr(args, "project_id", None):
        settings.current_project_id = args.project_id
    if getattr(args, "project_root", None):
        settings.project_root = str(Path(args.project_root).expanduser().resolve())
    if args.action == "init":
        try:
            style_arg = _load_style_arg(args.style)
        except (OSError, json.JSONDecodeError) as exc:
            _print_json({"ok": False, "error": {"code": "E_STYLE_PARSE", "message": f"风格参数解析失败：{exc}", "hint": "传预设 id（如 dark_fantasy_16）或 JSON 文件/字符串", "retryable": False}})
            return 1
        res = project_mod.init_project(
            settings, project_root=args.project_root or settings.project_root or None, name=args.name,
            engine=args.engine, style=style_arg, user_asset_dirs=args.user_asset_dir,
            overwrite=args.overwrite,
        )
    elif args.action == "get":
        res = project_mod.get_project(settings, project_id=args.project_id, include=["status", "counts", "style", "drift"])
    elif args.action == "export":
        res = project_mod.export_project(
            settings, project_id=args.project_id, mode=args.mode, dry_run=not args.apply,
            prune=args.prune, include_stale=args.include_stale, overwrite=args.overwrite_mode,
        )
    else:
        res = {"ok": False, "error": {"code": "E_UNKNOWN", "message": "未知 action", "hint": "init / get / export"}}
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_style(args) -> int:
    from . import project as project_mod
    from .style import style_presets_payload

    settings = load_settings(args.home)
    _bind_project_args(settings, args, auto_cwd=True)
    if args.action == "presets":
        _print_json({"ok": True, "presets": style_presets_payload()})
        return 0
    if args.action == "update":
        try:
            patch = _load_json_arg(args.patch) or {}
        except (OSError, json.JSONDecodeError) as exc:
            _print_json({"ok": False, "error": {"code": "E_STYLE_PARSE", "message": f"patch 解析失败：{exc}", "hint": "传 JSON 文件或字符串", "retryable": False}})
            return 1
        res = project_mod.update_style(settings, patch=patch, project_id=args.project_id)
    elif args.action == "check":
        res = project_mod.check_style(
            settings, scope=args.scope, asset_id=args.asset_id, logical_id=args.logical_id,
            project_id=args.project_id, strict=args.strict, limit=args.limit,
        )
    else:
        res = {"ok": False, "error": {"code": "E_UNKNOWN", "message": "未知 action", "hint": "presets / update / check"}}
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_compose_art(args) -> int:
    from .service.art import compose_art_service

    settings = load_settings(args.home)
    _bind_project_args(settings, args, auto_cwd=True)
    res = compose_art_service(
        settings, recipe_id=args.recipe, slots=_slots_from_args(args) or None, spec=_load_json_arg(args.spec),
        palette=args.palette, size=int(args.size) if args.size else None, project_id=args.project_id,
        preview=args.preview, allow_outside_style=args.allow_outside_style,
    )
    preview = res.pop("preview", None)
    if preview and preview.get("png_b64") and args.preview_out:
        import base64

        Path(args.preview_out).write_bytes(base64.b64decode(preview["png_b64"]))
        res["preview"] = {"width": preview["width"], "height": preview["height"], "path": args.preview_out}
    elif preview:
        res["preview"] = {k: v for k, v in preview.items() if k != "png_b64"}
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_render_art(args) -> int:
    from .service.art import render_art_service

    settings = load_settings(args.home)
    _bind_project_args(settings, args, auto_cwd=True)
    res = render_art_service(
        settings, recipe_id=args.recipe, slots=_slots_from_args(args) or None, spec=_load_json_arg(args.spec),
        spec_hash=args.spec_hash, project_id=args.project_id, logical_id=args.logical_id,
        palette=args.palette, seed=args.seed, preview_mode="none",
    )
    res.pop("preview_png_b64", None)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_reskin(args) -> int:
    from . import project as project_mod

    settings = load_settings(args.home)
    _bind_project_args(settings, args, auto_cwd=True)
    source = _load_json_arg(args.source) if args.source else None
    if source is None and args.path:
        source = {"path": args.path}
    if source is None and args.asset_id:
        source = {"asset_id": args.asset_id}
    res = project_mod.reskin_asset(
        settings, source=source, palette=args.palette, action=args.action, logical_id=args.logical_id,
        project_id=args.project_id, allow_outside_style=args.allow_outside_style,
        mapping=_load_json_arg(args.mapping),
    )
    if res.get("preview_png_b64") and args.preview_out:
        import base64

        Path(args.preview_out).write_bytes(base64.b64decode(res.pop("preview_png_b64")))
    res.pop("preview_png_b64", None)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_palettes(args) -> int:
    settings = load_settings(args.home)
    from .palettes import user_palette_dir

    items = list_palettes(intent=args.intent, tag=args.tag, element=args.element, extra_dirs=[user_palette_dir(settings)], detail=args.detail)
    if args.json:
        _print_json(items)
        return 0
    for p in items:
        elem = f" [{p.get('element')}]" if p.get("element") else ""
        print(f"{p['id']:16s} {p['name']:8s} v{p['version']}{elem}  {', '.join(p['intent'])}")
        print(f"    {p['usage']}")
    return 0


def cmd_recipes(args) -> int:
    items = list_recipes(kind=args.kind, query=args.query, tag=args.tag, detail=args.detail, domain=getattr(args, "domain", None))
    if getattr(args, "pattern", None):
        items = [r for r in items if r.get("pattern") == args.pattern]
    offset = max(0, int(getattr(args, "offset", 0) or 0))
    if offset:
        items = items[offset:]
    if getattr(args, "limit", None) is not None and args.limit >= 0:
        items = items[: args.limit]
    if args.json:
        _print_json(items)
        return 0
    for r in items:
        pat = f" <{r.get('pattern')}>" if r.get("pattern") else ""
        print(f"{r['id']:22s} [{r['kind']:10s}]{pat} {r['name']}  v{r.get('recipe_version', 1)}")
        print(f"    {r.get('description', '')}")
        slots = ", ".join(f"{k}={v.get('default')}" for k, v in (r.get("slots") or {}).items())
        print(f"    槽位: {slots}")
    return 0


def cmd_patterns(args) -> int:
    items = list_patterns()
    if args.json:
        _print_json(items)
        return 0
    for p in items:
        print(f"{p['id']:16s} {p['code']} {p['name']}  [{p['priority']} / {p['generation']}]")
        print(f"    {p['description']}")
        print(f"    配方: {', '.join(p['recipes'])}  色板: {', '.join(p['palettes'])}")
    return 0


def cmd_elements(args) -> int:
    settings = load_settings(args.home)
    from .patterns.element import list_element_themes

    themes = list_element_themes(load_palettes_for(settings))
    if args.json:
        _print_json(themes)
        return 0
    for t in themes:
        chk = t.get("palette_checks", {})
        print(f"{t['element']:8s} {t['label']:4s} palette={t['palette']:14s} sfx={t['sfx_variant']:14s} ok={chk.get('ok')} contrast={chk.get('core_dark_contrast')}")
        print(f"    {t['style_note']}")
    return 0


def cmd_element_variants(args) -> int:
    settings = load_settings(args.home)
    elements = args.elements.split(",") if args.elements else None
    res = core.element_variants_service(
        settings,
        recipe_id=args.recipe,
        slots=_slots_from_args(args) or None,
        elements=elements,
        render=args.render,
        export_override={"scale": args.scale} if args.scale else None,
    )
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_swap_inspect(args) -> int:
    settings = load_settings(args.home)
    res = core.inspect_swap_service(settings, asset_id=args.asset_id, path=args.path)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_swap_palette(args) -> int:
    settings = load_settings(args.home)
    palette = json.loads(Path(args.palette_file).read_text(encoding="utf-8")) if args.palette_file else None
    res = core.register_user_palette_service(
        settings,
        palette=palette,
        asset_id=args.asset_id,
        palette_id=args.palette_id,
        name=args.name,
        force=args.force,
    )
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_swap_palettes(args) -> int:
    settings = load_settings(args.home)
    res = core.list_user_palettes_service(settings)
    _print_json(res)
    return 0


def cmd_swap_apply(args) -> int:
    settings = load_settings(args.home)
    res = core.swap_user_asset_service(
        settings,
        user_asset=args.user_asset or args.asset_id,
        recipe_id=args.recipe,
        slots=_slots_from_args(args) or None,
        preview=not args.no_preview,
    )
    if args.render and res.get("ok") and res.get("spec"):
        rendered = core.render_effect(settings, spec=res["spec"])
        rendered.pop("preview_png_b64", None)
        rendered.pop("spec", None)
        res["rendered"] = rendered
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_atoms(args) -> int:
    res = core.atoms_payload(args.type, detail=args.detail, domain=getattr(args, "domain", None))
    _print_json(res)
    return 0 if res.get("ok", True) is not False else 1


def cmd_compose(args) -> int:
    settings = load_settings(args.home)
    spec = None
    if args.spec:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8")) if args.spec else None
    from .compose import compose_effect

    res = compose_effect(
        settings,
        recipe_id=args.recipe,
        slots=_slots_from_args(args) if args.recipe else None,
        spec=spec,
        brief=args.brief,
        preview=not args.no_preview,
    )
    preview = res.pop("preview", None)
    if preview and not args.json:
        import base64

        out_png = Path(args.preview_out or "preview_strip.png")
        out_png.write_bytes(base64.b64decode(preview["png_b64"]))
        res["preview"] = {"width": preview["width"], "height": preview["height"], "path": str(out_png)}
    elif preview:
        res["preview"] = {k: v for k, v in preview.items() if k != "png_b64"}
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_validate(args) -> int:
    settings = load_settings(args.home)
    spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
    res = core.validate_service(settings, spec, lint=not args.no_lint)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_check(args) -> int:
    settings = load_settings(args.home)
    results: list[dict] = []
    skipped: list[dict] = []
    if args.spec:
        spec_path = Path(args.spec)
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"✘ 读取 spec 失败：{exc}", file=sys.stderr)
            return 1
        res = core.check_effect_service(settings, spec=spec)
        res.setdefault("id", spec_path.stem)
        results.append(res)
    else:
        ids = list(args.ids or sorted(rid for rid, r in load_recipes().items() if r.get("domain") != "art"))
        for rid in ids:
            rec = get_recipe(rid)
            if rec is None:
                diag = {"path": "/recipe_id", "code": "E_RECIPE_UNKNOWN", "message": f"配方「{rid}」不存在", "hint": "用 pixelloom recipes 查看可用 id"}
                results.append({"ok": False, "id": rid, "errors": [diag], "warnings": [], "checks": [], "stats": None})
                continue
            if "user_asset" in (rec.get("slots") or {}):
                skipped.append({"id": rid, "reason": "需要 user_asset 槽位（本地素材库用户素材），单测/演示中单独验证"})
                continue
            res = core.check_effect_service(settings, recipe_id=rid)
            res["id"] = rid
            results.append(res)

    failed = [r for r in results if not r.get("ok")]
    warned = [r for r in results if r.get("ok") and r.get("warnings")]
    passed = [r for r in results if r.get("ok") and not r.get("warnings")]
    payload = {
        "ok": not failed,
        "total": len(results),
        "passed": len(passed),
        "warned": len(warned),
        "failed": len(failed),
        "skipped": skipped,
        "results": results,
    }
    if args.json:
        _print_json(payload)
    else:
        for r in results:
            rid = r.get("id", r.get("effect", {}).get("name", "?"))
            st = r.get("stats") or {}
            warns = [w.get("code") for w in r.get("warnings", [])]
            if not r.get("ok"):
                status = "FAIL"
                detail = "; ".join(f"{e.get('code')}({e.get('path')})" for e in r.get("errors", [])[:3])
            elif warns:
                status = "warn"
                detail = ",".join(warns)
            else:
                status = "ok  "
                detail = ""
            info = f"{st.get('frames', 0):>2}f {st.get('ms_per_frame', 0):>5.1f}ms/f ≤{st.get('max_frame_colors', 0)}c edge={st.get('edge_pixels_max', 0)}" if st else ""
            line = f"{status} {rid:22s} {info}"
            if detail:
                line += f"  {detail}"
            print(line.rstrip())
        for s in skipped:
            print(f"skip {s['id']:22s} {s['reason']}")
        print(f"汇总：{len(results)} 项检查，{len(passed)} 通过，{len(warned)} 有警告，{len(failed)} 失败，{len(skipped)} 跳过")
    return 0 if not failed else 1


def cmd_act(args) -> int:
    settings = load_settings(args.home)
    if args.spec:
        spec_path = Path(args.spec)
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"✘ 读取 spec 失败：{exc}", file=sys.stderr)
            return 1
        res = core.act_timing_service(settings, spec=spec)
        res.setdefault("id", spec_path.stem)
        results = [res]
        multi = False
    else:
        recipe_ids = list(args.ids or [])
        if not recipe_ids and args.recipe:
            recipe_ids = [args.recipe]
        if not recipe_ids:
            print("✘ 需要配方 ID（位置参数或 --recipe ID）或 --spec FILE", file=sys.stderr)
            return 1
        slots = _slots_from_args(args) or None
        results = []
        for rid in recipe_ids:
            r = core.act_timing_service(settings, recipe_id=rid, slots=slots)
            r["id"] = rid
            results.append(r)
        multi = len(results) > 1
        res = results[0]

    if multi:
        failed = [r for r in results if not r.get("ok")]
        payload = {"ok": not failed, "total": len(results), "failed": len(failed), "results": results}
        if args.json:
            _print_json(payload)
        else:
            for r in results:
                rid = r.get("id") or "?"
                if r.get("ok"):
                    print(f"{rid}: {format_act_line(r['act'])}")
                else:
                    for d in r.get("diagnostics", r.get("errors", [])):
                        print(f"✘ {rid}: {d.get('code')}: {d.get('message')} — {d.get('hint', '')}", file=sys.stderr)
        return 0 if payload["ok"] else 1

    if args.json:
        _print_json(res)
    elif res.get("ok"):
        print(f"{res.get('id') or args.recipe or args.spec}: {format_act_line(res['act'])}")
    else:
        for d in res.get("diagnostics", res.get("errors", [])):
            print(f"✘ {d.get('code')}: {d.get('message')} — {d.get('hint', '')}", file=sys.stderr)
    return 0 if res.get("ok") else 1


def cmd_render(args) -> int:
    settings = load_settings(args.home)
    if args.out:
        settings.out_dir = Path(args.out).expanduser().resolve()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8")) if args.spec else None
    export_override = {}
    if args.scale:
        export_override["scale"] = args.scale
    if args.trim:
        export_override["trim"] = True
    res = core.render_effect(
        settings,
        recipe_id=args.recipe,
        slots=_slots_from_args(args) if args.recipe else None,
        spec=spec,
        spec_hash=args.spec_hash,
        export_override=export_override or None,
        palette_override=args.palette if spec or args.spec_hash else None,
        logical_id=getattr(args, "logical_id", None),
        project_id=getattr(args, "project_id", None),
    )
    res.pop("preview_png_b64", None)
    if not args.keep_spec:
        res.pop("spec", None)
    _print_json(res)
    if res.get("ok") and args.zip:
        exp = core.export_asset(settings, res["asset_id"], fmt="zip")
        print(json.dumps({"export": exp}, ensure_ascii=False, indent=2))
        return 0 if exp.get("ok") else 1
    return 0 if res.get("ok") else 1


def cmd_batch(args) -> int:
    settings = load_settings(args.home)
    if args.out:
        settings.out_dir = Path(args.out).expanduser().resolve()
    suite = json.loads(Path(args.suite).read_text(encoding="utf-8"))
    started = start_batch_job(settings, suite)
    print(f"已提交批量任务 {started['job_id']}（{started['total']} 个变体）")
    if not args.wait:
        _print_json({k: v for k, v in started.items()})
        return 0
    conn = db.connect(settings.db_path)
    try:
        deadline = time.time() + args.timeout
        while time.time() < deadline:
            job = get_job(conn, started["job_id"])
            if job and job["status"] in ("done", "failed"):
                _print_json(job)
                return 0 if job["status"] == "done" else 1
            time.sleep(0.15)
    finally:
        conn.close()
    print("等待超时，请稍后用 pixelloom jobs 查询")
    return 1


def cmd_job(args) -> int:
    settings = load_settings(args.home)
    conn = db.connect(settings.db_path)
    try:
        job = get_job(conn, args.job_id)
    finally:
        conn.close()
    if not job:
        print(f"✘ 任务不存在：{args.job_id}", file=sys.stderr)
        return 1
    _print_json(job)
    return 0


def cmd_export(args) -> int:
    settings = load_settings(args.home)
    res = core.export_asset(settings, args.asset_id, fmt=args.format, scale=args.scale, trim=args.trim)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_search(args) -> int:
    settings = load_settings(args.home)
    res = core.search_assets_service(
        settings,
        query=" ".join(args.query) if args.query else "",
        kind=args.kind,
        palette=args.palette,
        pattern=args.pattern,
        source=args.source,
        modality=args.modality,
        limit=args.limit,
    )
    _print_json(res)
    return 0


def cmd_sync(args) -> int:
    settings = load_settings(args.home)
    res = core.sync_library_service(settings, force=args.force)
    _print_json(res)
    return 0 if res.get("ok") else 1


def cmd_stats(args) -> int:
    settings = load_settings(args.home)
    conn = db.connect(settings.db_path)
    try:
        _print_json({"ok": True, **library_stats(conn, settings)})
    finally:
        conn.close()
    return 0


def cmd_register_library(args) -> int:
    settings = load_settings(args.home)
    path = Path(args.path).expanduser().resolve() if args.path else settings.out_dir
    try:
        res = library_bridge.register_with_library(settings, path, args.label)
    except Exception as exc:  # noqa: BLE001
        print(f"✘ {exc}", file=sys.stderr)
        return 1
    _print_json(res)
    return 0


def cmd_schemas(args) -> int:
    out = Path(args.out).expanduser().resolve()
    written = write_schemas(out)
    print("\n".join(str(p) for p in written))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixelloom", description="PixelLoom 像素特效生成器")
    parser.add_argument("--version", action="version", version=f"PixelLoom {__version__}")
    parser.add_argument("--home", default=None, help="PixelLoom 数据目录（默认自动探测）")
    sub = parser.add_subparsers(dest="cmd")

    def add_slot_args(sp):
        sp.add_argument("--palette", default=None)
        sp.add_argument("--power", type=float, default=None)
        sp.add_argument("--size", type=float, default=None)
        sp.add_argument("--seed", type=int, default=None)
        sp.add_argument("--direction", type=float, default=None)
        sp.add_argument("--slot", action="append", default=[], metavar="KEY=VALUE")

    p = sub.add_parser("serve", help="启动独立 HTTP 服务（预览页 + REST + /mcp）")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--open", action="store_true")
    p.add_argument("--toolset", default=None, choices=["core", "full", "expansion", "all"], help="HTTP MCP 工具面档位（默认 core）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("mcp", help="启动 MCP Server（stdio）")
    p.add_argument("--project", default=None, help="绑定项目根（或环境变量 PIXELLOOM_PROJECT_ROOT）")
    p.add_argument("--toolset", default=None, choices=["core", "full", "expansion", "all"], help="工具面档位（默认 core）")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("demo", help="最小可运行演示（生成示例特效并导出到 output 目录）")
    p.add_argument("--out", default="output")
    p.add_argument("--skip-library", action="store_true")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("project-demo", help="《余烬守望》美术+特效样例工程（可选项目上下文示例）")
    p.add_argument("--out", default="output/project-demo")
    p.set_defaults(func=cmd_project_demo)

    p = sub.add_parser("project", help="项目上下文：init / get / export")
    p.add_argument("action", choices=["init", "get", "export"])
    p.add_argument("--project-root", default=None)
    p.add_argument("--project-id", default=None)
    p.add_argument("--name", default=None)
    p.add_argument("--engine", default="godot4")
    p.add_argument("--style", default=None, help="预设 id 或 JSON 文件/字符串 patch")
    p.add_argument("--user-asset-dir", action="append", default=None)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--apply", action="store_true", help="export 时真正落盘（默认 dry-run）")
    p.add_argument("--mode", default="incremental", choices=["incremental", "full"])
    p.add_argument("--prune", action="store_true")
    p.add_argument("--include-stale", action="store_true")
    p.add_argument("--overwrite-mode", dest="overwrite_mode", default="safe", choices=["safe", "force", "fail"])
    p.set_defaults(func=cmd_project)

    p = sub.add_parser("style", help="StyleProfile：presets / update / check")
    p.add_argument("action", choices=["presets", "update", "check"])
    p.add_argument("--project-id", default=None)
    p.add_argument("--patch", default=None, help="patch JSON 文件或字符串")
    p.add_argument("--scope", default="asset", choices=["asset", "project", "user_assets"])
    p.add_argument("--asset-id", default=None)
    p.add_argument("--logical-id", default=None)
    p.add_argument("--strict", action="store_true")
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=cmd_style)

    p = sub.add_parser("compose-art", help="组合美术配方/ArtSpec")
    p.add_argument("--recipe", default=None)
    p.add_argument("--spec", default=None)
    p.add_argument("--project-id", default=None)
    p.add_argument("--preview", default="strip", choices=["none", "strip", "sheet"])
    p.add_argument("--preview-out", default=None)
    p.add_argument("--allow-outside-style", action="store_true")
    add_slot_args(p)
    p.set_defaults(func=cmd_compose_art)

    p = sub.add_parser("render-art", help="渲染美术资产入库")
    p.add_argument("--recipe", default=None)
    p.add_argument("--spec", default=None)
    p.add_argument("--spec-hash", default=None)
    p.add_argument("--project-id", default=None)
    p.add_argument("--logical-id", default=None)
    add_slot_args(p)
    p.set_defaults(func=cmd_render_art)

    p = sub.add_parser("reskin", help="用户素材换皮：预览/保存")
    p.add_argument("--path", default=None)
    p.add_argument("--asset-id", default=None)
    p.add_argument("--source", default=None, help="source JSON")
    p.add_argument("--palette", required=True)
    p.add_argument("--action", default="preview", choices=["preview", "save"])
    p.add_argument("--logical-id", default=None)
    p.add_argument("--project-id", default=None)
    p.add_argument("--project-root", default=None, help="工程根目录（也可在当前工程目录内直接运行）")
    p.add_argument("--mapping", default=None)
    p.add_argument("--preview-out", default=None)
    p.add_argument("--allow-outside-style", action="store_true")
    p.set_defaults(func=cmd_reskin)

    p = sub.add_parser("palettes", help="列出色彩单元")
    p.add_argument("--intent", default=None)
    p.add_argument("--tag", default=None)
    p.add_argument("--element", default=None)
    p.add_argument("--detail", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_palettes)

    p = sub.add_parser("recipes", help="列出配方")
    p.add_argument("--kind", default=None)
    p.add_argument("--pattern", default=None)
    p.add_argument("--query", default=None)
    p.add_argument("--tag", default=None)
    p.add_argument("--domain", default=None, choices=["vfx", "art"])
    p.add_argument("--limit", type=int, default=None, help="最多返回条数（配合 --offset 分页）")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--detail", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_recipes)

    p = sub.add_parser("patterns", help="列出 P0 资产模式目录")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_patterns)

    p = sub.add_parser("elements", help="列出 8 元素主题与色板校验")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_elements)

    p = sub.add_parser("element-variants", help="C-22 同一配方派生 8 元素变体")
    p.add_argument("--recipe", required=True)
    p.add_argument("--elements", default=None, help="逗号分隔，如 fire,ice,wind")
    p.add_argument("--render", action="store_true")
    p.add_argument("--scale", type=int, default=None)
    add_slot_args(p)
    p.set_defaults(func=cmd_element_variants)

    p = sub.add_parser("swap-inspect", help="C-26 用户素材适配检查")
    p.add_argument("--asset-id", default=None)
    p.add_argument("--path", default=None)
    p.set_defaults(func=cmd_swap_inspect)

    p = sub.add_parser("swap-palette", help="C-26 注册用户色板（自动取色或文件）")
    p.add_argument("--asset-id", default=None)
    p.add_argument("--palette-file", default=None, metavar="FILE")
    p.add_argument("--palette-id", default=None)
    p.add_argument("--name", default=None)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_swap_palette)

    p = sub.add_parser("swap-palettes", help="列出用户色板")
    p.set_defaults(func=cmd_swap_palettes)

    p = sub.add_parser("swap-apply", help="C-26 用户素材换皮合成")
    p.add_argument("--asset-id", default=None)
    p.add_argument("--user-asset", default=None)
    p.add_argument("--recipe", default="local_swap_hit")
    p.add_argument("--no-preview", action="store_true")
    p.add_argument("--render", action="store_true")
    add_slot_args(p)
    p.set_defaults(func=cmd_swap_apply)

    p = sub.add_parser("atoms", help="列出原子类型与参数")
    p.add_argument("--type", default=None)
    p.add_argument("--domain", default=None, choices=["vfx", "art", "all"])
    p.add_argument("--detail", default="brief", choices=["brief", "full"])
    p.set_defaults(func=cmd_atoms)

    p = sub.add_parser("compose", help="组合 Recipe/Spec → 规范化 spec + 预览")
    p.add_argument("--recipe", default=None)
    p.add_argument("--spec", default=None, help="EffectSpec JSON 文件（可与 --recipe 同用作 patch）")
    p.add_argument("--brief", default=None)
    p.add_argument("--no-preview", action="store_true")
    p.add_argument("--preview-out", default="preview_strip.png")
    p.add_argument("--json", action="store_true")
    add_slot_args(p)
    p.set_defaults(func=cmd_compose)

    p = sub.add_parser("validate", help="校验 EffectSpec JSON 文件")
    p.add_argument("file")
    p.add_argument("--no-lint", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("check", help="质量门禁：校验/确定性/边缘溢出/循环接缝/性能/色数/act")
    p.add_argument("ids", nargs="*", help="配方 id（缺省检查全部内置配方）")
    p.add_argument("--spec", default=None, metavar="FILE", help="检查单个 EffectSpec JSON 文件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("act", help="查看动作时序（windup/recovery/hits/freeze/shake/push）")
    p.add_argument("ids", nargs="*", metavar="recipe_id", help="配方 id（与 check 一致；也可用 --recipe）")
    p.add_argument("--recipe", default=None)
    p.add_argument("--spec", default=None, metavar="FILE")
    p.add_argument("--json", action="store_true")
    add_slot_args(p)
    p.set_defaults(func=cmd_act)

    p = sub.add_parser("render", help="渲染并导出为 PNG 序列 + spritesheet + metadata")
    p.add_argument("--recipe", default=None)
    p.add_argument("--spec", default=None)
    p.add_argument("--spec-hash", default=None)
    p.add_argument("--scale", type=int, default=None)
    p.add_argument("--trim", action="store_true", default=False)
    p.add_argument("--out", default=None, help="输出根目录（覆盖配置 storage.out）")
    p.add_argument("--zip", action="store_true", help="渲染后同时打包 zip")
    p.add_argument("--keep-spec", action="store_true", help="输出里保留完整 spec")
    p.add_argument("--logical-id", default=None)
    p.add_argument("--project-id", default=None)
    add_slot_args(p)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("batch", help="批量生成 Suite")
    p.add_argument("--suite", required=True)
    p.add_argument("--wait", action="store_true")
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_batch)

    p = sub.add_parser("job", help="查询批量任务")
    p.add_argument("job_id")
    p.set_defaults(func=cmd_job)

    p = sub.add_parser("export", help="导出资产 zip")
    p.add_argument("asset_id")
    p.add_argument("--format", default="zip", choices=["zip", "spritesheet", "png_sequence", "godot"])
    p.add_argument("--scale", type=int, default=None)
    p.add_argument("--trim", action="store_const", const=True, default=None)
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("search", help="统一目录检索")
    p.add_argument("query", nargs="*")
    p.add_argument("--kind", default=None)
    p.add_argument("--palette", default=None)
    p.add_argument("--pattern", default=None)
    p.add_argument("--source", default=None)
    p.add_argument("--modality", default=None)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("sync", help="只读同步本地素材库用户素材")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("stats", help="统一目录统计")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("register-library", help="把 out 注册进本地素材库「识别文件夹」")
    p.add_argument("--path", default=None)
    p.add_argument("--label", default="fx_pixelloom")
    p.set_defaults(func=cmd_register_library)

    p = sub.add_parser("schemas", help="导出 JSON Schema 文件")
    p.add_argument("--out", default="schemas")
    p.set_defaults(func=cmd_schemas)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
