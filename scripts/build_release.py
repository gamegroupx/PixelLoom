#!/usr/bin/env python3
"""打包发布附件：源码/工作包与全量生成资产包（用于 GitHub Release）。

    python scripts/build_release.py --mode source   # dist/pixelloom-<version>.zip
    python scripts/build_release.py --mode assets   # dist/pixelloom-assets-<version>.zip（需先生成 factory_v2）
    python scripts/build_release.py --mode all
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pixelloom import __version__  # noqa: E402

EXCLUDE_DIRS = {
    ".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "output", "dist", ".workbuddy", "node_modules", "factory_v1", "factory_v2",
}
EXCLUDE_FILE_NAMES = {".DS_Store", "pixelloom.toml.local"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".log", ".tmp")


def _skip_source_file(rel: Path) -> bool:
    if rel.name in EXCLUDE_FILE_NAMES or rel.name.endswith(EXCLUDE_SUFFIXES):
        return True
    return False


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_sums(path: Path) -> None:
    digest = _sha256(path)
    sums = path.with_name(path.name + ".sha256")
    sums.write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    print(f"✔ {path.name}  {path.stat().st_size / 1024 / 1024:.2f} MB")
    print(f"  sha256: {digest}")
    print(f"  checksum: {sums}")


def build_source(dist: Path) -> Path:
    dist.mkdir(parents=True, exist_ok=True)
    out = dist / f"pixelloom-{__version__}.zip"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(ROOT.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT)
            if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]) or (rel.parts and rel.parts[0] in EXCLUDE_DIRS):
                continue
            if _skip_source_file(rel):
                continue
            zf.write(path, arcname=(Path(f"pixelloom-{__version__}") / rel).as_posix())
    _write_sums(out)
    return out


def build_assets(dist: Path) -> Path:
    src = ROOT / "pixelloom" / "factory_v2"
    if not (src / "manifest.json").is_file():
        raise SystemExit("未找到 pixelloom/factory_v2/manifest.json：请先运行 python -m pixelloom.expansion.pipeline p4 生成全量资产")
    dist.mkdir(parents=True, exist_ok=True)
    out = dist / f"pixelloom-assets-{__version__}.zip"
    top = f"pixelloom-assets-{__version__}"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(src.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".tmp"):
                continue
            rel = path.relative_to(src)
            zf.write(path, arcname=(Path(top) / rel).as_posix())
    _write_sums(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="打包 PixelLoom 发布附件")
    ap.add_argument("--mode", choices=["source", "assets", "all"], default="source")
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    args = ap.parse_args()
    dist = Path(args.dist).expanduser().resolve()
    if args.mode in ("source", "all"):
        build_source(dist)
    if args.mode in ("assets", "all"):
        build_assets(dist)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
