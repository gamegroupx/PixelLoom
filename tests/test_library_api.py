"""素材库（本地索引 + /library API）与统一目录同步。"""
from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from pixelloom import config
from pixelloom.catalog import db, library_bridge, search_assets, sync_library
from pixelloom.library import scan as lib_scan
from pixelloom.service.app import create_app


def _png_bytes(color=(220, 60, 30, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (16, 16), color).save(buf, "PNG")
    return buf.getvalue()


def test_library_scan_and_sync_into_catalog(settings, tmp_path):
    (settings.library_root / "icons").mkdir(parents=True, exist_ok=True)
    (settings.library_root / "icons" / "火焰_图标.png").write_bytes(_png_bytes())
    result = lib_scan.scan(settings, full=True)
    assert result["added"] >= 1

    st = library_bridge.library_state(settings)
    assert st["configured"] and st["available"]
    snap = library_bridge.read_user_source(settings)
    assert snap["mode"] == "index.db" and snap["assets"]

    conn = db.connect(settings.db_path)
    try:
        synced = sync_library(settings, conn, force=True)
        assert synced["ok"] and synced["added"] >= 1
        found = search_assets(settings, conn, query="火焰 图标", source="user", limit=10)
        assert found["total"] >= 1
        assert found["results"][0]["source"] == "user"
    finally:
        conn.close()


def test_library_http_api_upload_tags_search(tmp_path):
    s = config.load(tmp_path / "home")
    client = TestClient(create_app(s))

    r = client.post(
        "/library/api/v1/upload",
        files={"file": ("测试方块.png", _png_bytes(), "image/png")},
        data={"subdir": "demo"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["asset_id"].startswith("a_")
    aid = body["asset_id"]

    r = client.post(f"/library/api/v1/assets/{aid}/tags", json={"tags": ["方块", "测试"]})
    assert r.status_code == 200 and r.json()["tags"] == ["方块", "测试"]

    r = client.get("/library/api/v1/search", params={"q": "方块"})
    assert r.status_code == 200 and r.json()["total"] >= 1

    r = client.post("/library/api/v1/search", json={"query": "测试", "limit": 5})
    assert r.status_code == 200 and r.json()["total"] >= 1

    r = client.get(f"/library/api/v1/assets/{aid}")
    assert r.status_code == 200 and r.json()["name"] == "测试方块"
    assert r.json()["manual_tags"] == ["方块", "测试"]

    r = client.get(f"/library/api/v1/assets/{aid}/file")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/png")

    r = client.get("/library/api/v1/sources")
    assert r.status_code == 200 and r.json()["main"]["root"] == str(s.library_root)

    r = client.get("/library/api/v1/stats")
    assert r.status_code == 200 and r.json()["total"] >= 1

    r = client.post("/api/v1/library/sync", json={"force": True})
    assert r.status_code == 200 and r.json()["ok"]
    r = client.get("/api/v1/search", params={"q": "方块", "source": "user"})
    assert r.status_code == 200 and r.json()["total"] >= 1


def test_library_source_registration(tmp_path):
    s = config.load(tmp_path / "home")
    external = tmp_path / "external_assets"
    external.mkdir()
    (external / "声音_命中.wav").write_bytes(b"RIFF....WAVE")
    (external / "icon_star.png").write_bytes(_png_bytes((10, 200, 120, 255)))
    client = TestClient(create_app(s))
    r = client.post("/library/api/v1/sources", json={"path": str(external), "label": "外置素材"})
    assert r.status_code == 200 and r.json()["ok"]
    # 等待后台扫描完成
    for _ in range(50):
        st = client.get("/library/api/v1/scan/status").json()
        if not st["running"]:
            break
        import time

        time.sleep(0.05)
    r = client.get("/library/api/v1/assets", params={"limit": 10})
    names = {a["name"] for a in r.json()["results"]}
    assert "icon_star" in names or "icon_star" in " ".join(names)
    r = client.delete("/library/api/v1/sources/外置素材")
    assert r.status_code == 200
