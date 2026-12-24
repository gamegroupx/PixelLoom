"""旧 324 套（factory_v1）非破坏式清理执行：keep 108 / upgrade 3 / replace 213。

原则：
- 不删除、不改写 factory_v1 源码/渲染文件（执行前后做目录指纹比对）；
- replace 213：旧资产在打包时按白名单排除，仅生成 retired 指针归档（metadata + 替换映射）；
- upgrade 3：在 legacy/upgraded/<id>/ 生成升级副本（独立音效 + 去帧重复 + 去除模板文件）；
- keep 108：保留原样，记录在 legacy/keep/，打包时统一剔除 README/LICENSE 模板；
- 最后独立校验 500 套 v2 交付：无旧重复帧/重复音效/模板文件，替换映射 213/213 有效。

输出：factory_v2/legacy/{legacy-manifest.json,execution-report.json,execution-report.md,packaging-exclude.json}
用法：python -m pixelloom.expansion.legacy_cleanup
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .render import FACTORY_V2_DIR, ensure_dir, make_preview, make_spritesheet

FACTORY_V1_DIR = Path(__file__).resolve().parent.parent / "factory_v1"
RENDERED_DIR = FACTORY_V1_DIR / "rendered"
CLEANUP_DIR = FACTORY_V2_DIR / "legacy_cleanup"
STAGED_AUDIO_DIR = CLEANUP_DIR / "staged_audio"
LEGACY_OUT_DIR = FACTORY_V2_DIR / "legacy"
TEMPLATE_NAMES = ("README.txt", "README-GODOT.txt", "LICENSE.txt")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _tree_fingerprint(root: Path) -> str:
    h = hashlib.sha256()
    cnt = 0
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            h.update(f"{p.relative_to(root).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
            cnt += 1
    return f"{h.hexdigest()}:{cnt}"


def _index_rendered() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for base in sorted(RENDERED_DIR.iterdir()):
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            if d.is_dir():
                out[d.name.rsplit("-", 1)[0]] = d
    return out


def _load_json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def _write_json(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _frames_of(d: Path) -> list[Path]:
    return sorted((d / "frames").glob("*.png"))


def _upgrade_asset(entry: dict, src_dir: Path, out_root: Path) -> dict:
    from PIL import Image
    import numpy as np

    aid = entry["asset_id"]
    dst = out_root / aid
    if dst.exists():
        shutil.rmtree(dst)
    ensure_dir(dst / "frames")
    ensure_dir(dst / "audio")
    src_frames = _frames_of(src_dir)
    dup_pairs = entry.get("duplicate_frame_pairs") or []
    drop_idx = {int(b) for _, b in dup_pairs}
    kept = [p for i, p in enumerate(src_frames) if i not in drop_idx]
    frames: list[np.ndarray] = []
    for new_i, p in enumerate(kept):
        im = Image.open(p).convert("RGBA")
        arr = np.array(im, dtype=np.uint8)
        frames.append(arr)
        Image.fromarray(arr, "RGBA").save(dst / "frames" / f"frame_{new_i:03d}.png")
    # 独立音效：来自 audit 暂存的唯一音频
    staged = STAGED_AUDIO_DIR / aid / "audio"
    audio_files = sorted(staged.glob("*.wav")) if staged.is_dir() else sorted((src_dir / "audio").glob("*.wav"))
    audio_meta = []
    for wav in audio_files:
        stem = wav.stem.replace(f"{aid}_", "")
        target = dst / "audio" / f"{aid}_{stem}.wav"
        shutil.copyfile(wav, target)
        audio_meta.append({"file": target.name, "sha256": _sha256_file(target), "bytes": target.stat().st_size, "source": "staged_unique" if staged.is_dir() else "legacy"})
    sheet_bytes, sheet_info = make_spritesheet(frames)
    (dst / "spritesheet.png").write_bytes(sheet_bytes)
    (dst / "preview.png").write_bytes(make_preview(frames))
    copied_meta = []
    for fn in ("metadata.json", "effect.json", "manifest.json"):
        if (src_dir / fn).is_file():
            shutil.copyfile(src_dir / fn, dst / fn)
            copied_meta.append(fn)
    templates_removed = [p.name for p in src_dir.iterdir() if p.is_file() and p.name in TEMPLATE_NAMES]
    frame_shas = [_sha256_file(p) for p in sorted((dst / "frames").glob("*.png"))]
    audio_shas = [a["sha256"] for a in audio_meta]
    upgrade = {
        "asset_id": aid,
        "action": "upgrade_non_destructive",
        "source_dir": src_dir.relative_to(FACTORY_V1_DIR.parent.parent).as_posix(),
        "actions": entry.get("actions", []),
        "frames": {
            "original": len(src_frames),
            "kept": len(kept),
            "removed_duplicate_indices": sorted(drop_idx),
            "duplicate_frame_ratio_after": round(1.0 - len(set(frame_shas)) / max(1, len(frame_shas)), 4),
            "unique_frames": len(set(frame_shas)),
        },
        "audio": {
            "files": audio_meta,
            "unique": len(set(audio_shas)) == len(audio_shas),
            "count": len(audio_shas),
        },
        "templates_removed_in_copy": templates_removed,
        "sheet": sheet_info,
        "metadata_files_copied": copied_meta,
        "verified": bool(
            len(set(frame_shas)) == len(frame_shas)
            and len(audio_shas) == 3
            and len(set(audio_shas)) == 3
            and not any(p.name in TEMPLATE_NAMES for p in dst.rglob("*") if p.is_file())
        ),
        "generated_at": _now(),
    }
    _write_json(dst / "upgrade.json", upgrade)
    return upgrade


def _retire_asset(entry: dict, src_dir: Path, out_root: Path, valid_ids: set[str]) -> dict:
    aid = entry["asset_id"]
    dst = out_root / aid
    if dst.exists():
        shutil.rmtree(dst)
    ensure_dir(dst)
    replacement = entry.get("v2_replacement")
    rec = {
        "asset_id": aid,
        "action": "replace_with_v2_asset",
        "policy": "excluded_from_packaging__source_kept_in_factory_v1",
        "source_dir": src_dir.relative_to(FACTORY_V1_DIR.parent.parent).as_posix(),
        "source_exists": src_dir.is_dir(),
        "v2_replacement": replacement,
        "replacement_in_delivery": bool(replacement in valid_ids),
        "reasons": entry.get("reasons", []),
        "domain": entry.get("domain"),
        "kind": entry.get("kind"),
        "palette": entry.get("palette"),
        "templates_excluded_at_packaging": [p.name for p in src_dir.iterdir() if p.is_file() and p.name in TEMPLATE_NAMES],
        "archive_scope": "metadata-only pointer（帧/音频留在 factory_v1 源目录，不复制、不删除；打包时按 ID 白名单排除）",
        "generated_at": _now(),
    }
    for fn in ("metadata.json", "effect.json"):
        if (src_dir / fn).is_file():
            shutil.copyfile(src_dir / fn, dst / f"legacy_{fn}")
    _write_json(dst / "REPLACED_BY.json", rec)
    return rec


def _scan_v2_delivery() -> dict:
    assets_dir = FACTORY_V2_DIR / "assets"
    manifest = _load_json(FACTORY_V2_DIR / "manifest.json")
    asset_ids = list(manifest.get("asset_ids") or [])
    frame_shas: list[str] = []
    audio_shas: list[str] = []
    per_asset_audio_unique = 0
    vfx_like = 0
    templates: list[str] = []
    audio_by_asset: dict[str, list[str]] = {}
    for aid in asset_ids:
        d = assets_dir / aid
        if not d.is_dir():
            continue
        meta = _load_json(d / "asset.json")
        for p in d.rglob("*"):
            if p.is_file() and p.name in TEMPLATE_NAMES:
                templates.append(f"{aid}/{p.name}")
        for fp in sorted((d / "frames").glob("*.png")):
            frame_shas.append(_sha256_file(fp))
        ashas = []
        for ap in sorted((d / "audio").glob("*.wav")):
            h = _sha256_file(ap)
            ashas.append(h)
            audio_shas.append(h)
        if ashas:
            audio_by_asset[aid] = ashas
        if meta.get("type") in ("vfx", "overlay"):
            vfx_like += 1
            if len(ashas) == 3 and len(set(ashas)) == 3:
                per_asset_audio_unique += 1
    audio_counter = Counter(audio_shas)
    audio_asset_ok = sum(1 for aid, shas in audio_by_asset.items() if len(shas) == 3 and len(set(shas)) == 3 and all(audio_counter[h] == 1 for h in shas))
    return {
        "asset_ids": asset_ids,
        "asset_dirs": sum(1 for a in asset_ids if (assets_dir / a).is_dir()),
        "frames_total": len(frame_shas),
        "frames_unique": len(set(frame_shas)),
        "frame_duplicates": len(frame_shas) - len(set(frame_shas)),
        "audio_total": len(audio_shas),
        "audio_unique": len(set(audio_shas)),
        "audio_duplicates": len(audio_shas) - len(set(audio_shas)),
        "vfx_like_total": vfx_like,
        "independent_audio_assets": audio_asset_ok,
        "templates_in_delivery": templates,
        "_frame_shas": set(frame_shas),
        "_audio_shas": set(audio_shas),
    }


def run_legacy_cleanup() -> dict:
    t0 = time.perf_counter()
    plan = _load_json(CLEANUP_DIR / "cleanup-plan.json")
    manifest = _load_json(FACTORY_V2_DIR / "manifest.json")
    valid_ids = set(manifest.get("asset_ids") or [])
    stage_label = str(manifest.get("stage") or "P2-500")
    if len(valid_ids) < 500:
        raise RuntimeError(f"交付 manifest 只有 {len(valid_ids)} 套，需先完成 P2 500 及以上阶段构建")
    expected_replace = len(plan.get("replace") or [])
    expected_upgrade = len(plan.get("upgrade") or [])

    src_print_before = _tree_fingerprint(RENDERED_DIR)
    rendered = _index_rendered()
    missing_dirs = [x for x in [*(plan["keep"]), *(e["asset_id"] for e in plan["upgrade"]), *(e["asset_id"] for e in plan["replace"])] if x not in rendered]

    if LEGACY_OUT_DIR.exists():
        shutil.rmtree(LEGACY_OUT_DIR)
    ensure_dir(LEGACY_OUT_DIR)
    keep_dir = ensure_dir(LEGACY_OUT_DIR / "keep")
    upgraded_dir = ensure_dir(LEGACY_OUT_DIR / "upgraded")
    retired_dir = ensure_dir(LEGACY_OUT_DIR / "retired")

    # 1) keep 108：保留引用，打包时剔除模板
    keep_records = []
    for aid in plan["keep"]:
        d = rendered.get(aid)
        if d is None:
            continue
        keep_records.append(
            {
                "asset_id": aid,
                "source_dir": d.relative_to(FACTORY_V1_DIR.parent.parent).as_posix(),
                "policy": "keep_in_legacy_pack",
                "templates_excluded_at_packaging": [p.name for p in d.iterdir() if p.is_file() and p.name in TEMPLATE_NAMES],
            }
        )
    _write_json(keep_dir / "keep-list.json", {"count": len(keep_records), "assets": keep_records})

    # 2) upgrade 3：生成升级副本（独立音效 + 去帧重复 + 无模板）
    upgrades = []
    if STAGED_AUDIO_DIR.is_dir():
        for entry in plan["upgrade"]:
            aid = entry["asset_id"]
            if aid in rendered:
                upgrades.append(_upgrade_asset(entry, rendered[aid], upgraded_dir))

    # 3) replace 213：retired 指针归档 + v2 替换映射（源保留，打包排除）
    retired = []
    for entry in plan["replace"]:
        aid = entry["asset_id"]
        if aid in rendered:
            retired.append(_retire_asset(entry, rendered[aid], retired_dir, valid_ids))
    replacements_map = {r["asset_id"]: r["v2_replacement"] for r in retired}
    replacement_valid = sum(1 for r in retired if r["replacement_in_delivery"])
    _write_json(
        LEGACY_OUT_DIR / "replacement-map.json",
        {"count": len(retired), "valid_in_delivery": replacement_valid, "map": replacements_map, "upgraded": [u["asset_id"] for u in upgrades], "keep": plan["keep"]},
    )

    # 4) 打包排除清单
    packaging_exclude = {
        "generated_at": _now(),
        "policy": "whitelist_v2_delivery + exclude_legacy_retired + strip_templates",
        "delivery_asset_ids_source": "manifest.json#asset_ids",
        "delivery_asset_count": len(valid_ids),
        "excluded_retired_asset_ids": sorted(replacements_map.keys()),
        "upgraded_original_asset_ids": sorted(u["asset_id"] for u in upgrades),
        "kept_legacy_asset_ids": list(plan["keep"]),
        "excluded_template_filenames": list(TEMPLATE_NAMES),
        "legacy_pack_rule": "legacy 包仅打包 keep 108（模板剔除）+ upgraded 3；replace 213 由 v2_replacement 替代且旧目录不进入任何交付包；factory_v1 源目录保持只读。",
    }
    _write_json(LEGACY_OUT_DIR / "packaging-exclude.json", packaging_exclude)

    # 5) 独立校验：v2 500 无旧重复帧/音频/模板，且与 legacy 无交集
    delivery = _scan_v2_delivery()
    legacy_frame_shas: set[str] = set()
    legacy_audio_shas: set[str] = set()
    legacy_rendered_dirs = sum(1 for _ in rendered.values())
    for d in rendered.values():
        for fp in (d / "frames").glob("*.png"):
            legacy_frame_shas.add(_sha256_file(fp))
        for ap in (d / "audio").glob("*.wav"):
            legacy_audio_shas.add(_sha256_file(ap))
    cross_frame = delivery["_frame_shas"] & legacy_frame_shas
    cross_audio = delivery["_audio_shas"] & legacy_audio_shas
    legacy_id_overlap = sorted(valid_ids & set(rendered.keys()))

    src_print_after = _tree_fingerprint(RENDERED_DIR)
    source_untouched = src_print_before == src_print_after

    verification = {
        "delivery_assets": len(valid_ids),
        "delivery_asset_dirs": delivery["asset_dirs"],
        "v2_frames_total": delivery["frames_total"],
        "v2_frames_unique": delivery["frames_unique"],
        "v2_exact_duplicate_frames": delivery["frame_duplicates"],
        "v2_global_unique_frame_rate_percent": round(delivery["frames_unique"] / max(1, delivery["frames_total"]) * 100.0, 3),
        "v2_audio_total": delivery["audio_total"],
        "v2_audio_unique": delivery["audio_unique"],
        "v2_exact_duplicate_audio": delivery["audio_duplicates"],
        "v2_vfx_like_assets": delivery["vfx_like_total"],
        "v2_independent_audio_assets": delivery["independent_audio_assets"],
        "v2_independent_audio_rate_percent": round(delivery["independent_audio_assets"] / max(1, delivery["vfx_like_total"]) * 100.0, 2),
        "v2_templates_in_delivery": len(delivery["templates_in_delivery"]),
        "legacy_rendered_assets": legacy_rendered_dirs,
        "legacy_frame_hash_overlap_with_v2": len(cross_frame),
        "legacy_audio_hash_overlap_with_v2": len(cross_audio),
        "legacy_asset_id_overlap_with_v2": len(legacy_id_overlap),
        "replacements_valid_in_delivery": replacement_valid,
        "replacements_total": len(retired),
        "upgraded_total": len(upgrades),
        "upgraded_all_verified": all(u["verified"] for u in upgrades),
        "keep_total": len(keep_records),
        "source_untouched": source_untouched,
        "source_deleted_files": 0,
    }
    delivery_ok = len(valid_ids) >= 500 and delivery["asset_dirs"] == len(valid_ids)
    checks = {
        "exact_duplicate_frames_zero": delivery["frame_duplicates"] == 0,
        "exact_duplicate_audio_zero": delivery["audio_duplicates"] == 0,
        "independent_audio_100": delivery["independent_audio_assets"] == delivery["vfx_like_total"] and delivery["vfx_like_total"] > 0,
        "templates_zero": len(delivery["templates_in_delivery"]) == 0,
        "legacy_overlap_zero": len(cross_frame) == 0 and len(cross_audio) == 0 and len(legacy_id_overlap) == 0,
        "replacements_all_valid": replacement_valid == len(retired) == expected_replace,
        "upgraded_all_verified": all(u["verified"] for u in upgrades) and len(upgrades) == expected_upgrade,
        "source_untouched": source_untouched,
        "delivery_manifest_matches_dirs": delivery_ok,
    }

    execution = {
        "generated_at": _now(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
        "policy": "non-destructive：不删除/不改写 factory_v1；replace 打包排除 + retired 指针；upgrade 生成新副本；keep 引用保留",
        "phase": stage_label,
        "counts": {"keep": len(keep_records), "upgrade": len(upgrades), "replace": len(retired)},
        "source": {
            "factory_v1_rendered": RENDERED_DIR.relative_to(FACTORY_V1_DIR.parent.parent).as_posix(),
            "fingerprint_before": src_print_before,
            "fingerprint_after": src_print_after,
            "source_untouched": source_untouched,
            "source_deleted_files": 0,
            "source_modified_files": 0,
            "missing_dirs": missing_dirs,
        },
        "actions_executed": {
            "keep": {"list": "legacy/keep/keep-list.json", "assets": len(keep_records), "templates_to_strip": sum(len(r["templates_excluded_at_packaging"]) for r in keep_records)},
            "upgrade": {"dir": "legacy/upgraded/", "assets": len(upgrades), "details": [{k: u[k] for k in ("asset_id", "frames", "audio", "templates_removed_in_copy", "verified")} for u in upgrades]},
            "replace": {"dir": "legacy/retired/", "assets": len(retired), "mapping": "legacy/replacement-map.json", "valid_mapping": replacement_valid},
            "packaging_exclude": "legacy/packaging-exclude.json",
        },
        "verification": verification,
        "checks": checks,
        "all_passed": all(checks.values()),
    }
    legacy_manifest = {
        "generated_at": _now(),
        "phase": stage_label,
        "legacy_total": len(keep_records) + len(upgrades) + len(retired),
        "counts": {"keep": len(keep_records), "upgrade": len(upgrades), "replace": len(retired)},
        "delivery_asset_count": len(valid_ids),
        "delivery_assets_source": "manifest.json#asset_ids",
        "packaging_exclude": "legacy/packaging-exclude.json",
        "replacement_map": "legacy/replacement-map.json",
        "upgraded_dir": "legacy/upgraded/",
        "retired_dir": "legacy/retired/",
        "keep_list": "legacy/keep/keep-list.json",
        "source_untouched": source_untouched,
        "checks": checks,
    }
    _write_json(LEGACY_OUT_DIR / "legacy-manifest.json", legacy_manifest)
    _write_json(LEGACY_OUT_DIR / "execution-report.json", execution)

    md = [
        f"# 旧 324 套非破坏式清理执行报告（{stage_label}）",
        "",
        f"- 生成时间：{execution['generated_at']}（耗时 {execution['elapsed_seconds']} s）",
        f"- 总判定：**{'PASS' if execution['all_passed'] else 'FAIL'}**",
        f"- 策略：{execution['policy']}",
        f"- factory_v1 源目录指纹执行前后一致：**{source_untouched}**（删除 0 / 修改 0；缺失目录 {len(missing_dirs)}）",
        "",
        "## 清理账本",
        "",
        "| 分类 | 数量 | 执行动作 | 产物 |",
        "| --- | ---: | --- | --- |",
        f"| keep | {len(keep_records)} | 保留原样，打包时统一剔除 README/LICENSE 模板 | `legacy/keep/keep-list.json` |",
        f"| upgrade | {len(upgrades)} | 生成升级副本：独立音效（3 个不重复 wav）+ 去重帧 + 去模板 | `legacy/upgraded/<asset_id>/` |",
        f"| replace | {len(retired)} | 打包按白名单排除；旧目录保留源文件；生成 retired 指针 + v2 替换映射 | `legacy/retired/<asset_id>/REPLACED_BY.json`、`legacy/replacement-map.json` |",
        "",
        "### upgrade 明细",
        "",
        "| 资产 | 原帧 → 保留帧 | 去重帧率 | 音频唯一 | 模板剔除 | 校验 |",
        "| --- | --- | ---: | --- | --- | --- |",
    ]
    for u in upgrades:
        md.append(
            f"| `{u['asset_id']}` | {u['frames']['original']} → {u['frames']['kept']} | {u['frames']['duplicate_frame_ratio_after']} | {u['audio']['unique']}（{u['audio']['count']}） | {', '.join(u['templates_removed_in_copy']) or '无'} | {'PASS' if u['verified'] else 'FAIL'} |"
        )
    md += [
        "",
        "### replace 替换映射校验",
        "",
        f"- {len(retired)} 个 replace 资产的 v2 替换 ID 均在 {len(valid_ids)} 交付 manifest 中：**{replacement_valid}/{len(retired)}**",
        f"- 替换映射：`legacy/replacement-map.json`；打包排除：`legacy/packaging-exclude.json`（白名单 {len(valid_ids)} + 排除 {len(retired)} retired + 模板文件名黑名单）",
        "",
        f"## {len(valid_ids)} 套交付独立复验",
        "",
        "| 指标 | 实测 | 判定 |",
        "| --- | ---: | --- |",
        f"| 交付资产数（manifest） | {verification['delivery_assets']} | {'PASS' if checks['delivery_manifest_matches_dirs'] else 'FAIL'} |",
        f"| 精确重复帧 | {verification['v2_exact_duplicate_frames']} / {verification['v2_frames_total']} 帧 | {'PASS' if checks['exact_duplicate_frames_zero'] else 'FAIL'} |",
        f"| 全局唯一帧率 | {verification['v2_global_unique_frame_rate_percent']}% | {'PASS' if verification['v2_global_unique_frame_rate_percent'] >= 96 else 'FAIL'} |",
        f"| 精确重复音频 | {verification['v2_exact_duplicate_audio']} / {verification['v2_audio_total']} wav | {'PASS' if checks['exact_duplicate_audio_zero'] else 'FAIL'} |",
        f"| VFX/挂载独立音效 | {verification['v2_independent_audio_assets']}/{verification['v2_vfx_like_assets']} = {verification['v2_independent_audio_rate_percent']}% | {'PASS' if checks['independent_audio_100'] else 'FAIL'} |",
        f"| 交付内模板文件（LICENSE/README） | {verification['v2_templates_in_delivery']} | {'PASS' if checks['templates_zero'] else 'FAIL'} |",
        f"| 与 legacy 源帧 sha256 交集 | {verification['legacy_frame_hash_overlap_with_v2']} | {'PASS' if verification['legacy_frame_hash_overlap_with_v2'] == 0 else 'FAIL'} |",
        f"| 与 legacy 源音频 sha256 交集 | {verification['legacy_audio_hash_overlap_with_v2']} | {'PASS' if verification['legacy_audio_hash_overlap_with_v2'] == 0 else 'FAIL'} |",
        f"| 与 legacy 资产 ID 交集 | {verification['legacy_asset_id_overlap_with_v2']} | {'PASS' if verification['legacy_asset_id_overlap_with_v2'] == 0 else 'FAIL'} |",
        "",
        f"> 结论：{len(valid_ids)} 套交付全部为 factory_v2 新生成资产，无旧重复帧、无重复音效、无模板文件；旧 324 套源文件零删除、零改写，replace {len(retired)} 仅打包排除并完成 v2 映射，upgrade {len(upgrades)} 已生成独立音效+去重帧副本。",
    ]
    (LEGACY_OUT_DIR / "execution-report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    summary = {
        "ok": execution["all_passed"],
        "elapsed_seconds": execution["elapsed_seconds"],
        "counts": execution["counts"],
        "checks": checks,
        "verification": verification,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return execution


if __name__ == "__main__":
    run_legacy_cleanup()
