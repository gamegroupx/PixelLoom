"""最小可运行演示：生成四大品类示例特效、导出资产包、批量联络表与本地素材库集成。"""
from __future__ import annotations

import json
import shutil
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

from .catalog import db as fx_db
from .catalog import library_bridge, sync_library
from .compose import compose_effect
from .config import Settings, load as load_settings
from .jobs import get_job, start_batch_job
from .palettes import load_palettes_for
from .patterns import list_patterns
from .patterns.element import list_element_themes
from .recipes import load_recipes
from .service import core
from .spec import model


def _make_sample_images(assets_dir: Path) -> list[Path]:
    """在演示用素材库里放几张用户参考素材（PNG）。"""
    folder = assets_dir / "参考素材"
    folder.mkdir(parents=True, exist_ok=True)
    created = []
    specs = [
        ("爆炸参考_explosion_ref.png", (64, 64), "explosion"),
        ("命中参考_hit_ref.png", (64, 64), "hit"),
        ("雷电参考_lightning_ref.png", (64, 64), "lightning"),
    ]
    for name, size, kind in specs:
        im = Image.new("RGBA", size, (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        w, h = size
        if kind == "explosion":
            for r in range(28, 4, -4):
                shade = int(255 * (1 - r / 32))
                d.ellipse([w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r], fill=(255, 150 + shade // 3, 30, 220))
        elif kind == "hit":
            for k in range(8):
                import math

                ang = k * math.pi / 4
                d.line([w // 2, h // 2, w // 2 + int(math.cos(ang) * 24), h // 2 + int(math.sin(ang) * 24)], fill=(255, 255, 200, 255), width=3)
        else:
            d.line([w // 2, 4, w // 2 - 6, 28, w // 2 + 6, 42, w // 2 - 2, 60], fill=(160, 240, 255, 255), width=3)
        p = folder / name
        im.save(p)
        created.append(p)
    return created


def _prepare_demo_library(out_dir: Path, settings: Settings) -> list[Path]:
    """初始化一个演示用素材库目录（写它自己的 index.db，不碰仓库索引）。"""
    lib_home = out_dir / "library_demo"
    if lib_home.exists():
        shutil.rmtree(lib_home)
    settings.library_root = lib_home / "assets"
    settings.library_index_dir = lib_home / ".index"
    settings.ensure_dirs()
    from .library import scan as lib_scan

    images = _make_sample_images(settings.library_root)
    lib_scan.scan(settings, full=True)
    return images


def run_demo(out_dir: str | Path = "output", *, skip_library: bool = False) -> dict:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    settings: Settings = load_settings()
    settings.out_dir = out / "out"
    settings.index_dir = out / ".pixelloom"
    settings.ensure_dirs()
    if settings.db_path.exists():
        settings.db_path.unlink()
    for suffix in ("-wal", "-shm"):
        p = Path(str(settings.db_path) + suffix)
        if p.exists():
            p.unlink()
    summary: dict = {"out_dir": str(out), "out": str(settings.out_dir), "assets": [], "batch": None, "library": {}, "patterns": {}}
    palettes = load_palettes_for(settings)
    conn = fx_db.connect(settings.db_path)
    try:
        # 1) 四大品类代表配方：compose → render → export zip
        samples = [
            ("explosion_core", {"palette": "fire_ember", "power": 0.8, "size": 1.0, "seed": 20261218}),
            ("hit_slash_impact", {"palette": "holy_gold", "power": 0.85, "size": 1.2, "direction_deg": 0, "seed": 20261218}),
            ("laser_beam_burst", {"palette": "neon_magenta", "power": 0.8, "size": 1.0, "charge_frames": 6, "seed": 20261218}),
            ("lightning_strike", {"palette": "volt_cyan", "power": 0.85, "size": 1.0, "seed": 20261218}),
        ]
        for rid, slots in samples:
            composed = compose_effect(settings, recipe_id=rid, slots=slots, preview=True, lint=True)
            if not composed["ok"]:
                raise RuntimeError(f"compose failed for {rid}: {composed['diagnostics']}")
            rendered = core.render_effect(settings, recipe_id=rid, slots=slots, export_override={"formats": ["png_sequence", "spritesheet"], "scale": 4})
            if not rendered.get("ok"):
                raise RuntimeError(f"render failed for {rid}: {rendered}")
            exported = core.export_asset(settings, rendered["asset_id"], fmt="zip")
            # 验证产物尺寸与帧数
            sheet_path = Path(rendered["files"]["spritesheet"])
            with Image.open(sheet_path) as sheet:
                sheet_size = sheet.size
            frames = sorted((Path(rendered["files"]["frames_dir"])).glob("frame_*.png"))
            with Image.open(frames[0]) as f0:
                frame_size = f0.size
            meta = json.loads(Path(rendered["files"]["metadata"]).read_text(encoding="utf-8"))
            loom_meta = meta["meta"]["pixelloom"]
            with zipfile.ZipFile(exported["abs_path"]) as zf:
                znames = set(zf.namelist())
                assert "LICENSE.txt" in znames and any(n.endswith(".tres") for n in znames), "导出 zip 缺少授权清单或 Godot .tres"
                assert len([n for n in znames if n.startswith("audio/") and n.endswith(".wav")]) == 3, "导出 zip 应含 3 个骨架音"
                assert loom_meta["engine_hints"]["hitstop_ms"] is not None and loom_meta["fps"] == 24
                assert all(t["from"] <= t["to"] for t in meta["meta"]["frameTags"]), "frameTags 存在非法区间"
            entry = {
                "recipe_id": rid,
                "palette": slots["palette"],
                "asset_id": rendered["asset_id"],
                "spec_hash": rendered["spec_hash"],
                "kind": rendered["effect"]["kind"],
                "frames": len(frames),
                "fps": loom_meta["fps"],
                "frame_size": list(frame_size),
                "spritesheet_size": list(sheet_size),
                "scale": meta["meta"]["scale"],
                "events": rendered["effect"]["events"],
                "engine_hints": loom_meta["engine_hints"],
                "act": loom_meta.get("act"),
                "columns": loom_meta.get("columns"),
                "frame_size_pxf": loom_meta.get("frame_size"),
                "audio": [a["id"] for a in loom_meta["audio"]],
                "godot_tres": loom_meta.get("godot_tres", ""),
                "license_id": loom_meta.get("license_id", ""),
                "spritesheet": rendered["files"]["spritesheet"],
                "metadata": rendered["files"]["metadata"],
                "export_zip": exported.get("abs_path"),
                "export_zip_bytes": exported.get("zip_bytes"),
                "warnings": [w.get("code") for w in composed.get("warnings", [])],
            }
            assert len(frames) == rendered["effect"]["frames"], "帧数不一致"
            assert frame_size == (64, 64), "基础帧尺寸应为 64x64"
            assert loom_meta.get("act") and loom_meta["act"]["total_frames"] == len(frames), "metadata 缺少 act 时序"
            assert loom_meta.get("columns") and loom_meta.get("frame_size"), "metadata 缺少 columns/frame_size"
            summary["assets"].append(entry)
            print(f"  ✔ {rid:20s} -> {rendered['asset_id']}  {len(frames)}f  sheet={sheet_size}  zip={exported.get('zip_bytes')}B")

        # 1b) 开源能力集成：质量门禁 + act 动作时序
        chk = core.check_effect_service(settings, recipe_id="frost_nova", slots={"seed": 20261218})
        if not chk.get("ok") or chk.get("warnings"):
            raise RuntimeError(f"check failed for frost_nova: {chk.get('warnings') or chk.get('errors')}")
        act_demo = core.act_timing_service(settings, recipe_id="hit_react_heavy")
        if not act_demo.get("ok"):
            raise RuntimeError(f"act failed: {act_demo.get('diagnostics')}")
        summary["quality"] = {
            "check_frost_nova": {
                "ok": chk["ok"],
                "warnings": [],
                "checks": {c["id"]: c["status"] for c in chk["checks"]},
                "stats": {k: chk["stats"].get(k) for k in ("frames", "ms_per_frame", "max_frame_colors", "edge_pixels_max", "deterministic", "loop_seam")},
            },
            "act_hit_react_heavy": act_demo["act"],
        }
        _hit = act_demo["act"]["hits"][0]
        print(f"  ✔ check frost_nova: {len(chk['checks'])} 项全通过；act hit_react_heavy: hit@{_hit['frame']} freeze={_hit['freeze_ms']}ms shake={_hit['shake_px']}px push={_hit['push_px']}px")

        # 1c) P0 五项资产模式：受击反馈 / 弹道拖尾 / 连击计数（+ 元素变体 / 用户换皮在后续段落）
        p0_summary: dict = {"recipes": [], "element_variants": None, "swap": None}
        p0_samples = [
            ("hit_react_light", {"palette": "pal_hit_danger_red", "power": 0.35, "seed": 20261218}),
            ("hit_react_heavy", {"palette": "pal_hit_danger_red", "power": 0.65, "seed": 20261218}),
            ("hit_react_break", {"palette": "pal_hit_danger_red", "power": 0.85, "seed": 20261218}),
            ("projectile_orb", {"palette": "fire_ember", "power": 0.6, "bullet_speed": 6, "seed": 20261218}),
            ("projectile_arrow", {"palette": "steel_ash", "power": 0.6, "bullet_speed": 8, "seed": 20261218}),
            ("combo_counter", {"palette": "pal_ui_neutral", "combo_value": 12, "power": 0.5, "seed": 20261218}),
            ("combo_milestone", {"palette": "pal_ui_neutral", "combo_value": 10, "power": 0.8, "seed": 20261218}),
        ]
        for rid, slots in p0_samples:
            composed = compose_effect(settings, recipe_id=rid, slots=slots, preview=False, lint=True)
            if not composed["ok"]:
                raise RuntimeError(f"compose failed for {rid}: {composed['diagnostics']}")
            rendered = core.render_effect(settings, recipe_id=rid, slots=slots, export_override={"formats": ["png_sequence", "spritesheet"], "scale": 2})
            if not rendered.get("ok"):
                raise RuntimeError(f"render failed for {rid}: {rendered.get('diagnostics')}")
            exported = core.export_asset(settings, rendered["asset_id"], fmt="zip")
            frames = sorted(Path(rendered["files"]["frames_dir"]).glob("frame_*.png"))
            with Image.open(frames[0]) as f0:
                frame_size = f0.size
            meta = json.loads(Path(rendered["files"]["metadata"]).read_text(encoding="utf-8"))
            loom_meta = meta["meta"]["pixelloom"]
            assert len(frames) == rendered["effect"]["frames"], "P0 帧数不一致"
            assert loom_meta.get("pattern") == composed["spec"].get("pattern"), "metadata 缺少 pattern"
            parts_info = []
            for p in rendered.get("parts_info", []):
                pfiles = sorted((Path(rendered["files"]["dir"]) / "parts" / p["name"] / "frames").glob("frame_*.png"))
                parts_info.append({"name": p["name"], "frames": len(pfiles), "source_frames": p.get("source_frames")})
            if rid.startswith("projectile"):
                assert [p["name"] for p in parts_info] == ["body", "cast", "trail", "impact"], "弹道 parts 应为 body/cast/trail/impact"
                body = next(p for p in parts_info if p["name"] == "body")
                assert body["frames"] == 1, "弹道 body 应为单帧弹体"
                assert len(exported.get("parts", [])) == 4, "zip 应包含 4 个 parts"
            if rid.startswith("combo"):
                assert [p["name"] for p in parts_info] == ["plate", "digits"], "连击 parts 应为 plate/digits"
                assert next(p for p in parts_info if p["name"] == "digits")["frames"] >= rendered["effect"]["frames"] - 2
                assert len(exported.get("parts", [])) == 2, "zip 应包含 plate/digits"
            if rid.startswith("hit_react"):
                hints = composed["spec"].get("engine_hints", {})
                assert "hitstop_ms" in hints and hints.get("flash_max_per_second") == 3
                assert any(e["name"] == "impact" for e in composed["spec"]["events"])
            entry = {
                "recipe_id": rid,
                "pattern": composed["spec"].get("pattern"),
                "palette": slots["palette"],
                "asset_id": rendered["asset_id"],
                "spec_hash": rendered["spec_hash"],
                "kind": rendered["effect"]["kind"],
                "frames": len(frames),
                "frame_size": list(frame_size),
                "events": rendered["effect"]["events"],
                "traits": rendered["effect"].get("traits", []),
                "engine_hints": rendered["effect"].get("engine_hints", {}),
                "audio": [a["id"] for a in rendered.get("audio", [])],
                "godot_tres": rendered.get("godot_tres", ""),
                "license_id": rendered.get("license_id", ""),
                "parts": parts_info,
                "export_zip": exported.get("abs_path"),
                "export_zip_bytes": exported.get("zip_bytes"),
                "warnings": [w.get("code") for w in composed.get("warnings", [])],
            }
            p0_summary["recipes"].append(entry)
            print(f"  ✔ [{entry['pattern']:9s}] {rid:20s} -> {rendered['asset_id']}  {len(frames)}f  {frame_size}  parts={[p['name'] for p in parts_info]}  zip={exported.get('zip_bytes')}B")

        # 1c) C-22 元素主题变体：同一配方派生 8 元素并落盘
        ev = core.element_variants_service(
            settings,
            recipe_id="hit_react_heavy",
            slots={"direction_deg": 30, "seed": 20261218},
            render=True,
            export_override={"scale": 2, "formats": ["png_sequence", "spritesheet"]},
        )
        if not ev.get("ok") or ev.get("ok_count") != 8:
            raise RuntimeError(f"element variants failed: {ev.get('diagnostics') or ev.get('variants')}")
        rendered_ev = ev.get("rendered", [])
        if len(rendered_ev) != 8 or not all(r.get("ok") for r in rendered_ev):
            raise RuntimeError(f"element variants render failed: {rendered_ev}")
        p0_summary["element_variants"] = {
            "recipe_id": "hit_react_heavy",
            "total": ev["total"],
            "ok_count": ev["ok_count"],
            "variants": [
                {
                    "element": v["element"],
                    "label": v["label"],
                    "palette": v["palette"],
                    "sfx_variant": v["sfx_variant"],
                    "style_note": v["style_note"],
                    "ok": v["ok"],
                    "color_count": v["palette_checks"]["color_count"],
                    "contrast": v["palette_checks"]["core_dark_contrast"],
                    "asset_id": next((r.get("asset_id") for r in rendered_ev if r.get("element") == v["element"]), None),
                }
                for v in ev["variants"]
            ],
        }
        print(f"  ✔ element_variants hit_react_heavy: {ev['ok_count']}/{ev['total']} 元素变体渲染入库 ({', '.join(v['element'] for v in ev['variants'])})")

        # 2) 批量 Suite：爆炸 × 3 色 × 2 种子 = 6 变体 + 联络表
        suite = {
            "suite_id": "explosion_pack",
            "base": {"recipe_id": "explosion_core", "slots": {"power": 0.8, "size": 1.0}},
            "axes": {"palette": ["fire_ember", "frost_azure", "arcane_violet"], "seed": [1, 2]},
            "naming": "{recipe}_{palette}_{seed}",
            "outputs": ["spritesheet", "contact_sheet"],
        }
        started = start_batch_job(settings, suite)
        job_id = started["job_id"]
        deadline = time.time() + 60
        job = None
        while time.time() < deadline:
            job = get_job(conn, job_id)
            if job and job["status"] in ("done", "failed"):
                break
            time.sleep(0.1)
        if not job or job["status"] != "done":
            raise RuntimeError(f"batch job failed: {job}")
        res = job["result"]
        summary["batch"] = {
            "job_id": job_id,
            "suite_id": res.get("suite_id"),
            "total": res.get("total"),
            "succeeded": res.get("succeeded"),
            "contact_sheet": res.get("contact_sheet_path"),
            "manifest": res.get("manifest_path"),
            "zip": res.get("zip_path"),
            "variants": [{"label": v.get("label"), "asset_id": v.get("asset_id"), "dir": v.get("dir")} for v in res.get("variants", [])],
        }
        print(f"  ✔ batch {job_id}: {res.get('succeeded')}/{res.get('total')} variants, contact_sheet={res.get('contact_sheet_path')}")

        # 3) 本地素材库集成：读其扫描结果 → 统一目录检索 → 把 out 注册回素材库识别文件夹
        if not skip_library:
            _prepare_demo_library(out, settings)
            sync_res = sync_library(settings, conn, force=True)
            summary["library"]["sync"] = sync_res
            print(f"  ✔ sync 素材库: added={sync_res.get('added')} total_user={sync_res.get('total_user_assets')} mode={sync_res.get('mode')}")
            found = core.search_assets_service(settings, query="爆炸 参考", source="user", limit=5)
            summary["library"]["user_search"] = {
                "query": "爆炸 参考",
                "total": found.get("total"),
                "results": [{"name": r["name"], "source": r["source"], "why": r["why"]} for r in found.get("results", [])],
            }
            print(f"  ✔ search user assets: total={found.get('total')} top={[r['name'] for r in found.get('results', [])[:3]]}")
            gen_found = core.search_assets_service(settings, query="火焰 爆炸", source="generated", limit=5)
            summary["library"]["generated_search"] = {
                "query": "火焰 爆炸",
                "total": gen_found.get("total"),
                "results": [{"name": r["name"], "source": r["source"], "why": r["why"]} for r in gen_found.get("results", [])],
            }
            print(f"  ✔ search generated assets: total={gen_found.get('total')}")
            try:
                reg = library_bridge.register_with_library(settings, settings.out_dir, label="fx_pixelloom")
                lib_idx_assets = library_bridge.read_index(settings)
                fx_assets_in_lib = [a for a in (lib_idx_assets or {}).get("assets", []) if str(a.get("rel_path", "")).startswith("fx_pixelloom/")]
                summary["library"]["register"] = {
                    "ok": reg.get("ok"),
                    "label": "fx_pixelloom",
                    "root": str(settings.out_dir),
                    "library_assets_from_out": len(fx_assets_in_lib),
                    "scan": {k: reg.get("scan", {}).get(k) for k in ("total_files", "added", "removed")},
                }
                print(f"  ✔ register out into 素材库 as 识别文件夹: {len(fx_assets_in_lib)} assets indexed")
            except Exception as exc:  # noqa: BLE001
                summary["library"]["register"] = {"ok": False, "error": str(exc)}
                print(f"  ⚠ register 素材库 failed: {exc}")

            # 1d) C-26 用户素材换皮：inspect → 用户色板自动取色 → swap 合成 → 渲染导出（只读引用不复制）
            user_hit = core.search_assets_service(settings, query="命中 参考", source="user", limit=5)
            cand = next((r for r in user_hit.get("results", []) if str(r.get("ext", "")).lower() in (".png", ".gif", ".webp", ".jpg", ".jpeg")), None)
            if cand is None:
                cand = next((r for r in user_hit.get("results", [])), None)
            if cand:
                aid = cand["id"]
                insp = core.inspect_swap_service(settings, asset_id=aid)
                if not insp.get("ok"):
                    raise RuntimeError(f"swap inspect failed: {insp.get('errors')}")
                pal_res = core.register_user_palette_service(settings, asset_id=aid, name="用户色板·演示", force=True)
                if not pal_res.get("ok"):
                    raise RuntimeError(f"register user palette failed: {pal_res.get('errors')}")
                user_pal_id = pal_res["palette_id"]
                sw = core.swap_user_asset_service(
                    settings,
                    user_asset=f"local:{aid}",
                    slots={"palette": user_pal_id, "fit": "contain", "tone": "none", "power": 0.6, "seed": 20261218},
                )
                if not sw.get("ok"):
                    raise RuntimeError(f"swap compose failed: {sw.get('diagnostics')}")
                sr = core.render_effect(settings, spec=sw["spec"], export_override={"formats": ["png_sequence", "spritesheet"], "scale": 2})
                if not sr.get("ok"):
                    raise RuntimeError(f"swap render failed: {sr.get('diagnostics')}")
                se = core.export_asset(settings, sr["asset_id"], fmt="zip")
                asset_dir = Path(sr["files"]["dir"])
                src_name = Path(insp["source_path"]).name
                copied = [p.name for p in asset_dir.rglob("*") if p.is_file() and p.name == src_name]
                if copied:
                    raise RuntimeError(f"用户素材被复制进导出目录：{copied}")
                smeta = json.loads(Path(sr["files"]["metadata"]).read_text(encoding="utf-8"))
                spxf = smeta["meta"]["pixelloom"]
                if not (spxf.get("license") == "user_owned" and spxf.get("external_refs") == [f"local:{aid}"] and spxf.get("copied_user_assets") is False and sr.get("user_owned")):
                    raise RuntimeError(f"换皮导出缺少 user_owned/external_refs 标记：{spxf.get('license')} {spxf.get('external_refs')}")
                if user_pal_id not in load_palettes_for(settings):
                    raise RuntimeError("用户色板未并入调色板集合")
                p0_summary["swap"] = {
                    "user_asset": f"local:{aid}",
                    "asset_name": cand.get("name"),
                    "source_path": insp["source_path"],
                    "inspect_ok": insp["ok"],
                    "inspect_warnings": [w["code"] for w in insp.get("warnings", [])],
                    "adaptation": insp.get("adaptation"),
                    "user_palette_id": user_pal_id,
                    "palette_checks": pal_res.get("checks"),
                    "asset_id": sr["asset_id"],
                    "spec_hash": sr["spec_hash"],
                    "license": spxf.get("license"),
                    "user_owned": True,
                    "external_refs": spxf.get("external_refs"),
                    "copied_user_assets": False,
                    "copied_files_checked": True,
                    "export_zip": se.get("abs_path"),
                    "export_zip_bytes": se.get("zip_bytes"),
                    "zip_license": se.get("license"),
                    "zip_external_refs": se.get("external_refs"),
                }
                print(f"  ✔ local_swap: {cand.get('name')} ({aid}) + 用户色板 {user_pal_id} -> {sr['asset_id']}  license=user_owned  copied=False  zip={se.get('zip_bytes')}B")
            else:
                p0_summary["swap"] = {"skipped": True, "reason": "未找到可换皮的用户图片素材"}
        else:
            summary["library"] = {"skipped": True}
            p0_summary["swap"] = {"skipped": True, "reason": "跳过本地素材库集成"}

        summary["patterns"] = p0_summary
        summary["recipes"] = sorted(load_recipes().keys())
        summary["palettes"] = sorted(load_palettes_for(settings).keys())
        summary["user_palettes"] = [p["id"] for p in core.list_user_palettes_service(settings).get("user_palettes", [])]
        summary["pattern_catalog"] = [{"id": p["id"], "code": p["code"], "name": p["name"], "recipes": p["recipes"]} for p in list_patterns()]
        summary["elements"] = [t["element"] for t in list_element_themes(load_palettes_for(settings))]
        summary["stats"] = {
            "total": conn.execute("SELECT COUNT(*) AS n FROM fx_assets").fetchone()["n"],
            "generated": conn.execute("SELECT COUNT(*) AS n FROM fx_assets WHERE source='generated'").fetchone()["n"],
            "user": conn.execute("SELECT COUNT(*) AS n FROM fx_assets WHERE source='user'").fetchone()["n"],
        }
    finally:
        conn.close()
    summary_path = out / "demo_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary["summary_path"] = str(summary_path)
    return summary
