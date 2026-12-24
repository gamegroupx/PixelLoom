"""asset.json 语义元数据 JSON Schema（draft 2020-12）与轻量校验器。

不依赖 jsonschema 第三方库：校验器只实现本 Schema 用到的关键字
（type / required / properties / enum / const / pattern / minimum / maximum /
minItems / maxItems / items / additionalProperties / oneOf / anyOf / $ref），
保证离线环境也能 100% 校验。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .taxonomy import (
    ART_FAMILIES,
    ATTACH_MODES,
    ELEMENTS,
    FAMILIES,
    GENRE_IDS,
    OVERLAY_FAMILIES,
    STYLE_IDS,
    TARGETS,
    VFX_FAMILIES,
)

SCHEMA_ID = "https://pixelloom.local/schemas/expansion/asset.schema.json"
ASSET_KINDS = sorted({v["kind"] for v in FAMILIES.values()})
BLEND_MODES = ["normal", "add", "multiply", "screen"]
PARAM_TYPES = ["number", "integer", "boolean", "string"]

_REQUIRED_FIELDS = [
    "schema_version",
    "id",
    "name",
    "type",
    "kind",
    "genres",
    "effect_family",
    "element",
    "style",
    "dimensions",
    "frames",
    "fps",
    "anchor",
    "blend_mode",
    "target",
    "attach_mode",
    "params",
    "compatible_slots",
    "compatible_assets",
    "examples",
    "license",
]


def _anchor_schema() -> dict:
    return {
        "type": "object",
        "required": ["x", "y", "space"],
        "additionalProperties": True,
        "properties": {
            "x": {"type": "number", "minimum": 0},
            "y": {"type": "number", "minimum": 0},
            "space": {"type": "string", "enum": ["canvas_px", "normalized"]},
            "normalized": {
                "type": "object",
                "required": ["x", "y"],
                "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
            },
            "pivot": {"type": "object"},
            "align": {"type": "string"},
        },
    }


def _param_schema() -> dict:
    return {
        "type": "object",
        "required": ["type", "min", "max", "default"],
        "additionalProperties": False,
        "properties": {
            "type": {"type": "string", "enum": PARAM_TYPES},
            "min": {"type": "number"},
            "max": {"type": "number"},
            "default": {"type": ["number", "integer", "boolean", "string"]},
            "unit": {"type": "string"},
            "desc": {"type": "string"},
            "enum": {"type": "array", "items": {"type": "string"}},
        },
    }


def build_asset_schema() -> dict:
    """生成 JSON Schema（Draft 2020-12）。"""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "PixelLoom Expansion Asset Metadata v2",
        "description": "PixelLoom 扩展资产语义元数据（asset.json）：Agent 可理解、可选择、可拼接、可变形、可加强。",
        "type": "object",
        "additionalProperties": True,
        "required": list(_REQUIRED_FIELDS),
        "properties": {
            "schema_version": {"const": "1.0"},
            "id": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{3,63}$"},
            "name": {"type": "string", "minLength": 1},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "type": {"type": "string", "enum": ["vfx", "art", "overlay"]},
            "domain": {"type": "string", "enum": ["vfx", "art"]},
            "kind": {"type": "string", "enum": ASSET_KINDS},
            "genres": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "uniqueItems": True,
                "items": {"type": "string", "enum": list(GENRE_IDS)},
            },
            "effect_family": {"type": "string", "enum": list(FAMILIES.keys())},
            "element": {"type": "string", "enum": list(ELEMENTS.keys())},
            "palette": {"type": "string"},
            "style": {"type": "string", "enum": list(STYLE_IDS)},
            "tags": {"type": "array", "items": {"type": "string"}},
            "hero": {"type": "boolean"},
            "dimensions": {
                "type": "object",
                "required": ["canvas", "frame", "sheet"],
                "additionalProperties": False,
                "properties": {
                    "canvas": {
                        "type": "object",
                        "required": ["width", "height"],
                        "properties": {
                            "width": {"type": "integer", "minimum": 16, "maximum": 256},
                            "height": {"type": "integer", "minimum": 16, "maximum": 256},
                        },
                    },
                    "frame": {
                        "type": "object",
                        "required": ["width", "height"],
                        "properties": {"width": {"type": "integer"}, "height": {"type": "integer"}},
                    },
                    "sheet": {
                        "type": "object",
                        "required": ["width", "height", "columns", "rows"],
                        "properties": {
                            "width": {"type": "integer"},
                            "height": {"type": "integer"},
                            "columns": {"type": "integer"},
                            "rows": {"type": "integer"},
                        },
                    },
                },
            },
            "frames": {"type": "integer", "minimum": 1, "maximum": 128},
            "fps": {"type": "number", "minimum": 1, "maximum": 60},
            "anchor": _anchor_schema(),
            "blend_mode": {"type": "string", "enum": BLEND_MODES},
            "target": {"type": "string", "enum": list(TARGETS)},
            "attach_mode": {"type": "string", "enum": list(ATTACH_MODES)},
            "params": {
                "type": "object",
                "minProperties": 2,
                "additionalProperties": _param_schema(),
            },
            "compatible_slots": {"type": "array", "minItems": 1, "items": {"type": "string"}},
            "compatible_assets": {"type": "array", "items": {"type": "string"}},
            "examples": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["title", "usage"],
                    "additionalProperties": True,
                    "properties": {
                        "title": {"type": "string"},
                        "usage": {"type": "string"},
                        "slots": {"type": "object"},
                        "modifiers": {"type": "array"},
                        "assets": {"type": "array"},
                    },
                },
            },
            "license": {"type": "string", "minLength": 1},
            "license_terms": {"type": "object"},
            "quality": {"type": "object"},
            "audio": {"type": ["object", "null"]},
            "events": {"type": "array"},
            "preview": {"type": "string"},
            "spritesheet": {"type": "string"},
            "recipe": {"type": "string"},
            "effect": {"type": "string"},
            "source": {"type": "string"},
            "created_by": {"type": "string"},
            "created_at": {"type": "string"},
            "seed": {"type": "integer"},
        },
        "allOf": [
            {
                "if": {"properties": {"type": {"const": "vfx"}}, "required": ["type"]},
                "then": {
                    "properties": {
                        "kind": {"enum": sorted({v["kind"] for v in VFX_FAMILIES.values()})},
                        "effect_family": {"enum": list(VFX_FAMILIES.keys())},
                        "dimensions": {
                            "properties": {
                                "canvas": {"properties": {"width": {"minimum": 64}, "height": {"minimum": 64}}}
                            }
                        },
                        "audio": {
                            "type": "object",
                            "required": ["files", "unique", "signature_sha256"],
                            "properties": {
                                "files": {"type": "array", "minItems": 1},
                                "unique": {"type": "boolean"},
                                "signature_sha256": {"type": "string"},
                            },
                        },
                    },
                    "required": ["audio"],
                },
            },
            {
                "if": {"properties": {"type": {"const": "overlay"}}, "required": ["type"]},
                "then": {
                    "properties": {
                        "kind": {"enum": sorted({v["kind"] for v in OVERLAY_FAMILIES.values()})},
                        "effect_family": {"enum": list(OVERLAY_FAMILIES.keys())},
                        "dimensions": {
                            "properties": {
                                "canvas": {"properties": {"width": {"minimum": 64}, "height": {"minimum": 64}}}
                            }
                        },
                        "audio": {
                            "type": "object",
                            "required": ["files", "unique", "signature_sha256"],
                            "properties": {
                                "files": {"type": "array", "minItems": 1},
                                "unique": {"type": "boolean"},
                                "signature_sha256": {"type": "string"},
                            },
                        },
                    },
                    "required": ["audio"],
                },
            },
            {
                "if": {"properties": {"type": {"const": "art"}}, "required": ["type"]},
                "then": {
                    "properties": {
                        "kind": {"enum": sorted({v["kind"] for v in ART_FAMILIES.values()})},
                        "effect_family": {"enum": list(ART_FAMILIES.keys())},
                        "dimensions": {
                            "properties": {
                                "canvas": {"properties": {"width": {"minimum": 64}, "height": {"minimum": 64}}}
                            }
                        },
                    }
                },
            },
        ],
    }


# ---------------------------------------------------------------- 轻量 JSON Schema 校验器
def _type_ok(value: Any, expected: Any) -> bool:
    types = expected if isinstance(expected, list) else [expected]
    for t in types:
        if t == "object" and isinstance(value, dict):
            return True
        if t == "array" and isinstance(value, list):
            return True
        if t == "string" and isinstance(value, str):
            return True
        if t == "boolean" and isinstance(value, bool):
            return True
        if t == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if t == "null" and value is None:
            return True
    return False


def _resolve_ref(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        return {}
    node: Any = root
    for part in ref[2:].split("/"):
        if isinstance(node, dict):
            node = node.get(part, {})
    return node if isinstance(node, dict) else {}


def _validate(value: Any, schema: dict, root: dict, path: str, errors: list[str]) -> None:
    if "$ref" in schema:
        schema = {**_resolve_ref(schema["$ref"], root), **{k: v for k, v in schema.items() if k != "$ref"}}
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: const 应为 {schema['const']!r}，实际 {value!r}")
        return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: 值 {value!r} 不在枚举 {schema['enum']}")
        return
    if "type" in schema and not _type_ok(value, schema["type"]):
        errors.append(f"{path}: 类型应为 {schema['type']}，实际 {type(value).__name__}")
        return
    if "oneOf" in schema:
        matched = 0
        for sub in schema["oneOf"]:
            tmp: list[str] = []
            _validate(value, sub, root, path, tmp)
            if not tmp:
                matched += 1
        if matched != 1:
            errors.append(f"{path}: 不满足 oneOf 约束")
        return
    if "anyOf" in schema:
        ok = False
        for sub in schema["anyOf"]:
            tmp = []
            _validate(value, sub, root, path, tmp)
            if not tmp:
                ok = True
                break
        if not ok:
            errors.append(f"{path}: 不满足 anyOf 约束")
        return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: 长度至少 {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: 不匹配模式 {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: 小于最小值 {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: 大于最大值 {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: 至少 {schema['minItems']} 项")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: 至多 {schema['maxItems']} 项")
        if schema.get("uniqueItems"):
            seen = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in value]
            if len(set(seen)) != len(seen):
                errors.append(f"{path}: 数组元素需唯一")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                _validate(item, schema["items"], root, f"{path}[{i}]", errors)
    if isinstance(value, dict):
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            errors.append(f"{path}: 至少 {schema['minProperties']} 个属性")
        props = schema.get("properties") or {}
        for req in schema.get("required") or []:
            if req not in value:
                errors.append(f"{path}: 缺少必填字段 {req}")
        addl = schema.get("additionalProperties", True)
        for k, v in value.items():
            if k in props:
                _validate(v, props[k], root, f"{path}.{k}", errors)
            elif addl is False:
                errors.append(f"{path}: 不允许额外字段 {k}")
            elif isinstance(addl, dict):
                _validate(v, addl, root, f"{path}.{k}", errors)
    for sub in schema.get("allOf") or []:
        _validate(value, sub, root, path, errors)
    if "if" in schema:
        tmp = []
        _validate(value, schema["if"], root, path, tmp)
        if not tmp:
            if isinstance(schema.get("then"), dict):
                _validate(value, schema["then"], root, path, errors)


def validate_asset_metadata(meta: dict, schema: dict | None = None) -> list[str]:
    """按 JSON Schema 校验 asset.json；返回错误列表（空表示通过）。"""
    schema = schema or build_asset_schema()
    errors: list[str] = []
    _validate(meta, schema, schema, "$", errors)
    # 额外语义校验（Schema 表达较繁琐的部分）
    if isinstance(meta, dict):
        if meta.get("type") in ("vfx", "overlay"):
            if not 16 <= int(meta.get("frames") or 0) <= 24 and not meta.get("hero"):
                # 仅作提示不参与 schema 校验；硬门槛由质量报告检查
                pass
        dims = meta.get("dimensions") or {}
        canvas = dims.get("canvas") or {}
        if int(canvas.get("width") or 0) < 64 or int(canvas.get("height") or 0) < 64:
            errors.append("$.dimensions.canvas: 宽高必须 ≥64")
        if meta.get("hero") and not ({int(canvas.get("width") or 0), int(canvas.get("height") or 0)} & {96, 128}):
            errors.append("$.dimensions.canvas: hero 资产需为 96 或 128")
    return errors


def write_asset_schema(out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(build_asset_schema(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path
