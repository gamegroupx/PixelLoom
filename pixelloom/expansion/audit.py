"""现有 factory_v1 324 套资产的重复 / 质量审计与非破坏式清理计划。

只读 factory_v1 源目录（不删除、不改写任何源文件），产出：
- factory_v2/reports/audit-factory-v1.json / .md   审计报告
- factory_v2/legacy_cleanup/cleanup-plan.json / .md 清理 / 升级 / 替换清单
- factory_v2/legacy_cleanup/execution-result.json   非破坏式执行结果（暂存独立音效、帧去重方案、替换映射）

用法：python -m pixelloom.expansion.audit
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import statistics
import time
import wave
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import EXPANSION_VERSION
from .audio import build_unique_audio
from .catalog import load_catalog
from .quality import (
    THRESHOLDS,
    analyze_audio,
    analyze_frames,
    asset_similarity,
    frame_signature,
    sha256_bytes,
    sha256_file,
)

FACTORY_V1_DIR = Path(__file__).resolve().parent.parent / "factory_v1"
FACTORY_V2_DIR = Path(__file__).resolve().parent.parent / "factory_v2"

PALETTE_TO_ELEMENT = {
    "fire_ember": "fire",
    "frost_azure": "ice",
    "volt_cyan": "lightning",
    "gale_jade": "wind",
    "steel_ash": "earth",
    "toxic_lime": "poison",
    "holy_gold": "holy",
    "void_crimson": "void",
    "arcane_violet": "arcane",
    "neon_magenta": "neon",
    "pal_hit_danger_red": "blood",
    "pal_ui_neutral": "neutral",
}

# v1 kind / category → v2 effect_family 近似映射（用于替换建议）
V1_TO_V2_FAMILY = {
    "explosion": "explosion",
    "boss_beam": "laser",
    "hit": "impact",
    "slash": "impact",
    "lightning": "lightning",
    "laser": "laser",
    "projectile": "projectile",
    "glow": "holy",
    "buff": "heal",
    "heal": "heal",
    "shield": "shield",
    "ambient": "smoke",
    "weather": "wind",
    "ui": "ui_panel",
    "ui_panel": "ui_panel",
    "ui_button": "ui_button",
    "ui_bar": "ui_bar",
    "ui_cursor": "ui_cursor",
    "icon": "icon_item",
    "prop": "prop_container",
    "tileset": "prop_container",
    "art.icon": "icon_item",
    "art.prop": "prop_container",
    "art.ui_panel": "ui_panel",
    "art.ui_button": "ui_button",
    "art.ui_bar": "ui_bar",
    "art.ui_cursor": "ui_cursor",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_frames(frames_dir: Path) -> list[np.ndarray]:
    out: list[np.ndarray] = []
    for p in sorted(frames_dir.glob("frame_*.png")):
        try:
            out.append(np.array(Image.open(p).convert("RGBA"), dtype=np.uint8))
        except OSError:
            continue
    return out


def _file_category(rel: str) -> str:
    rel = rel.lower()
    if "/frames/" in f"/{rel}" and rel.endswith(".png"):
        return "frames"
    if rel.endswith(".wav"):
        return "audio"
    base = rel.rsplit("/", 1)[-1]
    if base in ("preview.png", "spritesheet.png") or base.endswith(".png"):
        return "image"
    if base.endswith(".txt"):
        return "text_template"
    return "metadata"


def _pick_v2_replacement(asset: dict, v2_assets: list[dict]) -> str | None:
    element = PALETTE_TO_ELEMENT.get(str(asset.get("palette") or ""), None)
    kind = str(asset.get("kind") or asset.get("category") or "")
    fam = V1_TO_V2_FAMILY.get(kind) or V1_TO_V2_FAMILY.get(str(asset.get("category") or ""))
    domain = asset.get("domain")
    pool = [m for m in v2_assets if (m.get("domain") == domain or (domain == "vfx" and m.get("type") in ("vfx", "overlay")))]
    if not pool:
        pool = list(v2_assets)
    if fam:
        fam_pool = [m for m in pool if m.get("effect_family") == fam]
        if fam_pool:
            pool = fam_pool
    if element:
        el_pool = [m for m in pool if m.get("element") == element]
        if el_pool:
            pool = el_pool
    pool.sort(key=lambda m: (0 if not m.get("hero") else 1, -(m.get("quality", {}).get("info_score") or 0.0), m["id"]))
    return pool[0]["id"] if pool else None


def _near_duplicate_groups(signatures: dict[str, dict]) -> tuple[list[dict], int]:
    """跨资产近似去重检测（与试点门禁同一规则），返回 (重复组, 近似重复对数)。"""
    ids = list(signatures)
    parent = {i: i for i in ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    pairs: list[dict] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            sim = asset_similarity(signatures[ids[i]], signatures[ids[j]])
            if sim["near_dup"]:
                pairs.append({"a": ids[i], "b": ids[j], **sim})
                union(ids[i], ids[j])
    groups: dict[str, list[str]] = defaultdict(list)
    for i in ids:
        groups[find(i)].append(i)
    clusters = [sorted(v) for v in groups.values() if len(v) > 1]
    return [{"assets": c, "size": len(c)} for c in clusters], len(pairs)


def run_audit(v1_dir: Path | None = None, v2_dir: Path | None = None) -> dict:
    v1_root = Path(v1_dir) if v1_dir else FACTORY_V1_DIR
    v2_root = Path(v2_dir) if v2_dir else FACTORY_V2_DIR
    t0 = time.perf_counter()
    manifest_path = v1_root / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"未找到 factory_v1 manifest：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets: list[dict] = list(manifest.get("assets") or [])
    v2_metas, _ = load_catalog()
    v2_assets = list(v2_metas.values())

    # ---------- 1. 逐资产：文件哈希 / 帧 / 音频 / 指标 / 近似签名 ----------
    file_hashes: dict[str, list[str]] = defaultdict(list)  # sha -> [rel keys]
    file_cat_stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"files": 0, "bytes": 0, "unique": set()})
    frames_global: dict[str, list[str]] = defaultdict(list)  # frame sha -> [asset ids]
    audio_global: dict[str, list[str]] = defaultdict(list)  # wav sha -> [asset ids]
    signatures: dict[str, dict] = {}
    per_asset: dict[str, dict] = {}
    total_files = 0
    total_bytes = 0
    missing_dirs: list[str] = []

    for a in assets:
        aid = a["id"]
        rdir = v1_root / str(a.get("rendered_dir") or "")
        rec: dict[str, Any] = {
            "id": aid,
            "name": a.get("name"),
            "domain": a.get("domain"),
            "kind": a.get("kind"),
            "category": a.get("category"),
            "palette": a.get("palette"),
            "hero": bool(a.get("hero")),
            "skill_tags": list(a.get("skill_tags") or []),
            "reasons": [],
        }
        per_asset[aid] = rec
        if not rdir.is_dir():
            missing_dirs.append(aid)
            rec["reasons"].append({"code": "E_PLACEHOLDER", "detail": "rendered_dir 缺失"})
            continue
        files = [p for p in rdir.rglob("*") if p.is_file()]
        zero_byte = [str(p.relative_to(rdir)) for p in files if p.stat().st_size == 0]
        rec["files"] = len(files)
        rec["bytes"] = sum(p.stat().st_size for p in files)
        total_files += rec["files"]
        total_bytes += rec["bytes"]
        caset: dict[str, list[str]] = defaultdict(list)
        for p in files:
            rel = p.relative_to(rdir).as_posix()
            h = sha256_file(p)
            cat = _file_category(rel)
            key = f"{aid}/{rel}"
            file_hashes[h].append(key)
            caset[cat].append(h)
            st = file_cat_stats[cat]
            st["files"] += 1
            st["bytes"] += p.stat().st_size
            st["unique"].add(h)
        rec["duplicate_files_within"] = sum(len(v) - len(set(v)) for v in caset.values())
        rec["template_files"] = sorted(p.relative_to(rdir).as_posix() for p in files if _file_category(p.relative_to(rdir).as_posix()) == "text_template")

        # 帧
        frames = _load_frames(rdir / "frames")
        target = "screen" if a.get("kind") in ("ui", "ui_panel", "tile", "tileset") else "environment"
        fa = analyze_frames(frames, anchor=None, target=target)
        rec["frames"] = fa.get("frames", 0)
        rec["width"] = fa.get("width")
        rec["height"] = fa.get("height")
        rec["frames_unique"] = fa.get("unique_frames")
        rec["duplicate_frame_ratio"] = fa.get("duplicate_frame_ratio")
        rec["colors"] = fa.get("colors")
        rec["blank_frames"] = fa.get("blank_frames")
        rec["single_color_ratio"] = fa.get("single_color_ratio")
        rec["mean_coverage"] = fa.get("mean_coverage")
        rec["border_touch_pixels_max"] = fa.get("border_touch_pixels_max")
        rec["anchor_drift"] = fa.get("anchor_drift")
        for h in fa.get("frame_hashes") or []:
            frames_global[h].append(aid)
        if frames:
            signatures[aid] = frame_signature(frames, impact=int(len(frames) * 0.25))
        # 套内重复帧索引
        if fa.get("frame_hashes"):
            seen: dict[str, int] = {}
            dup_idx: list[list[int]] = []
            for idx, h in enumerate(fa["frame_hashes"]):
                if h in seen:
                    dup_idx.append([seen[h], idx])
                else:
                    seen[h] = idx
            rec["duplicate_frame_pairs"] = dup_idx
        # 音频
        wavs = sorted((rdir / "audio").glob("*.wav")) if (rdir / "audio").is_dir() else []
        rec["audio_count"] = len(wavs)
        audio_analysis = analyze_audio(wavs) if wavs else {"files": [], "count": 0}
        rec["audio"] = audio_analysis
        for item in audio_analysis.get("files", []):
            # 需要与 file_hashes 的 rel 对齐：文件名在资产内应唯一
            audio_global[item["sha256"]].append(aid)

        # 质量/垃圾判定（对 324 套复用试点门禁阈值）
        reasons = rec["reasons"]

        def add(code: str, detail: str) -> None:
            reasons.append({"code": code, "detail": detail})

        if zero_byte:
            add("E_ZERO_BYTE", f"{len(zero_byte)} 个 0 字节文件")
        required = ["metadata.json", "effect.json", "preview.png", "spritesheet.png"]
        missing = [f for f in required if not (rdir / f).is_file()]
        if missing:
            add("E_PLACEHOLDER", f"缺少关键文件：{', '.join(missing)}")
        if fa.get("frames", 0) == 0:
            add("E_PLACEHOLDER", "frames 目录为空")
        else:
            if fa.get("blank_ratio", 0) > 0:
                add("E_BLANK_FRAMES", f"{fa.get('blank_frames')} 帧空白")
            if fa.get("single_color_ratio", 0) > THRESHOLDS["max_single_color_frame_ratio"]:
                add("E_SINGLE_COLOR_FRAME", f"单色帧占比 {fa.get('single_color_ratio')}")
            if fa.get("colors", 0) < 2:
                add("E_TOO_FEW_COLORS", f"仅 {fa.get('colors')} 色")
            if fa.get("colors", 0) > THRESHOLDS["max_colors"]:
                add("E_TOO_MANY_COLORS", f"{fa.get('colors')} 色 > 6")
            if fa.get("duplicate_frame_ratio", 0) > THRESHOLDS["max_duplicate_frame_ratio"]:
                add("E_DUP_FRAMES", f"套内重复帧率 {fa.get('duplicate_frame_ratio')} > 0.10")
            if a.get("domain") == "vfx":
                if fa.get("border_touch_pixels_max", 0) > 0:
                    add("E_CLIPPED_OUTLINE", f"{fa.get('border_touch_pixels_max')} 像素触边")
                if fa.get("anchor_drift", 0) > THRESHOLDS["anchor_drift_max_vfx"]:
                    add("E_ANCHOR_DRIFT", f"质心漂移 {fa.get('anchor_drift')}")
        if a.get("domain") == "vfx":
            if rec["audio_count"] == 0:
                add("E_AUDIO_MISSING", "VFX 缺少音频")
            else:
                for item in audio_analysis.get("files", []):
                    if item.get("peak", 0) < THRESHOLDS["audio_peak_min"] or item.get("rms", 0) < THRESHOLDS["audio_rms_min"]:
                        add("E_AUDIO_SILENT", f"{item['file']} peak={item.get('peak')} rms={item.get('rms')}")
                        break

    # ---------- 2. 跨资产精确重复 ----------
    dup_frame_assets: set[str] = set()
    cross_frame_dup_pairs = 0
    for h, aids in frames_global.items():
        uniq = sorted(set(aids))
        if len(uniq) > 1:
            dup_frame_assets.update(uniq)
            cross_frame_dup_pairs += len(uniq) * (len(uniq) - 1) // 2
    audio_groups = {h: sorted(set(v)) for h, v in audio_global.items() if len(v) > 1}
    audio_dup_asset_set: set[str] = set()
    for h, aids in audio_groups.items():
        if len(aids) > 1:
            audio_dup_asset_set.update(aids)
    # 资产级：音频是否为复用（任一 wav 的 sha 在全局出现 >1 次）
    for aid, rec in per_asset.items():
        files = (rec.get("audio") or {}).get("files", [])
        reused = [f for f in files if len(audio_global.get(f["sha256"], [])) > 1]
        rec["audio_reused_files"] = len(reused)
        rec["audio_unique"] = bool(files) and len(reused) == 0 and len({f["sha256"] for f in files}) == len(files)
        if reused:
            rec["reasons"].append({"code": "E_AUDIO_DUPLICATE", "detail": f"{len(reused)}/{len(files)} 个音频 sha256 跨资产复用"})
        if rec["id"] in dup_frame_assets:
            rec["reasons"].append({"code": "E_FRAME_EXACT_DUP", "detail": "存在跨资产完全相同帧（sha256）"})

    # 文件级统计
    dup_files = {h: v for h, v in file_hashes.items() if len(v) > 1}
    dup_file_count = sum(len(v) - 1 for v in dup_files.values())
    cat_summary = {
        cat: {
            "files": st["files"],
            "bytes": st["bytes"],
            "unique": len(st["unique"]),
            "duplicate_files": st["files"] - len(st["unique"]),
            "duplicate_rate_percent": round((st["files"] - len(st["unique"])) / max(1, st["files"]) * 100.0, 2),
        }
        for cat, st in sorted(file_cat_stats.items())
    }
    template_top = Counter()
    for h, keys in dup_files.items():
        if keys and all("/README" in k or "/LICENSE" in k or k.endswith(".txt") for k in keys):
            template_top[keys[0].split("/", 1)[-1]] += len(keys)

    # ---------- 3. 近似重复 ----------
    near_groups, near_pairs = _near_duplicate_groups(signatures)
    near_assets = {aid for g in near_groups for aid in g["assets"]}
    for aid in near_assets:
        per_asset[aid]["reasons"].append({"code": "E_NEAR_DUPLICATE", "detail": "与其他资产近似重复（dHash/SSIM 超阈值）"})

    # ---------- 4. 分类：keep / upgrade / replace ----------
    hard_codes = {
        "E_PLACEHOLDER", "E_ZERO_BYTE", "E_BLANK_FRAMES", "E_SINGLE_COLOR_FRAME", "E_TOO_FEW_COLORS",
        "E_TOO_MANY_COLORS", "E_CLIPPED_OUTLINE", "E_ANCHOR_DRIFT", "E_AUDIO_SILENT", "E_AUDIO_MISSING",
        "E_NEAR_DUPLICATE", "E_FRAME_EXACT_DUP",
    }
    plan_upgrade: list[dict] = []
    plan_replace: list[dict] = []
    plan_keep: list[str] = []
    reason_assets: dict[str, list[str]] = defaultdict(list)
    for aid, rec in per_asset.items():
        codes = sorted({r["code"] for r in rec["reasons"]})
        for c in codes:
            reason_assets[c].append(aid)
        dup_ratio = float(rec.get("duplicate_frame_ratio") or 0.0)
        if any(c in hard_codes for c in codes) or dup_ratio > THRESHOLDS["max_duplicate_frame_ratio"]:
            repl = _pick_v2_replacement(next((a for a in assets if a["id"] == aid), {}), v2_assets)
            plan_replace.append(
                {
                    "asset_id": aid,
                    "domain": rec.get("domain"),
                    "kind": rec.get("kind"),
                    "palette": rec.get("palette"),
                    "reasons": codes,
                    "v2_replacement": repl,
                    "action": "replace_with_v2_asset" if repl else "upgrade_in_place",
                }
            )
            rec["classification"] = "replace"
        elif "E_AUDIO_DUPLICATE" in codes or dup_ratio > 0:
            plan_upgrade.append(
                {
                    "asset_id": aid,
                    "domain": rec.get("domain"),
                    "actions": (["regenerate_unique_audio"] if "E_AUDIO_DUPLICATE" in codes else []) + (["dedupe_duplicate_frames"] if dup_ratio > 0 else []),
                    "audio_reused_files": rec.get("audio_reused_files", 0),
                    "duplicate_frame_ratio": dup_ratio,
                    "duplicate_frame_pairs": rec.get("duplicate_frame_pairs") or [],
                }
            )
            rec["classification"] = "upgrade"
        else:
            plan_keep.append(aid)
            rec["classification"] = "keep"

    # 模板文件（README.txt / README-GODOT.txt / LICENSE.txt）对所有资产都重复：统一清理动作
    template_cleanup = {
        "action": "strip_duplicate_template_files_on_next_export",
        "affected_assets": len(assets),
        "files_per_asset": ["README.txt", "README-GODOT.txt", "LICENSE.txt"],
        "note": "已用工厂统一 LICENSE 文案生成器替代；不删除源文件，仅在下次打包/导出时由统一模板生成一次（见 factory_v2/assets/<id>/ 不再内嵌 README）。",
    }

    # ---------- 5. 非破坏式执行：暂存独立音效 + 帧去重方案 + 替换映射 ----------
    clean_root = v2_root / "legacy_cleanup"
    staged_audio_root = clean_root / "staged_audio"
    if staged_audio_root.exists():
        shutil.rmtree(staged_audio_root)
    staged_audio_root.mkdir(parents=True, exist_ok=True)
    staged_audio_assets = 0
    staged_audio_files = 0
    staged_audio_bytes = 0
    staged_audio_shas: list[str] = []
    # 对所有 VFX 且存在音频复用（或静音/缺失）的资产重建独立音效
    raw_by_id = {a["id"]: a for a in assets}
    for aid in sorted(audio_dup_asset_set | set(reason_assets.get("E_AUDIO_SILENT", [])) | set(reason_assets.get("E_AUDIO_MISSING", []))):
        a = raw_by_id.get(aid)
        if not a or a.get("domain") != "vfx":
            continue
        events = a.get("events") or []
        element = PALETTE_TO_ELEMENT.get(str(a.get("palette") or ""), "neutral")
        kind = str(a.get("kind") or a.get("category") or "vfx")
        fps = float(a.get("fps") or 24)
        seed_val = int(hashlib.sha256(aid.encode("utf-8")).hexdigest()[:8], 16) & 0x7FFFFFFF
        _, files = build_unique_audio(
            aid,
            seed=seed_val,
            element=element,
            family=kind,
            events=events,
            fps=fps,
            variant=0,
        )
        adir = staged_audio_root / aid / "audio"
        adir.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            fn = Path(rel).name
            (adir / fn).write_bytes(data)
            staged_audio_files += 1
            staged_audio_bytes += len(data)
            staged_audio_shas.append(sha256_bytes(data))
        staged_audio_assets += 1
    unique_audio_after = len(set(staged_audio_shas))

    execution = {
        "generated_at": _now(),
        "source_modified": False,
        "source_deleted_files": 0,
        "factory_v1_dir": "pixelloom/factory_v1",
        "staged_root": "pixelloom/factory_v2/legacy_cleanup",
        "actions_executed": {
            "audio_regeneration_staged": {
                "assets": staged_audio_assets,
                "files": staged_audio_files,
                "bytes": staged_audio_bytes,
                "unique_sha256": unique_audio_after,
                "unique_rate_percent": round(unique_audio_after / max(1, staged_audio_files) * 100.0, 2),
                "path": "legacy_cleanup/staged_audio/<asset_id>/audio/*.wav",
                "note": "未覆盖 factory_v1；审阅通过后可替换 rendered/<...>/audio/*.wav（manifest 中 file 名需同步为 <id>_<sfx>.wav）",
            },
            "frame_dedup_plan": {
                "assets_with_duplicate_frames": sum(1 for r in per_asset.values() if r.get("duplicate_frame_pairs")),
                "assets_over_10pct": sum(1 for r in per_asset.values() if float(r.get("duplicate_frame_ratio") or 0.0) > THRESHOLDS["max_duplicate_frame_ratio"]),
                "total_duplicate_frame_pairs": sum(len(r.get("duplicate_frame_pairs") or []) for r in per_asset.values()),
                "plan_file": "legacy_cleanup/cleanup-plan.json（upgrade/replace 条目内的 duplicate_frame_pairs）",
                "note": "仅出方案：按 (保留帧, 重复帧) 对丢弃重复帧并重排时序；replace 类资产建议直接用 v2 资产或重渲染替代",
            },
            "template_strip_plan": template_cleanup,
            "replacements_mapped": {
                "assets": len(plan_replace),
                "with_v2_replacement": sum(1 for x in plan_replace if x.get("v2_replacement")),
                "map_file": "legacy_cleanup/cleanup-plan.json#replace",
            },
        },
        "verification": {
            "factory_v1_untouched": True,
            "v2_assets_available": len(v2_assets),
            "staged_audio_all_unique": unique_audio_after == staged_audio_files and staged_audio_files > 0,
        },
    }

    # ---------- 6. 汇总输出 ----------
    frame_total = sum((per_asset[a["id"]].get("frames") or 0) for a in assets if a["id"] in per_asset)
    frame_unique = len(frames_global)
    audio_total = sum((per_asset[a["id"]].get("audio_count") or 0) for a in assets)
    audio_unique = len(audio_global)
    files_total = total_files
    files_unique = len(file_hashes)
    vfx_assets = [a["id"] for a in assets if a.get("domain") == "vfx"]
    art_assets = [a["id"] for a in assets if a.get("domain") == "art"]
    vfx_audio_ok_before = sum(1 for aid in vfx_assets if (per_asset[aid].get("audio_unique")))
    dup_ratios = [float(per_asset[a["id"]].get("duplicate_frame_ratio") or 0.0) for a in assets if a["id"] in per_asset]
    assets_with_dup_frames = sum(1 for r in dup_ratios if r > 0)
    assets_over_10pct = sum(1 for r in dup_ratios if r > THRESHOLDS["max_duplicate_frame_ratio"])

    audit = {
        "generated_at": _now(),
        "expansion_version": EXPANSION_VERSION,
        "factory": "factory_v1",
        "source_dir": "pixelloom/factory_v1/rendered",
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
        "overview": {
            "assets_total": len(assets),
            "vfx_assets": len(vfx_assets),
            "art_assets": len(art_assets),
            "assets_with_rendered_dir": len(assets) - len(missing_dirs),
            "missing_rendered_dirs": missing_dirs,
            "files_total": files_total,
            "files_unique_sha256": files_unique,
            "bytes_total": total_bytes,
            "packs": len(manifest.get("packs") or []),
            "local_placeholders": len(manifest.get("local_asset_placeholders") or []),
        },
        "exact_duplicates": {
            "files": {
                "total": files_total,
                "unique": files_unique,
                "duplicate_files": dup_file_count,
                "duplicate_rate_percent": round(dup_file_count / max(1, files_total) * 100.0, 2),
                "by_category": cat_summary,
                "top_duplicated_templates": dict(template_top.most_common(6)),
            },
            "frames": {
                "total_evaluated": frame_total,
                "unique_sha256": frame_unique,
                "duplicate_frames": max(0, frame_total - frame_unique),
                "duplicate_rate_percent": round(max(0, frame_total - frame_unique) / max(1, frame_total) * 100.0, 2),
                "assets_with_cross_asset_duplicate_frames": len(dup_frame_assets),
                "cross_asset_frame_duplicate_pairs": cross_frame_dup_pairs,
                "assets_with_within_asset_duplicate_frames": assets_with_dup_frames,
                "within_asset_duplicate_rate_mean_percent": round(statistics.mean(dup_ratios) * 100.0, 2) if dup_ratios else 0.0,
                "within_asset_duplicate_rate_max_percent": round(max(dup_ratios) * 100.0, 2) if dup_ratios else 0.0,
                "assets_over_10pct_duplicate_frames": assets_over_10pct,
            },
            "audio": {
                "total_wav": audio_total,
                "unique_sha256": audio_unique,
                "duplicate_wav": max(0, audio_total - audio_unique),
                "reuse_rate_percent": round(max(0, audio_total - audio_unique) / max(1, audio_total) * 100.0, 2),
                "unique_audio_groups": len(audio_groups),
                "assets_with_reused_audio": len(audio_dup_asset_set & set(vfx_assets)),
                "vfx_assets_with_unique_audio": vfx_audio_ok_before,
                "vfx_unique_audio_rate_percent": round(vfx_audio_ok_before / max(1, len(vfx_assets)) * 100.0, 2),
                "duplicate_groups_sample": [
                    {"sha256": h[:12], "assets": aids[:6], "count": len(aids)} for h, aids in list(audio_groups.items())[:8]
                ],
            },
        },
        "near_duplicates": {
            "rule": "裁剪归一化 dHash（64-bit）汉明 ≤5 且彩色 SSIM ≥0.97，或彩色 SSIM ≥0.98",
            "thresholds": {k: THRESHOLDS[k] for k in ("near_dup_dhash_hamming", "near_dup_ssim", "near_dup_ssim_with_hash", "near_dup_prefilter_hamming")},
            "pairs": near_pairs,
            "assets_involved": len(near_assets),
            "groups": near_groups,
            "note": "groups 为并查集传递闭包（同一组内可能经中间资产串联），pairs 为直接满足阈值的资产对；v1 大量同骨架变体导致大组",
        },
        "junk": {
            "reason_labels": {k: v for k, v in {
                "E_PLACEHOLDER": "占位符/缺少关键文件",
                "E_ZERO_BYTE": "存在 0 字节文件",
                "E_BLANK_FRAMES": "空白帧",
                "E_SINGLE_COLOR_FRAME": "单色帧占比过高",
                "E_TOO_FEW_COLORS": "颜色数 <2",
                "E_TOO_MANY_COLORS": "颜色数 >6",
                "E_DUP_FRAMES": "套内重复帧 >10%",
                "E_CLIPPED_OUTLINE": "轮廓被裁",
                "E_ANCHOR_DRIFT": "锚点/质心漂移",
                "E_AUDIO_MISSING": "缺少音频",
                "E_AUDIO_SILENT": "静音音频",
                "E_AUDIO_DUPLICATE": "音频复用",
                "E_FRAME_EXACT_DUP": "跨资产精确重复帧",
                "E_NEAR_DUPLICATE": "跨资产近似重复",
            }.items()},
            "reason_asset_counts": {k: len(v) for k, v in sorted(reason_assets.items(), key=lambda kv: (-len(kv[1]), kv[0]))},
            "reason_assets_sample": {k: v[:10] for k, v in reason_assets.items()},
        },
        "classification": {
            "keep": len(plan_keep),
            "upgrade": len(plan_upgrade),
            "replace": len(plan_replace),
            "note": "replace=存在硬性垃圾/重复问题，建议用 v2 资产替换；upgrade=音频复用或套内重复帧，可原地升级；keep=无硬性问题（模板重复文件另行统一清理）",
        },
        "thresholds": THRESHOLDS,
    }

    plan = {
        "generated_at": _now(),
        "source_dir": "pixelloom/factory_v1",
        "destructive": False,
        "note": "本清单只读审计得出，不删除/不改写 factory_v1 源文件；执行结果见 execution-result.json",
        "summary": {
            "total": len(assets),
            "keep": len(plan_keep),
            "upgrade": len(plan_upgrade),
            "replace": len(plan_replace),
            "template_files_to_strip_on_export": template_cleanup["affected_assets"],
            "audio_regeneration_staged_assets": staged_audio_assets,
        },
        "keep": plan_keep,
        "upgrade": plan_upgrade,
        "replace": plan_replace,
        "template_cleanup": template_cleanup,
        "packs_affected": {
            "total": len(manifest.get("packs") or []),
            "packs_with_replace_or_upgrade": sum(
                1
                for p in (manifest.get("packs") or [])
                if any(
                    set((per_asset.get(aid) or {}).get("skill_tags") or [])
                    & set(((p.get("coverage") or {}).get("skill_domains")) or [])
                    for aid in per_asset
                    if per_asset[aid].get("classification") in ("replace", "upgrade")
                )
            ),
            "note": "v1 packs 未直接列出资产 id，按 skill_tags 与 pack.coverage.skill_domains 交集近似统计",
        },
    }

    # ---------- 写盘 ----------
    reports_dir = v2_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    clean_root.mkdir(parents=True, exist_ok=True)
    (reports_dir / "audit-factory-v1.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (clean_root / "cleanup-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (clean_root / "execution-result.json").write_text(json.dumps(execution, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Markdown 摘要
    ex = audit["exact_duplicates"]
    md = [
        "# factory_v1 324 套资产审计报告",
        "",
        f"- 生成时间：{audit['generated_at']}（耗时 {audit['elapsed_seconds']}s）",
        f"- 资产总数：{audit['overview']['assets_total']}（VFX {audit['overview']['vfx_assets']} / 美术 {audit['overview']['art_assets']}）",
        f"- 文件：{ex['files']['total']} 个 / 唯一 sha256 {ex['files']['unique']} → 重复文件 {ex['files']['duplicate_files']}（{ex['files']['duplicate_rate_percent']}%）",
        f"- 帧：评估 {ex['frames']['total_evaluated']} 帧 / 唯一 {ex['frames']['unique_sha256']} → 重复率 {ex['frames']['duplicate_rate_percent']}%；套内重复帧资产 {ex['frames']['assets_with_within_asset_duplicate_frames']} 个（均值 {ex['frames']['within_asset_duplicate_rate_mean_percent']}%，最大 {ex['frames']['within_asset_duplicate_rate_max_percent']}%），超过 10% 的 {ex['frames']['assets_over_10pct_duplicate_frames']} 个；跨资产精确重复帧资产 {ex['frames']['assets_with_cross_asset_duplicate_frames']} 个",
        f"- 音频：{ex['audio']['total_wav']} 个 wav / 唯一 {ex['audio']['unique_sha256']} → 复用率 {ex['audio']['reuse_rate_percent']}%；VFX 独立音频资产 {ex['audio']['vfx_assets_with_unique_audio']}/{len(vfx_assets)}（{ex['audio']['vfx_unique_audio_rate_percent']}%）",
        f"- 近似重复：{audit['near_duplicates']['pairs']} 对，涉及 {audit['near_duplicates']['assets_involved']} 个资产，{len(audit['near_duplicates']['groups'])} 组",
        "",
        "## 文件分类重复",
        "",
        "| 类别 | 文件数 | 唯一 | 重复数 | 重复率 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for cat, st in ex["files"]["by_category"].items():
        md.append(f"| {cat} | {st['files']} | {st['unique']} | {st['duplicate_files']} | {st['duplicate_rate_percent']}% |")
    md += [
        "",
        "## 垃圾/重复原因分布",
        "",
        "| 原因码 | 资产数 |",
        "| --- | ---: |",
    ]
    for code, n in audit["junk"]["reason_asset_counts"].items():
        md.append(f"| {code} | {n} |")
    md += [
        "",
        "## 分类结论",
        "",
        f"- keep：{audit['classification']['keep']}",
        f"- upgrade：{audit['classification']['upgrade']}（音频复用/重复帧，可原地升级）",
        f"- replace：{audit['classification']['replace']}（硬性问题，建议替换为 v2 资产）",
        f"- 明细：`legacy_cleanup/cleanup-plan.json`；非破坏式执行结果：`legacy_cleanup/execution-result.json`",
        "",
        "> 本次审计未删除、未修改 factory_v1 任何源文件。",
    ]
    (reports_dir / "audit-factory-v1.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    cmd = [
        "# factory_v1 清理 / 升级 / 替换清单",
        "",
        f"- 生成时间：{plan['generated_at']}",
        f"- 总数 {plan['summary']['total']} = keep {plan['summary']['keep']} + upgrade {plan['summary']['upgrade']} + replace {plan['summary']['replace']}",
        f"- 暂存独立音效：{staged_audio_assets} 个资产 / {staged_audio_files} 个 wav（{staged_audio_bytes} 字节，唯一率 {execution['actions_executed']['audio_regeneration_staged']['unique_rate_percent']}%）",
        f"- 模板文件（README/LICENSE）：{template_cleanup['affected_assets']} 套统一在下次导出时剥离重复模板",
        "",
        "## 替换清单（replace）",
        "",
        "| 资产 | 域 | 原因 | 建议 v2 替换 |",
        "| --- | --- | --- | --- |",
    ]
    for item in plan_replace:
        cmd.append(f"| {item['asset_id']} | {item['domain']} | {', '.join(item['reasons'])} | {item.get('v2_replacement') or '—'} |")
    cmd += [
        "",
        "## 升级清单（upgrade，前 40 条）",
        "",
        "| 资产 | 动作 | 复用音频数 | 重复帧率 |",
        "| --- | --- | ---: | ---: |",
    ]
    for item in plan_upgrade[:40]:
        cmd.append(f"| {item['asset_id']} | {', '.join(item['actions'])} | {item.get('audio_reused_files', 0)} | {item.get('duplicate_frame_ratio', 0)} |")
    if len(plan_upgrade) > 40:
        cmd.append(f"| … 其余 {len(plan_upgrade) - 40} 条见 JSON | | | |")
    (clean_root / "cleanup-plan.md").write_text("\n".join(cmd) + "\n", encoding="utf-8")

    summary = {
        "ok": True,
        "elapsed_seconds": audit["elapsed_seconds"],
        "files_total": files_total,
        "file_duplicate_rate_percent": ex["files"]["duplicate_rate_percent"],
        "frame_duplicate_rate_percent": ex["frames"]["duplicate_rate_percent"],
        "within_asset_dup_frames_over_10pct": assets_over_10pct,
        "audio_total": audio_total,
        "audio_unique": audio_unique,
        "audio_reuse_rate_percent": ex["audio"]["reuse_rate_percent"],
        "near_duplicate_pairs": near_pairs,
        "classification": audit["classification"],
        "audio_staged": {"assets": staged_audio_assets, "files": staged_audio_files, "unique_rate_percent": execution["actions_executed"]["audio_regeneration_staged"]["unique_rate_percent"]},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    run_audit()
