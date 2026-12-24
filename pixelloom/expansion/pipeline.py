"""扩展构建管线：生成候选 → 渲染 → 质量/去重门禁 → 分层精选（P2: 500 套）→ 报告。

用法：python -m pixelloom.expansion.pipeline build-pilot
"""
from __future__ import annotations

import copy
import json
import shutil
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from ..palettes import load_palettes
from ..spec.validate import validate_recipe
from . import EXPANSION_VERSION, SCHEMA_VERSION
from .builder import (
    CORE_ART,
    CORE_OVERLAY,
    CORE_VFX,
    NEAR_DUP_N,
    NEW_OVERLAY_FAMILIES,
    P2_CANDIDATE_TARGET,
    P2_NEAR_N,
    P2_QUOTAS,
    P2_STRESS_N,
    P2_TOTAL,
    STAGE_CANDIDATE_TARGETS,
    STAGE_QUOTAS,
    STAGE_TOTALS,
    STRESS_N,
    generate_candidates,
    scale_plan,
)
from .quality import (
    JUNK_REASON_LABELS,
    THRESHOLDS,
    analyze_audio,
    analyze_frames,
    asset_similarity,
    check_junk,
    count_near_pairs,
    frame_signature,
    info_score,
    sha256_bytes,
    summarize_reasons,
)
from .render import (
    FACTORY_V2_DIR,
    ensure_dir,
    finalize_meta,
    make_contact_sheet,
    make_preview,
    make_spritesheet,
    perturb_frames,
    prepare_audio,
    render_candidate_frames,
    write_candidate_dir,
)
from .schema import validate_asset_metadata, write_asset_schema
from .taxonomy import FAMILIES, GENRES, SCENARIOS, TARGETS

# 分阶段配置：总量 / 近似重复门槛 / 全局唯一帧率门槛 / 最低美术数量 / hero 下限 / 套件数
STAGE_CFG: dict[str, dict[str, Any]] = {
    "p2": {
        "label": "P2-500",
        "near_limit": 2.0,
        "unique_min": 96.0,
        "art_min": 160,
        "overlay_min": 120,
        "hero_min": 80,
        "packs": 46,
    },
    "p3": {
        "label": "P3-1500",
        "near_limit": 1.5,
        "unique_min": 97.0,
        "art_min": 620,
        "overlay_min": 180,
        "hero_min": 280,
        "packs": 139,
    },
    "p4": {
        "label": "P4-3240",
        "near_limit": 1.0,
        "unique_min": 98.0,
        "art_min": 1740,
        "overlay_min": 300,
        "hero_min": 600,
        "packs": 300,
    },
}

# 6 个组合场景的选材偏好（元素/目标参数）；组合 recipe 会随试点一起写入 factory_v2/compositions/
COMPOSITION_HINTS: dict[str, dict] = {
    "boss_death_explosion": {
        "element_pref": {
            "explosion": ["fire", "void"],
            "shockwave": ["arcane", "earth", "fire"],
            "smoke": ["fire", "void", "earth"],
            "spark": ["fire", "lightning"],
        },
    },
    "player_hit": {
        "element_pref": {"impact": ["blood", "fire"], "spark": ["fire", "lightning"], "shockwave": ["earth", "blood"]},
    },
    "skill_charge": {
        "element_pref": {"arcane": ["arcane", "void"], "holy": ["holy"], "shield": ["holy", "ice"]},
    },
    "attach_button": {
        "element_pref": {"border_pixel": ["ice", "neutral"], "ui_button_hover": ["ice", "lightning"], "ui_button_click_spark": ["lightning", "holy"]},
        "target_params": {"label": "GO", "width": 96, "height": 64},
    },
    "attach_text": {
        "element_pref": {"text_typewriter": ["holy", "arcane"], "text_shake": ["blood", "fire"]},
        "target_params": {"text": "READY", "width": 128, "height": 64},
    },
    "attach_sprite": {
        "element_pref": {"attach_shield": ["holy", "ice"], "attach_enchant": ["fire", "ice"], "attach_aura": ["holy", "arcane"]},
        "target_params": {"width": 96, "height": 96, "motion": {"amp_y": 3.0, "speed": 0.5}},
    },
    # ---- P2 新场景
    "text_battle_banner": {
        "element_pref": {
            "text_outline": ["holy", "void", "neutral"],
            "text_outer_glow": ["holy", "arcane", "neon"],
            "text_typewriter": ["holy", "arcane", "ice"],
            "text_damage_pop": ["blood", "fire"],
        },
        "target_params": {"text": "CRIT 999", "width": 176, "height": 64},
    },
    "panel_open_confirm": {
        "element_pref": {"ui_panel_open": ["neutral", "arcane", "ice"], "border_ornate": ["holy", "arcane", "neutral"], "ui_button_hover": ["ice", "lightning"]},
        "target_params": {"title": "QUEST", "width": 128, "height": 96},
    },
    "radial_cooldown_cast": {
        "element_pref": {"ui_cooldown_radial": ["ice", "arcane", "neon"], "ui_cooldown_sweep": ["ice", "arcane", "holy"], "ui_button_click_spark": ["lightning", "holy"]},
        "target_params": {"label": "CAST", "width": 96, "height": 64, "blue": True},
    },
    "screen_glitch_hit": {
        "element_pref": {"screen_chromatic": ["neon", "ice", "arcane"], "pixel_scanline": ["neon", "arcane", "ice"], "screen_dissolve": ["void", "poison", "neon"], "screen_vignette": ["void", "arcane", "blood"]},
        "target_params": {"width": 128, "height": 96},
    },
    "vfx_frost_lightning_chain": {
        "element_pref": {"ice": ["ice", "frost"], "lightning": ["lightning", "volt"], "shockwave": ["ice", "arcane", "earth"], "smoke": ["ice", "wind", "earth"]},
    },
    # ---- P4 新场景
    "env_shrine_beam": {
        "element_pref": {"env_light_ray": ["holy", "arcane", "ice"], "env_ambient_motes": ["holy", "arcane", "wind"]},
        "target_params": {"width": 128, "height": 96},
    },
    "sprite_guardian_trail": {
        "element_pref": {"attach_shield": ["holy", "ice"], "attach_enchant": ["fire", "ice"], "attach_trail": ["arcane", "ice"], "pixel_palette_cycle": ["arcane", "neon"]},
        "target_params": {"width": 96, "height": 96, "motion": {"amp_y": 2.0, "speed": 0.5}},
    },
    "boss_telegraph_warning": {
        "element_pref": {"boss_telegraph": ["fire", "void"], "lightning": ["lightning", "volt"], "shockwave": ["fire", "earth"], "spark": ["fire", "lightning"]},
    },
    "shooter_laser_volley": {
        "element_pref": {"laser": ["neon", "fire"], "projectile": ["fire", "neon"], "impact": ["fire", "holy"], "spark": ["fire", "lightning"]},
    },
    "ui_bar_status_alert": {
        "element_pref": {"ui_bar_fill": ["blood", "fire"], "border_rarity": ["holy", "arcane"], "border_pixel": ["blood", "fire"]},
        "target_params": {"width": 128, "height": 64, "progress": 0.35, "blue": True},
    },
}


def _pick_comp_asset(selected: list[dict], family: str, *, element_pref: list[str] | None = None, target: str | None = None) -> dict | None:
    pool = [r for r in selected if r["family"] == family]
    if target:
        tpool = [r for r in pool if r["meta"].get("target") == target]
        if tpool:
            pool = tpool
    if not pool:
        return None

    def rank(r: dict) -> tuple:
        el = r["element"]
        ep = element_pref.index(el) if (element_pref and el in element_pref) else (len(element_pref) if element_pref else 0)
        # 优先非 hero（64 画布，组合更轻），再按信息量
        return (ep, 1 if r["hero"] else 0, -float(r.get("score") or 0.0), r["id"])

    pool.sort(key=rank)
    return pool[0]


def build_scenario_compositions(selected: list[dict], root: Path) -> dict[str, dict]:
    """为 SCENARIOS 生成可复用的组合 recipe：声明可替换资产 slots + 默认值 + 图层/修改器。"""
    comp_dir = ensure_dir(root / "compositions")
    out: dict[str, dict] = {}
    for sid, sc in SCENARIOS.items():
        cid = sc.get("composite_id") or f"combo_{sid}"
        hints = COMPOSITION_HINTS.get(sid, {})
        el_prefs = hints.get("element_pref") or {}
        if sc.get("target_kind"):
            target_kind = sc["target_kind"]
            want_target = sc.get("target")
            layers: list[dict] = []
            slots: dict[str, dict] = {}
            chosen: list[dict] = []
            for lp in sc.get("layers") or []:
                fam = lp.get("asset_family") or lp.get("family")
                rec = _pick_comp_asset(selected, fam, element_pref=el_prefs.get(fam), target=want_target)
                if rec is None:
                    continue
                sname = lp.get("slot") or fam
                slots[sname] = {
                    "type": "asset",
                    "default": rec["id"],
                    "accepts_families": [fam],
                    "accepts_slots": list(rec["meta"].get("compatible_slots") or []),
                    "target": want_target,
                    "intent": f"{FAMILIES[fam]['zh']}（挂到 {target_kind}）",
                }
                layer = {
                    "slot": sname,
                    "attach_mode": lp.get("attach_mode") or rec["meta"]["attach_mode"],
                    "blend": lp.get("blend") or rec["meta"]["blend_mode"],
                    "opacity": float(lp.get("opacity", 1.0)),
                }
                if layer["attach_mode"] == "event" and lp.get("offset_frames") is not None:
                    layer["params"] = {"event_frame": int(lp["offset_frames"])}
                layers.append(layer)
                chosen.append(rec)
            if not layers:
                continue
            comp_frames = int(sc.get("frames") or max(int(r["meta"]["frames"]) for r in chosen))
            comp_frames = max(16, min(24, comp_frames))
            comp = {
                "id": cid,
                "name": sc["zh"],
                "scenario": sid,
                "kind": "ui" if target_kind in ("button", "bar", "panel", "text") else ("screen" if target_kind == "screen" else "glow"),
                "domain": "vfx",
                "mode": "attach",
                "target": want_target,
                "target_kind": target_kind,
                "description": sc.get("brief", ""),
                "usage": f'compose_effect(recipe_id="{cid}") 或 compose_effect(recipe_id="{cid}", slots={{"{next(iter(slots))}": "<同族资产id>"}})',
                "slots": slots,
                "layers": layers,
                "composition": {
                    "target_params": hints.get("target_params") or {},
                    "frames": comp_frames,
                    "fps": 24.0,
                    "modifiers": sc.get("modifiers") or [],
                },
                "default_assets": [r["id"] for r in chosen],
            }
        else:
            layers = []
            slots = {}
            chosen = []
            for fam in sc.get("families") or []:
                rec = _pick_comp_asset(selected, fam, element_pref=el_prefs.get(fam))
                if rec is None:
                    continue
                sname = fam
                slots[sname] = {
                    "type": "asset",
                    "default": rec["id"],
                    "accepts_families": [fam],
                    "accepts_slots": list(rec["meta"].get("compatible_slots") or []),
                    "intent": f"{FAMILIES[fam]['zh']}层（slot={sname}）",
                }
                layers.append(
                    {
                        "slot": sname,
                        "blend": rec["meta"]["blend_mode"],
                        "opacity": 1.0,
                        "anchor": "center",
                        "target_anchor": "center",
                        "loop": True,
                    }
                )
                chosen.append(rec)
            if not layers:
                continue
            cw = max(int(r["meta"]["dimensions"]["canvas"]["width"]) for r in chosen)
            ch = max(int(r["meta"]["dimensions"]["canvas"]["height"]) for r in chosen)
            comp_frames = int(sc.get("frames") or max(int(r["meta"]["frames"]) for r in chosen))
            comp_frames = max(16, min(24, comp_frames))
            comp = {
                "id": cid,
                "name": sc["zh"],
                "scenario": sid,
                "kind": "composite",
                "domain": "vfx",
                "target": sc.get("target") or "environment",
                "description": sc.get("brief", ""),
                "usage": f'compose_effect(recipe_id="{cid}") 或 compose_effect(recipe_id="{cid}", slots={{"{next(iter(slots))}": "<同族资产id>"}})',
                "slots": slots,
                "layers": layers,
                "composition": {
                    "canvas": {"width": cw, "height": ch},
                    "frames": comp_frames,
                    "fps": 24.0,
                    "modifiers": sc.get("modifiers") or [],
                },
                "default_assets": [r["id"] for r in chosen],
            }
        (comp_dir / f"{cid}.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        out[cid] = comp
    return out


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compute_compat(selected: list[dict], all_metas: dict[str, dict]) -> dict[str, list[str]]:
    """为每个资产计算兼容资产（同族互补 + slot 互补），仅引用最终 100。"""
    by_family: dict[str, list[str]] = defaultdict(list)
    by_slot: dict[str, list[str]] = defaultdict(list)
    for rec in selected:
        aid = rec["id"]
        by_family[rec["family"]].append(aid)
        for s in rec["meta"]["compatible_slots"]:
            by_slot[s].append(aid)
    out: dict[str, list[str]] = {}
    for rec in selected:
        aid = rec["id"]
        fam = rec["family"]
        cands: list[str] = []
        for cf in FAMILIES[fam].get("complements", []):
            cands.extend(by_family.get(cf, []))
        if len(cands) < 4:
            for s in rec["meta"]["compatible_slots"]:
                cands.extend(by_slot.get(s, []))
        seen: list[str] = []
        for x in cands:
            if x != aid and x not in seen:
                seen.append(x)
        out[aid] = seen[:6]
    return out


def _build_examples(rec: dict, compat: list[str]) -> list[dict]:
    aid = rec["id"]
    typ = rec["type"]
    fam = rec["family"]
    if typ == "overlay":
        tgt = rec["meta"]["target"]
        attach = rec["meta"]["attach_mode"]
        ex = [
            {
                "title": f"挂载到 {tgt}（{attach}）",
                "usage": f'apply_attach(asset_id="{aid}", target={{type:"{tgt}"}}, params={{attach_scale:1.0, attach_opacity:0.9}})',
                "target": tgt,
                "attach_mode": attach,
                "params": {"attach_scale": 1.0, "attach_opacity": 0.9, "attach_offset_x": 0, "attach_offset_y": 0},
            },
            {
                "title": "组合 + 加强",
                "usage": f'render_effect(asset_id="{aid}", modifiers=[{{"type":"glow","strength":0.4,"radius":2}}])',
                "modifiers": [{"type": "glow", "strength": 0.4, "radius": 2}],
                "compatible_assets": compat[:3],
            },
        ]
    elif typ == "art":
        ex = [
            {
                "title": "UI 组合（图标+边框/按钮）",
                "usage": f'compose_effect(asset_ids=["{aid}"] + compatible, domain="art", canvas=64)',
                "assets": [aid] + compat[:2],
                "slots": {"icon": aid},
            },
            {
                "title": "导出精灵图",
                "usage": f'export_asset(asset_id="{aid}", format="zip")',
                "modifiers": [],
            },
        ]
    else:
        ex = [
            {
                "title": "直接渲染 + 加强",
                "usage": f'render_effect(asset_id="{aid}", modifiers=[{{"type":"intensity","value":1.15}},{{"type":"glow","strength":0.5,"radius":2}}])',
                "modifiers": [{"type": "intensity", "value": 1.15}, {"type": "glow", "strength": 0.5, "radius": 2}],
            },
            {
                "title": "拼接组合（火焰+烟雾+火花）",
                "usage": f'compose_effect(asset_ids=["{aid}"] + compatible, blend_mode="add")',
                "assets": [aid] + compat[:2],
                "slots": {fam: aid},
            },
        ]
    return ex


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _make_packs(selected: list[dict], root: Path, n_packs: int) -> list[dict]:
    """把交付资产按类型/族/元素顺序切成均衡套件（每包 10-11 个），供 300 套件分发。"""
    ordered = sorted(selected, key=lambda r: (r["type"], r["family"], r["element"], r["id"]))
    total = len(ordered)
    if total == 0:
        return []
    n_packs = max(1, min(int(n_packs), total))
    q, rem = divmod(total, n_packs)
    packs: list[dict] = []
    pos = 0
    for pi in range(n_packs):
        size = q + (1 if pi < rem else 0)
        chunk = ordered[pos:pos + size]
        pos += size
        fam_counts = Counter(r["family"] for r in chunk)
        top_fam = fam_counts.most_common(1)[0][0]
        typ = Counter(r["type"] for r in chunk).most_common(1)[0][0]
        packs.append(
            {
                "id": f"pack_{pi + 1:03d}",
                "name": f"{FAMILIES[top_fam]['zh']}·套件 {pi + 1:03d}",
                "type": typ,
                "family": top_fam,
                "families": sorted(fam_counts),
                "asset_count": len(chunk),
                "hero_count": sum(1 for r in chunk if r["hero"]),
                "assets": [r["id"] for r in chunk],
                "bytes": sum(_dir_bytes(root / "assets" / r["id"]) for r in chunk),
            }
        )
    pd = ensure_dir(root / "packs")
    (pd / "packs.json").write_text(
        json.dumps({"generated_at": _now(), "pack_total": len(packs), "asset_total": total, "packs": packs}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return packs


def _packaging_plan(selected: list[dict], root: Path, packs: list[dict], stage: str) -> dict:
    """计算全量资产包体积；全量资产通过 Release 发布，仓库只保留生成代码、配方、样例与预览。"""
    assets_size = _dir_bytes(root / "assets")
    preview_only_bytes = sum(
        sum((root / "assets" / r["id"] / fn).stat().st_size for fn in ("preview.png", "asset.json") if (root / "assets" / r["id"] / fn).exists())
        for r in selected
    )
    shared_bytes = _dir_bytes(root / "previews") + _dir_bytes(root / "schema") + _dir_bytes(root / "compositions") + _dir_bytes(root / "packs")
    manifest_bytes = (root / "manifest.json").stat().st_size if (root / "manifest.json").exists() else 0
    full_bytes = assets_size + preview_only_bytes + shared_bytes + manifest_bytes
    plan = {
        "generated_at": _now(),
        "stage": STAGE_CFG[stage]["label"],
        "packages": {
            "full": {
                "asset_count": len(selected),
                "content": "全量资产（frames、spritesheet、preview、audio、asset.json、recipe）+ 预览/组合/套件/schema/manifest",
                "assets_bytes": assets_size,
                "assets_mb": round(assets_size / 1024 / 1024, 2),
                "total_bytes": full_bytes,
                "total_mb": round(full_bytes / 1024 / 1024, 2),
            },
        },
        "pack_total": len(packs),
        "advice": [
            "仓库内保留生成代码、配方、样例与预览；全量资产由 pipeline 在本地生成。",
            "全量资产包可打成 zip 上传 GitHub Release 供直接下载，也可让使用者本地重新生成。",
        ],
    }
    (ensure_dir(root / "reports") / "packaging-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan


def _archive_stage_reports(rep_dir: Path, stage: str) -> None:
    """把当前阶段报告归档到 reports/archive/{stage}-*，便于 P3/P4 历史对照。"""
    arch = ensure_dir(rep_dir / "archive")
    for fn in ("generation-report.json", "quality-report.json", "dedup-report.json"):
        src = rep_dir / fn
        if src.exists():
            (arch / f"{stage}-{fn}").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    led = rep_dir / "candidates-ledger.json"
    if led.exists():
        (arch / f"{stage}-candidates-ledger.json").write_text(led.read_text(encoding="utf-8"), encoding="utf-8")
    man = FACTORY_V2_DIR / "manifest.json"
    if man.exists():
        (arch / f"{stage}-manifest.json").write_text(man.read_text(encoding="utf-8"), encoding="utf-8")


def build_pilot(stage: str = "p4") -> dict:
    if stage not in STAGE_CFG:
        raise ValueError(f"unknown stage: {stage} (expected p2/p3/p4)")
    cfg = STAGE_CFG[stage]
    total = STAGE_TOTALS[stage]
    quotas = STAGE_QUOTAS[stage]
    root = ensure_dir(FACTORY_V2_DIR)
    staging = root / "_staging"
    if staging.exists():
        shutil.rmtree(staging)
    for sub in ("assets", "recipes", "compositions", "quarantine", "previews", "schema", "packs"):
        d = root / sub
        if d.exists():
            shutil.rmtree(d)
        ensure_dir(d)
    # reports 仅清理管线自身报告，保留 factory_v1 审计与最终报告（audit-factory-v1.* / PILOT-REPORT.md / archive）
    rep_dir = ensure_dir(root / "reports")
    for fn in ("generation-report.json", "quality-report.json", "candidates-ledger.json", "dedup-report.json", "packaging-plan.json"):
        fp = rep_dir / fn
        if fp.exists():
            fp.unlink()
    ensure_dir(staging)

    palette_map = load_palettes()
    cands = generate_candidates(stage)
    assert len(cands) == STAGE_CANDIDATE_TARGETS[stage], (len(cands), STAGE_CANDIDATE_TARGETS[stage])
    base_by_id = {c["id"]: c for c in cands if not c.get("near_of")}

    t_all = time.perf_counter()
    records: list[dict] = []

    # ---------------- 1. 渲染候选 + 指标 ----------------
    for c in cands:
        rec: dict[str, Any] = {
            "id": c["id"],
            "title": c["title"],
            "type": c["type"],
            "domain": c["domain"],
            "family": c["family"],
            "element": c["element"],
            "genres": list(c["genres"]),
            "hero": bool(c["hero"]),
            "pool": c["pool"],
            "near_of": c.get("near_of"),
            "candidate": c,
            "status": "pending",
            "reasons": [],
        }
        t0 = time.perf_counter()
        try:
            if c.get("near_of"):
                base = base_by_id[c["near_of"]]
                frames = perturb_frames(render_candidate_frames(base, palette_map))
            else:
                frames = render_candidate_frames(c, palette_map)
            render_ms = (time.perf_counter() - t0) * 1000.0

            audio_info, audio_files = prepare_audio(c)
            meta = copy.deepcopy(c["meta"])
            if c.get("meta_override"):
                for f in c["meta_override"].get("drop", []):
                    meta.pop(f, None)

            fa = analyze_frames(frames, anchor=meta.get("anchor"), target=c.get("target", "environment"))
            sheet_bytes, sheet_info = make_spritesheet(frames)
            preview_bytes = make_preview(frames)
            audio_analysis = analyze_audio(audio_files) if audio_files else {"files": [], "count": 0}
            if audio_info is not None:
                for m, a in zip(audio_info.get("files", []), audio_analysis.get("files", [])):
                    m["sha256"] = a["sha256"]
                    m["peak"] = a["peak"]
                    m["rms"] = a["rms"]
                    m["bytes"] = a["bytes"]
                shas = [a["sha256"] for a in audio_analysis["files"]]
                audio_info["unique"] = (len(set(shas)) == len(shas) == 3) if shas else False
                audio_info["signature_sha256"] = sha256_bytes("|".join(sorted(shas)).encode("utf-8")) if shas else ""
            score = info_score(fa)
            meta = finalize_meta(c, meta, fa, audio_info, sheet_info, score)
            written = write_candidate_dir(staging / c["id"], c, frames, meta, audio_files, sheet_bytes=sheet_bytes, preview_bytes=preview_bytes)

            frame_hashes = fa["frame_hashes"]
            metrics: dict[str, Any] = {
                "frames_analysis": fa,
                "audio_analysis": audio_analysis,
                "preview_sha": sha256_bytes(preview_bytes),
                "spritesheet_sha": sha256_bytes(sheet_bytes),
                "sheet_info": sheet_info,
                "info_score": score,
                "render_ms": round(render_ms, 2),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "audio_files": audio_analysis,
                "signature": frame_signature(frames, impact=int((fa.get("frames") or 0) * 0.25)),
                "frame_hashes": frame_hashes,
                "file_sizes": {
                    "frames_bytes": sum(len(b) for b in written["frame_bytes"]),
                    "total_estimate": sum(len(b) for b in written["frame_bytes"]) + len(preview_bytes) + len(sheet_bytes) + sum(len(v) for v in audio_files.values()),
                },
            }
            reasons = check_junk(metrics, domain=("art" if c["type"] == "art" else "vfx"), hero=c["hero"], meta=meta)
            if audio_analysis["count"]:
                ashas = [a["sha256"] for a in audio_analysis["files"]]
                if len(set(ashas)) != len(ashas):
                    reasons.append({"code": "E_AUDIO_DUPLICATE", "label": JUNK_REASON_LABELS["E_AUDIO_DUPLICATE"], "detail": "套内 3 个音频存在完全相同 sha256"})
            rec.update(
                {
                    "meta": meta,
                    "metrics": metrics,
                    "reasons": reasons,
                    "score": score,
                    "render_ms": metrics["render_ms"],
                    "total_ms": metrics["total_ms"],
                    "frames_count": len(frames),
                    "colors": fa.get("colors"),
                    "duplicate_frame_ratio": fa.get("duplicate_frame_ratio"),
                    "size_bytes": sum(p.stat().st_size for p in (staging / c["id"]).rglob("*") if p.is_file()),
                }
            )
        except Exception as e:  # noqa: BLE001
            rec.update(
                {
                    "meta": None,
                    "metrics": {"render_error": f"{type(e).__name__}: {e}"},
                    "reasons": [{"code": "E_UNRENDERABLE", "label": JUNK_REASON_LABELS["E_UNRENDERABLE"], "detail": f"{type(e).__name__}: {e}"}],
                    "score": 0.0,
                    "render_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            )
        records.append(rec)
    t_render = time.perf_counter() - t_all

    # ---------------- 2. 质量/去重门禁 ----------------
    def _pool_rank(pool: str) -> int:
        if pool == "core":
            return 1
        return int(pool[1])  # p2/p3/p4 及其 near_dup/stress 池

    rec_by_id = {r["id"]: r for r in records}
    accepted: list[dict] = []
    used_frames: dict[str, str] = {}
    used_audio: dict[str, str] = {}
    used_preview: dict[str, str] = {}
    used_sheets: dict[str, str] = {}

    def rebuild_sets() -> None:
        used_frames.clear(); used_audio.clear(); used_preview.clear(); used_sheets.clear()
        for a in accepted:
            aid = a["id"]
            for h in a["metrics"]["frame_hashes"]:
                used_frames[h] = aid
            for f in a["metrics"]["audio_analysis"].get("files", []):
                used_audio[f["sha256"]] = aid
            used_preview[a["metrics"]["preview_sha"]] = aid
            used_sheets[a["metrics"]["spritesheet_sha"]] = aid

    for rec in records:
        if rec["reasons"]:
            rec["status"] = "quarantined"
            continue
        # 近似变体母本若未通过门禁，副本不进入交付/后备（合并到母本的合并目标或隔离）
        if rec["pool"].endswith("near_dup") and rec.get("near_of"):
            base = rec_by_id.get(rec["near_of"])
            if base is not None and base["status"] != "accepted":
                if base["status"] == "merged" and base.get("merged_into"):
                    rec["status"] = "merged"
                    rec["merged_into"] = base["merged_into"]
                    rec["reasons"] = [{
                        "code": "E_NEAR_DUPLICATE",
                        "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                        "detail": f"近似变体母本 {base['id']} 已被合并到 {base['merged_into']}，副本随之合并",
                    }]
                else:
                    rec["status"] = "quarantined"
                    rec["reasons"] = [{
                        "code": "E_NEAR_DUPLICATE",
                        "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                        "detail": f"近似变体母本 {base['id']} 未通过门禁（{base['status']}），副本不交付",
                    }]
                continue
            if base is not None and base["status"] == "accepted":
                sim = asset_similarity(rec["metrics"]["signature"], base["metrics"]["signature"])
                rec["status"] = "merged"
                rec["merged_into"] = base["id"]
                rec["reasons"] = [{
                    "code": "E_NEAR_DUPLICATE",
                    "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                    "detail": f"与 {base['id']} 近似重复（dHash 汉明 {sim['min_hamming']}，SSIM {sim['max_ssim']}）；保留已通过母本 {base['id']}",
                }]
                continue
        m = rec["metrics"]
        dup_reasons: list[dict] = []
        hit = next((used_frames[h] for h in m["frame_hashes"] if h in used_frames), None)
        if hit:
            dup_reasons.append({"code": "E_FRAME_EXACT_DUP", "label": JUNK_REASON_LABELS["E_FRAME_EXACT_DUP"], "detail": f"与 {hit} 存在完全相同帧（sha256）"})
        ahit = next((used_audio[f["sha256"]] for f in m["audio_analysis"].get("files", []) if f["sha256"] in used_audio), None)
        if ahit:
            dup_reasons.append({"code": "E_AUDIO_DUPLICATE", "label": JUNK_REASON_LABELS["E_AUDIO_DUPLICATE"], "detail": f"音频 sha256 与 {ahit} 复用"})
        if m["preview_sha"] in used_preview:
            dup_reasons.append({"code": "E_PREVIEW_EXACT_DUP", "label": JUNK_REASON_LABELS["E_PREVIEW_EXACT_DUP"], "detail": f"preview 与 {used_preview[m['preview_sha']]} 完全相同"})
        if m["spritesheet_sha"] in used_sheets:
            dup_reasons.append({"code": "E_PREVIEW_EXACT_DUP", "label": JUNK_REASON_LABELS["E_PREVIEW_EXACT_DUP"], "detail": f"spritesheet 与 {used_sheets[m['spritesheet_sha']]} 完全相同"})
        if dup_reasons:
            rec["status"] = "merged"
            rec["reasons"] = dup_reasons
            rec["merged_into"] = dup_reasons[0]["detail"]
            continue
        # 近似重复：dHash 汉明 ≤5 且 SSIM ≥0.97，或 SSIM ≥0.98（扫描全部已通过项，避免替换后仍与其它项近似）
        near_hits: list[tuple[dict, dict]] = []
        for other in accepted:
            sim = asset_similarity(m["signature"], other["metrics"]["signature"])
            if sim["near_dup"]:
                near_hits.append((other, sim))
        if near_hits:
            # 仅保护往届阶段（rank 更小）的已通过资产；同阶段允许按信息量高低替换（与 P2 行为一致）
            protected_hits = [(o, s) for o, s in near_hits if _pool_rank(o["pool"]) < _pool_rank(rec["pool"])]
            if protected_hits:
                # 往届已交付资产受保护：新候选直接合并，不替换旧资产（保证 P1/P2/P3 已交付 ID/像素不变）
                other, near_detail = protected_hits[0]
                rec["status"] = "merged"
                rec["merged_into"] = other["id"]
                rec["reasons"] = [
                    {
                        "code": "E_NEAR_DUPLICATE",
                        "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                        "detail": f"与已交付资产 {other['id']} 近似重复（dHash 汉明 {near_detail['min_hamming']}，SSIM {near_detail['max_ssim']}）；保留已交付资产 {other['id']}",
                    }
                ]
                continue
            best_other, best_sim = max(near_hits, key=lambda x: (x[0]["score"], x[0]["id"]))
            if rec["score"] > best_other["score"] + 1e-9:
                # 同阶段候选：保留信息量最高者，合并所有近似命中项
                for old, sim in near_hits:
                    old["status"] = "merged"
                    old["merged_into"] = rec["id"]
                    old["reasons"] = [
                        {
                            "code": "E_NEAR_DUPLICATE",
                            "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                            "detail": f"与 {rec['id']} 近似重复（dHash 汉明 {sim['min_hamming']}，SSIM {sim['max_ssim']}）；保留信息量更高者 {rec['id']}（{rec['score']} > {old['score']}）",
                        }
                    ]
                    accepted.remove(old)
                accepted.append(rec)
                rebuild_sets()
            else:
                rec["status"] = "merged"
                rec["merged_into"] = best_other["id"]
                rec["reasons"] = [
                    {
                        "code": "E_NEAR_DUPLICATE",
                        "label": JUNK_REASON_LABELS["E_NEAR_DUPLICATE"],
                        "detail": f"与 {best_other['id']} 近似重复（dHash 汉明 {best_sim['min_hamming']}，SSIM {best_sim['max_ssim']}）；保留信息量更高者 {best_other['id']}（{best_other['score']} >= {rec['score']}）",
                    }
                ]
            continue
        rec["status"] = "accepted"
        accepted.append(rec)
        for h in m["frame_hashes"]:
            used_frames[h] = rec["id"]
        for f in m["audio_analysis"].get("files", []):
            used_audio[f["sha256"]] = rec["id"]
        used_preview[m["preview_sha"]] = rec["id"]
        used_sheets[m["spritesheet_sha"]] = rec["id"]

    # ---------------- 3. 精选（分层覆盖 + 类型配额 + 往届阶段保留） ----------------
    if len(accepted) < total:
        raise RuntimeError(f"通过门禁的唯一候选只有 {len(accepted)} < {total}（{cfg['label']}），需要扩充候选池")

    acc_by_type = {t: [r for r in accepted if r["type"] == t] for t in ("vfx", "overlay", "art")}
    selected: list[dict] = []
    sel_ids: set[str] = set()

    def take(rec: dict) -> bool:
        if len(selected) < total and rec["id"] not in sel_ids:
            rec["status"] = "selected"
            selected.append(rec)
            sel_ids.add(rec["id"])
            return True
        return False

    # 1) 往届核心池全部保留：确保已交付的 P1/P2/P3 资产 ID 与像素不变
    prior_pools = {"p2": ("core",), "p3": ("core", "p2"), "p4": ("core", "p2", "p3")}[stage]
    prior_core = [r for r in accepted if r["pool"] in prior_pools]
    for rec in sorted(prior_core, key=lambda r: (r["type"], r["family"], r["id"])):
        take(rec)
    # 2) 每个已通过的族至少 1 个（P2 新族至少 2 个）
    for fam in NEW_OVERLAY_FAMILIES:
        pool = sorted([r for r in accepted if r["family"] == fam and r["id"] not in sel_ids], key=lambda r: (-r["score"], r["id"]))
        for rec in pool[:2]:
            take(rec)
    covered = {r["family"] for r in selected}
    for fam in sorted({r["family"] for r in accepted} - covered):
        best = next((r for r in sorted(accepted, key=lambda x: (-x["score"], x["id"])) if r["family"] == fam and r["id"] not in sel_ids), None)
        if best:
            take(best)
    # 3) 类型配额内按 hero 优先 + 信息量补齐（配额见 STAGE_QUOTAS）
    for typ in ("vfx", "overlay", "art"):
        quota = int(quotas.get(typ, 0))
        cur = sum(1 for r in selected if r["type"] == typ)
        ordered = sorted([r for r in acc_by_type[typ] if r["id"] not in sel_ids], key=lambda r: (0 if r["hero"] else 1, -r["score"], r["id"]))
        for rec in ordered:
            if cur >= quota or len(selected) >= total:
                break
            if take(rec):
                cur += 1
    # 4) 若某类通过数不足配额，从其余候选按 hero/信息量补齐到目标总量
    if len(selected) < total:
        rest = sorted([r for r in accepted if r["id"] not in sel_ids], key=lambda r: (0 if r["hero"] else 1, -r["score"], r["id"]))
        for rec in rest:
            if len(selected) >= total:
                break
            take(rec)
    # 5) 剩余通过门禁的候选进入后备（reserve），不静默丢弃
    for rec in accepted:
        if rec["id"] not in sel_ids:
            rec["status"] = "reserve"
            rec["reasons"] = [{
                "code": "E_OVER_QUOTA",
                "label": JUNK_REASON_LABELS["E_OVER_QUOTA"],
                "detail": f"通过门禁但超出 {cfg['label']} 配额（vfx {quotas['vfx']} / overlay {quotas['overlay']} / art {quotas['art']}），信息量 {rec['score']}",
            }]
    # 确保顺序稳定：按 family/genre 排序输出 manifest
    selected.sort(key=lambda r: (r["type"], r["family"], r["id"]))

    # ---------------- 4. 终稿元数据（兼容关系 / 示例） ----------------
    compat_map = _compute_compat(selected, {r["id"]: r["meta"] for r in selected})
    for rec in selected:
        meta = rec["meta"]
        compat = compat_map[rec["id"]]
        meta["compatible_assets"] = compat
        meta["examples"] = _build_examples(rec, compat)
        errs = validate_asset_metadata(meta)
        if errs:
            raise RuntimeError(f"最终元数据校验失败 {rec['id']}: {errs[:4]}")
        rec["meta_errors"] = []
        # 更新 staging 内 asset.json
        (staging / rec["id"] / "asset.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # ---------------- 4.5 组合 recipe（6 场景：3 VFX 拼接 + 3 挂载） ----------------
    compositions = build_scenario_compositions(selected, root)

    # ---------------- 5. 落盘：assets / recipes / quarantine ----------------
    for rec in selected:
        src = staging / rec["id"]
        dst = root / "assets" / rec["id"]
        if dst.exists():
            shutil.rmtree(dst)
        shutil.move(str(src), str(dst))
        (root / "recipes" / f"{rec['id']}.json").write_text(json.dumps(rec["candidate"]["recipe"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    packs = _make_packs(selected, root, cfg["packs"])

    for rec in records:
        src = staging / rec["id"]
        if rec["status"] in ("quarantined", "merged"):
            qdir = ensure_dir(root / "quarantine" / rec["id"])
            if src.exists():
                for item in src.iterdir():
                    target = qdir / item.name
                    if item.is_dir():
                        if target.exists():
                            shutil.rmtree(target)
                        shutil.move(str(item), str(target))
                    else:
                        if target.exists():
                            target.unlink()
                        shutil.move(str(item), str(target))
            rec_record = {
                "id": rec["id"],
                "title": rec["title"],
                "type": rec["type"],
                "family": rec["family"],
                "pool": rec["pool"],
                "status": rec["status"],
                "reasons": rec["reasons"],
                "merged_into": rec.get("merged_into"),
                "score": rec["score"],
                "metrics_summary": {
                    "frames": (rec.get("metrics") or {}).get("frames_analysis", {}).get("frames"),
                    "duplicate_frame_ratio": rec.get("duplicate_frame_ratio"),
                    "colors": rec.get("colors"),
                    "mean_coverage": (rec.get("metrics") or {}).get("frames_analysis", {}).get("mean_coverage"),
                    "border_touch_pixels_max": (rec.get("metrics") or {}).get("frames_analysis", {}).get("border_touch_pixels_max"),
                    "anchor_drift": (rec.get("metrics") or {}).get("frames_analysis", {}).get("anchor_drift"),
                },
            }
            (qdir / "reasons.json").write_text(json.dumps(rec_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if src.exists():
            shutil.rmtree(src, ignore_errors=True)

    # ---------------- 6. 汇总统计与报告 ----------------
    final_metas = {r["id"]: r["meta"] for r in selected}
    # 全量唯一性复核
    all_frames = []
    all_audio = []
    all_preview = []
    all_sheets = []
    for r in selected:
        m = r["metrics"]
        all_frames += m["frame_hashes"]
        all_audio += [f["sha256"] for f in m["audio_analysis"].get("files", [])]
        all_preview.append(m["preview_sha"])
        all_sheets.append(m["spritesheet_sha"])
    exact_dups = {
        "frames": len(all_frames) - len(set(all_frames)),
        "audio": len(all_audio) - len(set(all_audio)),
        "preview": len(all_preview) - len(set(all_preview)),
        "spritesheet": len(all_sheets) - len(set(all_sheets)),
    }
    vfx_like = [r for r in selected if r["type"] in ("vfx", "overlay")]
    audio_ok_assets = 0
    for r in vfx_like:
        ashas = [f["sha256"] for f in r["metrics"]["audio_analysis"].get("files", [])]
        if len(ashas) == 3 and len(set(ashas)) == 3 and all(all_audio.count(h) == 1 for h in ashas):
            audio_ok_assets += 1
    # 近似重复对（全量复核，内联加速，语义与 asset_similarity 一致）
    near_pairs, total_pairs = count_near_pairs([r["metrics"]["signature"] for r in selected])
    near_rate = round(near_pairs / max(1, total_pairs) * 100.0, 3)
    frame_total = len(all_frames)
    frame_unique = len(set(all_frames))
    unique_frame_rate = round(frame_unique / max(1, frame_total) * 100.0, 3)
    legacy_templates = {"LICENSE.txt", "README.txt", "README-GODOT.txt"}
    template_files_in_delivery = sum(1 for p in (root / "assets").rglob("*") if p.is_file() and p.name in legacy_templates)

    dup_ratios = [float(r["metrics"]["frames_analysis"].get("duplicate_frame_ratio") or 0.0) for r in selected]
    colors = [int(r["metrics"]["frames_analysis"].get("colors") or 0) for r in selected]
    coverages = [float(r["metrics"]["frames_analysis"].get("mean_coverage") or 0.0) for r in selected]
    render_ms = [float(r["render_ms"]) for r in records]
    asset_ms = [float(r["total_ms"]) for r in selected]
    total_size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    assets_size = sum(p.stat().st_size for p in (root / "assets").rglob("*") if p.is_file())

    # 元数据完整率 / schema 通过率
    required_keys = ["id", "name", "type", "genres", "effect_family", "element", "style", "dimensions", "frames", "anchor", "blend_mode", "target", "attach_mode", "params", "compatible_slots", "compatible_assets", "examples", "license"]
    complete = 0
    schema_pass = 0
    for aid, meta in final_metas.items():
        ok = True
        for k in required_keys:
            v = meta.get(k)
            if v is None or v == "" or v == [] or v == {}:
                ok = False
                break
        if ok and meta.get("type") in ("vfx", "overlay") and not (meta.get("audio") and meta["audio"].get("files")):
            ok = False
        if ok:
            complete += 1
        if not validate_asset_metadata(meta):
            schema_pass += 1

    fam_counts = Counter(r["family"] for r in selected)
    genre_counts = dict(Counter(g for r in selected for g in r["meta"]["genres"]))
    type_counts = Counter(r["type"] for r in selected)
    hero_count = sum(1 for r in selected if r["hero"])
    hero_dims = sorted({(r["meta"]["dimensions"]["canvas"]["width"], r["meta"]["dimensions"]["canvas"]["height"]) for r in selected if r["hero"]})
    vfx_frames_range = [min(r["frames_count"] for r in selected if r["type"] in ("vfx", "overlay")), max(r["frames_count"] for r in selected if r["type"] in ("vfx", "overlay"))]
    art_frames_range = [min(r["frames_count"] for r in selected if r["type"] == "art"), max(r["frames_count"] for r in selected if r["type"] == "art")]
    min_vfx_dim = min(min(r["meta"]["dimensions"]["canvas"]["width"], r["meta"]["dimensions"]["canvas"]["height"]) for r in selected if r["type"] in ("vfx", "overlay"))
    min_art_dim = min(min(r["meta"]["dimensions"]["canvas"]["width"], r["meta"]["dimensions"]["canvas"]["height"]) for r in selected if r["type"] == "art")

    ledger = []
    for rec in records:
        ledger.append(
            {
                "id": rec["id"],
                "type": rec["type"],
                "family": rec["family"],
                "pool": rec["pool"],
                "status": rec["status"],
                "score": rec["score"],
                "merged_into": rec.get("merged_into"),
                "reasons": rec["reasons"],
                "render_ms": rec.get("render_ms"),
                "frames": rec.get("frames_count"),
                "colors": rec.get("colors"),
                "duplicate_frame_ratio": rec.get("duplicate_frame_ratio"),
                "size_bytes": rec.get("size_bytes"),
                "meta": rec.get("meta"),
            }
        )
    # 精简 ledger 文件：meta 可过大，写摘要版 + 完整版分开
    ledger_summary = [{k: v for k, v in item.items() if k != "meta"} for item in ledger]
    rejected_items = [r for r in records if r["status"] in ("quarantined", "merged")]
    reason_dist = summarize_reasons(rejected_items)
    quarantine_reason_dist = summarize_reasons([r for r in records if r["status"] == "quarantined"])
    status_counts = Counter(r["status"] for r in records)
    pool_counts = Counter(r["pool"] for r in records)

    overlay_target_counts = dict(Counter(r["meta"]["target"] for r in selected if r["type"] == "overlay"))
    core_candidates = CORE_VFX + CORE_ART + CORE_OVERLAY + sum(pool_counts.get(p, 0) for p in ("p2", "p3", "p4"))
    near_candidates = sum(v for k, v in pool_counts.items() if "near_dup" in k)
    stress_candidates = sum(v for k, v in pool_counts.items() if "stress" in k)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "expansion_version": EXPANSION_VERSION,
        "generated_at": _now(),
        "stage": cfg["label"],
        "pilot": {
            "stage": cfg["label"],
            "total": len(selected),
            "target_total": total,
            "candidate_total": len(records),
            "core_candidates": core_candidates,
            "near_dup_candidates": near_candidates,
            "stress_candidates": stress_candidates,
            "quotas": dict(quotas),
            "prior_pools_preserved": len(prior_core),
            "status_counts": dict(status_counts),
            "pool_counts": dict(pool_counts),
            "type_counts": dict(type_counts),
            "vfx_like_total": type_counts.get("vfx", 0) + type_counts.get("overlay", 0),
            "overlay_total": type_counts.get("overlay", 0),
            "hero_total": hero_count,
            "hero_dimensions": [{"width": w, "height": h} for w, h in hero_dims],
            "pack_total": len(packs),
        },
        "packs": [
            {"id": pk["id"], "name": pk["name"], "type": pk["type"], "family": pk["family"], "asset_count": pk["asset_count"], "hero_count": pk["hero_count"], "bytes": pk["bytes"]}
            for pk in packs
        ],
        "scale_plan": scale_plan(),
        "compositions": [
            {
                "id": comp["id"],
                "name": comp["name"],
                "scenario": comp["scenario"],
                "mode": comp.get("mode", "compose"),
                "target_kind": comp.get("target_kind"),
                "slots": {k: v.get("default") for k, v in comp["slots"].items()},
                "path": f"compositions/{comp['id']}.json",
            }
            for comp in compositions.values()
        ],
        "asset_ids": [r["id"] for r in selected],
        "assets": [
            {
                "id": r["id"],
                "title": r["title"],
                "type": r["type"],
                "kind": r["meta"]["kind"],
                "effect_family": r["family"],
                "element": r["element"],
                "palette": r["meta"]["palette"],
                "style": r["meta"]["style"],
                "genres": r["meta"]["genres"],
                "dimensions": r["meta"]["dimensions"],
                "frames": r["meta"]["frames"],
                "fps": r["meta"]["fps"],
                "hero": r["meta"]["hero"],
                "target": r["meta"]["target"],
                "attach_mode": r["meta"]["attach_mode"],
                "blend_mode": r["meta"]["blend_mode"],
                "colors": r["meta"]["quality"]["colors"],
                "duplicate_frame_ratio": r["meta"]["quality"]["duplicate_frame_ratio"],
                "info_score": r["meta"]["quality"]["info_score"],
                "audio_unique": bool(r["meta"].get("audio", {}).get("unique")) if r["meta"].get("audio") else None,
                "compatible_assets": r["meta"]["compatible_assets"],
                "path": f"assets/{r['id']}",
            }
            for r in selected
        ],
        "coverage": {
            "genres": sorted(genre_counts.keys()),
            "genre_counts": genre_counts,
            "families": sorted(fam_counts.keys()),
            "family_counts": dict(sorted(fam_counts.items())),
            "family_total": len(fam_counts),
            "genre_total": len([g for g in genre_counts if genre_counts[g] > 0]),
            "types": dict(type_counts),
            "overlay_targets": overlay_target_counts,
            "hero_total": hero_count,
        },
        "thresholds": THRESHOLDS,
        "schema": "schema/asset.schema.json",
    }

    wall_now = time.perf_counter() - t_all
    avg_asset_bytes = assets_size / max(1, len(selected))

    def _ms_stats(vals: list[float]) -> dict:
        if not vals:
            return {"mean": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0}
        sv = sorted(vals)
        return {
            "mean": round(statistics.mean(vals), 2),
            "median": round(statistics.median(vals), 2),
            "p95": round(sv[max(0, int(len(sv) * 0.95) - 1)], 2),
            "max": round(max(vals), 2),
        }

    by_type_ms = {typ: _ms_stats([float(r["total_ms"]) for r in selected if r["type"] == typ]) for typ in ("vfx", "overlay", "art")}
    full_est = {
        "target_assets": 3240,
        "basis_stage": cfg["label"],
        "target_achieved": stage == "p4",
        "candidates_per_asset": round(len(records) / max(1, len(selected)), 3),
        "estimated_candidates": round(len(records) / max(1, len(selected)) * 3240),
        "avg_asset_kb": round(avg_asset_bytes / 1024, 2),
        "estimated_assets_bytes_mb": round(avg_asset_bytes * 3240 / 1024 / 1024, 1),
        "estimated_assets_gb": round(avg_asset_bytes * 3240 / 1024 / 1024 / 1024, 2),
        "estimated_wall_seconds": round(wall_now / max(1, len(selected)) * 3240, 1),
        "estimated_wall_minutes": round(wall_now / max(1, len(selected)) * 3240 / 60.0, 1),
        "basis": f"按 {cfg['label']} 实测平均单交付资产字节数与总耗时线性外推（含候选渲染/门禁/去重/落盘，不含审计与验收）",
    }
    generation_report = {
        "generated_at": _now(),
        "stage": cfg["label"],
        "total_wall_seconds": round(wall_now, 2),
        "render_phase_seconds": round(t_render, 2),
        "candidates_rendered": len(records),
        "final_assets": len(selected),
        "status_counts": dict(status_counts),
        "pool_counts": dict(pool_counts),
        "per_candidate_ms": _ms_stats(render_ms),
        "per_asset_ms": _ms_stats(asset_ms),
        "per_asset_ms_by_type": by_type_ms,
        "sizes": {
            "factory_v2_total_bytes": total_size,
            "assets_bytes": assets_size,
            "assets_mb": round(assets_size / 1024 / 1024, 2),
            "avg_asset_kb": round(avg_asset_bytes / 1024, 2),
            "quarantine_bytes": sum(p.stat().st_size for p in (root / "quarantine").rglob("*") if p.is_file()),
        },
        "full_scale_estimate_3240": full_est,
        "full_scale_estimate": full_est,
        "failure_rate": {
            "quarantined": status_counts.get("quarantined", 0),
            "merged": status_counts.get("merged", 0),
            "reserve": status_counts.get("reserve", 0),
            "failed_over_candidates": round((status_counts.get("quarantined", 0) + status_counts.get("merged", 0)) / max(1, len(records)), 4),
            "delivered_over_candidates": round(len(selected) / max(1, len(records)), 4),
        },
        "candidate_ledger": "reports/candidates-ledger.json",
    }

    quality_report = {
        "generated_at": _now(),
        "stage": cfg["label"],
        "thresholds": THRESHOLDS,
        "acceptance": {
            "exact_duplicates": exact_dups,
            "exact_duplicate_count": sum(exact_dups.values()),
            "near_duplicate_pairs": near_pairs,
            "near_duplicate_rate_percent": near_rate,
            "near_duplicate_rule": "裁剪归一化 dHash（64-bit）汉明距离 ≤5 且彩色 SSIM ≥0.97，或彩色 SSIM ≥0.98（32×32 RGB、7×7 窗、alpha 合成黑底）；预筛：汉明 ≤16、像素平均绝对差 ≤48，并用逐窗方差严格上界 cov≤√(va·vb) 预筛后再算精确 SSIM（不改变判定）",
            "frames_total": frame_total,
            "frames_unique": frame_unique,
            "global_unique_frame_rate_percent": unique_frame_rate,
            "templates_in_delivery": template_files_in_delivery,
            "duplicate_frame_rate_max": round(max(dup_ratios), 4),
            "duplicate_frame_rate_mean": round(statistics.mean(dup_ratios), 4),
            "duplicate_frame_threshold": THRESHOLDS["max_duplicate_frame_ratio"],
            "metadata_complete_rate_percent": round(complete / len(selected) * 100.0, 2),
            "schema_valid_rate_percent": round(schema_pass / len(selected) * 100.0, 2),
            "audio_independent_rate_percent": round(audio_ok_assets / max(1, len(vfx_like)) * 100.0, 2),
            "audio_files_total": len(all_audio),
            "audio_files_unique": len(set(all_audio)),
            "colors_max": max(colors),
            "colors_min": min(colors),
            "colors_distribution": dict(sorted(Counter(colors).items())),
        },
        "hard_requirements": {
            "vfx_min_dimension": {"actual": min_vfx_dim, "required": 64, "pass": min_vfx_dim >= 64},
            "art_min_dimension": {"actual": min_art_dim, "required": 64, "pass": min_art_dim >= 64},
            "vfx_frames_range": {"actual": vfx_frames_range, "required": [16, 24], "pass": vfx_frames_range[0] >= 16 and vfx_frames_range[1] <= 24},
            "art_frames_range": {"actual": art_frames_range, "required": [6, 12], "pass": art_frames_range[0] >= 6 and art_frames_range[1] <= 12},
            "hero_dimensions": {"actual": [{"width": w, "height": h} for w, h in hero_dims], "required": "96 或 128", "pass": all(w in (96, 128) and h in (96, 128) for w, h in hero_dims) and hero_count > 0},
            "heroes": {"actual": hero_count, "required": f">={cfg['hero_min']}", "pass": hero_count >= cfg["hero_min"]},
            "max_colors": {"actual": max(colors), "required": "<=6", "pass": max(colors) <= 6},
            "genres_covered": {"actual": len(genre_counts), "required": "==12（12 类型矩阵）", "pass": len(genre_counts) >= 12},
            "families_covered": {"actual": len(fam_counts), "required": ">=43（目标矩阵 12 类型 × 43 族）", "pass": len(fam_counts) >= 43},
            "art_assets": {"actual": type_counts.get("art", 0), "required": f">={cfg['art_min']}", "pass": type_counts.get("art", 0) >= cfg["art_min"]},
            "overlay_assets": {"actual": type_counts.get("overlay", 0), "required": f">={cfg['overlay_min']}", "pass": type_counts.get("overlay", 0) >= cfg["overlay_min"]},
            "overlay_targets_covered": {"actual": overlay_target_counts, "required": f"覆盖全部 {len(TARGETS)} 种 target（{'/'.join(TARGETS)}）", "pass": set(overlay_target_counts) >= set(TARGETS)},
            "duplicate_frames": {"actual": round(max(dup_ratios), 4), "required": "<0.10", "pass": max(dup_ratios) < 0.10},
            "exact_duplicates": {"actual": sum(exact_dups.values()), "required": 0, "pass": sum(exact_dups.values()) == 0},
            "near_duplicates": {"actual": near_rate, "required": f"<{cfg['near_limit']}%", "pass": near_rate < cfg["near_limit"]},
            "global_unique_frame_rate": {"actual": unique_frame_rate, "required": f">={cfg['unique_min']}%", "pass": unique_frame_rate >= cfg["unique_min"]},
            "metadata_completeness": {"actual": round(complete / len(selected) * 100.0, 2), "required": 100, "pass": complete == len(selected)},
            "schema_valid": {"actual": round(schema_pass / len(selected) * 100.0, 2), "required": 100, "pass": schema_pass == len(selected)},
            "independent_audio": {"actual": round(audio_ok_assets / max(1, len(vfx_like)) * 100.0, 2), "required": 100, "pass": audio_ok_assets == len(vfx_like)},
            "templates_in_delivery": {"actual": template_files_in_delivery, "required": 0, "pass": template_files_in_delivery == 0},
            "packs": {"actual": len(packs), "required": str(cfg["packs"]), "pass": len(packs) == cfg["packs"]},
            "delivery_total": {"actual": len(selected), "required": str(total), "pass": len(selected) == total},
        },
        "quarantine": {
            "total_quarantined": status_counts.get("quarantined", 0),
            "total_merged": status_counts.get("merged", 0),
            "reason_distribution_quarantined": quarantine_reason_dist,
            "reason_distribution_all_rejected": reason_dist,
            "reason_labels": JUNK_REASON_LABELS,
        },
        "coverage": {
            "genres": len(genre_counts),
            "families": len(fam_counts),
            "types": dict(type_counts),
            "heroes": hero_count,
            "packs": len(packs),
            "overlay_families": sorted({r["family"] for r in selected if r["type"] == "overlay"}),
            "overlay_targets": overlay_target_counts,
            "overlay_attach_modes": dict(Counter(r["meta"]["attach_mode"] for r in selected if r["type"] == "overlay")),
        },
        "stats": {
            "mean_coverage": round(statistics.mean(coverages), 4),
            "min_coverage": round(min(coverages), 4),
            "max_coverage": round(max(coverages), 4),
        },
    }

    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "reports" / "generation-report.json").write_text(json.dumps(generation_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "reports" / "quality-report.json").write_text(json.dumps(quality_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "reports" / "candidates-ledger.json").write_text(json.dumps(ledger_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "reports" / "dedup-report.json").write_text(
        json.dumps(
            {
                "generated_at": _now(),
                "stage": cfg["label"],
                "thresholds": {k: THRESHOLDS[k] for k in ("near_dup_dhash_hamming", "near_dup_ssim", "near_dup_prefilter_hamming", "max_duplicate_frame_ratio")},
                "exact_duplicates_final": exact_dups,
                "near_duplicate_pairs_final": near_pairs,
                "near_duplicate_rate_percent": near_rate,
                "candidate_duplicate_merges": [
                    {"id": r["id"], "merged_into": r.get("merged_into"), "reasons": [x["code"] for x in r["reasons"]]}
                    for r in records
                    if r["status"] == "merged"
                ],
                "quarantine": [
                    {"id": r["id"], "reasons": [x["code"] for x in r["reasons"]]}
                    for r in records
                    if r["status"] == "quarantined"
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    write_asset_schema(root / "schema" / "asset.schema.json")
    shutil.rmtree(staging, ignore_errors=True)

    # 预览总览图（用各资产中间帧；大图按类型分组另出 sheet）
    items = []
    for r in selected:
        frames_dir = root / "assets" / r["id"] / "frames"
        fs = sorted(frames_dir.glob("frame_*.png"))
        mid = fs[len(fs) // 3] if fs else root / "assets" / r["id"] / "preview.png"
        items.append({"id": r["id"], "preview": mid})
    if len(selected) <= 500:
        cols, thumb = 10, 48
    elif len(selected) <= 1600:
        cols, thumb = 15, 40
    else:
        cols, thumb = 20, 36
    sheet_main = root / "previews" / f"contact-sheet-{len(selected)}.png"
    make_contact_sheet(items, sheet_main, cols=cols, thumb=thumb, pad=3, label_h=8)
    shutil.copyfile(sheet_main, root / "previews" / "contact-sheet-pilot.png")
    for typ in ("vfx", "art", "overlay"):
        sub = [{"id": r["id"], "preview": next(iter(sorted((root / "assets" / r["id"] / "frames").glob("frame_*.png"))))} for r in selected if r["type"] == typ]
        if sub:
            make_contact_sheet(sub, root / "previews" / f"contact-sheet-{typ}.png", cols=cols, thumb=thumb, pad=3, label_h=8)

    # 三档打包方案 + 归档当前阶段报告/总览图
    packaging = _packaging_plan(selected, root, packs, stage)
    manifest["packaging"] = packaging
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _archive_stage_reports(rep_dir, stage)
    arch = ensure_dir(rep_dir / "archive")
    shutil.copyfile(sheet_main, arch / f"{stage}-contact-sheet-{len(selected)}.png")
    if (root / "reports" / "packaging-plan.json").exists():
        (arch / f"{stage}-packaging-plan.json").write_text((root / "reports" / "packaging-plan.json").read_text(encoding="utf-8"), encoding="utf-8")

    hard_fail = [k for k, v in quality_report["hard_requirements"].items() if not v["pass"]]
    summary = {
        "ok": not hard_fail,
        "stage": cfg["label"],
        "selected": len(selected),
        "candidates": len(records),
        "status_counts": dict(status_counts),
        "type_counts": dict(type_counts),
        "hero_total": hero_count,
        "pack_total": len(packs),
        "genres": len(genre_counts),
        "families": len(fam_counts),
        "exact_duplicates": sum(exact_dups.values()),
        "near_duplicate_rate_percent": near_rate,
        "global_unique_frame_rate_percent": unique_frame_rate,
        "frames_total": frame_total,
        "frames_unique": frame_unique,
        "templates_in_delivery": template_files_in_delivery,
        "duplicate_frame_rate_max": round(max(dup_ratios), 4),
        "metadata_complete_percent": round(complete / len(selected) * 100.0, 2),
        "schema_valid_percent": round(schema_pass / len(selected) * 100.0, 2),
        "audio_independent_percent": round(audio_ok_assets / max(1, len(vfx_like)) * 100.0, 2),
        "quarantine_reasons": quarantine_reason_dist,
        "hard_failed": hard_fail,
        "compositions": sorted(compositions),
        "wall_seconds": round(time.perf_counter() - t_all, 2),
        "assets_mb": round(assets_size / 1024 / 1024, 2),
        "packaging": {k: {kk: vv for kk, vv in v.items() if kk not in ("asset_ids", "content")} for k, v in packaging["packages"].items()},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    import sys

    arg = sys.argv[1].lower() if len(sys.argv) > 1 else "p4"
    build_pilot(arg)
