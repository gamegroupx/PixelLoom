"""C-26 用户素材换皮与风格锚定：适配检查、用户色板、local:a_xxx 槽位合成。

约束：用户素材只读引用、不复制、不进入官方包；导出保留 external_refs 与 license=user_owned。
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path

import numpy as np

from ..catalog import db
from ..palettes import load_palettes, load_palettes_for, user_palette_dir
from ..spec import model

USER_REQUIRED_ROLES = ("core", "hot", "mid", "edge", "dark", "outline")
_LOCAL_REF_RE = re.compile(r"^(local:)?a_[a-z0-9]+$")


def normalize_ref(ref: str) -> str:
    ref = str(ref or "").strip()
    return ref[6:] if ref.startswith("local:") else ref


def _diag(path: str, code: str, message: str, hint: str = "", **extra) -> dict:
    out = {"path": path, "code": code, "message": message, "hint": hint}
    out.update(extra)
    return out


def _find_user_row(settings, asset_id: str):
    aid = normalize_ref(asset_id)
    conn = db.connect(settings.db_path)
    try:
        return conn.execute("SELECT * FROM fx_assets WHERE id=?", (aid,)).fetchone()
    finally:
        conn.close()


def _load_user_frames(path: str | Path, max_frames: int = 64) -> list[np.ndarray]:
    """读取用户素材为 RGBA 帧列表（静态图 1 帧，GIF/APNG/WebP 多帧）；只读。"""
    from PIL import Image

    p = Path(path)
    if not p.exists():
        return []
    frames: list[np.ndarray] = []
    try:
        with Image.open(p) as im:
            n = int(getattr(im, "n_frames", 1) or 1)
            n = max(1, min(n, max_frames))
            for i in range(n):
                try:
                    im.seek(i)
                except EOFError:
                    break
                frames.append(np.array(im.convert("RGBA"), dtype=np.uint8))
    except Exception:  # noqa: BLE001
        return []
    return frames


def _frame_metrics(frames: list[np.ndarray]) -> dict:
    first = frames[0]
    h, w = first.shape[:2]
    alpha_min, alpha_max = 255, 0
    color_set: set[tuple[int, int, int]] = set()
    for fr in frames[:8]:
        a = fr[..., 3]
        alpha_min = min(alpha_min, int(a.min()))
        alpha_max = max(alpha_max, int(a.max()))
        opaque = fr[..., :3][a > 0]
        if opaque.size:
            # 大图抽样，避免唯一色统计过慢
            step = max(1, opaque.shape[0] // 4096)
            sample = opaque[::step]
            for row in np.unique(sample, axis=0):
                color_set.add((int(row[0]), int(row[1]), int(row[2])))
                if len(color_set) > 512:
                    break
        if len(color_set) > 512:
            break
    return {
        "width": w,
        "height": h,
        "frame_count": len(frames),
        "color_count": len(color_set),
        "has_alpha": alpha_min < 255,
        "opaque_ratio": round(float((first[..., 3] > 0).mean()), 3),
    }


def _hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _mix(rgb: tuple[int, int, int], other: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(rgb, other))  # type: ignore[return-value]


def _extract_palette_dict(frames: list[np.ndarray], palette_id: str, name: str) -> dict:
    """从用户素材不透明像素按亮度分位取 5 色，补齐角色；单色/低对比素材自动派生可读色阶。"""
    pixels: list[tuple[int, int, int]] = []
    for fr in frames[:4]:
        opaque = fr[..., :3][fr[..., 3] > 0]
        if opaque.size:
            step = max(1, opaque.shape[0] // 8192)
            pixels.extend((int(r), int(g), int(b)) for r, g, b in opaque[::step])
    if not pixels:
        pixels = [(255, 255, 255), (200, 200, 200), (128, 128, 128), (64, 64, 64), (16, 16, 16)]

    def lum(rgb):
        r, g, b = rgb
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    pixels.sort(key=lum)
    n = len(pixels)

    def pick_rgb(q: float) -> tuple[int, int, int]:
        idx = min(n - 1, max(0, int(round(q * (n - 1)))))
        return pixels[idx]

    core_rgb, hot_rgb, mid_rgb, edge_rgb, dark_rgb = (pick_rgb(0.98), pick_rgb(0.78), pick_rgb(0.5), pick_rgb(0.24), pick_rgb(0.02))
    # 校验取色结果：亮度单调 + core/dark 对比度足够；否则按主色自动派生可读色阶
    from .element import contrast_ratio

    lums = [lum(c) for c in (core_rgb, hot_rgb, mid_rgb, edge_rgb, dark_rgb)]
    mono = all(b <= a + 2.0 for a, b in zip(lums, lums[1:]))
    if (not mono) or contrast_ratio(_hex(core_rgb), _hex(dark_rgb)) < 3.5:
        base = mid_rgb
        white, black = (255, 255, 255), (0, 0, 0)
        core_rgb = _mix(base, white, 0.72)
        hot_rgb = _mix(base, white, 0.4)
        mid_rgb = base
        edge_rgb = _mix(base, black, 0.45)
        dark_rgb = _mix(base, black, 0.8)
        outline_rgb = _mix(base, black, 0.92)
    else:
        outline_rgb = (max(0, dark_rgb[0] - 12), max(0, dark_rgb[1] - 12), max(0, dark_rgb[2] - 12))
    core, hot, mid, edge, dark, outline = (_hex(c) for c in (core_rgb, hot_rgb, mid_rgb, edge_rgb, dark_rgb, outline_rgb))
    return {
        "id": palette_id,
        "name": name,
        "version": 1,
        "element": "user",
        "accent": hot,
        "intent": ["用户色板", "取色", "换皮", "风格锚定"],
        "tags": ["user", "extracted", "palette", "swap"],
        "roles": {"core": core, "hot": hot, "mid": mid, "edge": edge, "dark": dark, "glow": hot, "smoke": mid, "spark": hot, "outline": outline},
        "ramp": [core, hot, mid, edge, dark],
        "ramp_roles": ["core", "hot", "mid", "edge", "dark"],
        "blend_hints": {"glow": "add", "core": "normal"},
        "usage": "由用户素材自动取色生成的用户色板（C-26）；只读绑定，不复制原素材。",
    }


def inspect_user_asset(settings, *, asset_id: str | None = None, path: str | None = None) -> dict:
    """适配检查（C-26）：尺寸/锚点、帧数/帧率、色数、循环、透明通道；warning 不阻断。"""
    errors: list[dict] = []
    warnings: list[dict] = []
    aid = ""
    source_path = ""
    row = None
    if asset_id:
        aid = normalize_ref(asset_id)
        row = _find_user_row(settings, aid)
        if row is None:
            errors.append(_diag("", "E_SWAP_ASSET_UNKNOWN", f"用户素材「{asset_id}」不在统一目录中", "先调用 sync_library 同步本地素材库，再用 search_assets(source='user') 查 asset_id"))
        elif row["source"] != "user":
            errors.append(_diag("", "E_SWAP_NOT_USER_ASSET", f"资产「{aid}」不是本地素材库用户素材（source={row['source']}）", "换皮只接受 source=user 的素材；系统生成素材请直接渲染"))
        else:
            source_path = row["abs_path"] or ""
            if not source_path:
                errors.append(_diag("", "E_SWAP_SOURCE_MISSING", "用户素材缺少本地路径", "重新 sync_library 以补齐路径"))
    elif path:
        p = Path(path).expanduser()
        source_path = str(p)
        aid = "a_" + __import__("hashlib").sha1(str(p).encode("utf-8")).hexdigest()[:12]
        if not p.exists():
            errors.append(_diag("", "E_SWAP_SOURCE_MISSING", f"素材文件不存在：{path}", "检查路径，或改用统一目录中的 asset_id"))
    else:
        errors.append(_diag("", "E_SWAP_INPUT", "需要 asset_id 或 path 之一", "例如 asset_id='a_xxxxxxxxxxxx'"))

    frames: list[np.ndarray] = []
    metrics: dict = {}
    image_format = ""
    if not errors:
        p = Path(source_path)
        try:
            from PIL import Image

            with Image.open(p) as im:
                image_format = str(im.format or "")
        except Exception as exc:  # noqa: BLE001
            errors.append(_diag("", "E_SWAP_SOURCE_UNREADABLE", f"素材无法打开：{exc.__class__.__name__}: {exc}", "确认是 PNG/GIF/WebP/JPEG 等 Pillow 可读图片"))
        if not errors:
            frames = _load_user_frames(source_path)
            if not frames:
                errors.append(_diag("", "E_SWAP_SOURCE_UNREADABLE", "素材解码失败", "确认文件完整且为常见图片格式"))
            else:
                metrics = _frame_metrics(frames)
    checks = {
        "width": metrics.get("width"),
        "height": metrics.get("height"),
        "frame_count": metrics.get("frame_count"),
        "fps": None,
        "loop": None,
        "color_count": metrics.get("color_count"),
        "has_alpha": metrics.get("has_alpha"),
        "format": image_format,
        "opaque_ratio": metrics.get("opaque_ratio"),
        "anchor": "center（未声明锚点，默认按画布中心对齐）",
    }
    if not errors:
        w, h = int(metrics["width"]), int(metrics["height"])
        if w < 8 or h < 8 or w > 256 or h > 256:
            warnings.append(_diag("", "W_SWAP_SIZE_RANGE", f"素材尺寸 {w}×{h} 超出推荐范围 8..256", "建议 16–128 像素；过大时 fit=contain 会自动等比缩小"))
        if w != h:
            warnings.append(_diag("", "W_SWAP_NON_SQUARE", f"素材不是正方形（{w}×{h}）", "确认锚点与系统特效中心一致；可用 fit=contain 保持比例"))
        if not metrics["has_alpha"]:
            warnings.append(_diag("", "W_SWAP_NO_ALPHA", "素材没有有效透明通道（全不透明）", "建议导出带透明底的 PNG；否则换皮会带矩形底板"))
        if int(metrics["color_count"] or 0) > 64:
            warnings.append(_diag("", "W_SWAP_MANY_COLORS", f"素材颜色数超过 64（约 {metrics['color_count']} 色）", "像素风建议 ≤32 色；用户色板取色仍可用，但风格可能与系统原子不统一"))
        if int(metrics["frame_count"]) > 1:
            warnings.append(_diag("", "W_SWAP_NO_FPS", f"素材含 {metrics['frame_count']} 帧但未声明 fps", "引擎侧按目标帧率播放；系统叠层仍按 spec.timing.fps 渲染"))
            warnings.append(_diag("", "W_SWAP_LOOP_UNKNOWN", "素材未声明是否循环", "确认序列帧首尾衔接；换皮默认按帧表循环/停留"))
        warnings.append(_diag("", "W_SWAP_ANCHOR_DEFAULT", "未读取到锚点元数据，默认按中心对齐", "如原素材锚点在脚底/枪口，请通过 spec 的 origin/anchors 调整"))
    suggested_palette = None
    if not errors:
        pal = _extract_palette_dict(frames, "user_" + aid[2:] if aid.startswith("a_") else "user_swap", f"用户色板·{aid}")
        suggested_palette = {"id": pal["id"], "name": pal["name"], "ramp": pal["ramp"], "roles": pal["roles"]}
    adaptation = {
        "recommended_fit": "contain" if (metrics.get("width", 0) > 64 or metrics.get("height", 0) > 64) else "native",
        "recommended_tone": "none",
        "recommended_anchor": "center",
        "suggested_palette": suggested_palette,
    }
    return {
        "ok": not errors,
        "asset_id": aid,
        "source_path": source_path,
        "user_owned": True,
        "copied": False,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "adaptation": adaptation,
    }


def _normalize_user_palette(raw: dict, palette_id: str, name: str) -> tuple[dict, list[dict]]:
    warnings: list[dict] = []
    roles = dict(raw.get("roles") or {})
    for opt in ("glow", "smoke", "spark"):
        if opt not in roles:
            roles[opt] = roles.get("hot") if opt in ("glow", "spark") else roles.get("mid")
            warnings.append(_diag(f"/roles/{opt}", "W_PALETTE_AUTOFILL", f"未提供可选角色 {opt}，已按色阶自动补齐", "建议显式填写 9 个角色以保持一致"))
    ramp_roles = ["core", "hot", "mid", "edge", "dark"]
    ramp = [roles.get(r, "") for r in ramp_roles]
    out = {
        "id": palette_id,
        "name": name or raw.get("name") or palette_id,
        "version": int(raw.get("version", 1) or 1),
        "element": raw.get("element") or "user",
        "accent": raw.get("accent") or roles.get("hot", ""),
        "intent": list(raw.get("intent") or ["用户色板", "换皮", "风格锚定"]),
        "tags": list(dict.fromkeys(list(raw.get("tags") or []) + ["user", "palette", "swap"])),
        "roles": roles,
        "ramp": raw.get("ramp") if isinstance(raw.get("ramp"), list) and len(raw.get("ramp", [])) >= 2 else ramp,
        "ramp_roles": raw.get("ramp_roles") if isinstance(raw.get("ramp_roles"), list) and len(raw.get("ramp_roles", [])) >= 2 else ramp_roles,
        "blend_hints": raw.get("blend_hints") or {"glow": "add", "core": "normal"},
        "usage": raw.get("usage") or "用户自定义色板（C-26 风格锚定）：绑定到系统原子与换皮特效，只读引用。",
    }
    return out, warnings


def save_user_palette(
    settings,
    *,
    palette: dict | None = None,
    asset_id: str | None = None,
    palette_id: str | None = None,
    name: str | None = None,
    force: bool = False,
) -> dict:
    """校验并保存用户色板（6 个必需角色 + 亮度单调 + core/dark 对比度）。"""
    from ..spec.validate import validate_palette
    from .element import palette_checks

    warnings: list[dict] = []
    errors: list[dict] = []
    source_frames: list[np.ndarray] = []
    source_id = normalize_ref(asset_id) if asset_id else None
    if palette is None:
        if not asset_id:
            return {"ok": False, "errors": [_diag("", "E_SWAP_INPUT", "需要 palette 对象或 asset_id（自动取色）", "例如 register_user_palette(asset_id='a_xxx')")], "warnings": []}
        insp = inspect_user_asset(settings, asset_id=asset_id)
        if not insp["ok"]:
            return {"ok": False, "errors": insp["errors"], "warnings": insp["warnings"]}
        source_frames = _load_user_frames(insp["source_path"])
        pid = palette_id or ("user_" + source_id[2:] if source_id and source_id.startswith("a_") else "user_swap")
        raw, warns = _normalize_user_palette(_extract_palette_dict(source_frames, pid, name or ""), pid, name or "")
        warnings.extend(warns)
    else:
        if not isinstance(palette, dict):
            return {"ok": False, "errors": [_diag("", "E_PALETTE_TYPE", "palette 必须是对象", "提供 roles/ramp 等字段")], "warnings": []}
        raw_in = copy.deepcopy(palette)
        pid = palette_id or raw_in.get("id") or ("user_" + source_id[2:] if source_id and source_id.startswith("a_") else "user_custom")
        if not isinstance(pid, str) or not model.PALETTE_ID_RE.match(pid):
            return {"ok": False, "errors": [_diag("/id", "E_PALETTE_REQUIRED", f"非法调色板 id「{pid}」", "小写字母/数字/下划线，例如 user_my_palette")], "warnings": []}
        raw_in["id"] = pid
        raw, warns = _normalize_user_palette(raw_in, pid, name or raw_in.get("name") or pid)
        warnings.extend(warns)
    # 6 个必需角色（用户色板要求比系统色板多 outline）
    roles = raw.get("roles") or {}
    for role in USER_REQUIRED_ROLES:
        color = roles.get(role)
        if not isinstance(color, str) or not model.COLOR_RE.match(color):
            errors.append(_diag(f"/roles/{role}", "E_PALETTE_REQUIRED", f"用户色板缺少合法角色「{role}」（需要 #RRGGBB）", f"补齐 6 个必需角色：{', '.join(USER_REQUIRED_ROLES)}", allowed=list(USER_REQUIRED_ROLES)))
    if source_frames and "suggested_ramp" not in raw:
        pass
    # 内置/用户重名校验
    existing = load_palettes()
    target_dir = user_palette_dir(settings)
    target_file = target_dir / f"{raw['id']}.json"
    if raw["id"] in existing and not (force and target_file.exists()):
        errors.append(_diag("/id", "E_PALETTE_DUPLICATE", f"调色板 id「{raw['id']}」与已有调色板冲突", "换一个以 user_ 开头的唯一 id，或传 force=true 覆盖用户色板"))
    errors.extend(validate_palette(raw))
    checks = palette_checks(raw)
    errors.extend(checks["errors"])
    warnings.extend(checks["warnings"])
    # 去重错误（按 code+path）
    seen = set()
    uniq = []
    for e in errors:
        key = (e.get("path"), e.get("code"))
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    errors = uniq
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "checks": checks}
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = target_dir / f".{raw['id']}.tmp"
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target_file)
    conn = db.connect(settings.db_path)
    try:
        conn.execute(
            """INSERT INTO fx_user_palettes(id, name, json, source_asset_id, created_at)
               VALUES(?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, json=excluded.json,
                 source_asset_id=excluded.source_asset_id, created_at=excluded.created_at""",
            (raw["id"], raw["name"], json.dumps(raw, ensure_ascii=False), f"local:{source_id}" if source_id else "", db.now()),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "ok": True,
        "palette_id": raw["id"],
        "palette": raw,
        "checks": checks,
        "warnings": warnings,
        "errors": [],
        "path": str(target_file),
        "source_asset_id": f"local:{source_id}" if source_id else "",
        "user_owned": True,
    }


def list_user_palettes(settings) -> list[dict]:
    conn = db.connect(settings.db_path)
    try:
        rows = conn.execute("SELECT id, name, json, source_asset_id, created_at FROM fx_user_palettes ORDER BY created_at DESC").fetchall()
        out = []
        for row in rows:
            try:
                pal = json.loads(row["json"])
            except json.JSONDecodeError:
                pal = {}
            out.append({"id": row["id"], "name": row["name"], "source_asset_id": row["source_asset_id"], "created_at": row["created_at"], "palette": pal})
        return out
    finally:
        conn.close()


def make_local_resolver(settings):
    """返回 render_frames 用的 local_resolver：读取 fx_assets 中 source=user 的图片帧（只读）。"""
    cache: dict[str, list[np.ndarray]] = {}

    def resolve(asset_ref: str) -> list[np.ndarray]:
        aid = normalize_ref(asset_ref)
        if aid in cache:
            return cache[aid]
        frames: list[np.ndarray] = []
        try:
            conn = db.connect(settings.db_path)
            try:
                row = conn.execute("SELECT abs_path, source FROM fx_assets WHERE id=?", (aid,)).fetchone()
            finally:
                conn.close()
            if row and row["source"] == "user" and row["abs_path"] and Path(row["abs_path"]).exists():
                frames = _load_user_frames(row["abs_path"])
        except Exception:  # noqa: BLE001
            frames = []
        cache[aid] = frames
        return frames

    return resolve


def check_local_refs(settings, spec: dict) -> tuple[list[dict], list[dict], list[str]]:
    """渲染前检查 local_asset 引用是否存在于统一目录且文件可读；返回 (errors, warnings, refs)。"""
    errors: list[dict] = []
    warnings: list[dict] = []
    refs: list[str] = []
    for i, layer in enumerate(spec.get("layers", [])):
        atom = layer.get("atom") or {}
        if atom.get("type") != "local_asset":
            continue
        ref = str(atom.get("asset_id") or "")
        if not _LOCAL_REF_RE.match(ref):
            errors.append(_diag(f"/layers/{i}/atom/asset_id", "E_SWAP_ASSET_ID", f"用户素材引用「{ref}」格式非法", "写成 local:a_xxx"))
            continue
        aid = normalize_ref(ref)
        if f"local:{aid}" not in refs:
            refs.append(f"local:{aid}")
        row = _find_user_row(settings, aid)
        if row is None or row["source"] != "user":
            errors.append(_diag(f"/layers/{i}/atom/asset_id", "E_SWAP_ASSET_UNKNOWN", f"用户素材「{ref}」不在统一目录", "先 sync_library 同步，或调用 inspect_user_asset 检查"))
        elif not row["abs_path"] or not Path(row["abs_path"]).exists():
            errors.append(_diag(f"/layers/{i}/atom/asset_id", "E_SWAP_SOURCE_MISSING", f"用户素材「{ref}」本地文件不可读", "重新同步本地素材库或检查文件是否被移动"))
    if refs and spec.get("license") != "user_owned":
        warnings.append(_diag("/license", "W_SWAP_LICENSE_HINT", "引用了用户素材但未标记 license=user_owned", "建议使用 local_swap_hit 配方或显式声明 license=user_owned"))
    return errors, warnings, refs


def swap_user_asset(
    settings,
    *,
    user_asset: str | None = None,
    asset_id: str | None = None,
    recipe_id: str = "local_swap_hit",
    slots: dict | None = None,
    spec_patch: dict | None = None,
    preview: bool = True,
    lint: bool = True,
) -> dict:
    """用户素材换皮：适配检查 → 绑定 local:a_xxx 槽位 + 用户色板 → 系统叠层合成。"""
    from ..compose import compose_effect
    from ..recipes import get_recipe

    ref = user_asset or asset_id
    if not ref:
        return {"ok": False, "diagnostics": [_diag("", "E_SWAP_INPUT", "需要 user_asset（如 local:a_xxx 或 a_xxx）", "先用 inspect_user_asset / search_assets(source='user') 找到用户素材")], "warnings": []}
    aid = normalize_ref(ref)
    insp = inspect_user_asset(settings, asset_id=aid)
    if not insp["ok"]:
        return {"ok": False, "diagnostics": insp["errors"], "warnings": insp["warnings"], "adaptation": insp}
    recipe = get_recipe(recipe_id)
    if not recipe:
        return {"ok": False, "diagnostics": [_diag("/recipe_id", "E_RECIPE_UNKNOWN", f"配方「{recipe_id}」不存在", "换皮默认配方为 local_swap_hit")], "warnings": []}
    bound = dict(slots or {})
    bound["user_asset"] = f"local:{aid}"
    composed = compose_effect(settings, recipe_id=recipe_id, slots=bound, spec=spec_patch, preview=preview, lint=lint, palettes=load_palettes_for(settings))
    warnings = list(insp["warnings"]) + list(composed.get("warnings") or [])
    composed["warnings"] = warnings
    composed["adaptation"] = insp
    composed["user_owned"] = True
    composed["copied"] = False
    composed["license"] = "user_owned"
    composed["external_refs"] = [f"local:{aid}"]
    return composed
