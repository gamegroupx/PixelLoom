"""10 类美术原子（domain=art）的元数据定义。"""
from __future__ import annotations

def field(kind, default=None, *, required=False, min=None, max=None, enum=None, desc=""):
    out = {"type": kind, "required": required, "desc": desc}
    if default is not None:
        out["default"] = default
    if min is not None:
        out["min"] = min
    if max is not None:
        out["max"] = max
    if enum is not None:
        out["enum"] = list(enum)
    return out


ART_ATOM_TYPES = (
    "stencil",
    "pixel_grid",
    "rect",
    "ellipse",
    "polygon",
    "line",
    "pattern_fill",
    "ornament",
    "text_glyph",
    "symmetry",
)
SYMMETRY_MODES = ["none", "x", "y", "xy"]
PATTERN_NAMES = ["bricks", "cobble", "planks", "grass", "water", "dots", "checker", "noise", "lava", "moss"]

ART_ATOM_SPECS: dict[str, dict] = {
    "stencil": {
        "name": "像素部件",
        "intent": ["部件", "手绘", "图标", "道具"],
        "usage": "引用 Stencil 部件库中的 ASCII 像素网格，按字符映射到调色板角色。",
        "fields": {
            "name": field("str", required=True, desc="Stencil 部件 id"),
            "x": field("int", 0, min=0, max=256, desc="左上角 x"),
            "y": field("int", 0, min=0, max=256, desc="左上角 y"),
            "mirror": field("enum", "none", enum=SYMMETRY_MODES, desc="镜像方向"),
            "role": field("role?", None, desc="可选：统一覆盖为非透明角色"),
        },
    },
    "pixel_grid": {
        "name": "内联像素格",
        "intent": ["像素格", "字符画", "自定义", "细节"],
        "usage": "在图层内直接写 ASCII 像素网格（rows + chars），用于一次性细节或覆盖。",
        "fields": {
            "rows": field("json", None, required=True, desc="像素行字符串数组"),
            "chars": field("json", None, desc="字符到角色映射"),
            "x": field("int", 0, min=0, max=256),
            "y": field("int", 0, min=0, max=256),
            "mirror": field("enum", "none", enum=SYMMETRY_MODES),
        },
    },
    "rect": {
        "name": "矩形",
        "intent": ["面板", "框", "按钮", "条"],
        "usage": "填充矩形或带描边矩形，用于 UI 面板/条/按钮底。",
        "fields": {
            "x": field("int", 0, min=0, max=256),
            "y": field("int", 0, min=0, max=256),
            "w": field("int", 16, min=1, max=256),
            "h": field("int", 16, min=1, max=256),
            "role": field("role", "mid"),
            "stroke": field("int", 0, min=0, max=32, desc="描边像素；0=实心"),
            "stroke_role": field("role?", None),
            "fill": field("bool", True),
            "shade": field("bool", False),
        },
    },
    "ellipse": {
        "name": "椭圆",
        "intent": ["圆", "光点", "宝石", "圆形"],
        "usage": "椭圆/圆填充或环形描边。",
        "fields": {
            "cx": field("num", 8, min=0, max=256),
            "cy": field("num", 8, min=0, max=256),
            "rx": field("num", 6, min=0, max=256),
            "ry": field("num", 6, min=0, max=256),
            "role": field("role", "mid"),
            "stroke": field("int", 0, min=0, max=32),
            "stroke_role": field("role?", None),
            "fill": field("bool", True),
            "shade": field("bool", False),
        },
    },
    "polygon": {
        "name": "多边形",
        "intent": ["箭头", "菱形", "水晶", "斜切"],
        "usage": "由点集描述的多边形（像素中心检测），适合菱形水晶/斜切面板。",
        "fields": {
            "points": field("json", None, required=True, desc="[[x,y], ...] 顶点数组"),
            "role": field("role", "mid"),
            "stroke": field("int", 0, min=0, max=32),
            "stroke_role": field("role?", None),
            "fill": field("bool", True),
            "shade": field("bool", False),
        },
    },
    "line": {
        "name": "线段",
        "intent": ["描边", "分隔线", "高光", "准星"],
        "usage": "Bresenham 像素线段，可加粗。",
        "fields": {
            "x1": field("int", 0, min=0, max=256),
            "y1": field("int", 0, min=0, max=256),
            "x2": field("int", 16, min=0, max=256),
            "y2": field("int", 16, min=0, max=256),
            "width": field("int", 1, min=1, max=16),
            "role": field("role", "mid"),
        },
    },
    "pattern_fill": {
        "name": "图案填充",
        "intent": ["地砖", "纹理", "砖墙", "草地", "水面"],
        "usage": "可平铺周期图案填充区域（tileable=true）；autotile=true 时按 16 帧 mask 渲染 16-tile 自动地砖。",
        "fields": {
            "x": field("int", 0, min=0, max=256),
            "y": field("int", 0, min=0, max=256),
            "w": field("int", 0, min=0, max=256, desc="0=画布宽"),
            "h": field("int", 0, min=0, max=256, desc="0=画布高"),
            "pattern": field("enum", "bricks", enum=PATTERN_NAMES),
            "role_light": field("role", "hot"),
            "role_mid": field("role", "mid"),
            "role_dark": field("role", "dark"),
            "seed": field("int", 0, min=0, max=2147483647),
            "scale": field("int", 2, min=1, max=16),
            "tileable": field("bool", True),
            "autotile": field("bool", False),
        },
    },
    "ornament": {
        "name": "装饰件",
        "intent": ["角花", "装饰", "铆钉", "边框角"],
        "usage": "引用 Stencil 作为装饰部件；corners=true 时按四角镜像摆放。",
        "fields": {
            "ref": field("str", required=True, desc="Stencil 部件 id"),
            "x": field("int", 0, min=0, max=256),
            "y": field("int", 0, min=0, max=256),
            "w": field("int", 0, min=0, max=256, desc="corners=true 时的区域宽"),
            "h": field("int", 0, min=0, max=256, desc="corners=true 时的区域高"),
            "corners": field("bool", False, desc="四角摆放"),
            "role": field("role?", None, desc="可选：覆盖角色"),
        },
    },
    "text_glyph": {
        "name": "像素文字",
        "intent": ["数字", "键位", "标签", "提示"],
        "usage": "内置 3x5 像素字体的数字/大写字母，可缩放（原生像素块，非平滑缩放）。",
        "fields": {
            "text": field("str", "A", required=True, desc="文字（A-Z 0-9 及常见符号）"),
            "x": field("int", 0, min=0, max=256),
            "y": field("int", 0, min=0, max=256),
            "role": field("role", "hot"),
            "scale": field("int", 1, min=1, max=8),
            "spacing": field("int", 1, min=0, max=8),
        },
    },
    "symmetry": {
        "name": "对称（图层属性）",
        "intent": ["对称", "镜像", "左右对称"],
        "usage": "非独立渲染原子：对图层内容做镜像；等价于图层声明 mirror: x|y|xy。",
        "fields": {
            "mirror": field("enum", "x", enum=SYMMETRY_MODES),
        },
    },
}


def art_atom_specs() -> dict[str, dict]:
    return ART_ATOM_SPECS
