"""扫描器：遍历素材目录，抽取元数据，生成描述卡与倒排索引。

设计原则：
- 原始文件只读，绝不移动、不改名、不转码；
- 索引幂等，删掉索引目录重跑一遍就是全新库；
- 目录结构当作分类线索，但只在「分类」/「标签」字段上体现，不做强制约束。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import db, text
from ..config import Settings

# 支持的扩展名 -> 模态
EXT_MODALITY: dict[str, str] = {}
for _exts, _mod in [
    ("wav mp3 flac ogg oga m4a aac aiff aif opus wma", "audio"),
    ("png jpg jpeg webp gif bmp tif tiff avif svg exr hdr psd", "image"),
    ("mp4 mov mkv avi webm m4v flv wmv", "video"),
    ("fbx obj glb gltf blend stl dae 3ds abc usd usdz", "model3d"),
    ("bvh c3d trc amc asf", "motion"),
]:
    for _e in _exts.split():
        EXT_MODALITY["." + _e] = _mod

VOICE_HINTS = ("人声", "语音", "台词", "配音", "对白", "voice", "vocal", "dialog", "旁白")
BGM_HINTS = ("bgm", "music", "音乐", "配乐", "背景", "ost", "song")

# 去掉文件名尾部的水印式后缀，如「打开菜单1－xh20070511」
_NOISE_SUFFIX = re.compile(r"[－\-_\s]*[a-zA-Z]{2,6}\d{6,8}$")

WORKERS = 8


def clean_name(stem: str) -> str:
    cleaned = _NOISE_SUFFIX.sub("", stem).strip(" －-_")
    return cleaned or stem


def guess_subtype(modality: str, lowered_path: str) -> str | None:
    if modality == "audio":
        if any(h in lowered_path for h in VOICE_HINTS):
            return "voice"
        if any(h in lowered_path for h in BGM_HINTS):
            return "bgm"
        return "sfx"
    return None


def make_id(rel_path: str) -> str:
    return "a_" + hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:12]


def probe_audio(path: Path) -> dict:
    try:
        import soundfile as sf

        info = sf.info(str(path))
        return {
            "duration": round(float(info.duration), 3),
            "samplerate": int(info.samplerate),
            "channels": int(info.channels),
        }
    except Exception:
        return {}


def probe_image(path: Path) -> dict:
    try:
        from PIL import Image

        with Image.open(str(path)) as im:
            return {"width": im.width, "height": im.height}
    except Exception:
        return {}


def build_record(settings: Settings, path: Path, root: Path | None = None, prefix: str = "") -> dict | None:
    root = root or settings.library_root
    rel = path.relative_to(root).as_posix()
    if prefix:
        rel = f"{prefix}/{rel}"
    ext = path.suffix.lower()
    modality = EXT_MODALITY.get(ext)
    if modality is None:
        return None

    try:
        st = path.stat()
    except OSError:
        return None

    segs = list(Path(rel).parts[:-1])
    name = clean_name(path.stem)
    # 纯数字文件名（素材包里很常见）单独看毫无意义，用上级目录补足语义
    if segs and re.fullmatch(r"[\d\s._\-]*\d[\d\s._\-]*", name):
        name = f"{segs[-1]}-{name}"
    lowered = rel.lower()

    meta: dict = {}
    if modality == "audio":
        meta = probe_audio(path)
    elif modality == "image":
        meta = probe_image(path)

    tags: list[str] = []
    for seg in segs:
        seg = seg.strip()
        if seg and seg not in tags:
            tags.append(seg)

    desc = " ".join(p for p in [name, " ".join(segs)] if p).strip()

    return {
        "id": make_id(rel),
        "rel_path": rel,
        "abs_path": str(path),
        "name": name,
        "ext": ext,
        "modality": modality,
        "subtype": guess_subtype(modality, lowered),
        "category": segs[0] if segs else "未分类",
        "path_segs": json.dumps(segs, ensure_ascii=False),
        "size": st.st_size,
        "mtime": st.st_mtime,
        "duration": meta.get("duration"),
        "samplerate": meta.get("samplerate"),
        "channels": meta.get("channels"),
        "width": meta.get("width"),
        "height": meta.get("height"),
        "desc": desc,
        "tags": json.dumps(tags, ensure_ascii=False),
        "indexed_at": time.time(),
    }


def build_terms(rec: dict, manual_tags: list[str] | None = None) -> list[tuple[str, str, float]]:
    """权重层级：手动标签 > 文件名 > 目录路径。"""
    weights: dict[str, float] = {}

    for tag in manual_tags or []:
        for tok, w in text.token_weights(tag).items():
            val = w * 2.4
            if weights.get(tok, 0.0) < val:
                weights[tok] = val

    for tok, w in text.token_weights(rec["name"]).items():
        if weights.get(tok, 0.0) < w * 3.0:
            weights[tok] = w * 3.0

    segs = rec["path_segs"]
    if isinstance(segs, str):
        segs = json.loads(segs)
    for seg in segs:
        for tok, w in text.token_weights(seg).items():
            val = w * 1.6
            if weights.get(tok, 0.0) < val:
                weights[tok] = val

    return [(tok, rec["id"], round(w, 3)) for tok, w in weights.items()]


def scan(settings: Settings, full: bool = False, progress=None) -> dict:
    from . import sources as sources_mod

    conn = db.connect(settings.library_db_path)
    started = time.time()
    added = updated = skipped = unsupported = 0
    seen: set[str] = set()

    existing: dict[str, tuple[str, int, float]] = {}
    if not full:
        for row in conn.execute("SELECT rel_path, id, size, mtime FROM assets"):
            existing[row["rel_path"]] = (row["id"], row["size"], row["mtime"])

    roots = sources_mod.scan_roots(settings, conn)
    files: list[tuple[Path, Path, str]] = []
    missing_prefixes: list[str] = []
    for root, prefix in roots:
        if not root.is_dir():
            # 目录暂时不在（如移动硬盘未挂载）：保留其已索引素材，不做删除
            if prefix:
                missing_prefixes.append(prefix + "/")
            continue
        for p in root.rglob("*"):
            if p.is_file() and not any(
                part.startswith(".") for part in p.relative_to(root).parts
            ):
                files.append((p, root, prefix))
    total = len(files)

    todo: list[tuple[Path, Path, str]] = []
    for path, root, prefix in files:
        rel = path.relative_to(root).as_posix()
        if prefix:
            rel = f"{prefix}/{rel}"
        seen.add(rel)
        if path.suffix.lower() not in EXT_MODALITY:
            unsupported += 1
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        prev = existing.get(rel)
        if prev and prev[1] == st.st_size and abs(prev[2] - st.st_mtime) < 1e-6:
            skipped += 1
            continue
        todo.append((path, root, prefix))

    batch: list[dict] = []

    def flush() -> None:
        nonlocal batch
        if not batch:
            return
        conn.executemany(
            """INSERT INTO assets(id, rel_path, abs_path, name, ext, modality, subtype, category,
                path_segs, size, mtime, duration, samplerate, channels, width, height, desc, tags,
                manual_tags, indexed_at)
               VALUES(:id,:rel_path,:abs_path,:name,:ext,:modality,:subtype,:category,:path_segs,
                :size,:mtime,:duration,:samplerate,:channels,:width,:height,:desc,:tags,'[]',:indexed_at)
               ON CONFLICT(rel_path) DO UPDATE SET
                abs_path=excluded.abs_path, name=excluded.name, ext=excluded.ext,
                modality=excluded.modality, subtype=excluded.subtype, category=excluded.category,
                path_segs=excluded.path_segs, size=excluded.size, mtime=excluded.mtime,
                duration=excluded.duration, samplerate=excluded.samplerate,
                channels=excluded.channels, width=excluded.width, height=excluded.height,
                desc=excluded.desc, tags=excluded.tags, indexed_at=excluded.indexed_at""",
            batch,
        )
        ids = [r["id"] for r in batch]
        manual: dict[str, list[str]] = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i : i + 400]
            q = f"SELECT id, manual_tags FROM assets WHERE id IN ({','.join('?' * len(chunk))})"
            for row in conn.execute(q, chunk):
                manual[row["id"]] = json.loads(row["manual_tags"] or "[]")

        conn.executemany("DELETE FROM asset_terms WHERE asset_id=?", [(i,) for i in ids])
        term_rows: list[tuple[str, str, float]] = []
        for rec in batch:
            term_rows.extend(build_terms(rec, manual.get(rec["id"])))
        conn.executemany(
            "INSERT OR REPLACE INTO asset_terms(term, asset_id, w) VALUES(?,?,?)", term_rows
        )
        conn.commit()
        batch = []

    processed = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for rec in pool.map(lambda t: build_record(settings, t[0], t[1], t[2]), todo, chunksize=16):
            processed += 1
            if rec is None:
                continue
            if rec["rel_path"] in existing:
                updated += 1
            else:
                added += 1
            batch.append(rec)
            if len(batch) >= 500:
                flush()
            if progress and processed % 200 == 0:
                progress(processed, len(todo))

    flush()

    removed = 0
    for rel_path, (asset_id, _s, _m) in existing.items():
        if rel_path in seen:
            continue
        if any(rel_path.startswith(p) for p in missing_prefixes):
            continue
        conn.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        conn.execute("DELETE FROM asset_terms WHERE asset_id=?", (asset_id,))
        removed += 1
    conn.commit()

    db.set_meta(conn, "last_scan_at", str(int(time.time())))
    counts = {
        row["modality"]: row["n"]
        for row in conn.execute("SELECT modality, COUNT(*) AS n FROM assets GROUP BY modality")
    }
    db.set_meta(conn, "counts", json.dumps(counts, ensure_ascii=False))
    conn.close()

    return {
        "total_files": total,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "unsupported": unsupported,
        "removed": removed,
        "by_modality": counts,
        "sources": len(roots),
        "missing_sources": missing_prefixes,
        "seconds": round(time.time() - started, 2),
    }


def index_one(settings: Settings, path: Path) -> dict | None:
    """单文件入库（上传后立即调用）。"""
    rec = build_record(settings, path)
    if rec is None:
        return None
    conn = db.connect(settings.library_db_path)
    prev = conn.execute(
        "SELECT manual_tags FROM assets WHERE rel_path=?", (rec["rel_path"],)
    ).fetchone()
    manual = json.loads(prev["manual_tags"] or "[]") if prev else []

    conn.execute(
        """INSERT INTO assets(id, rel_path, abs_path, name, ext, modality, subtype, category,
            path_segs, size, mtime, duration, samplerate, channels, width, height, desc, tags,
            manual_tags, indexed_at)
           VALUES(:id,:rel_path,:abs_path,:name,:ext,:modality,:subtype,:category,:path_segs,
            :size,:mtime,:duration,:samplerate,:channels,:width,:height,:desc,:tags,'[]',:indexed_at)
           ON CONFLICT(rel_path) DO UPDATE SET
            size=excluded.size, mtime=excluded.mtime, desc=excluded.desc, tags=excluded.tags""",
        rec,
    )
    conn.execute("DELETE FROM asset_terms WHERE asset_id=?", (rec["id"],))
    conn.executemany(
        "INSERT OR REPLACE INTO asset_terms(term, asset_id, w) VALUES(?,?,?)",
        build_terms(rec, manual),
    )
    conn.commit()
    conn.close()
    return rec
