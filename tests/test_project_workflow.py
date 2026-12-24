"""项目上下文、风格与导出流程。"""
from __future__ import annotations

import json

from pixelloom import project as project_mod
from pixelloom.service.art import render_art_service


def _make_godot_project(root):
    (root / ".pixelloom").mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="Demo"\n\n[display]\nwindow/size/viewport_width=320\nwindow/size/viewport_height=180\n',
        encoding="utf-8",
    )


def test_project_init_render_export(settings, tmp_path):
    root = tmp_path / "MyGame"
    _make_godot_project(root)
    init = project_mod.init_project(settings, project_root=str(root), name="Demo", style="dark_fantasy_16")
    assert init["ok"], init
    assert (root / ".pixelloom" / "project.json").is_file()
    assert (root / ".pixelloom" / "style.json").is_file()
    assert init["library"]["configured"] is False

    info = project_mod.get_project(settings, project_id=init["project_id"])
    assert info["ok"] and info["project_root"] == str(root)

    rendered = render_art_service(
        settings,
        recipe_id="icon_sword_iron",
        slots={"palette": "steel_ash"},
        project_id=init["project_id"],
        logical_id="icons/weapons/sword_iron",
    )
    assert rendered["ok"], rendered.get("diagnostics")

    dry = project_mod.export_project(settings, project_id=init["project_id"], dry_run=True)
    assert dry["ok"]
    assert dry["summary"]["added"] + dry["summary"]["updated"] >= 1

    real = project_mod.export_project(
        settings,
        project_id=init["project_id"],
        dry_run=False,
        overwrite="force",
    )
    assert real["ok"]
    exported = list((root / "assets" / "pixelloom").rglob("*.png"))
    assert exported

    checked = project_mod.check_style(settings, scope="project", project_id=init["project_id"])
    assert checked["ok"]

    style = project_mod.update_style(settings, project_id=init["project_id"], patch={"rules": {"outline": {"mode": "inner1", "role": "outline"}}}, label="tweak")
    assert style["ok"]


def test_reskin_user_image_preview_and_save(settings, tmp_path):
    from PIL import Image

    img = tmp_path / "user_sword.png"
    Image.new("RGBA", (16, 16), (200, 80, 40, 255)).save(img)
    preview = project_mod.reskin_asset(
        settings,
        source={"path": str(img)},
        palette="frost_azure",
        action="preview",
    )
    assert preview["ok"], preview
    assert preview.get("preview_png_b64")
