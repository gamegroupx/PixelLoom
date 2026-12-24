"""资产扩展 v2 的语义分类：游戏类型、特效/美术族、元素、风格、修改器与场景。

数据全部为纯常量 + 纯函数，供 builder / catalog / service / schema 共用。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 游戏类型（12 个，试点需覆盖 ≥10）
GENRES: dict[str, str] = {
    "fantasy": "奇幻",
    "action": "动作",
    "roguelike": "肉鸽",
    "sci_fi": "科幻",
    "cyberpunk": "赛博朋克",
    "horror": "恐怖",
    "puzzle": "解谜",
    "tower_defense": "塔防",
    "mmo": "MMO",
    "platformer": "平台跳跃",
    "shooter": "射击",
    "strategy": "策略",
}
GENRE_IDS = tuple(GENRES)

# ---------------------------------------------------------------- 元素 → 调色板
ELEMENTS: dict[str, dict] = {
    "fire": {"zh": "火", "palette": "fire_ember"},
    "ice": {"zh": "冰", "palette": "frost_azure"},
    "lightning": {"zh": "雷", "palette": "volt_cyan"},
    "wind": {"zh": "风", "palette": "gale_jade"},
    "earth": {"zh": "土钢", "palette": "steel_ash"},
    "poison": {"zh": "毒", "palette": "toxic_lime"},
    "holy": {"zh": "圣", "palette": "holy_gold"},
    "void": {"zh": "虚空", "palette": "void_crimson"},
    "arcane": {"zh": "奥术", "palette": "arcane_violet"},
    "neon": {"zh": "霓虹", "palette": "neon_magenta"},
    "blood": {"zh": "血怒", "palette": "pal_hit_danger_red"},
    "neutral": {"zh": "中性", "palette": "pal_ui_neutral"},
}
ELEMENT_IDS = tuple(ELEMENTS)

# ---------------------------------------------------------------- 风格
STYLES: dict[str, str] = {
    "crisp_classic": "清晰经典像素",
    "bold_arcade": "街机粗描边",
    "dark_gothic": "暗黑哥特",
    "pastel_fable": "柔和童话",
    "neon_cyber": "霓虹赛博",
    "minimal_flat": "极简平涂",
}
STYLE_IDS = tuple(STYLES)

# ---------------------------------------------------------------- 特效/美术族（27 族，试点需覆盖 ≥20）
# domain: vfx|art; kind: 默认资产 kind; blend_mode: 推荐混合模式
VFX_FAMILIES: dict[str, dict] = {
    "explosion": {"zh": "爆炸", "kind": "explosion", "blend": "normal", "slots": ["primary", "impact", "core"], "complements": ["smoke", "spark", "shockwave", "fire"]},
    "smoke": {"zh": "烟雾", "kind": "ambient", "blend": "normal", "slots": ["smoke", "secondary", "background"], "complements": ["explosion", "fire", "shockwave", "spark"]},
    "spark": {"zh": "火花", "kind": "hit", "blend": "add", "slots": ["spark", "accent", "impact"], "complements": ["explosion", "impact", "lightning", "fire"]},
    "shockwave": {"zh": "冲击波", "kind": "explosion", "blend": "add", "slots": ["shockwave", "ring", "impact"], "complements": ["explosion", "smoke", "spark", "impact"]},
    "fire": {"zh": "火焰", "kind": "explosion", "blend": "add", "slots": ["primary", "element", "impact"], "complements": ["smoke", "spark", "explosion", "shockwave"]},
    "ice": {"zh": "寒冰", "kind": "explosion", "blend": "normal", "slots": ["primary", "element", "impact"], "complements": ["spark", "shockwave", "ice", "smoke"]},
    "lightning": {"zh": "雷电", "kind": "lightning", "blend": "add", "slots": ["primary", "element", "chain"], "complements": ["spark", "explosion", "impact", "shockwave"]},
    "poison": {"zh": "毒素", "kind": "ambient", "blend": "normal", "slots": ["primary", "cloud", "element"], "complements": ["smoke", "spark", "shockwave", "debuff"]},
    "holy": {"zh": "圣光", "kind": "glow", "blend": "add", "slots": ["primary", "aura", "element"], "complements": ["shockwave", "spark", "heal", "shield"]},
    "void": {"zh": "虚空", "kind": "ambient", "blend": "add", "slots": ["primary", "vortex", "element"], "complements": ["smoke", "arcane", "spark", "shockwave"]},
    "wind": {"zh": "疾风", "kind": "ambient", "blend": "normal", "slots": ["primary", "trail", "element"], "complements": ["smoke", "spark", "shockwave", "lightning"]},
    "arcane": {"zh": "奥术", "kind": "glow", "blend": "add", "slots": ["primary", "orb", "element"], "complements": ["shockwave", "spark", "void", "laser"]},
    "impact": {"zh": "命中", "kind": "hit", "blend": "add", "slots": ["impact", "primary", "accent"], "complements": ["spark", "shockwave", "explosion", "lightning"]},
    "laser": {"zh": "激光", "kind": "laser", "blend": "add", "slots": ["primary", "beam", "element"], "complements": ["spark", "explosion", "arcane", "impact"]},
    "projectile": {"zh": "弹道", "kind": "projectile", "blend": "add", "slots": ["projectile", "core", "trail"], "complements": ["spark", "impact", "explosion", "trail"]},
    "shield": {"zh": "护盾", "kind": "glow", "blend": "add", "slots": ["shield", "buff", "element"], "complements": ["holy", "spark", "shockwave", "heal"]},
    "heal": {"zh": "治疗", "kind": "glow", "blend": "add", "slots": ["heal", "aura", "element"], "complements": ["holy", "shield", "spark", "shockwave"]},
    "boss_telegraph": {"zh": "Boss 预警", "kind": "ambient", "blend": "add", "slots": ["telegraph", "warning", "background"], "complements": ["explosion", "laser", "shockwave", "spark"]},
}
ART_FAMILIES: dict[str, dict] = {
    "icon_weapon": {"zh": "武器图标", "kind": "art.icon", "blend": "normal", "slots": ["icon", "item"], "complements": ["icon_status", "ui_button", "icon_item"]},
    "icon_item": {"zh": "道具图标", "kind": "art.icon", "blend": "normal", "slots": ["icon", "item"], "complements": ["ui_panel", "ui_bar", "icon_status"]},
    "icon_status": {"zh": "状态图标", "kind": "art.icon", "blend": "normal", "slots": ["icon", "status"], "complements": ["ui_bar", "ui_panel", "icon_item"]},
    "prop_container": {"zh": "容器道具", "kind": "art.prop", "blend": "normal", "slots": ["prop", "decoration"], "complements": ["prop_tool", "icon_item", "ui_cursor"]},
    "prop_tool": {"zh": "场景道具", "kind": "art.prop", "blend": "normal", "slots": ["prop", "fixture"], "complements": ["prop_container", "icon_weapon", "ui_panel"]},
    "ui_panel": {"zh": "界面面板", "kind": "art.ui_panel", "blend": "normal", "slots": ["panel", "frame"], "complements": ["ui_button", "ui_bar", "icon_item"]},
    "ui_button": {"zh": "界面按钮", "kind": "art.ui_button", "blend": "normal", "slots": ["button", "frame"], "complements": ["ui_panel", "ui_bar", "ui_cursor"]},
    "ui_bar": {"zh": "进度条", "kind": "art.ui_bar", "blend": "normal", "slots": ["bar", "frame"], "complements": ["ui_panel", "icon_status", "ui_button"]},
    "ui_cursor": {"zh": "光标", "kind": "art.ui_cursor", "blend": "normal", "slots": ["cursor", "accent"], "complements": ["ui_button", "ui_panel", "ui_cursor"]},
}
# ---------------------------------------------------------------- 伴随/挂载特效（22 族）
# target: ui/text/sprite/screen/environment；attach_mode: follow/pinned/event
OVERLAY_FAMILIES: dict[str, dict] = {
    "ui_button_hover": {"zh": "按钮悬停", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "pinned", "slots": ["hover", "button", "glow"], "complements": ["ui_button_press", "ui_button_click_spark", "border_pixel"]},
    "ui_button_press": {"zh": "按钮按下", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "event", "slots": ["press", "button", "impact"], "complements": ["ui_button_hover", "ui_button_click_spark", "ui_toast"]},
    "ui_button_click_spark": {"zh": "点击火花", "kind": "hit", "blend": "add", "target": "ui", "attach_mode": "event", "slots": ["click", "spark", "accent"], "complements": ["ui_button_hover", "border_pixel", "border_rarity"]},
    "ui_bar_fill": {"zh": "血条/蓝条", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "pinned", "slots": ["bar", "fill", "state"], "complements": ["ui_cooldown_sweep", "text_damage_pop", "screen_hit_flash"]},
    "ui_cooldown_sweep": {"zh": "冷却扫光", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "pinned", "slots": ["cooldown", "sweep", "bar"], "complements": ["ui_bar_fill", "ui_button_hover", "ui_button_press"]},
    "ui_toast": {"zh": "提示条", "kind": "ui", "blend": "normal", "target": "ui", "attach_mode": "event", "slots": ["toast", "panel", "pop"], "complements": ["ui_button_hover", "border_pixel", "text_typewriter"]},
    "text_outline": {"zh": "文字描边", "kind": "ui", "blend": "normal", "target": "text", "attach_mode": "pinned", "slots": ["outline", "text", "frame"], "complements": ["text_outer_glow", "text_shake", "text_typewriter"]},
    "text_outer_glow": {"zh": "文字外发光", "kind": "ui", "blend": "add", "target": "text", "attach_mode": "pinned", "slots": ["glow", "text", "aura"], "complements": ["text_outline", "text_damage_pop", "text_shake"]},
    "text_shake": {"zh": "文字抖动", "kind": "hit", "blend": "add", "target": "text", "attach_mode": "event", "slots": ["shake", "text", "accent"], "complements": ["text_outline", "text_damage_pop", "text_typewriter"]},
    "text_typewriter": {"zh": "打字机", "kind": "ui", "blend": "normal", "target": "text", "attach_mode": "pinned", "slots": ["typewriter", "cursor", "text"], "complements": ["text_outline", "text_outer_glow", "ui_toast"]},
    "text_damage_pop": {"zh": "伤害跳字", "kind": "hit", "blend": "add", "target": "text", "attach_mode": "event", "slots": ["damage", "pop", "text"], "complements": ["text_shake", "text_outer_glow", "impact"]},
    "border_rarity": {"zh": "稀有度框", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "pinned", "slots": ["border", "rarity", "frame"], "complements": ["border_pixel", "icon_item", "ui_button_hover"]},
    "border_pixel": {"zh": "像素边", "kind": "ui", "blend": "normal", "target": "ui", "attach_mode": "pinned", "slots": ["border", "pixel", "frame"], "complements": ["border_rarity", "ui_button_hover", "text_outline"]},
    "attach_aura": {"zh": "角色光环", "kind": "glow", "blend": "add", "target": "sprite", "attach_mode": "follow", "slots": ["aura", "sprite", "element"], "complements": ["attach_shield", "attach_enchant", "attach_trail"]},
    "attach_trail": {"zh": "角色拖尾", "kind": "trail", "blend": "add", "target": "sprite", "attach_mode": "follow", "slots": ["trail", "sprite", "motion"], "complements": ["attach_aura", "attach_enchant", "pixel_dissolve"]},
    "attach_shield": {"zh": "护盾泡", "kind": "glow", "blend": "add", "target": "sprite", "attach_mode": "follow", "slots": ["shield", "sprite", "bubble"], "complements": ["attach_enchant", "attach_aura", "screen_hit_flash"]},
    "attach_enchant": {"zh": "元素附魔", "kind": "glow", "blend": "add", "target": "sprite", "attach_mode": "follow", "slots": ["enchant", "sprite", "element"], "complements": ["attach_shield", "attach_aura", "attach_trail"]},
    "pixel_palette_cycle": {"zh": "调色板循环", "kind": "glow", "blend": "add", "target": "sprite", "attach_mode": "pinned", "slots": ["palette_cycle", "sprite", "tint"], "complements": ["pixel_scanline", "pixel_dissolve", "attach_aura"]},
    "pixel_scanline": {"zh": "扫描线", "kind": "ambient", "blend": "add", "target": "screen", "attach_mode": "pinned", "slots": ["scanline", "screen", "crt"], "complements": ["pixel_palette_cycle", "screen_vignette", "screen_hit_flash"]},
    "pixel_dissolve": {"zh": "像素溶解", "kind": "ambient", "blend": "normal", "target": "sprite", "attach_mode": "event", "slots": ["dissolve", "sprite", "debris"], "complements": ["pixel_palette_cycle", "attach_trail", "screen_hit_flash"]},
    "screen_hit_flash": {"zh": "受击闪白", "kind": "ui", "blend": "add", "target": "screen", "attach_mode": "event", "slots": ["flash", "screen", "impact"], "complements": ["screen_vignette", "pixel_scanline", "ui_bar_fill"]},
    "screen_vignette": {"zh": "屏幕暗角", "kind": "ui", "blend": "normal", "target": "screen", "attach_mode": "pinned", "slots": ["vignette", "screen", "atmosphere"], "complements": ["screen_hit_flash", "pixel_scanline", "env_ambient_motes"]},
    "env_ambient_motes": {"zh": "环境浮尘", "kind": "ambient", "blend": "add", "target": "environment", "attach_mode": "follow", "slots": ["ambient", "environment", "motes"], "complements": ["env_light_ray", "attach_aura", "screen_vignette"]},
    "env_light_ray": {"zh": "环境光束", "kind": "glow", "blend": "add", "target": "environment", "attach_mode": "follow", "slots": ["light", "environment", "ray"], "complements": ["env_ambient_motes", "screen_vignette", "attach_aura"]},
    # ---- P2 缺口补齐族（面板开合 / 径向冷却遮罩 / 独立边框 / 全屏色差 / 全屏溶解）
    "ui_panel_open": {"zh": "面板开合", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "event", "slots": ["panel", "open", "frame"], "complements": ["border_ornate", "ui_button_hover", "ui_toast"]},
    "ui_cooldown_radial": {"zh": "径向冷却遮罩", "kind": "ui", "blend": "add", "target": "ui", "attach_mode": "pinned", "slots": ["radial", "cooldown", "mask"], "complements": ["ui_cooldown_sweep", "ui_button_hover", "ui_bar_fill"]},
    "border_ornate": {"zh": "独立装饰边框", "kind": "ui", "blend": "normal", "target": "ui", "attach_mode": "pinned", "slots": ["border", "ornament", "frame"], "complements": ["border_pixel", "border_rarity", "ui_panel_open"]},
    "screen_chromatic": {"zh": "全屏色差", "kind": "ui", "blend": "add", "target": "screen", "attach_mode": "pinned", "slots": ["chromatic", "screen", "rgb"], "complements": ["pixel_scanline", "screen_vignette", "screen_dissolve"]},
    "screen_dissolve": {"zh": "全屏像素溶解", "kind": "ambient", "blend": "normal", "target": "screen", "attach_mode": "event", "slots": ["dissolve", "screen", "pixels"], "complements": ["screen_chromatic", "pixel_dissolve", "screen_hit_flash"]},
}

TARGETS = ("ui", "text", "sprite", "screen", "environment")
ATTACH_MODES = ("follow", "pinned", "event")

FAMILIES: dict[str, dict] = {**VFX_FAMILIES, **ART_FAMILIES, **OVERLAY_FAMILIES}
VFX_FAMILY_IDS = tuple(VFX_FAMILIES)
ART_FAMILY_IDS = tuple(ART_FAMILIES)
OVERLAY_FAMILY_IDS = tuple(OVERLAY_FAMILIES)
FAMILY_IDS = tuple(FAMILIES)


def default_target(family: str) -> str:
    meta = FAMILIES.get(family, {})
    if meta.get("target"):
        return str(meta["target"])
    return "ui" if family in ART_FAMILIES else "environment"


def default_attach_mode(family: str) -> str:
    meta = FAMILIES.get(family, {})
    if meta.get("attach_mode"):
        return str(meta["attach_mode"])
    return "pinned" if family in ART_FAMILIES else "event"

# 族 → 元素偏好（用于候选矩阵搭配，保证元素与效果语义一致）
FAMILY_ELEMENTS: dict[str, tuple[str, ...]] = {
    "explosion": ("fire", "void", "arcane", "holy", "blood"),
    "smoke": ("earth", "poison", "void", "fire", "neutral"),
    "spark": ("fire", "lightning", "holy", "arcane", "neon"),
    "shockwave": ("earth", "wind", "arcane", "ice", "blood"),
    "fire": ("fire", "blood", "holy", "arcane"),
    "ice": ("ice", "wind", "arcane", "holy"),
    "lightning": ("lightning", "neon", "arcane", "wind"),
    "poison": ("poison", "void", "earth", "blood"),
    "holy": ("holy", "wind", "fire", "neutral"),
    "void": ("void", "arcane", "poison", "neon"),
    "wind": ("wind", "ice", "lightning", "neutral"),
    "arcane": ("arcane", "void", "neon", "holy"),
    "impact": ("blood", "fire", "lightning", "earth", "holy"),
    "laser": ("neon", "lightning", "arcane", "fire", "void"),
    "projectile": ("fire", "ice", "arcane", "neon", "holy", "poison"),
    "shield": ("holy", "ice", "arcane", "earth", "wind"),
    "heal": ("holy", "wind", "poison", "neutral"),
    "boss_telegraph": ("void", "blood", "arcane", "lightning", "fire"),
    "icon_weapon": ("fire", "steel", "holy", "void", "arcane", "blood"),
    "icon_item": ("holy", "poison", "arcane", "fire", "ice", "neutral"),
    "icon_status": ("holy", "poison", "fire", "ice", "void", "arcane"),
    "prop_container": ("earth", "holy", "void", "neutral", "fire"),
    "prop_tool": ("fire", "ice", "arcane", "holy", "blood", "earth"),
    "ui_panel": ("neutral", "arcane", "holy", "void", "earth", "neon"),
    "ui_button": ("fire", "holy", "neon", "ice", "blood", "neutral"),
    "ui_bar": ("neutral", "holy", "fire", "ice", "poison", "blood"),
    "ui_cursor": ("neutral", "holy", "neon", "arcane", "blood"),
}
# 修正 earth 元素在武器里用 "earth"（避免不存在的 steel key）
FAMILY_ELEMENTS["icon_weapon"] = ("fire", "earth", "holy", "void", "arcane", "blood")
FAMILY_ELEMENTS.update(
    {
        "ui_button_hover": ("neutral", "holy", "neon", "ice", "arcane"),
        "ui_button_press": ("blood", "fire", "neon", "neutral"),
        "ui_button_click_spark": ("holy", "fire", "lightning", "neon"),
        "ui_bar_fill": ("blood", "ice", "holy", "poison", "neutral"),
        "ui_cooldown_sweep": ("ice", "arcane", "neon", "neutral"),
        "ui_toast": ("holy", "neutral", "arcane", "wind"),
        "text_outline": ("neutral", "void", "blood", "holy"),
        "text_outer_glow": ("holy", "arcane", "neon", "ice"),
        "text_shake": ("blood", "fire", "lightning", "neutral"),
        "text_typewriter": ("holy", "neutral", "arcane", "wind"),
        "text_damage_pop": ("blood", "fire", "lightning", "holy"),
        "border_rarity": ("holy", "arcane", "neon", "void"),
        "border_pixel": ("neutral", "holy", "fire", "ice"),
        "attach_aura": ("holy", "fire", "ice", "arcane", "poison"),
        "attach_trail": ("fire", "ice", "wind", "neon", "void"),
        "attach_shield": ("holy", "ice", "arcane", "wind"),
        "attach_enchant": ("fire", "ice", "lightning", "poison", "void"),
        "pixel_palette_cycle": ("neon", "arcane", "holy", "fire"),
        "pixel_scanline": ("neon", "neutral", "arcane", "ice"),
        "pixel_dissolve": ("void", "poison", "neon", "earth"),
        "screen_hit_flash": ("holy", "blood", "neutral"),
        "screen_vignette": ("void", "neutral", "blood", "poison"),
        "env_ambient_motes": ("holy", "wind", "fire", "ice", "poison"),
        "env_light_ray": ("holy", "wind", "arcane", "ice"),
        "ui_panel_open": ("neutral", "arcane", "holy", "ice", "neon"),
        "ui_cooldown_radial": ("ice", "arcane", "neon", "holy", "neutral"),
        "border_ornate": ("holy", "arcane", "void", "neutral", "neon"),
        "screen_chromatic": ("neon", "ice", "arcane", "blood"),
        "screen_dissolve": ("void", "poison", "neon", "earth"),
    }
)

# ---------------------------------------------------------------- 修改器（变形 + 加强）
MODIFIERS: dict[str, dict] = {
    # 变形
    "scale": {"group": "deform", "zh": "缩放", "params": {"x": (0.75, 1.5, 1.0), "y": (0.75, 1.5, 1.0)}, "crisp": "nearest"},
    "rotate": {"group": "deform", "zh": "旋转", "params": {"degrees": (-180.0, 180.0, 0.0)}, "crisp": "nearest"},
    "flip": {"group": "deform", "zh": "翻转", "params": {"axis": ("x", "y", "both"), "default": "x"}},
    "wave": {"group": "deform", "zh": "波浪", "params": {"amplitude": (0.0, 8.0, 2.0), "wavelength": (8.0, 64.0, 24.0), "speed": (0.0, 1.0, 0.25), "axis": ("x", "y", "default"), "default": "y"}},
    "stretch": {"group": "deform", "zh": "拉伸", "params": {"x": (0.8, 1.25, 1.0), "y": (0.8, 1.25, 1.0)}},
    "squash": {"group": "deform", "zh": "挤压", "params": {"amount": (-0.25, 0.25, 0.1)}},
    "shake": {"group": "deform", "zh": "抖动", "params": {"amplitude": (0.0, 4.0, 1.5), "frequency": (0.1, 1.0, 0.5)}},
    "wind": {"group": "deform", "zh": "风向", "params": {"strength": (0.0, 1.0, 0.5), "direction": (0.0, 360.0, 0.0), "wavelength": (8.0, 64.0, 32.0)}},
    # 加强
    "intensity": {"group": "enhance", "zh": "强度", "params": {"value": (0.5, 2.0, 1.0)}},
    "glow": {"group": "enhance", "zh": "发光", "params": {"strength": (0.0, 1.5, 0.5), "radius": (1, 6, 2)}},
    "trail": {"group": "enhance", "zh": "拖尾", "params": {"length": (1, 6, 3), "decay": (0.2, 0.9, 0.6)}},
    "color_shift": {"group": "enhance", "zh": "颜色偏移", "params": {"hue": (-180.0, 180.0, 0.0), "saturation": (-0.5, 0.5, 0.0), "value": (-0.5, 0.5, 0.0)}},
    "frame_hold": {"group": "enhance", "zh": "帧保持", "params": {"frame": (0, 127, -1), "repeat": (1, 4, 2)}},
    "interpolate": {"group": "enhance", "zh": "插帧", "params": {"factor": (2, 4, 2)}},
    "decimate": {"group": "enhance", "zh": "降帧", "params": {"factor": (2, 4, 2)}},
}
MODIFIER_TYPES = tuple(MODIFIERS)
DEFORM_MODIFIERS = tuple(k for k, v in MODIFIERS.items() if v["group"] == "deform")
ENHANCE_MODIFIERS = tuple(k for k, v in MODIFIERS.items() if v["group"] == "enhance")

# ---------------------------------------------------------------- 场景（验收 3 个 + 推荐模板）
SCENARIOS: dict[str, dict] = {
    "boss_death_explosion": {
        "zh": "Boss 死亡爆炸",
        "brief": "Boss 被击败时的大范围爆炸、冲击波、烟雾与飞溅火花，持续约 1 秒",
        "domain": "vfx",
        "families": ["explosion", "shockwave", "smoke", "spark"],
        "keywords": ["boss", "死亡", "爆炸", "explosion", "smoke", "spark", "shockwave"],
        "frames": 24,
        "composite_id": "combo_boss_death_explosion",
        "modifiers": [],
    },
    "player_hit": {
        "zh": "玩家受击",
        "brief": "玩家被命中瞬间的受击弧光、星芒与火花，配合小幅抖动与增强发光",
        "domain": "vfx",
        "families": ["impact", "spark", "shockwave"],
        "keywords": ["玩家", "受击", "hit", "impact", "spark", "命中"],
        "frames": 18,
        "composite_id": "combo_player_hit",
        "modifiers": [
            {"type": "squash", "amount": 0.12},
            {"type": "rotate", "degrees": -8},
            {"type": "shake", "amplitude": 2.0, "frequency": 0.6},
            {"type": "intensity", "value": 1.25},
            {"type": "glow", "strength": 0.6, "radius": 2},
        ],
    },
    "skill_charge": {
        "zh": "技能蓄力",
        "brief": "技能释放前的蓄力光环与能量汇聚，颜色偏移 + 发光 + 帧保持强调蓄力停顿",
        "domain": "vfx",
        "families": ["arcane", "holy", "shield"],
        "keywords": ["技能", "蓄力", "charge", "arcane", "glow", "光环"],
        "frames": 20,
        "composite_id": "combo_skill_charge",
        "modifiers": [
            {"type": "color_shift", "hue": 35.0},
            {"type": "glow", "strength": 0.8, "radius": 3},
            {"type": "frame_hold", "frame": 12, "repeat": 2},
        ],
    },
    # ---- 伴随/挂载场景（按 target 选特效，挂到指定目标上）
    "attach_button": {
        "zh": "按钮：像素描边+蓝色发光+点击火花",
        "brief": "给 UI 按钮叠加像素描边、蓝色外发光，点击时触发的点击火花",
        "domain": "overlay",
        "target": "ui",
        "target_kind": "button",
        "families": ["border_pixel", "ui_button_hover", "ui_button_click_spark"],
        "keywords": ["按钮", "button", "hover", "click", "spark", "border", "ui"],
        "frames": 18,
        "composite_id": "attach_button_combo",
        "modifiers": [
            {"type": "glow", "strength": 0.7, "radius": 2},
            {"type": "color_shift", "hue": -20.0},
        ],
        "layers": [
            {"asset_family": "border_pixel", "slot": "outline", "blend": "normal", "attach_mode": "pinned", "anchor": "center", "opacity": 1.0},
            {"asset_family": "ui_button_hover", "slot": "glow", "blend": "add", "attach_mode": "pinned", "anchor": "center", "opacity": 0.85},
            {"asset_family": "ui_button_click_spark", "slot": "spark", "blend": "add", "attach_mode": "event", "anchor": "center", "at_event": "impact", "offset_frames": 0, "opacity": 1.0},
        ],
    },
    "attach_text": {
        "zh": "文字：打字机+抖动",
        "brief": "对标题/提示文字应用打字机光标扫描与受击抖动",
        "domain": "overlay",
        "target": "text",
        "target_kind": "text",
        "families": ["text_typewriter", "text_shake"],
        "keywords": ["文字", "text", "typewriter", "shake", "打字机", "抖动"],
        "frames": 20,
        "composite_id": "attach_text_combo",
        "modifiers": [
            {"type": "shake", "amplitude": 1.5, "frequency": 0.7},
            {"type": "glow", "strength": 0.4, "radius": 1},
        ],
        "layers": [
            {"asset_family": "text_typewriter", "slot": "typewriter", "blend": "normal", "attach_mode": "pinned", "anchor": "center", "opacity": 0.6},
            {"asset_family": "text_shake", "slot": "shake", "blend": "add", "attach_mode": "event", "anchor": "center", "offset_frames": 4, "opacity": 0.5},
        ],
    },
    "attach_sprite": {
        "zh": "角色精灵：护盾泡+元素附魔",
        "brief": "给角色精灵叠加跟随的护盾泡与元素附魔光环",
        "domain": "overlay",
        "target": "sprite",
        "target_kind": "sprite",
        "families": ["attach_shield", "attach_enchant", "attach_aura"],
        "keywords": ["角色", "精灵", "sprite", "shield", "enchant", "aura", "护盾", "附魔"],
        "frames": 20,
        "composite_id": "attach_sprite_combo",
        "modifiers": [
            {"type": "glow", "strength": 0.5, "radius": 2},
            {"type": "color_shift", "hue": 12.0},
        ],
        "layers": [
            {"asset_family": "attach_aura", "slot": "aura", "blend": "add", "attach_mode": "follow", "anchor": "center", "opacity": 0.8},
            {"asset_family": "attach_shield", "slot": "shield", "blend": "add", "attach_mode": "follow", "anchor": "center", "opacity": 0.9},
            {"asset_family": "attach_enchant", "slot": "enchant", "blend": "add", "attach_mode": "follow", "anchor": "center", "opacity": 0.85},
        ],
    },
    # ---- P2 新增场景（缺口族组合 + 全屏后处理 + 任意文字栅格）
    "text_battle_banner": {
        "zh": "任意文字栅格：描边+外发光+打字机+伤害跳字",
        "brief": "对任意字符串（如 CRIT 999）叠加像素描边、外发光、打字机光标与伤害跳字",
        "domain": "overlay",
        "target": "text",
        "target_kind": "text",
        "families": ["text_outline", "text_outer_glow", "text_typewriter", "text_damage_pop"],
        "keywords": ["文字", "text", "banner", "描边", "外发光", "打字机", "伤害跳字", "raster"],
        "frames": 20,
        "composite_id": "combo_text_banner",
        "modifiers": [
            {"type": "glow", "strength": 0.35, "radius": 1},
        ],
        "layers": [
            {"asset_family": "text_outline", "slot": "outline", "blend": "normal", "attach_mode": "pinned", "opacity": 0.9},
            {"asset_family": "text_outer_glow", "slot": "glow", "blend": "add", "attach_mode": "pinned", "opacity": 0.7},
            {"asset_family": "text_typewriter", "slot": "typewriter", "blend": "add", "attach_mode": "pinned", "opacity": 0.75},
            {"asset_family": "text_damage_pop", "slot": "pop", "blend": "add", "attach_mode": "event", "offset_frames": 5, "opacity": 0.9},
        ],
    },
    "panel_open_confirm": {
        "zh": "面板开合：装饰边框+开合扫描+悬停光效",
        "brief": "任务/确认面板打开时的扫描展开、装饰边框点亮与悬停光效",
        "domain": "overlay",
        "target": "ui",
        "target_kind": "panel",
        "families": ["ui_panel_open", "border_ornate", "ui_button_hover"],
        "keywords": ["面板", "panel", "开合", "open", "边框", "border", "确认", "dialog"],
        "frames": 20,
        "composite_id": "combo_panel_open",
        "modifiers": [
            {"type": "glow", "strength": 0.4, "radius": 1},
        ],
        "layers": [
            {"asset_family": "ui_panel_open", "slot": "open", "blend": "add", "attach_mode": "event", "offset_frames": 2, "opacity": 0.9},
            {"asset_family": "border_ornate", "slot": "border", "blend": "normal", "attach_mode": "pinned", "opacity": 0.95},
            {"asset_family": "ui_button_hover", "slot": "hover", "blend": "add", "attach_mode": "pinned", "opacity": 0.55},
        ],
    },
    "radial_cooldown_cast": {
        "zh": "径向冷却遮罩：径向扫光+冷却光束+点击火花",
        "brief": "技能冷却结束时径向遮罩扫过按钮，配合冷却光束与点击火花",
        "domain": "overlay",
        "target": "ui",
        "target_kind": "button",
        "families": ["ui_cooldown_radial", "ui_cooldown_sweep", "ui_button_click_spark"],
        "keywords": ["冷却", "cooldown", "径向", "radial", "遮罩", "冷却扫光", "按钮"],
        "frames": 20,
        "composite_id": "combo_radial_cooldown",
        "modifiers": [
            {"type": "color_shift", "hue": -12.0},
        ],
        "layers": [
            {"asset_family": "ui_cooldown_radial", "slot": "radial", "blend": "add", "attach_mode": "pinned", "opacity": 0.9},
            {"asset_family": "ui_cooldown_sweep", "slot": "sweep", "blend": "add", "attach_mode": "pinned", "opacity": 0.7},
            {"asset_family": "ui_button_click_spark", "slot": "spark", "blend": "add", "attach_mode": "event", "offset_frames": 8, "opacity": 0.95},
        ],
    },
    "screen_glitch_hit": {
        "zh": "全屏后处理：色差+扫描线+溶解+暗角",
        "brief": "受击瞬间全屏色差抖动、CRT 扫描线、像素溶解与暗角叠加",
        "domain": "overlay",
        "target": "screen",
        "target_kind": "screen",
        "families": ["screen_chromatic", "pixel_scanline", "screen_dissolve", "screen_vignette"],
        "keywords": ["全屏", "screen", "后处理", "色差", "chromatic", "扫描线", "溶解", "暗角"],
        "frames": 20,
        "composite_id": "combo_screen_postfx",
        "modifiers": [
            {"type": "shake", "amplitude": 1.5, "frequency": 0.8},
            {"type": "glow", "strength": 0.35, "radius": 1},
        ],
        "layers": [
            {"asset_family": "screen_vignette", "slot": "vignette", "blend": "normal", "attach_mode": "pinned", "opacity": 0.85},
            {"asset_family": "pixel_scanline", "slot": "scanline", "blend": "add", "attach_mode": "pinned", "opacity": 0.55},
            {"asset_family": "screen_chromatic", "slot": "chromatic", "blend": "add", "attach_mode": "pinned", "opacity": 0.8},
            {"asset_family": "screen_dissolve", "slot": "dissolve", "blend": "normal", "attach_mode": "event", "offset_frames": 5, "opacity": 0.85},
        ],
    },
    "vfx_frost_lightning_chain": {
        "zh": "冰霜雷链爆发（拼接+变形+加强）",
        "brief": "寒冰新星、连锁闪电、冲击波与寒气烟雾拼接，叠加颜色偏移、拖尾与发光",
        "domain": "vfx",
        "families": ["ice", "lightning", "shockwave", "smoke"],
        "keywords": ["冰霜", "雷链", "frost", "lightning", "chain", "拼接", "寒冰", "雷电"],
        "frames": 22,
        "composite_id": "combo_frost_lightning",
        "modifiers": [
            {"type": "color_shift", "hue": -18.0, "saturation": 0.1},
            {"type": "glow", "strength": 0.5, "radius": 2},
            {"type": "trail", "length": 2, "decay": 0.5},
        ],
    },
    # ---- P4 新增场景（环境目标 / 守护精灵 / Boss 预警 / 激光齐射 / 血条告急）
    "env_shrine_beam": {
        "zh": "环境圣坛光束：环境光束+浮尘",
        "brief": "场景圣坛的环境光束与浮尘叠加，叠加发光与颜色偏移营造氛围",
        "domain": "overlay",
        "target": "environment",
        "target_kind": "environment",
        "families": ["env_light_ray", "env_ambient_motes"],
        "keywords": ["环境", "environment", "圣坛", "shrine", "光束", "光柱", "浮尘", "ambient", "light ray"],
        "frames": 20,
        "composite_id": "combo_env_shrine",
        "modifiers": [
            {"type": "glow", "strength": 0.5, "radius": 2},
            {"type": "color_shift", "hue": -15.0},
        ],
        "layers": [
            {"asset_family": "env_light_ray", "slot": "beam", "blend": "add", "attach_mode": "pinned", "opacity": 0.85},
            {"asset_family": "env_ambient_motes", "slot": "motes", "blend": "add", "attach_mode": "follow", "opacity": 0.9},
        ],
    },
    "sprite_guardian_trail": {
        "zh": "角色守护形态：护盾泡+元素附魔+拖尾+调色板循环",
        "brief": "守护形态的角色精灵叠加护盾泡、元素附魔、拖尾与调色板循环，挂到角色精灵",
        "domain": "overlay",
        "target": "sprite",
        "target_kind": "sprite",
        "families": ["attach_shield", "attach_enchant", "attach_trail", "pixel_palette_cycle"],
        "keywords": ["守护", "guardian", "护盾泡", "元素附魔", "拖尾", "调色板循环", "trail", "palette"],
        "frames": 20,
        "composite_id": "combo_sprite_guardian",
        "modifiers": [
            {"type": "glow", "strength": 0.45, "radius": 2},
            {"type": "color_shift", "hue": 18.0},
        ],
        "layers": [
            {"asset_family": "attach_shield", "slot": "shield", "blend": "add", "attach_mode": "follow", "opacity": 0.9},
            {"asset_family": "attach_enchant", "slot": "enchant", "blend": "add", "attach_mode": "follow", "opacity": 0.85},
            {"asset_family": "attach_trail", "slot": "trail", "blend": "add", "attach_mode": "follow", "opacity": 0.75},
            {"asset_family": "pixel_palette_cycle", "slot": "palette", "blend": "add", "attach_mode": "pinned", "opacity": 0.6},
        ],
    },
    "boss_telegraph_warning": {
        "zh": "Boss 预警落雷（拼接+抖动+发光）",
        "brief": "Boss 技能预警圈、落雷闪电、冲击波与火花拼接，叠加抖动与发光",
        "domain": "vfx",
        "families": ["boss_telegraph", "lightning", "shockwave", "spark"],
        "keywords": ["预警", "telegraph", "落雷", "warning", "预兆", "雷击", "boss_telegraph_warning"],
        "frames": 24,
        "composite_id": "combo_boss_telegraph",
        "modifiers": [
            {"type": "shake", "amplitude": 1.8, "frequency": 0.5},
            {"type": "glow", "strength": 0.55, "radius": 2},
            {"type": "color_shift", "hue": -10.0},
        ],
    },
    "shooter_laser_volley": {
        "zh": "射击激光齐射（拼接+拉伸+旋转+加强）",
        "brief": "激光束、弹道、命中与火花的射击齐射组合，叠加拉伸、旋转、强度与发光",
        "domain": "vfx",
        "families": ["laser", "projectile", "impact", "spark"],
        "keywords": ["激光", "laser", "齐射", "volley", "弹道", "projectile", "射击"],
        "frames": 20,
        "composite_id": "combo_laser_volley",
        "modifiers": [
            {"type": "stretch", "x": 1.1, "y": 0.95},
            {"type": "rotate", "degrees": -6.0},
            {"type": "intensity", "value": 1.2},
            {"type": "glow", "strength": 0.5, "radius": 2},
        ],
    },
    "ui_bar_status_alert": {
        "zh": "血条告急：血条填充+稀有度框+像素边",
        "brief": "状态条告急时血条/蓝条填充、稀有度框与像素边叠加，叠加抖动提示",
        "domain": "overlay",
        "target": "ui",
        "target_kind": "bar",
        "families": ["ui_bar_fill", "border_rarity", "border_pixel"],
        "keywords": ["血条", "告急", "状态条", "蓝条", "health bar", "rarity frame", "status bar"],
        "frames": 18,
        "composite_id": "combo_bar_status_alert",
        "modifiers": [
            {"type": "shake", "amplitude": 1.2, "frequency": 0.8},
            {"type": "glow", "strength": 0.4, "radius": 1},
        ],
        "layers": [
            {"asset_family": "ui_bar_fill", "slot": "fill", "blend": "add", "attach_mode": "pinned", "opacity": 0.9},
            {"asset_family": "border_rarity", "slot": "rarity", "blend": "normal", "attach_mode": "pinned", "opacity": 0.85},
            {"asset_family": "border_pixel", "slot": "outline", "blend": "normal", "attach_mode": "pinned", "opacity": 0.9},
        ],
    },
}


def palette_for_element(element: str) -> str:
    return (ELEMENTS.get(element) or ELEMENTS["fire"])["palette"]


def family_domain(family: str) -> str:
    return "art" if family in ART_FAMILIES else "vfx"
