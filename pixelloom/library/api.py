"""本地素材库 API：浏览、检索、媒体流、目录源、扫描与上传。

挂载在 PixelLoom 主服务的 `/library` 前缀下，前端页面位于 `/library/`。
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from .. import __version__
from ..config import Settings
from . import db, llm, scan, search, sources, text, waveform

_LLM_CACHE: OrderedDict[str, dict] = OrderedDict()


class TagsBody(BaseModel):
    tags: list[str]


class SearchBody(BaseModel):
    query: str = ""
    modality: str | None = None
    category: str | None = None
    subtype: str | None = None
    limit: int = 30
    offset: int = 0


class SourceBody(BaseModel):
    path: str
    label: str | None = None


def create_library_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/library", tags=["library"])

    scan_state = {"running": False, "done": 0, "total": 0, "result": None, "error": None}
    scan_lock = threading.Lock()

    def get_conn():
        return db.connect(settings.library_db_path)

    def asset_or_404(conn, asset_id: str) -> dict:
        row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            raise HTTPException(404, "asset not found")
        return search._row_to_asset(row)

    def _base() -> str:
        return f"{settings.base_url}/library"

    # ---------------------------------------------------------------- 页面与静态
    @router.get("/", include_in_schema=False)
    def index():
        page = settings.library_web_dir / "index.html"
        if not page.exists():
            return HTMLResponse("<h1>PixelLoom 素材库</h1><p>页面资源缺失</p>", status_code=500)
        return FileResponse(page)

    @router.get("", include_in_schema=False)
    def index_no_slash():
        return RedirectResponse(url="/library/", status_code=307)

    @router.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    # ---------------------------------------------------------------- 基础信息
    @router.get("/api/v1/stats")
    def stats():
        conn = get_conn()
        try:
            return search.stats(conn)
        finally:
            conn.close()

    @router.get("/api/v1/config")
    def config():
        llm_state = llm.status(settings)
        return {
            "version": __version__,
            "library_root": str(settings.library_root),
            "base_url": _base(),
            "llm_enabled": llm_state["enabled"],
            "llm": llm_state,
            "page_size": settings.page_size,
        }

    @router.get("/api/v1/categories")
    def categories():
        conn = get_conn()
        try:
            return {"tree": search.category_tree(conn)}
        finally:
            conn.close()

    @router.get("/api/v1/assets")
    def list_assets(
        modality: str | None = None,
        category: str | None = None,
        subtype: str | None = None,
        sort: str = "path",
        limit: int = Query(30, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        conn = get_conn()
        try:
            return search.browse(
                settings, conn, modality=modality, category=category,
                subtype=subtype, sort=sort, limit=limit, offset=offset,
            )
        finally:
            conn.close()

    @router.get("/api/v1/assets/{asset_id}")
    def get_asset(asset_id: str):
        conn = get_conn()
        try:
            return asset_or_404(conn, asset_id)
        finally:
            conn.close()

    @router.get("/api/v1/assets/{asset_id}/file")
    def get_file(asset_id: str, request: Request, download: int = 0):
        conn = get_conn()
        try:
            asset = asset_or_404(conn, asset_id)
        finally:
            conn.close()

        path = Path(asset["abs_path"])
        if not path.exists():
            raise HTTPException(404, "file missing on disk")

        media = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if download:
            return FileResponse(path, media_type=media, filename=path.name)

        file_size = path.stat().st_size
        range_header = request.headers.get("range")
        if not range_header:
            return FileResponse(path, media_type=media, headers={"Accept-Ranges": "bytes"})

        m = re.match(r"bytes=(\d*)-(\d*)", range_header)
        if not m:
            return FileResponse(path, media_type=media, headers={"Accept-Ranges": "bytes"})

        start = int(m.group(1)) if m.group(1) else 0
        end = int(m.group(2)) if m.group(2) else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            raise HTTPException(416, "range not satisfiable")

        length = end - start + 1

        def stream():
            with open(path, "rb") as fh:
                fh.seek(start)
                left = length
                while left > 0:
                    chunk = fh.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk

        return StreamingResponse(
            stream(),
            status_code=206,
            media_type=media,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
            },
        )

    @router.get("/api/v1/assets/{asset_id}/wave")
    def get_wave(asset_id: str, w: int = Query(1200, ge=200, le=4000), h: int = Query(160, ge=40, le=600)):
        conn = get_conn()
        try:
            asset = asset_or_404(conn, asset_id)
        finally:
            conn.close()

        if asset["modality"] != "audio":
            raise HTTPException(400, "waveform only for audio")

        out = settings.library_wave_dir / f"{asset_id}-{w}x{h}-{waveform.CACHE_VERSION}.png"
        ok = waveform.render(Path(asset["abs_path"]), out, width=w, height=h)
        if not ok:
            raise HTTPException(500, "cannot decode audio")
        return FileResponse(out, media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @router.post("/api/v1/assets/{asset_id}/tags")
    def set_tags(asset_id: str, body: TagsBody):
        conn = get_conn()
        try:
            asset_or_404(conn, asset_id)
            clean = [t.strip() for t in body.tags if t.strip()]
            conn.execute("UPDATE assets SET manual_tags=? WHERE id=?", (json.dumps(clean, ensure_ascii=False), asset_id))
            row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            conn.execute("DELETE FROM asset_terms WHERE asset_id=?", (asset_id,))
            conn.executemany(
                "INSERT OR REPLACE INTO asset_terms(term, asset_id, w) VALUES(?,?,?)",
                scan.build_terms(search._row_to_asset(row), clean),
            )
            conn.commit()
            return {"ok": True, "tags": clean}
        finally:
            conn.close()

    # ---------------------------------------------------------------- 检索
    def build_terms(query: str) -> tuple[dict[str, float], dict | None]:
        terms = text.expand(query, settings.synonyms_enabled)
        parsed = None
        if llm.available(settings):
            cached = _LLM_CACHE.get(query)
            if cached is None:
                cached = llm.parse_query(query, settings) or {}
                _LLM_CACHE[query] = cached
                if len(_LLM_CACHE) > 200:
                    _LLM_CACHE.popitem(last=False)
            parsed = cached or None
            if parsed:
                for kw in parsed.get("keywords", []):
                    for tok, w in text.token_weights(kw).items():
                        terms[tok] = max(terms.get(tok, 0.0), w * 1.1)
                for syn in parsed.get("synonyms", []):
                    for tok, w in text.token_weights(syn).items():
                        terms[tok] = max(terms.get(tok, 0.0), w * 0.6)
        return terms, parsed

    def run_search(body: SearchBody) -> dict:
        terms, parsed = build_terms(body.query)
        modality = body.modality or (parsed or {}).get("modality") or None
        conn = get_conn()
        try:
            result = search.search(
                settings, conn, body.query, modality=modality, category=body.category,
                subtype=body.subtype, limit=body.limit, offset=body.offset, terms=terms,
            )
        finally:
            conn.close()
        result["llm_used"] = bool(parsed)
        result["llm_slots"] = (parsed or {}).get("slots") or {}
        return result

    @router.get("/api/v1/search")
    def search_get(
        q: str = "",
        modality: str | None = None,
        category: str | None = None,
        subtype: str | None = None,
        limit: int = Query(20, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        return run_search(
            SearchBody(
                query=q, modality=modality, category=category,
                subtype=subtype, limit=limit, offset=offset,
            )
        )

    @router.post("/api/v1/search")
    def search_post(body: SearchBody):
        return run_search(body)

    # ---------------------------------------------------------------- 素材源
    @router.get("/api/v1/sources")
    def list_sources():
        conn = get_conn()
        try:
            return {
                "main": {"root": str(settings.library_root), "label": "主目录"},
                "sources": sources.list_sources(conn),
            }
        finally:
            conn.close()

    @router.post("/api/v1/sources")
    def add_source(body: SourceBody):
        conn = get_conn()
        try:
            rec = sources.add_source(settings, conn, body.path, body.label)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            conn.close()
        _start_scan(full=False)
        return {"ok": True, "source": rec, "scan": "started"}

    @router.delete("/api/v1/sources/{source_id}")
    def remove_source(source_id: str):
        conn = get_conn()
        try:
            return {"ok": True, **sources.remove_source(conn, source_id)}
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        finally:
            conn.close()

    def _pick_folder_dialog() -> str | None:
        title = "选择要识别的素材文件夹"
        try:
            if sys.platform == "darwin":
                script = f'POSIX path of (choose folder with prompt "{title}")'
                proc = subprocess.run(
                    ["osascript", "-e", script], capture_output=True, text=True, timeout=180
                )
                return proc.stdout.strip().rstrip("/") if proc.returncode == 0 else None
            if sys.platform == "win32":
                ps = (
                    "Add-Type -AssemblyName System.Windows.Forms;"
                    f"$f=New-Object System.Windows.Forms.FolderBrowserDialog;$f.Description='{title}';"
                    "if($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){$f.SelectedPath}"
                )
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps],
                    capture_output=True, text=True, timeout=180,
                )
                return proc.stdout.strip() or None
            for cmd in (
                ["zenity", "--file-selection", "--directory", f"--title={title}"],
                ["kdialog", "--getexistingdirectory", "."],
            ):
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                except FileNotFoundError:
                    continue
                return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
        except (subprocess.TimeoutExpired, OSError):
            return None
        raise HTTPException(501, "当前系统没有可用的文件夹选择器，请手动填写路径")

    @router.post("/api/v1/sources/pick")
    def pick_source():
        path = _pick_folder_dialog()
        if not path:
            return {"ok": False, "cancelled": True}
        conn = get_conn()
        try:
            rec = sources.add_source(settings, conn, path)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            conn.close()
        _start_scan(full=False)
        return {"ok": True, "source": rec, "scan": "started"}

    # ---------------------------------------------------------------- 扫描与上传
    def _start_scan(full: bool = False) -> dict:
        with scan_lock:
            if scan_state["running"]:
                return {"ok": False, "reason": "scan already running", "state": scan_state}
            scan_state.update({"running": True, "done": 0, "total": 0, "result": None, "error": None})

        def worker():
            def progress(done: int, total: int):
                scan_state["done"] = done
                scan_state["total"] = total

            try:
                res = scan.scan(settings, full=full, progress=progress)
                scan_state["result"] = res
            except Exception as exc:  # noqa: BLE001
                scan_state["error"] = str(exc)
            finally:
                scan_state["running"] = False

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "state": scan_state}

    @router.post("/api/v1/scan")
    def trigger_scan(full: bool = False):
        return _start_scan(full=full)

    @router.get("/api/v1/scan/status")
    def scan_status():
        return scan_state

    @router.post("/api/v1/upload")
    async def upload(file: UploadFile = File(...), subdir: str = Form("_uploads")):
        safe_sub = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff/_-]", "", subdir).strip("/") or "_uploads"
        target_dir = settings.library_root / safe_sub
        target_dir.mkdir(parents=True, exist_ok=True)

        raw_name = Path(file.filename or "unnamed").name
        stem, ext = os.path.splitext(raw_name)
        dest = target_dir / raw_name
        if dest.exists():
            dest = target_dir / f"{stem}-{uuid.uuid4().hex[:6]}{ext}"

        with dest.open("wb") as fh:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)

        rec = scan.index_one(settings, dest)
        if rec is None:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, f"unsupported file type: {ext}")

        return {"ok": True, "asset_id": rec["id"], "rel_path": rec["rel_path"], "name": rec["name"]}

    # ---------------------------------------------------------------- 能力发现
    @router.get("/api/v1/discovery")
    def discovery():
        conn = get_conn()
        try:
            st = search.stats(conn)
            srcs = sources.list_sources(conn)
        finally:
            conn.close()
        formats: dict[str, list[str]] = {}
        for ext, mod in scan.EXT_MODALITY.items():
            formats.setdefault(mod, []).append(ext)
        base = _base()
        return {
            "product": "PixelLoom 素材库",
            "version": __version__,
            "tagline": "本地多模态素材管理器：一句话检索音效/人声/音乐/图片/视频/3D，返回可直接使用的本地路径。",
            "base_url": base,
            "capabilities": {
                "totals": st["by_modality"],
                "formats": {m: sorted(ex) for m, ex in formats.items()},
                "audio_subtypes": {"voice": "人声/配音/台词", "bgm": "背景音乐", "sfx": "音效"},
                "sources": [{"label": s["label"], "root": s["root"], "assets": s["assets"]} for s in srcs],
            },
            "endpoints": [
                {"method": "GET", "path": "/library/api/v1/search", "desc": "一句话检索", "params": "q, modality, subtype, category, limit, offset"},
                {"method": "POST", "path": "/library/api/v1/search", "desc": "结构化检索"},
                {"method": "GET", "path": "/library/api/v1/assets", "desc": "浏览/筛选"},
                {"method": "GET", "path": "/library/api/v1/assets/{id}", "desc": "素材元数据与标签"},
                {"method": "GET", "path": "/library/api/v1/assets/{id}/file", "desc": "媒体文件流（支持 Range）"},
                {"method": "GET", "path": "/library/api/v1/assets/{id}/wave", "desc": "音频波形 PNG"},
                {"method": "POST", "path": "/library/api/v1/assets/{id}/tags", "desc": "设置手动标签"},
                {"method": "GET", "path": "/library/api/v1/categories", "desc": "分类树"},
                {"method": "GET", "path": "/library/api/v1/stats", "desc": "库统计"},
                {"method": "GET", "path": "/library/api/v1/sources", "desc": "已注册目录源"},
                {"method": "POST", "path": "/library/api/v1/sources", "desc": "注册任意目录"},
                {"method": "DELETE", "path": "/library/api/v1/sources/{id}", "desc": "移除目录源"},
                {"method": "POST", "path": "/library/api/v1/scan", "desc": "触发后台重扫"},
                {"method": "POST", "path": "/library/api/v1/upload", "desc": "上传文件入库（multipart）"},
            ],
            "examples": {
                "curl": f"curl '{base}/api/v1/search?q=男声%20洞穴%20战斗&modality=audio&limit=5'",
            },
        }

    return router
