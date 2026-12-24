"""色彩单元（PaletteUnit）加载、校验与检索。

内置 JSON 位于 palettes/builtin/，按包发布；额外目录（PIXELLOOM_PALETTE_DIR 或参数）
可扩展。调色板是「带语义角色的色阶」，原子只引用角色名。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable

from ..spec.validate import validate_palette

PKG_DIR = Path(__file__).resolve().parent
BUILTIN_DIR = PKG_DIR / "builtin"

_CACHE: dict[str, dict] = {}
_CACHE_SIG: tuple = ()


def _palette_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.json"))


def extra_palette_dirs(extra: Iterable[str | Path] | None = None) -> tuple[Path, ...]:
    dirs: list[Path] = []
    env = os.environ.get("PIXELLOOM_PALETTE_DIR", "")
    if env:
        dirs.append(Path(env).expanduser())
    for item in extra or []:
        if item:
            dirs.append(Path(item).expanduser())
    return tuple(dirs)


def load_palettes(extra_dirs: Iterable[str | Path] | None = None, *, strict: bool = False) -> dict[str, dict]:
    """加载内置与扩展调色板；非法调色板在 strict=False 时跳过并记录在模块错误表。"""
    global _CACHE, _CACHE_SIG
    extras = extra_palette_dirs(extra_dirs)
    dirs = (BUILTIN_DIR,) + extras
    sig = tuple(
        (str(d), tuple((str(p), p.stat().st_mtime_ns) for p in _palette_files(d)))
        for d in dirs
    )
    if sig == _CACHE_SIG and _CACHE:
        return _CACHE
    loaded: dict[str, dict] = {}
    errors: list[dict] = []
    for directory in dirs:
        is_builtin = directory == BUILTIN_DIR
        for path in _palette_files(directory):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                entry = {"file": str(path), "errors": [{"path": "", "code": "E_PALETTE_JSON", "message": str(exc), "hint": "检查 JSON 格式"}]}
                errors.append(entry)
                if strict or is_builtin:
                    raise ValueError(f"调色板文件解析失败：{path}: {exc}") from exc
                continue
            errs = validate_palette(raw, set(loaded.keys()), file=path.name)
            if errs:
                if strict or is_builtin:
                    first = errs[0]
                    raise ValueError(f"调色板校验失败：{path.name} {first['path']} {first['code']} {first['message']}")
                errors.append({"file": str(path), "errors": errs})
                continue
            loaded[raw["id"]] = raw
    _CACHE = loaded
    _CACHE_SIG = sig
    _LAST_ERRORS[:] = errors
    return loaded


_LAST_ERRORS: list[dict] = []


def palette_errors() -> list[dict]:
    return list(_LAST_ERRORS)


def get_palette(palette_id: str, extra_dirs: Iterable[str | Path] | None = None) -> dict | None:
    return load_palettes(extra_dirs).get(palette_id)


def user_palette_dir(settings) -> Path:
    """用户色板目录（C-26）：随 settings.home 存放，自动并入调色板集合。"""
    return Path(settings.home) / "user_palettes"


def load_palettes_for(settings=None, extra_dirs: Iterable[str | Path] | None = None) -> dict[str, dict]:
    """内置 + 用户色板（settings.home/user_palettes）+ 额外目录。"""
    dirs: list[str | Path] = []
    if settings is not None:
        dirs.append(user_palette_dir(settings))
    if extra_dirs:
        dirs.extend(list(extra_dirs))
    return load_palettes(dirs or None)


def summarize(palette: dict) -> dict:
    return {
        "id": palette["id"],
        "name": palette["name"],
        "version": palette["version"],
        "element": palette.get("element", ""),
        "accent": palette.get("accent", ""),
        "intent": palette.get("intent", []),
        "tags": palette.get("tags", []),
        "usage": palette.get("usage", ""),
        "ramp": palette.get("ramp", []),
        "ramp_roles": palette.get("ramp_roles", []),
        "roles": palette.get("roles", {}),
    }


def list_palettes(
    intent: str | None = None,
    tag: str | None = None,
    element: str | None = None,
    extra_dirs: Iterable[str | Path] | None = None,
    detail: bool = False,
) -> list[dict]:
    palettes = load_palettes(extra_dirs)
    query = (intent or element or "").strip().lower()
    tag_q = (tag or "").strip().lower()
    out = []
    for pid in sorted(palettes.keys()):
        pal = palettes[pid]
        haystack = " ".join(
            [pid, pal.get("name", ""), pal.get("usage", "")]
            + list(pal.get("intent", []))
            + list(pal.get("tags", []))
        ).lower()
        if query and query not in haystack:
            continue
        if tag_q and tag_q not in [t.lower() for t in pal.get("tags", [])] and tag_q not in haystack:
            continue
        out.append(pal if detail else summarize(pal))
    return out
