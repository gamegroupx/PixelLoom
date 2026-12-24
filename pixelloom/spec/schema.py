"""由类型定义导出 JSON Schema（draft 2020-12），供编辑器补全与外部工具消费。

运行时校验仍走手写校验器（validate.py），JSON Schema 与它共用 model.py 的字段表。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import model
from .model import ATOM_SPECS


def _field_schema(fmeta: dict) -> dict:
    ftype = fmeta["type"]
    if ftype == "int":
        s: dict = {"type": "integer"}
    elif ftype == "num":
        s = {"type": "number"}
    elif ftype == "bool":
        s = {"type": "boolean"}
    elif ftype == "str":
        s = {"type": "string"}
    elif ftype == "str?":
        s = {"oneOf": [{"type": "string"}, {"type": "null"}]}
    elif ftype in ("role", "role?"):
        s = {"type": "string", "enum": list(model.ROLE_NAMES)}
        if ftype == "role?":
            s = {"oneOf": [s, {"type": "null"}]}
    elif ftype == "enum":
        s = {"type": "string", "enum": list(fmeta["enum"])}
    elif ftype == "ease?":
        s = {"oneOf": [{"type": "string", "enum": list(model.EASES)}, {"type": "null"}]}
    elif ftype in ("range", "int_range"):
        num = {"type": "integer" if ftype == "int_range" else "number"}
        if "min" in fmeta or "max" in fmeta:
            num = dict(num)
            if "min" in fmeta:
                num["minimum"] = fmeta["min"]
            if "max" in fmeta:
                num["maximum"] = fmeta["max"]
        s = {"oneOf": [num, {"type": "array", "items": num, "minItems": 2, "maxItems": 2}]}
    elif ftype == "vec2":
        s = {"$ref": "#/$defs/vec2"}
    else:
        s = {}
    if fmeta.get("desc"):
        s = {**s, "description": fmeta["desc"]}
    if "default" in fmeta:
        s = {**s, "default": fmeta["default"]}
    return s


def build_atom_schema() -> dict:
    defs = {
        "vec2": {
            "type": "object",
            "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        }
    }
    variants = []
    for atype, meta in ATOM_SPECS.items():
        props = {
            "type": {"const": atype},
        }
        required = ["type"]
        for fname, fmeta in meta["fields"].items():
            props[fname] = _field_schema(fmeta)
            if fmeta.get("required"):
                required.append(fname)
        variants.append(
            {
                "title": meta["name"],
                "description": meta["usage"],
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            }
        )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://pixelloom.local/schemas/atom.schema.json",
        "title": "PixelLoom AtomSpec",
        "oneOf": variants,
        "$defs": defs,
    }


def build_palette_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://pixelloom.local/schemas/palette.schema.json",
        "title": "PixelLoom PaletteUnit",
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern},
            "name": {"type": "string"},
            "version": {"type": "integer", "minimum": 1},
            "intent": {"type": "array", "items": {"type": "string"}},
            "tags": {"type": "array", "items": {"type": "string"}},
            "roles": {
                "type": "object",
                "additionalProperties": {"type": "string", "pattern": model.COLOR_RE.pattern},
                "required": list(model.REQUIRED_ROLES),
            },
            "ramp": {
                "type": "array",
                "minItems": 2,
                "items": {"type": "string", "pattern": model.COLOR_RE.pattern},
            },
            "ramp_roles": {"type": "array", "minItems": 2, "items": {"type": "string", "enum": list(model.ROLE_NAMES)}},
            "blend_hints": {
                "type": "object",
                "additionalProperties": {"type": "string", "enum": list(model.BLEND_MODES)},
            },
            "usage": {"type": "string"},
            "element": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern},
            "accent": {"type": "string", "pattern": model.COLOR_RE.pattern},
        },
        "required": ["id", "name", "version", "intent", "tags", "roles", "ramp", "ramp_roles", "usage"],
        "additionalProperties": False,
    }


def build_effect_schema() -> dict:
    num_or_range = lambda **kw: {"oneOf": [{"type": "number", **kw}, {"type": "array", "items": {"type": "number", **kw}, "minItems": 2, "maxItems": 2}]}
    defs = {
        "vec2": {
            "type": "object",
            "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
        "atom": {"oneOf": build_atom_schema()["oneOf"], "$defs": build_atom_schema()["$defs"]},
        "event": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "frame": {"type": "integer", "minimum": 0, "maximum": model.HARD_LIMITS["frames_max"]},
                "meta": {"type": "object"},
            },
            "required": ["name", "frame"],
            "additionalProperties": False,
        },
        "layer": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "minLength": 1},
                "at": {
                    "oneOf": [
                        {"type": "integer", "minimum": 0},
                        {"type": "string"},
                        {
                            "type": "object",
                            "properties": {"cue": {"type": "string"}, "offset": {"type": "integer"}},
                            "required": ["cue"],
                            "additionalProperties": False,
                        },
                    ]
                },
                "origin": {"oneOf": [{"type": "string"}, {"$ref": "#/$defs/vec2"}]},
                "duration": {"type": "integer", "minimum": 1, "maximum": model.HARD_LIMITS["frames_max"]},
                "blend": {"type": "string", "enum": list(model.BLEND_MODES)},
                "opacity": {
                    "oneOf": [
                        {"type": "number", "minimum": 0, "maximum": 1},
                        {
                            "type": "array",
                            "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                        },
                    ]
                },
                "angle_deg": {"type": "number", "minimum": -360, "maximum": 360},
                "role_map": {
                    "type": "object",
                    "propertyNames": {"enum": list(model.ROLE_NAMES)},
                    "additionalProperties": {"type": "string", "enum": list(model.ROLE_NAMES)},
                },
                "palette": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern},
                "clip": {"type": "string", "enum": ["none", "canvas"]},
                "motion": {"$ref": "#/$defs/vec2"},
                "part": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern, "maxLength": 24},
                "atom": {"$ref": "#/$defs/atom"},
            },
            "required": ["id", "atom"],
            "additionalProperties": False,
        },
        "export_part": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern, "maxLength": 24},
                "layers": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                "frames": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0, "maximum": model.HARD_LIMITS["frames_max"]}},
            },
            "required": ["name", "layers"],
            "additionalProperties": False,
        },
        "trigger": {
            "type": "object",
            "properties": {
                "on": {"type": "string"},
                "emit": {"type": "string"},
                "at_layer": {"type": "string"},
                "offset": {"type": "integer"},
                "when": {"type": "object", "properties": {"frame": {"type": "string"}}, "additionalProperties": False},
            },
            "required": ["on", "emit"],
            "additionalProperties": False,
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://pixelloom.local/schemas/effect.schema.json",
        "title": "PixelLoom EffectSpec",
        "type": "object",
        "properties": {
            "spec_version": {"type": "integer", "const": 1},
            "name": {"type": "string", "pattern": model.NAME_RE.pattern},
            "title": {"type": "string"},
            "kind": {"type": "string", "enum": list(model.KINDS)},
            "description": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "canvas": {
                "type": "object",
                "properties": {
                    "width": {"type": "integer", "minimum": 8, "maximum": 256},
                    "height": {"type": "integer", "minimum": 8, "maximum": 256},
                    "scale": {"type": "integer", "minimum": 1, "maximum": 8},
                },
                "additionalProperties": False,
            },
            "timing": {
                "type": "object",
                "properties": {
                    "fps": {"type": "number", "minimum": 6, "maximum": 60},
                    "frames": {"type": "integer", "minimum": 1, "maximum": model.HARD_LIMITS["frames_max"]},
                    "loop": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            "pivot": {"$ref": "#/$defs/vec2"},
            "anchors": {"type": "object", "additionalProperties": {"$ref": "#/$defs/vec2"}},
            "palette": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern},
            "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
            "pattern": {"type": "string", "enum": list(model.PATTERN_IDS)},
            "element": {"type": "string", "pattern": model.PALETTE_ID_RE.pattern},
            "license": {"type": "string", "enum": list(model.LICENSES)},
            "traits": {"type": "array", "maxItems": 16, "items": {"type": "string"}},
            "engine_hints": {"type": "object"},
            "act": {
                "type": "object",
                "description": "动作时序（起手/命中/收招）：可由 events/engine_hints/anchors 派生，也可显式覆盖 windup_frames/recovery_frames/on_body/targets/hits",
                "properties": {
                    "windup_frames": {"type": "integer", "minimum": 0, "maximum": model.HARD_LIMITS["frames_max"]},
                    "recovery_frames": {"type": "integer", "minimum": 0, "maximum": model.HARD_LIMITS["frames_max"]},
                    "on_body": {"type": "boolean"},
                    "targets": {"type": "array", "items": {"$ref": "#/$defs/vec2"}},
                    "hits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "frame": {"type": "integer", "minimum": 0},
                                "t_ms": {"type": "number", "minimum": 0},
                                "freeze_ms": {"type": "integer", "minimum": 0},
                                "shake_ms": {"type": "integer", "minimum": 0},
                                "shake_px": {"type": "integer", "minimum": 0},
                                "push_px": {"type": "integer", "minimum": 0},
                                "target": {"type": "boolean"},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "additionalProperties": True,
            },
            "events": {"type": "array", "maxItems": model.HARD_LIMITS["events_max"], "items": {"$ref": "#/$defs/event"}},
            "layers": {
                "type": "array",
                "minItems": 1,
                "maxItems": model.HARD_LIMITS["layers_max"],
                "items": {"$ref": "#/$defs/layer"},
            },
            "triggers": {"type": "array", "items": {"$ref": "#/$defs/trigger"}},
            "export": {
                "type": "object",
                "properties": {
                    "formats": {"type": "array", "items": {"type": "string", "enum": list(model.EXPORT_FORMATS)}},
                    "scale": {"type": "integer", "minimum": 1, "maximum": 8},
                    "trim": {"type": "boolean"},
                    "metadata": {"type": "string", "const": "pixelloom"},
                    "padding": {"type": "integer", "minimum": 0, "maximum": 16},
                    "outline": {"type": "string", "enum": ["none", "outer"]},
                    "columns": {"type": "integer", "minimum": 1, "maximum": 64},
                    "parts": {"type": "array", "maxItems": 16, "items": {"$ref": "#/$defs/export_part"}},
                },
                "additionalProperties": False,
            },
        },
        "required": ["layers"],
        "additionalProperties": False,
        "$defs": defs,
    }


def build_schemas() -> dict[str, dict]:
    return {
        "palette.schema.json": build_palette_schema(),
        "atom.schema.json": build_atom_schema(),
        "effect.schema.json": build_effect_schema(),
    }


def write_schemas(out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, schema in build_schemas().items():
        path = out / name
        path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written
