"""配方（Recipe）加载、检索与槽位/派生/模板拼装引擎。"""
from __future__ import annotations

import ast
import copy
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

from ..palettes import load_palettes
from ..spec import model
from ..spec.validate import validate_recipe

PKG_DIR = Path(__file__).resolve().parent
BUILTIN_DIR = PKG_DIR / "builtin"

_CACHE: dict[str, dict] = {}
_CACHE_SIG: tuple = ()
_LAST_ERRORS: list[dict] = []


class RecipeError(Exception):
    def __init__(self, path: str, code: str, message: str, hint: str = "", allowed: Any = None):
        super().__init__(message)
        self.diag = {"path": path, "code": code, "message": message, "hint": hint}
        if allowed is not None:
            self.diag["allowed"] = allowed


def _recipe_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.json"))


def extra_recipe_dirs(extra: Iterable[str | Path] | None = None) -> tuple[Path, ...]:
    dirs: list[Path] = []
    env = os.environ.get("PIXELLOOM_RECIPE_DIR", "")
    if env:
        dirs.append(Path(env).expanduser())
    for item in extra or []:
        if item:
            dirs.append(Path(item).expanduser())
    return tuple(dirs)


def load_recipes(extra_dirs: Iterable[str | Path] | None = None, *, strict: bool = False) -> dict[str, dict]:
    global _CACHE, _CACHE_SIG
    extras = extra_recipe_dirs(extra_dirs)
    dirs = (BUILTIN_DIR,) + extras
    sig = tuple(
        (str(d), tuple((str(p), p.stat().st_mtime_ns) for p in _recipe_files(d)))
        for d in dirs
    )
    if sig == _CACHE_SIG and _CACHE:
        return _CACHE
    loaded: dict[str, dict] = {}
    errors: list[dict] = []
    palette_ids = set(load_palettes().keys())
    for directory in dirs:
        is_builtin = directory == BUILTIN_DIR
        for path in _recipe_files(directory):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                if strict or is_builtin:
                    raise ValueError(f"配方文件解析失败：{path}: {exc}") from exc
                errors.append({"file": str(path), "errors": [{"path": "", "code": "E_RECIPE_JSON", "message": str(exc), "hint": "检查 JSON 格式"}]})
                continue
            errs = validate_recipe(raw, palette_ids, set(loaded.keys()))
            if errs:
                if strict or is_builtin:
                    first = errs[0]
                    raise ValueError(f"配方校验失败：{path.name} {first['path']} {first['code']} {first['message']}")
                errors.append({"file": str(path), "errors": errs})
                continue
            raw.setdefault("recipe_version", 1)
            raw.setdefault("domain", "art" if str(raw.get("kind", "")).startswith("art.") else "vfx")
            loaded[raw["id"]] = raw
    _CACHE = loaded
    _CACHE_SIG = sig
    _LAST_ERRORS[:] = errors
    return loaded


def recipe_errors() -> list[dict]:
    return list(_LAST_ERRORS)


def get_recipe(recipe_id: str, extra_dirs: Iterable[str | Path] | None = None) -> dict | None:
    rec = load_recipes(extra_dirs).get(recipe_id)
    if rec is not None:
        return rec
    if extra_dirs is None:
        # 随仓库提供的样例配方：默认加载目录之外按需解析
        from .. import asset_catalog

        raw = asset_catalog.load_sample_recipe(recipe_id)
        if raw is not None:
            raw.setdefault("recipe_version", 1)
            return raw
    return None


def summarize_recipe(recipe: dict) -> dict:
    return {
        "id": recipe["id"],
        "name": recipe.get("name", ""),
        "kind": recipe.get("kind", ""),
        "kind_label": model.KIND_LABELS.get(recipe.get("kind", ""), ""),
        "domain": recipe.get("domain") or ("art" if str(recipe.get("kind", "")).startswith("art.") else "vfx"),
        "pattern": recipe.get("pattern") or "",
        "intent": recipe.get("intent", []),
        "tags": recipe.get("tags", []),
        "description": recipe.get("description", ""),
        "recipe_version": recipe.get("recipe_version", 1),
        "slots": {
            name: {k: v for k, v in sdef.items() if k in ("type", "default", "min", "max", "enum", "intent")}
            for name, sdef in recipe.get("slots", {}).items()
        },
    }


def list_recipes(
    kind: str | None = None,
    query: str | None = None,
    tag: str | None = None,
    extra_dirs: Iterable[str | Path] | None = None,
    detail: bool = False,
    domain: str | None = None,
) -> list[dict]:
    recipes = load_recipes(extra_dirs)
    q = (query or "").strip().lower()
    tag_q = (tag or "").strip().lower()
    out = []
    for rid in sorted(recipes.keys()):
        rec = recipes[rid]
        rec_domain = rec.get("domain") or ("art" if str(rec.get("kind", "")).startswith("art.") else "vfx")
        if domain and rec_domain != domain:
            continue
        if kind:
            rkind = rec.get("kind", "")
            if "." in kind:
                if rkind != kind:
                    continue
            elif not (rkind == kind or rkind.startswith(kind + ".") or rkind.startswith(kind)):
                continue
        haystack = " ".join(
            [rid, rec.get("name", ""), rec.get("description", "")]
            + list(rec.get("intent", []))
            + list(rec.get("tags", []))
        ).lower()
        if q and q not in haystack:
            # 支持「火焰 命中」这类空格分词，全部命中才算匹配
            parts = [p for p in q.split() if p]
            if not parts or not all(p in haystack for p in parts):
                continue
        if tag_q and tag_q not in [t.lower() for t in rec.get("tags", [])] and tag_q not in haystack:
            continue
        out.append(rec if detail else summarize_recipe(rec))
    return out


# ---------------------------------------------------------------- 派生表达式（白名单）
def _fn_lerp(a, b, t):
    return a + (b - a) * t


def _fn_clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _fn_round(v):
    # 与 Python round 的银行家舍入不同，这里用四舍五入（.5 向上）
    return int(math.floor(float(v) + 0.5)) if float(v) >= 0 else -int(math.floor(-float(v) + 0.5))


_ALLOWED_FUNCS = {
    "lerp": _fn_lerp,
    "clamp": _fn_clamp,
    "round": _fn_round,
    "min": min,
    "max": max,
    "abs": abs,
    "floor": math.floor,
    "ceil": math.ceil,
}


def eval_expr(expr: str, ctx: dict[str, Any]) -> Any:
    if not isinstance(expr, str):
        raise RecipeError("/derived", "E_RECIPE_DERIVED", "派生表达式必须是字符串", "例如 round(lerp(14, 40, power))")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise RecipeError("/derived", "E_RECIPE_DERIVED", f"派生表达式语法错误：{expr}", "只支持四则运算与 lerp/clamp/round/min/max") from exc

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return node.value
            raise RecipeError("/derived", "E_RECIPE_DERIVED", f"不支持的常量：{node.value!r}", "只支持数字")
        if isinstance(node, ast.Name):
            if node.id not in ctx:
                raise RecipeError("/derived", "E_RECIPE_DERIVED", f"未知变量「{node.id}」", f"可用变量：{', '.join(sorted(ctx))}")
            val = ctx[node.id]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise RecipeError("/derived", "E_RECIPE_DERIVED", f"变量「{node.id}」不是数字", "派生表达式只能引用数值槽位/变量")
            return val
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise RecipeError("/derived", "E_RECIPE_DERIVED", "派生表达式除零", "检查分母")
                return left / right
            raise RecipeError("/derived", "E_RECIPE_DERIVED", "不支持的运算符", "只支持 + - * /")
        if isinstance(node, ast.UnaryOp):
            val = ev(node.operand)
            if isinstance(node.op, ast.USub):
                return -val
            if isinstance(node.op, ast.UAdd):
                return val
            raise RecipeError("/derived", "E_RECIPE_DERIVED", "不支持的一元运算", "只支持正负号")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
                raise RecipeError("/derived", "E_RECIPE_DERIVED", "派生表达式只能调用白名单函数", f"允许：{', '.join(_ALLOWED_FUNCS)}")
            if node.keywords:
                raise RecipeError("/derived", "E_RECIPE_DERIVED", "派生函数不支持关键字参数", "按位置传参")
            args = [ev(a) for a in node.args]
            try:
                return _ALLOWED_FUNCS[node.func.id](*args)
            except Exception as exc:  # noqa: BLE001
                raise RecipeError("/derived", "E_RECIPE_DERIVED", f"函数 {node.func.id} 调用失败：{exc}", "检查参数个数与类型") from exc
        raise RecipeError("/derived", "E_RECIPE_DERIVED", f"不支持的表达式节点：{type(node).__name__}", "只支持四则运算与白名单函数")

    return ev(tree)


# ---------------------------------------------------------------- 槽位与模板
def _slot_error(path: str, code: str, message: str, hint: str = "", allowed=None) -> RecipeError:
    return RecipeError(path, code, message, hint, allowed)


def bind_slots(recipe: dict, slots: dict | None, palettes: dict[str, dict]) -> tuple[dict[str, Any], list[dict]]:
    """按配方槽位定义校验并补齐默认值，返回 (绑定结果, warnings)。"""
    recipe_slots = recipe.get("slots", {})
    slots = slots or {}
    if not isinstance(slots, dict):
        raise _slot_error("/slots", "E_RECIPE_SLOT_TYPE", "slots 必须是对象", "形如 {\"palette\":\"fire_ember\"}")
    unknown = [k for k in slots if k not in recipe_slots]
    if unknown:
        raise _slot_error(
            f"/slots/{unknown[0]}",
            "E_RECIPE_UNKNOWN_SLOT",
            f"配方 {recipe['id']} 不认识槽位「{unknown[0]}」",
            f"可用槽位：{', '.join(recipe_slots.keys())}",
            allowed=sorted(recipe_slots.keys()),
        )
    bound: dict[str, Any] = {}
    warnings: list[dict] = []
    for name, sdef in recipe_slots.items():
        path = f"/slots/{name}"
        value = slots.get(name, sdef.get("default"))
        stype = sdef.get("type", "number")
        if stype == "palette":
            if not isinstance(value, str) or value not in palettes:
                raise _slot_error(path, "E_SLOT_PALETTE_UNKNOWN", f"调色板「{value}」不存在", f"可选：{', '.join(sorted(palettes))}", sorted(palettes))
            bound[name] = value
        elif stype in ("number", "integer", "direction"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _slot_error(path, "E_SLOT_TYPE", f"槽位 {name} 需要数字", "传入数值")
            if stype in ("integer", "direction"):
                value = int(round(float(value)))
            lo, hi = sdef.get("min"), sdef.get("max")
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                raise _slot_error(
                    path,
                    "E_SLOT_MIN" if lo is not None and value < lo else "E_SLOT_MAX",
                    f"槽位 {name}={value} 超出范围 {lo}..{hi}",
                    f"调整到 {lo}..{hi} 之间",
                    [lo, hi],
                )
            bound[name] = value
        elif stype == "enum":
            allowed = sdef.get("enum", [])
            if value not in allowed:
                raise _slot_error(path, "E_SLOT_ENUM", f"槽位 {name} 取值「{value}」非法", f"可选：{', '.join(map(str, allowed))}", allowed)
            bound[name] = value
        elif stype == "string":
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise _slot_error(path, "E_SLOT_TYPE", f"槽位 {name} 需要字符串", "传入字符串，如 \"local:a_xxx\"")
            bound[name] = value
        else:  # anchor 等
            bound[name] = value
    return bound, warnings


def substitute(node: Any, ctx: dict[str, Any], path: str = "") -> Any:
    """整叶占位符替换：只有整片字符串是 "${var}" 时才替换；不做拼接与表达式求值。"""
    if isinstance(node, str):
        if node.startswith("${") and node.endswith("}") and node.count("${") == 1 and node.count("}") == 1:
            var = node[2:-1].strip()
            if not var:
                raise RecipeError(path, "E_RECIPE_PLACEHOLDER", "空占位符 ${}", "写成 ${变量名}")
            if var not in ctx:
                raise RecipeError(path, "E_RECIPE_PLACEHOLDER", f"未知占位符「{var}」", f"可用变量：{', '.join(sorted(ctx))}")
            return copy.deepcopy(ctx[var])
        if "${" in node:
            raise RecipeError(path, "E_RECIPE_PLACEHOLDER", "占位符只能整叶替换，不能做字符串拼接", "把整段字符串写成 \"${var}\"，其他文本移出模板参数")
        return node
    if isinstance(node, dict):
        return {k: substitute(v, ctx, f"{path}/{k}") for k, v in node.items()}
    if isinstance(node, list):
        return [substitute(v, ctx, f"{path}/{i}") for i, v in enumerate(node)]
    return node


def deep_merge(base: Any, patch: Any) -> Any:
    """对象递归合并；数组与标量整体替换。"""
    if isinstance(base, dict) and isinstance(patch, dict):
        out = copy.deepcopy(base)
        for k, v in patch.items():
            if k in out:
                out[k] = deep_merge(out[k], v)
            else:
                out[k] = copy.deepcopy(v)
        return out
    return copy.deepcopy(patch)


def _resolve_bound_int(val: Any, default: int, bound: dict[str, Any]) -> int:
    """解析模板中的画布/帧数取值：支持数字或 `"${slot}"` 占位符。"""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val)
    if isinstance(val, str) and val.startswith("${") and val.endswith("}"):
        key = val[2:-1].strip()
        v = bound.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
    return default


def compose_recipe(recipe: dict, slots: dict | None, palettes: dict[str, dict]) -> dict:
    """Recipe + slots → 未校验的 EffectSpec 草稿（返回 {draft, slots, warnings, ctx}）。"""
    bound, warnings = bind_slots(recipe, slots, palettes)
    template = recipe.get("template", {})
    canvas = template.get("canvas", {}) if isinstance(template.get("canvas"), dict) else {}
    timing = template.get("timing", {}) if isinstance(template.get("timing"), dict) else {}
    frames = _resolve_bound_int(timing.get("frames", 24), 24, bound)
    ctx: dict[str, Any] = dict(bound)
    ctx.update(
        {
            "width": _resolve_bound_int(canvas.get("width", 64), 64, bound),
            "height": _resolve_bound_int(canvas.get("height", 64), 64, bound),
            "frames": frames,
            "fps": timing.get("fps", 24),
            "release_frame": min(2, max(0, frames - 2)),
            "impact_frame": min(
                max(0, frames - 1),
                min(2, max(0, frames - 2)) + int(bound.get("hit_delay_frames", 0) or 0),
            ),
        }
    )
    for name, expr in (recipe.get("derived") or {}).items():
        try:
            ctx[name] = eval_expr(expr, ctx)
        except RecipeError as exc:
            exc.diag["path"] = f"/derived/{name}"
            raise
    draft = substitute(template, ctx, "/template")
    draft.setdefault("name", recipe["id"])
    if draft.get("title") in (None, ""):
        draft["title"] = recipe.get("name", "")
    if not draft.get("kind"):
        draft["kind"] = recipe.get("kind", "ambient")
    if not draft.get("domain"):
        if recipe.get("domain"):
            draft["domain"] = recipe["domain"]
        elif str(draft.get("kind", "")).startswith("art."):
            draft["domain"] = "art"
    if not draft.get("description"):
        draft["description"] = recipe.get("description", "")
    if not draft.get("pattern") and recipe.get("pattern"):
        draft["pattern"] = recipe["pattern"]
    tags = list(draft.get("tags") or [])
    for t in list(recipe.get("intent", [])) + list(recipe.get("tags", [])):
        if t not in tags:
            tags.append(t)
    draft["tags"] = tags
    return {"draft": draft, "slots": bound, "warnings": warnings, "ctx": ctx}
