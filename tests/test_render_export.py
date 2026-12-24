"""核心生成链路：目录、组合、渲染、质量门禁与导出。"""
from __future__ import annotations

import json
import zipfile

from pixelloom import asset_catalog
from pixelloom.catalog import db, library_stats
from pixelloom.palettes import load_palettes
from pixelloom.patterns import list_patterns
from pixelloom.recipes import load_recipes
from pixelloom.service import core
from pixelloom.service.art import compose_art_service, render_art_service


def test_builtin_catalogs():
    palettes = load_palettes()
    recipes = load_recipes()
    assert len(palettes) == 12
    assert len(recipes) >= 396
    types = {r["domain"] for r in recipes.values()}
    assert {"vfx", "art"} <= types
    assert len(list_patterns()) >= 5
    assert len(asset_catalog.all_assets()) == 324
    assert len(asset_catalog.packs()) == 30
    assert len(asset_catalog.sample_ids()) >= 24


def test_compose_render_export_zip(settings):
    composed = core.render_effect(
        settings,
        recipe_id="explosion_core",
        slots={"palette": "fire_ember", "power": 0.8, "seed": 123},
    )
    assert composed["ok"], composed.get("diagnostics")
    aid = composed["asset_id"]
    assert composed["files"]["spritesheet"].endswith("spritesheet.png")

    cached = core.render_effect(
        settings,
        recipe_id="explosion_core",
        slots={"palette": "fire_ember", "power": 0.8, "seed": 123},
    )
    assert cached["ok"] and cached["cached"] is True

    exported = core.export_asset(settings, aid, fmt="zip")
    assert exported["ok"] and exported["zip_bytes"] > 10000
    with zipfile.ZipFile(exported["abs_path"]) as zf:
        names = set(zf.namelist())
        assert {"spritesheet.png", "metadata.json", "LICENSE.txt", "README.txt"} <= names
        assert any(n.endswith(".tres") for n in names)
        assert len([n for n in names if n.startswith("audio/") and n.endswith(".wav")]) == 3
        license_text = zf.read("LICENSE.txt").decode("utf-8")
        assert "MIT" in license_text and "PX-OPEN-1.0" in license_text
        meta = json.loads(zf.read("metadata.json").decode("utf-8"))
        assert meta["meta"]["pixelloom"]["engine_version"].startswith("loom-")

    # 质量门禁
    checked = core.check_effect_service(settings, recipe_id="explosion_core", slots={"palette": "fire_ember"})
    assert checked.get("ok"), checked


def test_search_and_library_stats(settings):
    res = core.render_effect(settings, recipe_id="hit_slash_impact", slots={"palette": "holy_gold", "seed": 1})
    assert res["ok"]
    found = core.search_assets_service(settings, query="命中", limit=10)
    assert found["total"] >= 1
    conn = db.connect(settings.db_path)
    try:
        st = library_stats(conn, settings)
        assert st["total"] >= 1 and "library" in st
    finally:
        conn.close()


def test_art_compose_render_and_element_variants(settings):
    composed = compose_art_service(settings, recipe_id="icon_fireball", slots={"palette": "fire_ember"})
    assert composed["ok"], composed.get("diagnostics")
    rendered = render_art_service(
        settings,
        recipe_id="icon_fireball",
        slots={"palette": "fire_ember"},
        logical_id="icons/skills/fireball",
    )
    assert rendered["ok"], rendered.get("diagnostics")
    assert rendered["files"]["spritesheet_url"].endswith("/spritesheet")

    variants = core.element_variants_service(settings, recipe_id="hit_react_heavy", elements=["fire", "ice"])
    assert variants["ok"], variants
    ok_variants = [v for v in variants.get("variants", []) if v.get("ok")]
    assert len(ok_variants) == 2
