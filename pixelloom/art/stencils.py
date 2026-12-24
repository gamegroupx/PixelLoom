"""Stencil 部件库：手绘 ASCII 像素网格部件（角色角色化映射到调色板角色）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

STENCIL_DIR = Path(__file__).resolve().parent / "stencils"
DEFAULT_CHARS = {
    "O": "outline",
    "D": "dark",
    "E": "edge",
    "M": "mid",
    "H": "hot",
    "C": "core",
    "S": "spark",
    "G": "glow",
    "K": "smoke",
}
_CACHE: dict[str, dict] | None = None


class StencilError(ValueError):
    pass


def _normalize_stencil(raw: dict) -> dict:
    sid = str(raw.get("id") or "").strip()
    if not sid:
        raise StencilError("stencil missing id")
    grid = raw.get("grid")
    if not isinstance(grid, list) or not grid or not all(isinstance(r, str) for r in grid):
        raise StencilError(f"stencil {sid}: grid 必须是非空字符串数组")
    width = max(len(r) for r in grid)
    if width <= 0 or width > 128 or len(grid) > 128:
        raise StencilError(f"stencil {sid}: 尺寸非法")
    rows = [r.ljust(width, ".") for r in grid]
    chars = dict(DEFAULT_CHARS)
    if isinstance(raw.get("chars"), dict):
        chars.update({str(k)[0] if str(k) else "": str(v) for k, v in raw["chars"].items()})
    out = dict(raw)
    out.update(
        {
            "id": sid,
            "size": {"w": width, "h": len(rows)},
            "grid": rows,
            "chars": chars,
            "tags": list(raw.get("tags") or []),
            "license": raw.get("license", "original"),
        }
    )
    return out


def load_stencils(force: bool = False) -> dict[str, dict]:
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    out: dict[str, dict] = {}
    if STENCIL_DIR.is_dir():
        for p in sorted(STENCIL_DIR.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise StencilError(f"stencil pack {p.name} 解析失败：{exc}") from exc
            items = data.get("stencils") if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise StencilError(f"stencil pack {p.name} 缺少 stencils 数组")
            for raw in items:
                st = _normalize_stencil(raw)
                if st["id"] in out:
                    raise StencilError(f"duplicate stencil id: {st['id']}")
                out[st["id"]] = st
    _CACHE = out
    return out


def get_stencil(sid: str) -> dict | None:
    return load_stencils().get(str(sid))


def list_stencils(*, category: str | None = None, tag: str | None = None) -> list[dict]:
    out = []
    for st in load_stencils().values():
        if category and st.get("category") != category:
            continue
        if tag and tag not in st.get("tags", []):
            continue
        out.append(st)
    return out


def stencil_meta(st: dict) -> dict:
    return {
        "id": st["id"],
        "size": st["size"],
        "category": st.get("category", ""),
        "tags": st.get("tags", []),
        "chars": st["chars"],
    }
