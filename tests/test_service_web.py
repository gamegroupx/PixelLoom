"""HTTP 服务、页面、MCP over HTTP 与能力发现。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from pixelloom import config
from pixelloom.service.app import create_app


def _client(tmp_path):
    return TestClient(create_app(config.load(tmp_path / "home")))


def test_pages_and_assets(tmp_path):
    c = _client(tmp_path)
    assert c.get("/").status_code == 200
    assert c.get("/library", follow_redirects=False).status_code == 307
    assert c.get("/library/").status_code == 200
    assert c.get("/library/static/app.js").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    html = c.get("/").text
    assert "/library/" in html and "接入 Agent" in html


def test_health_status_discovery_showcase(tmp_path):
    c = _client(tmp_path)
    assert c.get("/api/v1/health").json()["product"] == "PixelLoom"
    status = c.get("/api/v1/status").json()
    assert status["product"] == "PixelLoom"

    d = c.get("/api/v1/discovery").json()
    assert d["mcp"]["endpoint"].endswith("/mcp")
    assert any(e["path"] == "/library/" for e in d["api"]["endpoints"])
    assert d["library"]["configured"] is False

    show = c.get("/api/v1/showcase").json()
    assert show["ok"] and show["stats"]["assets"] == 324
    assert len(show["assets"]) == 324 and len(show["packs"]) == 30
    sample = show["assets"][0]
    assert "locked" not in sample and "free" not in sample and "pack_price" not in sample
    assert c.get(f"/api/v1/showcase/previews/{sample['id']}").status_code == 200

    detail = c.get(f"/api/v1/showcase/assets/{sample['id']}").json()
    assert detail["ok"] and "mcp_example" in detail["asset"]


def test_mcp_over_http(tmp_path):
    c = _client(tmp_path)
    init = c.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test", "version": "1"}}},
    )
    assert init.status_code == 200
    assert "mcp-session-id" in {k.lower() for k in init.headers.keys()}
    assert init.json()["result"]["serverInfo"]["name"] == "pixelloom"

    tools = c.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
    names = [t["name"] for t in tools["result"]["tools"]]
    assert "compose_effect" in names and "render_art" in names
    assert "export_project" in names and "search_assets" in names

    call = c.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "describe_capabilities", "arguments": {}}},
    )
    import json as _json

    payload = _json.loads(call.json()["result"]["content"][0]["text"])
    assert payload["ok"] and payload["product"] == "PixelLoom"

    bad = c.post("/mcp", content=b"{not-json", headers={"content-type": "application/json"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == -32700


def test_render_rest_api(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/v1/render", json={"recipe_id": "explosion_core", "slots": {"palette": "fire_ember", "seed": 7}})
    assert r.status_code == 200 and r.json()["ok"]
    aid = r.json()["asset_id"]
    z = c.get(f"/api/v1/assets/{aid}/export", params={"format": "zip"})
    assert z.status_code == 200 and len(z.content) > 1000
