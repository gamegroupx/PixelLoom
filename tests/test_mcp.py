"""MCP 工具面与工具调用（进程内 handle_message）。"""
from __future__ import annotations

import json
import re

from pixelloom import mcp


def _call(settings, name, arguments=None):
    resp = mcp.handle_message(
        settings,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}},
    )
    result = resp["result"]
    return json.loads(result["content"][0]["text"]), result


def test_toolsets_and_describe(settings):
    counts = {}
    for ts in ("core", "full", "expansion", "all"):
        settings.toolset = ts
        counts[ts] = len(mcp.tools_for(settings))
    assert counts["core"] == 15
    assert counts["full"] == 23
    assert counts["expansion"] == 18
    assert counts["all"] == 26

    settings.toolset = "core"
    payload, raw = _call(settings, "describe_capabilities")
    assert payload["ok"] and payload["product"] == "PixelLoom"
    assert "chains" in payload and "library_ui" in payload["docs"]
    assert not raw.get("isError")


def test_unknown_tool_error(settings):
    payload, raw = _call(settings, "no_such_tool")
    assert payload["ok"] is False and payload["error"]["code"] == "E_TOOL_UNKNOWN"
    assert raw.get("isError") is True


def test_compose_render_export_via_mcp(settings):
    payload, _ = _call(settings, "compose_effect", {"recipe_id": "hit_slash_impact", "slots": {"palette": "holy_gold"}})
    assert payload["ok"], payload
    rendered, raw = _call(settings, "render_effect", {"recipe_id": "hit_slash_impact", "slots": {"palette": "holy_gold", "seed": 3}, "logical_id": "vfx/hit/slash"})
    assert rendered["ok"], rendered
    assert rendered["asset_id"]
    exported, _ = _call(settings, "export_asset", {"asset_id": rendered["asset_id"], "format": "zip"})
    assert exported["ok"] and exported["zip_bytes"] > 1000
    # 响应中不出现绝对路径
    blob = json.dumps(rendered, ensure_ascii=False)
    assert not re.search(r"/(?:Users|tmp|private|home)/", blob)
    assert "abs_path" not in rendered


def test_search_and_library_stats_via_mcp(settings):
    stats, _ = _call(settings, "library_stats")
    assert stats["ok"] and "library" in stats and "quota" not in stats
    synced, _ = _call(settings, "sync_library", {"force": True})
    assert synced["ok"] is False or synced.get("user_source") == "unavailable"
    found, _ = _call(settings, "search_assets", {"query": "火焰 爆炸", "limit": 5})
    assert found["ok"]
