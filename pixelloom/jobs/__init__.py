"""批量任务队列（持久化在 fx_jobs，后台线程执行）。

Suite 定义：
{
  "suite_id": "explosion_pack",
  "base": {"recipe_id": "explosion_core", "slots": {"power": 0.8}},
  "axes": {"palette": ["fire_ember", "frost_azure"], "seed": [1, 2]},
  "naming": "{recipe}_{palette}_{size}_{seed}",
  "outputs": ["spritesheet", "contact_sheet"]
}
axes 做笛卡尔积，变体数硬上限 batch_max_variants（默认 64）。
"""
from __future__ import annotations

import itertools
import json
import threading
import time
import uuid
import zipfile
from pathlib import Path

from .. import ENGINE_VERSION
from ..catalog import db, index_generated
from ..compose import compose_effect
from ..export import build_contact_sheet, render_to_asset
from ..palettes import load_palettes
from ..recipes import get_recipe, load_recipes
from ..spec import model

_ACTIVE_LOCK = threading.Lock()


def _job_id() -> str:
    return "job_" + uuid.uuid4().hex[:12]


def create_job(conn, kind: str, payload: dict, total: int) -> str:
    jid = _job_id()
    conn.execute(
        "INSERT INTO fx_jobs(id, kind, status, progress, total, payload_json, created_at) VALUES(?,?,?,?,?,?,?)",
        (jid, kind, "queued", 0, total, json.dumps(payload, ensure_ascii=False), db.now()),
    )
    conn.commit()
    return jid


def get_job(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM fx_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    def _j(val):
        try:
            return json.loads(val) if val else None
        except json.JSONDecodeError:
            return None
    return {
        "job_id": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "progress": row["progress"] or 0,
        "total": row["total"] or 0,
        "payload": _j(row["payload_json"]),
        "result": _j(row["result_json"]),
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def plan_suite(suite: dict, settings) -> dict:
    """校验 Suite 并展开变体列表（不做渲染）。"""
    if not isinstance(suite, dict):
        raise ValueError("suite 必须是对象")
    base = suite.get("base") or {}
    if not isinstance(base, dict) or not base.get("recipe_id"):
        raise ValueError("suite.base.recipe_id 必填")
    recipe = get_recipe(base["recipe_id"])
    if recipe is None:
        raise ValueError(f"配方不存在：{base['recipe_id']}")
    axes = suite.get("axes") or {}
    if not isinstance(axes, dict):
        raise ValueError("axes 必须是 槽位名 → 取值数组 的对象")
    recipe_slots = set(recipe.get("slots", {}).keys())
    axis_names: list[str] = []
    axis_values: list[list] = []
    for name, values in axes.items():
        if name not in recipe_slots:
            raise ValueError(f"axes 里的「{name}」不是配方 {recipe['id']} 的槽位；可用槽位：{', '.join(sorted(recipe_slots))}")
        if not isinstance(values, list) or not values:
            raise ValueError(f"axes.{name} 必须是非空数组")
        axis_names.append(name)
        axis_values.append(values)
    base_slots = base.get("slots") or {}
    if not isinstance(base_slots, dict):
        raise ValueError("base.slots 必须是对象")
    max_variants = int(getattr(settings, "batch_max_variants", 64))
    combos = list(itertools.product(*axis_values)) if axis_values else [()]
    if len(combos) > max_variants:
        raise ValueError(f"变体数 {len(combos)} 超过硬上限 {max_variants}，请减少 axes 取值")
    naming = suite.get("naming") or "{recipe}_{palette}_{size}_{seed}"
    variants = []
    used_labels: set[str] = set()
    for idx, combo in enumerate(combos):
        slots = dict(base_slots)
        label_ctx = {"recipe": recipe["id"], "index": idx, "suite": suite.get("suite_id", "suite")}
        for name, value in zip(axis_names, combo):
            slots[name] = value
            label_ctx[name] = value
        # 未在 axes 里的槽位用 base 或默认值
        for sname, sdef in recipe.get("slots", {}).items():
            if sname not in slots and "default" in sdef:
                slots[sname] = sdef["default"]
            label_ctx.setdefault(sname, slots.get(sname, ""))
        try:
            label = str(naming.format(**label_ctx))
        except Exception:  # noqa: BLE001
            label = f"{recipe['id']}_{idx}"
        # N1：naming 未覆盖全部轴时 label 可能重复；生成唯一 label，避免 zip 内同名条目
        base_label = label or f"{recipe['id']}_{idx}"
        candidate = base_label
        suffix = 2
        while candidate in used_labels:
            candidate = f"{base_label}_{suffix}"
            suffix += 1
        used_labels.add(candidate)
        variants.append({"index": idx, "slots": slots, "label": candidate, "axis": {n: v for n, v in zip(axis_names, combo)}})
    return {
        "suite_id": suite.get("suite_id") or f"suite_{uuid.uuid4().hex[:6]}",
        "recipe_id": recipe["id"],
        "recipe": recipe,
        "variants": variants,
        "spec_patch": base.get("spec"),
        "naming": naming,
        "outputs": suite.get("outputs") or ["spritesheet", "contact_sheet"],
    }


def run_batch_job(settings, job_id: str, suite: dict) -> dict:
    """执行批量任务（后台线程或同步调用）。"""
    conn = db.connect(settings.db_path)
    try:
        conn.execute("UPDATE fx_jobs SET status='running', started_at=? WHERE id=?", (db.now(), job_id))
        conn.commit()
        try:
            plan = plan_suite(suite, settings)
        except ValueError as exc:
            conn.execute("UPDATE fx_jobs SET status='failed', error=?, finished_at=? WHERE id=?", (str(exc), db.now(), job_id))
            conn.commit()
            return {"ok": False, "job_id": job_id, "error": str(exc)}
        variants = plan["variants"]
        total = len(variants)
        if total > 0:
            conn.execute("UPDATE fx_jobs SET total=? WHERE id=?", (total, job_id))
            conn.commit()
        palettes = load_palettes()
        results = []
        contact_items = []
        failed = 0
        batch_dir = Path(settings.out_dir) / "batches" / job_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        is_art_recipe = str((plan["recipe"] or {}).get("kind", "")).startswith("art.") or (plan["recipe"] or {}).get("domain") == "art"
        for v in variants:
            try:
                if is_art_recipe:
                    from ..service.art import _load_spec_hash, compose_art_service, render_art_service

                    ares = compose_art_service(settings, recipe_id=plan["recipe_id"], slots=v["slots"], spec=plan.get("spec_patch"), preview="none")
                    if not ares.get("ok"):
                        raise ValueError(f"compose failed: {ares.get('diagnostics')}")
                    spec = ares.get("spec") or _load_spec_hash(settings, ares.get("spec_hash", ""))
                    if not spec:
                        raise ValueError("compose failed: spec unavailable")
                    spec = {**spec, "name": _safe_name(v["label"]), "title": v["label"]}
                    rr = render_art_service(settings, spec=spec, preview_mode="none")
                    if not rr.get("ok"):
                        raise ValueError(f"render failed: {rr.get('diagnostics')}")
                    files_rr = rr.get("files") or {}
                    asset = {
                        "asset_id": rr["asset_id"],
                        "spec_hash": rr["spec_hash"],
                        "frames": rr["frames"],
                        "width": rr["width"],
                        "height": rr["height"],
                        "cached": rr.get("cached", False),
                        "files": {
                            "dir": files_rr.get("dir", ""),
                            "preview": files_rr.get("preview_path", ""),
                            "spritesheet": files_rr.get("spritesheet_path", ""),
                            "metadata": files_rr.get("metadata_path", ""),
                        },
                        "license": "system",
                        "license_id": "loom-art-original",
                        "license_file": "LICENSE.txt",
                        "user_owned": False,
                        "external_refs": [],
                        "parts": [],
                    }
                    indexed = {"rel_path": rr.get("rel_path", "")}
                else:
                    res = compose_effect(
                        settings,
                        recipe_id=plan["recipe_id"],
                        slots=v["slots"],
                        spec=plan.get("spec_patch"),
                        preview=False,
                        palettes=palettes,
                        lint=False,
                    )
                    if not res.get("ok"):
                        raise ValueError(f"compose failed: {res.get('diagnostics')}")
                    spec = res["spec"]
                    spec = {**spec, "name": _safe_name(v["label"]), "title": v["label"]}
                    asset = render_to_asset(settings, spec, palettes, recipe_info=res.get("recipe"))
                    indexed = index_generated(settings, conn, asset, spec, palettes[spec["palette"]], plan["recipe"])
                preview_abs = asset["files"]["preview"]
                item = {
                    "label": v["label"],
                    "index": v["index"],
                    "axis": v["axis"],
                    "slots": v["slots"],
                    "asset_id": asset["asset_id"],
                    "spec_hash": asset["spec_hash"],
                    "kind": spec["kind"],
                    "palette_id": spec["palette"],
                    "frames": asset["frames"],
                    "width": asset["width"],
                    "height": asset["height"],
                    "dir": asset["files"]["dir"],
                    "preview_path": preview_abs,
                    "spritesheet": asset["files"]["spritesheet"],
                    "metadata": asset["files"]["metadata"],
                    "rel_path": indexed["rel_path"],
                    "audio": asset.get("audio", []),
                    "act": asset.get("act") or spec.get("act"),
                    "godot_tres": asset.get("godot_tres", ""),
                    "license": asset.get("license", "system"),
                    "license_id": asset.get("license_id", ""),
                    "license_file": asset.get("license_file", "LICENSE.txt"),
                    "user_owned": bool(asset.get("user_owned", False)),
                    "external_refs": asset.get("external_refs", []),
                    "parts": asset.get("parts", []),
                }
                results.append(item)
                contact_items.append(item)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                results.append({"label": v["label"], "index": v["index"], "axis": v["axis"], "error": f"{exc.__class__.__name__}: {exc}"})
            conn.execute("UPDATE fx_jobs SET progress=? WHERE id=?", (len(results), job_id))
            conn.commit()

        contact_path = None
        if contact_items:
            contact_path = build_contact_sheet(contact_items, batch_dir / "contact_sheet.png")
        manifest = {
            "suite_id": plan["suite_id"],
            "job_id": job_id,
            "recipe_id": plan["recipe_id"],
            "recipe_version": plan["recipe"].get("recipe_version", 1),
            "engine_version": ENGINE_VERSION,
            "naming": plan["naming"],
            "total": total,
            "succeeded": len(contact_items),
            "failed": failed,
            "variants": [
                {k: v for k, v in r.items() if k not in ("preview_path", "spritesheet", "metadata")}
                for r in results
            ],
        }
        manifest_path = batch_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        zip_path = batch_dir / f"{plan['suite_id']}-{job_id}.zip"
        zip_names: set[str] = set()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            def _add_entry(src: Path, arcname: str) -> None:
                # N1：每个条目只写一次，保证 zip 内无重复 name（entries == unique）
                if arcname in zip_names:
                    return
                zip_names.add(arcname)
                zf.write(src, arcname)

            if contact_path and contact_path.exists():
                _add_entry(contact_path, "contact_sheet.png")
            _add_entry(manifest_path, "manifest.json")
            for item in contact_items:
                d = Path(item["dir"])
                # R-01：与单资产包保持一致，完整打包该变体的 spritesheet/metadata/effect/preview、
                # frames/、parts/、audio/、*.tres、LICENSE.txt、README*、manifest.json（排除嵌套导出 zip）
                for p in sorted(d.rglob("*")):
                    if not p.is_file():
                        continue
                    rel = p.relative_to(d).as_posix()
                    if rel.lower().startswith("export-") and rel.lower().endswith(".zip"):
                        continue
                    if p.name.startswith(".") or p.name.endswith(".tmp"):
                        continue
                    _add_entry(p, f"variants/{item['label']}/{rel}")
        result = {
            "job_id": job_id,
            "suite_id": plan["suite_id"],
            "recipe_id": plan["recipe_id"],
            "total": total,
            "succeeded": len(contact_items),
            "failed": failed,
            "variants": results,
            "manifest_path": str(manifest_path),
            "contact_sheet_path": str(contact_path) if contact_path else "",
            "zip_path": str(zip_path),
            "zip_bytes": zip_path.stat().st_size if zip_path.exists() else 0,
            "zip_entries": len(zip_names),
            "zip_unique_entries": len(zip_names),
        }
        conn.execute(
            "UPDATE fx_jobs SET status='done', result_json=?, finished_at=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False), db.now(), job_id),
        )
        conn.commit()
        return {"ok": True, **result}
    except Exception as exc:  # noqa: BLE001
        conn.execute(
            "UPDATE fx_jobs SET status='failed', error=?, finished_at=? WHERE id=?",
            (f"{exc.__class__.__name__}: {exc}", db.now(), job_id),
        )
        conn.commit()
        return {"ok": False, "job_id": job_id, "error": str(exc)}
    finally:
        conn.close()


def _safe_name(label: str) -> str:
    import re

    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label)).strip("_.")
    return s or "variant"


def start_batch_job(settings, suite: dict) -> dict:
    """校验 Suite、创建持久化任务并在后台线程执行。"""
    plan = plan_suite(suite, settings)
    conn = db.connect(settings.db_path)
    try:
        jid = create_job(conn, "batch", suite, len(plan["variants"]))
    finally:
        conn.close()
    t = threading.Thread(target=run_batch_job, args=(settings, jid, suite), daemon=True)
    t.start()
    return {
        "ok": True,
        "job_id": jid,
        "suite_id": plan["suite_id"],
        "recipe_id": plan["recipe_id"],
        "total": len(plan["variants"]),
        "status": "queued",
    }
