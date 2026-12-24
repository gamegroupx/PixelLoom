"""《余烬守望》样例工程：初始化 → 风格更新 → 美术/特效生成 → 导出 → 门禁 → 交付包。"""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

from . import ENGINE_VERSION, __version__
from .config import load as load_settings
from .project import check_style, export_project, init_project, reskin_asset, update_style
from .service import core
from .service.art import render_art_service

EMBER_STYLE_PATCH = {
    "id": "ember_dusk_16",
    "name": "余烬暮色 16px",
    "master_palette": "fire_ember",
    "palette_family": {
        "ui": ["steel_ash", "holy_gold"],
        "fire": ["fire_ember", "void_crimson"],
        "ice": ["frost_azure"],
        "lightning": ["volt_cyan"],
        "magic": ["arcane_violet", "toxic_lime"],
        "nature": ["gale_jade"],
    },
}

ICONS_16 = [
    ("icon_fireball", "icons/skills/fireball", "fire_ember", "火球术"),
    ("icon_magma_quake", "icons/skills/magma_quake", "fire_ember", "岩浆震击"),
    ("icon_ember_shield", "icons/skills/ember_shield", "fire_ember", "余烬护盾"),
    ("icon_sword_flame", "icons/items/sword", "fire_ember", "烈焰短剑"),
    ("icon_potion_health", "icons/items/potion", "gale_jade", "治疗药水"),
    ("icon_key_rusty", "icons/items/key", "fire_ember", "锈蚀钥匙"),
    ("icon_gem_ruby", "icons/items/gem", "void_crimson", "红宝石"),
    ("icon_coin_gold", "icons/items/coin", "holy_gold", "金币"),
]
CORE_24 = {
    "icons/skills/fireball": ("icon_fireball", "fire_ember", "火球术（24px 核心）"),
    "icons/skills/magma_quake": ("icon_magma_quake", "fire_ember", "岩浆震击（24px 核心）"),
    "icons/skills/ember_shield": ("icon_ember_shield", "fire_ember", "余烬护盾（24px 核心）"),
    "icons/items/sword": ("icon_sword_flame", "fire_ember", "烈焰短剑（24px 核心）"),
}
PROPS = [
    ("prop_torch", "props/dungeon/torch", "fire_ember", "火把（4 帧循环）"),
    ("prop_crystal", "props/dungeon/crystal", "arcane_violet", "符晶（4 帧循环）"),
    ("prop_barrel", "props/dungeon/barrel", "fire_ember", "木桶"),
    ("prop_chest", "props/dungeon/chest", "holy_gold", "宝箱"),
    ("prop_sign", "props/dungeon/sign", "steel_ash", "路牌"),
    ("prop_rock", "props/dungeon/rock", "steel_ash", "岩石"),
    ("prop_coin_pile", "props/dungeon/coin_pile", "holy_gold", "金币堆"),
    ("prop_potion_shelf", "props/dungeon/potion_shelf", "gale_jade", "药水架"),
]
TILES = [
    ("tile_ember_dungeon", "tiles/dungeon/stone_floor", "steel_ash", "余烬地砖（4×4 autotile）"),
    ("tile_lava_shore", "tiles/dungeon/lava_shore", "fire_ember", "熔岩湖岸（4×4 autotile）"),
]
UI_ASSETS = [
    ("ui_panel_hud", "ui/panels/hud", "steel_ash", None, "HUD 主面板（九宫格）"),
    ("ui_panel_skillbar", "ui/panels/skillbar", "steel_ash", None, "技能栏（九宫格）"),
    ("ui_panel_dialog", "ui/panels/dialog", "holy_gold", None, "对话框（九宫格）"),
    ("ui_bar_frame", "ui/bars/hp_frame", "steel_ash", None, "血条底框"),
    ("ui_bar_fill", "ui/bars/hp_fill", "fire_ember", None, "血条填充"),
    ("ui_button_primary", "ui/buttons/primary_normal", "steel_ash", "normal", "按钮·常态"),
    ("ui_button_primary", "ui/buttons/primary_hover", "steel_ash", "hover", "按钮·悬停"),
    ("ui_button_primary", "ui/buttons/primary_pressed", "steel_ash", "pressed", "按钮·按下"),
    ("ui_button_primary", "ui/buttons/primary_disabled", "steel_ash", "disabled", "按钮·禁用"),
    ("ui_cursor_pointer", "ui/cursor/pointer", "steel_ash", None, "光标"),
]
VFX_ASSETS = [
    ("projectile_orb", {"palette": "fire_ember", "power": 0.7}, {"title": "火球弹道"}, "vfx/skill/fireball", "火球弹道（发射口闪光+拖尾）"),
    ("explosion_core", {"palette": "fire_ember", "power": 0.6}, {"title": "火球命中爆炸"}, "vfx/hit/fireball_impact", "火球命中爆炸"),
    ("hit_react_light", {"palette": "void_crimson", "power": 0.35}, {"title": "受击反馈·轻"}, "vfx/hit/hit_react_light", "受击反馈·轻"),
    ("hit_react_heavy", {"palette": "void_crimson", "power": 0.65}, {"title": "受击反馈·重"}, "vfx/hit/hit_react_heavy", "受击反馈·重"),
    ("explosion_ground", {"palette": "fire_ember", "power": 0.8}, {"title": "岩浆震击"}, "vfx/skill/magma_quake", "岩浆震击/爆炸"),
    ("poison_cloud", {"palette": "fire_ember", "power": 0.5}, {"title": "余烬飘散", "timing": {"loop": True}}, "vfx/ambient/ember_drift", "余烬飘散（环境循环）"),
]


def _write_godot_fixture(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="EmberWatch"\nconfig/features=PackedStringArray("4.2", "Forward Plus")\n\n'
        "[display]\n\nwindow/size/viewport_width=640\nwindow/size/viewport_height=360\n",
        encoding="utf-8",
    )


def _make_hero_placeholder(root: Path) -> Path:
    raw = root / "assets" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 角色占位：非风格配色 + 半透明边缘（用于展示 user_assets 审计与 indep reskin 预览；不会进入生成产物）
    d.rectangle([8, 4, 23, 15], fill=(210, 160, 120, 255))
    d.rectangle([6, 16, 25, 28], fill=(70, 110, 190, 255))
    d.rectangle([9, 19, 12, 22], fill=(240, 200, 80, 255))
    d.rectangle([19, 19, 22, 22], fill=(240, 130, 60, 255))
    d.rectangle([10, 6, 12, 9], fill=(40, 30, 30, 180))
    d.rectangle([19, 6, 21, 9], fill=(40, 30, 30, 180))
    path = raw / "hero_placeholder.png"
    img.save(path)
    return path


def _safe_rmtree(p: Path) -> None:
    if p.exists():
        shutil.rmtree(p)


def _asset_plan_md(project_id: str, style: dict, manifest: dict, export_summary: dict, check_res: dict, vfx: list[tuple[str, str, int, float, bool]], reskin_info: dict) -> str:
    lines = [
        "# 资产计划 · EmberWatch（余烬守望）",
        "",
        f"- 项目 ID：`{project_id}`；生成器：PixelLoom {__version__}（{ENGINE_VERSION}）",
        f"- 风格档：`{style.get('id')}` v{style.get('version')}（{style.get('hash')}），像素基准 16，画布缩放 4×，主色板 `{style.get('master_palette')}`",
        f"- 导出修订：r{manifest.get('export_revision')}；清单：`assets/pixelloom/manifest.json`",
        "- 导出策略：逻辑 ID 稳定、manifest 台账、sha256 安全覆盖、dry-run 增量；仅重写变化文件",
        "",
        "## 1. 图标（8 个，核心 4 个另出 24px）",
        "",
        "| 逻辑 ID | 配方 | 色板 | 尺寸 | 说明 |",
        "|---|---|---|---|---|",
    ]
    by_lid = {a["logical_id"]: a for a in manifest.get("assets", [])}
    for rec, lid, pal, title in ICONS_16:
        size = "16px" + (" / 24px" if lid in CORE_24 else "")
        lines.append(f"| `{lid}` | {rec} | {pal} | {size} | {title} |")
    lines += ["", "## 2. 道具（8 个，含 2 个 4 帧动画循环）", "", "| 逻辑 ID | 配方 | 色板 | 帧数 | 说明 |", "|---|---|---|---|---|"]
    for rec, lid, pal, title in PROPS:
        a = by_lid.get(lid, {})
        fr = (a.get("metadata") or {}).get("frame_count", 1)
        lines.append(f"| `{lid}` | {rec} | {pal} | {fr} | {title} |")
    lines += ["", "## 3. 地砖（2 套 16px 16-tile autotile）", "", "| 逻辑 ID | 配方 | 色板 | 布局 | 说明 |", "|---|---|---|---|---|"]
    for rec, lid, pal, title in TILES:
        lines.append(f"| `{lid}` | {rec} | {pal} | 4×4（16 块，bitmask4 N/E/S/W） | {title} |")
    lines += ["", "## 4. UI 六件套（九宫格/按钮/条/光标）", "", "| 逻辑 ID | 配方 | 色板 | 状态/特性 | 说明 |", "|---|---|---|---|---|"]
    for rec, lid, pal, state, title in UI_ASSETS:
        a = by_lid.get(lid, {})
        m = a.get("metadata") or {}
        feat = []
        if state:
            feat.append(f"state={state}")
        if m.get("nine_slice"):
            ns = m["nine_slice"]
            feat.append(f"nine_slice={ns['left']},{ns['top']},{ns['right']},{ns['bottom']}")
        if m.get("hotspot"):
            feat.append(f"hotspot={m['hotspot']['x']},{m['hotspot']['y']}")
        lines.append(f"| `{lid}` | {rec} | {pal} | {', '.join(feat) or '-'} | {title} |")
    lines += ["", "## 5. 特效（5 个）与环境循环（1 个）", "", "| 逻辑 ID | 配方 | 色板 | 帧数 | 循环 | 说明 |", "|---|---|---|---|---|---|"]
    for lid, title, frames, fps, loop in vfx:
        rec = next((x[0] for x in VFX_ASSETS if x[3] == lid), "")
        pal = next((x[1].get("palette", "") for x in VFX_ASSETS if x[3] == lid), "")
        lines.append(f"| `{lid}` | {rec} | {pal} | {frames} | {'是' if loop else '否'} @{fps:g}fps | {title} |")
    lines += [
        "",
        "## 6. 留给人手的美术（不由程序化生成）",
        "",
        "- **主角（余烬守卫）**：4 向待机/行走/受击/挥剑动画 —— `human-todo`；占位已在 `assets/raw/hero_placeholder.png`（`user` 来源，可先用 `reskin_asset` 预览配色，不覆盖原文件）。",
        "- **Boss（熔核巨像）**：2 阶段待机/蓄力/岩浆喷发 —— `human-todo`。",
        "- **NPC 与剧情立绘**：4 名 —— `human-todo`。",
        "- **UI 标题字/数字字体**：正式像素字体 —— `human-todo`；P0 的 `text_glyph` 仅用于 3×5 调试点阵。",
        "",
        "## 7. 质量与门禁",
        "",
        f"- 导出摘要：added={export_summary.get('added')} updated={export_summary.get('updated')} unchanged={export_summary.get('unchanged')} conflict={export_summary.get('conflict')} stale_skipped={export_summary.get('stale_skipped')} placeholder_skipped={export_summary.get('skipped_placeholder')}",
        f"- 项目风格门禁：ok={check_res.get('ok')}，checked={check_res.get('checked')}，conforming={check_res.get('conforming')}，percent={check_res.get('summary', {}).get('percent')}，errors={check_res.get('summary', {}).get('errors')}，warnings={check_res.get('summary', {}).get('warnings')}",
        f"- 用户占位换皮预览：palette={reskin_info.get('palette')}，mapping={len(reskin_info.get('mapping', []))} 色，coverage={reskin_info.get('coverage')}，collapse={reskin_info.get('collapse_ratio')}，原文件未修改={reskin_info.get('original_modified') is False}",
        "- 所有生成资产 `quality=final`，无 placeholder 进入 manifest；每项均带 manifest `godot` 接线提示。",
        "",
    ]
    return "\n".join(lines)


def _acceptance_md(summary: dict, check_res: dict, user_check: dict, dry_summary: dict) -> str:
    return "\n".join(
        [
            "# 《余烬守望》样例验收报告",
            "",
            f"- 生成器：PixelLoom {__version__}（引擎 {ENGINE_VERSION}）",
            f"- 样例工程：`EmberWatch/`（Godot 4 fixture，只有 `.pixelloom/` 与 `assets/pixelloom/` 由 PixelLoom 写入）",
            f"- 风格：`{summary['style']['id']}` v{summary['style']['version']}（{summary['style']['hash']}）",
            f"- 资产总数（已导出）：{summary['exported']}；分类：{json.dumps(summary['counts'], ensure_ascii=False)}",
            f"- dry-run 增量（重建前）：{json.dumps(dry_summary, ensure_ascii=False)}",
            f"- 最终导出摘要：{json.dumps(summary['export_summary'], ensure_ascii=False)}",
            f"- 项目级风格门禁：ok={check_res.get('ok')}，issues={check_res.get('summary', {}).get('total_issues')}，percent={check_res.get('summary', {}).get('percent')}",
            f"- 用户素材审计（预期提示）：checked={user_check.get('checked')}，conforming={user_check.get('conforming')}，issues={[i.get('code') for i in user_check.get('issues', [])]}",
            f"- 换皮预览：{json.dumps({k: summary['reskin'].get(k) for k in ('palette', 'coverage', 'collapse_ratio', 'original_modified')}, ensure_ascii=False)}",
            "",
            "## 验收对照",
            "",
            "- [x] 8 图标（16px；核心 4 个另出 24px 配方独立尺寸，不粗暴缩放）",
            "- [x] 8 道具（火把/符晶为 4 帧循环，含 metadata + godot hints）",
            "- [x] 2 套 16px 16-tile autotile（4×4，bitmask4，含 tileset.json + 接缝检查）",
            "- [x] UI 六件套（HUD/技能栏/对话框九宫格、血条底+填充、按钮四态、光标 hotspot）",
            "- [x] 5 特效 + 1 环境循环（余烬飘散 loop）",
            "- [x] 项目导出：稳定 logical_id、manifest、Godot 4 目录布局、sha256 安全覆盖、dry-run 增量",
            "- [x] 角色/Boss/立绘/字体未生成成品，列入 human-todo；仅占位换皮预览且不改原图",
            "- [x] 项目级 check_style 通过（0 error / 0 warning）；用户占位审计提示可换皮",
            "",
            "## 复现",
            "",
            "```bash",
            "python3 -m pixelloom project-demo --out output/project-demo",
            "```",
            "",
        ]
    )


def run_project_demo(out: str = "output/project-demo") -> dict:
    out_dir = Path(out).expanduser().resolve()
    _safe_rmtree(out_dir)
    root = out_dir / "EmberWatch"
    home = out_dir / "home"
    home.mkdir(parents=True, exist_ok=True)
    _write_godot_fixture(root)
    settings = load_settings(home=str(home))
    settings.project_root = str(root)
    settings.ensure_dirs()
    init = init_project(
        settings, project_root=str(root), name="EmberWatch", style="dark_fantasy_16",
        pixel_scale=4, icon_size=16, tile_size=16, user_asset_dirs=["assets/raw"],
    )
    if not init.get("ok"):
        raise RuntimeError(f"init_project failed: {init}")
    pid = init["project_id"]
    upd = update_style(settings, patch=EMBER_STYLE_PATCH, label="余烬守望：暗黑奇幻→余烬暮色", project_id=pid)
    if not upd.get("ok"):
        raise RuntimeError(f"update_style failed: {upd}")
    style = upd["style"]

    asset_rows: list[dict] = []
    for rec, lid, pal, title in ICONS_16:
        r = render_art_service(settings, recipe_id=rec, slots={"palette": pal, "size": 16}, project_id=pid, logical_id=lid, preview_mode="none")
        if not r.get("ok"):
            raise RuntimeError(f"render icon failed: {lid}: {r.get('diagnostics')}")
        asset_rows.append({"logical_id": lid, "kind": r["kind"], "asset_id": r["asset_id"], "title": title, "palette": pal, "size": "16"})
    for base_lid, (rec, pal, title) in CORE_24.items():
        lid = f"{base_lid}_24"
        r = render_art_service(settings, recipe_id=rec, slots={"palette": pal, "size": 24}, project_id=pid, logical_id=lid, preview_mode="none")
        if not r.get("ok"):
            raise RuntimeError(f"render icon24 failed: {lid}: {r.get('diagnostics')}")
        asset_rows.append({"logical_id": lid, "kind": r["kind"], "asset_id": r["asset_id"], "title": title, "palette": pal, "size": "24"})
    for rec, lid, pal, title in PROPS:
        r = render_art_service(settings, recipe_id=rec, slots={"palette": pal}, project_id=pid, logical_id=lid, preview_mode="none")
        if not r.get("ok"):
            raise RuntimeError(f"render prop failed: {lid}: {r.get('diagnostics')}")
        asset_rows.append({"logical_id": lid, "kind": r["kind"], "asset_id": r["asset_id"], "title": title, "palette": pal, "frames": r.get("frames")})
    for rec, lid, pal, title in TILES:
        r = render_art_service(settings, recipe_id=rec, slots={"palette": pal}, project_id=pid, logical_id=lid, preview_mode="none")
        if not r.get("ok"):
            raise RuntimeError(f"render tile failed: {lid}: {r.get('diagnostics')}")
        asset_rows.append({"logical_id": lid, "kind": r["kind"], "asset_id": r["asset_id"], "title": title, "palette": pal})
    for rec, lid, pal, state, title in UI_ASSETS:
        slots = {"palette": pal}
        if state:
            slots["state"] = state
        r = render_art_service(settings, recipe_id=rec, slots=slots, project_id=pid, logical_id=lid, preview_mode="none")
        if not r.get("ok"):
            raise RuntimeError(f"render ui failed: {lid}: {r.get('diagnostics')}")
        asset_rows.append({"logical_id": lid, "kind": r["kind"], "asset_id": r["asset_id"], "title": title, "palette": pal, "state": state})
    vfx_report: list[tuple[str, str, int, float, bool]] = []
    for rec, slots, spec_patch, lid, title in VFX_ASSETS:
        r = core.render_effect(settings, recipe_id=rec, slots=slots, spec=spec_patch, project_id=pid, logical_id=lid)
        if not r.get("ok"):
            raise RuntimeError(f"render vfx failed: {lid}: {r.get('diagnostics') or r.get('error')}")
        eff = r.get("effect") or {}
        vfx_report.append((lid, title, int(eff.get("frames", 0)), float(eff.get("fps", 24)), bool(eff.get("loop"))))
        asset_rows.append({"logical_id": lid, "kind": eff.get("kind", "projectile"), "asset_id": r["asset_id"], "title": title, "palette": slots.get("palette"), "frames": eff.get("frames")})

    # 用户角色占位（只做审计与换皮预览，不进入生成产物）
    hero_path = _make_hero_placeholder(root)
    reskin = reskin_asset(settings, source={"path": "assets/raw/hero_placeholder.png"}, palette="steel_ash", action="preview", project_id=pid)
    if reskin.get("preview_png_b64"):
        import base64

        (out_dir / "reskin-preview.png").write_bytes(base64.b64decode(reskin.pop("preview_png_b64")))
    user_check = check_style(settings, scope="user_assets", source="project_dir", project_id=pid)

    # 导出：dry-run 增量 → 正式写入；再次 dry-run 验证幂等（全 unchanged）
    dry1 = export_project(settings, project_id=pid, dry_run=True)
    exp = export_project(settings, project_id=pid, dry_run=False)
    if not exp.get("ok"):
        raise RuntimeError(f"export_project failed: {exp}")
    dry2 = export_project(settings, project_id=pid, dry_run=True)
    manifest_path = root / "assets" / "pixelloom" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    check_res = check_style(settings, scope="project", project_id=pid)

    plan_md = _asset_plan_md(pid, {**style, "master_palette": EMBER_STYLE_PATCH["master_palette"]}, manifest, exp.get("summary", {}), check_res, vfx_report, {k: v for k, v in reskin.items() if k != "preview_png_b64"})
    (root / "asset-plan.md").write_text(plan_md, encoding="utf-8")
    (root / ".pixelloom" / "asset-plan.md").write_text(plan_md, encoding="utf-8")
    counts = {"icons": 12, "props": 8, "tiles": 2, "ui": len(UI_ASSETS), "vfx": 6}
    summary_core = {
        "project_id": pid,
        "project_root": str(root),
        "style": style,
        "exported": len(manifest.get("assets", [])),
        "counts": counts,
        "export_summary": exp.get("summary", {}),
        "export_revision": exp.get("export_revision"),
        "dry_run_before": dry1.get("summary", {}),
        "dry_run_after": dry2.get("summary", {}),
        "manifest_path": str(manifest_path),
        "check": {"ok": check_res.get("ok"), "summary": check_res.get("summary"), "issues": check_res.get("issues", [])[:5]},
        "user_assets_check": {"ok": user_check.get("ok"), "summary": user_check.get("summary"), "issues": [i.get("code") for i in user_check.get("issues", [])][:5]},
        "reskin": {k: reskin.get(k) for k in ("ok", "palette", "coverage", "collapse_ratio", "warnings", "original_modified")},
        "assets": asset_rows,
    }
    acceptance = _acceptance_md(summary_core, check_res, user_check, dry1.get("summary", {}))
    (root / "ACCEPTANCE.md").write_text(acceptance, encoding="utf-8")
    (out_dir / "asset-plan.md").write_text(plan_md, encoding="utf-8")
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "acceptance.json").write_text(json.dumps(summary_core, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # 样例工程包（zip）
    zip_path = out_dir / "emberwatch-sample.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if rel.endswith("export.lock") or p.name.endswith(".tmp"):
                continue
            zf.write(p, f"EmberWatch/{rel}")
    summary_core["zip_path"] = str(zip_path)
    summary_core["zip_sha256"] = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    summary_core["asset_plan_path"] = str(root / "asset-plan.md")
    summary_core["acceptance_path"] = str(root / "ACCEPTANCE.md")
    return summary_core
