"""手写校验器：结构层（E_SCHEMA_*）→ 语义层（E_SEM_*）→ 可选渲染预检（warnings）。

诊断统一格式：{path(JSON Pointer), code, message, hint, allowed?}
"""
from __future__ import annotations

import math
import re
from typing import Any

from . import model
from .model import ATOM_SPECS, ATOM_TYPES, HARD_LIMITS
from ..act import ACT_ALLOWED_KEYS, ACT_HIT_KEYS, MAX_HITSTOP_MS


def _esc(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def ptr(*parts: Any) -> str:
    """拼 JSON Pointer；若首个参数已是 / 开头的指针则在其后追加并转义后续 token。"""
    if not parts:
        return ""
    first = parts[0]
    if isinstance(first, str) and first.startswith("/"):
        out = first
        rest = parts[1:]
    elif first == "" and len(parts) == 1:
        return ""
    else:
        out = ""
        rest = parts
    for p in rest:
        out += "/" + _esc(p)
    return out


def diag(path: str, code: str, message: str, hint: str = "", allowed: Any = None, **extra) -> dict:
    out = {"path": path, "code": code, "message": message, "hint": hint}
    if allowed is not None:
        out["allowed"] = allowed
    out.update(extra)
    return out


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _type_name(kind: str) -> str:
    return {
        "int": "整数",
        "num": "数字",
        "bool": "布尔值",
        "str": "字符串",
        "role": "角色名",
        "role?": "角色名或 null",
        "enum": "枚举值",
        "range": "数字或 [min,max] 二元数组",
        "int_range": "整数或 [min,max] 二元数组",
        "vec2": "{x,y} 坐标对象",
        "ease?": "缓动曲线名或 null",
    }.get(kind, "值")


def _unknown_keys(obj: dict, allowed: set[str], path: str, errors: list[dict], what: str) -> None:
    for key in obj.keys():
        if key not in allowed:
            errors.append(
                diag(
                    ptr(path, key) if path else ptr(key),
                    "E_SCHEMA_UNKNOWN_FIELD",
                    f"{what}不接受字段「{key}」",
                    f"删除未知字段或改为白名单字段之一：{', '.join(sorted(allowed))}",
                    allowed=sorted(allowed),
                )
            )


def _check_range_value(value: Any, meta: dict, path: str, errors: list[dict], integer: bool) -> None:
    lo, hi = meta.get("min"), meta.get("max")
    kind = "整数" if integer else "数字"

    def check_one(v: Any, p: str) -> None:
        if integer and not _is_int(v):
            errors.append(
                diag(p, "E_SCHEMA_TYPE", f"需要{kind}，实际是 {type(v).__name__}", f"改为{kind}，如 8")
            )
            return
        if not integer and not _is_num(v):
            errors.append(
                diag(p, "E_SCHEMA_TYPE", f"需要{kind}，实际是 {type(v).__name__}", f"改为{kind}，如 1.0")
            )
            return
        if lo is not None and v < lo:
            errors.append(
                diag(p, "E_SCHEMA_MIN", f"数值 {v} 小于下限 {lo}", f"调高到 {lo} 以上", allowed=[lo, hi])
            )
        if hi is not None and v > hi:
            errors.append(
                diag(p, "E_SCHEMA_MAX", f"数值 {v} 超过上限 {hi}", f"调低到 {hi} 以下", allowed=[lo, hi])
            )

    if meta["type"] in ("range", "int_range"):
        if isinstance(value, list):
            if len(value) != 2:
                errors.append(
                    diag(path, "E_SCHEMA_TYPE", "起止范围必须是长度为 2 的数组", "写成 [起始值, 结束值]")
                )
                return
            check_one(value[0], ptr(path) + "/0" if path else "/0")
            check_one(value[1], ptr(path) + "/1" if path else "/1")
            return
        if isinstance(value, dict):
            errors.append(
                diag(path, "E_SCHEMA_TYPE", "范围字段不能是对象", "写成数字或 [min, max] 数组")
            )
            return
        check_one(value, path)
        return
    if isinstance(value, list):
        errors.append(
            diag(path, "E_SCHEMA_TYPE", f"需要{kind}，不能是数组", f"改为单个{kind}或按字段要求写数组")
        )
        return
    check_one(value, path)


def _validate_vec2(value: Any, path: str, errors: list[dict], *, required_keys=("x", "y")) -> None:
    if not isinstance(value, dict):
        errors.append(diag(path, "E_SCHEMA_TYPE", "需要 {x, y} 坐标对象", '例如 {"x": 0, "y": 0}'))
        return
    _unknown_keys(value, set(required_keys), path, errors, "坐标对象")
    for key in required_keys:
        p = ptr(path, key) if path else ptr(key)
        if key not in value:
            errors.append(diag(p, "E_SCHEMA_REQUIRED", f"缺少坐标分量「{key}」", f"补充 {key} 数值"))
            continue
        v = value[key]
        if not _is_num(v):
            errors.append(diag(p, "E_SCHEMA_TYPE", f"坐标 {key} 必须是数字", "写成数字，如 0"))
        elif v < -4096 or v > 4096:
            errors.append(
                diag(p, "E_SCHEMA_MIN" if v < 0 else "E_SCHEMA_MAX", f"坐标 {v} 超出合理范围", "使用 -4096..4096 内的像素坐标", allowed=[-4096, 4096])
            )


def _validate_atom(atom: Any, path: str, errors: list[dict]) -> None:
    if not isinstance(atom, dict):
        errors.append(diag(path, "E_SCHEMA_TYPE", "atom 必须是对象", "形如 {\"type\": \"glow\", ...}"))
        return
    atom_type = atom.get("type")
    if atom_type is None:
        errors.append(
            diag(
                ptr(path, "type") if path else "/type",
                "E_SCHEMA_REQUIRED",
                "缺少原子类型 type",
                f"选择一种原子类型：{', '.join(ATOM_TYPES)}",
                allowed=list(ATOM_TYPES),
            )
        )
        return
    if not isinstance(atom_type, str) or atom_type not in ATOM_SPECS:
        errors.append(
            diag(
                ptr(path, "type") if path else "/type",
                "E_SCHEMA_ENUM",
                f"未知原子类型「{atom_type}」",
                f"改为受支持的原子类型之一：{', '.join(ATOM_TYPES)}",
                allowed=list(ATOM_TYPES),
            )
        )
        return
    meta = ATOM_SPECS[atom_type]
    fields = meta["fields"]
    _unknown_keys(atom, set(fields) | {"type"}, path or "", errors, f"原子 {atom_type} ")
    for name, fmeta in fields.items():
        p = ptr(path, name) if path else ptr(name)
        value = atom.get(name)
        ftype = fmeta["type"]
        if value is None:
            if fmeta.get("required"):
                errors.append(diag(p, "E_SCHEMA_REQUIRED", f"原子 {atom_type} 缺少必填字段 {name}", "补充该字段"))
            continue
        if ftype in ("int", "num", "range", "int_range"):
            _check_range_value(value, fmeta, p, errors, integer=ftype in ("int", "int_range"))
        elif ftype == "bool":
            if not isinstance(value, bool):
                errors.append(diag(p, "E_SCHEMA_TYPE", "需要布尔值 true/false", "改为 true 或 false"))
        elif ftype == "str":
            if not isinstance(value, str):
                errors.append(diag(p, "E_SCHEMA_TYPE", "需要字符串", "改为字符串"))
        elif ftype in ("role", "role?"):
            if not isinstance(value, str) or value not in model.ROLE_NAMES:
                errors.append(
                    diag(
                        p,
                        "E_SCHEMA_ENUM",
                        f"未知角色名「{value}」",
                        f"改为色彩角色之一：{', '.join(model.ROLE_NAMES)}",
                        allowed=list(model.ROLE_NAMES),
                    )
                )
        elif ftype == "enum":
            allowed = fmeta["enum"]
            if not isinstance(value, str) or value not in allowed:
                errors.append(
                    diag(
                        p,
                        "E_SCHEMA_ENUM",
                        f"非法取值「{value}」",
                        f"改为：{', '.join(allowed)}",
                        allowed=allowed,
                    )
                )
        elif ftype == "vec2":
            _validate_vec2(value, p, errors)
        elif ftype in ("json", "any"):
            pass
        elif ftype == "ease?":
            if not isinstance(value, str) or value not in model.EASES:
                errors.append(
                    diag(
                        p,
                        "E_SCHEMA_ENUM",
                        f"非法缓动曲线「{value}」",
                        f"改为：{', '.join(model.EASES)}",
                        allowed=list(model.EASES),
                    )
                )


def _validate_opacity(value: Any, path: str, errors: list[dict]) -> None:
    if _is_num(value):
        if value < 0 or value > 1:
            errors.append(
                diag(path, "E_SCHEMA_MIN" if value < 0 else "E_SCHEMA_MAX", f"透明度 {value} 超出 0..1", "取 0 到 1 之间", allowed=[0, 1])
            )
        return
    if isinstance(value, list):
        if not value:
            errors.append(diag(path, "E_SCHEMA_TYPE", "透明度关键帧不能为空数组", "写成 [[frame, value], ...]"))
            return
        for i, pair in enumerate(value):
            p = ptr(path)
            if not (isinstance(pair, list) and len(pair) == 2):
                errors.append(diag(f"{p}/{i}", "E_SCHEMA_TYPE", "关键帧必须是 [frame, value] 二元数组", "例如 [0, 0.8]"))
                continue
            f, v = pair
            if not _is_int(f) or f < 0 or f > HARD_LIMITS["frames_max"]:
                errors.append(diag(f"{p}/{i}/0", "E_SCHEMA_TYPE", "关键帧帧号必须是非负整数", "使用 0..128 的整数"))
            if not _is_num(v) or v < 0 or v > 1:
                errors.append(diag(f"{p}/{i}/1", "E_SCHEMA_MAX", "关键帧透明度必须在 0..1", "取 0 到 1 之间", allowed=[0, 1]))
        return
    errors.append(diag(path, "E_SCHEMA_TYPE", "opacity 必须是数字或 [[frame, value], ...]", "例如 1.0 或 [[0,0],[4,1],[8,0]]"))


def _validate_layer(layer: Any, path: str, errors: list[dict]) -> None:
    if not isinstance(layer, dict):
        errors.append(diag(path, "E_SCHEMA_TYPE", "图层必须是对象", "每个图层形如 {\"id\": \"...\", \"atom\": {...}}"))
        return
    allowed = {
        "id", "at", "origin", "duration", "blend", "opacity", "angle_deg",
        "role_map", "palette", "clip", "motion", "atom", "part", "mirror",
    }
    _unknown_keys(layer, allowed, path, errors, "图层")
    if "mirror" in layer and layer["mirror"] not in ("none", "x", "y", "xy"):
        errors.append(diag(ptr(path, "mirror"), "E_SCHEMA_ENUM", f"未知镜像模式「{layer['mirror']}」", "改为 none / x / y / xy", allowed=["none", "x", "y", "xy"]))
    if "part" in layer:
        part = layer["part"]
        if not isinstance(part, str) or not model.PALETTE_ID_RE.match(part or "") or len(part) > 24:
            errors.append(diag(ptr(path, "part"), "E_SCHEMA_PATTERN", "图层 part 必须是 1–24 位小写字母/数字/下划线", "例如 body / trail / digits / plate"))
    layer_id = layer.get("id")
    if not isinstance(layer_id, str) or not layer_id.strip():
        errors.append(
            diag(
                ptr(path, "id"),
                "E_SCHEMA_REQUIRED" if layer_id is None else "E_SCHEMA_TYPE",
                "图层缺少非空字符串 id",
                "为每个图层指定唯一 id，如 \"core_burst\"",
            )
        )
    elif any(ch.isspace() for ch in layer_id):
        errors.append(diag(ptr(path, "id"), "E_SCHEMA_PATTERN", "图层 id 不能包含空白字符", "使用下划线命名，如 core_burst"))

    if "at" in layer:
        at = layer["at"]
        p = ptr(path, "at")
        if _is_int(at):
            if at < 0:
                errors.append(diag(p, "E_SCHEMA_MIN", "帧号不能为负", "使用 >= 0 的整数或事件名", allowed=[0, HARD_LIMITS["frames_max"]]))
        elif isinstance(at, str):
            if not at.strip():
                errors.append(diag(p, "E_SCHEMA_TYPE", "事件名不能为空", "填写 events 里的 name"))
        elif isinstance(at, dict):
            _unknown_keys(at, {"cue", "offset"}, p, errors, "at 对象")
            if not isinstance(at.get("cue"), str) or not at.get("cue"):
                errors.append(diag(ptr(path, "at", "cue"), "E_SCHEMA_REQUIRED", "at 对象缺少 cue 事件名", "例如 {\"cue\": \"impact\", \"offset\": -1}"))
            if "offset" in at and not _is_int(at["offset"]):
                errors.append(diag(ptr(path, "at", "offset"), "E_SCHEMA_TYPE", "offset 必须是整数", "如 -2"))
        else:
            errors.append(diag(p, "E_SCHEMA_TYPE", "at 必须是帧号、事件名或 {cue, offset}", "如 2 / \"impact\" / {\"cue\":\"impact\",\"offset\":-1}"))

    if "origin" in layer:
        origin = layer["origin"]
        p = ptr(path, "origin")
        if isinstance(origin, str):
            if not origin.strip():
                errors.append(diag(p, "E_SCHEMA_TYPE", "锚点名不能为空", "使用 \"pivot\" 或 anchors 里的名字"))
        elif isinstance(origin, dict):
            _validate_vec2(origin, p, errors)
        else:
            errors.append(diag(p, "E_SCHEMA_TYPE", "origin 必须是锚点名或 {x, y}", '如 "target" 或 {"x": 32, "y": 32}'))

    if "duration" in layer:
        d = layer["duration"]
        if not _is_int(d):
            errors.append(diag(ptr(path, "duration"), "E_SCHEMA_TYPE", "duration 必须是整数帧数", "如 12"))
        elif d < 1 or d > HARD_LIMITS["frames_max"]:
            errors.append(
                diag(ptr(path, "duration"), "E_SCHEMA_MIN" if d < 1 else "E_SCHEMA_MAX", f"duration {d} 超出 1..{HARD_LIMITS['frames_max']}", "调整为 1 到 128 帧", allowed=[1, HARD_LIMITS["frames_max"]])
            )

    if "blend" in layer and layer["blend"] not in model.BLEND_MODES:
        errors.append(
            diag(ptr(path, "blend"), "E_SCHEMA_ENUM", f"未知混合模式「{layer['blend']}」", "改为 normal 或 add", allowed=list(model.BLEND_MODES))
        )
    if "opacity" in layer:
        _validate_opacity(layer["opacity"], ptr(path, "opacity"), errors)
    if "angle_deg" in layer:
        a = layer["angle_deg"]
        if not _is_num(a):
            errors.append(diag(ptr(path, "angle_deg"), "E_SCHEMA_TYPE", "angle_deg 必须是数字", "如 0 或 90"))
        elif a < -360 or a > 360:
            errors.append(diag(ptr(path, "angle_deg"), "E_SCHEMA_MAX", "angle_deg 超出 -360..360", "取 -360 到 360", allowed=[-360, 360]))
    if "role_map" in layer:
        rm = layer["role_map"]
        p = ptr(path, "role_map")
        if not isinstance(rm, dict):
            errors.append(diag(p, "E_SCHEMA_TYPE", "role_map 必须是 角色→角色 的对象", '如 {"dark": "smoke"}'))
        else:
            for k, v in rm.items():
                if k not in model.ROLE_NAMES:
                    errors.append(diag(f"{p}/{_esc(k)}", "E_SCHEMA_ENUM", f"未知角色名「{k}」", f"改为：{', '.join(model.ROLE_NAMES)}", allowed=list(model.ROLE_NAMES)))
                if not isinstance(v, str) or v not in model.ROLE_NAMES:
                    errors.append(diag(f"{p}/{_esc(k)}", "E_SCHEMA_ENUM", f"映射目标角色「{v}」非法", f"改为：{', '.join(model.ROLE_NAMES)}", allowed=list(model.ROLE_NAMES)))
    if "palette" in layer and layer["palette"] is not None:
        if not isinstance(layer["palette"], str) or not model.PALETTE_ID_RE.match(layer["palette"]):
            errors.append(diag(ptr(path, "palette"), "E_SCHEMA_PATTERN", "调色板 id 必须是小写字母/数字/下划线", "例如 fire_ember"))
    if "clip" in layer and layer["clip"] not in ("none", "canvas"):
        errors.append(diag(ptr(path, "clip"), "E_SCHEMA_ENUM", f"未知裁剪模式「{layer['clip']}」", "改为 none 或 canvas", allowed=["none", "canvas"]))
    if "motion" in layer and layer["motion"] is not None:
        _validate_vec2(layer["motion"], ptr(path, "motion"), errors)
    if "atom" not in layer:
        errors.append(diag(ptr(path, "atom"), "E_SCHEMA_REQUIRED", "图层缺少 atom", "补充原子定义，如 {\"type\": \"glow\", ...}"))
    else:
        _validate_atom(layer["atom"], ptr(path, "atom"), errors)


def _validate_act(raw: Any, errors: list[dict]) -> None:
    """校验显式 spec.act 结构（派生字段也允许出现，保证规范化 spec 可再次校验）。"""
    if not isinstance(raw, dict):
        errors.append(diag("/act", "E_SCHEMA_TYPE", "act 必须是对象", '如 {"windup_frames":2,"hits":[{"frame":4,"freeze_ms":60}]}'))
        return
    _unknown_keys(raw, set(ACT_ALLOWED_KEYS), "/act", errors, "act ")
    for key in ("windup_frames", "recovery_frames"):
        if key in raw:
            v = raw[key]
            if not _is_int(v):
                errors.append(diag(f"/act/{key}", "E_SCHEMA_TYPE", f"act.{key} 必须是整数", "帧数，如 2"))
            elif v < 0:
                errors.append(diag(f"/act/{key}", "E_SCHEMA_MIN", f"act.{key}={v} 不能为负", "取 0 或正整数", allowed=[0, HARD_LIMITS["frames_max"]]))
    if "on_body" in raw and not isinstance(raw["on_body"], bool):
        errors.append(diag("/act/on_body", "E_SCHEMA_TYPE", "act.on_body 必须是 true/false", "改为布尔值"))
    if "targets" in raw:
        targets = raw["targets"]
        if not isinstance(targets, list):
            errors.append(diag("/act/targets", "E_SCHEMA_TYPE", "act.targets 必须是 [{x,y}] 数组", '如 [{"x":54,"y":32}]'))
        else:
            for i, vec in enumerate(targets):
                _validate_vec2(vec, f"/act/targets/{i}", errors)
    if "hits" in raw:
        hits = raw["hits"]
        if not isinstance(hits, list):
            errors.append(diag("/act/hits", "E_SCHEMA_TYPE", "act.hits 必须是数组", '如 [{"frame":4,"freeze_ms":60,"shake_px":3,"push_px":6}]'))
        else:
            for i, hit in enumerate(hits):
                hp = f"/act/hits/{i}"
                if not isinstance(hit, dict):
                    errors.append(diag(hp, "E_SCHEMA_TYPE", "act.hits[] 必须是对象", '如 {"frame":4,"freeze_ms":60}'))
                    continue
                _unknown_keys(hit, set(ACT_HIT_KEYS), hp, errors, "act.hit ")
                if "frame" in hit:
                    v = hit["frame"]
                    if not _is_int(v):
                        errors.append(diag(f"{hp}/frame", "E_SCHEMA_TYPE", "hit.frame 必须是整数", "命中帧号，如 4"))
                    elif v < 0 or v > HARD_LIMITS["frames_max"]:
                        errors.append(diag(f"{hp}/frame", "E_SCHEMA_MIN" if v < 0 else "E_SCHEMA_MAX", f"hit.frame={v} 超出 0..{HARD_LIMITS['frames_max']}", "调整到有效帧范围", allowed=[0, HARD_LIMITS["frames_max"]]))
                for key in ("freeze_ms", "shake_ms", "shake_px", "push_px"):
                    if key in hit:
                        v = hit[key]
                        if not _is_int(v):
                            errors.append(diag(f"{hp}/{key}", "E_SCHEMA_TYPE", f"hit.{key} 必须是整数", "非负整数"))
                        elif v < 0:
                            errors.append(diag(f"{hp}/{key}", "E_SCHEMA_MIN", f"hit.{key}={v} 不能为负", "取 0 或正整数"))
                if "t_ms" in hit:
                    v = hit["t_ms"]
                    if not _is_num(v):
                        errors.append(diag(f"{hp}/t_ms", "E_SCHEMA_TYPE", "hit.t_ms 必须是数字", "毫秒，如 166.7"))
                    elif v < 0:
                        errors.append(diag(f"{hp}/t_ms", "E_SCHEMA_MIN", f"hit.t_ms={v} 不能为负", "取 0 或正数"))
                if "target" in hit and not isinstance(hit["target"], bool):
                    errors.append(diag(f"{hp}/target", "E_SCHEMA_TYPE", "hit.target 必须是 true/false", "改为布尔值"))


def validate_structure(raw: Any) -> list[dict]:
    errors: list[dict] = []
    if not isinstance(raw, dict):
        return [diag("", "E_SCHEMA_TYPE", "EffectSpec 必须是 JSON 对象", "顶层写成 {...}")]
    allowed_top = {
        "spec_version", "name", "title", "kind", "description", "tags", "canvas",
        "timing", "pivot", "anchors", "palette", "seed", "events", "layers",
        "triggers", "export", "pattern", "traits", "engine_hints", "license", "element",
        "act", "domain", "post", "art", "style_id", "style_hash", "logical_id", "project_id", "style",
    }
    _unknown_keys(raw, allowed_top, "", errors, "EffectSpec ")

    if "domain" in raw and raw["domain"] not in model.DOMAINS:
        errors.append(diag("/domain", "E_SCHEMA_ENUM", f"未知 domain「{raw['domain']}」", "改为 vfx 或 art", allowed=list(model.DOMAINS)))
    for key in ("post", "art", "style"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], dict):
            errors.append(diag(f"/{key}", "E_SCHEMA_TYPE", f"{key} 必须是对象", "写成 {...}"))
    for key in ("style_id", "style_hash", "logical_id", "project_id"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], str):
            errors.append(diag(f"/{key}", "E_SCHEMA_TYPE", f"{key} 必须是字符串", "改为字符串"))
    if isinstance(raw.get("post"), dict):
        _unknown_keys(raw["post"], {"outline", "outline_role", "shade", "mirror"}, "/post", errors, "post ")
        ol = raw["post"].get("outline")
        if ol is not None and ol not in ("none", "outer1", "inner1"):
            errors.append(diag("/post/outline", "E_SCHEMA_ENUM", f"post.outline 不支持「{ol}」", "改为 none / outer1 / inner1", allowed=["none", "outer1", "inner1"]))
    if isinstance(raw.get("art"), dict):
        _unknown_keys(
            raw["art"],
            {"quality", "nine_slice", "content_margin", "tile", "autotile", "tileable", "usage", "hotspot", "godot", "stencil", "note", "state", "solid"},
            "/art",
            errors,
            "art ",
        )
        if "quality" in raw["art"] and raw["art"]["quality"] not in model.ART_QUALITIES:
            errors.append(diag("/art/quality", "E_SCHEMA_ENUM", f"art.quality 不支持「{raw['art']['quality']}」", "改为 final 或 placeholder", allowed=list(model.ART_QUALITIES)))
        ns = raw["art"].get("nine_slice")
        if ns is not None and not isinstance(ns, dict):
            errors.append(diag("/art/nine_slice", "E_SCHEMA_TYPE", "art.nine_slice 必须是 {left,top,right,bottom}", '如 {"left":4,"top":4,"right":4,"bottom":4}'))

    if "act" in raw and raw["act"] is not None:
        _validate_act(raw["act"], errors)

    if "pattern" in raw and raw["pattern"] not in (None, ""):
        if raw["pattern"] not in model.PATTERN_IDS:
            errors.append(diag("/pattern", "E_SCHEMA_ENUM", f"未知资产模式「{raw['pattern']}」", f"改为：{', '.join(model.PATTERN_IDS)}", allowed=list(model.PATTERN_IDS)))
    if "license" in raw and raw["license"] not in model.LICENSES:
        errors.append(diag("/license", "E_SCHEMA_ENUM", f"未知 license「{raw['license']}」", "改为 system 或 user_owned", allowed=list(model.LICENSES)))
    if "element" in raw and raw["element"] not in (None, ""):
        if not isinstance(raw["element"], str) or not model.PALETTE_ID_RE.match(raw["element"]):
            errors.append(diag("/element", "E_SCHEMA_PATTERN", "element 必须是元素标识（小写字母/数字/下划线）", "例如 fire / ice / thunder / wind"))
    if "traits" in raw:
        traits = raw["traits"]
        if not isinstance(traits, list) or any(not isinstance(t, str) or not t.strip() for t in traits):
            errors.append(diag("/traits", "E_SCHEMA_TYPE", "traits 必须是非空字符串数组", '如 ["trait_impact_frame","trait_hitstop"]'))
        elif len(traits) > 16:
            errors.append(diag("/traits", "E_SCHEMA_MAX", f"traits 数量 {len(traits)} 超出上限 16", "最多声明 16 个特性标签", allowed=[0, 16]))
    if "engine_hints" in raw and not isinstance(raw["engine_hints"], dict):
        errors.append(diag("/engine_hints", "E_SCHEMA_TYPE", "engine_hints 必须是对象", '如 {"hitstop_ms":60,"screen_shake_px":2}'))

    if "spec_version" in raw:
        if not _is_int(raw["spec_version"]) or raw["spec_version"] != 1:
            errors.append(
                diag("/spec_version", "E_SCHEMA_ENUM", f"不支持的 spec_version：{raw['spec_version']}", "当前只支持 1", allowed=[1])
            )
    if "name" in raw:
        if not isinstance(raw["name"], str) or not model.NAME_RE.match(raw["name"] or ""):
            errors.append(diag("/name", "E_SCHEMA_PATTERN", "name 必须以字母/数字开头，只能含字母数字 _ . -", "例如 fire_heavy_hit"))
    if "title" in raw and not isinstance(raw["title"], str):
        errors.append(diag("/title", "E_SCHEMA_TYPE", "title 必须是字符串", "如「火焰重剑命中」"))
    if "kind" in raw and raw["kind"] not in model.KINDS:
        errors.append(
            diag("/kind", "E_SCHEMA_ENUM", f"未知特效类型「{raw['kind']}」", f"改为：{', '.join(model.KINDS)}", allowed=list(model.KINDS))
        )
    if "description" in raw and not isinstance(raw["description"], str):
        errors.append(diag("/description", "E_SCHEMA_TYPE", "description 必须是字符串", "用一句话描述用途"))
    if "tags" in raw:
        tags = raw["tags"]
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            errors.append(diag("/tags", "E_SCHEMA_TYPE", "tags 必须是字符串数组", '如 ["火焰", "命中"]'))
    if "palette" in raw:
        p = raw["palette"]
        if not isinstance(p, str) or not model.PALETTE_ID_RE.match(p):
            errors.append(diag("/palette", "E_SCHEMA_PATTERN", "palette 必须是调色板 id（小写字母/数字/下划线）", "例如 fire_ember"))
    if "seed" in raw:
        s = raw["seed"]
        if not _is_int(s):
            errors.append(diag("/seed", "E_SCHEMA_TYPE", "seed 必须是整数", "如 20261218"))
        elif s < 0 or s > 2147483647:
            errors.append(diag("/seed", "E_SCHEMA_MIN" if s < 0 else "E_SCHEMA_MAX", f"seed {s} 超出 0..2147483647", "使用 32 位非负整数", allowed=[0, 2147483647]))

    if "canvas" in raw:
        canvas = raw["canvas"]
        if not isinstance(canvas, dict):
            errors.append(diag("/canvas", "E_SCHEMA_TYPE", "canvas 必须是对象", '如 {"width":64,"height":64}'))
        else:
            _unknown_keys(canvas, {"width", "height", "scale"}, "/canvas", errors, "canvas ")
            for key, lo, hi in (("width", 8, 256), ("height", 8, 256), ("scale", 1, 8)):
                if key not in canvas:
                    continue
                v = canvas[key]
                p = ptr("/canvas", key)
                if not _is_int(v):
                    errors.append(diag(p, "E_SCHEMA_TYPE", f"canvas.{key} 必须是整数", f"如 64"))
                elif v < lo or v > hi:
                    errors.append(
                        diag(p, "E_SCHEMA_MAX" if v > hi else "E_SCHEMA_MIN", f"canvas.{key}={v} 超出 {lo}..{hi}", f"调整到 {lo}..{hi} 之间", allowed=[lo, hi])
                    )
    if "timing" in raw:
        timing = raw["timing"]
        if not isinstance(timing, dict):
            errors.append(diag("/timing", "E_SCHEMA_TYPE", "timing 必须是对象", '如 {"fps":12,"frames":24}'))
        else:
            _unknown_keys(timing, {"fps", "frames", "loop"}, "/timing", errors, "timing ")
            if "fps" in timing:
                v = timing["fps"]
                fps_min = 1 if (raw.get("domain") == "art" or str(raw.get("kind", "")).startswith("art.")) else 6
                if not _is_num(v):
                    errors.append(diag("/timing/fps", "E_SCHEMA_TYPE", "fps 必须是数字", "默认 12"))
                elif v < fps_min or v > 60:
                    errors.append(diag("/timing/fps", "E_SCHEMA_MIN" if v < fps_min else "E_SCHEMA_MAX", f"fps {v} 超出 {fps_min}..60", f"取 {fps_min} 到 60 之间", allowed=[fps_min, 60]))
            if "frames" in timing:
                v = timing["frames"]
                if not _is_int(v):
                    errors.append(diag("/timing/frames", "E_SCHEMA_TYPE", "frames 必须是整数", "如 24"))
                elif v < 1 or v > HARD_LIMITS["frames_max"]:
                    errors.append(
                        diag("/timing/frames", "E_SCHEMA_MIN" if v < 1 else "E_SCHEMA_MAX", f"frames={v} 超出 1..{HARD_LIMITS['frames_max']}", "调整到 1..128 帧", allowed=[1, HARD_LIMITS["frames_max"]])
                    )
            if "loop" in timing and not isinstance(timing["loop"], bool):
                errors.append(diag("/timing/loop", "E_SCHEMA_TYPE", "loop 必须是 true/false", "改为布尔值"))
    if "pivot" in raw:
        _validate_vec2(raw["pivot"], "/pivot", errors)
    if "anchors" in raw:
        anchors = raw["anchors"]
        if not isinstance(anchors, dict):
            errors.append(diag("/anchors", "E_SCHEMA_TYPE", "anchors 必须是 名称→{x,y} 对象", '如 {"target":{"x":54,"y":32}}'))
        else:
            for name, vec in anchors.items():
                if not str(name).strip():
                    errors.append(diag(f"/anchors/{_esc(name)}", "E_SCHEMA_PATTERN", "锚点名不能为空", "使用非空字符串"))
                _validate_vec2(vec, f"/anchors/{_esc(name)}", errors)

    if "events" in raw:
        events = raw["events"]
        if not isinstance(events, list):
            errors.append(diag("/events", "E_SCHEMA_TYPE", "events 必须是数组", "如 [{\"name\":\"impact\",\"frame\":6}]"))
        else:
            if len(events) > HARD_LIMITS["events_max"]:
                errors.append(diag("/events", "E_SCHEMA_MAX", f"事件数 {len(events)} 超过上限 {HARD_LIMITS['events_max']}", "合并事件或调低数量", allowed=[0, HARD_LIMITS["events_max"]]))
            for i, ev in enumerate(events):
                p = ptr("events", i)
                if not isinstance(ev, dict):
                    errors.append(diag(p, "E_SCHEMA_TYPE", "事件必须是对象", '如 {"name":"impact","frame":6}'))
                    continue
                _unknown_keys(ev, {"name", "frame", "meta"}, p, errors, "事件")
                if not isinstance(ev.get("name"), str) or not ev.get("name", "").strip():
                    errors.append(diag(f"{p}/name", "E_SCHEMA_REQUIRED", "事件缺少非空 name", f"建议使用标准词：{', '.join(model.STANDARD_EVENTS)}"))
                if "frame" not in ev or not _is_int(ev.get("frame")):
                    errors.append(diag(f"{p}/frame", "E_SCHEMA_REQUIRED" if "frame" not in ev else "E_SCHEMA_TYPE", "事件缺少整数 frame", "如 6"))
                elif ev["frame"] < 0 or ev["frame"] > HARD_LIMITS["frames_max"]:
                    errors.append(diag(f"{p}/frame", "E_SCHEMA_MIN" if ev["frame"] < 0 else "E_SCHEMA_MAX", f"事件帧 {ev['frame']} 超出 0..{HARD_LIMITS['frames_max']}", "调整事件帧到有效范围", allowed=[0, HARD_LIMITS["frames_max"]]))
                if "meta" in ev and not isinstance(ev["meta"], dict):
                    errors.append(diag(f"{p}/meta", "E_SCHEMA_TYPE", "事件 meta 必须是对象", '如 {"hitstop_frames": 1}'))

    if "layers" in raw:
        layers = raw["layers"]
        if not isinstance(layers, list):
            errors.append(diag("/layers", "E_SCHEMA_TYPE", "layers 必须是图层数组", '如 [{"id":"glow","atom":{"type":"glow"}}]'))
        else:
            if len(layers) > HARD_LIMITS["layers_max"]:
                errors.append(diag("/layers", "E_SCHEMA_MAX", f"图层数 {len(layers)} 超过上限 {HARD_LIMITS['layers_max']}", "合并图层或减少数量", allowed=[1, HARD_LIMITS["layers_max"]]))
            domain = raw.get("domain") or ("art" if str(raw.get("kind", "")).startswith("art.") else "vfx")
            allowed_atoms = model.DOMAIN_ATOM_TYPES.get(domain, model.ATOM_TYPES)
            for i, layer in enumerate(layers):
                _validate_layer(layer, ptr("layers", i), errors)
                if isinstance(layer, dict):
                    atom_type = (layer.get("atom") or {}).get("type") if isinstance(layer.get("atom"), dict) else None
                    if atom_type in ATOM_SPECS and atom_type not in allowed_atoms:
                        errors.append(
                            diag(
                                f"{ptr('layers', i)}/atom/type",
                                "E_DOMAIN_ATOM",
                                f"原子「{atom_type}」不属于 domain={domain}",
                                f"domain={domain} 允许原子：{', '.join(allowed_atoms)}",
                                allowed=list(allowed_atoms),
                            )
                        )

    if "triggers" in raw:
        triggers = raw["triggers"]
        if not isinstance(triggers, list):
            errors.append(diag("/triggers", "E_SCHEMA_TYPE", "triggers 必须是数组", "没有触发器可写 []"))
        else:
            for i, trig in enumerate(triggers):
                p = ptr("triggers", i)
                if not isinstance(trig, dict):
                    errors.append(diag(p, "E_SCHEMA_TYPE", "触发器必须是对象", '如 {"on":"impact","emit":"sparks"}'))
                    continue
                _unknown_keys(trig, {"on", "emit", "at_layer", "offset", "when"}, p, errors, "触发器")
                for key in ("on", "emit"):
                    if not isinstance(trig.get(key), str) or not trig.get(key):
                        errors.append(diag(f"{p}/{key}", "E_SCHEMA_REQUIRED", f"触发器缺少 {key}", "填写事件名/图层 id"))
                if "offset" in trig and not _is_int(trig["offset"]):
                    errors.append(diag(f"{p}/offset", "E_SCHEMA_TYPE", "offset 必须是整数", "如 0"))
                if "when" in trig:
                    when = trig["when"]
                    if not isinstance(when, dict):
                        errors.append(diag(f"{p}/when", "E_SCHEMA_TYPE", "when 必须是对象", '如 {"frame":"release"}'))
                    else:
                        _unknown_keys(when, {"frame"}, f"{p}/when", errors, "when ")
                        if not isinstance(when.get("frame"), str) or not when.get("frame"):
                            errors.append(diag(f"{p}/when/frame", "E_SCHEMA_REQUIRED", "when.frame 必须是事件名", "如 \"release\""))

    if "export" in raw:
        export = raw["export"]
        if not isinstance(export, dict):
            errors.append(diag("/export", "E_SCHEMA_TYPE", "export 必须是对象", '如 {"formats":["spritesheet"],"scale":4}'))
    else:
        export = None
    if isinstance(export, dict):
        _unknown_keys(export, {"formats", "scale", "trim", "metadata", "padding", "outline", "columns", "parts"}, "/export", errors, "export ")
        if "formats" in export:
            fmts = export["formats"]
            if not isinstance(fmts, list) or not fmts:
                errors.append(diag("/export/formats", "E_SCHEMA_TYPE", "formats 必须是非空数组", f"可选：{', '.join(model.EXPORT_FORMATS)}", allowed=list(model.EXPORT_FORMATS)))
            else:
                for i, f in enumerate(fmts):
                    if f not in model.EXPORT_FORMATS:
                        errors.append(diag(f"/export/formats/{i}", "E_SCHEMA_ENUM", f"未知导出格式「{f}」", f"改为：{', '.join(model.EXPORT_FORMATS)}", allowed=list(model.EXPORT_FORMATS)))
        if "scale" in export:
            v = export["scale"]
            if not _is_int(v) or v < 1 or v > 8:
                errors.append(diag("/export/scale", "E_SCHEMA_TYPE" if not _is_int(v) else "E_SCHEMA_MAX", f"export.scale={v} 非法", "取 1..8 的整数", allowed=[1, 8]))
        if "trim" in export and not isinstance(export["trim"], bool):
            errors.append(diag("/export/trim", "E_SCHEMA_TYPE", "trim 必须是 true/false", "改为布尔值"))
        if "metadata" in export and export["metadata"] != "pixelloom":
            errors.append(diag("/export/metadata", "E_SCHEMA_ENUM", "metadata 目前只支持 pixelloom", "改为 \"pixelloom\"", allowed=["pixelloom"]))
        if "padding" in export:
            v = export["padding"]
            if not _is_int(v) or v < 0 or v > 16:
                errors.append(diag("/export/padding", "E_SCHEMA_TYPE" if not _is_int(v) else "E_SCHEMA_MAX", "padding 必须是 0..16 的整数", "取 0..16", allowed=[0, 16]))
        if "columns" in export:
            v = export["columns"]
            if not _is_int(v) or v < 1 or v > 64:
                errors.append(diag("/export/columns", "E_SCHEMA_TYPE" if not _is_int(v) else "E_SCHEMA_MAX", "columns 必须是 1..64 的整数", "取 1..64", allowed=[1, 64]))
        if "outline" in export and export["outline"] not in ("none", "outer"):
            errors.append(diag("/export/outline", "E_SCHEMA_ENUM", "outline 只支持 none/outer", "改为 none 或 outer", allowed=["none", "outer"]))
        if "parts" in export:
            parts = export["parts"]
            if not isinstance(parts, list):
                errors.append(diag("/export/parts", "E_SCHEMA_TYPE", "export.parts 必须是数组", '如 [{"name":"body","layers":["body_icon"],"frames":[0]}]'))
            elif len(parts) > 16:
                errors.append(diag("/export/parts", "E_SCHEMA_MAX", f"导出分层数 {len(parts)} 超出上限 16", "最多声明 16 个 parts", allowed=[0, 16]))
            else:
                for i, part in enumerate(parts):
                    p = ptr("export", "parts", i)
                    if not isinstance(part, dict):
                        errors.append(diag(p, "E_SCHEMA_TYPE", "part 必须是对象", '如 {"name":"body","layers":["body_icon"],"frames":[0]}'))
                        continue
                    _unknown_keys(part, {"name", "layers", "frames"}, p, errors, "导出分层")
                    name = part.get("name")
                    if not isinstance(name, str) or not model.PALETTE_ID_RE.match(name or "") or len(name) > 24:
                        errors.append(diag(f"{p}/name", "E_SCHEMA_PATTERN", "part.name 必须是 1–24 位小写字母/数字/下划线", "例如 body / trail / digits"))
                    layers = part.get("layers")
                    if not isinstance(layers, list) or not layers or any(not isinstance(x, str) or not x for x in layers):
                        errors.append(diag(f"{p}/layers", "E_SCHEMA_TYPE", "part.layers 必须是非空图层 id 数组", '如 ["body_icon"]'))
                    if "frames" in part:
                        frames = part["frames"]
                        if not isinstance(frames, list) or not frames or any(not _is_int(f) or f < 0 or f > HARD_LIMITS["frames_max"] for f in frames):
                            errors.append(diag(f"{p}/frames", "E_SCHEMA_TYPE", "part.frames 必须是非空帧号整数数组（0..128）", "例如 [0] 导出单帧，或省略导出全部帧"))
    return errors


# ---------------------------------------------------------------- 语义层
def event_frames(normalized: dict) -> dict[str, int]:
    return {ev["name"]: int(ev["frame"]) for ev in normalized.get("events", [])}


def resolve_at(at: Any, events: dict[str, int], default: int = 0) -> int:
    if isinstance(at, int) and not isinstance(at, bool):
        return at
    if isinstance(at, str):
        return events.get(at, default)
    if isinstance(at, dict):
        return events.get(str(at.get("cue", "")), default) + int(at.get("offset", 0) or 0)
    return default


def atom_roles(atom: dict) -> list[str]:
    roles: list[str] = []
    for key in ("role", "core_role", "glow_role", "spark_role", "edge_role", "tint_role", "shadow_role"):
        v = atom.get(key)
        if isinstance(v, str) and v:
            roles.append(v)
    return roles


def validate_semantics(normalized: dict, palettes: dict[str, dict], settings=None) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    max_layers = getattr(settings, "max_layers", HARD_LIMITS["layers_max"]) if settings else HARD_LIMITS["layers_max"]
    max_particles = getattr(settings, "max_particles", HARD_LIMITS["total_particles_max"]) if settings else HARD_LIMITS["total_particles_max"]
    max_frames = getattr(settings, "max_frames", HARD_LIMITS["frames_max"]) if settings else HARD_LIMITS["frames_max"]

    frames = int(normalized["timing"]["frames"])
    if frames > max_frames:
        errors.append(diag("/timing/frames", "E_SEM_BUDGET", f"frames={frames} 超过当前预算 {max_frames}", f"调低到 {max_frames} 以下或调整配置 [render] max_frames", allowed=[1, max_frames]))
    layers = normalized.get("layers", [])
    if not layers:
        errors.append(diag("/layers", "E_SEM_NO_LAYERS", "至少需要一个图层", "添加一个图层，例如 {\"id\":\"glow\",\"atom\":{\"type\":\"glow\"}}"))
    if len(layers) > max_layers:
        errors.append(diag("/layers", "E_SEM_BUDGET", f"图层数 {len(layers)} 超过当前预算 {max_layers}", f"减少到 {max_layers} 个图层以内", allowed=[1, max_layers]))

    # 事件
    evs = normalized.get("events", [])
    ev_names: set[str] = set()
    prev_frame = -1
    for i, ev in enumerate(evs):
        p = ptr("events", i)
        if ev["name"] in ev_names:
            errors.append(diag(ptr(p, "name") if False else f"{p}/name", "E_SEM_DUPLICATE_EVENT", f"事件名「{ev['name']}」重复", "事件名需唯一；需要重复触发请用 offset"))
        ev_names.add(ev["name"])
        f = int(ev["frame"])
        if f < prev_frame:
            errors.append(diag(f"{p}/frame", "E_SEM_EVENT_ORDER", f"事件「{ev['name']}」帧 {f} 早于前一个事件帧 {prev_frame}", "events 必须按帧不递减排序"))
        prev_frame = f
        if f >= frames:
            warnings.append(diag(f"{p}/frame", "W_SEM_EVENT_OUT_OF_RANGE", f"事件「{ev['name']}」帧 {f} 超出总帧数 {frames}", f"调到 0..{frames - 1}，否则运行时不会触发"))

    palette_ids = set(palettes.keys())
    spec_palette = normalized["palette"]
    if spec_palette not in palette_ids:
        errors.append(
            diag("/palette", "E_SEM_PALETTE_UNKNOWN", f"调色板「{spec_palette}」不存在", f"从内置/已加载调色板选择：{', '.join(sorted(palette_ids))}", allowed=sorted(palette_ids))
        )
    palette_cache: dict[str, dict] = {}

    def get_palette(pid: str) -> dict | None:
        if pid not in palette_cache:
            palette_cache[pid] = palettes.get(pid, {})
        return palette_cache[pid] or None

    anchors = set(normalized.get("anchors", {}).keys()) | {"pivot"}
    layer_ids: list[str] = []
    seen_ids: set[str] = set()
    total_particles = 0
    impact_referenced = False
    local_refs: list[str] = []

    for i, layer in enumerate(layers):
        lp = ptr("layers", i)
        lid = layer.get("id", "")
        if lid in seen_ids:
            errors.append(diag(f"{lp}/id", "E_SEM_DUPLICATE_LAYER_ID", f"图层 id「{lid}」重复", "每个图层 id 必须唯一"))
        seen_ids.add(lid)
        layer_ids.append(lid)

        pid = layer.get("palette", spec_palette)
        if pid not in palette_ids:
            errors.append(diag(f"{lp}/palette", "E_SEM_PALETTE_UNKNOWN", f"调色板「{pid}」不存在", f"可选：{', '.join(sorted(palette_ids))}", allowed=sorted(palette_ids)))
        palette = get_palette(pid) or {}
        palette_roles = set(palette.get("roles", {}).keys())

        if isinstance(layer.get("origin"), str) and layer["origin"] not in anchors:
            errors.append(
                diag(f"{lp}/origin", "E_SEM_UNKNOWN_ANCHOR", f"锚点「{layer['origin']}」未定义", f"在 anchors 里声明，或改为 pivot / {', '.join(sorted(anchors - {'pivot'}))}", allowed=sorted(anchors))
            )
        at = layer.get("at", 0)
        if isinstance(at, str) and at not in ev_names:
            errors.append(diag(f"{lp}/at", "E_SEM_UNKNOWN_CUE", f"事件「{at}」未在 events 中定义", f"声明事件或改为帧号；现有事件：{', '.join(sorted(ev_names)) or '无'}", allowed=sorted(ev_names)))
        elif isinstance(at, dict) and at.get("cue") not in ev_names:
            errors.append(diag(f"{lp}/at/cue", "E_SEM_UNKNOWN_CUE", f"事件「{at.get('cue')}」未在 events 中定义", f"声明事件或改为帧号；现有事件：{', '.join(sorted(ev_names)) or '无'}", allowed=sorted(ev_names)))
        if at == "impact" or (isinstance(at, dict) and at.get("cue") == "impact"):
            impact_referenced = True

        # role_map 目标角色存在性
        for k, v in (layer.get("role_map") or {}).items():
            if palette_roles and v not in palette_roles:
                errors.append(diag(f"{lp}/role_map/{_esc(k)}", "E_SEM_ROLE_UNKNOWN", f"调色板 {pid} 没有角色「{v}」", f"该调色板可用角色：{', '.join(sorted(palette_roles))}", allowed=sorted(palette_roles)))

        atom = layer.get("atom", {})
        atype = atom.get("type", "")
        if atype not in ATOM_SPECS:
            errors.append(diag(f"{lp}/atom/type", "E_SCHEMA_ENUM", f"未知原子类型「{atype}」", f"改为：{', '.join(ATOM_TYPES)}", allowed=list(ATOM_TYPES)))
            continue

        role_map = layer.get("role_map") or {}
        for r in atom_roles(atom):
            mapped = role_map.get(r, r)
            if palette_roles and mapped not in palette_roles:
                errors.append(diag(f"{lp}/atom", "E_SEM_ROLE_UNKNOWN", f"调色板 {pid} 没有角色「{mapped}」", f"可用角色：{', '.join(sorted(palette_roles))}", allowed=sorted(palette_roles)))

        if atype in ("trail", "trail_ribbon"):
            follow = atom.get("follow")
            if follow:
                if follow == lid:
                    errors.append(diag(f"{lp}/atom/follow", "E_SEM_UNKNOWN_FOLLOW_LAYER", f"{atype} 不能跟随自身", "改为其它图层 id"))
                elif follow not in [l.get("id") for l in layers if isinstance(l, dict)]:
                    errors.append(diag(f"{lp}/atom/follow", "E_SEM_UNKNOWN_FOLLOW_LAYER", f"跟随图层「{follow}」不存在", "填写已定义的图层 id"))

        if atype == "local_asset":
            asset_ref = atom.get("asset_id")
            if not isinstance(asset_ref, str) or not re.match(r"^(local:)?a_[a-z0-9]+$", asset_ref or ""):
                errors.append(diag(f"{lp}/atom/asset_id", "E_SWAP_ASSET_ID", f"用户素材引用「{asset_ref}」格式非法", "写成 local:a_xxx（本地素材库用户素材 id），先调用 inspect_user_asset 检查适配"))
            else:
                local_refs.append(asset_ref[6:] if asset_ref.startswith("local:") else asset_ref)
            if normalized.get("license") != "user_owned":
                warnings.append(diag("/license", "W_SWAP_LICENSE_HINT", "图层引用了用户素材，但 spec 未标记 license=\"user_owned\"", "在配方/模板声明 license=\"user_owned\"，导出会保留路径引用而不复制用户文件"))

        count = model.atom_particle_count(atom)
        if count > HARD_LIMITS["layer_particles_max"]:
            errors.append(
                diag(f"{lp}/atom/count", "E_SEM_BUDGET", f"单层粒子数 {count} 超过上限 {HARD_LIMITS['layer_particles_max']}", f"调低 count 到 {HARD_LIMITS['layer_particles_max']} 以下，或拆成多个图层", allowed=[1, HARD_LIMITS["layer_particles_max"]])
            )
        total_particles += count

        start = resolve_at(at, event_frames(normalized))
        if start < 0:
            warnings.append(diag(f"{lp}/at", "W_SEM_NEGATIVE_START", f"图层起始帧为 {start}（早于第 0 帧）", "会从第 0 帧开始渲染，可考虑调整 offset"))
        dur = layer.get("duration")
        if dur is None:
            atom_meta = ATOM_SPECS[atype]["fields"]
            if atype in ("particle_burst", "spark", "debris"):
                life = atom.get("life", atom_meta["life"].get("default"))
                dur = int(max(life)) if isinstance(life, list) else int(life)
            elif atype == "flash" and atom.get("duration") is not None:
                dur = int(atom["duration"])
            else:
                dur = max(1, frames - max(0, start))
        else:
            dur = int(dur)
        if start + dur > frames:
            warnings.append(
                diag(f"{lp}/duration", "W_SEM_DURATION_CLIPPED", f"图层「{lid}」结束帧 {start + dur} 超出总帧数 {frames}，超出部分被截断", "调低 duration 或增加 timing.frames")
            )

    if total_particles > max_particles:
        errors.append(
            diag("/layers", "E_SEM_BUDGET_PARTICLES", f"总粒子数 {total_particles} 超过上限 {max_particles}", f"减少粒子数或拆分为多次渲染", allowed=[0, max_particles])
        )

    for i, trig in enumerate(normalized.get("triggers", [])):
        tp = ptr("triggers", i)
        if trig.get("on") not in ev_names:
            errors.append(diag(f"{tp}/on", "E_SEM_UNKNOWN_CUE", f"触发器事件「{trig.get('on')}」未在 events 中定义", f"现有事件：{', '.join(sorted(ev_names)) or '无'}", allowed=sorted(ev_names)))
        if trig.get("emit") not in seen_ids:
            errors.append(diag(f"{tp}/emit", "E_SEM_TRIGGER_REF", f"emit 图层「{trig.get('emit')}」不存在", "填写已定义的图层 id", allowed=sorted(seen_ids)))
        if trig.get("at_layer") and trig["at_layer"] not in seen_ids:
            errors.append(diag(f"{tp}/at_layer", "E_SEM_TRIGGER_REF", f"at_layer「{trig['at_layer']}」不存在", "填写已定义的图层 id", allowed=sorted(seen_ids)))
        when = trig.get("when") or {}
        if when.get("frame") and when["frame"] not in ev_names:
            errors.append(diag(f"{tp}/when/frame", "E_SEM_UNKNOWN_CUE", f"when.frame 事件「{when['frame']}」未定义", f"现有事件：{', '.join(sorted(ev_names)) or '无'}", allowed=sorted(ev_names)))

    if "impact" in ev_names and layers and not impact_referenced:
        warnings.append(diag("/events", "W_SEM_IMPACT_UNREFERENCED", "存在 impact 事件但没有任何图层绑定到 impact", "给核心图层写 \"at\": \"impact\"，或删除多余的 impact 事件"))

    # 导出分层（parts）：图层引用与重名校验（C-06 弹体/拖尾分离、C-09 数字/底板分层）
    export_parts = (normalized.get("export") or {}).get("parts") or []
    seen_part_names: set[str] = set()
    for i, part in enumerate(export_parts):
        pp = ptr("export", "parts", i)
        pname = part.get("name", "")
        if pname in seen_part_names:
            errors.append(diag(f"{pp}/name", "E_EXPORT_PART_DUPLICATE", f"导出分层名「{pname}」重复", "每个 part.name 必须唯一"))
        seen_part_names.add(pname)
        for j, lid in enumerate(part.get("layers", [])):
            if lid not in seen_ids:
                errors.append(diag(f"{pp}/layers/{j}", "E_EXPORT_PART_REF", f"导出分层引用的图层「{lid}」不存在", f"现有图层：{', '.join(seen_ids) or '无'}", allowed=sorted(seen_ids)))
        for j, f in enumerate(part.get("frames", []) or []):
            if f >= frames:
                errors.append(diag(f"{pp}/frames/{j}", "E_EXPORT_PART_FRAME", f"导出分层帧 {f} 超出总帧数 {frames}", f"改为 0..{frames - 1} 或省略 frames", allowed=[0, max(0, frames - 1)]))
    if normalized.get("pattern") == "local_swap":
        has_local = any((l.get("atom", {}).get("type") == "local_asset") for l in layers)
        if not has_local:
            errors.append(diag("/layers", "E_SWAP_NO_LOCAL_LAYER", "pattern=local_swap 需要至少一个 local_asset 图层", "使用 local_swap_hit 配方并传 user_asset 槽位，或添加 atom.type=local_asset 图层"))
    if normalized.get("license") == "user_owned" and not any((l.get("atom", {}).get("type") == "local_asset") for l in layers) and normalized.get("pattern") == "local_swap":
        warnings.append(diag("/license", "W_SWAP_EMPTY", "标记 user_owned 但没有 local_asset 图层", "检查换皮配方是否漏了用户素材槽"))

    # 动作时序（act）：命中帧范围/顺序、命中停顿上限、起手+收招边界
    act = normalized.get("act")
    if isinstance(act, dict):
        prev_hit_frame = -1
        for i, hit in enumerate(act.get("hits") or []):
            hp = f"/act/hits/{i}"
            hf = int(hit.get("frame", 0))
            if hf < 0 or hf >= frames:
                errors.append(
                    diag(f"{hp}/frame", "E_SEM_ACT_RANGE", f"命中帧 {hf} 超出总帧数 {frames}", f"调到 0..{frames - 1}，或同步修改 timing.frames", allowed=[0, max(0, frames - 1)])
                )
            if i > 0 and hf < prev_hit_frame:
                errors.append(diag(f"{hp}/frame", "E_SEM_ACT_ORDER", f"命中帧 {hf} 早于前一个命中帧 {prev_hit_frame}", "hits 必须按 frame 不递减排序"))
            prev_hit_frame = max(prev_hit_frame, hf)
            freeze_ms = int(hit.get("freeze_ms", 0))
            if freeze_ms > MAX_HITSTOP_MS:
                warnings.append(
                    diag(f"{hp}/freeze_ms", "W_SEM_ACT_FREEZE_LONG", f"命中停顿 {freeze_ms}ms 超过 {MAX_HITSTOP_MS}ms", "超过 0.3s 容易读成掉帧/卡顿，建议缩短停顿并延长收招")
                )
        windup = int(act.get("windup_frames", 0) or 0)
        recovery = int(act.get("recovery_frames", 0) or 0)
        if windup + recovery > max(0, frames - 1):
            warnings.append(
                diag("/act", "W_SEM_ACT_RANGE", f"windup({windup}) + recovery({recovery}) 超出总帧数 {frames}", "显式 act 覆盖时保证起手 + 收招不超过 frames-1")
            )
    # 美术域专项校验（stencil 引用、网格尺寸、nine_slice、autotile 等）
    if (normalized.get("domain") or ("art" if str(normalized.get("kind", "")).startswith("art.") else "vfx")) == "art":
        try:
            from ..art.validate import validate_art_spec

            art_errors, art_warnings = validate_art_spec(normalized, palettes)
            errors.extend(art_errors)
            warnings.extend(art_warnings)
        except Exception as exc:  # noqa: BLE001
            errors.append(diag("/layers", "E_ART_INTERNAL", f"美术校验异常：{exc}", "检查 art 图层/部件库"))
    return errors, warnings


def validate_spec(
    raw: Any,
    *,
    palettes: dict[str, dict] | None = None,
    settings=None,
    clamp: bool = False,
) -> dict:
    """完整校验：structure → normalize → semantics。

    返回 {ok, errors, warnings, spec(规范化), spec_hash}。
    """
    if palettes is None:
        from ..palettes import load_palettes

        palettes = load_palettes()
    errors = validate_structure(raw)
    if errors:
        normalized = None
        if isinstance(raw, dict):
            try:
                normalized = model.normalize(raw, clamp=clamp)
            except Exception:  # noqa: BLE001  结构错误时规范化可能失败，返回可读诊断优先
                normalized = None
        return {
            "ok": False,
            "errors": errors,
            "warnings": [],
            "spec": normalized,
            "spec_hash": model.spec_hash(normalized) if normalized else "",
        }
    normalized = model.normalize(raw, clamp=clamp)
    semi_errors, warnings = validate_semantics(normalized, palettes, settings=settings)
    all_errors = errors + semi_errors
    if clamp and "export" in normalized:
        # 规范化时若做了钳制，给出 warning 便于调用方知道
        warnings = list(warnings)
    return {
        "ok": not all_errors,
        "errors": all_errors,
        "warnings": warnings,
        "spec": normalized,
        "spec_hash": model.spec_hash(normalized),
    }


def validate_palette(raw: Any, existing_ids: set[str] | None = None, *, file: str = "") -> list[dict]:
    errors: list[dict] = []
    if not isinstance(raw, dict):
        return [diag("", "E_PALETTE_TYPE", "PaletteUnit 必须是 JSON 对象", "顶层写成 {...}")]
    allowed = {"id", "name", "version", "intent", "tags", "roles", "ramp", "ramp_roles", "blend_hints", "usage", "element", "accent"}
    for key in raw:
        if key not in allowed:
            errors.append(diag(ptr(key), "E_PALETTE_UNKNOWN_FIELD", f"调色板不接受字段「{key}」", f"允许字段：{', '.join(sorted(allowed))}", allowed=sorted(allowed)))
    pid = raw.get("id")
    if not isinstance(pid, str) or not model.PALETTE_ID_RE.match(pid or ""):
        errors.append(diag("/id", "E_PALETTE_REQUIRED", "调色板缺少合法 id（小写字母/数字/下划线）", "例如 fire_ember"))
    elif existing_ids and pid in existing_ids:
        errors.append(diag("/id", "E_PALETTE_DUPLICATE", f"调色板 id「{pid}」重复（{file}）", "换一个唯一 id"))
    if not isinstance(raw.get("name"), str) or not raw.get("name"):
        errors.append(diag("/name", "E_PALETTE_REQUIRED", "缺少中文名 name", "例如「余烬火」"))
    ver = raw.get("version")
    if not isinstance(ver, int) or isinstance(ver, bool) or ver < 1:
        errors.append(diag("/version", "E_PALETTE_TYPE", "version 必须是 >=1 的整数", "首次发布写 1"))
    for key in ("intent", "tags"):
        v = raw.get(key, [])
        if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
            errors.append(diag(f"/{key}", "E_PALETTE_TYPE", f"{key} 必须是字符串数组", "例如 [\"火焰\",\"爆炸\"]"))
    roles = raw.get("roles")
    if not isinstance(roles, dict):
        errors.append(diag("/roles", "E_PALETTE_REQUIRED", "roles 必须是 角色→颜色 的对象", "至少包含 core/hot/mid/edge/dark"))
        roles = {}
    for role_key in model.REQUIRED_ROLES:
        if role_key not in roles:
            errors.append(diag(f"/roles/{role_key}", "E_PALETTE_REQUIRED", f"缺少必需角色「{role_key}」", f"至少提供：{', '.join(model.REQUIRED_ROLES)}"))
    for role, color in roles.items():
        if role not in model.ROLE_NAMES:
            errors.append(diag(f"/roles/{_esc(role)}", "E_PALETTE_ENUM", f"未知角色「{role}」", f"合法角色：{', '.join(model.ROLE_NAMES)}", allowed=list(model.ROLE_NAMES)))
        if not isinstance(color, str) or not model.COLOR_RE.match(color):
            errors.append(diag(f"/roles/{_esc(role)}", "E_PALETTE_COLOR", f"颜色「{color}」不是 #RRGGBB", "使用 6 位十六进制颜色，如 #ff9f1c"))
    ramp = raw.get("ramp")
    ramp_roles = raw.get("ramp_roles")
    if not isinstance(ramp, list) or len(ramp) < 2:
        errors.append(diag("/ramp", "E_PALETTE_TYPE", "ramp 必须是至少 2 个颜色的数组（亮→暗）", "例如 [\"#fffbe6\",\"#ff9f1c\",\"#7a2a12\"]"))
        ramp = []
    else:
        for i, color in enumerate(ramp):
            if not isinstance(color, str) or not model.COLOR_RE.match(color):
                errors.append(diag(f"/ramp/{i}", "E_PALETTE_COLOR", f"色阶颜色「{color}」不是 #RRGGBB", "使用 #RRGGBB"))
    if not isinstance(ramp_roles, list) or len(ramp_roles) != len(ramp):
        errors.append(diag("/ramp_roles", "E_PALETTE_TYPE", "ramp_roles 必须与 ramp 等长", "每个色阶档位对应一个角色名"))
    else:
        for i, role in enumerate(ramp_roles):
            if role not in roles:
                errors.append(diag(f"/ramp_roles/{i}", "E_PALETTE_ENUM", f"ramp_roles[{i}] 引用了不存在的角色「{role}」", f"改为 roles 中已定义的角色：{', '.join(sorted(roles))}", allowed=sorted(roles)))
    hints = raw.get("blend_hints", {})
    if not isinstance(hints, dict):
        errors.append(diag("/blend_hints", "E_PALETTE_TYPE", "blend_hints 必须是 角色→混合模式 的对象", '如 {"glow":"add"}'))
    else:
        for role, mode in hints.items():
            if role not in model.ROLE_NAMES:
                errors.append(diag(f"/blend_hints/{_esc(role)}", "E_PALETTE_ENUM", f"未知角色「{role}」", f"合法角色：{', '.join(model.ROLE_NAMES)}", allowed=list(model.ROLE_NAMES)))
            if mode not in model.BLEND_MODES:
                errors.append(diag(f"/blend_hints/{_esc(role)}", "E_PALETTE_ENUM", f"未知混合模式「{mode}」", "改为 normal 或 add", allowed=list(model.BLEND_MODES)))
    if not isinstance(raw.get("usage"), str) or not raw.get("usage"):
        errors.append(diag("/usage", "E_PALETTE_REQUIRED", "缺少 usage 用途说明（给 LLM 看）", "用一句话描述适用场景"))
    if "element" in raw and raw["element"] is not None:
        el = raw["element"]
        if not isinstance(el, str) or not model.PALETTE_ID_RE.match(el):
            errors.append(diag("/element", "E_PALETTE_TYPE", "element 必须是元素标识（小写字母/数字/下划线）", "例如 fire / ice / thunder / wind"))
    if "accent" in raw and raw["accent"] is not None:
        ac = raw["accent"]
        if not isinstance(ac, str) or not model.COLOR_RE.match(ac):
            errors.append(diag("/accent", "E_PALETTE_COLOR", f"accent「{ac}」不是 #RRGGBB", "使用 6 位十六进制颜色，如 #ffd166"))
    return errors


def validate_recipe(raw: Any, palette_ids: set[str] | None = None, recipe_ids: set[str] | None = None) -> list[dict]:
    errors: list[dict] = []
    if not isinstance(raw, dict):
        return [diag("", "E_RECIPE_TYPE", "Recipe 必须是 JSON 对象", "顶层写成 {...}")]
    allowed = {"id", "name", "kind", "intent", "tags", "description", "recipe_version", "slots", "derived", "template", "example", "pattern", "domain"}
    for key in raw:
        if key not in allowed:
            errors.append(diag(ptr(key), "E_RECIPE_UNKNOWN_FIELD", f"配方不接受字段「{key}」", f"允许字段：{', '.join(sorted(allowed))}", allowed=sorted(allowed)))
    rid = raw.get("id")
    if not isinstance(rid, str) or not model.PALETTE_ID_RE.match(rid or ""):
        errors.append(diag("/id", "E_RECIPE_REQUIRED", "配方缺少合法 id", "例如 hit_slash_impact"))
    elif recipe_ids and rid in recipe_ids:
        errors.append(diag("/id", "E_RECIPE_DUPLICATE", f"配方 id「{rid}」重复", "使用唯一 id"))
    if not isinstance(raw.get("name"), str) or not raw.get("name"):
        errors.append(diag("/name", "E_RECIPE_REQUIRED", "缺少中文名 name", "如「近战斩击命中」"))
    if raw.get("kind") not in model.KINDS:
        errors.append(diag("/kind", "E_RECIPE_ENUM", f"非法 kind「{raw.get('kind')}」", f"改为：{', '.join(model.KINDS)}", allowed=list(model.KINDS)))
    if "domain" in raw and raw["domain"] not in model.DOMAINS:
        errors.append(diag("/domain", "E_RECIPE_ENUM", f"未知 domain「{raw.get('domain')}」", "改为 vfx 或 art", allowed=list(model.DOMAINS)))
    if str(raw.get("kind", "")).startswith("art.") and raw.get("domain") not in (None, "art"):
        errors.append(diag("/domain", "E_RECIPE_ENUM", "art.* 配方 domain 必须为 art", "删除 domain 或写 art", allowed=["art"]))
    if "pattern" in raw and raw["pattern"] is not None:
        if raw["pattern"] not in model.PATTERN_IDS:
            errors.append(diag("/pattern", "E_RECIPE_ENUM", f"未知资产模式「{raw['pattern']}」", f"改为：{', '.join(model.PATTERN_IDS)}", allowed=list(model.PATTERN_IDS)))
    slots = raw.get("slots")
    if not isinstance(slots, dict):
        errors.append(diag("/slots", "E_RECIPE_REQUIRED", "slots 必须是对象", '如 {"palette":{"type":"palette","default":"fire_ember"}}'))
    else:
        for sname, sdef in slots.items():
            sp = f"/slots/{_esc(sname)}"
            if not isinstance(sdef, dict):
                errors.append(diag(sp, "E_RECIPE_TYPE", "槽位定义必须是对象", '如 {"type":"number","default":0.6,"min":0,"max":1}'))
                continue
            stype = sdef.get("type")
            if stype not in ("palette", "number", "integer", "enum", "anchor", "direction", "string"):
                errors.append(diag(f"{sp}/type", "E_RECIPE_ENUM", f"未知槽位类型「{stype}」", "可选：palette/number/integer/enum/anchor/direction/string", allowed=["palette", "number", "integer", "enum", "anchor", "direction", "string"]))
            if stype == "palette" and palette_ids is not None:
                default = sdef.get("default")
                if isinstance(default, str) and default.startswith("$"):
                    pass
                elif default not in palette_ids:
                    errors.append(diag(f"{sp}/default", "E_RECIPE_PALETTE_UNKNOWN", f"默认调色板「{default}」不存在", f"可选：{', '.join(sorted(palette_ids))}", allowed=sorted(palette_ids)))
            if stype == "enum" and not isinstance(sdef.get("enum"), list):
                errors.append(diag(f"{sp}/enum", "E_RECIPE_REQUIRED", "enum 槽位需要 enum 列表", "例如 [\"a\",\"b\"]"))
    if not isinstance(raw.get("template"), dict):
        errors.append(diag("/template", "E_RECIPE_REQUIRED", "template 必须是 EffectSpec 模板对象", "写入 kind/canvas/timing/layers 等"))
    if "derived" in raw and not isinstance(raw["derived"], dict):
        errors.append(diag("/derived", "E_RECIPE_TYPE", "derived 必须是 变量→表达式 对象", '如 {"spark_count":"round(lerp(14,40,power))"}'))
    return errors
