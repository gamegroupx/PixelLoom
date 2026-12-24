"""外部素材源：把任意目录注册进同一个索引。

主目录（library.root）始终是默认源；这里管理额外注册的目录。
外部源的文件在索引里带 "<label>/" 前缀，因此分类树、筛选、搜索
与主目录素材完全同构，调用方无需关心文件来自哪个源。
"""
from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path

from ..config import Settings


def make_source_id(root: Path) -> str:
    return "s_" + hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:10]


def list_sources(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for row in conn.execute("SELECT * FROM sources ORDER BY created_at"):
        root = Path(row["root"])
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM assets WHERE rel_path LIKE ?",
            (row["label"] + "/%",),
        ).fetchone()["n"]
        out.append(
            {
                "id": row["id"],
                "root": row["root"],
                "label": row["label"],
                "created_at": row["created_at"],
                "exists": root.is_dir(),
                "assets": n,
            }
        )
    return out


def add_source(
    settings: Settings,
    conn: sqlite3.Connection,
    path: str,
    label: str | None = None,
) -> dict:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"目录不存在：{root}")
    if root == settings.library_root or settings.library_root in root.parents:
        raise ValueError("该目录已在主素材目录内，无需重复注册")
    if root in settings.library_root.parents:
        raise ValueError("不能注册主素材目录的上级目录")

    for row in conn.execute("SELECT root FROM sources"):
        other = Path(row["root"])
        if root == other or root in other.parents or other in root.parents:
            raise ValueError(f"与已注册目录重叠：{other}")

    label = (label or root.name).strip()
    if not label or "/" in label or label.startswith("."):
        raise ValueError("名称不能为空、不能含 '/'、不能以 '.' 开头")
    if conn.execute("SELECT 1 FROM sources WHERE label=?", (label,)).fetchone():
        raise ValueError(f"名称已被占用：{label}")
    if conn.execute(
        "SELECT 1 FROM assets WHERE rel_path LIKE ? LIMIT 1", (label + "/%",)
    ).fetchone():
        raise ValueError(f"主目录里已有同名顶层目录「{label}」，请换一个名称（--label）")

    rec = {
        "id": make_source_id(root),
        "root": str(root),
        "label": label,
        "created_at": time.time(),
    }
    conn.execute(
        "INSERT INTO sources(id, root, label, created_at)"
        " VALUES(:id,:root,:label,:created_at)",
        rec,
    )
    conn.commit()
    return rec


def remove_source(conn: sqlite3.Connection, source_id: str) -> dict:
    row = conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
    if not row:
        row = conn.execute("SELECT * FROM sources WHERE label=?", (source_id,)).fetchone()
    if not row:
        raise ValueError(f"素材源不存在：{source_id}")

    prefix = row["label"] + "/%"
    ids = [r["id"] for r in conn.execute("SELECT id FROM assets WHERE rel_path LIKE ?", (prefix,))]
    for i in range(0, len(ids), 400):
        chunk = ids[i : i + 400]
        ph = ",".join("?" * len(chunk))
        conn.execute(f"DELETE FROM asset_terms WHERE asset_id IN ({ph})", chunk)
        conn.execute(f"DELETE FROM assets WHERE id IN ({ph})", chunk)
    conn.execute("DELETE FROM sources WHERE id=?", (row["id"],))
    conn.commit()
    return {"id": row["id"], "label": row["label"], "removed_assets": len(ids)}


def scan_roots(settings: Settings, conn: sqlite3.Connection) -> list[tuple[Path, str]]:
    """(目录, rel_path 前缀) 列表，主目录在前。"""
    roots = [(settings.library_root, "")]
    for row in conn.execute("SELECT root, label FROM sources ORDER BY created_at"):
        roots.append((Path(row["root"]), row["label"]))
    return roots