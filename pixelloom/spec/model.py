"""素材语法的类型定义、默认值与枚举白名单（单一事实来源）。

这里只放数据与纯函数；校验在 validate.py，JSON Schema 导出在 schema.py。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any

SPEC_VERSION = 1

ROLE_NAMES = ("core", "hot", "mid", "edge", "dark", "glow", "smoke", "spark", "outline")
REQUIRED_ROLES = ("core", "hot", "mid", "edge", "dark")
BLEND_MODES = ("normal", "add")
EASES = (
    "linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_out_cubic",
    "ease_out_expo",
    "ease_in_out_sine",
    "elastic_out",
    "bounce_out",
    "hold",
)
PULSES = ("steady", "ease_out_quad", "ease_in_out_sine", "pulse")
KINDS = (
    "explosion", "hit", "laser", "lightning", "trail", "glow", "ambient", "projectile", "ui",
    "art.icon", "art.prop", "art.tileset", "art.ui_panel", "art.ui_button", "art.ui_bar", "art.ui_cursor",
)
KIND_LABELS = {
    "explosion": "爆炸",
    "hit": "命中",
    "laser": "激光",
    "lightning": "雷电",
    "trail": "拖尾",
    "glow": "光晕",
    "ambient": "环境",
    "projectile": "弹道",
    "ui": "界面",
    "art.icon": "图标",
    "art.prop": "道具",
    "art.tileset": "地砖",
    "art.ui_panel": "UI 面板",
    "art.ui_button": "UI 按钮",
    "art.ui_bar": "UI 条",
    "art.ui_cursor": "UI 光标",
}
DOMAINS = ("vfx", "art")
ART_KINDS = ("art.icon", "art.prop", "art.tileset", "art.ui_panel", "art.ui_button", "art.ui_bar", "art.ui_cursor")
ART_QUALITIES = ("final", "placeholder")
# 资产模式（产品方案附录 C 的 P0 五项）：模式细节与验收口径见 pixelloom/patterns/catalog.py
PATTERNS = {
    "hit_react": {"code": "C-01", "name": "受击反馈"},
    "projectile": {"code": "C-06", "name": "基础弹道拖尾"},
    "combo": {"code": "C-09", "name": "基础连击计数"},
    "element_variant": {"code": "C-22", "name": "元素主题变体"},
    "local_swap": {"code": "C-26", "name": "用户素材换皮"},
}
PATTERN_IDS = tuple(PATTERNS)
LICENSES = ("system", "user_owned")
EXPORT_FORMATS = ("png_sequence", "spritesheet", "godot")
STANDARD_EVENTS = ("windup", "release", "impact", "sustain", "fade_start", "end")
PALETTE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

HARD_LIMITS = {
    "canvas_min": 8,
    "canvas_max": 256,
    "frames_min": 1,
    "frames_max": 128,
    "layers_max": 32,
    "layer_particles_max": 4096,
    "total_particles_max": 20000,
    "fps_min": 6,
    "fps_max": 60,
    "scale_min": 1,
    "scale_max": 8,
    "events_max": 32,
    "triggers_max": 16,
    "layers_min": 1,
}


def field(
    kind: str,
    default: Any = None,
    *,
    required: bool = False,
    min: float | None = None,
    max: float | None = None,
    enum: list[str] | None = None,
    desc: str = "",
) -> dict:
    out: dict[str, Any] = {"type": kind, "required": required, "desc": desc}
    if default is not None:
        out["default"] = default
    if min is not None:
        out["min"] = min
    if max is not None:
        out["max"] = max
    if enum is not None:
        out["enum"] = list(enum)
    return out


# ---------------------------------------------------------------- 10 类原子
ATOM_SPECS: dict[str, dict] = {
    "particle_burst": {
        "name": "粒子爆散",
        "intent": ["爆炸", "碎屑", "火星", "能量点", "散开"],
        "usage": "从锚点向锥角内爆散粒子；shape=streak 更像高速火星，dot/square 像碎屑。",
        "fields": {
            "count": field("int", 20, min=1, max=4096, desc="粒子数"),
            "speed": field("range", [30, 90], min=0, max=600, desc="初速度（像素/秒）"),
            "angle": field("num", 0, min=-360, max=360, desc="基准方向（度，0 向右，顺时针为正）"),
            "spread": field("num", 90, min=0, max=360, desc="锥角（度）"),
            "gravity": field("num", 0, min=-600, max=600, desc="重力加速度（像素/秒²）"),
            "drag": field("num", 1, min=0, max=20, desc="阻力系数"),
            "life": field("int_range", [8, 16], min=1, max=128, desc="寿命（帧，单值或 [min,max]）"),
            "size": field("int_range", [2, 1], min=1, max=8, desc="起始/结束尺寸（像素）"),
            "shape": field("enum", "dot", enum=["dot", "square", "streak"], desc="粒子形状"),
            "role": field("role", "hot", desc="主体角色"),
            "spark_role": field("role?", None, desc="可选：高能头部使用的角色"),
            "jitter": field("num", 0, min=0, max=16, desc="位置抖动（像素）"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    "spark": {
        "name": "火花/射线",
        "intent": ["火星", "飞溅", "命中", "电火花", "线状"],
        "usage": "短促的线状火星，沿速度方向向后拖出短尾；适合命中与爆炸边缘。",
        "fields": {
            "count": field("int", 8, min=1, max=1024, desc="火花数"),
            "speed": field("range", [60, 160], min=0, max=600, desc="初速度（像素/秒）"),
            "angle": field("num", 0, min=-360, max=360, desc="基准方向（度）"),
            "spread": field("num", 90, min=0, max=360, desc="锥角（度）"),
            "length": field("range", [4, 2], min=1, max=32, desc="拖线长度（像素，起止）"),
            "life": field("int_range", [4, 8], min=1, max=64, desc="寿命（帧）"),
            "gravity": field("num", 0, min=-600, max=600, desc="重力加速度"),
            "drag": field("num", 1, min=0, max=20, desc="阻力系数"),
            "role": field("role", "spark", desc="主体角色"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    "glow": {
        "name": "光晕",
        "intent": ["辉光", "蓄力", "余辉", "柔光", "照明"],
        "usage": "径向柔光，适合蓄力、枪口焰与命中余辉；blend=add 效果最好。",
        "fields": {
            "radius": field("num", 12, min=1, max=256, desc="光晕半径（像素）"),
            "falloff": field("enum", "quad", enum=["linear", "quad", "invquad"], desc="衰减函数"),
            "intensity": field("num", 0.8, min=0, max=1, desc="强度"),
            "pulse": field("enum", "steady", enum=list(PULSES), desc="强度曲线"),
            "role": field("role", "hot", desc="主体角色"),
        },
    },
    "flash": {
        "name": "闪光",
        "intent": ["爆闪", "命中", "白闪", "瞬亮"],
        "usage": "命中瞬间的整块亮闪；fullscreen 用于全屏闪白，star 为星形闪。",
        "fields": {
            "shape": field("enum", "circle", enum=["circle", "star", "rect", "fullscreen"], desc="闪光形状"),
            "radius": field("num", 12, min=1, max=256, desc="半径/半宽（像素）"),
            "duration": field("int?", None, min=1, max=128, desc="可选：持续帧数，缺省取图层时长"),
            "intensity": field("num", 1, min=0, max=1, desc="强度"),
            "role": field("role", "core", desc="主体角色"),
            "ease": field("ease", "ease_out_quad", desc="衰减曲线"),
        },
    },
    "shockwave": {
        "name": "冲击波",
        "intent": ["冲击波", "扩散环", "波纹", "气浪", "地面"],
        "usage": "从锚点扩散的椭圆环；aspect 控制压扁程度（地面波纹取 0.4–0.7）。",
        "fields": {
            "radius": field("range", [3, 20], min=0, max=256, desc="起止半径（像素）"),
            "thickness": field("range", [3, 1], min=0.5, max=32, desc="起止环宽（像素）"),
            "aspect": field("num", 1, min=0.1, max=4, desc="椭圆短轴比（<1 压扁）"),
            "rotation": field("num", 0, min=-360, max=360, desc="椭圆旋转（度）"),
            "arc": field("num", 360, min=1, max=360, desc="角度范围（度）"),
            "ease": field("ease", "ease_out_quad", desc="扩散缓动曲线"),
            "role": field("role", "edge", desc="主体角色"),
        },
    },
    "impact_star": {
        "name": "命中星芒",
        "intent": ["命中", "斩击", "打击感", "星芒", "放射"],
        "usage": "打击中心向外放射的尖刺星芒；rays 定尖刺数，taper 控制尖刺粗细。",
        "fields": {
            "rays": field("int", 8, min=2, max=24, desc="尖刺数"),
            "inner_radius": field("num", 2, min=0, max=256, desc="起始半径（像素）"),
            "outer_radius": field("num", 14, min=1, max=256, desc="最大半径（像素）"),
            "rotation": field("num", 0, min=-360, max=360, desc="旋转（度）"),
            "taper": field("num", 0.6, min=0, max=1, desc="尖刺收窄程度"),
            "role": field("role", "core", desc="主体角色"),
            "ease": field("ease", "ease_out_expo", desc="扩张缓动曲线"),
        },
    },
    "lightning": {
        "name": "雷电弧",
        "intent": ["雷电", "闪电", "电弧", "劈击", "电击"],
        "usage": "from/to（相对锚点）之间生成中点位移折线主干与分支，输出 core/glow 双角色。",
        "fields": {
            "from": field("vec2", {"x": -10, "y": 0}, desc="起点（相对锚点）"),
            "to": field("vec2", {"x": 10, "y": 0}, desc="终点（相对锚点）"),
            "displacement": field("num", 10, min=0, max=128, desc="折线扰动幅度（像素）"),
            "branches": field("int", 3, min=0, max=16, desc="分支数"),
            "branch_length": field("num", 14, min=0, max=128, desc="分支长度（像素）"),
            "width": field("num", 2, min=1, max=16, desc="主干宽度（像素）"),
            "flicker": field("int", 3, min=1, max=16, desc="每隔几帧重新生成形态"),
            "core_role": field("role", "core", desc="亮芯角色"),
            "glow_role": field("role", "glow", desc="外发光角色"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    "beam": {
        "name": "激光束",
        "intent": ["激光", "光束", "射线", "炮击", "扫掠"],
        "usage": "从 origin 沿 angle 射出的持续/瞬态射线，支持宽度变化、扫掠与脉冲，输出 core/glow 双角色。",
        "fields": {
            "origin": field("vec2", {"x": 0, "y": 0}, desc="发射点（相对锚点）"),
            "angle": field("num", 0, min=-360, max=360, desc="发射方向（度）"),
            "length": field("num", 96, min=1, max=512, desc="长度（像素）"),
            "width": field("range", [6, 2], min=1, max=32, desc="起止宽度（像素）"),
            "taper": field("num", 0.6, min=0, max=1, desc="沿长度衰减程度"),
            "sweep": field("num", 0, min=-180, max=180, desc="整个时长内扫掠角度（度）"),
            "pulse": field("enum", "steady", enum=list(PULSES), desc="强度曲线"),
            "flicker": field("int", 0, min=0, max=16, desc="每隔几帧做强度抖动（0 关闭）"),
            "core_role": field("role", "core", desc="亮芯角色"),
            "glow_role": field("role", "glow", desc="外发光角色"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    "trail": {
        "name": "拖尾",
        "intent": ["拖尾", "残影", "尾迹", "弹道", "轨迹"],
        "usage": "沿运动方向留下渐细残影；follow 指定跟随的图层 id（其 motion 决定轨迹）。",
        "fields": {
            "length_frames": field("int", 8, min=1, max=64, desc="拖尾长度（帧）"),
            "width": field("range", [4, 1], min=1, max=32, desc="起止宽度（像素）"),
            "taper": field("num", 0.6, min=0, max=1, desc="尾部衰减程度"),
            "follow": field("str?", None, desc="可选：跟随图层 id"),
            "jitter": field("num", 1, min=0, max=16, desc="横向抖动（像素）"),
            "speed": field("num", 6, min=0, max=64, desc="自身行进速度（像素/帧）"),
            "role": field("role", "hot", desc="主体角色"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    "debris": {
        "name": "碎片/烟尘",
        "intent": ["碎片", "烟尘", "尘土", "残骸", "碎石"],
        "usage": "像素块/烟团；烟尘用 role=smoke、负重力、慢速。spin 让方块来回翻转。",
        "fields": {
            "count": field("int", 8, min=1, max=512, desc="数量"),
            "shape": field("enum", "px2", enum=["px1", "px2", "px3", "rect"], desc="像素块尺寸"),
            "speed": field("range", [30, 90], min=0, max=600, desc="初速度（像素/秒）"),
            "angle": field("num", 0, min=-360, max=360, desc="基准方向（度）"),
            "spread": field("num", 90, min=0, max=360, desc="锥角（度）"),
            "gravity": field("num", 120, min=-600, max=600, desc="重力（负值上飘，烟尘常用）"),
            "drag": field("num", 1, min=0, max=20, desc="阻力系数"),
            "life": field("int_range", [8, 16], min=1, max=128, desc="寿命（帧）"),
            "spin": field("bool", False, desc="是否翻转"),
            "role": field("role", "dark", desc="主体角色"),
            "ease": field("ease?", None, desc="进度缓动曲线"),
        },
    },
    # ---- P0 资产模式新增母原子（复用同一能量→色板量化管线）
    "hit_arc": {
        "name": "受击弧光",
        "intent": ["受击", "弧光", "斩击", "方向", "冲击"],
        "usage": "以锚点为中心的月牙弧光，rotation 定方向、arc 定张角；适合受击方向提示与斩击残光（C-01）。",
        "fields": {
            "radius": field("range", [10, 22], min=0, max=256, desc="起止半径（像素）"),
            "thickness": field("range", [4, 1], min=0.5, max=32, desc="起止弧宽（像素）"),
            "arc": field("num", 120, min=10, max=360, desc="弧光张角（度）"),
            "rotation": field("num", 0, min=-360, max=360, desc="弧光中心方向（度，0=右）"),
            "taper": field("num", 0.7, min=0, max=1, desc="两端收窄程度"),
            "role": field("role", "core", desc="主体角色"),
            "ease": field("ease", "ease_out_quad", desc="扩散缓动曲线"),
        },
    },
    "hit_star": {
        "name": "眩晕星",
        "intent": ["眩晕", "受击", "星星", "破防", "环绕"],
        "usage": "绕锚点椭圆轨道旋转的小星星；轻击 2 颗、重击/破防 3–4 颗（C-01）。",
        "fields": {
            "count": field("int", 3, min=1, max=8, desc="星星数量"),
            "radius": field("range", [7, 11], min=1, max=128, desc="轨道半径（像素，起止）"),
            "size": field("int", 2, min=1, max=6, desc="星星像素尺寸"),
            "spin": field("num", 18, min=-90, max=90, desc="每帧旋转角度（度）"),
            "squash": field("num", 0.55, min=0.1, max=1.5, desc="轨道压扁比"),
            "phase": field("num", 0, min=-360, max=360, desc="初始相位（度）"),
            "role": field("role", "spark", desc="主体角色"),
        },
    },
    "muzzle_flash": {
        "name": "发射口闪光",
        "intent": ["枪口", "发射", "炮口", "起点", "闪光"],
        "usage": "沿 angle 方向喷出的锥形枪口/炮口焰，持续 2–3 帧（C-06 cast 阶段）。",
        "fields": {
            "length": field("num", 12, min=1, max=64, desc="喷焰长度（像素）"),
            "spread": field("num", 55, min=5, max=180, desc="喷焰张角（度）"),
            "width": field("range", [5, 1], min=0.5, max=24, desc="根部宽度（像素，起止）"),
            "role": field("role", "core", desc="亮芯角色"),
            "glow_role": field("role?", None, desc="可选：外焰/辉光角色"),
        },
    },
    "bullet_core": {
        "name": "弹体像素",
        "intent": ["弹体", "法球", "箭矢", "子弹", "发射物", "弹道"],
        "usage": "朝向 angle（默认向右）的程序化像素弹体，按 speed 像素/帧前进；锚点即弹体中心（C-06）。",
        "fields": {
            "shape": field("enum", "orb", enum=["orb", "arrow", "dart", "bullet", "shuriken"], desc="弹体造型"),
            "size": field("num", 5, min=2, max=24, desc="弹体尺寸（像素）"),
            "speed": field("num", 3, min=0, max=64, desc="每帧前进像素（沿 angle）"),
            "core_role": field("role", "core", desc="高光芯角色"),
            "edge_role": field("role", "mid", desc="主体边缘角色"),
            "glow_role": field("role?", "glow", desc="可选：外发光角色"),
        },
    },
    "trail_ribbon": {
        "name": "拖尾带",
        "intent": ["拖尾", "弹道", "尾迹", "飘带", "残影"],
        "usage": "跟随弹体（follow 图层 id）的渐细拖尾带，wobble 产生像素摆动；与弹体分层导出（C-06）。",
        "fields": {
            "length_frames": field("int", 7, min=1, max=32, desc="拖尾回看帧数"),
            "width": field("range", [5, 1], min=1, max=24, desc="头部/尾部宽度（像素）"),
            "taper": field("num", 0.7, min=0, max=1, desc="尾部衰减"),
            "speed": field("num", 3, min=0, max=64, desc="无 follow 时自身每帧速度（像素）"),
            "follow": field("str?", None, desc="可选：跟随的弹体图层 id"),
            "wobble": field("num", 1.2, min=0, max=8, desc="拖尾边缘摆动幅度（像素）"),
            "role": field("role", "hot", desc="主体角色"),
            "glow_role": field("role?", None, desc="可选：外辉光角色"),
        },
    },
    "combo_number": {
        "name": "连击数字",
        "intent": ["连击", "计数", "数字", "HUD", "界面", "弹出"],
        "usage": "内置 3×5 像素字体的可商用程序化数字，带弹出缩放与硬阴影；与底板/脉冲环分层导出（C-09）。",
        "fields": {
            "value": field("int", 1, min=1, max=9999, desc="显示的数字（1–9999）"),
            "pixel_size": field("int", 2, min=1, max=8, desc="每个字模像素的屏幕尺寸"),
            "scale_from": field("num", 1.6, min=0.5, max=4, desc="弹出起始缩放"),
            "scale_to": field("num", 1.0, min=0.5, max=4, desc="稳定缩放"),
            "pop_frames": field("int", 3, min=1, max=12, desc="弹出缩放持续帧数"),
            "tracking": field("int", 1, min=0, max=4, desc="字距（字模像素）"),
            "jitter": field("num", 0, min=0, max=8, desc="命中瞬间抖动幅度（像素）"),
            "role": field("role", "core", desc="数字主体角色"),
            "shadow_role": field("role?", "outline", desc="可选：硬阴影/描边角色"),
        },
    },
    "local_asset": {
        "name": "用户素材槽（换皮）",
        "intent": ["换皮", "用户素材", "本地素材", "风格锚定", "本地素材库"],
        "usage": "把本地素材库用户素材（asset_id 形如 local:a_xxx）放进特效槽位；只读引用不复制，系统特效仍可叠加（C-26）。",
        "fields": {
            "asset_id": field("str", "", required=True, desc="用户素材 id：local:a_xxx 或 a_xxx"),
            "fit": field("enum", "contain", enum=["contain", "native", "stretch"], desc="适配方式：contain 等比缩入画布 / native 原尺寸 / stretch 拉伸"),
            "tone": field("enum", "none", enum=["none", "silhouette", "tint"], desc="none 保留原画 / silhouette 剪影 / tint 用色板角色染色"),
            "tint_role": field("role", "core", desc="tone=tint/silhouette 时使用的色板角色"),
            "tint_strength": field("num", 0.5, min=0, max=1, desc="染色强度"),
            "anchor": field("enum", "center", enum=["center", "bottom", "top"], desc="垂直锚点"),
        },
    },
}

VFX_ATOM_TYPES = tuple(ATOM_SPECS.keys())
# 注册 10 类美术原子（domain=art）：stencil/pixel_grid/rect/ellipse/polygon/line/pattern_fill/ornament/text_glyph/symmetry
from ..art.atoms import ART_ATOM_SPECS, ART_ATOM_TYPES  # noqa: E402

ATOM_SPECS.update(ART_ATOM_SPECS)
ATOM_TYPES = tuple(ATOM_SPECS.keys())
DOMAIN_ATOM_TYPES = {"vfx": VFX_ATOM_TYPES, "art": tuple(ART_ATOM_TYPES)}
COUNT_FIELDS = ("count",)


def atom_defaults(atom_type: str) -> dict:
    spec = ATOM_SPECS[atom_type]
    out: dict[str, Any] = {"type": atom_type}
    for name, meta in spec["fields"].items():
        default = meta.get("default")
        if default is not None:
            out[name] = copy.deepcopy(default)
    return out


def atom_particle_count(atom: dict) -> int:
    if atom.get("type") in ("particle_burst", "spark", "debris", "hit_star"):
        return int(atom.get("count", 0) or 0)
    return 0


# ---------------------------------------------------------------- 默认值
def layer_defaults() -> dict:
    return {
        "id": "",
        "at": 0,
        "origin": "pivot",
        "blend": "normal",
        "opacity": 1.0,
        "angle_deg": 0,
        "role_map": {},
        "clip": "canvas",
    }


def export_defaults() -> dict:
    return {
        "formats": ["spritesheet", "png_sequence"],
        "trim": False,
        "metadata": "pixelloom",
        "padding": 0,
        "outline": "none",
    }


def spec_defaults() -> dict:
    return {
        "spec_version": SPEC_VERSION,
        "name": "untitled",
        "title": "",
        "kind": "ambient",
        "description": "",
        "tags": [],
        "canvas": {"width": 64, "height": 64, "scale": 1},
        "timing": {"fps": 24, "frames": 24, "loop": False},
        "pivot": {"x": 32, "y": 32},
        "anchors": {},
        "palette": "fire_ember",
        "seed": 0,
        "events": [],
        "layers": [],
        "triggers": [],
        "export": export_defaults(),
    }


def default_pivot(canvas: dict) -> dict:
    w = int(canvas.get("width", 64))
    h = int(canvas.get("height", 64))
    return {"x": w // 2, "y": h // 2}


# ---------------------------------------------------------------- 规范化
def _num_norm(v: Any) -> Any:
    """整数值不写 .0，其余保留 6 位小数，保证跨平台规范化稳定。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, float):
        if math.isfinite(v) and v == int(v):
            return int(v)
        return round(v, 6)
    if isinstance(v, int):
        return v
    return v


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for k in sorted(value.keys()):
            v = _clean(value[k])
            if v is None:
                continue
            if isinstance(v, (dict, list)) and len(v) == 0 and k not in ("anchors", "role_map", "tags"):
                continue
            out[k] = v
        return out
    if isinstance(value, list):
        return [_clean(v) for v in value if v is not None]
    if isinstance(value, float):
        return _num_norm(value)
    if isinstance(value, (int, str, bool)) or value is None:
        return value
    if isinstance(value, tuple):
        return [_clean(v) for v in value]
    return value


def _coerce_range(value: Any, integer: bool, lo: float | None = None, hi: float | None = None) -> Any:
    def clamp(x: float) -> Any:
        if lo is not None:
            x = max(lo, x)
        if hi is not None:
            x = min(hi, x)
        return int(round(x)) if integer else _num_norm(float(x))

    if isinstance(value, (list, tuple)) and len(value) == 2:
        a = clamp(float(value[0]))
        b = clamp(float(value[1]))
        return [a, b]
    return clamp(float(value))


def _clamp_num(value: Any, meta: dict, integer: bool) -> Any:
    if meta["type"] in ("int_range", "range"):
        integer = meta["type"] == "int_range"
        if isinstance(value, (list, tuple)) and len(value) == 2:
            vals = []
            for v in value:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(int(max(meta.get("min", -1e9), min(meta.get("max", 1e9), round(float(v))))))
                else:
                    vals.append(v)
            return vals
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(max(meta.get("min", -1e9), min(meta.get("max", 1e9), round(float(value)))))
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        lo = meta.get("min", -1e9)
        hi = meta.get("max", 1e9)
        clamped = max(lo, min(hi, float(value)))
        return int(round(clamped)) if integer else _num_norm(float(clamped))
    return value


def normalize_atom(raw: dict, clamp: bool = False) -> dict:
    atom_type = str(raw.get("type", ""))
    meta = ATOM_SPECS.get(atom_type)
    if not meta:
        out = copy.deepcopy(raw)
        return _clean(out)
    out: dict[str, Any] = {"type": atom_type}
    for name, fmeta in meta["fields"].items():
        if name in raw and raw[name] is not None:
            val = copy.deepcopy(raw[name])
            if "enum" in fmeta and val in fmeta["enum"]:
                pass
            elif fmeta["type"] == "enum" and isinstance(val, str) and val not in fmeta["enum"]:
                val = fmeta.get("default")
            elif clamp and fmeta["type"] in ("num", "int", "range", "int_range"):
                val = _clamp_num(val, fmeta, fmeta["type"] in ("int", "int_range"))
            elif fmeta["type"] == "vec2" and isinstance(val, dict):
                val = {"x": _num_norm(val.get("x", 0)), "y": _num_norm(val.get("y", 0))}
            elif fmeta["type"] in ("int", "int_range") and isinstance(val, float) and val == int(val):
                val = int(val)
            elif fmeta["type"] == "range" and isinstance(val, tuple):
                val = list(val)
            out[name] = val
        elif fmeta.get("default") is not None:
            out[name] = copy.deepcopy(fmeta["default"])
    return out


def _normalize_origin(value: Any) -> Any:
    if isinstance(value, dict):
        return {"x": _num_norm(value.get("x", 0)), "y": _num_norm(value.get("y", 0))}
    return value if value is not None else "pivot"


def normalize_layer(raw: dict, clamp: bool = False) -> dict:
    d = layer_defaults()
    out: dict[str, Any] = {
        "id": str(raw.get("id", "")),
        "at": copy.deepcopy(raw.get("at", 0)),
        "origin": _normalize_origin(raw.get("origin", "pivot")),
        "blend": raw.get("blend", "normal"),
        "opacity": copy.deepcopy(raw.get("opacity", 1.0)),
        "angle_deg": _num_norm(float(raw.get("angle_deg", 0) or 0)),
        "clip": raw.get("clip", "canvas"),
        "mirror": raw.get("mirror", "none"),
    }
    if "duration" in raw and raw["duration"] is not None:
        out["duration"] = int(raw["duration"])
    if "palette" in raw and raw["palette"]:
        out["palette"] = str(raw["palette"])
    if raw.get("role_map"):
        out["role_map"] = {str(k): str(v) for k, v in raw["role_map"].items()}
    if raw.get("motion") is not None:
        m = raw["motion"]
        out["motion"] = {"x": _num_norm(m.get("x", 0)), "y": _num_norm(m.get("y", 0))}
    if raw.get("part"):
        out["part"] = str(raw["part"])
    atom_raw = raw.get("atom") or {}
    out["atom"] = normalize_atom(atom_raw, clamp=clamp) if isinstance(atom_raw, dict) else {}
    return _clean(out)


def normalize(raw: dict, clamp: bool = False) -> dict:
    """补默认值、规范数字、排序键；不修改入参。"""
    raw = raw or {}
    canvas_raw = raw.get("canvas") if isinstance(raw.get("canvas"), dict) else {}
    canvas = {
        "width": int(canvas_raw.get("width", 64)),
        "height": int(canvas_raw.get("height", 64)),
        "scale": int(canvas_raw.get("scale", 1)),
    }
    timing_raw = raw.get("timing") if isinstance(raw.get("timing"), dict) else {}
    timing = {
        "fps": _num_norm(float(timing_raw.get("fps", 24))),
        "frames": int(timing_raw.get("frames", 24)),
        "loop": bool(timing_raw.get("loop", False)),
    }
    pivot_raw = raw.get("pivot") if isinstance(raw.get("pivot"), dict) else {}
    if pivot_raw:
        pivot = {"x": _num_norm(pivot_raw.get("x", 0)), "y": _num_norm(pivot_raw.get("y", 0))}
    else:
        pivot = default_pivot(canvas)

    anchors = {}
    if isinstance(raw.get("anchors"), dict):
        for name, v in raw["anchors"].items():
            if isinstance(v, dict):
                anchors[str(name)] = {"x": _num_norm(v.get("x", 0)), "y": _num_norm(v.get("y", 0))}

    export_raw = raw.get("export") if isinstance(raw.get("export"), dict) else {}
    export = export_defaults()
    if "formats" in export_raw and isinstance(export_raw["formats"], list):
        export["formats"] = [str(x) for x in export_raw["formats"]]
    if "scale" in export_raw and export_raw["scale"] is not None:
        export["scale"] = int(export_raw["scale"])
    else:
        export["scale"] = int(canvas["scale"])
    for key in ("trim", "metadata", "padding", "outline"):
        if key in export_raw and export_raw[key] is not None:
            export[key] = export_raw[key]
    if "columns" in export_raw and export_raw["columns"] is not None:
        export["columns"] = int(export_raw["columns"])
    if isinstance(export_raw.get("parts"), list) and export_raw["parts"]:
        parts = []
        for item in export_raw["parts"]:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            entry: dict[str, Any] = {"name": str(item["name"])}
            if isinstance(item.get("layers"), list):
                entry["layers"] = [str(x) for x in item["layers"]]
            if isinstance(item.get("frames"), list):
                entry["frames"] = [int(x) for x in item["frames"]]
            parts.append(entry)
        if parts:
            export["parts"] = parts
    export["metadata"] = "pixelloom"

    events = []
    for ev in raw.get("events") or []:
        if isinstance(ev, dict):
            item = {"name": str(ev.get("name", "")), "frame": int(ev.get("frame", 0))}
            if isinstance(ev.get("meta"), dict) and ev["meta"]:
                item["meta"] = copy.deepcopy(ev["meta"])
            events.append(item)

    layers = []
    for layer in raw.get("layers") or []:
        if isinstance(layer, dict):
            layers.append(normalize_layer(layer, clamp=clamp))

    triggers = []
    for trig in raw.get("triggers") or []:
        if isinstance(trig, dict):
            item = {
                "on": str(trig.get("on", "")),
                "emit": str(trig.get("emit", "")),
            }
            if trig.get("at_layer"):
                item["at_layer"] = str(trig["at_layer"])
            if trig.get("offset") is not None:
                item["offset"] = int(trig.get("offset", 0))
            if isinstance(trig.get("when"), dict):
                item["when"] = copy.deepcopy(trig["when"])
            triggers.append(item)

    out: dict[str, Any] = {
        "spec_version": int(raw.get("spec_version", SPEC_VERSION)),
        "name": str(raw.get("name", "untitled") or "untitled"),
        "title": str(raw.get("title", "") or ""),
        "kind": str(raw.get("kind", "ambient") or "ambient"),
        "description": str(raw.get("description", "") or ""),
        "tags": [str(t) for t in (raw.get("tags") or [])],
        "canvas": canvas,
        "timing": timing,
        "pivot": pivot,
        "anchors": anchors,
        "palette": str(raw.get("palette", "fire_ember") or "fire_ember"),
        "seed": int(raw.get("seed", 0) or 0),
        "events": events,
        "layers": layers,
        "triggers": triggers,
        "export": export,
    }
    for key in ("pattern", "license", "element", "domain", "style_id", "style_hash", "logical_id", "project_id"):
        if raw.get(key):
            out[key] = str(raw[key])
    if isinstance(raw.get("traits"), list) and raw["traits"]:
        out["traits"] = [str(t) for t in raw["traits"]]
    if isinstance(raw.get("post"), dict):
        out["post"] = copy.deepcopy(raw["post"])
    if isinstance(raw.get("art"), dict):
        out["art"] = copy.deepcopy(raw["art"])
    if isinstance(raw.get("style"), dict):
        out["style"] = copy.deepcopy(raw["style"])
    # 全量 engine_hints：无论是否手写，都补齐命中停顿/震屏/闪光上限/播放模式/事件帧
    hints: dict[str, Any] = {
        "hitstop_ms": 0,
        "screen_shake_px": 0,
        "flash_max_per_second": 3,
        "play_mode": "loop" if timing["loop"] else "once",
    }
    if events:
        hints["event_frames"] = {str(e["name"]): int(e["frame"]) for e in events if e.get("name")}
    impact_event = next((e for e in events if e.get("name") == "impact"), None)
    # 约定：impact_frame 始终存在；有 impact 事件时为帧号整数，无 impact 事件时显式为 null
    hints["impact_frame"] = int(impact_event["frame"]) if impact_event is not None else None
    if isinstance(raw.get("engine_hints"), dict) and raw["engine_hints"]:
        for k, v in raw["engine_hints"].items():
            hints[str(k)] = copy.deepcopy(v)
    out["engine_hints"] = hints
    cleaned = _clean(out)
    # _clean 会剔除 null：按约定保留 impact_frame=null（无 impact 事件时）
    cleaned["engine_hints"] = _clean(hints)
    cleaned["engine_hints"]["impact_frame"] = hints.get("impact_frame")
    # _clean 会去掉默认空字符串/空集合，这里补回需要稳定的键
    for key, default in (
        ("title", ""),
        ("description", ""),
        ("tags", []),
        ("anchors", {}),
        ("events", []),
        ("triggers", []),
    ):
        cleaned.setdefault(key, default)
    cleaned["export"] = export
    # 动作时序（act）：由 events/engine_hints/anchors 派生，显式 spec.act 可覆盖部分字段
    from ..act import build_act

    cleaned["act"] = build_act(cleaned, raw.get("act"))
    return cleaned


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def spec_hash(normalized_spec: dict) -> str:
    """规范化 spec 的确定性哈希；export 导出profile 不进 hash（由缓存键单独携带）。"""
    payload = {k: v for k, v in normalized_spec.items() if k != "export"}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def palette_digest(palette: dict) -> str:
    return hashlib.sha256(canonical_json(palette).encode("utf-8")).hexdigest()[:16]
