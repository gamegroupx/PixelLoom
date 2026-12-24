"""P0 资产模式目录（对应产品方案报告附录 C 的 C-01 / C-06 / C-09 / C-22 / C-26）。

每个模式 = Body 阶段模板 + 推荐特性(traits) + 色板角色策略 + engine_hints + 套包/生成方式 + 验收口径。
"""
from __future__ import annotations

from ..spec import model

P0_PATTERNS: dict[str, dict] = {
    "hit_react": {
        "id": "hit_react",
        "code": "C-01",
        "name": "受击反馈 Hit React",
        "priority": "P0",
        "generation": "G2",
        "generation_note": "程序化直出闪白/弧光/火花/眩晕星/尘土与击退方向（G1），重击关键帧节奏与 hitstop/震屏参数按人工定稿曲线预设（G2）。",
        "intent": ["受击", "打击感", "反馈", "闪白", "弧光", "眩晕", "击退", "hit_react"],
        "description": "角色/怪物被击中时的统一受击反馈：impact（1–2 帧闪白/弧光）→ settle（击退方向火花与尘土）。支持轻击、重击、破防三档。",
        "body": {
            "name": "hit_react",
            "phases": [
                {"name": "impact", "frames": "1-2", "desc": "闪白/受击弧光/方向火花在同一命中帧触发"},
                {"name": "settle", "frames": "2-4", "desc": "击退方向尘土与眩晕星衰减"},
            ],
        },
        "traits": ["trait_impact_frame", "trait_screen_shake", "trait_hitstop", "trait_particle_burst"],
        "engine_hints": {
            "body": "hit_react",
            "hitstop_ms": {"light": 40, "heavy": 70, "break": 90},
            "screen_shake_px": {"light": 1, "heavy": 3, "break": 3},
            "flash_max_per_second": 3,
            "light_rule": "轻击仅粒子迸溅，不挂全屏反相；未声明 cross_flare 冲突",
            "direction": "所有方向参数默认 0=向右（攻击来向），180 可翻转",
        },
        "palette_strategy": "主色板 pal_hit_danger_red（红边/警示），元素受击可切对应元素色板或通过 element_variants 派生；accent 只用于重击爆点。",
        "palettes": ["pal_hit_danger_red", "fire_ember", "frost_azure", "volt_cyan"],
        "recipes": ["hit_react_light", "hit_react_heavy", "hit_react_break"],
        "tools": ["list_recipes", "compose_effect", "render_effect", "render_batch"],
        "acceptance": [
            "impact 事件绑定到闪白/弧光核心图层，击退方向与 direction_deg 一致",
            "每次受击闪光 ≤3 次/秒；重击/破防 traits 含 trait_hitstop 与 trait_screen_shake",
            "单次受击总帧数 16–24，便于引擎按 event 对齐 hitstop",
        ],
        "engine_hints_example": {"hitstop_ms": 70, "screen_shake_px": 3, "flash_max_per_second": 3},
    },
    "projectile": {
        "id": "projectile",
        "code": "C-06",
        "name": "基础弹道拖尾 Projectile Trail",
        "priority": "P0",
        "generation": "G2",
        "generation_note": "程序化直出弹体像素、枪口焰、拖尾带与命中体系（G1）；弹体造型提供 orb / arrow 两种可直出通用母版，专属弹道形状可由美术替换（G2/G3）。",
        "intent": ["弹道", "拖尾", "投射物", "法球", "箭矢", "子弹", "projectile", "trail"],
        "description": "发射口闪光 → 弹体直线飞行 + 拖尾带 → 命中爆点；弹体、拖尾、发射口、命中分层导出，锚点落在弹体中心，direction=right 可翻转，路径由引擎驱动。",
        "body": {
            "name": "projectile",
            "phases": [
                {"name": "cast", "frames": "2-3", "desc": "muzzle_flash 发射口闪光"},
                {"name": "fly", "frames": "8-11", "desc": "bullet_core 沿 +x 前进，trail_ribbon 跟随"},
                {"name": "impact", "frames": "6-8", "desc": "复用命中体系：flash + impact_star + spark + shockwave + smoke"},
            ],
        },
        "traits": ["trait_afterimage", "trait_trail_glow", "trait_impact_frame"],
        "engine_hints": {
            "body": "projectile",
            "direction": "right",
            "flip_x": True,
            "anchor": "body_center",
            "path_mode": "engine_driven",
            "speed_px": "取自配方槽位 bullet_speed（像素/帧）",
            "parts": ["body", "cast", "trail", "impact"],
            "rule": "抛物线/追踪只改引擎侧路径，不改素材；拖尾与弹体分离导出",
        },
        "palette_strategy": "元素法球用元素色（fire/ice/thunder/wind 等），物理弹用 steel_ash 或 pal_hit_danger_red；通过 element_variants 可一键换 8 元素。",
        "palettes": ["fire_ember", "frost_azure", "volt_cyan", "gale_jade", "steel_ash", "pal_hit_danger_red"],
        "recipes": ["projectile_orb", "projectile_arrow"],
        "tools": ["list_recipes", "compose_effect", "render_effect", "export_asset", "element_variants"],
        "acceptance": [
            "parts 包含 body（单帧）/ cast / trail / impact，且 body 单帧锚点在弹体中心（meta.pixelloom.pivot 与 body 坐标一致）",
            "direction=right，180° 翻转可用；engine_hints.flip_x=true",
            "拖尾与弹体分离导出，命中另成可见分区；总帧数 16–20",
        ],
        "engine_hints_example": {"direction": "right", "flip_x": True, "anchor": "body_center", "parts": ["body", "cast", "trail", "impact"]},
    },
    "combo": {
        "id": "combo",
        "code": "C-09",
        "name": "基础连击计数 Combo Feedback",
        "priority": "P0",
        "generation": "G1",
        "generation_note": "数字底板、脉冲环、弹出缩放/抖动与里程碑均为参数化直出；内置 3×5 自研像素字模（无第三方字体授权问题），每击光效 ≤4 帧。",
        "intent": ["连击", "计数", "连打", "里程碑", "HUD", "combo", "counter"],
        "description": "每击一次数字弹出 + 脉冲环；每 10 连触发里程碑爆点（数字更大、星芒/冲击环/粒子）。数字与底板分层导出。",
        "body": {
            "name": "combo_feedback",
            "phases": [
                {"name": "tick", "frames": "1-4", "desc": "每击 1–4 帧脉冲 + 数字缩放弹出"},
                {"name": "milestone", "frames": "4-8", "desc": "每 10 连一次小爆点/换色（≤3 次/秒）"},
            ],
        },
        "traits": ["trait_particle_burst", "trait_screen_shake", "trait_combo_milestone"],
        "engine_hints": {
            "body": "combo_feedback",
            "tick_frames": 4,
            "milestone_every": 10,
            "flash_max_per_second": 3,
            "shake_by_combo": "0→2px 随连击递进并封顶",
            "layers": "digits 与 plate 分层导出（parts=digits/plate），字体为程序化 3×5 像素字模",
            "hit_target_safety": "光效集中在数字底板外扩范围内，不遮挡战斗判定区",
        },
        "palette_strategy": "默认 pal_ui_neutral（白字 + 深底 + 单一强调色），高连击/里程碑可切元素色或 holy_gold 暖金。",
        "palettes": ["pal_ui_neutral", "pal_hit_danger_red", "holy_gold", "fire_ember"],
        "recipes": ["combo_counter", "combo_milestone"],
        "tools": ["list_recipes", "compose_effect", "render_effect", "export_asset"],
        "acceptance": [
            "parts 包含 digits 与 plate，可分别导出且底板不烘焙数字",
            "combo_value 支持 1–9999；milestone 配方默认 10/50/100 档，闪光 ≤3 次/秒",
            "单次 tick 总帧数 ≤8，关键 tick 光效 ≤4 帧",
        ],
        "engine_hints_example": {"milestone_every": 10, "tick_frames": 4, "flash_max_per_second": 3},
    },
    "element_variant": {
        "id": "element_variant",
        "code": "C-22",
        "name": "元素主题变体 Element Theme Variants",
        "priority": "P0",
        "generation": "G1",
        "generation_note": "纯色板映射 + 少量形态参数（如 wind 拖尾摆动、ice 星芒射数、thunder 火花密度）自动派生；同一 Recipe 派生 8 元素只算 1 套基础产能。",
        "intent": ["元素", "变体", "换色", "主题", "矩阵", "element_variant"],
        "description": "对任一配方按 8 元素主题（火/冰/雷/风/毒/圣/暗/霓虹）批量派生同形换色变体，自动做色数、亮度单调、core/dark 对比度与角色完整性校验，并附带元素标签与音效骨架提示。",
        "body": {
            "name": "element_matrix",
            "phases": [{"name": "derive", "frames": "同母配方", "desc": "替换 palette + element 标签 + 少量形态参数"}],
        },
        "traits": ["trait_element_variant", "trait_palette_swap"],
        "engine_hints": {
            "body": "element_matrix",
            "elements": ["fire", "ice", "thunder", "wind", "poison", "holy", "dark", "neon"],
            "palette_rule": "只允许替换 palette、element 标签、少量形态参数与对应骨架音",
            "sfx": "每个元素对应 1 个同骨架 DSP 音色变体名（engine_hints.sfx_variant）",
        },
        "palette_strategy": "8 元素色板：fire_ember / frost_azure / volt_cyan / gale_jade / toxic_lime / holy_gold / void_crimson / neon_magenta；每套含 accent。",
        "palettes": ["fire_ember", "frost_azure", "volt_cyan", "gale_jade", "toxic_lime", "holy_gold", "void_crimson", "neon_magenta"],
        "recipes": ["*"],
        "tools": ["list_element_themes", "element_variants", "compose_effect", "render_batch"],
        "acceptance": [
            "8 个变体全部通过 validate_spec；色数、亮度单调、core/dark 对比度校验通过",
            "变体只改 palette / element / 少量形态参数 / engine_hints.sfx_variant",
            "批量 render=true 时同源缓存与配额按实际变体计费",
        ],
        "engine_hints_example": {"element": "fire", "sfx_variant": "fire_crackle"},
    },
    "local_swap": {
        "id": "local_swap",
        "code": "C-26",
        "name": "用户素材换皮与风格锚定 Local Asset Swap",
        "priority": "P0",
        "generation": "G2 + H",
        "generation_note": "系统侧提供适配检查器、用户色板校验/取色、槽位绑定与系统特性叠加（H）；用户素材质量与授权由用户负责，默认只读引用不复制。",
        "intent": ["换皮", "用户素材", "本地素材", "风格锚定", "本地素材库", "local_swap"],
        "description": "用本地素材库用户素材（local:a_xxx）替换特效槽位，并把用户色板绑定为整套系统原子的 palette；适配检查输出 error/warn 清单，系统闪白/星芒/火花/冲击环仍叠加在用户素材之上。",
        "body": {
            "name": "local_swap_overlay",
            "phases": [
                {"name": "impact", "frames": "1-2", "desc": "系统闪白 + 星芒叠在用户素材之上"},
                {"name": "settle", "frames": "4-8", "desc": "系统火花/冲击环/烟尘衰减；用户素材按帧表播放"},
            ],
        },
        "traits": ["trait_user_owned", "trait_impact_frame", "trait_system_overlay"],
        "engine_hints": {
            "body": "local_swap_overlay",
            "license": "user_owned",
            "external_refs": "local:a_xxx（只读路径引用，不复制、不进入官方包）",
            "replaces_visual": True,
            "system_overlay": ["flash", "impact_star", "spark", "shockwave", "smoke"],
            "hitstop_ms": 40,
            "screen_shake_px": 1,
        },
        "palette_strategy": "绑定用户色板（6 个必需角色 core/hot/mid/edge/dark/outline，亮度单调 + core/dark 对比度 ≥3）或自动从用户素材取色生成；也可继续用系统色板给系统原子着色。",
        "palettes": ["*user_palette*", "pal_hit_danger_red"],
        "recipes": ["local_swap_hit"],
        "tools": ["inspect_user_asset", "register_user_palette", "swap_user_asset", "render_effect", "export_asset", "sync_library"],
        "acceptance": [
            "inspect_user_asset 输出 errors/warnings 清单（尺寸/锚点/帧数/色数/透明通道/循环/帧率），warning 不阻断",
            "用户色板校验：6 个必需角色 hex、亮度单调、core/dark 对比度达标；非法返回可读错误码",
            "spec.license=user_owned，metadata/zip 记录 external_refs 且不复制用户素材文件，含 user_owned 标记",
        ],
        "engine_hints_example": {"license": "user_owned", "replaces_visual": True, "hitstop_ms": 40},
    },
}


def list_patterns() -> list[dict]:
    out = []
    for pid in model.PATTERN_IDS:
        rec = P0_PATTERNS[pid]
        out.append(rec)
    return out


def get_pattern(pattern_id: str) -> dict | None:
    return P0_PATTERNS.get(pattern_id)
