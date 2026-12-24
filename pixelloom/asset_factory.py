"""PixelLoom 素材工厂 v1。

从「基础模板 + 元素/强度/尺寸/方向/风格矩阵」批量生成 recipe JSON（VFX 30 + 美术 30），
补全技能/场景元数据（skill_tags / use_cases / genre / phase / engine_hints / audio_hints），
提供 local_asset 占位配方，并输出 ASSET-CATALOG.md、packs.json、contact sheet 与校验报告。

用法：
    python -m pixelloom.asset_factory build  --out pixelloom/factory_v1
    python -m pixelloom.asset_factory verify --out pixelloom/factory_v1
    python -m pixelloom.asset_factory render --out pixelloom/factory_v1
    python -m pixelloom.asset_factory all    --out pixelloom/factory_v1 [--shared DIR]

脚本只生成独立目录下的扩展 recipe（不写入 recipes/builtin，不改内置 recipe 数量），
通过 PIXELLOOM_RECIPE_DIR 或 load_recipes(extra_dirs) 复用现有配方/调色板/美术/检查管线。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import ENGINE_VERSION, __version__
from .art.export import default_logical_id
from .art.render import art_frame_stats, render_art_with_meta
from .check import check_spec
from .compose import compose_effect
from .config import load as load_settings
from .export import load_asset_frames
from .palettes import load_palettes
from .recipes import compose_recipe, list_recipes, load_recipes
from .render.pipeline import frame_stats, render_frames
from .spec import model
from .spec.validate import validate_recipe, validate_spec
from .style import build_style

PKG_DIR = Path(__file__).resolve().parent
DEFAULT_OUT = PKG_DIR / "factory_v1"
SHARED_TASK_DIR = "asset-factory-v1"

SKILL_DOMAINS = (
    "combat",
    "movement",
    "environment",
    "ui",
    "weather",
    "status",
    "boss",
    "tutorial",
    "transition",
    "feedback",
)

# 技能域中文标签（用于目录/套件覆盖表）
SKILL_LABELS = {
    "combat": "战斗",
    "movement": "移动/位移",
    "environment": "环境/场景",
    "ui": "界面",
    "weather": "天气",
    "status": "状态/增益减益",
    "boss": "Boss 战",
    "tutorial": "新手引导",
    "transition": "转场/传送",
    "feedback": "操作反馈",
}

AUDIO_CODES = {
    "explosion": {"impact_type": "explosion", "freq_bias": "low", "duration_ms": 600, "loop": False, "sfx_tags": ["explosion", "boom", "impact"]},
    "hit": {"impact_type": "slash_or_blunt", "freq_bias": "mid_high", "duration_ms": 240, "loop": False, "sfx_tags": ["hit", "slash", "impact", "feedback"]},
    "laser": {"impact_type": "beam", "freq_bias": "high", "duration_ms": 520, "loop": False, "sfx_tags": ["laser", "beam", "zap"]},
    "lightning": {"impact_type": "thunder", "freq_bias": "high_low", "duration_ms": 560, "loop": False, "sfx_tags": ["thunder", "zap", "impact"]},
    "frost": {"impact_type": "ice", "freq_bias": "high", "duration_ms": 460, "loop": False, "sfx_tags": ["ice", "freeze", "crystal"]},
    "heal": {"impact_type": "chime", "freq_bias": "high", "duration_ms": 650, "loop": False, "sfx_tags": ["heal", "chime", "buff"]},
    "portal": {"impact_type": "whoosh", "freq_bias": "low_mid", "duration_ms": 700, "loop": False, "sfx_tags": ["portal", "magic", "warp"]},
    "coin": {"impact_type": "pickup", "freq_bias": "high", "duration_ms": 280, "loop": False, "sfx_tags": ["coin", "pickup", "reward"]},
    "poison": {"impact_type": "gas", "freq_bias": "low_mid", "duration_ms": 720, "loop": True, "sfx_tags": ["poison", "bubble", "hiss"]},
    "combo": {"impact_type": "ui_tick", "freq_bias": "mid", "duration_ms": 190, "loop": False, "sfx_tags": ["combo", "tick", "counter"]},
    "dash": {"impact_type": "dash_whoosh", "freq_bias": "mid_high", "duration_ms": 260, "loop": False, "sfx_tags": ["dash", "whoosh", "afterimage"]},
    "dodge": {"impact_type": "dodge_whoosh", "freq_bias": "high", "duration_ms": 220, "loop": False, "sfx_tags": ["dodge", "evade", "whoosh"]},
    "jump": {"impact_type": "jump_launch", "freq_bias": "mid", "duration_ms": 240, "loop": False, "sfx_tags": ["jump", "launch", "bounce"]},
    "grapple": {"impact_type": "grapple_hook", "freq_bias": "mid", "duration_ms": 320, "loop": False, "sfx_tags": ["grapple", "hook", "chain"]},
    "teleport": {"impact_type": "teleport_warp", "freq_bias": "high_mid", "duration_ms": 360, "loop": False, "sfx_tags": ["teleport", "warp", "sparkle"]},
    "rift": {"impact_type": "rift_open", "freq_bias": "low_high", "duration_ms": 520, "loop": False, "sfx_tags": ["rift", "void", "tear"]},
    "scene": {"impact_type": "scene_swell", "freq_bias": "mid", "duration_ms": 600, "loop": False, "sfx_tags": ["scene", "transition", "swell"]},
    "wipe": {"impact_type": "wipe_sweep", "freq_bias": "mid_high", "duration_ms": 300, "loop": False, "sfx_tags": ["wipe", "sweep", "transition"]},
    "thunderstorm": {"impact_type": "thunderstorm", "freq_bias": "high_low", "duration_ms": 680, "loop": False, "sfx_tags": ["thunder", "storm", "weather"]},
    "sandstorm": {"impact_type": "sandstorm", "freq_bias": "low_mid", "duration_ms": 620, "loop": False, "sfx_tags": ["sand", "storm", "weather"]},
    "blizzard": {"impact_type": "blizzard", "freq_bias": "high", "duration_ms": 660, "loop": False, "sfx_tags": ["snow", "blizzard", "weather"]},
    "rain_loop": {"impact_type": "rain_loop", "freq_bias": "mid_high", "duration_ms": 1200, "loop": True, "sfx_tags": ["rain", "loop", "weather"]},
    "snow_loop": {"impact_type": "snow_loop", "freq_bias": "high", "duration_ms": 1200, "loop": True, "sfx_tags": ["snow", "loop", "weather"]},
    "fog_loop": {"impact_type": "fog_loop", "freq_bias": "low_mid", "duration_ms": 1400, "loop": True, "sfx_tags": ["fog", "loop", "weather"]},
    "sand_loop": {"impact_type": "sand_loop", "freq_bias": "mid", "duration_ms": 1200, "loop": True, "sfx_tags": ["sand", "loop", "weather"]},
    "wind": {"impact_type": "wind_gust", "freq_bias": "mid_high", "duration_ms": 420, "loop": False, "sfx_tags": ["wind", "gust", "weather"]},
    "rain_splash": {"impact_type": "rain_splash", "freq_bias": "high", "duration_ms": 200, "loop": False, "sfx_tags": ["rain", "splash", "weather"]},
    "hail": {"impact_type": "hail_impact", "freq_bias": "high_mid", "duration_ms": 240, "loop": False, "sfx_tags": ["hail", "impact", "weather"]},
    "lava_eruption": {"impact_type": "lava_eruption", "freq_bias": "low", "duration_ms": 720, "loop": False, "sfx_tags": ["lava", "eruption", "fire"]},
    "ice_field": {"impact_type": "ice_field", "freq_bias": "high", "duration_ms": 620, "loop": False, "sfx_tags": ["ice", "frost", "field"]},
    "sand_vortex": {"impact_type": "sand_vortex", "freq_bias": "mid", "duration_ms": 640, "loop": False, "sfx_tags": ["sand", "vortex", "quicksand"]},
    "heat_haze": {"impact_type": "heat_haze", "freq_bias": "low_mid", "duration_ms": 1400, "loop": True, "sfx_tags": ["heat", "haze", "loop"]},
    "cold_aura": {"impact_type": "cold_aura", "freq_bias": "high", "duration_ms": 1400, "loop": True, "sfx_tags": ["cold", "frost", "loop"]},
    "sand_whirl": {"impact_type": "sand_whirl", "freq_bias": "mid", "duration_ms": 1300, "loop": True, "sfx_tags": ["sand", "whirl", "loop"]},
    "lava_bubble": {"impact_type": "lava_bubble", "freq_bias": "low", "duration_ms": 280, "loop": False, "sfx_tags": ["lava", "bubble", "pop"]},
    "ice_shatter": {"impact_type": "ice_shatter", "freq_bias": "high", "duration_ms": 300, "loop": False, "sfx_tags": ["ice", "shatter", "crack"]},
    "quicksand_grip": {"impact_type": "quicksand_grip", "freq_bias": "low_mid", "duration_ms": 360, "loop": False, "sfx_tags": ["sand", "grip", "sink"]},
    "gear_spark": {"impact_type": "gear_spark", "freq_bias": "mid_high", "duration_ms": 300, "loop": False, "sfx_tags": ["gear", "mechanism", "spark"]},
    "boss_warning": {"impact_type": "boss_warning", "freq_bias": "low_mid", "duration_ms": 420, "loop": False, "sfx_tags": ["boss", "warning", "telegraph"]},
    "boss_summon": {"impact_type": "boss_summon", "freq_bias": "low_high", "duration_ms": 520, "loop": False, "sfx_tags": ["boss", "summon", "portal"]},
    "boss_slam": {"impact_type": "boss_slam", "freq_bias": "low", "duration_ms": 640, "loop": False, "sfx_tags": ["boss", "slam", "quake"]},
    "boss_beam": {"impact_type": "boss_beam", "freq_bias": "high_mid", "duration_ms": 560, "loop": False, "sfx_tags": ["boss", "beam", "laser"]},
    "boss_phase": {"impact_type": "boss_phase", "freq_bias": "mid_low", "duration_ms": 700, "loop": False, "sfx_tags": ["boss", "phase", "transition"]},
    "boss_enrage": {"impact_type": "boss_enrage", "freq_bias": "low", "duration_ms": 680, "loop": False, "sfx_tags": ["boss", "enrage", "roar"]},
    "boss_enrage_loop": {"impact_type": "boss_enrage_loop", "freq_bias": "low_mid", "duration_ms": 1300, "loop": True, "sfx_tags": ["boss", "enrage", "loop"]},
    "boss_ultimate": {"impact_type": "boss_ultimate", "freq_bias": "mid_low", "duration_ms": 760, "loop": False, "sfx_tags": ["boss", "ultimate", "blast"]},
    "boss_finisher": {"impact_type": "boss_finisher", "freq_bias": "low_high", "duration_ms": 820, "loop": False, "sfx_tags": ["boss", "finisher", "verdict"]},
    "boss_shield": {"impact_type": "boss_shield", "freq_bias": "high_mid", "duration_ms": 520, "loop": False, "sfx_tags": ["boss", "shield", "barrier"]},
    "boss_shield_loop": {"impact_type": "boss_shield_loop", "freq_bias": "mid_high", "duration_ms": 1300, "loop": True, "sfx_tags": ["boss", "shield", "loop"]},
    "status_shield": {"impact_type": "status_shield", "freq_bias": "mid_high", "duration_ms": 420, "loop": False, "sfx_tags": ["status", "shield", "buff"]},
    "status_revive": {"impact_type": "status_revive", "freq_bias": "high", "duration_ms": 640, "loop": False, "sfx_tags": ["status", "revive", "chime"]},
    "status_lifesteal": {"impact_type": "status_lifesteal", "freq_bias": "low_mid", "duration_ms": 520, "loop": False, "sfx_tags": ["status", "lifesteal", "drain"]},
    "status_lifesteal_loop": {"impact_type": "status_lifesteal_loop", "freq_bias": "low_mid", "duration_ms": 1200, "loop": True, "sfx_tags": ["status", "lifesteal", "loop"]},
    "status_stun": {"impact_type": "status_stun", "freq_bias": "high_mid", "duration_ms": 340, "loop": False, "sfx_tags": ["status", "stun", "dizzy"]},
    "status_slow": {"impact_type": "status_slow", "freq_bias": "mid_high", "duration_ms": 360, "loop": False, "sfx_tags": ["status", "slow", "frost"]},
    "status_burn": {"impact_type": "status_burn", "freq_bias": "mid", "duration_ms": 380, "loop": False, "sfx_tags": ["status", "burn", "ignite"]},
    "status_burn_loop": {"impact_type": "status_burn_loop", "freq_bias": "mid", "duration_ms": 1200, "loop": True, "sfx_tags": ["status", "burn", "loop"]},
    "status_expire": {"impact_type": "status_expire", "freq_bias": "high", "duration_ms": 300, "loop": False, "sfx_tags": ["status", "cleanse", "expire"]},
    "support_heal": {"impact_type": "support_heal", "freq_bias": "high", "duration_ms": 620, "loop": False, "sfx_tags": ["ally", "heal", "bloom"]},
    "support_heal_tick": {"impact_type": "support_heal_tick", "freq_bias": "high", "duration_ms": 280, "loop": False, "sfx_tags": ["ally", "heal", "tick"]},
    "support_heal_loop": {"impact_type": "support_heal_loop", "freq_bias": "high", "duration_ms": 1300, "loop": True, "sfx_tags": ["ally", "heal", "loop"]},
    "support_buff": {"impact_type": "support_buff", "freq_bias": "mid_high", "duration_ms": 600, "loop": False, "sfx_tags": ["ally", "support", "chorus"]},
    "support_buff_loop": {"impact_type": "support_buff_loop", "freq_bias": "mid_high", "duration_ms": 1300, "loop": True, "sfx_tags": ["ally", "support", "loop"]},
    "summon_guardian": {"impact_type": "summon_guardian", "freq_bias": "low_high", "duration_ms": 560, "loop": False, "sfx_tags": ["ally", "summon", "guardian"]},
    "summon_appear": {"impact_type": "summon_appear", "freq_bias": "low_high", "duration_ms": 480, "loop": False, "sfx_tags": ["ally", "summon", "appear"]},
    "summon_presence_loop": {"impact_type": "summon_presence_loop", "freq_bias": "mid", "duration_ms": 1300, "loop": True, "sfx_tags": ["ally", "summon", "loop"]},
    "summon_dismiss": {"impact_type": "summon_dismiss", "freq_bias": "mid_high", "duration_ms": 320, "loop": False, "sfx_tags": ["ally", "summon", "dismiss"]},
    "combo_link": {"impact_type": "combo_link", "freq_bias": "high_mid", "duration_ms": 360, "loop": False, "sfx_tags": ["ally", "combo", "link"]},
    "ui_skill_unlock": {"impact_type": "ui_skill_unlock", "freq_bias": "high_mid", "duration_ms": 560, "loop": False, "sfx_tags": ["ui", "skill", "unlock"]},
    "ui_equip_forge": {"impact_type": "ui_equip_forge", "freq_bias": "mid", "duration_ms": 480, "loop": False, "sfx_tags": ["ui", "equip", "forge"]},
    "ui_inventory_upgrade": {"impact_type": "ui_inventory_upgrade", "freq_bias": "mid_high", "duration_ms": 520, "loop": False, "sfx_tags": ["ui", "inventory", "upgrade"]},
    "ui_node_activate": {"impact_type": "ui_node_activate", "freq_bias": "high", "duration_ms": 300, "loop": False, "sfx_tags": ["ui", "skill", "activate"]},
    "ui_node_ready": {"impact_type": "ui_node_ready", "freq_bias": "high_mid", "duration_ms": 1200, "loop": True, "sfx_tags": ["ui", "skill", "ready", "loop"]},
    "ui_equip_flash": {"impact_type": "ui_equip_flash", "freq_bias": "mid_high", "duration_ms": 280, "loop": False, "sfx_tags": ["ui", "equip", "flash"]},
    "ui_set_bonus": {"impact_type": "ui_set_bonus", "freq_bias": "mid_high", "duration_ms": 380, "loop": False, "sfx_tags": ["ui", "equip", "set", "link"]},
    "ui_item_glow": {"impact_type": "ui_item_glow", "freq_bias": "high", "duration_ms": 1200, "loop": True, "sfx_tags": ["ui", "item", "glow", "loop"]},
    "ui_inventory_full": {"impact_type": "ui_inventory_full", "freq_bias": "low_mid", "duration_ms": 320, "loop": False, "sfx_tags": ["ui", "inventory", "full", "warn"]},
    "ui_item_merge": {"impact_type": "ui_item_merge", "freq_bias": "high_mid", "duration_ms": 300, "loop": False, "sfx_tags": ["ui", "item", "merge"]},
    "explore_chest": {"impact_type": "explore_chest", "freq_bias": "high_mid", "duration_ms": 620, "loop": False, "sfx_tags": ["explore", "chest", "open"]},
    "explore_chest_lock": {"impact_type": "explore_chest_lock", "freq_bias": "high", "duration_ms": 260, "loop": False, "sfx_tags": ["explore", "chest", "lock"]},
    "explore_trap": {"impact_type": "explore_trap", "freq_bias": "low", "duration_ms": 600, "loop": False, "sfx_tags": ["explore", "trap", "spike"]},
    "explore_trap_warning": {"impact_type": "explore_trap_warning", "freq_bias": "low_mid", "duration_ms": 1200, "loop": True, "sfx_tags": ["explore", "trap", "warning", "loop"]},
    "explore_mechanism": {"impact_type": "explore_mechanism", "freq_bias": "mid_high", "duration_ms": 520, "loop": False, "sfx_tags": ["explore", "mechanism", "unlock"]},
    "explore_mechanism_off": {"impact_type": "explore_mechanism_off", "freq_bias": "mid", "duration_ms": 340, "loop": False, "sfx_tags": ["explore", "mechanism", "off"]},
    "explore_mechanism_on": {"impact_type": "explore_mechanism_on", "freq_bias": "mid_high", "duration_ms": 420, "loop": False, "sfx_tags": ["explore", "mechanism", "on"]},
    "explore_trap_snap": {"impact_type": "explore_trap_snap", "freq_bias": "low_mid", "duration_ms": 280, "loop": False, "sfx_tags": ["explore", "trap", "snap"]},
    "explore_interact_highlight": {"impact_type": "explore_interact_highlight", "freq_bias": "mid_high", "duration_ms": 1300, "loop": True, "sfx_tags": ["explore", "interact", "highlight", "loop"]},
    "explore_discovery_ping": {"impact_type": "explore_discovery_ping", "freq_bias": "high", "duration_ms": 280, "loop": False, "sfx_tags": ["explore", "discovery", "ping"]},
    "settle_clear": {"impact_type": "settle_clear", "freq_bias": "mid_high", "duration_ms": 760, "loop": False, "sfx_tags": ["settle", "clear", "stamp"]},
    "settle_mission": {"impact_type": "settle_mission", "freq_bias": "high_mid", "duration_ms": 680, "loop": False, "sfx_tags": ["settle", "mission", "complete"]},
    "reward_reveal": {"impact_type": "reward_reveal", "freq_bias": "high_mid", "duration_ms": 640, "loop": False, "sfx_tags": ["settle", "reward", "reveal"]},
    "settle_star": {"impact_type": "settle_star", "freq_bias": "high", "duration_ms": 280, "loop": False, "sfx_tags": ["settle", "star", "pop"]},
    "settle_loop": {"impact_type": "settle_loop", "freq_bias": "high", "duration_ms": 1300, "loop": True, "sfx_tags": ["settle", "glow", "loop"]},
    "reward_pop": {"impact_type": "reward_pop", "freq_bias": "high", "duration_ms": 300, "loop": False, "sfx_tags": ["settle", "reward", "pop"]},
    "reward_loop": {"impact_type": "reward_loop", "freq_bias": "mid", "duration_ms": 1300, "loop": True, "sfx_tags": ["settle", "reward", "float", "loop"]},
    "mission_tick": {"impact_type": "mission_tick", "freq_bias": "mid", "duration_ms": 260, "loop": False, "sfx_tags": ["settle", "mission", "tick"]},
    "mission_stamp": {"impact_type": "mission_stamp", "freq_bias": "mid_high", "duration_ms": 300, "loop": False, "sfx_tags": ["settle", "mission", "stamp"]},
    "next_stage": {"impact_type": "next_stage", "freq_bias": "mid", "duration_ms": 620, "loop": False, "sfx_tags": ["settle", "transition", "next_stage"]},
    "reaction_overload": {"impact_type": "reaction_overload", "freq_bias": "low_high", "duration_ms": 720, "loop": False, "sfx_tags": ["reaction", "overload", "fire", "thunder"]},
    "reaction_superconduct": {"impact_type": "reaction_superconduct", "freq_bias": "high_mid", "duration_ms": 680, "loop": False, "sfx_tags": ["reaction", "superconduct", "ice", "thunder"]},
    "reaction_resonance": {"impact_type": "reaction_resonance", "freq_bias": "mid_low", "duration_ms": 760, "loop": False, "sfx_tags": ["reaction", "resonance", "endgame"]},
    "reaction_chain": {"impact_type": "reaction_chain", "freq_bias": "high_mid", "duration_ms": 320, "loop": False, "sfx_tags": ["reaction", "chain", "lightning"]},
    "reaction_steam": {"impact_type": "reaction_steam", "freq_bias": "mid", "duration_ms": 420, "loop": False, "sfx_tags": ["reaction", "steam", "burst"]},
    "reaction_melt": {"impact_type": "reaction_melt", "freq_bias": "high", "duration_ms": 360, "loop": False, "sfx_tags": ["reaction", "melt", "shard"]},
    "endgame_transition": {"impact_type": "endgame_transition", "freq_bias": "mid_low", "duration_ms": 720, "loop": False, "sfx_tags": ["endgame", "transition", "arena"]},
    "endgame_portal": {"impact_type": "endgame_portal", "freq_bias": "high_mid", "duration_ms": 640, "loop": False, "sfx_tags": ["endgame", "portal", "shift"]},
    "endgame_blink": {"impact_type": "endgame_blink", "freq_bias": "mid_high", "duration_ms": 300, "loop": False, "sfx_tags": ["endgame", "blink", "dash"]},
    "endgame_guard": {"impact_type": "endgame_guard", "freq_bias": "low_mid", "duration_ms": 440, "loop": False, "sfx_tags": ["endgame", "guard", "crack"]},
}

GENRE_DEFAULT = ["fantasy", "action"]


# ------------------------------------------------------------------ 小型构造器
def _glow(radius, intensity=0.5, role="hot", falloff="quad", pulse="steady"):
    return {"type": "glow", "radius": radius, "falloff": falloff, "intensity": intensity, "pulse": pulse, "role": role}


def _flash(shape="circle", radius=8, intensity=0.9, role="core", ease="ease_out_quad"):
    return {"type": "flash", "shape": shape, "radius": radius, "intensity": intensity, "role": role, "ease": ease}


def _shockwave(radius, thickness, role="edge", aspect=1.0, ease="ease_out_quad", rotation=0):
    return {"type": "shockwave", "radius": radius, "thickness": thickness, "aspect": aspect, "rotation": rotation, "ease": ease, "role": role}


def _star(rays=8, inner=2, outer=16, rotation=22.5, taper=0.7, role="core"):
    return {"type": "impact_star", "rays": rays, "inner_radius": inner, "outer_radius": outer, "rotation": rotation, "taper": taper, "role": role}


def _spark(count, speed, angle=0, spread=360, length=(3, 1), life=(4, 8), gravity=40, role="spark"):
    return {
        "type": "spark", "count": count, "speed": list(speed), "angle": angle, "spread": spread,
        "length": list(length), "life": list(life), "gravity": gravity, "role": role,
    }


def _burst(count, speed, angle=0, spread=360, life=(6, 10), size=(2, 1), shape="streak", role="hot", spark_role=None, gravity=0, drag=1.2):
    out = {
        "type": "particle_burst", "count": count, "speed": list(speed), "angle": angle, "spread": spread,
        "gravity": gravity, "drag": drag, "life": list(life), "size": list(size), "shape": shape, "role": role,
    }
    if spark_role:
        out["spark_role"] = spark_role
    return out


def _debris(count, shape="px2", speed=(15, 35), angle=0, spread=360, gravity=80, drag=1.2, life=(8, 12), spin=True, role="dark"):
    return {
        "type": "debris", "count": count, "shape": shape, "speed": list(speed), "angle": angle, "spread": spread,
        "gravity": gravity, "drag": drag, "life": list(life), "spin": spin, "role": role,
    }


def _hit_star(count=3, radius=(4, 8), size=1, spin=20, squash=0.55, phase=0, role="spark"):
    return {"type": "hit_star", "count": count, "radius": list(radius), "size": size, "spin": spin, "squash": squash, "phase": phase, "role": role}


def _hit_arc(radius=(6, 18), thickness=(4, 1), arc=120, rotation=0, taper=0.7, role="hot"):
    return {"type": "hit_arc", "radius": list(radius), "thickness": list(thickness), "arc": arc, "rotation": rotation, "taper": taper, "ease": "ease_out_quad", "role": role}


def _beam(length, width=(5, 2), taper=0.4, sweep=0, pulse="steady", flicker=2, origin=(2, 0), angle=0, core_role="core", glow_role="glow"):
    return {
        "type": "beam", "origin": {"x": origin[0], "y": origin[1]}, "angle": angle, "length": length,
        "width": list(width), "taper": taper, "sweep": sweep, "pulse": pulse, "flicker": flicker,
        "core_role": core_role, "glow_role": glow_role,
    }


def _lightning(frm=(0, -26), to=(0, 0), disp=6, branches=2, branch_len=6, width=2, flicker=2, core_role="core", glow_role="glow"):
    return {
        "type": "lightning", "from": {"x": frm[0], "y": frm[1]}, "to": {"x": to[0], "y": to[1]},
        "displacement": disp, "branches": branches, "branch_length": branch_len, "width": width,
        "flicker": flicker, "core_role": core_role, "glow_role": glow_role,
    }


def _combo_number(value=12, pixel_size=2, scale_from=1.45, scale_to=1.0, pop_frames=3, tracking=1, jitter=1.5, role="core", shadow_role="outline"):
    return {
        "type": "combo_number", "value": value, "pixel_size": pixel_size, "scale_from": scale_from,
        "scale_to": scale_to, "pop_frames": pop_frames, "tracking": tracking, "jitter": jitter,
        "role": role, "shadow_role": shadow_role,
    }


def _L(lid, at, origin, duration, blend, atom, opacity=None, angle_deg=None, role_map=None, part=None):
    layer: dict[str, Any] = {"id": lid, "at": at, "origin": origin, "duration": duration, "blend": blend, "atom": atom}
    if opacity is not None:
        layer["opacity"] = opacity
    if angle_deg is not None:
        layer["angle_deg"] = angle_deg
    if role_map:
        layer["role_map"] = role_map
    if part:
        layer["part"] = part
    return layer


def _vfx_slots(palette, power=0.6, size=1.0, direction=0.0, extra=None):
    slots = {
        "palette": {"type": "palette", "default": palette, "intent": "元素/情绪色板"},
        "direction_deg": {"type": "number", "default": direction, "min": -180, "max": 180, "intent": "方向（0=右，顺时针）"},
        "power": {"type": "number", "default": power, "min": 0, "max": 1, "intent": "威力/强度：控制尺寸/数量/亮度"},
        "size": {"type": "number", "default": size, "min": 0.5, "max": 2.0, "intent": "整体尺寸倍率"},
        "seed": {"type": "integer", "default": 0, "min": 0, "max": 2147483647, "intent": "随机种子（确定性）"},
    }
    if extra:
        slots.update(extra)
    return slots


def _vfx_hints(cfg, body, hitstop=0, shake=0, extra=None):
    hints: dict[str, Any] = {
        "body": body,
        "hitstop_ms": hitstop,
        "screen_shake_px": shake,
        "flash_max_per_second": 3,
        "skill_tags": list(cfg["skill_tags"]),
        "use_cases": list(cfg["use_cases"]),
        "genre": list(cfg.get("genre") or GENRE_DEFAULT),
        "phase": list(cfg["phase"]),
        "audio_hints": dict(cfg.get("audio_hints") or AUDIO_CODES[cfg["category"]]),
        "source_asset_id": cfg.get("source_asset_id", ""),
        "reskin_supported": bool(cfg.get("reskin_supported", True)),
        "local_asset_slot": cfg.get("local_asset_slot", ""),
    }
    if cfg.get("ownership"):
        hints["ownership"] = cfg["ownership"]
    if extra:
        hints.update(extra)
    return hints


def _vfx_recipe(cfg, *, layers, events, derived=None, anchors=None, slots_extra=None, template_extra=None, pattern=None, width=64, height=64, pivot=None):
    pivot = pivot or {"x": width // 2, "y": height // 2}
    anchors = anchors or {"origin": dict(pivot), "target": dict(pivot)}
    template: dict[str, Any] = {
        "kind": cfg["kind"],
        "canvas": {"width": width, "height": height},
        "timing": ({"fps": 24, "frames": int(cfg["frames"]), "loop": True} if cfg.get("loop") else {"fps": 24, "frames": int(cfg["frames"])}),
        "pivot": dict(pivot),
        "anchors": anchors,
        "palette": "${palette}",
        "seed": "${seed}",
        "engine_hints": _vfx_hints(cfg, cfg["body"], cfg.get("hitstop", 0), cfg.get("shake", 0)),
        "events": events,
        "layers": layers,
    }
    if cfg.get("element"):
        template["element"] = cfg["element"]
    if pattern:
        template["pattern"] = pattern
    if template_extra:
        template.update(template_extra)
    tags = list(dict.fromkeys(list(cfg.get("tags", [])) + ["factory_v1"] + [f"skill:{s}" for s in cfg["skill_tags"]]))
    recipe = {
        "id": cfg["id"],
        "name": cfg["name"],
        "kind": cfg["kind"],
        "domain": "vfx",
        "recipe_version": 1,
        "intent": list(dict.fromkeys(list(cfg.get("intent", [])) + list(cfg["use_cases"]))),
        "tags": tags,
        "description": cfg["description"],
        "slots": _vfx_slots(cfg["palette"], cfg.get("power", 0.6), cfg.get("size", 1.0), cfg.get("direction", 0.0), slots_extra),
        "derived": derived or {},
        "template": template,
    }
    if pattern:
        recipe["pattern"] = pattern
    return recipe


# ------------------------------------------------------------------ VFX 标准模板（10 类）
def build_explosion_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    fade = impact + 8
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 3},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "flash_r": "round(lerp(8, 11, power) * min(size, 1.1))",
        "ring_r": "round(lerp(17, 22, power) * min(size, 1.05))",
        "particle_count": "round(lerp(14, 20, power))",
        "debris_count": "round(lerp(4, 7, power))",
    }
    layers = [
        _L("windup_glow", 0, "target", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.25], [3, 0.6], [impact, 0.35]]),
        _L("core_flash", "impact", "target", 3, "add", _flash("circle", "${flash_r}", 0.9, "core")),
        _L("ring", "impact", "target", 12, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.85)),
        _L("ring_inner", {"cue": "impact", "offset": 1}, "target", 10, "add", _shockwave([2, "${ring_r}"], [2, 1], "hot", 0.95)),
        _L("star", "impact", "target", 7, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("burst", "impact", "target", 12, "add", _burst("${particle_count}", (25, 55), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark"), angle_deg="${direction_deg}"),
        _L("debris", "impact", "target", 14, "normal", _debris("${debris_count}", "px2", (15, 35), 0, 360, 80, 1.2, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("smoke", {"cue": "fade_start", "offset": -2}, "target", min(10, f - (fade - 2)), "normal", _debris(5, "px3", (6, 16), -90, 140, -6, 1.4, (6, 9), False, "dark"), role_map={"dark": "smoke"}),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_hit_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    fade = f - 8
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 3},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "star_r": "round(lerp(12, 16, power) * min(size, 1.1))",
        "ring_r": "round(lerp(16, 20, power) * min(size, 1.05))",
        "spark_count": "round(lerp(12, 18, power))",
        "debris_count": "round(lerp(4, 7, power))",
    }
    layers = [
        _L("windup_glow", 0, "target", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.25], [3, 0.55], [impact, 0.3]]),
        _L("slash_arc", "impact", "target", 5, "add", _hit_arc((6, 18), (4, 1), 120, 0, 0.7, "hot"), angle_deg="${direction_deg}"),
        _L("core_flash", "impact", "target", 2, "add", _flash("circle", 8, 0.85, "core")),
        _L("star", "impact", "target", 5, "add", _star(6, 2, "${star_r}", 30, 0.7, "core")),
        _L("impact_ring", "impact", "target", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.9)),
        _L("sparks", "impact", "target", 10, "add", _spark("${spark_count}", (25, 55), 0, 120, (4, 1), (4, 9), 50, "spark"), angle_deg="${direction_deg}"),
        _L("debris", "impact", "target", 12, "normal", _debris("${debris_count}", "px2", (15, 35), 0, 140, 80, 1.2, (6, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("smoke", {"cue": "fade_start", "offset": -2}, "target", 10, "normal", _debris(4, "px3", (6, 14), -90, 140, -6, 1.4, (7, 10), False, "dark"), angle_deg="${direction_deg}", role_map={"dark": "smoke"}),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_laser_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 6
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": impact},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "beam_len": "round(lerp(34, 40, power) * min(size, 1.05))",
        "beam_w": "round(lerp(3, 5, power))",
        "spark_count": "round(lerp(10, 15, power))",
    }
    sweep = int(cfg.get("sweep", 0))
    layers = [
        _L("charge_glow", 0, "origin", 6, "add", _glow(9, 0.75, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.25], [3, 0.85], [5, 0.35]]),
        _L("charge_core", 0, "origin", 6, "add", _glow(4.5, 0.95, "core"), opacity=[[0, 0.3], [3, 0.95], [5, 0.4]]),
        _L("beam", "release", "origin", 12, "add", _beam("${beam_len}", ("${beam_w}", 2), 0.4, sweep, "steady", 2, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("muzzle_flash", "impact", "origin", 3, "add", _flash("circle", 7, 0.9, "core")),
        _L("muzzle_star", "impact", "origin", 5, "add", _star(6, 1, 10, 15, 0.7, "core")),
        _L("ring", "release", "origin", 8, "normal", _shockwave([2, 12], [2, 1], "edge", 1.0)),
        _L("sparks", "release", "origin", 14, "add", _spark("${spark_count}", (25, 50), 0, 30, (4, 1), (8, 14), 0, "hot"), angle_deg="${direction_deg}"),
        _L("afterglow", "release", "origin", f - impact, "add", _glow(8, 0.55, "hot"), opacity=[[0, 0.45], [8, 0.3], [f - impact - 1, 0.2]]),
    ]
    anchors = {"origin": {"x": 16, "y": 32}, "target": {"x": 52, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_lightning_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 9
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "disp": "round(lerp(4, 7, power))",
        "star_r": "round(lerp(13, 17, power) * min(size, 1.05))",
        "ring_r": "round(lerp(15, 19, power) * min(size, 1.05))",
        "spark_count": "round(lerp(10, 16, power))",
        "debris_count": "round(lerp(4, 6, power))",
    }
    layers = [
        _L("windup_glow", 0, "target", impact + 1, "add", _glow(5, 0.5, "hot"), opacity=[[0, 0.25], [2, 0.65], [impact, 0.3]]),
        _L("bolt", "impact", "target", 9, "add", _lightning((0, -26), (0, 0), "${disp}", 2, 6, 2, 2, "core", "glow"), angle_deg="${direction_deg}"),
        _L("bolt2", {"cue": "impact", "offset": 1}, "target", 7, "add", _lightning((0, -22), (0, -3), "${disp}", 1, 5, 1, 2, "hot", "glow"), opacity=[[0, 1.0], [2, 0.65], [6, 0.2]], angle_deg="${direction_deg}"),
        _L("flash", "impact", "target", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("glow", "impact", "target", 10, "add", _glow(11, 0.55, "hot"), opacity=[[0, 0.8], [4, 0.5], [9, 0.2]]),
        _L("star", "impact", "target", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("ring", "impact", "target", 10, "normal", _shockwave([3, "${ring_r}"], [2, 1], "edge", 0.9)),
        _L("sparks", "impact", "target", 10, "add", _spark("${spark_count}", (20, 45), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("debris", "impact", "target", 12, "normal", _debris("${debris_count}", "px2", (10, 25), 0, 360, 80, 1.2, (6, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.4], [8, 0.3], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 34}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_frost_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 8
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 1},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(17, 21, power) * min(size, 1.05))",
        "shard_count": "round(lerp(3, 5, power))",
        "spark_count": "round(lerp(6, 10, power))",
    }
    layers = [
        _L("windup_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.25], [2, 0.6], [impact, 0.35]]),
        _L("core_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.85, "core")),
        _L("ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("ring_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, "${ring_r}"], [2, 1], "hot", 0.95)),
        _L("shards", "impact", "origin", 8, "normal", _hit_star("${shard_count}", (4, 8), 2, 20, 0.55, 0, "spark")),
        _L("sparks", "impact", "origin", 8, "add", _spark("${spark_count}", (20, 45), 0, 360, (3, 1), (4, 7), 20, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.5], [8, 0.35], [f - impact - 1, 0.22]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_heal_std(cfg):
    f = int(cfg["frames"])
    release = 5
    fade = f - 9
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": release},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "aura_r": "round(lerp(8, 11, power) * min(size, 1.1))",
        "ring_r": "round(lerp(13, 17, power) * min(size, 1.05))",
        "mote_count": "round(lerp(6, 10, power))",
        "star_count": "round(lerp(2, 4, power))",
    }
    layers = [
        _L("aura", 0, "origin", f, "add", _glow("${aura_r}", 0.6, "hot"), opacity=[[0, 0.3], [4, 0.55], [12, 0.45], [f - 1, 0.25]]),
        _L("core_flash", "release", "origin", 3, "add", _flash("star", 7, 0.75, "core")),
        _L("bloom_ring", "release", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("stars", "release", "origin", 8, "normal", _hit_star("${star_count}", (4, 8), 1, 18, 0.55, 0, "spark")),
        _L("motes", "release", "origin", 14, "add", _burst("${mote_count}", (8, 18), -90, 130, (10, 14), (2, 1), "dot", "spark", None, -8, 1.2)),
        _L("afterglow", "release", "origin", f - release, "add", _glow(9, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.4], [f - release - 1, 0.25]]),
    ]
    anchors = {"origin": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_portal_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 10
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(17, 21, power) * min(size, 1.05))",
        "core_r": "round(lerp(7, 10, power) * min(size, 1.1))",
        "wisp_count": "round(lerp(5, 8, power))",
        "star_count": "round(lerp(3, 4, power))",
    }
    layers = [
        _L("windup_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("outer_ring", "release", "origin", 16, "normal", _shockwave([5, "${ring_r}"], [3, 2], "edge", 1.0)),
        _L("inner_ring", "impact", "origin", 12, "add", _shockwave([3, 12], [2, 1], "hot", 1.0)),
        _L("core", "impact", "origin", f - impact, "add", _glow("${core_r}", 0.65, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.45], [6, 0.65], [12, 0.45], [f - impact - 1, 0.25]]),
        _L("rune_stars", "impact", "origin", 10, "normal", _hit_star("${star_count}", (5, 9), 1, 18, 0.5, 0, "spark")),
        _L("wisps", "release", "origin", 14, "add", _burst("${wisp_count}", (6, 16), -90, 140, (10, 14), (2, 1), "dot", "spark", None, -6, 1.4)),
        _L("afterglow", "release", "origin", f - 2, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.4], [8, 0.5], [15, 0.35], [f - 3, 0.22]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_coin_std(cfg):
    f = int(cfg["frames"])
    impact = 2
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 1},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(11, 14, power) * min(size, 1.1))",
        "glow_r": "round(lerp(6, 9, power) * min(size, 1.1))",
        "spark_count": "round(lerp(6, 10, power))",
        "star_count": "round(lerp(2, 4, power))",
    }
    layers = [
        _L("windup_glint", 0, "origin", impact + 1, "add", _glow(4, 0.5, "hot"), opacity=[[0, 0.25], [1, 0.75], [impact, 0.35]]),
        _L("flash", "impact", "origin", 2, "add", _flash("star", 6, 0.8, "core")),
        _L("ring", "impact", "origin", 8, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("sparks", "impact", "origin", 8, "add", _spark("${spark_count}", (20, 40), 0, 360, (3, 1), (3, 7), 40, "spark")),
        _L("coin_stars", "impact", "origin", 9, "normal", _hit_star("${star_count}", (4, 8), 1, 24, 0.5, 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow("${glow_r}", 0.55, "hot"), opacity=[[0, 0.45], [5, 0.35], [f - impact - 1, 0.2]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pattern=cfg.get("pattern"))


def build_poison_std(cfg):
    f = int(cfg["frames"])
    impact = 2
    fade = f - 9
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 1},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "cloud_r": "round(lerp(12, 15, power) * min(size, 1.05))",
        "bubble_count": "round(lerp(6, 9, power))",
        "spore_count": "round(lerp(5, 8, power))",
        "drip_count": "round(lerp(4, 6, power))",
    }
    layers = [
        _L("windup_glow", 0, "origin", impact + 1, "add", _glow(6, 0.4, "hot"), opacity=[[0, 0.2], [1, 0.55], [impact, 0.35]]),
        _L("cloud", "impact", "origin", f - impact, "normal", _burst(12, (6, 14), -90, 140, (16, 22), (3, 2), "dot", "smoke", None, -3, 1.3)),
        _L("bubbles", "release", "origin", f - 1, "add", _burst("${bubble_count}", (5, 12), -90, 160, (10, 16), (2, 1), "dot", "spark", None, -3, 1.5)),
        _L("cloud_glow", "impact", "origin", f - impact, "add", _glow("${cloud_r}", 0.5, "hot"), opacity=[[0, 0.35], [6, 0.5], [14, 0.38], [f - impact - 1, 0.22]]),
        _L("drips", "impact", "origin", 12, "normal", _debris("${drip_count}", "px2", (6, 14), 90, 80, 40, 1.0, (8, 12), False, "dark"), role_map={"dark": "edge"}),
        _L("spores", "release", "origin", 12, "add", _spark("${spore_count}", (8, 20), 0, 360, (2, 1), (4, 9), -2, "spark")),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_combo_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 6
    events = [
        {"name": "tick", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "glow_r": "round(lerp(14, 18, power) * min(size, 1.05))",
        "plate_r": "round(lerp(19, 23, power) * min(size, 1.0))",
        "spark_count": "round(lerp(8, 12, power))",
        "star_r": "round(lerp(14, 17, power) * min(size, 1.05))",
    }
    value = int(cfg.get("combo_value", 12))
    layers = [
        _L("plate_glow", "tick", "plate", 4, "add", _glow("${glow_r}", 0.75, "hot"), opacity=[[0, 0.8], [2, 0.6], [3, 0.2]]),
        _L("plate", "impact", "plate", f - impact, "normal", _flash("rect", "${plate_r}", 0.85, "outline")),
        _L("plate_hold", "impact", "plate", f - impact, "normal", _glow("${glow_r}", 0.8, "outline"), opacity=[[0, 0.5], [5, 0.45], [f - impact - 1, 0.3]]),
        _L("plate_ring", "impact", "plate", 8, "add", _shockwave([6, 18], [3, 1], "edge", 0.6)),
        _L("flash_burst", "release", "origin", 3, "add", _flash("star", "${star_r}", 0.9, "hot")),
        _L("impact_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 0, 0.65, "hot")),
        _L("sparks", "release", "origin", 8, "add", _spark("${spark_count}", (20, 40), 0, 360, (3, 1), (3, 6), 30, "spark")),
        _L("digits", "impact", "origin", f - impact, "normal", _combo_number(value, 2, 1.45, 1.0, 3, 1, 1.5, "core", "outline"), part="digits"),
    ]
    anchors = {"origin": {"x": 36, "y": 24}, "plate": {"x": 36, "y": 24}}
    layers[0]["part"] = "plate"
    layers[1]["part"] = "plate"
    layers[2]["part"] = "plate"
    layers[3]["part"] = "plate"
    layers[4]["part"] = "plate"
    layers[5]["part"] = "plate"
    layers[6]["part"] = "plate"
    template_extra = {
        "export": {"parts": [
            {"name": "plate", "layers": ["plate_glow", "plate", "plate_hold", "plate_ring", "flash_burst", "impact_star", "sparks"]},
            {"name": "digits", "layers": ["digits"]},
        ]}
    }
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=72, height=48, pivot={"x": 36, "y": 24}, template_extra=template_extra, pattern=cfg.get("pattern"))


def build_dash_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 3},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(15, 19, power) * min(size, 1.05))",
        "spark_count": "round(lerp(10, 15, power))",
        "echo_r": "round(lerp(5, 7, power) * min(size, 1.05))",
    }
    layers = [
        _L("windup_glow", 0, "origin", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.55], [impact, 0.35]]),
        _L("speed_lines", "release", "origin", 10, "add", _spark("${spark_count}", (28, 55), 0, 24, (4, 1), (5, 9), 0, "spark"), angle_deg="${direction_deg}"),
        _L("dash_burst", "impact", "origin", 10, "add", _burst(12, (20, 42), 0, 60, (6, 10), (2, 1), "streak", "hot", "spark"), angle_deg="${direction_deg}"),
        _L("shock_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.85)),
        _L("afterimage_echo", "impact", "target", 9, "add", _glow("${echo_r}", 0.5, "hot"), opacity=[[0, 0.55], [4, 0.35], [8, 0.2]]),
        _L("afterimage_star", "impact", "target", 5, "add", _star(6, 1, 8, 0, 0.65, "core")),
        _L("dust_puff", "impact", "origin", 10, "normal", _debris(4, "px2", (8, 18), 180, 70, 40, 1.2, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", f - impact, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.2]]),
    ]
    anchors = {"origin": {"x": 24, "y": 32}, "target": {"x": 44, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_dodge_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 6
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(13, 16, power) * min(size, 1.05))",
        "echo_r": "round(lerp(5, 7, power) * min(size, 1.05))",
        "spark_count": "round(lerp(7, 10, power))",
    }
    layers = [
        _L("pre_glint", 0, "origin", impact + 1, "add", _glow(4, 0.5, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.35]]),
        _L("vanish_flash", "release", "origin", 3, "add", _flash("star", 6, 0.8, "core")),
        _L("smoke_puff", "release", "origin", 11, "normal", _debris(5, "px2", (8, 20), 180, 70, 20, 1.4, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("blink_ring", "impact", "target", 10, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("blink_flash", "impact", "target", 2, "add", _flash("circle", 6, 0.8, "core")),
        _L("blink_star", "impact", "target", 6, "add", _star(6, 1, 8, 0, 0.65, "core")),
        _L("echo_glow", "impact", "target", 8, "add", _glow("${echo_r}", 0.5, "hot"), opacity=[[0, 0.55], [4, 0.32], [7, 0.18]]),
        _L("evade_sparks", "release", "origin", 9, "add", _spark("${spark_count}", (18, 36), 180, 40, (3, 1), (5, 8), 10, "spark")),
        _L("afterglow", "impact", "target", f - impact, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.3], [f - impact - 1, 0.2]]),
    ]
    anchors = {"origin": {"x": 24, "y": 32}, "target": {"x": 44, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_jump_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 6
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(13, 16, power) * min(size, 1.05))",
        "arc_r": "round(lerp(11, 14, power) * min(size, 1.05))",
        "spark_count": "round(lerp(7, 10, power))",
    }
    layers = [
        _L("pre_crouch", 0, "origin", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("push_flash", "release", "origin", 2, "add", _flash("circle", 6, 0.8, "core")),
        _L("launch_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.8)),
        _L("launch_dust", "release", "origin", 10, "normal", _debris(5, "px2", (8, 16), 0, 360, 30, 1.3, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("rise_streak", "impact", "origin", 8, "add", _spark("${spark_count}", (20, 35), -90, 30, (3, 1), (6, 9), 0, "spark")),
        _L("apex_arc", "impact", "target", 8, "add", _hit_arc(("${arc_r}", "${arc_r}"), (3, 1), 140, 0, 0.7, "hot")),
        _L("apex_glow", "impact", "target", f - impact, "add", _glow(6, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.3], [f - impact - 1, 0.2]]),
        _L("sparkles", "release", "target", 8, "add", _spark(6, (10, 24), 0, 360, (2, 1), (4, 7), 0, "spark")),
    ]
    anchors = {"origin": {"x": 32, "y": 42}, "target": {"x": 32, "y": 18}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_grapple_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 3},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "line_len": "round(lerp(37, 39, power) * min(size, 1.02))",
        "spark_count": "round(lerp(7, 10, power))",
        "star_r": "round(lerp(6, 7, power) * min(size, 1.05))",
    }
    layers = [
        _L("aim_glow", 0, "origin", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("hook_line", "release", "origin", 10, "add", _beam("${line_len}", (3, 1), 0.15, 0, "steady", 2, (0, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("hook_flash", "impact", "target", 2, "add", _flash("circle", 5, 0.85, "core")),
        _L("hook_star", "impact", "target", 5, "add", _star(6, 1, "${star_r}", 0, 0.65, "core")),
        _L("attach_ring", "impact", "target", 8, "normal", _shockwave([2, 10], [2, 1], "edge", 1.0)),
        _L("pull_sparks", "impact", "target", 9, "add", _spark("${spark_count}", (15, 30), 180, 30, (3, 1), (5, 8), 10, "spark")),
        _L("recoil_dust", "impact", "origin", 8, "normal", _debris(4, "px2", (8, 16), 180, 60, 40, 1.2, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", f - impact, "add", _glow(6, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.2]]),
    ]
    anchors = {"origin": {"x": 14, "y": 32}, "target": {"x": 52, "y": 34}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_teleport_std(cfg):
    f = int(cfg["frames"])
    mode = cfg.get("variant", "in")
    impact = 4
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(15, 18, power) * min(size, 1.05))",
        "star_r": "round(lerp(11, 14, power) * min(size, 1.05))",
        "mote_count": "round(lerp(7, 10, power))",
    }
    if mode == "out":
        layers = [
            _L("charge_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.4]]),
            _L("vanish_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.82, "core")),
            _L("collapse_ring", "impact", "origin", 10, "normal", _shockwave(["${ring_r}", 3], [3, 1], "edge", 1.0)),
            _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave(["${ring_r}", 2], [2, 1], "hot", 1.0)),
            _L("warp_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 0, 0.68, "core")),
            _L("collapse_motes", "release", "origin", 10, "add", _burst("${mote_count}", (8, 20), 0, 360, (6, 9), (2, 1), "dot", "hot", "spark")),
            _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.22]]),
        ]
    else:
        layers = [
            _L("warp_charge", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
            _L("arrival_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.82, "core")),
            _L("arrival_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
            _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 13], [2, 1], "hot", 1.0)),
            _L("arrival_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 0, 0.68, "core")),
            _L("arrival_motes", "release", "origin", 11, "add", _burst("${mote_count}", (8, 18), -90, 140, (8, 11), (2, 1), "dot", "hot", "spark", -5, 1.3)),
            _L("sparkles", "impact", "origin", 9, "add", _spark(8, (14, 30), 0, 360, (3, 1), (4, 7), 10, "spark")),
            _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.22]]),
        ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_rift_std(cfg):
    f = int(cfg["frames"])
    mode = cfg.get("variant", "open")
    impact = 4
    fade = f - 8
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "rift_r": "round(lerp(12, 14, power) * min(size, 1.02))",
        "star_r": "round(lerp(7, 9, power) * min(size, 1.05))",
        "spark_count": "round(lerp(8, 12, power))",
    }
    ring = ["${rift_r}", 4] if mode == "collapse" else [4, "${rift_r}"]
    layers = [
        _L("pre_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("rift_ring", "impact", "origin", 12, "normal", _shockwave(ring, [3, 1], "edge", 2.0)),
        _L("rift_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 9] if mode != "collapse" else [10, 3], [2, 1], "hot", 1.9)),
        _L("rift_crack", "release", "origin", 13, "add", _lightning((0, -16), (0, 16), 3, 2, 4, 2, 2, "core", "glow")),
        _L("impact_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("rift_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 0, 0.68, "core")),
        _L("rift_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (16, 32), 0, 360, (3, 1), (5, 8), 20, "spark")),
        _L("rift_motes", "release", "origin", 10, "add", _burst(6, (5, 13), -90, 140, (8, 11), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(9, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 32}, "target": {"x": 24, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=64, pivot={"x": 24, "y": 32}, pattern=cfg.get("pattern"))


def build_scene_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    derived = {
        "ring_r": "round(lerp(17, 20, power) * min(size, 1.03))",
        "star_r": "round(lerp(8, 10, power) * min(size, 1.05))",
        "mote_count": "round(lerp(8, 11, power))",
    }
    layers = [
        _L("pre_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("scene_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("scene_ring", "impact", "origin", 12, "normal", _shockwave([4, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("scene_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 16], [2, 1], "hot", 1.0)),
        _L("scene_star", "impact", "origin", 7, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("scene_motes", "release", "origin", 13, "add", _burst("${mote_count}", (8, 18), -90, 140, (8, 12), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("scene_sparks", "impact", "origin", 10, "add", _spark(10, (16, 34), 0, 360, (3, 1), (5, 8), 15, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [7, 0.34], [f - impact - 1, 0.24]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_wipe_std(cfg):
    f = int(cfg["frames"])
    mode = cfg.get("variant", "band")
    impact = 4
    fade = f - 7
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]
    if mode == "iris":
        width, height, pivot = 64, 48, {"x": 32, "y": 24}
        origin = {"origin": {"x": 32, "y": 24}}
        derived = {"ring_r": "round(lerp(23, 26, power) * min(size, 1.02))", "inner_r": "round(lerp(17, 20, power) * min(size, 1.02))"}
        layers = [
            _L("pre_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
            _L("iris_flash", "impact", "origin", 2, "add", _flash("star", 9, 0.82, "core")),
            _L("iris_ring", "impact", "origin", 11, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.75)),
            _L("iris_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([3, "${inner_r}"], [2, 1], "hot", 0.75)),
            _L("iris_core", "impact", "origin", f - impact, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.34], [f - impact - 1, 0.24]]),
            _L("iris_sparks", "impact", "origin", 8, "add", _spark(10, (16, 32), 0, 360, (3, 1), (4, 7), 10, "spark")),
        ]
    else:
        width, height, pivot = 96, 48, {"x": 48, "y": 24}
        origin = {"origin": {"x": 48, "y": 24}}
        derived = {"ring_r": "round(lerp(40, 42, power) * min(size, 1.0))", "inner_r": "round(lerp(32, 34, power) * min(size, 1.0))"}
        layers = [
            _L("pre_glow", 0, "origin", impact + 1, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
            _L("band_flash", "impact", "origin", 2, "add", _flash("star", 9, 0.82, "core")),
            _L("band_ring", "impact", "origin", 12, "normal", _shockwave([6, "${ring_r}"], [6, 2], "edge", 0.5)),
            _L("band_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([4, "${inner_r}"], [3, 1], "hot", 0.5)),
            _L("band_core", "impact", "origin", f - impact, "add", _glow(15, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.34], [f - impact - 1, 0.24]]),
            _L("band_sparks", "impact", "origin", 9, "add", _spark(12, (20, 40), 0, 30, (4, 1), (6, 10), 0, "spark")),
            _L("band_motes", "release", "origin", 11, "add", _burst(8, (6, 14), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=origin, width=width, height=height, pivot=pivot, pattern=cfg.get("pattern"))


def build_hero_thunderstorm(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("storm_cloud_glow", 0, "target", 7, "add", _glow(12, 0.48, "hot"), opacity=[[0, 0.42], [3, 0.68], [5, 0.95], [6, 0.45]]),
        _L("charge_core", 1, "target", 6, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("rain_veil", 2, "origin", 16, "add", _burst(16, (24, 42), 90, 20, (8, 12), (2, 1), "streak", "hot", "spark", 120, 0.8)),
        _L("bolt_primary", "impact", "target", 10, "add", _lightning((0, -26), (0, 0), 6, 3, 6, 2, 2, "core", "glow")),
        _L("bolt_fork", {"cue": "impact", "offset": 1}, "target", 8, "add", _lightning((0, -22), (0, -4), 5, 2, 5, 1, 2, "hot", "glow"), opacity=[[0, 1.0], [2, 0.7], [7, 0.22]]),
        _L("impact_flash", "impact", "target", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("storm_glow", "impact", "target", 12, "add", _glow(10, 0.55, "hot"), opacity=[[0, 0.8], [5, 0.5], [11, 0.22]]),
        _L("impact_star", "impact", "target", 6, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("shock_ring", "impact", "target", 11, "normal", _shockwave([3, 18], [2, 1], "edge", 0.9)),
        _L("arc_sparks", "impact", "target", 11, "add", _spark(16, (20, 44), 0, 360, (3, 1), (4, 9), 40, "spark")),
        _L("storm_debris", "impact", "target", 13, "normal", _debris(6, "px2", (10, 24), 0, 360, 70, 1.2, (7, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 18, "add", _glow(10, 0.55, "hot"), opacity=[[0, 0.46], [8, 0.36], [16, 0.3], [17, 0.24]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 34}})


def build_hero_sandstorm(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_dust_glow", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("sand_blast_ring", "impact", "origin", 12, "normal", _shockwave([4, 18], [3, 1], "edge", 0.8)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 13], [2, 1], "hot", 0.8)),
        _L("sand_star", "impact", "origin", 6, "add", _star(8, 2, 15, 22.5, 0.68, "core")),
        _L("sand_stream", "release", "origin", 14, "add", _burst(20, (18, 40), 0, 30, (8, 12), (2, 1), "streak", "hot", "spark", 30, 0.9)),
        _L("back_stream", "release", "origin", 14, "add", _burst(10, (10, 22), 180, 28, (9, 12), (2, 1), "streak", "spark", None, 10, 0.9)),
        _L("sand_motes", "impact", "origin", 14, "add", _burst(10, (6, 14), -90, 160, (9, 13), (2, 1), "dot", "spark", None, -4, 1.3)),
        _L("dust_debris", "impact", "origin", 14, "normal", _debris(6, "px2", (12, 26), 0, 360, 60, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.32], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_blizzard(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("cold_charge", 0, "origin", 7, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("core_pulse", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("blizzard_ring", "impact", "origin", 12, "normal", _shockwave([3, 19], [3, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 16], [2, 1], "hot", 1.0)),
        _L("frost_star", "impact", "origin", 6, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("snow_burst", "release", "origin", 15, "add", _burst(18, (8, 18), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -2, 1.3)),
        _L("snow_sweep", "release", "origin", 15, "add", _burst(10, (6, 14), 90, 160, (10, 14), (2, 1), "dot", "spark", None, 4, 1.3)),
        _L("ice_shards", "impact", "origin", 9, "normal", _hit_star(5, (4, 9), 2, 20, 0.55, 0, "spark")),
        _L("ice_sparks", "impact", "origin", 10, "add", _spark(10, (16, 32), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("ice_debris", "impact", "origin", 13, "normal", _debris(5, "px2", (10, 22), 0, 360, 50, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.48], [8, 0.34], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_weather_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "rain")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    if variant == "rain":
        anchors = {"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 32}}
        layers = [
            _L("base_mist", 0, "target", f, "add", _glow(13, 0.5, "hot", "quad", "pulse")),
            _L("rain_glow", 0, "target", f, "add", _glow(8, 0.55, "edge", "quad", "pulse")),
            _L("rain_streaks", 2, "origin", f - 4, "add", _burst(18, (26, 44), 90, 20, (8, 12), (2, 1), "streak", "hot", "spark", 120, 0.8)),
            _L("far_rain", 4, "origin", f - 6, "add", _burst(10, (18, 30), 90, 16, (9, 12), (1, 1), "dot", "spark", None, 100, 0.8)),
        ]
    elif variant == "snow":
        anchors = {"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 32}}
        layers = [
            _L("snow_mist", 0, "target", f, "add", _glow(13, 0.5, "hot", "quad", "pulse")),
            _L("snow_glow", 0, "target", f, "add", _glow(8, 0.55, "edge", "quad", "pulse")),
            _L("snow_flakes", 2, "origin", f - 4, "add", _burst(18, (7, 15), 90, 70, (14, 18), (2, 1), "dot", "hot", "spark", 20, 0.9)),
            _L("soft_flurries", 3, "origin", f - 5, "add", _burst(10, (5, 10), 90, 90, (12, 16), (2, 1), "dot", "spark", None, 12, 1.0)),
        ]
    elif variant == "fog":
        anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
        layers = [
            _L("fog_veil", 0, "target", f, "add", _glow(16, 0.5, "hot", "quad", "pulse")),
            _L("fog_core", 0, "target", f, "add", _glow(10, 0.52, "edge", "quad", "pulse")),
            _L("fog_wisps", 2, "target", f - 4, "add", _burst(12, (4, 10), 0, 360, (12, 16), (3, 2), "dot", "hot", "spark", -2, 1.2)),
        ]
    else:
        anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
        layers = [
            _L("dust_haze", 0, "target", f, "add", _glow(14, 0.5, "hot", "quad", "pulse")),
            _L("sand_glow", 0, "target", f, "add", _glow(9, 0.52, "edge", "quad", "pulse")),
            _L("sand_stream", 2, "target", f - 4, "add", _burst(16, (18, 36), 0, 26, (10, 14), (2, 1), "streak", "hot", "spark", 10, 0.9)),
            _L("back_sand", 3, "target", f - 5, "add", _burst(10, (12, 22), 180, 22, (9, 12), (2, 1), "streak", "spark", None, 4, 0.9)),
        ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_wind_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 7
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {
        "ring_r": "round(lerp(17, 20, power) * min(size, 1.03))",
        "streak_count": "round(lerp(12, 16, power))",
        "mote_count": "round(lerp(8, 11, power))",
    }
    layers = [
        _L("pre_glow", 0, "origin", impact + 1, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("gust_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.82, "core")),
        _L("gust_ring", "impact", "origin", 11, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.62)),
        _L("gust_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([3, 13], [2, 1], "hot", 0.7)),
        _L("wind_arcs", "release", "origin", 10, "add", _hit_arc((6, 18), (4, 1), 100, 0, 0.7, "hot"), angle_deg="${direction_deg}"),
        _L("gust_streaks", "release", "origin", 12, "add", _burst("${streak_count}", (24, 46), 0, 28, (6, 10), (2, 1), "streak", "hot", "spark", 10, 0.9)),
        _L("swirl_motes", "impact", "origin", 12, "add", _burst("${mote_count}", (8, 18), 0, 360, (8, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.22]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_rain_splash_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 6
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 1}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(10, 12, power) * min(size, 1.1))", "spark_count": "round(lerp(7, 10, power))"}
    layers = [
        _L("pre_drop", 0, "origin", impact + 1, "add", _glow(4, 0.45, "hot"), opacity=[[0, 0.25], [1, 0.7], [impact, 0.35]]),
        _L("splash_flash", "impact", "origin", 2, "add", _flash("star", 6, 0.8, "core")),
        _L("splash_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("splash_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 8], [2, 1], "hot", 1.0)),
        _L("crown_drops", "release", "origin", 9, "add", _spark("${spark_count}", (14, 28), -90, 120, (3, 1), (4, 7), 60, "spark")),
        _L("splash_star", "impact", "origin", 5, "normal", _hit_star(3, (3, 7), 1, 22, 0.5, 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_hail_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 6
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 1}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(11, 13, power) * min(size, 1.1))", "debris_count": "round(lerp(4, 6, power))", "spark_count": "round(lerp(7, 10, power))"}
    layers = [
        _L("pre_hail_glow", 0, "origin", impact + 1, "add", _glow(4, 0.45, "hot"), opacity=[[0, 0.25], [1, 0.7], [impact, 0.35]]),
        _L("hail_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("hail_ring", "impact", "origin", 10, "normal", _shockwave([2, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("hail_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("hail_star", "impact", "origin", 6, "add", _star(8, 2, 10, 22.5, 0.68, "core")),
        _L("ice_chunks", "impact", "origin", 11, "normal", _debris("${debris_count}", "px2", (10, 22), -90, 180, 100, 1.2, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("ice_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (14, 28), -90, 140, (3, 1), (4, 8), 80, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_hero_lava_eruption(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_vent_glow", 0, "origin", 7, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("magma_ring", "impact", "origin", 12, "normal", _shockwave([4, 18], [3, 1], "edge", 0.9)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 13], [2, 1], "hot", 0.95)),
        _L("lava_star", "impact", "origin", 6, "add", _star(8, 2, 14, 22.5, 0.68, "core")),
        _L("lava_fountain", "release", "origin", 14, "add", _burst(18, (24, 44), -90, 45, (8, 12), (2, 1), "streak", "hot", "spark", 70, 1.0)),
        _L("ember_debris", "impact", "origin", 13, "normal", _debris(6, "px2", (12, 26), -90, 120, 100, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("lava_sparks", "impact", "origin", 10, "add", _spark(12, (18, 38), -90, 100, (3, 1), (4, 8), 80, "spark")),
        _L("smoke_plume", {"cue": "fade_start", "offset": -3}, "origin", 10, "normal", _burst(8, (6, 14), -90, 60, (8, 11), (2, 1), "dot", "smoke", None, -4, 1.3)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.32], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 42}, "target": {"x": 32, "y": 42}})


def build_hero_ice_field(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_frost_glow", 0, "origin", 7, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("frost_field_ring", "impact", "origin", 12, "normal", _shockwave([3, 19], [4, 2], "edge", 0.85)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 15], [2, 1], "hot", 0.85)),
        _L("ice_star", "impact", "origin", 6, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("ice_spikes", "impact", "origin", 9, "normal", _hit_star(5, (4, 9), 2, 20, 0.55, 0, "spark")),
        _L("frost_motes", "release", "origin", 14, "add", _burst(12, (8, 18), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("cold_sweep", "release", "origin", 14, "add", _burst(10, (7, 15), 90, 160, (10, 14), (2, 1), "dot", "spark", None, 3, 1.3)),
        _L("ice_sparks", "impact", "origin", 10, "add", _spark(10, (16, 32), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("ice_debris", "impact", "origin", 13, "normal", _debris(5, "px2", (10, 22), 0, 360, 50, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.48], [8, 0.34], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_sand_vortex(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_dust_glow", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("vortex_outer", "impact", "origin", 12, "normal", _shockwave([4, 19], [3, 1], "edge", 0.85)),
        _L("vortex_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 14], [2, 1], "hot", 0.85)),
        _L("vortex_star", "impact", "origin", 6, "add", _star(8, 2, 15, 22.5, 0.68, "core")),
        _L("swirl_stream", "release", "origin", 15, "add", _burst(18, (14, 30), 0, 360, (9, 13), (2, 1), "dot", "hot", "spark", 10, 1.1)),
        _L("sand_arcs", "release", "origin", 13, "add", _burst(12, (20, 38), 0, 360, (7, 10), (2, 1), "streak", "spark", None, 20, 1.0)),
        _L("dust_motes", "impact", "origin", 14, "add", _burst(10, (6, 14), -90, 160, (9, 13), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("dust_debris", "impact", "origin", 14, "normal", _debris(6, "px2", (10, 22), 0, 360, 60, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.32], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_terrain_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "heat")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    if variant == "heat":
        layers = [
            _L("haze_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
            _L("haze_inner", 0, "target", f, "add", _glow(10, 0.52, "edge", "quad", "pulse")),
            _L("haze_core", 0, "target", f, "add", _glow(6, 0.45, "core", "quad", "pulse")),
            _L("heat_embers", 2, "target", f - 4, "add", _burst(12, (8, 18), -90, 90, (12, 16), (2, 1), "dot", "hot", "spark", -4, 1.3)),
            _L("heat_shimmer", 3, "target", f - 5, "add", _burst(8, (6, 12), -90, 80, (11, 15), (2, 1), "dot", "spark", None, -2, 1.4)),
        ]
    elif variant == "cold":
        layers = [
            _L("cold_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
            _L("cold_inner", 0, "target", f, "add", _glow(10, 0.52, "edge", "quad", "pulse")),
            _L("cold_core", 0, "target", f, "add", _glow(6, 0.45, "core", "quad", "pulse")),
            _L("cold_motes", 2, "target", f - 4, "add", _burst(12, (6, 14), -90, 160, (11, 15), (2, 1), "dot", "hot", "spark", -2, 1.3)),
            _L("cold_drift", 3, "target", f - 5, "add", _burst(8, (5, 11), 90, 160, (10, 14), (2, 1), "dot", "spark", None, 2, 1.3)),
        ]
    else:
        layers = [
            _L("whirl_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
            _L("whirl_inner", 0, "target", f, "add", _glow(10, 0.52, "edge", "quad", "pulse")),
            _L("whirl_core", 0, "target", f, "add", _glow(6, 0.45, "core", "quad", "pulse")),
            _L("sand_swirl", 2, "target", f - 4, "add", _burst(14, (12, 24), 0, 360, (10, 14), (2, 1), "dot", "hot", "spark", 8, 1.1)),
            _L("sand_streak", 3, "target", f - 5, "add", _burst(8, (8, 16), 180, 360, (9, 12), (2, 1), "streak", "spark", None, 4, 1.1)),
        ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_lava_bubble_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 7
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(11, 13, power) * min(size, 1.1))", "bubble_count": "round(lerp(7, 10, power))", "spark_count": "round(lerp(8, 11, power))"}
    layers = [
        _L("pre_bubble_glow", 0, "origin", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.25], [2, 0.7], [impact, 0.4]]),
        _L("pop_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("pop_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("pop_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 8], [2, 1], "hot", 1.0)),
        _L("bubbles", "release", "origin", 11, "add", _burst("${bubble_count}", (10, 22), -90, 100, (8, 12), (2, 1), "dot", "hot", "spark", -30, 1.2)),
        _L("lava_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (12, 24), -90, 120, (3, 1), (4, 8), 60, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 26}, "target": {"x": 24, "y": 26}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_ice_shatter_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 6
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 1}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(11, 13, power) * min(size, 1.1))", "debris_count": "round(lerp(4, 6, power))", "spark_count": "round(lerp(7, 10, power))"}
    layers = [
        _L("pre_crack_glow", 0, "origin", impact + 1, "add", _glow(4, 0.45, "hot"), opacity=[[0, 0.25], [1, 0.7], [impact, 0.35]]),
        _L("shatter_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("shatter_ring", "impact", "origin", 10, "normal", _shockwave([2, "${ring_r}"], [3, 1], "edge", 0.9)),
        _L("shatter_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 0.95)),
        _L("ice_star", "impact", "origin", 5, "add", _star(8, 2, 10, 22.5, 0.68, "core")),
        _L("ice_shards", "impact", "origin", 9, "normal", _hit_star(4, (4, 8), 2, 20, 0.55, 0, "spark")),
        _L("ice_sparks", "impact", "origin", 8, "add", _spark("${spark_count}", (14, 26), 0, 360, (3, 1), (4, 7), 20, "spark")),
        _L("ice_debris", "impact", "origin", 11, "normal", _debris("${debris_count}", "px2", (10, 20), 0, 360, 90, 1.2, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_quicksand_grip_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    fade = f - 8
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.05))", "sand_count": "round(lerp(11, 14, power))", "debris_count": "round(lerp(4, 6, power))"}
    layers = [
        _L("pre_sink_glow", 0, "origin", impact + 1, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.6], [impact, 0.35]]),
        _L("grip_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.8, "core")),
        _L("grip_ring", "impact", "origin", 10, "normal", _shockwave(["${ring_r}", 3], [3, 1], "edge", 0.9)),
        _L("grip_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([9, 2], [2, 1], "hot", 0.95)),
        _L("sand_funnel", "release", "origin", 13, "add", _burst("${sand_count}", (8, 18), 0, 360, (10, 14), (2, 1), "dot", "hot", "spark", 40, 1.2)),
        _L("sink_debris", "impact", "origin", 11, "normal", _debris("${debris_count}", "px2", (6, 14), 90, 80, 60, 1.0, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_gear_spark_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    fade = f - 6
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 1}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": fade}]
    derived = {"ring_r": "round(lerp(10, 12, power) * min(size, 1.1))", "spark_count": "round(lerp(9, 12, power))", "debris_count": "round(lerp(3, 5, power))"}
    layers = [
        _L("pre_gear_glow", 0, "origin", impact + 1, "add", _glow(4, 0.42, "hot"), opacity=[[0, 0.25], [1, 0.7], [impact, 0.35]]),
        _L("gear_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("gear_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("gear_star", "impact", "origin", 5, "add", _hit_star(3, (4, 8), 1, 25, 0.55, 0, "spark")),
        _L("gear_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (16, 30), 0, 360, (3, 1), (4, 8), 50, "spark")),
        _L("metal_bits", "impact", "origin", 10, "normal", _debris("${debris_count}", "px2", (8, 16), 0, 360, 70, 1.2, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 1, 0.22]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_boss_warning_std(cfg):
    f = int(cfg["frames"])
    impact = 8
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 6}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 5}]
    derived = {
        "ring_r": "round(lerp(17, 20, power) * min(size, 1.04))",
        "star_r": "round(lerp(15, 17, power) * min(size, 1.03))",
        "spark_count": "round(lerp(11, 14, power))",
    }
    layers = [
        _L("pre_halo", 0, "origin", 9, "add", _glow(12, 0.48, "hot"), opacity=[[0, 0.2], [4, 0.55], [7, 0.95], [8, 0.4]]),
        _L("pre_core", 2, "origin", 7, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.2], [3, 0.7], [6, 0.98], [7, 0.4]]),
        _L("warning_ring", "release", "origin", 6, "normal", _shockwave([9, 15], [2, 1], "edge", 1.0)),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("impact_ring", "impact", "origin", 11, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.95)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([3, 14], [2, 1], "hot", 0.95)),
        _L("impact_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("warning_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (18, 34), 0, 360, (3, 1), (4, 8), 30, "spark")),
        _L("warning_debris", "impact", "origin", 11, "normal", _debris(4, "px2", (10, 20), 0, 360, 50, 1.2, (7, 10), False, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.33], [f - impact - 1, 0.22]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_summon_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 7}]
    derived = {
        "ring_r": "round(lerp(16, 18, power) * min(size, 1.04))",
        "star_r": "round(lerp(12, 14, power) * min(size, 1.04))",
        "mote_count": "round(lerp(9, 12, power))",
        "spark_count": "round(lerp(8, 11, power))",
    }
    variant = cfg.get("variant", "motes")
    layers = [
        _L("pre_glow", 0, "origin", 7, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
    ]
    if variant == "gate":
        layers.append(_L("summon_crack", "release", "origin", 14, "add", _lightning((0, -16), (0, 16), 3, 2, 4, 2, 2, "core", "glow")))
    else:
        layers.append(_L("rising_embers", "release", "origin", 13, "add", _burst(8, (6, 14), -90, 120, (9, 13), (2, 1), "dot", "hot", "spark", -6, 1.4)))
    layers += [
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("summon_ring", "impact", "origin", 12, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 13], [2, 1], "hot", 1.0)),
        _L("summon_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("summon_motes", "release", "origin", 14, "add", _burst("${mote_count}", (8, 18), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("summon_swirl", "impact", "origin", 12, "add", _burst("${spark_count}", (12, 26), 0, 360, (8, 11), (2, 1), "dot", "spark", None, 0, 1.2)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [7, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_slam_std(cfg):
    f = int(cfg["frames"])
    impact = 5 if cfg.get("variant") == "rubble" else 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(18, 21, power) * min(size, 1.03))",
        "star_r": "round(lerp(14, 16, power) * min(size, 1.03))",
        "spark_count": "round(lerp(12, 16, power))",
        "debris_count": "round(lerp(5, 7, power))",
    }
    layers = [
        _L("windup_glow", 0, "origin", impact + 2, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("core_pulse", 1, "origin", impact + 1, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [impact, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("shock_ring", "impact", "origin", 12, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.75)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 0.75)),
        _L("slam_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("chunk_burst", "impact", "origin", 11, "add", _burst("${spark_count}", (18, 36), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 50, 1.0)),
        _L("rubble_debris", "impact", "origin", 13, "normal", _debris("${debris_count}", "px2", (12, 26), -90, 140, 90, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
    ]
    if cfg.get("variant") == "rubble":
        layers.append(_L("rubble_bits", "impact", "origin", 12, "normal", _burst(8, (8, 18), -90, 120, (8, 11), (2, 1), "dot", "smoke", None, 80, 1.2)))
    layers += [
        _L("dust_plume", {"cue": "fade_start", "offset": -3}, "origin", 9, "normal", _burst(8, (6, 14), -90, 140, (8, 11), (2, 1), "dot", "smoke", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.46], [6, 0.34], [f - impact - 2, 0.25], [f - impact - 1, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_beam_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 3}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "beam_len": "round(lerp(36, 38, power) * min(size, 1.02))",
        "beam_w": "round(lerp(3, 5, power))",
        "spark_count": "round(lerp(9, 12, power))",
    }
    layers = [
        _L("charge_halo", 0, "origin", 5, "add", _glow(8, 0.7, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.2], [2, 0.7], [3, 0.9], [4, 0.4]]),
        _L("charge_core", 0, "origin", 4, "add", _glow(4, 0.95, "core"), opacity=[[0, 0.25], [2, 0.9], [3, 0.5]]),
        _L("beam_main", "release", "origin", 11, "add", _beam("${beam_len}", ("${beam_w}", 2), 0.4, 14, "steady", 2, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("muzzle_flash", "impact", "origin", 3, "add", _flash("star", 8, 0.85, "core")),
        _L("muzzle_ring", "release", "origin", 7, "normal", _shockwave([2, 11], [2, 1], "edge", 1.0)),
        _L("muzzle_star", "impact", "origin", 5, "add", _star(6, 1, 9, 15, 0.7, "core")),
        _L("beam_sparks", "release", "origin", 12, "add", _spark("${spark_count}", (22, 40), 0, 26, (4, 1), (7, 11), 0, "hot")),
        _L("target_ring", "impact", "target", 9, "normal", _shockwave([2, 9], [2, 1], "edge", 1.0)),
        _L("target_glow", "impact", "target", 12, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [11, 0.22]]),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.52, "hot"), opacity=[[0, 0.5], [8, 0.34], [14, 0.24], [15, 0.18]]),
    ]
    anchors = {"origin": {"x": 16, "y": 32}, "target": {"x": 52, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_boss_phase_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 3}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 7}]
    derived = {
        "ring_r": "round(lerp(19, 21, power) * min(size, 1.03))",
        "star_r": "round(lerp(15, 17, power) * min(size, 1.03))",
        "spark_count": "round(lerp(12, 15, power))",
    }
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.48, "hot"), opacity=[[0, 0.2], [2, 0.65], [3, 0.95], [4, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [3, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("phase_outer_ring", "impact", "origin", 13, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("phase_inner_ring", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([2, 15], [2, 1], "hot", 1.0)),
        _L("phase_star", "impact", "origin", 7, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("phase_burst", "impact", "origin", 12, "add", _burst("${spark_count}", (18, 36), 0, 360, (7, 11), (2, 1), "streak", "hot", "spark", 15, 1.0)),
        _L("phase_motes", "release", "origin", 13, "add", _burst(10, (8, 18), -90, 150, (10, 14), (2, 1), "dot", "spark", None, -4, 1.4)),
        _L("phase_smoke", "impact", "origin", 12, "normal", _burst(8, (6, 14), 0, 360, (9, 12), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.46], [8, 0.34], [16, 0.26], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_enrage_roar_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(18, 20, power) * min(size, 1.03))",
        "star_r": "round(lerp(14, 16, power) * min(size, 1.03))",
        "spark_count": "round(lerp(11, 14, power))",
    }
    layers = [
        _L("pre_halo", 0, "origin", 6, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.2], [2, 0.6], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [4, 0.5]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("roar_ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.95)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 14], [2, 1], "hot", 0.95)),
        _L("roar_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("rage_burst", "impact", "origin", 11, "add", _burst(14, (18, 34), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 20, 1.0)),
        _L("rage_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (18, 32), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("smoke_ring", "impact", "origin", 11, "normal", _burst(8, (8, 16), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_ultimate_ring_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(19, 21, power) * min(size, 1.03))",
        "star_r": "round(lerp(15, 17, power) * min(size, 1.03))",
        "spark_count": "round(lerp(12, 15, power))",
    }
    layers = [
        _L("pre_halo", 0, "origin", 6, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.2], [2, 0.6], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [4, 0.5]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("ultimate_outer_ring", "impact", "origin", 12, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.95)),
        _L("ultimate_inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 0.95)),
        _L("ultimate_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("ultimate_burst", "impact", "origin", 12, "add", _burst(16, (20, 38), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 20, 1.0)),
        _L("ultimate_sparks", "impact", "origin", 11, "add", _spark("${spark_count}", (18, 34), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("smoke_ring", "impact", "origin", 12, "normal", _burst(8, (8, 16), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [7, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_ultimate_rain_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "meteor_count": "round(lerp(14, 18, power))",
        "spark_count": "round(lerp(10, 13, power))",
        "star_r": "round(lerp(10, 12, power) * min(size, 1.03))",
    }
    layers = [
        _L("sky_halo", 0, "origin", 6, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.2], [2, 0.65], [4, 0.95], [5, 0.4]]),
        _L("meteor_rain", "release", "origin", 13, "add", _burst("${meteor_count}", (20, 38), 75, 50, (8, 11), (2, 1), "streak", "hot", "spark", 80, 1.0)),
        _L("meteor_sparks", "release", "origin", 12, "add", _spark("${spark_count}", (18, 34), 80, 40, (3, 1), (5, 9), 70, "spark")),
        _L("impact_flash", "impact", "target", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("target_ring", "impact", "target", 11, "normal", _shockwave([3, 14], [3, 1], "edge", 0.85)),
        _L("target_inner", {"cue": "impact", "offset": 1}, "target", 9, "add", _shockwave([2, 10], [2, 1], "hot", 0.85)),
        _L("target_star", "impact", "target", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("ground_sparks", "impact", "target", 10, "add", _spark("${spark_count}", (16, 30), -90, 150, (3, 1), (4, 8), 60, "spark")),
        _L("smoke_puff", "impact", "target", 11, "normal", _burst(8, (6, 14), -90, 140, (8, 11), (2, 1), "dot", "smoke", None, -3, 1.3)),
        _L("afterglow", "impact", "target", f - impact, "add", _glow(9, 0.5, "hot"), opacity=[[0, 0.45], [7, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 32, "y": 12}, "target": {"x": 32, "y": 46}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_boss_shield_raise_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(18, 20, power) * min(size, 1.03))",
        "star_r": "round(lerp(14, 16, power) * min(size, 1.03))",
    }
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [4, 0.45]]),
        _L("shield_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("shield_ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("shield_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 14], [2, 1], "hot", 1.0)),
        _L("shield_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("shield_hexes", "impact", "origin", 10, "normal", _hit_star(6, (4, 9), 2, 30, 0.5, 0, "spark")),
        _L("shield_motes", "release", "origin", 12, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_shield_break_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(18, 20, power) * min(size, 1.03))",
        "star_r": "round(lerp(13, 15, power) * min(size, 1.03))",
        "spark_count": "round(lerp(10, 13, power))",
    }
    layers = [
        _L("pre_crack_glow", 0, "origin", impact + 2, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.95], [impact + 1, 0.4]]),
        _L("shatter_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("shatter_ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [4, 1], "edge", 1.0)),
        _L("shatter_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 12], [2, 1], "hot", 1.0)),
        _L("shatter_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("shield_shards", "impact", "origin", 9, "normal", _hit_star(5, (4, 9), 2, 20, 0.55, 0, "spark")),
        _L("shard_burst", "impact", "origin", 11, "add", _burst(12, (18, 34), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 60, 1.0)),
        _L("shield_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (18, 34), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("smoke_puff", "impact", "origin", 11, "normal", _burst(8, (6, 14), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_boss_shield_loop_std(cfg):
    f = int(cfg["frames"])
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("shield_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
        _L("shield_inner", 0, "target", f, "add", _glow(11, 0.52, "edge", "quad", "pulse")),
        _L("shield_core", 0, "target", f, "add", _glow(7, 0.45, "core", "quad", "pulse")),
        _L("shield_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("shield_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, -1, 1.2)),
    ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_boss_enrage_aura_std(cfg):
    f = int(cfg["frames"])
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("enrage_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
        _L("enrage_inner", 0, "target", f, "add", _glow(11, 0.52, "edge", "quad", "pulse")),
        _L("enrage_core", 0, "target", f, "add", _glow(7, 0.45, "core", "quad", "pulse")),
        _L("enrage_embers", 2, "target", f - 4, "add", _burst(10, (8, 18), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("enrage_sparks", 3, "target", f - 5, "add", _burst(8, (10, 20), 0, 360, (8, 11), (2, 1), "streak", "spark", None, -2, 1.1)),
    ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def _dispatch_boss_ultimate(cfg):
    return build_boss_ultimate_rain_std(cfg) if cfg.get("variant") == "rain" else build_boss_ultimate_ring_std(cfg)


def _dispatch_boss_shield(cfg):
    return build_boss_shield_break_std(cfg) if cfg.get("variant") == "break" else build_boss_shield_raise_std(cfg)


def build_status_apply_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(17, 19, power) * min(size, 1.04))",
        "star_r": "round(lerp(13, 15, power) * min(size, 1.04))",
        "spark_count": "round(lerp(9, 12, power))",
    }
    variant = cfg.get("variant", "shield")
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [4, 0.45]]),
    ]
    layers += [
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("apply_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 13], [2, 1], "hot", 1.0)),
        _L("apply_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
    ]
    if variant == "shield":
        layers.append(_L("ward_hexes", "impact", "origin", 9, "normal", _hit_star(6, (4, 9), 2, 30, 0.5, 0, "spark")))
    elif variant == "stun":
        layers.append(_L("stun_spirals", "impact", "origin", 9, "normal", _hit_star(5, (4, 9), 2, 90, 0.55, 0, "spark")))
    elif variant == "slow":
        layers.append(_L("frost_drift", "release", "origin", 12, "add", _burst(8, (6, 12), 90, 160, (10, 14), (2, 1), "dot", "spark", None, 2, 1.3)))
    else:
        layers.append(_L("flame_lick", "release", "origin", 11, "add", _burst(10, (10, 20), -90, 100, (9, 12), (2, 1), "streak", "hot", "spark", -20, 1.2)))
    layers += [
        _L("apply_motes", "release", "origin", 12, "add", _burst(8, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("apply_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (16, 30), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.33], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_status_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "burn")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.5, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.52, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.45, "core", "quad", "pulse")),
    ]
    if variant == "lifesteal":
        layers += [
            _L("drain_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
            _L("blood_ring", 3, "target", f - 5, "add", _burst(8, (10, 20), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
        ]
    else:
        layers += [
            _L("burn_embers", 2, "target", f - 4, "add", _burst(12, (10, 20), -90, 100, (10, 14), (2, 1), "dot", "hot", "spark", -8, 1.3)),
            _L("burn_sparks", 3, "target", f - 5, "add", _burst(8, (10, 20), 0, 360, (9, 12), (2, 1), "streak", "spark", None, -4, 1.1)),
        ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_status_expire_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "ring_r": "round(lerp(14, 16, power) * min(size, 1.05))",
        "star_r": "round(lerp(10, 12, power) * min(size, 1.05))",
        "mote_count": "round(lerp(8, 11, power))",
    }
    layers = [
        _L("pre_glow", 0, "origin", impact + 1, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("dissolve_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 10], [2, 1], "hot", 1.0)),
        _L("expire_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("dissolve_motes", "release", "origin", 12, "add", _burst("${mote_count}", (8, 16), -90, 160, (9, 12), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("expire_sparks", "impact", "origin", 8, "add", _spark(8, (12, 24), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.45], [5, 0.32], [f - impact - 2, 0.22], [f - impact - 1, 0.17]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_heal_tick_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(11, 13, power) * min(size, 1.1))", "star_r": "round(lerp(8, 10, power) * min(size, 1.1))", "mote_count": "round(lerp(8, 11, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.22], [2, 0.7], [impact, 0.4]]),
        _L("tick_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.8, "core")),
        _L("tick_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("tick_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 8], [2, 1], "hot", 1.0)),
        _L("tick_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.66, "core")),
        _L("heal_motes", "release", "origin", 12, "add", _burst("${mote_count}", (8, 16), -90, 150, (9, 12), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("heal_sparks", "impact", "origin", 8, "add", _spark(8, (10, 20), 0, 360, (3, 1), (4, 6), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [4, 0.3], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_support_aura_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "heal")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.48, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.44, "core", "quad", "pulse")),
    ]
    if variant == "heal":
        layers += [
            _L("heal_motes", 2, "target", f - 4, "add", _burst(12, (8, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.3)),
            _L("heal_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
        ]
    else:
        layers += [
            _L("buff_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
            _L("buff_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "streak", "spark", None, -1, 1.2)),
        ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_summon_appear_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(18, 20, power) * min(size, 1.03))", "star_r": "round(lerp(14, 16, power) * min(size, 1.03))", "spark_count": "round(lerp(10, 13, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [4, 0.95], [5, 0.4]]),
        _L("pre_core", 1, "origin", 5, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.9], [4, 0.45]]),
        _L("appear_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("appear_ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("appear_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 13], [2, 1], "hot", 1.0)),
        _L("appear_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("appear_motes", "release", "origin", 13, "add", _burst(10, (8, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("appear_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (16, 30), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(10, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_summon_presence_loop_std(cfg):
    f = int(cfg["frames"])
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("presence_outer", 0, "target", f, "add", _glow(15, 0.48, "hot", "quad", "pulse")),
        _L("presence_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("presence_core", 0, "target", f, "add", _glow(7, 0.44, "core", "quad", "pulse")),
        _L("presence_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("presence_sparks", 3, "target", f - 5, "add", _burst(8, (10, 20), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
    ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_summon_dismiss_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(14, 16, power) * min(size, 1.05))", "star_r": "round(lerp(10, 12, power) * min(size, 1.05))", "mote_count": "round(lerp(9, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", impact + 2, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("dismiss_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.8, "core")),
        _L("dismiss_ring", "impact", "origin", 11, "normal", _shockwave(["${ring_r}", 3], [3, 1], "edge", 1.0)),
        _L("dismiss_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([10, 2], [2, 1], "hot", 1.0)),
        _L("dismiss_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("dismiss_motes", "release", "origin", 12, "add", _burst("${mote_count}", (8, 16), -90, 150, (9, 12), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("dismiss_sparks", "impact", "origin", 8, "add", _spark(8, (12, 24), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_combo_link_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {
        "beam_len": "round(lerp(33, 35, power) * min(size, 1.0))",
        "beam_w": "round(lerp(2, 3, power))",
        "ring_r": "round(lerp(7, 8, power) * min(size, 1.05))",
        "spark_count": "round(lerp(8, 11, power))",
    }
    layers = [
        _L("origin_glow", 0, "origin", impact + 2, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.5], [impact, 0.95], [impact + 1, 0.5]]),
        _L("target_glow", 1, "target", impact + 2, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.5], [impact, 0.95], [impact + 1, 0.5]]),
        _L("link_beam", "release", "origin", 12, "add", _beam("${beam_len}", ("${beam_w}", 1), 0.3, 0, "pulse", 1, (1, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("origin_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("target_flash", "impact", "target", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("origin_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("target_ring", "impact", "target", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("link_sparks", "release", "origin", 11, "add", _spark("${spark_count}", (16, 28), 0, 22, (3, 1), (5, 8), 0, "hot")),
        _L("link_motes", "impact", "target", 10, "add", _burst(8, (6, 12), 0, 360, (8, 11), (2, 1), "dot", "hot", "spark", 0, 1.2)),
        _L("origin_afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
        _L("target_afterglow", "impact", "target", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 14, "y": 32}, "target": {"x": 50, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_ui_node_activate_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.22], [2, 0.7], [impact, 0.4]]),
        _L("impact_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("node_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("node_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 8], [2, 1], "hot", 1.0)),
        _L("node_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("node_rays", "impact", "origin", 8, "add", _hit_star(4, (4, 8), 2, 0, 0.3, 0, "hot")),
        _L("node_motes", "release", "origin", 12, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("node_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (10, 20), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_ui_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "ready")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.48, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.44, "core", "quad", "pulse")),
    ]
    if variant == "ready":
        layers += [
            _L("ready_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.3)),
            _L("ready_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
        ]
    else:
        layers += [
            _L("glow_motes", 2, "target", f - 4, "add", _burst(10, (6, 14), -90, 150, (10, 14), (2, 1), "dot", "spark", None, -4, 1.3)),
            _L("glow_glints", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "hot", "spark", 0, 1.2)),
        ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_ui_equip_flash_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(9, 11, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.22], [2, 0.7], [impact, 0.4]]),
        _L("impact_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("equip_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 0.9)),
        _L("equip_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("equip_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("equip_shine", "impact", "origin", 7, "add", _hit_star(4, (4, 8), 2, 0, 0.3, 0, "core")),
        _L("equip_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("equip_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (12, 24), 0, 360, (3, 1), (4, 7), 30, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_ui_inventory_full_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 11, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("warn_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("warn_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.85)),
        _L("warn_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("warn_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.64, "core")),
        _L("warn_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (12, 24), 0, 360, (3, 1), (4, 7), 20, "spark")),
        _L("warn_motes", "release", "origin", 11, "add", _burst(8, (6, 12), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.44, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 2, 0.22], [f - impact - 1, 0.17]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_ui_item_merge_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("merge_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("merge_ring", "impact", "origin", 10, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("merge_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("merge_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("merge_cross", "impact", "origin", 7, "add", _hit_star(4, (4, 8), 2, 0, 0.35, 0, "core")),
        _L("merge_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("merge_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (10, 20), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_hero_skill_unlock(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("unlock_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("unlock_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("unlock_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("node_rays", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "hot")),
        _L("unlock_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("unlock_burst", "impact", "origin", 12, "add", _burst(14, (14, 28), 0, 360, (6, 10), (2, 1), "dot", "hot", "spark", 0, 1.1)),
        _L("rising_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_equipment_forge(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("forge_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 19], [4, 1], "edge", 0.9)),
        _L("forge_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 13], [2, 1], "hot", 1.0)),
        _L("forge_star", "impact", "origin", 6, "add", _star(8, 2, 15, 22.5, 0.68, "core")),
        _L("anvil_sparks", "impact", "origin", 11, "add", _spark(16, (18, 36), 0, 360, (3, 1), (4, 8), 60, "spark")),
        _L("hot_burst", "impact", "origin", 12, "add", _burst(14, (14, 28), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 30, 1.0)),
        _L("hammer_dust", "release", "origin", 12, "normal", _burst(8, (8, 16), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("gear_motes", "impact", "origin", 11, "add", _burst(10, (8, 16), -90, 160, (9, 12), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.46], [8, 0.34], [16, 0.25], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_inventory_upgrade(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(9, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("expand_ring_outer", "impact", "origin", 11, "normal", _shockwave([4, 20], [3, 1], "edge", 0.9)),
        _L("expand_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([3, 12], [2, 1], "hot", 1.0)),
        _L("slot_star", "impact", "origin", 6, "add", _star(8, 2, 16, 22.5, 0.68, "core")),
        _L("grid_corners", "impact", "origin", 9, "add", _hit_star(4, (5, 10), 2, 0, 0.28, 0, "core")),
        _L("upgrade_motes", "release", "origin", 14, "add", _burst(14, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("upgrade_sparks", "impact", "origin", 11, "add", _spark(12, (16, 30), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("upgrade_burst", "impact", "origin", 12, "add", _burst(12, (12, 24), 0, 360, (6, 10), (2, 1), "dot", "spark", None, 0, 1.1)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.46], [8, 0.34], [16, 0.25], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_explore_loop_std(cfg):
    f = int(cfg["frames"])
    variant = cfg.get("variant", "interact")
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.46, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.42, "core", "quad", "pulse")),
    ]
    if variant == "interact":
        layers += [
            _L("highlight_motes", 2, "target", f - 4, "add", _burst(8, (6, 14), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
            _L("highlight_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
        ]
    else:
        layers += [
            _L("warning_motes", 2, "target", f - 4, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "hot", "spark", 0, 1.2)),
            _L("warning_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), -90, 150, (9, 12), (2, 1), "streak", "spark", None, -1, 1.2)),
        ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_trap_trigger_snap_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 11, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("snap_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("snap_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 0.9)),
        _L("snap_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("snap_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("spike_burst", "release", "origin", 11, "add", _burst(12, (14, 26), -90, 70, (7, 10), (2, 1), "streak", "hot", "spark", 60, 1.0)),
        _L("snap_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (12, 22), 0, 360, (3, 1), (4, 7), 30, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.44, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 2, 0.22], [f - impact - 1, 0.17]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_mechanism_switch_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(9, 11, power))"}
    variant = cfg.get("variant", "on")
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("switch_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("switch_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"] if variant == "on" else ["${ring_r}", 2], [2, 1], "edge", 1.0)),
        _L("switch_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9] if variant == "on" else [9, 2], [2, 1], "hot", 1.0)),
        _L("switch_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("gear_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (12, 24), 0, 360, (3, 1), (4, 7), 30, "spark")),
        _L("switch_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90 if variant == "on" else 90, 150, (8, 11), (2, 1), "dot", "hot" if variant == "on" else "spark", "spark", -3 if variant == "on" else 2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_chest_lock_pop_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.22], [2, 0.7], [impact, 0.4]]),
        _L("lock_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("lock_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 0.9)),
        _L("lock_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("lock_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("lock_shine", "impact", "origin", 7, "add", _hit_star(4, (4, 8), 2, 0, 0.3, 0, "core")),
        _L("lock_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("lock_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (10, 20), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_explore_ping_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(13, 15, power) * min(size, 1.06))", "star_r": "round(lerp(9, 11, power) * min(size, 1.06))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("ping_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("ping_ring", "impact", "origin", 10, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("ping_echo", {"cue": "impact", "offset": 2}, "origin", 9, "add", _shockwave([1, 10], [1, 1], "hot", 1.0)),
        _L("ping_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("ping_motes", "release", "origin", 11, "add", _burst(8, (8, 14), -90, 160, (9, 12), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("ping_sparks", "impact", "origin", 9, "add", _spark(8, (10, 20), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_settle_star_pop_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(10, 12, power) * min(size, 1.08))", "spark_count": "round(lerp(9, 11, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("star_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("star_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("star_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("star_shape", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.72, "core")),
        _L("star_glints", "impact", "origin", 8, "add", _hit_star(5, (4, 8), 2, 45, 0.45, 0, "core")),
        _L("star_motes", "release", "origin", 12, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("star_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (12, 24), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_settle_glow_loop_std(cfg):
    f = int(cfg["frames"])
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.48, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.44, "core", "quad", "pulse")),
        _L("glow_motes", 2, "target", f - 4, "add", _burst(8, (6, 14), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("glow_sparks", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, 0, 1.2)),
    ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_reward_pop_burst_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(14, 16, power) * min(size, 1.05))", "star_r": "round(lerp(11, 13, power) * min(size, 1.05))", "spark_count": "round(lerp(10, 13, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("pop_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.85, "core")),
        _L("pop_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 1.0)),
        _L("pop_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 10], [2, 1], "hot", 1.0)),
        _L("pop_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("pop_rays", "impact", "origin", 9, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("pop_motes", "release", "origin", 12, "add", _burst(10, (10, 20), -90, 150, (8, 12), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("pop_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_reward_float_loop_std(cfg):
    f = int(cfg["frames"])
    events = [{"name": "release", "frame": 2}, {"name": "sustain", "frame": 12}, {"name": "fade_start", "frame": 21}]
    layers = [
        _L("aura_outer", 0, "target", f, "add", _glow(15, 0.48, "hot", "quad", "pulse")),
        _L("aura_inner", 0, "target", f, "add", _glow(11, 0.5, "edge", "quad", "pulse")),
        _L("aura_core", 0, "target", f, "add", _glow(7, 0.44, "core", "quad", "pulse")),
        _L("float_motes", 2, "target", f - 4, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.3)),
        _L("float_glints", 3, "target", f - 5, "add", _burst(8, (8, 16), 0, 360, (9, 12), (2, 1), "dot", "spark", None, -1, 1.2)),
    ]
    anchors = {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors, pattern=cfg.get("pattern"))


def build_mission_progress_tick_std(cfg):
    f = int(cfg["frames"])
    impact = 3
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(11, 13, power) * min(size, 1.08))", "star_r": "round(lerp(8, 10, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.22], [2, 0.7], [impact, 0.4]]),
        _L("tick_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("tick_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("tick_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 8], [2, 1], "hot", 1.0)),
        _L("tick_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.66, "core")),
        _L("tick_check", "impact", "origin", 8, "add", _hit_star(5, (4, 8), 2, 45, 0.45, 0, "core")),
        _L("tick_motes", "release", "origin", 12, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("tick_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (10, 20), 0, 360, (3, 1), (4, 6), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 2, 0.22], [f - impact - 1, 0.17]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_mission_badge_stamp_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(12, 14, power) * min(size, 1.08))", "star_r": "round(lerp(9, 11, power) * min(size, 1.08))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("stamp_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("stamp_ring", "impact", "origin", 10, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("stamp_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 9], [2, 1], "hot", 1.0)),
        _L("stamp_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("stamp_glints", "impact", "origin", 8, "add", _hit_star(4, (4, 8), 2, 0, 0.35, 0, "core")),
        _L("stamp_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "hot", "spark", -3, 1.3)),
        _L("stamp_sparks", "impact", "origin", 9, "add", _spark("${spark_count}", (10, 20), 0, 360, (3, 1), (4, 7), 0, "spark")),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    anchors = {"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, width=48, height=48, pivot={"x": 24, "y": 24}, pattern=cfg.get("pattern"))


def build_next_stage_transition_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 3}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(20, 22, power) * min(size, 1.04))", "star_r": "round(lerp(17, 19, power) * min(size, 1.04))", "spark_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [impact + 1, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.5]]),
        _L("warp_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("warp_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.85)),
        _L("warp_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 16], [2, 1], "hot", 0.85)),
        _L("warp_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("sweep_streaks", "release", "origin", 12, "add", _burst(14, (18, 32), 0, 36, (10, 12), (6, 8), "streak", "hot", "spark", 10, 1.1)),
        _L("warp_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("warp_motes", "release", "origin", 13, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.48, "hot"), opacity=[[0, 0.46], [8, 0.34], [f - impact - 2, 0.25], [f - impact - 1, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_reaction_chain_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"beam_len": "round(lerp(30, 32, power) * min(size, 1.0))", "beam_w": "round(lerp(2, 3, power))", "ring_r": "round(lerp(7, 8, power) * min(size, 1.05))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 5, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.7], [impact, 0.9], [impact + 1, 0.4]]),
        _L("arc_beam", "release", "origin", 12, "add", _beam("${beam_len}", ("${beam_w}", 1), 0.35, 0, "pulse", 1, (1, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("origin_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("target_flash", "impact", "target", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("origin_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("target_ring", "impact", "target", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("arc_sparks", "release", "origin", 11, "add", _spark("${spark_count}", (14, 26), 0, 22, (3, 1), (5, 8), 0, "hot")),
        _L("chain_motes", "impact", "target", 10, "add", _burst(8, (6, 12), 0, 360, (8, 11), (2, 1), "dot", "hot", "spark", 0, 1.2)),
        _L("origin_afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
        _L("target_afterglow", "impact", "target", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 16, "y": 32}, "target": {"x": 48, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_reaction_steam_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(14, 16, power) * min(size, 1.05))", "star_r": "round(lerp(10, 12, power) * min(size, 1.05))", "puff_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("steam_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.8, "core")),
        _L("steam_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.9)),
        _L("steam_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 10], [2, 1], "hot", 1.0)),
        _L("steam_star", "impact", "origin", 5, "add", _star(8, 2, "${star_r}", 22.5, 0.65, "core")),
        _L("steam_puffs", "release", "origin", 12, "normal", _burst("${puff_count}", (6, 12), -90, 160, (10, 14), (5, 8), "dot", "smoke", None, -1, 1.4)),
        _L("steam_wisps", "impact", "origin", 11, "add", _burst(8, (8, 16), 0, 360, (9, 12), (4, 6), "dot", "hot", "spark", 0, 1.2)),
        _L("steam_motes", "impact", "origin", 10, "add", _burst(8, (6, 12), -90, 150, (9, 12), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.44, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 2, 0.22], [f - impact - 1, 0.17]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_reaction_melt_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(14, 16, power) * min(size, 1.05))", "star_r": "round(lerp(11, 13, power) * min(size, 1.05))", "shard_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(5, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("melt_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.84, "core")),
        _L("melt_ring", "impact", "origin", 10, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.9)),
        _L("melt_inner", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 10], [2, 1], "hot", 1.0)),
        _L("melt_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("shard_burst", "release", "origin", 12, "add", _burst("${shard_count}", (14, 28), 0, 360, (9, 12), (5, 8), "streak", "hot", "spark", 30, 1.1)),
        _L("shard_sparks", "impact", "origin", 10, "add", _spark(10, (16, 30), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("melt_motes", "release", "origin", 11, "add", _burst(8, (8, 16), -90, 150, (9, 12), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_endgame_arena_transition_std(cfg):
    f = int(cfg["frames"])
    impact = 6
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 4}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(20, 22, power) * min(size, 1.04))", "star_r": "round(lerp(17, 19, power) * min(size, 1.04))", "spark_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 8, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [4, 0.55], [impact, 0.95], [impact + 1, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [4, 0.9], [impact, 0.98], [impact + 1, 0.4]]),
        _L("warp_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("warp_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.85)),
        _L("warp_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 16], [2, 1], "hot", 0.85)),
        _L("warp_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("sweep_streaks", "release", "origin", 12, "add", _burst(14, (18, 32), 0, 36, (10, 12), (6, 8), "streak", "hot", "spark", 10, 1.1)),
        _L("warp_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("warp_motes", "release", "origin", 13, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.48, "hot"), opacity=[[0, 0.46], [8, 0.34], [f - impact - 2, 0.25], [f - impact - 1, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_endgame_portal_shift_std(cfg):
    f = int(cfg["frames"])
    impact = 5
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 3}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(18, 20, power) * min(size, 1.05))", "star_r": "round(lerp(14, 16, power) * min(size, 1.05))", "spark_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [impact, 0.95], [impact + 1, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [impact, 0.5]]),
        _L("warp_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("portal_ring_outer", "impact", "origin", 11, "normal", _shockwave([4, "${ring_r}"], [4, 1], "edge", 0.95)),
        _L("portal_ring_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([3, 14], [2, 1], "hot", 0.95)),
        _L("portal_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.7, "core")),
        _L("portal_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("portal_motes", "release", "origin", 12, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("portal_wisps", "impact", "origin", 11, "add", _burst(8, (8, 16), 0, 360, (9, 12), (3, 5), "dot", "spark", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(11, 0.48, "hot"), opacity=[[0, 0.46], [8, 0.34], [f - impact - 2, 0.25], [f - impact - 1, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


def build_endgame_blink_dash_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"beam_len": "round(lerp(31, 33, power) * min(size, 1.0))", "beam_w": "round(lerp(2, 3, power))", "ring_r": "round(lerp(7, 8, power) * min(size, 1.05))", "spark_count": "round(lerp(8, 10, power))"}
    layers = [
        _L("origin_glow", 0, "origin", 6, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.5], [impact, 0.95], [impact + 1, 0.5]]),
        _L("target_glow", 1, "target", 6, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.5], [impact, 0.95], [impact + 1, 0.5]]),
        _L("dash_beam", "release", "origin", 12, "add", _beam("${beam_len}", ("${beam_w}", 1), 0.4, 0, "pulse", 1, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("origin_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("target_flash", "impact", "target", 3, "add", _flash("star", 7, 0.82, "core")),
        _L("origin_ring", "impact", "origin", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("target_ring", "impact", "target", 9, "normal", _shockwave([2, "${ring_r}"], [2, 1], "edge", 1.0)),
        _L("dash_sparks", "release", "origin", 11, "add", _spark("${spark_count}", (16, 28), 0, 18, (3, 1), (5, 8), 0, "hot")),
        _L("afterimage_motes", "impact", "target", 10, "add", _burst(8, (6, 12), 180, 60, (8, 11), (2, 1), "dot", "hot", "spark", -2, 1.3)),
        _L("origin_afterglow", "impact", "origin", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
        _L("target_afterglow", "impact", "target", f - impact, "add", _glow(7, 0.46, "hot"), opacity=[[0, 0.42], [5, 0.3], [f - impact - 1, 0.24]]),
    ]
    anchors = {"origin": {"x": 14, "y": 32}, "target": {"x": 50, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, anchors=anchors, pattern=cfg.get("pattern"))


def build_endgame_guard_crack_std(cfg):
    f = int(cfg["frames"])
    impact = 4
    events = [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": impact}, {"name": "fade_start", "frame": f - 6}]
    derived = {"ring_r": "round(lerp(18, 20, power) * min(size, 1.04))", "star_r": "round(lerp(14, 16, power) * min(size, 1.04))", "spark_count": "round(lerp(10, 12, power))"}
    layers = [
        _L("pre_glow", 0, "origin", 6, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.2], [2, 0.65], [impact, 0.9], [impact + 1, 0.4]]),
        _L("crack_flash", "impact", "origin", 2, "add", _flash("star", 8, 0.84, "core")),
        _L("guard_ring", "impact", "origin", 11, "normal", _shockwave([3, "${ring_r}"], [3, 1], "edge", 0.95)),
        _L("guard_inner", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 13], [2, 1], "hot", 1.0)),
        _L("guard_star", "impact", "origin", 6, "add", _star(8, 2, "${star_r}", 22.5, 0.68, "core")),
        _L("guard_hexes", "impact", "origin", 9, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("shard_burst", "release", "origin", 12, "add", _burst(12, (14, 28), 0, 360, (8, 11), (5, 8), "streak", "hot", "spark", 30, 1.1)),
        _L("crack_sparks", "impact", "origin", 10, "add", _spark("${spark_count}", (14, 28), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("crack_motes", "release", "origin", 11, "add", _burst(8, (6, 12), -90, 150, (8, 11), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", f - impact, "add", _glow(8, 0.46, "hot"), opacity=[[0, 0.44], [5, 0.32], [f - impact - 2, 0.24], [f - impact - 1, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, derived=derived, pattern=cfg.get("pattern"))


VFX_BUILDERS = {
    "explosion": build_explosion_std,
    "hit": build_hit_std,
    "laser": build_laser_std,
    "lightning": build_lightning_std,
    "frost": build_frost_std,
    "heal": build_heal_std,
    "portal": build_portal_std,
    "coin": build_coin_std,
    "poison": build_poison_std,
    "combo": build_combo_std,
    "dash": build_dash_std,
    "dodge": build_dodge_std,
    "jump": build_jump_std,
    "grapple": build_grapple_std,
    "teleport": build_teleport_std,
    "rift": build_rift_std,
    "scene": build_scene_std,
    "wipe": build_wipe_std,
    "thunderstorm": build_weather_loop_std,
    "sandstorm": build_weather_loop_std,
    "blizzard": build_weather_loop_std,
    "rain_loop": build_weather_loop_std,
    "snow_loop": build_weather_loop_std,
    "fog_loop": build_weather_loop_std,
    "sand_loop": build_weather_loop_std,
    "wind": build_wind_std,
    "rain_splash": build_rain_splash_std,
    "hail": build_hail_std,
    "lava_eruption": build_terrain_loop_std,
    "ice_field": build_terrain_loop_std,
    "sand_vortex": build_terrain_loop_std,
    "heat_haze": build_terrain_loop_std,
    "cold_aura": build_terrain_loop_std,
    "sand_whirl": build_terrain_loop_std,
    "lava_bubble": build_lava_bubble_std,
    "ice_shatter": build_ice_shatter_std,
    "quicksand_grip": build_quicksand_grip_std,
    "gear_spark": build_gear_spark_std,
    "boss_warning": build_boss_warning_std,
    "boss_summon": build_boss_summon_std,
    "boss_slam": build_boss_slam_std,
    "boss_beam": build_boss_beam_std,
    "boss_phase": build_boss_phase_std,
    "boss_enrage": build_boss_enrage_roar_std,
    "boss_enrage_loop": build_boss_enrage_aura_std,
    "boss_ultimate": _dispatch_boss_ultimate,
    "boss_shield": _dispatch_boss_shield,
    "boss_shield_loop": build_boss_shield_loop_std,
    "status_shield": build_status_apply_std,
    "status_stun": build_status_apply_std,
    "status_slow": build_status_apply_std,
    "status_burn": build_status_apply_std,
    "status_lifesteal_loop": build_status_loop_std,
    "status_burn_loop": build_status_loop_std,
    "status_expire": build_status_expire_std,
    "support_heal_tick": build_heal_tick_std,
    "support_heal_loop": build_support_aura_loop_std,
    "support_buff_loop": build_support_aura_loop_std,
    "summon_appear": build_summon_appear_std,
    "summon_presence_loop": build_summon_presence_loop_std,
    "summon_dismiss": build_summon_dismiss_std,
    "combo_link": build_combo_link_std,
    "ui_node_activate": build_ui_node_activate_std,
    "ui_node_ready": build_ui_loop_std,
    "ui_item_glow": build_ui_loop_std,
    "ui_equip_flash": build_ui_equip_flash_std,
    "ui_set_bonus": build_combo_link_std,
    "ui_inventory_full": build_ui_inventory_full_std,
    "ui_item_merge": build_ui_item_merge_std,
    "explore_interact_highlight": build_explore_loop_std,
    "explore_trap_warning": build_explore_loop_std,
    "explore_trap_snap": build_trap_trigger_snap_std,
    "explore_mechanism_on": build_mechanism_switch_std,
    "explore_mechanism_off": build_mechanism_switch_std,
    "explore_chest_lock": build_chest_lock_pop_std,
    "explore_discovery_ping": build_explore_ping_std,
    "settle_star": build_settle_star_pop_std,
    "settle_loop": build_settle_glow_loop_std,
    "reward_pop": build_reward_pop_burst_std,
    "reward_loop": build_reward_float_loop_std,
    "mission_tick": build_mission_progress_tick_std,
    "mission_stamp": build_mission_badge_stamp_std,
    "next_stage": build_next_stage_transition_std,
    "reaction_chain": build_reaction_chain_std,
    "reaction_steam": build_reaction_steam_std,
    "reaction_melt": build_reaction_melt_std,
    "endgame_transition": build_endgame_arena_transition_std,
    "endgame_portal": build_endgame_portal_shift_std,
    "endgame_blink": build_endgame_blink_dash_std,
    "endgame_guard": build_endgame_guard_crack_std,
}


# ------------------------------------------------------------------ 12 套 Hero（手工关键帧）
def _hero_events(frames, release, impact, fade):
    return [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": release},
        {"name": "impact", "frame": impact},
        {"name": "fade_start", "frame": fade},
    ]


def build_hero_fire_nova(cfg):
    f = 24
    events = _hero_events(f, 4, 6, 15)
    layers = [
        _L("pre_ember_halo", 0, "target", 7, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.35], [2, 0.6], [4, 0.85], [6, 0.4]]),
        _L("pre_core_pulse", 2, "target", 5, "add", _glow(3, 0.9, "core"), opacity=[[0, 0.35], [2, 0.85], [4, 0.45]]),
        _L("impact_flash", "impact", "target", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("blast_ring", "impact", "target", 12, "normal", _shockwave([4, 22], [4, 1], "edge", 0.85)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "target", 10, "add", _shockwave([2, 18], [2, 1], "hot", 0.95)),
        _L("impact_star", "impact", "target", 7, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("ember_sparks", "release", "target", 14, "add", _spark(16, (25, 55), 0, 360, (4, 1), (6, 10), 50, "spark")),
        _L("ember_burst", "impact", "target", 13, "add", _burst(18, (25, 52), 0, 360, (7, 11), (2, 1), "streak", "hot", "spark")),
        _L("smoke_debris", {"cue": "fade_start", "offset": -3}, "target", 12, "normal", _debris(6, "px2", (15, 35), 0, 360, 80, 1.2, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 18, "add", _glow(11, 0.55, "hot"), opacity=[[0, 0.5], [8, 0.42], [16, 0.36], [17, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_boss_quake(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 16)
    layers = [
        _L("charge_rumble", 0, "target", 8, "add", _glow(6, 0.4, "hot"), opacity=[[0, 0.35], [3, 0.55], [6, 0.8], [7, 0.35]]),
        _L("charge_core", 2, "target", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.35], [3, 0.9], [5, 0.38]]),
        _L("ground_flash", "impact", "target", 4, "add", _flash("circle", 9, 0.85, "core")),
        _L("ground_wave", "impact", "target", 14, "normal", _shockwave([4, 24], [4, 1], "edge", 0.55)),
        _L("air_wave", "impact", "target", 11, "add", _shockwave([3, 18], [2, 1], "hot", 0.95)),
        _L("roll_star", "impact", "target", 8, "add", _star(8, 2, 15, 22.5, 0.7, "core")),
        _L("rock_sparks", "release", "target", 13, "add", _spark(14, (22, 48), 0, 360, (3, 1), (5, 9), 60, "spark")),
        _L("rock_debris", "impact", "target", 15, "normal", _debris(7, "px2", (12, 28), 0, 360, 75, 1.2, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("dust_plume", {"cue": "fade_start", "offset": -3}, "target", 11, "normal", _debris(5, "px3", (6, 16), -90, 140, -6, 1.4, (7, 10), False, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 17, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.48], [8, 0.4], [15, 0.35], [16, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 34}})


def build_hero_hit_execution(cfg):
    f = 20
    events = _hero_events(f, 3, 4, 12)
    layers = [
        _L("pre_strike_glow", 0, "target", 5, "add", _glow(5, 0.5, "hot"), opacity=[[0, 0.35], [2, 0.75], [4, 0.4]]),
        _L("slash_arc", "impact", "target", 5, "add", _hit_arc((6, 19), (4, 1), 120, 0, 0.7, "hot"), angle_deg="${direction_deg}"),
        _L("impact_flash", "impact", "target", 2, "add", _flash("circle", 8, 0.85, "core")),
        _L("execution_star", "impact", "target", 6, "add", _star(8, 2, 17, 30, 0.68, "core")),
        _L("shock_ring", "impact", "target", 10, "normal", _shockwave([3, 20], [3, 1], "edge", 0.9)),
        _L("stun_stars", "impact", "target", 9, "normal", _hit_star(3, (5, 9), 2, 22, 0.55, 0, "spark")),
        _L("spark_fan", "impact", "target", 9, "add", _spark(16, (25, 52), 0, 120, (4, 1), (4, 8), 50, "spark"), angle_deg="${direction_deg}"),
        _L("smoke_puff", {"cue": "fade_start", "offset": -2}, "target", 10, "normal", _debris(5, "px2", (10, 24), 0, 140, 60, 1.3, (7, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 16, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.4], [13, 0.35], [15, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_laser_judgement(cfg):
    f = 24
    events = _hero_events(f, 6, 6, 18)
    layers = [
        _L("charge_halo", 0, "origin", 8, "add", _glow(9, 0.7, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.35], [3, 0.7], [5, 0.9], [6, 0.38]]),
        _L("charge_core", 0, "origin", 7, "add", _glow(4.5, 0.95, "core"), opacity=[[0, 0.35], [3, 0.9], [5, 0.55]]),
        _L("beam_main", "release", "origin", 11, "add", _beam(40, (5, 2), 0.4, 0, "steady", 2, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("muzzle_flash", "impact", "origin", 3, "add", _flash("circle", 7, 0.9, "core")),
        _L("muzzle_star", "impact", "origin", 5, "add", _star(6, 1, 10, 15, 0.7, "core")),
        _L("origin_ring", "release", "origin", 8, "normal", _shockwave([2, 12], [2, 1], "edge", 1.0)),
        _L("beam_sparks", "release", "origin", 14, "add", _spark(14, (25, 48), 0, 28, (4, 1), (8, 14), 0, "hot"), angle_deg="${direction_deg}"),
        _L("afterglow", "release", "origin", 18, "add", _glow(8, 0.55, "hot"), opacity=[[0, 0.5], [9, 0.4], [16, 0.35], [17, 0.34]]),
    ]
    anchors = {"origin": {"x": 16, "y": 32}, "target": {"x": 52, "y": 32}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors)


def build_hero_lightning_tempest(cfg):
    f = 22
    events = _hero_events(f, 3, 4, 13)
    layers = [
        _L("storm_charge", 0, "target", 5, "add", _glow(6, 0.5, "hot"), opacity=[[0, 0.35], [2, 0.7], [4, 0.38]]),
        _L("bolt_primary", "impact", "target", 9, "add", _lightning((0, -26), (0, 0), 6, 3, 6, 2, 2, "core", "glow"), angle_deg="${direction_deg}"),
        _L("bolt_branch", {"cue": "impact", "offset": 1}, "target", 8, "add", _lightning((0, -22), (0, -3), 5, 2, 5, 1, 2, "hot", "glow"), opacity=[[0, 1.0], [2, 0.7], [7, 0.25]], angle_deg="${direction_deg}"),
        _L("impact_flash", "impact", "target", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("storm_glow", "impact", "target", 11, "add", _glow(11, 0.55, "hot"), opacity=[[0, 0.8], [4, 0.5], [10, 0.2]]),
        _L("impact_star", "impact", "target", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("shock_ring", "impact", "target", 11, "normal", _shockwave([3, 19], [2, 1], "edge", 0.9)),
        _L("arc_sparks", "impact", "target", 10, "add", _spark(16, (20, 45), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("smoke_debris", "impact", "target", 12, "normal", _debris(6, "px2", (10, 25), 0, 360, 80, 1.2, (6, 10), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.38], [16, 0.34], [17, 0.34]]),
    ]
    anchors = {"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 34}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors)


def build_hero_lightning_storm(cfg):
    f = 24
    events = _hero_events(f, 3, 5, 15)
    layers = [
        _L("sky_glow", 0, "target", 6, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.35], [2, 0.55], [5, 0.78], [6, 0.35]]),
        _L("bolt_a", "impact", "target", 10, "add", _lightning((0, -26), (0, 0), 6, 3, 6, 2, 2, "core", "glow"), angle_deg="${direction_deg}"),
        _L("bolt_b", {"cue": "impact", "offset": 2}, "target", 9, "add", _lightning((0, -24), (0, -4), 5, 2, 5, 1, 2, "hot", "glow"), opacity=[[0, 1.0], [3, 0.65], [8, 0.25]], angle_deg="${direction_deg}"),
        _L("flash_a", "impact", "target", 4, "add", _flash("star", 10, 0.85, "core")),
        _L("storm_glow", "impact", "target", 13, "add", _glow(11, 0.55, "hot"), opacity=[[0, 0.8], [5, 0.5], [12, 0.2]]),
        _L("star_a", "impact", "target", 7, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("ring_a", "impact", "target", 12, "normal", _shockwave([3, 20], [2, 1], "edge", 0.9)),
        _L("sparks_a", "impact", "target", 11, "add", _spark(16, (20, 45), 0, 360, (3, 1), (4, 9), 40, "spark")),
        _L("debris_a", "impact", "target", 13, "normal", _debris(6, "px2", (10, 25), 0, 360, 80, 1.2, (7, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 19, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [9, 0.38], [17, 0.34], [18, 0.34]]),
    ]
    anchors = {"origin": {"x": 32, "y": 8}, "target": {"x": 32, "y": 34}}
    return _vfx_recipe(cfg, layers=layers, events=events, anchors=anchors)


def build_hero_frost_prison(cfg):
    f = 24
    events = _hero_events(f, 4, 6, 15)
    layers = [
        _L("cold_charge", 0, "origin", 7, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.35], [3, 0.65], [5, 0.88], [6, 0.38]]),
        _L("core_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("frost_ring", "impact", "origin", 12, "normal", _shockwave([3, 21], [3, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 18], [2, 1], "hot", 0.95)),
        _L("crystal_star", "impact", "origin", 7, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("ice_shards", "impact", "origin", 9, "normal", _hit_star(5, (4, 9), 2, 20, 0.55, 0, "spark")),
        _L("frost_sparks", "impact", "origin", 9, "add", _spark(10, (20, 42), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("frost_mist", {"cue": "fade_start", "offset": -3}, "origin", 12, "normal", _burst(7, (6, 14), -90, 130, (8, 12), (2, 1), "dot", "spark", None, -6, 1.4)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.5], [8, 0.4], [16, 0.34], [17, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_heal_sanctuary(cfg):
    f = 24
    events = [
        {"name": "windup", "frame": 0},
        {"name": "release", "frame": 6},
        {"name": "impact", "frame": 7},
        {"name": "fade_start", "frame": 16},
    ]
    layers = [
        _L("sanctuary_aura", 0, "origin", f, "add", _glow(10, 0.58, "hot"), opacity=[[0, 0.25], [4, 0.55], [12, 0.45], [23, 0.25]]),
        _L("prayer_glow", 2, "origin", 6, "add", _glow(5, 0.7, "core"), opacity=[[0, 0.2], [2, 0.65], [5, 0.35]]),
        _L("release_flash", "release", "origin", 3, "add", _flash("star", 8, 0.75, "core")),
        _L("soft_impact_glow", "impact", "origin", 5, "add", _glow(6, 0.35, "core"), opacity=[[0, 0.45], [2, 0.32], [4, 0.2]]),
        _L("sanctuary_ring", "release", "origin", 11, "normal", _shockwave([3, 18], [3, 1], "edge", 1.0)),
        _L("blessing_stars", "release", "origin", 9, "normal", _hit_star(4, (4, 8), 1, 18, 0.55, 0, "spark")),
        _L("rising_motes", "release", "origin", 15, "add", _burst(10, (8, 18), -90, 130, (10, 15), (2, 1), "dot", "spark", None, -8, 1.2)),
        _L("leaf_sparks", "release", "origin", 12, "add", _spark(8, (10, 24), 0, 360, (2, 1), (5, 10), -4, "spark")),
        _L("afterglow", "release", "origin", 18, "add", _glow(9, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.4], [15, 0.28], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}})


def build_hero_portal_gate(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 16)
    layers = [
        _L("rune_charge", 0, "origin", 8, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.35], [3, 0.6], [5, 0.88], [6, 0.38]]),
        _L("gate_outer_ring", "release", "origin", 17, "normal", _shockwave([5, 21], [3, 2], "edge", 1.0)),
        _L("gate_inner_ring", "impact", "origin", 13, "add", _shockwave([3, 12], [2, 1], "hot", 1.0)),
        _L("gate_core", "impact", "origin", 18, "add", _glow(9, 0.65, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.45], [6, 0.7], [12, 0.52], [17, 0.36]]),
        _L("rune_stars", "impact", "origin", 11, "normal", _hit_star(4, (5, 9), 1, 18, 0.5, 0, "spark")),
        _L("summon_wisps", "release", "origin", 15, "add", _burst(8, (6, 16), -90, 140, (10, 15), (2, 1), "dot", "spark", None, -6, 1.4)),
        _L("warp_sparks", "release", "origin", 12, "add", _spark(8, (10, 24), 0, 360, (2, 1), (4, 9), 0, "spark")),
        _L("afterglow", "release", "origin", 19, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.52], [15, 0.4], [18, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_coin_fountain(cfg):
    f = 20
    events = _hero_events(f, 3, 4, 12)
    layers = [
        _L("pre_glint", 0, "origin", 5, "add", _glow(4, 0.5, "hot"), opacity=[[0, 0.35], [2, 0.82], [4, 0.38]]),
        _L("reward_flash", "impact", "origin", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("reward_ring", "impact", "origin", 9, "normal", _shockwave([2, 15], [2, 1], "edge", 1.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 8, "add", _shockwave([2, 11], [2, 1], "hot", 1.0)),
        _L("spark_shower", "impact", "origin", 10, "add", _spark(12, (22, 42), 0, 360, (3, 1), (4, 8), 45, "spark")),
        _L("coin_stars", "impact", "origin", 10, "normal", _hit_star(4, (4, 8), 1, 24, 0.5, 0, "spark")),
        _L("coin_motes", "release", "origin", 12, "add", _burst(8, (8, 20), -90, 140, (8, 12), (2, 1), "dot", "spark", None, -6, 1.2)),
        _L("afterglow", "impact", "origin", 16, "add", _glow(8, 0.55, "hot"), opacity=[[0, 0.46], [6, 0.4], [14, 0.35], [15, 0.34]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 24, "y": 24}, "target": {"x": 24, "y": 24}}, width=48, height=48)


def build_hero_poison_miasma(cfg):
    f = 24
    events = _hero_events(f, 4, 5, 15)
    layers = [
        _L("miasma_charge", 0, "origin", 7, "add", _glow(6, 0.42, "hot"), opacity=[[0, 0.35], [3, 0.55], [5, 0.78], [6, 0.36]]),
        _L("toxic_cloud", "impact", "origin", 19, "normal", _burst(14, (6, 14), -90, 140, (16, 22), (3, 2), "dot", "smoke", None, -3, 1.3)),
        _L("bubble_pop", "release", "origin", 18, "add", _burst(9, (5, 12), -90, 160, (10, 16), (2, 1), "dot", "spark", None, -3, 1.5)),
        _L("cloud_glow", "impact", "origin", 19, "add", _glow(14, 0.5, "hot"), opacity=[[0, 0.38], [6, 0.52], [14, 0.42], [18, 0.34]]),
        _L("acid_drips", "impact", "origin", 12, "normal", _debris(6, "px2", (6, 14), 90, 80, 40, 1.0, (8, 12), False, "dark"), role_map={"dark": "edge"}),
        _L("spore_spray", "release", "origin", 13, "add", _spark(9, (8, 20), 0, 360, (2, 1), (4, 9), -2, "spark")),
        _L("fade_spores", {"cue": "fade_start", "offset": -3}, "origin", 12, "add", _burst(6, (4, 10), -90, 120, (8, 11), (1, 1), "dot", "spark", None, -4, 1.4)),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_combo_surge(cfg):
    f = 20
    events = [
        {"name": "tick", "frame": 0},
        {"name": "release", "frame": 2},
        {"name": "impact", "frame": 3},
        {"name": "fade_start", "frame": 11},
    ]
    layers = [
        _L("plate_glow", "tick", "plate", 4, "add", _glow(16, 0.8, "hot"), opacity=[[0, 0.85], [2, 0.65], [3, 0.25]], part="plate"),
        _L("plate", "impact", "plate", 17, "normal", _flash("rect", 23, 0.85, "outline"), part="plate"),
        _L("plate_hold", "impact", "plate", 17, "normal", _glow(15, 0.8, "outline"), opacity=[[0, 0.5], [5, 0.46], [12, 0.38], [16, 0.34]], part="plate"),
        _L("plate_ring", "impact", "plate", 8, "add", _shockwave([6, 18], [3, 1], "edge", 0.6), part="plate"),
        _L("flash_burst", "release", "origin", 3, "add", _flash("star", 18, 0.9, "hot"), part="plate"),
        _L("impact_star", "impact", "origin", 6, "add", _star(8, 2, 17, 0, 0.65, "hot"), part="plate"),
        _L("combo_sparks", "release", "origin", 8, "add", _spark(14, (20, 40), 0, 360, (3, 1), (3, 7), 30, "spark"), part="plate"),
        _L("surge_afterglow", "impact", "origin", 17, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.38], [14, 0.34], [16, 0.34]], part="plate"),
        _L("digits", "impact", "origin", 17, "normal", _combo_number(25, 2, 1.5, 1.0, 4, 1, 1.5, "core", "outline"), part="digits"),
    ]
    template_extra = {
        "export": {"parts": [
            {"name": "plate", "layers": ["plate_glow", "plate", "plate_hold", "plate_ring", "flash_burst", "impact_star", "combo_sparks", "surge_afterglow"]},
            {"name": "digits", "layers": ["digits"]},
        ]}
    }
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 36, "y": 24}, "plate": {"x": 36, "y": 24}}, width=72, height=48, pivot={"x": 36, "y": 24}, template_extra=template_extra)


def build_hero_dash_surge(cfg):
    f = 24
    events = _hero_events(f, 4, 5, 17)
    layers = [
        _L("pre_crouch_halo", 0, "origin", 6, "add", _glow(5, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.55], [4, 0.9], [5, 0.4]]),
        _L("pre_core_pulse", 1, "origin", 5, "add", _glow(3, 0.85, "core"), opacity=[[0, 0.25], [2, 0.8], [4, 0.45]]),
        _L("burst_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.88, "core")),
        _L("dash_ring", "impact", "origin", 11, "normal", _shockwave([3, 18], [3, 1], "edge", 0.8)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 9, "add", _shockwave([2, 15], [2, 1], "hot", 0.9)),
        _L("speed_sparks", "release", "origin", 14, "add", _spark(16, (28, 55), 0, 40, (4, 1), (7, 12), 0, "hot"), angle_deg="${direction_deg}"),
        _L("speed_burst", "impact", "origin", 12, "add", _burst(14, (24, 48), 0, 50, (6, 10), (2, 1), "streak", "hot", "spark"), angle_deg="${direction_deg}"),
        _L("echo_glow", "impact", "target", 10, "add", _glow(6, 0.55, "hot"), opacity=[[0, 0.55], [4, 0.35], [9, 0.2]]),
        _L("echo_star", "impact", "target", 6, "add", _star(8, 2, 9, 0, 0.65, "core")),
        _L("dust_trail", {"cue": "fade_start", "offset": -3}, "origin", 10, "normal", _debris(6, "px2", (10, 22), 180, 70, 40, 1.2, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 18, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.5], [8, 0.36], [16, 0.26], [17, 0.22]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 22, "y": 32}, "target": {"x": 44, "y": 32}})


def build_hero_dodge_blink(cfg):
    f = 22
    events = _hero_events(f, 4, 5, 15)
    layers = [
        _L("pre_glint", 0, "origin", 6, "add", _glow(4, 0.5, "hot"), opacity=[[0, 0.2], [2, 0.6], [4, 0.95], [5, 0.4]]),
        _L("vanish_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.85, "core")),
        _L("vanish_ring", "impact", "origin", 8, "normal", _shockwave([2, 13], [2, 1], "edge", 1.0)),
        _L("smoke_puff", "release", "origin", 12, "normal", _debris(5, "px2", (8, 18), 180, 80, 20, 1.4, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("echo_afterimage", "impact", "origin", 10, "add", _glow(5, 0.5, "hot"), opacity=[[0, 0.55], [4, 0.32], [9, 0.18]]),
        _L("blink_flash", "impact", "target", 2, "add", _flash("star", 7, 0.82, "core")),
        _L("blink_ring", "impact", "target", 10, "normal", _shockwave([2, 15], [2, 1], "edge", 1.0)),
        _L("blink_star", "impact", "target", 6, "add", _star(8, 2, 8, 0, 0.65, "core")),
        _L("sleek_sparks", "release", "origin", 12, "add", _spark(12, (22, 44), 0, 24, (3, 1), (6, 10), 15, "spark")),
        _L("afterglow", "impact", "target", 17, "add", _glow(8, 0.5, "hot"), opacity=[[0, 0.5], [8, 0.38], [15, 0.28], [16, 0.24]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 20, "y": 32}, "target": {"x": 44, "y": 32}})


def build_hero_grapple_hook(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_aim_glow", 0, "origin", 7, "add", _glow(5, 0.5, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_aim_core", 1, "origin", 6, "add", _glow(3, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("hook_beam", "release", "origin", 16, "add", _beam(37, (4, 2), 0.25, 0, "steady", 2, (0, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("muzzle_flash", "impact", "origin", 3, "add", _flash("star", 7, 0.85, "core")),
        _L("muzzle_ring", "release", "origin", 8, "normal", _shockwave([2, 10], [2, 1], "edge", 1.0)),
        _L("hook_flash", "impact", "target", 3, "add", _flash("star", 7, 0.85, "core")),
        _L("hook_ring", "impact", "target", 10, "normal", _shockwave([2, 11], [2, 1], "edge", 1.0)),
        _L("hook_star", "impact", "target", 7, "add", _star(8, 2, 8, 0, 0.68, "core")),
        _L("pull_sparks", "impact", "target", 10, "add", _spark(12, (18, 34), 180, 40, (3, 1), (5, 9), 10, "hot")),
        _L("counter_pull", "release", "target", 12, "add", _burst(8, (5, 14), 180, 30, (8, 12), (2, 1), "streak", "hot", "spark")),
        _L("dust_pull", "impact", "origin", 10, "normal", _debris(5, "px2", (8, 18), 180, 80, 40, 1.2, (8, 12), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "target", 18, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.48], [8, 0.36], [16, 0.28], [17, 0.24]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 12, "y": 32}, "target": {"x": 50, "y": 34}})


def build_hero_rift_gate(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_rune_glow", 0, "origin", 7, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_rune_core", 1, "origin", 6, "add", _glow(3, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("rift_crack", "release", "origin", 16, "add", _lightning((0, -16), (0, 16), 3, 2, 4, 2, 2, "core", "glow")),
        _L("rift_crack_echo", "impact", "origin", 12, "add", _lightning((0, -12), (0, 12), 3, 1, 3, 1, 2, "hot", "glow"), opacity=[[0, 1.0], [3, 0.7], [11, 0.22]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("rift_ring", "impact", "origin", 12, "normal", _shockwave([5, 13], [3, 1], "edge", 2.0)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 10], [2, 1], "hot", 2.0)),
        _L("rift_star", "impact", "target", 6, "add", _star(8, 2, 9, 0, 0.68, "core")),
        _L("pull_motes", "release", "target", 14, "add", _burst(10, (5, 12), 180, 40, (8, 12), (2, 1), "dot", "hot", "spark")),
        _L("arc_sparks", "impact", "origin", 11, "add", _spark(14, (18, 40), 0, 360, (3, 1), (6, 10), 15, "hot")),
        _L("rift_debris", {"cue": "fade_start", "offset": -3}, "origin", 10, "normal", _debris(5, "px2", (8, 18), 0, 360, 40, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", 18, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.48], [8, 0.34], [16, 0.25], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 26, "y": 32}, "target": {"x": 38, "y": 32}})


def build_hero_warp_circle(cfg):
    f = 22
    events = _hero_events(f, 4, 5, 14)
    layers = [
        _L("pre_ring_glow", 0, "origin", 6, "add", _glow(6, 0.45, "hot"), opacity=[[0, 0.2], [2, 0.58], [4, 0.9], [5, 0.4]]),
        _L("pre_core_pulse", 1, "origin", 5, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [2, 0.85], [4, 0.45]]),
        _L("gate_ring_outer", "impact", "origin", 17, "normal", _shockwave([5, 21], [3, 2], "edge", 1.0)),
        _L("gate_ring_inner", {"cue": "impact", "offset": 1}, "origin", 14, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("gate_core", "impact", "origin", 17, "add", _glow(10, 0.58, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.42], [6, 0.68], [12, 0.48], [16, 0.28]]),
        _L("orbit_stars", "impact", "origin", 10, "normal", _hit_star(4, (5, 9), 1, 18, 0.5, 0, "spark")),
        _L("warp_motes", "release", "origin", 14, "add", _burst(10, (5, 13), -90, 140, (10, 13), (2, 1), "dot", "spark", None, -5, 1.4)),
        _L("warp_sparks", "release", "origin", 11, "add", _spark(12, (12, 26), 0, 360, (3, 1), (5, 9), 0, "spark")),
        _L("flash_star", "impact", "origin", 3, "add", _flash("star", 8, 0.82, "core")),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.46], [8, 0.32], [15, 0.24], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_curtain_wipe(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_glow", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("curtain_outer", "impact", "origin", 14, "normal", _shockwave([6, 42], [6, 2], "edge", 0.5)),
        _L("curtain_inner", {"cue": "impact", "offset": 1}, "origin", 12, "add", _shockwave([4, 34], [3, 1], "hot", 0.5)),
        _L("curtain_glow", "impact", "origin", 18, "add", _glow(16, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.34], [16, 0.28], [17, 0.24]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("sweep_sparks", "release", "origin", 13, "add", _spark(14, (22, 44), 0, 30, (4, 1), (7, 12), 0, "hot")),
        _L("smooth_motes", "impact", "origin", 14, "add", _burst(10, (6, 14), -90, 150, (9, 13), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("back_glints", "release", "origin", 12, "add", _spark(8, (10, 22), 180, 30, (3, 1), (5, 8), 0, "spark")),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 48, "y": 24}, "target": {"x": 48, "y": 24}}, width=96, height=48, pivot={"x": 48, "y": 24})


def build_hero_boss_telegraph(cfg):
    f = 24
    events = _hero_events(f, 8, 10, 19)
    layers = [
        _L("pre_halo", 0, "origin", 11, "add", _glow(12, 0.48, "hot"), opacity=[[0, 0.2], [4, 0.55], [8, 0.95], [10, 0.4]]),
        _L("pre_core", 2, "origin", 9, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.2], [4, 0.7], [8, 0.98], [9, 0.4]]),
        _L("pre_warning_ring", "release", "origin", 6, "normal", _shockwave([10, 17], [2, 1], "edge", 1.0)),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("impact_ring", "impact", "origin", 12, "normal", _shockwave([4, 20], [4, 1], "edge", 0.95)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 0.95)),
        _L("impact_star", "impact", "origin", 6, "add", _star(8, 2, 18, 22.5, 0.7, "core")),
        _L("blast_sparks", "impact", "origin", 11, "add", _spark(14, (18, 36), 0, 360, (3, 1), (4, 8), 30, "spark")),
        _L("smoke_debris", "impact", "origin", 13, "normal", _debris(5, "px2", (10, 22), 0, 360, 60, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("afterglow", "impact", "origin", f - 10, "add", _glow(11, 0.52, "hot"), opacity=[[0, 0.48], [5, 0.36], [12, 0.26], [f - 11, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_boss_slam(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("windup_glow", 0, "origin", 8, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.9], [6, 0.4]]),
        _L("core_pulse", 1, "origin", 7, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("ground_ring", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 0.7)),
        _L("inner_ring", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 16], [2, 1], "hot", 0.7)),
        _L("slam_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("chunk_burst", "impact", "origin", 12, "add", _burst(16, (18, 36), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 50, 1.0)),
        _L("rubble_debris", "impact", "origin", 14, "normal", _debris(7, "px2", (12, 26), -90, 140, 90, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("dust_plume", {"cue": "fade_start", "offset": -3}, "origin", 9, "normal", _burst(8, (6, 14), -90, 140, (8, 11), (2, 1), "dot", "smoke", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", f - 6, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.45], [8, 0.32], [16, 0.24], [17, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_boss_beam_sweep(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("charge_halo", 0, "origin", 8, "add", _glow(9, 0.7, "hot", "quad", "ease_in_out_sine"), opacity=[[0, 0.2], [4, 0.7], [6, 0.95], [7, 0.4]]),
        _L("charge_core", 0, "origin", 7, "add", _glow(4.5, 0.95, "core"), opacity=[[0, 0.25], [4, 0.9], [6, 0.55]]),
        _L("beam_main", "release", "origin", 12, "add", _beam(39, (5, 2), 0.4, 18, "steady", 2, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("muzzle_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("muzzle_ring", "release", "origin", 8, "normal", _shockwave([2, 12], [2, 1], "edge", 1.0)),
        _L("muzzle_star", "impact", "origin", 5, "add", _star(6, 1, 10, 15, 0.7, "core")),
        _L("sweep_sparks", "release", "origin", 13, "add", _spark(14, (24, 44), 0, 28, (4, 1), (8, 13), 0, "hot")),
        _L("target_scorch", "impact", "target", 10, "normal", _shockwave([2, 9], [2, 1], "edge", 1.0)),
        _L("target_glow", "impact", "target", 13, "add", _glow(7, 0.5, "hot"), opacity=[[0, 0.45], [6, 0.32], [12, 0.22]]),
        _L("afterglow", "impact", "origin", 17, "add", _glow(8, 0.52, "hot"), opacity=[[0, 0.5], [9, 0.34], [15, 0.24], [16, 0.18]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 16, "y": 32}, "target": {"x": 52, "y": 32}})


def build_hero_boss_enrage(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.95], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("roar_ring_outer", "impact", "origin", 13, "normal", _shockwave([4, 21], [4, 1], "edge", 0.95)),
        _L("roar_ring_inner", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([3, 15], [2, 1], "hot", 0.95)),
        _L("roar_star", "impact", "origin", 6, "add", _star(8, 2, 18, 22.5, 0.7, "core")),
        _L("rage_burst", "impact", "origin", 12, "add", _burst(16, (18, 36), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 20, 1.0)),
        _L("rage_sparks", "impact", "origin", 11, "add", _spark(14, (18, 34), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("smoke_ring", "impact", "origin", 12, "normal", _burst(8, (8, 16), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("embers_up", "release", "origin", 14, "add", _burst(10, (8, 18), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.52, "hot"), opacity=[[0, 0.48], [7, 0.34], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_boss_ultimate(cfg):
    f = 24
    events = _hero_events(f, 8, 10, 19)
    layers = [
        _L("pre_core_halo", 0, "origin", 11, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.2], [4, 0.55], [8, 0.95], [10, 0.4]]),
        _L("pre_core", 2, "origin", 9, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.2], [4, 0.7], [7, 0.98], [8, 0.4]]),
        _L("pre_pulse_ring", "release", "origin", 6, "normal", _shockwave([8, 20], [2, 1], "edge", 0.6)),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("fullscreen_ring_outer", "impact", "origin", 13, "normal", _shockwave([6, 42], [5, 2], "edge", 0.5)),
        _L("fullscreen_ring_inner", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([4, 34], [3, 1], "hot", 0.5)),
        _L("ultimate_star", "impact", "origin", 6, "add", _star(8, 2, 18, 22.5, 0.7, "core")),
        _L("radial_burst", "impact", "origin", 12, "add", _burst(18, (20, 40), 0, 360, (6, 10), (2, 1), "streak", "hot", "spark", 10, 1.0)),
        _L("screen_sparks", "impact", "origin", 11, "add", _spark(16, (18, 38), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("ultimate_motes", "release", "origin", 14, "add", _burst(12, (6, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", 14, "add", _glow(14, 0.5, "hot"), opacity=[[0, 0.48], [6, 0.34], [12, 0.26], [13, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 48, "y": 24}, "target": {"x": 48, "y": 24}}, width=96, height=48, pivot={"x": 48, "y": 24})


def build_hero_boss_finisher(cfg):
    f = 24
    events = _hero_events(f, 6, 8, 18)
    layers = [
        _L("pre_halo_origin", 0, "origin", 10, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.2], [4, 0.55], [6, 0.95], [8, 0.4]]),
        _L("pre_core_origin", 1, "origin", 8, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [4, 0.9], [7, 0.98], [8, 0.4]]),
        _L("verdict_beam", "release", "origin", 13, "add", _beam(34, (6, 2), 0.4, 0, "steady", 2, (0, 2), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("origin_flash", "release", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("origin_ring", "release", "origin", 8, "normal", _shockwave([2, 11], [2, 1], "edge", 1.0)),
        _L("target_flash", "impact", "target", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("verdict_ring", "impact", "target", 12, "normal", _shockwave([3, 17], [3, 1], "edge", 0.8)),
        _L("verdict_inner", {"cue": "impact", "offset": 1}, "target", 10, "add", _shockwave([2, 12], [2, 1], "hot", 0.85)),
        _L("target_star", "impact", "target", 6, "add", _star(8, 2, 15, 22.5, 0.7, "core")),
        _L("shard_burst", "impact", "target", 11, "add", _burst(14, (18, 34), -90, 140, (7, 10), (2, 1), "streak", "hot", "spark", 60, 1.0)),
        _L("ground_debris", "impact", "target", 12, "normal", _debris(6, "px2", (10, 22), -90, 130, 70, 1.2, (8, 11), True, "dark"), role_map={"dark": "smoke"}),
        _L("dust_plume", {"cue": "fade_start", "offset": -3}, "target", 9, "normal", _burst(8, (6, 14), -90, 140, (8, 11), (2, 1), "dot", "smoke", None, -3, 1.3)),
        _L("afterglow", "impact", "target", 16, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.46], [7, 0.34], [14, 0.25], [15, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 14}, "target": {"x": 32, "y": 42}})


def build_hero_shield_burst(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(10, 0.5, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("shield_ring_outer", "impact", "origin", 13, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("shield_ring_inner", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("shield_star", "impact", "origin", 6, "add", _star(8, 2, 18, 22.5, 0.7, "core")),
        _L("shield_hexes", "impact", "origin", 10, "normal", _hit_star(6, (4, 9), 2, 30, 0.5, 0, "spark")),
        _L("shield_burst", "impact", "origin", 12, "add", _burst(14, (16, 32), 0, 360, (6, 10), (2, 1), "dot", "hot", "spark")),
        _L("ward_glints", "impact", "origin", 11, "add", _spark(10, (16, 30), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("shield_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "spark", None, -3, 1.3)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.52, "hot"), opacity=[[0, 0.48], [8, 0.34], [16, 0.26], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_revive_miracle(cfg):
    f = 24
    events = _hero_events(f, 7, 8, 18)
    layers = [
        _L("pre_candle_glow", 0, "origin", 9, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.2], [4, 0.55], [7, 0.95], [8, 0.4]]),
        _L("pre_core", 1, "origin", 8, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [4, 0.9], [7, 0.98], [8, 0.4]]),
        _L("pre_ring", "release", "origin", 6, "normal", _shockwave([8, 16], [2, 1], "edge", 1.0)),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("revive_ring_outer", "impact", "origin", 13, "normal", _shockwave([4, 21], [4, 1], "edge", 0.95)),
        _L("revive_ring_inner", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([3, 15], [2, 1], "hot", 0.95)),
        _L("revive_star", "impact", "origin", 6, "add", _star(8, 2, 18, 22.5, 0.72, "core")),
        _L("holy_cross", "impact", "origin", 9, "add", _hit_star(4, (6, 12), 2, 0, 0.25, 0, "hot")),
        _L("rising_motes", "release", "origin", 14, "add", _burst(14, (8, 18), -90, 140, (10, 14), (2, 1), "dot", "hot", "spark", -5, 1.4)),
        _L("feather_sparks", "impact", "origin", 12, "add", _spark(12, (14, 28), 0, 360, (3, 1), (5, 9), 0, "spark")),
        _L("revive_motes", "impact", "origin", 13, "add", _burst(10, (6, 14), -90, 160, (9, 12), (2, 1), "dot", "spark", None, -4, 1.3)),
        _L("afterglow", "impact", "origin", 16, "add", _glow(11, 0.52, "hot"), opacity=[[0, 0.48], [7, 0.35], [14, 0.25], [15, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_lifesteal_drain(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_glow_origin", 0, "origin", 7, "add", _glow(7, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core_origin", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("drain_link", "release", "target", 13, "add", _beam(32, (5, 2), 0.4, 0, "steady", 2, (2, 0), 0, "core", "glow"), angle_deg="${direction_deg}"),
        _L("origin_flash", "impact", "origin", 3, "add", _flash("star", 8, 0.85, "core")),
        _L("origin_ring", "impact", "origin", 10, "normal", _shockwave([2, 12], [2, 1], "edge", 1.0)),
        _L("target_flash", "impact", "target", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("target_ring", "impact", "target", 10, "normal", _shockwave([2, 8], [2, 1], "edge", 1.0)),
        _L("blood_pull", "release", "target", 13, "add", _burst(12, (10, 20), 180, 45, (8, 12), (2, 1), "dot", "hot", "spark")),
        _L("drain_motes", "impact", "origin", 13, "add", _burst(10, (8, 16), -90, 150, (9, 12), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("dark_sparks", "impact", "target", 10, "add", _spark(10, (12, 24), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("target_glow", "impact", "target", 14, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.45], [6, 0.32], [13, 0.22]]),
        _L("afterglow_origin", "impact", "origin", 18, "add", _glow(9, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.34], [15, 0.25], [17, 0.25]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 16, "y": 32}, "target": {"x": 48, "y": 32}})


def build_hero_heal_bloom(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(10, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.82, "core")),
        _L("bloom_ring_outer", "impact", "origin", 13, "normal", _shockwave([4, 21], [4, 1], "edge", 0.95)),
        _L("bloom_ring_inner", {"cue": "impact", "offset": 1}, "origin", 11, "add", _shockwave([3, 15], [2, 1], "hot", 0.95)),
        _L("bloom_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.68, "core")),
        _L("petal_burst", "impact", "origin", 12, "add", _burst(16, (12, 24), 0, 360, (6, 10), (2, 1), "dot", "hot", "spark", 10, 1.1)),
        _L("heal_motes", "release", "origin", 14, "add", _burst(14, (8, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -5, 1.4)),
        _L("leaf_sparks", "impact", "origin", 11, "add", _spark(10, (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("soft_glow", "impact", "origin", 18, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.42], [6, 0.36], [12, 0.3], [17, 0.32]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_support_chorus(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(5, 0.8, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.82, "core")),
        _L("chorus_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("chorus_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("chorus_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("chorus_echoes", {"cue": "impact", "offset": 2}, "origin", 10, "add", _hit_star(5, (4, 9), 2, 45, 0.5, 0, "core")),
        _L("ally_motes", "release", "origin", 14, "add", _burst(14, (8, 16), -90, 150, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("ally_sparks", "impact", "origin", 11, "add", _spark(12, (14, 28), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("buff_burst", "impact", "origin", 12, "add", _burst(12, (14, 26), 0, 360, (6, 10), (2, 1), "dot", "spark", None, 0, 1.1)),
        _L("sustain_glow", "impact", "origin", 17, "add", _glow(12, 0.5, "hot"), opacity=[[0, 0.42], [6, 0.36], [12, 0.3], [16, 0.30]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_summon_guardian(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("summon_halo", 0, "origin", 8, "add", _glow(12, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("summon_core", 1, "origin", 7, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.5]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("summon_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("summon_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("guardian_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.68, "core")),
        _L("guardian_hexes", "impact", "origin", 10, "normal", _hit_star(6, (4, 9), 2, 30, 0.5, 0, "spark")),
        _L("summon_motes", "release", "origin", 14, "add", _burst(12, (8, 18), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("summon_sparks", "impact", "origin", 11, "add", _spark(10, (16, 30), 0, 360, (3, 1), (4, 8), 15, "spark")),
        _L("guardian_presence", "impact", "origin", 18, "add", _glow(11, 0.48, "hot"), opacity=[[0, 0.42], [6, 0.35], [12, 0.3], [17, 0.30]]),
        _L("fade_motes", {"cue": "fade_start", "offset": -3}, "origin", 9, "add", _burst(8, (6, 12), -90, 140, (9, 12), (2, 1), "dot", "spark", None, -3, 1.3)),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_chest_open_burst(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.98], [6, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("chest_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("chest_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("treasure_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("coin_burst_up", "impact", "origin", 12, "add", _burst(16, (18, 34), -90, 120, (9, 12), (2, 1), "streak", "hot", "spark", 30, 1.0)),
        _L("coin_sparks", "impact", "origin", 11, "add", _spark(14, (18, 36), 0, 360, (3, 1), (4, 8), 50, "spark")),
        _L("gold_motes", "release", "origin", 14, "add", _burst(12, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("glint_burst", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_trap_spike_erupt(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(8, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("trap_ring_outer", "impact", "origin", 12, "normal", _shockwave([3, 21], [4, 1], "edge", 0.8)),
        _L("trap_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([2, 15], [2, 1], "hot", 0.85)),
        _L("spike_burst_up", "impact", "origin", 13, "add", _burst(16, (18, 36), -90, 70, (9, 13), (2, 1), "streak", "hot", "spark", 60, 1.0)),
        _L("side_spikes", "impact", "origin", 12, "add", _burst(10, (14, 28), 0, 50, (8, 11), (2, 1), "streak", "hot", "spark", 50, 1.0)),
        _L("trap_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 60, "spark")),
        _L("smoke_ring", "release", "origin", 12, "normal", _burst(8, (8, 16), 0, 360, (8, 11), (2, 1), "dot", "smoke", None, -2, 1.3)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.46], [8, 0.34], [16, 0.25], [17, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_mechanism_unlock(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("unlock_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("unlock_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("unlock_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.7, "core")),
        _L("gear_hexes", "impact", "origin", 11, "normal", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "spark")),
        _L("gear_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 40, "spark")),
        _L("unlock_motes", "release", "origin", 14, "add", _burst(12, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("unlock_burst", "impact", "origin", 12, "add", _burst(12, (14, 26), 0, 360, (6, 10), (2, 1), "dot", "spark", None, 0, 1.1)),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_stage_clear(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("clear_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("clear_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("clear_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.72, "core")),
        _L("confetti_burst", "impact", "origin", 12, "add", _burst(18, (18, 34), 0, 360, (6, 10), (2, 1), "dot", "hot", "spark", 20, 1.1)),
        _L("confetti_streaks", "impact", "origin", 11, "add", _burst(12, (16, 30), 0, 360, (6, 9), (2, 1), "streak", "spark", None, 10, 1.2)),
        _L("clear_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("rising_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("glint_hexes", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_mission_complete(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("mission_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("mission_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("mission_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.72, "core")),
        _L("mission_marks", "impact", "origin", 10, "add", _hit_star(5, (4, 9), 2, 45, 0.45, 0, "core")),
        _L("mission_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("mission_motes", "release", "origin", 14, "add", _burst(12, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("mission_burst", "impact", "origin", 12, "add", _burst(14, (14, 26), 0, 360, (6, 10), (2, 1), "dot", "spark", None, 0, 1.1)),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_reward_reveal(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 7, "add", _glow(9, 0.45, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 6, "add", _glow(4, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.45]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("reward_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 20], [4, 1], "edge", 1.0)),
        _L("reward_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 14], [2, 1], "hot", 1.0)),
        _L("reward_star", "impact", "origin", 6, "add", _star(8, 2, 16, 22.5, 0.7, "core")),
        _L("reward_rays", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("reward_burst", "impact", "origin", 12, "add", _burst(16, (16, 32), 0, 360, (6, 10), (2, 1), "dot", "hot", "spark", 10, 1.1)),
        _L("reward_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("reward_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("item_float_glints", "impact", "origin", 13, "add", _burst(8, (8, 16), -90, 150, (9, 12), (2, 1), "dot", "spark", None, -2, 1.2)),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.46], [7, 0.34], [15, 0.25], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_reaction_overload(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.98], [6, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("overload_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("overload_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "spark", 1.0)),
        _L("overload_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.72, "core")),
        _L("flame_burst", "impact", "origin", 12, "add", _burst(16, (16, 32), 0, 360, (10, 14), (6, 8), "dot", "hot", "spark", 20, 1.1)),
        _L("arc_streaks", "impact", "origin", 11, "add", _burst(14, (18, 34), 0, 360, (8, 11), (5, 8), "streak", "spark", None, 10, 1.2)),
        _L("overload_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("rising_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("shock_hexes", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "spark")),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_reaction_superconduct(cfg):
    f = 24
    events = _hero_events(f, 5, 6, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [5, 0.95], [6, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [5, 0.98], [6, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 9, 0.85, "core")),
        _L("sc_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("sc_ring_inner", {"cue": "impact", "offset": 1}, "origin", 10, "add", _shockwave([3, 15], [2, 1], "spark", 1.0)),
        _L("sc_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.72, "core")),
        _L("frost_nova", "impact", "origin", 12, "add", _burst(16, (16, 32), 0, 360, (10, 14), (6, 8), "dot", "hot", "spark", 0, 1.1)),
        _L("arc_burst", "impact", "origin", 11, "add", _burst(12, (16, 30), 0, 360, (9, 12), (5, 7), "streak", "spark", None, 0, 1.2)),
        _L("crystal_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 20, "spark")),
        _L("rising_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("sc_hexes", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "spark")),
        _L("afterglow", "impact", "origin", 18, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


def build_hero_reaction_resonance(cfg):
    f = 24
    events = _hero_events(f, 6, 7, 17)
    layers = [
        _L("pre_halo", 0, "origin", 8, "add", _glow(10, 0.48, "hot"), opacity=[[0, 0.2], [3, 0.55], [6, 0.95], [7, 0.4]]),
        _L("pre_core", 1, "origin", 7, "add", _glow(4.5, 0.85, "core"), opacity=[[0, 0.25], [3, 0.9], [6, 0.98], [7, 0.4]]),
        _L("impact_flash", "impact", "origin", 3, "add", _flash("star", 10, 0.85, "core")),
        _L("res_ring_outer", "impact", "origin", 12, "normal", _shockwave([4, 21], [4, 1], "edge", 1.0)),
        _L("res_ring_inner", {"cue": "impact", "offset": 1}, "origin", 12, "add", _shockwave([3, 15], [2, 1], "hot", 1.0)),
        _L("res_star", "impact", "origin", 6, "add", _star(8, 2, 17, 22.5, 0.72, "core")),
        _L("tri_burst", "impact", "origin", 12, "add", _burst(18, (16, 32), 0, 360, (10, 14), (6, 8), "dot", "hot", "spark", 0, 1.1)),
        _L("tri_echoes", "impact", "origin", 10, "add", _hit_star(6, (4, 9), 2, 30, 0.45, 0, "core")),
        _L("trinity_rays", "impact", "origin", 11, "add", _hit_star(3, (5, 10), 2, 0, 0.35, 0, "spark")),
        _L("res_sparks", "impact", "origin", 11, "add", _spark(14, (16, 32), 0, 360, (3, 1), (4, 8), 0, "spark")),
        _L("res_motes", "release", "origin", 14, "add", _burst(10, (8, 16), -90, 160, (10, 14), (2, 1), "dot", "hot", "spark", -4, 1.4)),
        _L("afterglow", "impact", "origin", 17, "add", _glow(11, 0.5, "hot"), opacity=[[0, 0.48], [7, 0.35], [15, 0.26], [16, 0.2]]),
    ]
    return _vfx_recipe(cfg, layers=layers, events=events, anchors={"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}})


HERO_BUILDERS = {
    "fire_nova": build_hero_fire_nova,
    "boss_quake": build_hero_boss_quake,
    "hit_execution": build_hero_hit_execution,
    "laser_judgement": build_hero_laser_judgement,
    "lightning_tempest": build_hero_lightning_tempest,
    "lightning_storm": build_hero_lightning_storm,
    "frost_prison": build_hero_frost_prison,
    "heal_sanctuary": build_hero_heal_sanctuary,
    "portal_gate": build_hero_portal_gate,
    "coin_fountain": build_hero_coin_fountain,
    "poison_miasma": build_hero_poison_miasma,
    "combo_surge": build_hero_combo_surge,
    "dash_surge": build_hero_dash_surge,
    "dodge_blink": build_hero_dodge_blink,
    "grapple_hook": build_hero_grapple_hook,
    "rift_gate": build_hero_rift_gate,
    "warp_circle": build_hero_warp_circle,
    "curtain_wipe": build_hero_curtain_wipe,
    "thunderstorm": build_hero_thunderstorm,
    "sandstorm": build_hero_sandstorm,
    "blizzard": build_hero_blizzard,
    "lava_eruption": build_hero_lava_eruption,
    "ice_field": build_hero_ice_field,
    "sand_vortex": build_hero_sand_vortex,
    "boss_telegraph": build_hero_boss_telegraph,
    "boss_slam": build_hero_boss_slam,
    "boss_beam_sweep": build_hero_boss_beam_sweep,
    "boss_enrage": build_hero_boss_enrage,
    "boss_ultimate": build_hero_boss_ultimate,
    "boss_finisher": build_hero_boss_finisher,
    "status_shield_burst": build_hero_shield_burst,
    "status_revive_miracle": build_hero_revive_miracle,
    "status_lifesteal_drain": build_hero_lifesteal_drain,
    "heal_bloom": build_hero_heal_bloom,
    "support_chorus": build_hero_support_chorus,
    "summon_guardian": build_hero_summon_guardian,
    "skill_unlock": build_hero_skill_unlock,
    "equip_forge": build_hero_equipment_forge,
    "inventory_upgrade": build_hero_inventory_upgrade,
    "explore_chest_open": build_hero_chest_open_burst,
    "explore_trap_erupt": build_hero_trap_spike_erupt,
    "explore_mechanism_unlock": build_hero_mechanism_unlock,
    "settle_stage_clear": build_hero_stage_clear,
    "settle_mission_complete": build_hero_mission_complete,
    "reward_reveal": build_hero_reward_reveal,
    "reaction_overload": build_hero_reaction_overload,
    "reaction_superconduct": build_hero_reaction_superconduct,
    "reaction_resonance": build_hero_reaction_resonance,
}


# ------------------------------------------------------------------ 美术模板（图标/道具/地砖/UI）
def _art_hints(cfg, body, extra=None):
    hints: dict[str, Any] = {
        "body": body,
        "skill_tags": list(cfg["skill_tags"]),
        "use_cases": list(cfg["use_cases"]),
        "genre": list(cfg.get("genre") or GENRE_DEFAULT),
        "phase": list(cfg["phase"]),
        "source_asset_id": cfg.get("source_asset_id", ""),
        "reskin_supported": bool(cfg.get("reskin_supported", False)),
        "local_asset_slot": cfg.get("local_asset_slot", ""),
        "audio_hints": dict(cfg.get("audio_hints") or {}),
    }
    if cfg.get("ownership"):
        hints["ownership"] = cfg["ownership"]
    if extra:
        hints.update(extra)
    return hints


def _art_recipe(cfg, *, template, slots_extra=None, derived=None, tags=None, intent=None):
    tags = list(dict.fromkeys(list(tags or []) + ["factory_v1"] + [f"skill:{s}" for s in cfg["skill_tags"]]))
    return {
        "id": cfg["id"],
        "name": cfg["name"],
        "kind": cfg["kind"],
        "domain": "art",
        "recipe_version": 1,
        "intent": list(dict.fromkeys(list(intent or []) + list(cfg["use_cases"]))),
        "tags": tags,
        "description": cfg["description"],
        "slots": {
            "palette": {"type": "palette", "default": cfg["palette"], "intent": "主题色板"},
            "seed": {"type": "integer", "default": int(cfg.get("seed", 0)), "min": 0, "max": 2147483647},
            **(slots_extra or {}),
        },
        "derived": derived or {},
        "template": template,
    }


def build_art_icon(cfg):
    layers = [
        {"id": "glyph", "origin": "pivot", "atom": {"type": "stencil", "name": cfg["stencil"], "x": "${ox}", "y": "${oy}"}}
    ]
    if cfg.get("glyph"):
        g = cfg["glyph"]
        layers.append({"id": "label", "atom": {
            "type": "text_glyph", "text": g["text"], "x": g.get("x", 10), "y": g.get("y", 1),
            "role": g.get("role", "core"), "scale": g.get("scale", 1), "spacing": g.get("spacing", 1),
        }})
    template = {
        "domain": "art",
        "kind": "art.icon",
        "canvas": {"width": "${size}", "height": "${size}"},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": "${center}", "y": "${center}"},
        "anchors": {"origin": {"x": "${center}", "y": "${center}"}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "usage": "icon", "content_margin": 2},
        "engine_hints": _art_hints(cfg, "icon"),
        "layers": layers,
    }
    slots_extra = {"size": {"type": "integer", "default": 16, "min": 16, "max": 24, "intent": "图标尺寸 16/24"}}
    derived = {"center": "round(size / 2)", "ox": "round((size - 12) / 2)", "oy": "round((size - 12) / 2)"}
    return _art_recipe(cfg, template=template, slots_extra=slots_extra, derived=derived, tags=["icon", cfg["stencil"], "art"], intent=["图标", "道具栏", "背包"])


def build_art_prop(cfg):
    layers = [{"id": "base", "atom": {"type": "stencil", "name": cfg["stencil"], "x": cfg.get("x", 4), "y": cfg.get("y", 4)}}]
    frames = 1
    loop = False
    if cfg.get("animated"):
        frames = 4
        loop = True
        layers = []
        for idx in range(4):
            layers.append({"id": f"base_{idx}", "at": idx, "duration": 1, "atom": {"type": "stencil", "name": cfg["stencil"], "x": cfg.get("x", 4), "y": cfg.get("y", 6)}})
            layers.append({"id": f"fx_{idx}", "at": idx, "duration": 1, "atom": {"type": "stencil", "name": cfg["fx_frames"][idx], "x": cfg.get("fx_x", 4), "y": cfg.get("fx_y", 4)}})
    elif cfg.get("ornament"):
        orn = cfg["ornament"]
        layers.append({"id": "detail", "atom": {"type": "ornament", "ref": orn["ref"], "x": orn["x"], "y": orn["y"], "w": orn["w"], "h": orn["h"], "corners": False}})
    template = {
        "domain": "art",
        "kind": "art.prop",
        "canvas": {"width": 24, "height": 24},
        "timing": {"fps": 24, "frames": frames, "loop": loop},
        "pivot": {"x": 12, "y": 12},
        "anchors": {"origin": {"x": 12, "y": 20}, "base": {"x": 12, "y": 22}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "usage": "prop"},
        "engine_hints": _art_hints(cfg, "prop", {"prop_anchor": "base", **{k: cfg[k] for k in ("anchor_group", "state", "pair_asset") if cfg.get(k) is not None}}),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["prop", cfg["stencil"], "art"], intent=["道具", "场景"])


def build_art_hero_gate(cfg):
    """手工多帧 hero 道具：风痕跃迁门（6 帧手排 wind 动画，3 层/帧）。"""
    frames = int(cfg.get("hero_frames", 6))
    poses = cfg.get("wind_poses") or [
        [("ui_arrow", 14, 12), ("orn_spark", 2, 4)],
        [("ui_arrow", 14, 11), ("orn_spark", 2, 8)],
        [("ui_arrow", 14, 10), ("orn_spark", 3, 2)],
        [("ui_arrow", 14, 11), ("orn_spark", 14, 14)],
        [("ui_arrow", 14, 12), ("orn_spark", 2, 14)],
        [("ui_arrow", 14, 12), ("orn_spark", 14, 2)],
    ]
    layers = []
    for idx in range(frames):
        layers.append({"id": f"gate_base_{idx}", "at": idx, "duration": 1, "atom": {"type": "stencil", "name": cfg.get("stencil", "prop_door"), "x": 4, "y": 5}})
        for j, (name, x, y) in enumerate(poses[idx % len(poses)]):
            layers.append({"id": f"wind_{j}_{idx}", "at": idx, "duration": 1, "atom": {"type": "stencil", "name": name, "x": x, "y": y}})
    template = {
        "domain": "art",
        "kind": "art.prop",
        "canvas": {"width": 24, "height": 24},
        "timing": {"fps": 24, "frames": frames, "loop": True},
        "pivot": {"x": 12, "y": 12},
        "anchors": {"origin": {"x": 12, "y": 20}, "base": {"x": 12, "y": 22}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "usage": "prop"},
        "engine_hints": _art_hints(cfg, "hero_prop", {"prop_anchor": "base", "hero_art": True, "frames": frames}),
        "layers": layers,
    }
    tags = list(cfg.get("art_tags") or ["prop", "hero", "wind_gate", "movement", "art"])
    intent = list(cfg.get("hero_intent") or ["道具", "跃迁门", "位移"])
    return _art_recipe(cfg, template=template, tags=tags, intent=intent)


def build_art_tileset(cfg):
    template = {
        "domain": "art",
        "kind": "art.tileset",
        "canvas": {"width": 16, "height": 16},
        "timing": {"fps": 24, "frames": 16, "loop": False},
        "pivot": {"x": 8, "y": 8},
        "anchors": {"origin": {"x": 8, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {
            "quality": "final",
            "usage": "tileset",
            "tile": {"size": 16, "columns": 4, "rows": 4, "frames": 16, "tileable": True},
            "autotile": {"scheme": "bitmask4", "bits": ["N", "E", "S", "W"], "bit_order": "LSB", "interior_mask": 15},
        },
        "engine_hints": _art_hints(cfg, "tileset", {"tileable": True, "tile_size": 16}),
        "layers": [
            {
                "id": "ground",
                "atom": {
                    "type": "pattern_fill", "x": 0, "y": 0, "w": 16, "h": 16,
                    "pattern": cfg["pattern"], "role_light": "hot", "role_mid": "mid", "role_dark": "dark",
                    "seed": "${seed}", "scale": cfg.get("scale", 2), "tileable": True, "autotile": True,
                },
            }
        ],
    }
    return _art_recipe(cfg, template=template, tags=["tileset", cfg["pattern"], "autotile", "art"], intent=["地砖", "地形", "自动地砖"])


def build_art_ui_panel(cfg):
    layers = [
        {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 44, "h": 44, "role": cfg.get("bg_role", "mid"), "stroke": 3, "stroke_role": "edge", "fill": True}},
        {"id": "inner", "atom": {"type": "rect", "x": 7, "y": 7, "w": 34, "h": 34, "role": "dark", "stroke": 0, "fill": True}},
        {"id": "pattern", "atom": {"type": "pattern_fill", "x": 7, "y": 7, "w": 34, "h": 34, "pattern": cfg.get("pattern", "dots"), "role_light": cfg.get("pattern_role", "edge"), "role_mid": "dark", "role_dark": "dark", "scale": 2, "tileable": True}},
        {"id": "corner", "atom": {"type": "ornament", "ref": cfg.get("ornament", "orn_diamond"), "x": 2, "y": 2, "w": 44, "h": 44, "corners": True}},
    ]
    template = {
        "domain": "art",
        "kind": "art.ui_panel",
        "canvas": {"width": 48, "height": 48},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 24, "y": 24},
        "anchors": {"origin": {"x": 24, "y": 24}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 12, "top": 12, "right": 12, "bottom": 12}, "content_margin": 6, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_panel", {"nine_slice": True}),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["panel", "nine_slice", "ui", "art"], intent=["UI", "面板", "九宫格"])


def build_art_ui_button(cfg):
    layers = [
        {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 28, "h": 12, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}},
        {"id": "gloss", "atom": {"type": "line", "x1": 4, "y1": 4, "x2": 27, "y2": 4, "width": 1, "role": "hot"}},
        {"id": "rivet_l", "atom": {"type": "rect", "x": 4, "y": 8, "w": 2, "h": 2, "role": "edge", "stroke": 0, "fill": True}},
        {"id": "rivet_r", "atom": {"type": "rect", "x": 26, "y": 8, "w": 2, "h": 2, "role": "edge", "stroke": 0, "fill": True}},
    ]
    template = {
        "domain": "art",
        "kind": "art.ui_button",
        "canvas": {"width": 32, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 16, "y": 8},
        "anchors": {"origin": {"x": 16, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 7, "top": 5, "right": 7, "bottom": 5}, "content_margin": 4, "state": "${state}", "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_button", {"nine_slice": True, "states": ["normal", "hover", "pressed", "disabled"]}),
        "layers": layers,
    }
    slots_extra = {"state": {"type": "enum", "default": "normal", "enum": ["normal", "hover", "pressed", "disabled"], "intent": "按钮状态"}}
    return _art_recipe(cfg, template=template, slots_extra=slots_extra, tags=["button", "nine_slice", "ui", "art"], intent=["UI", "按钮", "菜单"])


def build_art_ui_bar_fill(cfg):
    template = {
        "domain": "art",
        "kind": "art.ui_bar",
        "canvas": {"width": 48, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 24, "y": 8},
        "anchors": {"origin": {"x": 24, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 6, "top": 4, "right": 6, "bottom": 4}, "content_margin": 2, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_bar", {"nine_slice": True}),
        "layers": [
            {"id": "fill", "atom": {"type": "rect", "x": 3, "y": 4, "w": 42, "h": 8, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}},
            {"id": "gloss", "atom": {"type": "line", "x1": 5, "y1": 6, "x2": 42, "y2": 6, "width": 1, "role": "core"}},
            {"id": "shade_line", "atom": {"type": "line", "x1": 5, "y1": 10, "x2": 42, "y2": 10, "width": 1, "role": "edge"}},
        ],
    }
    slots_extra = {"fill_pct": {"type": "integer", "default": 100, "min": 0, "max": 100, "intent": "填充百分比"}}
    return _art_recipe(cfg, template=template, slots_extra=slots_extra, tags=["bar", "fill", "nine_slice", "ui", "art"], intent=["UI", "血条", "能量条", "技能冷却"])


def build_art_ui_bar_frame(cfg):
    template = {
        "domain": "art",
        "kind": "art.ui_bar",
        "canvas": {"width": 48, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 24, "y": 8},
        "anchors": {"origin": {"x": 24, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 6, "top": 4, "right": 6, "bottom": 4}, "content_margin": 2, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_bar_frame", {"nine_slice": True}),
        "layers": [
            {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 44, "h": 12, "role": "dark", "stroke": 2, "stroke_role": "edge", "fill": True}},
            {"id": "inner", "atom": {"type": "rect", "x": 5, "y": 5, "w": 38, "h": 6, "role": "dark", "stroke": 0, "fill": True}},
            {"id": "hl", "atom": {"type": "line", "x1": 4, "y1": 3, "x2": 43, "y2": 3, "width": 1, "role": "mid"}},
        ],
    }
    return _art_recipe(cfg, template=template, tags=["bar", "frame", "nine_slice", "ui", "art"], intent=["UI", "血条框", "能量条框", "九宫格"])


def build_art_ui_cursor(cfg):
    template = {
        "domain": "art",
        "kind": "art.ui_cursor",
        "canvas": {"width": 16, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 8, "y": 8},
        "anchors": {"origin": {"x": 8, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "hotspot": {"x": 2, "y": 2}, "usage": "cursor"},
        "engine_hints": _art_hints(cfg, "ui_cursor", {"hotspot": {"x": 2, "y": 2}}),
        "layers": [
            {"id": "arrow", "atom": {"type": "stencil", "name": cfg.get("stencil", "ui_cursor"), "x": 2, "y": 2}}
        ],
    }
    return _art_recipe(cfg, template=template, tags=["cursor", "pointer", "ui", "art"], intent=["UI", "光标", "指针"])


def build_art_ui_button_states(cfg):
    """按钮四态条：4 帧依次 normal / hover / pressed / disabled，九宫格边距 7/5/7/5。"""
    specs = [
        ("normal", dict(bg_role="mid", bg_stroke=2, bg_stroke_role="edge", bg_y=2, bg_h=12, gloss_role="hot", gloss_y=4, gloss_x2=27, rivet_role="edge", rivet_y=8, top_hl=False)),
        ("hover", dict(bg_role="mid", bg_stroke=2, bg_stroke_role="hot", bg_y=2, bg_h=12, gloss_role="hot", gloss_y=4, gloss_x2=27, rivet_role="hot", rivet_y=8, top_hl=True)),
        ("pressed", dict(bg_role="edge", bg_stroke=2, bg_stroke_role="mid", bg_y=3, bg_h=10, gloss_role="mid", gloss_y=6, gloss_x2=26, rivet_role="mid", rivet_y=9, top_hl=False)),
        ("disabled", dict(bg_role="dark", bg_stroke=1, bg_stroke_role="edge", bg_y=2, bg_h=12, gloss_role="edge", gloss_y=4, gloss_x2=27, rivet_role="edge", rivet_y=8, top_hl=False)),
    ]
    layers = []
    for idx, (state, c) in enumerate(specs):
        layers.append({"id": f"{state}_bg", "at": idx, "duration": 1, "atom": {"type": "rect", "x": 2, "y": c["bg_y"], "w": 28, "h": c["bg_h"], "role": c["bg_role"], "stroke": c["bg_stroke"], "stroke_role": c["bg_stroke_role"], "fill": True}})
        if c["top_hl"]:
            layers.append({"id": f"{state}_top", "at": idx, "duration": 1, "atom": {"type": "line", "x1": 4, "y1": 3, "x2": 27, "y2": 3, "width": 1, "role": "core"}})
        layers.append({"id": f"{state}_gloss", "at": idx, "duration": 1, "atom": {"type": "line", "x1": 4, "y1": c["gloss_y"], "x2": c["gloss_x2"], "y2": c["gloss_y"], "width": 1, "role": c["gloss_role"]}})
        layers.append({"id": f"{state}_rivet_l", "at": idx, "duration": 1, "atom": {"type": "rect", "x": 4, "y": c["rivet_y"], "w": 2, "h": 2, "role": c["rivet_role"], "stroke": 0, "fill": True}})
        layers.append({"id": f"{state}_rivet_r", "at": idx, "duration": 1, "atom": {"type": "rect", "x": 26, "y": c["rivet_y"], "w": 2, "h": 2, "role": c["rivet_role"], "stroke": 0, "fill": True}})
    template = {
        "domain": "art",
        "kind": "art.ui_button",
        "canvas": {"width": 32, "height": 16},
        "timing": {"fps": 24, "frames": 4, "loop": False},
        "pivot": {"x": 16, "y": 8},
        "anchors": {"origin": {"x": 16, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 7, "top": 5, "right": 7, "bottom": 5}, "content_margin": 4, "note": "4-frame state strip: normal / hover / pressed / disabled", "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_button", {
            "nine_slice": True, "nine_slice_margins": {"left": 7, "top": 5, "right": 7, "bottom": 5},
            "states": ["normal", "hover", "pressed", "disabled"],
            "state_frames": {"normal": 0, "hover": 1, "pressed": 2, "disabled": 3},
            "state_strip": True,
        }),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["button", "four_state", "nine_slice", "ui", "art"], intent=["UI", "按钮四态", "九宫格"])


def build_art_ui_slot(cfg):
    """16×16 可拼装 UI 槽位：技能树节点 / 装备槽 / 背包格，九宫格边距 4。"""
    variant = cfg.get("variant", "inventory")
    if variant == "skill_node":
        layers = [
            {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 12, "h": 12, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}},
            {"id": "inner", "atom": {"type": "rect", "x": 4, "y": 4, "w": 8, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
            {"id": "mark", "atom": {"type": "ornament", "ref": "ui_star", "x": 4, "y": 4, "w": 8, "h": 8, "corners": False}},
        ]
    elif variant == "equipment":
        layers = [
            {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 12, "h": 12, "role": "dark", "stroke": 2, "stroke_role": "hot", "fill": True}},
            {"id": "inner", "atom": {"type": "rect", "x": 4, "y": 4, "w": 8, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
            {"id": "mark", "atom": {"type": "ornament", "ref": "ui_gem_small", "x": 4, "y": 4, "w": 8, "h": 8, "corners": False}},
        ]
    else:
        layers = [
            {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 12, "h": 12, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}},
            {"id": "inner", "atom": {"type": "rect", "x": 4, "y": 4, "w": 8, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
            {"id": "dot_tl", "atom": {"type": "rect", "x": 5, "y": 5, "w": 1, "h": 1, "role": "mid", "stroke": 0, "fill": True}},
            {"id": "dot_tr", "atom": {"type": "rect", "x": 10, "y": 5, "w": 1, "h": 1, "role": "mid", "stroke": 0, "fill": True}},
            {"id": "dot_bl", "atom": {"type": "rect", "x": 5, "y": 10, "w": 1, "h": 1, "role": "mid", "stroke": 0, "fill": True}},
            {"id": "dot_br", "atom": {"type": "rect", "x": 10, "y": 10, "w": 1, "h": 1, "role": "mid", "stroke": 0, "fill": True}},
        ]
    template = {
        "domain": "art",
        "kind": "art.ui_panel",
        "canvas": {"width": 16, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 8, "y": 8},
        "anchors": {"origin": {"x": 8, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 4, "top": 4, "right": 4, "bottom": 4}, "content_margin": 3, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_slot", {
            "nine_slice": True, "nine_slice_margins": {"left": 4, "top": 4, "right": 4, "bottom": 4},
            "slot": variant, "composable": True, "slot_size": 16,
        }),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["slot", variant, "composable", "nine_slice", "ui", "art"], intent=["UI", "槽位", "可拼装"])


def build_art_ui_connector(cfg):
    """16×8 横向技能树连接线，九宫格 4/2/4/2，可水平拉伸直连节点。"""
    layers = [
        {"id": "rail", "atom": {"type": "rect", "x": 2, "y": 3, "w": 12, "h": 2, "role": "dark", "stroke": 0, "fill": True}},
        {"id": "core", "atom": {"type": "line", "x1": 3, "y1": 4, "x2": 12, "y2": 4, "width": 1, "role": "hot"}},
        {"id": "cap_l", "atom": {"type": "rect", "x": 2, "y": 3, "w": 2, "h": 2, "role": "hot", "stroke": 0, "fill": True}},
        {"id": "cap_r", "atom": {"type": "rect", "x": 12, "y": 3, "w": 2, "h": 2, "role": "hot", "stroke": 0, "fill": True}},
    ]
    template = {
        "domain": "art",
        "kind": "art.ui_panel",
        "canvas": {"width": 16, "height": 8},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 8, "y": 4},
        "anchors": {"origin": {"x": 1, "y": 4}, "target": {"x": 14, "y": 4}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 4, "top": 2, "right": 4, "bottom": 2}, "content_margin": 2, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_connector", {
            "nine_slice": True, "nine_slice_margins": {"left": 4, "top": 2, "right": 4, "bottom": 2},
            "connector": "horizontal", "composable": True, "stretch_axis": "x",
        }),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["connector", "skill_tree", "composable", "nine_slice", "ui", "art"], intent=["UI", "连接线", "九宫格"])


def build_art_ui_bar_skill_points(cfg):
    layers = [
        {"id": "fill", "atom": {"type": "rect", "x": 3, "y": 4, "w": 42, "h": 8, "role": "mid", "stroke": 1, "stroke_role": "hot", "fill": True}},
        {"id": "gloss", "atom": {"type": "line", "x1": 5, "y1": 6, "x2": 42, "y2": 6, "width": 1, "role": "core"}},
        {"id": "shade_line", "atom": {"type": "line", "x1": 5, "y1": 10, "x2": 42, "y2": 10, "width": 1, "role": "edge"}},
        {"id": "tick_1", "atom": {"type": "rect", "x": 14, "y": 4, "w": 1, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
        {"id": "tick_2", "atom": {"type": "rect", "x": 23, "y": 4, "w": 1, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
        {"id": "tick_3", "atom": {"type": "rect", "x": 32, "y": 4, "w": 1, "h": 8, "role": "edge", "stroke": 0, "fill": True}},
    ]
    template = {
        "domain": "art",
        "kind": "art.ui_bar",
        "canvas": {"width": 48, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 24, "y": 8},
        "anchors": {"origin": {"x": 24, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 6, "top": 4, "right": 6, "bottom": 4}, "content_margin": 2, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_bar", {
            "nine_slice": True, "nine_slice_margins": {"left": 6, "top": 4, "right": 6, "bottom": 4},
            "ticks": 3, "bar_role": "skill_points",
        }),
        "layers": layers,
    }
    slots_extra = {"fill_pct": {"type": "integer", "default": 100, "min": 0, "max": 100, "intent": "填充百分比"}}
    return _art_recipe(cfg, template=template, slots_extra=slots_extra, tags=["bar", "fill", "nine_slice", "ui", "art"], intent=["UI", "技能点条", "九宫格"])


def build_art_ui_connector_v(cfg):
    layers = [
        {"id": "bg", "atom": {"type": "rect", "x": 2, "y": 2, "w": 4, "h": 12, "role": "dark", "stroke": 1, "stroke_role": "edge", "fill": True}},
        {"id": "line", "atom": {"type": "line", "x1": 4, "y1": 3, "x2": 4, "y2": 12, "width": 1, "role": "hot"}},
        {"id": "cap_top", "atom": {"type": "rect", "x": 3, "y": 2, "w": 2, "h": 2, "role": "hot", "fill": True}},
        {"id": "cap_bottom", "atom": {"type": "rect", "x": 3, "y": 12, "w": 2, "h": 2, "role": "hot", "fill": True}},
    ]
    template = {
        "domain": "art",
        "kind": "art.ui_panel",
        "canvas": {"width": 8, "height": 16},
        "timing": {"fps": 24, "frames": 1, "loop": False},
        "pivot": {"x": 4, "y": 8},
        "anchors": {"origin": {"x": 4, "y": 8}},
        "palette": "${palette}",
        "seed": "${seed}",
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "nine_slice": {"left": 2, "top": 4, "right": 2, "bottom": 4}, "content_margin": 2, "usage": "nine_patch"},
        "engine_hints": _art_hints(cfg, "ui_connector", {
            "nine_slice": True, "orientation": "vertical",
            "nine_slice_margins": {"left": 2, "top": 4, "right": 2, "bottom": 4},
        }),
        "layers": layers,
    }
    return _art_recipe(cfg, template=template, tags=["connector", "vertical", "skill_tree", "nine_slice", "ui", "art"], intent=["UI", "连接线", "竖向", "九宫格"])


ART_BUILDERS = {
    "icon": build_art_icon,
    "prop": build_art_prop,
    "hero_gate": build_art_hero_gate,
    "tileset": build_art_tileset,
    "ui_panel": build_art_ui_panel,
    "ui_button": build_art_ui_button,
    "ui_bar_fill": build_art_ui_bar_fill,
    "ui_bar_frame": build_art_ui_bar_frame,
    "ui_cursor": build_art_ui_cursor,
    "ui_button_states": build_art_ui_button_states,
    "ui_slot": build_art_ui_slot,
    "ui_connector": build_art_ui_connector,
    "ui_connector_v": build_art_ui_connector_v,
    "ui_bar_skill_points": build_art_ui_bar_skill_points,
}


# ------------------------------------------------------------------ 资产矩阵配置
CATEGORY_META = {
    "explosion": {"kind": "explosion", "body": "explosion", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "boss", "feedback"], "use_cases": ["范围爆炸"], "hitstop": 40, "shake": 3},
    "hit": {"kind": "hit", "body": "hit", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "feedback"], "use_cases": ["近战命中"], "hitstop": 35, "shake": 2},
    "laser": {"kind": "laser", "body": "beam", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "boss", "feedback"], "use_cases": ["远程弹道"], "hitstop": 20, "shake": 2},
    "lightning": {"kind": "lightning", "body": "lightning", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "combat"], "use_cases": ["落雷命中"], "hitstop": 30, "shake": 4},
    "frost": {"kind": "ambient", "body": "frost", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "environment"], "use_cases": ["冰霜控制"], "hitstop": 25, "shake": 2},
    "heal": {"kind": "glow", "body": "heal", "phase": ["windup", "fade"], "skill_tags": ["status", "feedback", "ui"], "use_cases": ["治疗回复"], "hitstop": 0, "shake": 0},
    "portal": {"kind": "ambient", "body": "portal", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "movement", "environment"], "use_cases": ["传送门转场"], "hitstop": 0, "shake": 0},
    "coin": {"kind": "ui", "body": "ui_pickup", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["金币拾取"], "hitstop": 0, "shake": 0},
    "poison": {"kind": "ambient", "body": "poison", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "environment", "combat"], "use_cases": ["毒雾区域"], "hitstop": 0, "shake": 0},
    "combo": {"kind": "ui", "body": "ui_combo", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "combat"], "use_cases": ["连击计数"], "hitstop": 20, "shake": 2},
    "dash": {"kind": "trail", "body": "movement_dash", "phase": ["windup", "impact", "fade"], "skill_tags": ["movement", "feedback", "combat"], "use_cases": ["冲刺位移"], "hitstop": 0, "shake": 1},
    "dodge": {"kind": "trail", "body": "movement_dodge", "phase": ["windup", "impact", "fade"], "skill_tags": ["movement", "feedback", "tutorial"], "use_cases": ["闪避翻滚"], "hitstop": 0, "shake": 0},
    "jump": {"kind": "ambient", "body": "movement_jump", "phase": ["windup", "impact", "fade"], "skill_tags": ["movement", "environment", "tutorial"], "use_cases": ["起跳/二段跳"], "hitstop": 0, "shake": 0},
    "grapple": {"kind": "projectile", "body": "movement_grapple", "phase": ["windup", "impact", "fade"], "skill_tags": ["movement", "combat", "feedback"], "use_cases": ["钩索位移"], "hitstop": 10, "shake": 2},
    "teleport": {"kind": "ambient", "body": "transition_teleport", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "movement", "feedback"], "use_cases": ["传送入场/离场"], "hitstop": 0, "shake": 0},
    "rift": {"kind": "ambient", "body": "transition_rift", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "boss", "environment"], "use_cases": ["裂隙展开/闭合"], "hitstop": 0, "shake": 2},
    "scene": {"kind": "glow", "body": "transition_scene", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "environment", "tutorial"], "use_cases": ["场景切换"], "hitstop": 0, "shake": 0},
    "wipe": {"kind": "ui", "body": "transition_wipe", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "ui", "feedback"], "use_cases": ["屏幕擦除转场"], "hitstop": 0, "shake": 0},
    "thunderstorm": {"kind": "lightning", "body": "weather_thunderstorm", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "combat", "boss"], "use_cases": ["雷暴天气"], "hitstop": 35, "shake": 5},
    "sandstorm": {"kind": "ambient", "body": "weather_sandstorm", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "environment", "combat"], "use_cases": ["沙尘暴天气"], "hitstop": 15, "shake": 3},
    "blizzard": {"kind": "ambient", "body": "weather_blizzard", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "status", "environment"], "use_cases": ["暴雪天气"], "hitstop": 10, "shake": 2},
    "rain_loop": {"kind": "ambient", "body": "weather_rain_loop", "phase": ["loop"], "skill_tags": ["weather", "environment", "feedback"], "use_cases": ["雨幕环境循环"], "hitstop": 0, "shake": 0},
    "snow_loop": {"kind": "ambient", "body": "weather_snow_loop", "phase": ["loop"], "skill_tags": ["weather", "environment", "status"], "use_cases": ["飘雪环境循环"], "hitstop": 0, "shake": 0},
    "fog_loop": {"kind": "ambient", "body": "weather_fog_loop", "phase": ["loop"], "skill_tags": ["weather", "environment", "tutorial"], "use_cases": ["薄雾环境循环"], "hitstop": 0, "shake": 0},
    "sand_loop": {"kind": "ambient", "body": "weather_sand_loop", "phase": ["loop"], "skill_tags": ["weather", "environment", "movement"], "use_cases": ["沙尘环境循环"], "hitstop": 0, "shake": 0},
    "wind": {"kind": "ambient", "body": "weather_wind", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "movement", "environment"], "use_cases": ["阵风/风场"], "hitstop": 0, "shake": 0},
    "rain_splash": {"kind": "ambient", "body": "weather_rain_splash", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "environment", "feedback"], "use_cases": ["雨滴溅落"], "hitstop": 0, "shake": 0},
    "hail": {"kind": "ambient", "body": "weather_hail", "phase": ["windup", "impact", "fade"], "skill_tags": ["weather", "combat", "status"], "use_cases": ["冰雹砸落"], "hitstop": 8, "shake": 2},
    "lava_eruption": {"kind": "ambient", "body": "terrain_lava_eruption", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "status"], "use_cases": ["熔岩喷发"], "hitstop": 30, "shake": 4},
    "ice_field": {"kind": "ambient", "body": "terrain_ice_field", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "status", "movement"], "use_cases": ["冰面领域"], "hitstop": 10, "shake": 2},
    "sand_vortex": {"kind": "ambient", "body": "terrain_sand_vortex", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "movement", "combat"], "use_cases": ["流沙漩涡"], "hitstop": 12, "shake": 2},
    "heat_haze": {"kind": "ambient", "body": "terrain_heat_haze", "phase": ["loop"], "skill_tags": ["environment", "weather", "feedback"], "use_cases": ["熔岩地形热浪"], "hitstop": 0, "shake": 0},
    "cold_aura": {"kind": "ambient", "body": "terrain_cold_aura", "phase": ["loop"], "skill_tags": ["environment", "status", "weather"], "use_cases": ["冰面地形寒气"], "hitstop": 0, "shake": 0},
    "sand_whirl": {"kind": "ambient", "body": "terrain_sand_whirl", "phase": ["loop"], "skill_tags": ["environment", "movement", "weather"], "use_cases": ["沙地地形气流"], "hitstop": 0, "shake": 0},
    "lava_bubble": {"kind": "ambient", "body": "terrain_lava_bubble", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["熔岩气泡"], "hitstop": 4, "shake": 1},
    "ice_shatter": {"kind": "ambient", "body": "terrain_ice_shatter", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["冰面碎裂"], "hitstop": 8, "shake": 2},
    "quicksand_grip": {"kind": "ambient", "body": "terrain_quicksand_grip", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "movement", "status"], "use_cases": ["流沙下陷"], "hitstop": 0, "shake": 0},
    "gear_spark": {"kind": "ambient", "body": "terrain_gear_spark", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["机关齿轮火花"], "hitstop": 4, "shake": 1},
    "boss_warning": {"kind": "ambient", "body": "boss_warning_telegraph", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "feedback"], "use_cases": ["Boss 预警法阵"], "hitstop": 0, "shake": 2},
    "boss_summon": {"kind": "ambient", "body": "boss_summon", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "transition"], "use_cases": ["Boss 召唤"], "hitstop": 0, "shake": 2},
    "boss_slam": {"kind": "ambient", "body": "boss_slam", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "environment"], "use_cases": ["Boss 震地"], "hitstop": 35, "shake": 5},
    "boss_beam": {"kind": "laser", "body": "boss_beam", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "feedback"], "use_cases": ["Boss 光束炮"], "hitstop": 20, "shake": 3},
    "boss_phase": {"kind": "glow", "body": "boss_phase_flash", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "transition", "feedback"], "use_cases": ["Boss 阶段切换"], "hitstop": 0, "shake": 3},
    "boss_enrage": {"kind": "ambient", "body": "boss_enrage", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "status", "feedback"], "use_cases": ["Boss 二阶段狂暴"], "hitstop": 25, "shake": 5},
    "boss_ultimate": {"kind": "ambient", "body": "boss_ultimate", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "feedback", "transition"], "use_cases": ["Boss 二阶段全屏大招"], "hitstop": 45, "shake": 6},
    "boss_shield": {"kind": "ambient", "body": "boss_shield", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "status", "feedback", "tutorial"], "use_cases": ["Boss 二阶段护盾"], "hitstop": 0, "shake": 0},
    "boss_enrage_loop": {"kind": "ambient", "body": "boss_enrage_aura", "phase": ["loop"], "skill_tags": ["boss", "status", "weather", "feedback"], "use_cases": ["Boss 二阶段狂暴氛围"], "hitstop": 0, "shake": 0},
    "boss_shield_loop": {"kind": "ambient", "body": "boss_shield_loop", "phase": ["loop"], "skill_tags": ["boss", "status", "weather", "feedback"], "use_cases": ["Boss 护盾常驻循环"], "hitstop": 0, "shake": 0},
    "boss_finisher": {"kind": "laser", "body": "boss_finisher_verdict", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "combat", "feedback", "tutorial"], "use_cases": ["Boss 终结审判"], "hitstop": 60, "shake": 8},
    "status_shield": {"kind": "glow", "body": "status_shield_apply", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback", "tutorial"], "use_cases": ["护盾施加"], "hitstop": 0, "shake": 0},
    "status_revive": {"kind": "glow", "body": "status_revive", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback", "tutorial"], "use_cases": ["复活施放"], "hitstop": 0, "shake": 0},
    "status_lifesteal": {"kind": "ambient", "body": "status_lifesteal_drain", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback"], "use_cases": ["吸血施放"], "hitstop": 8, "shake": 1},
    "status_lifesteal_loop": {"kind": "ambient", "body": "status_lifesteal_loop", "phase": ["loop"], "skill_tags": ["status", "combat", "weather", "feedback"], "use_cases": ["吸血持续循环"], "hitstop": 0, "shake": 0},
    "status_stun": {"kind": "ambient", "body": "status_stun_apply", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback"], "use_cases": ["眩晕施加"], "hitstop": 6, "shake": 1},
    "status_slow": {"kind": "ambient", "body": "status_slow_apply", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "movement", "feedback"], "use_cases": ["减速施加"], "hitstop": 0, "shake": 0},
    "status_burn": {"kind": "ambient", "body": "status_burn_apply", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback"], "use_cases": ["灼烧施加"], "hitstop": 4, "shake": 1},
    "status_burn_loop": {"kind": "ambient", "body": "status_burn_loop", "phase": ["loop"], "skill_tags": ["status", "combat", "weather", "feedback"], "use_cases": ["灼烧持续循环"], "hitstop": 0, "shake": 0},
    "status_expire": {"kind": "glow", "body": "status_cleanse_expire", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "feedback", "ui", "tutorial"], "use_cases": ["状态净化消失"], "hitstop": 0, "shake": 0},
    "support_heal": {"kind": "glow", "body": "ally_heal_bloom", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "feedback", "ui", "tutorial"], "use_cases": ["友方治疗光效"], "hitstop": 0, "shake": 0},
    "support_heal_tick": {"kind": "glow", "body": "ally_heal_tick", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "feedback", "ui"], "use_cases": ["持续治疗脉冲"], "hitstop": 0, "shake": 0},
    "support_heal_loop": {"kind": "ambient", "body": "ally_heal_aura", "phase": ["loop"], "skill_tags": ["status", "weather", "feedback"], "use_cases": ["友方治疗光环"], "hitstop": 0, "shake": 0},
    "support_buff": {"kind": "glow", "body": "ally_support_chorus", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "combat", "feedback", "ui"], "use_cases": ["友方增益光环"], "hitstop": 0, "shake": 0},
    "support_buff_loop": {"kind": "ambient", "body": "ally_buff_aura", "phase": ["loop"], "skill_tags": ["status", "weather", "feedback"], "use_cases": ["友方增益持续"], "hitstop": 0, "shake": 0},
    "summon_guardian": {"kind": "ambient", "body": "ally_summon_guardian", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "transition", "feedback", "combat"], "use_cases": ["友方守护召唤"], "hitstop": 8, "shake": 1},
    "summon_appear": {"kind": "ambient", "body": "ally_summon_appear", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "transition", "feedback"], "use_cases": ["召唤物出现"], "hitstop": 0, "shake": 0},
    "summon_presence_loop": {"kind": "ambient", "body": "ally_summon_presence", "phase": ["loop"], "skill_tags": ["status", "weather", "feedback"], "use_cases": ["召唤物存在循环"], "hitstop": 0, "shake": 0},
    "summon_dismiss": {"kind": "glow", "body": "ally_summon_dismiss", "phase": ["windup", "impact", "fade"], "skill_tags": ["status", "transition", "feedback"], "use_cases": ["召唤物消失"], "hitstop": 0, "shake": 0},
    "combo_link": {"kind": "laser", "body": "ally_combo_link", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "feedback", "status", "ui"], "use_cases": ["友方连携连线"], "hitstop": 4, "shake": 1},
    "ui_skill_unlock": {"kind": "ambient", "body": "ui_skill_unlock", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback"], "use_cases": ["技能节点解锁"], "hitstop": 0, "shake": 0},
    "ui_equip_forge": {"kind": "ambient", "body": "ui_equip_forge", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["装备锻造强化"], "hitstop": 8, "shake": 1},
    "ui_inventory_upgrade": {"kind": "ambient", "body": "ui_inventory_upgrade", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback"], "use_cases": ["背包扩容升级"], "hitstop": 0, "shake": 0},
    "ui_node_activate": {"kind": "glow", "body": "ui_node_activate", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback"], "use_cases": ["技能节点激活"], "hitstop": 0, "shake": 0},
    "ui_node_ready": {"kind": "ambient", "body": "ui_node_ready", "phase": ["loop"], "skill_tags": ["ui", "weather", "feedback"], "use_cases": ["技能节点可点亮循环"], "hitstop": 0, "shake": 0},
    "ui_equip_flash": {"kind": "glow", "body": "ui_equip_flash", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["装备穿戴闪光"], "hitstop": 0, "shake": 0},
    "ui_set_bonus": {"kind": "laser", "body": "ui_set_bonus", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "combat", "feedback"], "use_cases": ["套装件共鸣连线"], "hitstop": 4, "shake": 1},
    "ui_item_glow": {"kind": "ambient", "body": "ui_item_glow", "phase": ["loop"], "skill_tags": ["ui", "weather", "feedback"], "use_cases": ["物品栏稀有度光效循环"], "hitstop": 0, "shake": 0},
    "ui_inventory_full": {"kind": "glow", "body": "ui_inventory_full", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["背包已满警告"], "hitstop": 0, "shake": 0},
    "ui_item_merge": {"kind": "glow", "body": "ui_item_merge", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "status"], "use_cases": ["物品堆叠合成"], "hitstop": 0, "shake": 0},
    "explore_chest": {"kind": "glow", "body": "explore_chest_open", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "feedback", "ui"], "use_cases": ["宝箱开启反馈"], "hitstop": 0, "shake": 1},
    "explore_chest_lock": {"kind": "glow", "body": "explore_chest_lock", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "ui", "feedback"], "use_cases": ["宝箱锁扣弹开"], "hitstop": 0, "shake": 0},
    "explore_trap": {"kind": "ambient", "body": "explore_trap_erupt", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["陷阱尖刺爆发"], "hitstop": 20, "shake": 4},
    "explore_trap_warning": {"kind": "ambient", "body": "explore_trap_warning", "phase": ["loop"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["陷阱预警循环"], "hitstop": 0, "shake": 0},
    "explore_trap_snap": {"kind": "ambient", "body": "explore_trap_snap", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "combat", "feedback"], "use_cases": ["陷阱触发收束"], "hitstop": 8, "shake": 2},
    "explore_mechanism": {"kind": "ambient", "body": "explore_mechanism_unlock", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "feedback"], "use_cases": ["机关解锁反馈"], "hitstop": 0, "shake": 1},
    "explore_mechanism_on": {"kind": "ambient", "body": "explore_mechanism_on", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "feedback"], "use_cases": ["机关开启"], "hitstop": 0, "shake": 0},
    "explore_mechanism_off": {"kind": "ambient", "body": "explore_mechanism_off", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "feedback"], "use_cases": ["机关关闭"], "hitstop": 0, "shake": 0},
    "explore_interact_highlight": {"kind": "ambient", "body": "explore_interact_highlight", "phase": ["loop"], "skill_tags": ["environment", "ui", "tutorial", "feedback"], "use_cases": ["可交互高亮循环"], "hitstop": 0, "shake": 0},
    "explore_discovery_ping": {"kind": "glow", "body": "explore_discovery_ping", "phase": ["windup", "impact", "fade"], "skill_tags": ["environment", "tutorial", "ui", "feedback"], "use_cases": ["探索发现提示"], "hitstop": 0, "shake": 0},
    "settle_clear": {"kind": "ambient", "body": "settle_stage_clear", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "transition", "feedback", "tutorial"], "use_cases": ["关卡结算通关"], "hitstop": 0, "shake": 1},
    "settle_mission": {"kind": "ambient", "body": "settle_mission_complete", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback", "status"], "use_cases": ["任务完成"], "hitstop": 0, "shake": 1},
    "reward_reveal": {"kind": "ambient", "body": "reward_reveal", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "transition", "tutorial"], "use_cases": ["奖励揭晓"], "hitstop": 0, "shake": 1},
    "settle_star": {"kind": "glow", "body": "settle_star_pop", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["星级弹出"], "hitstop": 0, "shake": 0},
    "settle_loop": {"kind": "ambient", "body": "settle_glow_loop", "phase": ["loop"], "skill_tags": ["ui", "weather", "feedback"], "use_cases": ["结算面板循环光"], "hitstop": 0, "shake": 0},
    "reward_pop": {"kind": "glow", "body": "reward_pop_burst", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "feedback", "tutorial"], "use_cases": ["奖励弹出爆发"], "hitstop": 0, "shake": 0},
    "reward_loop": {"kind": "ambient", "body": "reward_float_loop", "phase": ["loop"], "skill_tags": ["ui", "weather", "feedback"], "use_cases": ["奖励物品悬浮循环"], "hitstop": 0, "shake": 0},
    "mission_tick": {"kind": "glow", "body": "mission_progress_tick", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback"], "use_cases": ["任务进度推进"], "hitstop": 0, "shake": 0},
    "mission_stamp": {"kind": "glow", "body": "mission_badge_stamp", "phase": ["windup", "impact", "fade"], "skill_tags": ["ui", "tutorial", "feedback"], "use_cases": ["任务徽章盖章"], "hitstop": 0, "shake": 0},
    "next_stage": {"kind": "ambient", "body": "next_stage_transition", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "ui", "feedback", "tutorial"], "use_cases": ["下一关过渡"], "hitstop": 0, "shake": 1},
    "reaction_overload": {"kind": "ambient", "body": "reaction_overload", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "boss", "feedback", "status"], "use_cases": ["雷火超载终局"], "hitstop": 16, "shake": 2},
    "reaction_superconduct": {"kind": "ambient", "body": "reaction_superconduct", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "boss", "feedback", "weather"], "use_cases": ["冰雷超导终局"], "hitstop": 16, "shake": 2},
    "reaction_resonance": {"kind": "ambient", "body": "reaction_resonance", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "boss", "feedback", "movement"], "use_cases": ["三元素共鸣终局"], "hitstop": 20, "shake": 3},
    "reaction_chain": {"kind": "laser", "body": "reaction_chain", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "weather", "feedback", "boss"], "use_cases": ["元素连锁雷链"], "hitstop": 4, "shake": 1},
    "reaction_steam": {"kind": "ambient", "body": "reaction_steam", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "weather", "status", "feedback"], "use_cases": ["水冰蒸汽爆发"], "hitstop": 0, "shake": 0},
    "reaction_melt": {"kind": "ambient", "body": "reaction_melt", "phase": ["windup", "impact", "fade"], "skill_tags": ["combat", "status", "feedback", "environment"], "use_cases": ["冰火融化碎晶"], "hitstop": 4, "shake": 1},
    "endgame_transition": {"kind": "ambient", "body": "endgame_arena_transition", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "boss", "ui", "feedback"], "use_cases": ["终局场地转场"], "hitstop": 0, "shake": 1},
    "endgame_portal": {"kind": "ambient", "body": "endgame_portal_shift", "phase": ["windup", "impact", "fade"], "skill_tags": ["transition", "weather", "movement", "feedback"], "use_cases": ["终局传送门切换"], "hitstop": 0, "shake": 1},
    "endgame_blink": {"kind": "laser", "body": "endgame_blink_dash", "phase": ["windup", "impact", "fade"], "skill_tags": ["movement", "combat", "feedback", "transition"], "use_cases": ["终局瞬步"], "hitstop": 4, "shake": 1},
    "endgame_guard": {"kind": "ambient", "body": "endgame_guard_crack", "phase": ["windup", "impact", "fade"], "skill_tags": ["boss", "status", "combat", "feedback"], "use_cases": ["终局护盾崩解"], "hitstop": 8, "shake": 2},
}


def _mk_vfx(cid, name, category, palette, *, hero=False, hero_key=None, frames=20, power=0.6, size=1.0, direction=0.0, sweep=0, combo_value=12, variant="", loop=False, ownership="", skill_tags=None, use_cases=None, genre=None, description=None, intent=None, tags=None, hitstop=None, shake=None, reskin_supported=True):
    base = CATEGORY_META[category]
    return {
        "id": cid, "name": name, "category": category, "palette": palette, "hero": bool(hero), "hero_key": hero_key,
        "kind": base["kind"], "body": base["body"], "phase": list(base["phase"]),
        "skill_tags": list(skill_tags or base["skill_tags"]),
        "use_cases": list(use_cases or base["use_cases"]),
        "genre": list(genre or GENRE_DEFAULT),
        "description": description or f"{name}：{category} 类 VFX 配方（{'hero 手工关键帧' if hero else '矩阵标准套件'}）。",
        "intent": list(intent or base["use_cases"]),
        "tags": list(tags or [category]),
        "frames": int(frames), "power": power, "size": size, "direction": direction,
        "sweep": sweep, "combo_value": combo_value, "variant": variant, "loop": bool(loop), "ownership": ownership,
        "hitstop": base["hitstop"] if hitstop is None else hitstop,
        "shake": base["shake"] if shake is None else shake,
        "reskin_supported": reskin_supported,
        "audio_hints": dict(AUDIO_CODES[category]),
    }


VFX_ASSETS = [
    # 爆炸 ×3（2 hero + 1 标准）
    _mk_vfx("fx_hero_fire_nova", "炽焰新星", "explosion", "fire_ember", hero=True, hero_key="fire_nova", frames=24,
            skill_tags=["combat", "boss", "feedback"], use_cases=["Boss 蓄力爆裂", "范围爆炸", "清屏反馈"], tags=["explosion", "fire", "nova", "hero"], hitstop=45, shake=4),
    _mk_vfx("fx_hero_boss_quake", "Boss 震地裂隙", "explosion", "void_crimson", hero=True, hero_key="boss_quake", frames=24,
            skill_tags=["boss", "combat", "environment"], use_cases=["Boss 震地预警", "范围爆炸", "场景破坏"], tags=["explosion", "boss", "quake", "hero"], hitstop=55, shake=6),
    _mk_vfx("fx_explosion_ember_burst", "余烬爆裂·标准", "explosion", "fire_ember", frames=20, power=0.55, size=1.0,
            skill_tags=["combat", "feedback", "tutorial"], use_cases=["近战范围爆炸", "训练假人反馈", "场景破坏"], tags=["explosion", "fire", "burst"], hitstop=30, shake=2),
    # 命中 ×3（1 hero + 2 标准，含方向矩阵）
    _mk_vfx("fx_hero_hit_execution", "处决一击", "hit", "pal_hit_danger_red", hero=True, hero_key="hit_execution", frames=20,
            skill_tags=["combat", "boss", "feedback"], use_cases=["处决命中", "Boss 破防命中", "受击反馈"], tags=["hit", "execution", "hero"], hitstop=60, shake=3),
    _mk_vfx("fx_hit_spark_slash", "火花斩击·标准", "hit", "fire_ember", frames=20, power=0.55, direction=0,
            skill_tags=["combat", "feedback", "tutorial"], use_cases=["近战命中", "训练假人反馈", "挥砍命中"], tags=["hit", "slash", "spark"], hitstop=35, shake=2),
    _mk_vfx("fx_hit_crimson_crush", "猩红重击·反向", "hit", "void_crimson", frames=22, power=0.75, size=0.95, direction=180,
            skill_tags=["combat", "boss", "feedback"], use_cases=["重击命中", "Boss 受击", "破盾反馈"], tags=["hit", "crush", "heavy"], hitstop=55, shake=4),
    # 激光 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_laser_judgement", "终焉光束", "laser", "neon_magenta", hero=True, hero_key="laser_judgement", frames=24,
            skill_tags=["boss", "combat", "feedback"], use_cases=["Boss 光束审判", "远程弹道", "技能预警"], tags=["laser", "beam", "boss", "hero"], hitstop=30, shake=3),
    _mk_vfx("fx_laser_volt_burst", "伏特脉冲束", "laser", "volt_cyan", frames=20, power=0.55, sweep=0,
            skill_tags=["combat", "feedback", "tutorial"], use_cases=["远程弹道", "炮台射击", "技能冷却"], tags=["laser", "beam", "burst"], hitstop=20, shake=2),
    _mk_vfx("fx_laser_arcane_sweep", "奥术扫射", "laser", "arcane_violet", frames=22, power=0.68, size=1.02, sweep=24,
            skill_tags=["boss", "combat", "feedback"], use_cases=["Boss 扇形扫射", "技能预警", "范围弹道"], tags=["laser", "sweep", "arcane"], hitstop=25, shake=2),
    # 雷电 ×3（2 hero + 1 标准）
    _mk_vfx("fx_hero_lightning_tempest", "雷暴落雷", "lightning", "volt_cyan", hero=True, hero_key="lightning_tempest", frames=22,
            skill_tags=["weather", "combat", "boss"], use_cases=["雷暴天气", "Boss 落雷", "技能命中"], tags=["lightning", "tempest", "hero"], hitstop=35, shake=4),
    _mk_vfx("fx_hero_lightning_storm", "紫电风暴", "lightning", "arcane_violet", hero=True, hero_key="lightning_storm", frames=24,
            skill_tags=["weather", "boss", "environment"], use_cases=["天气雷暴", "Boss 预警", "场景氛围"], tags=["lightning", "storm", "boss", "hero"], hitstop=45, shake=5),
    _mk_vfx("fx_lightning_volt_chain", "链式电击·标准", "lightning", "volt_cyan", frames=22, power=0.6, size=1.0,
            skill_tags=["combat", "weather", "feedback"], use_cases=["链式闪电", "远程弹道", "命中反馈"], tags=["lightning", "chain", "zap"], hitstop=25, shake=2),
    # 冰霜 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_frost_prison", "寒冰禁锢", "frost", "frost_azure", hero=True, hero_key="frost_prison", frames=24,
            skill_tags=["status", "combat", "boss"], use_cases=["冰冻控制", "Boss 减速命中", "技能命中"], tags=["frost", "prison", "hero"], hitstop=35, shake=3),
    _mk_vfx("fx_frost_azure_nova", "霜蓝新星·标准", "frost", "frost_azure", frames=22, power=0.58,
            skill_tags=["status", "combat", "environment"], use_cases=["冰霜新星", "冻结反馈", "场景氛围"], tags=["frost", "nova", "ice"], hitstop=25, shake=2),
    _mk_vfx("fx_frost_neon_storm", "霓虹霜暴", "frost", "neon_magenta", frames=20, power=0.68, size=1.03,
            skill_tags=["status", "weather", "environment"], use_cases=["寒冷天气", "减速命中", "场景氛围"], tags=["frost", "storm", "neon"], hitstop=20, shake=2),
    # 治疗 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_heal_sanctuary", "圣愈领域", "heal", "holy_gold", hero=True, hero_key="heal_sanctuary", frames=24,
            skill_tags=["status", "feedback", "ui"], use_cases=["群体治疗", "技能回复", "状态提示"], tags=["heal", "sanctuary", "hero"], hitstop=0, shake=0),
    _mk_vfx("fx_heal_gold_bloom", "金辉绽放·标准", "heal", "holy_gold", frames=24, power=0.55,
            skill_tags=["status", "feedback", "tutorial"], use_cases=["治疗药水", "新手引导回复", "状态提示"], tags=["heal", "bloom", "buff"], hitstop=0, shake=0),
    _mk_vfx("fx_heal_jade_blessing", "翠玉祝福", "heal", "gale_jade", frames=22, power=0.68, size=1.03,
            skill_tags=["status", "environment", "feedback"], use_cases=["自然回复", "持续治疗", "场景氛围"], tags=["heal", "blessing", "nature"], hitstop=0, shake=0),
    # 传送 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_portal_gate", "星界传送门", "portal", "arcane_violet", hero=True, hero_key="portal_gate", frames=24,
            skill_tags=["transition", "movement", "environment"], use_cases=["传送门转场", "Boss 房间切换", "场景氛围"], tags=["portal", "gate", "hero"]),
    _mk_vfx("fx_portal_violet_ring", "紫辉传送环·标准", "portal", "arcane_violet", frames=24, power=0.58,
            skill_tags=["transition", "movement", "tutorial"], use_cases=["传送点激活", "位移技能", "关卡转场"], tags=["portal", "ring", "warp"]),
    _mk_vfx("fx_portal_void_rift", "虚空裂隙", "portal", "void_crimson", frames=22, power=0.7, size=1.03,
            skill_tags=["transition", "boss", "environment"], use_cases=["Boss 裂隙", "危险传送", "场景氛围"], tags=["portal", "rift", "void"]),
    # 金币 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_coin_fountain", "金币喷泉", "coin", "holy_gold", hero=True, hero_key="coin_fountain", frames=20,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["金币喷泉奖励", "拾取反馈", "新手引导奖励"], tags=["coin", "fountain", "reward", "hero"]),
    _mk_vfx("fx_coin_gold_pickup", "金币拾取·标准", "coin", "holy_gold", frames=16, power=0.5,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["金币拾取", "奖励反馈", "新手引导"], tags=["coin", "pickup", "ui"]),
    _mk_vfx("fx_coin_jade_bounty", "碧玉赏金", "coin", "gale_jade", frames=18, power=0.65, size=1.02,
            skill_tags=["ui", "status", "feedback"], use_cases=["任务奖励", "货币结算", "状态提示"], tags=["coin", "bounty", "reward"]),
    # 毒 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_poison_miasma", "剧毒瘴气", "poison", "toxic_lime", hero=True, hero_key="poison_miasma", frames=24,
            skill_tags=["status", "environment", "combat"], use_cases=["毒雾区域", "Boss 毒池", "场景氛围"], tags=["poison", "miasma", "hero"]),
    _mk_vfx("fx_poison_lime_cloud", "酸橙毒云·标准", "poison", "toxic_lime", frames=24, power=0.58,
            skill_tags=["status", "combat", "feedback"], use_cases=["中毒命中", "毒云技能", "持续伤害"], tags=["poison", "cloud", "dot"]),
    _mk_vfx("fx_poison_jade_spore", "翠毒孢子", "poison", "gale_jade", frames=22, power=0.68, size=1.02,
            skill_tags=["status", "environment", "weather"], use_cases=["毒孢子天气", "沼泽氛围", "减速减益"], tags=["poison", "spore", "swamp"]),
    # 连击 ×3（1 hero + 2 标准）
    _mk_vfx("fx_hero_combo_surge", "连击狂潮", "combo", "pal_ui_neutral", hero=True, hero_key="combo_surge", frames=20,
            skill_tags=["ui", "feedback", "combat"], use_cases=["连击爆发反馈", "连击计数", "战斗节奏提示"], tags=["combo", "surge", "counter", "hero"], hitstop=20, shake=2),
    _mk_vfx("fx_combo_ui_counter", "连击计数·标准", "combo", "pal_ui_neutral", frames=16, power=0.5, combo_value=12,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["连击计数", "新手引导提示", "操作反馈"], tags=["combo", "counter", "ui"], hitstop=0, shake=0),
    _mk_vfx("fx_combo_milestone_gold", "里程碑连击", "combo", "holy_gold", frames=20, power=0.68, size=1.02, combo_value=10,
            skill_tags=["ui", "feedback", "boss"], use_cases=["里程碑提示", "Boss 连击奖励", "菜单反馈"], tags=["combo", "milestone", "reward"], hitstop=15, shake=1),
    # === B2 位移主题 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_dash_surge", "疾影冲刺", "dash", "gale_jade", hero=True, hero_key="dash_surge", frames=24, power=0.72,
            skill_tags=["movement", "combat", "feedback", "boss"], use_cases=["冲刺爆发位移", "Boss 追击闪身", "位移技能反馈"], tags=["dash", "afterimage", "movement", "hero"], hitstop=0, shake=2),
    _mk_vfx("fx_hero_dodge_blink", "幻步闪避", "dodge", "volt_cyan", hero=True, hero_key="dodge_blink", frames=22, power=0.7,
            skill_tags=["movement", "feedback", "tutorial", "combat"], use_cases=["完美闪避位移", "新手闪避教学", "残影闪现反馈"], tags=["dodge", "blink", "afterimage", "hero"], hitstop=0, shake=0),
    _mk_vfx("fx_hero_grapple_hook", "钩索牵引", "grapple", "steel_ash", hero=True, hero_key="grapple_hook", frames=24, power=0.72,
            skill_tags=["movement", "combat", "feedback", "boss"], use_cases=["钩索牵引位移", "Boss 场地机动", "钩索命中反馈"], tags=["grapple", "hook", "movement", "hero"], hitstop=12, shake=2),
    _mk_vfx("fx_dash_afterimage", "疾风残影·标准", "dash", "gale_jade", frames=18, power=0.55,
            skill_tags=["movement", "feedback", "tutorial"], use_cases=["冲刺残影", "新手位移教学", "闪避反馈"], tags=["dash", "afterimage", "wind"]),
    _mk_vfx("fx_dash_ember_trail", "余烬冲刺·标准", "dash", "fire_ember", frames=20, power=0.68, size=1.02,
            skill_tags=["movement", "combat", "feedback"], use_cases=["冲刺位移", "近战突进", "冲刺攻击反馈"], tags=["dash", "ember", "trail"]),
    _mk_vfx("fx_dodge_roll_dust", "翻滚烟尘·标准", "dodge", "steel_ash", frames=16, power=0.52,
            skill_tags=["movement", "feedback", "environment"], use_cases=["翻滚闪避", "落地烟尘", "基础位移反馈"], tags=["dodge", "roll", "dust"]),
    _mk_vfx("fx_dodge_perfect_evade", "完美闪避·标准", "dodge", "volt_cyan", frames=18, power=0.66,
            skill_tags=["movement", "feedback", "combat", "tutorial"], use_cases=["完美闪避提示", "极限闪避反馈", "闪避教学"], tags=["dodge", "evade", "perfect"]),
    _mk_vfx("fx_jump_launch_dust", "起跳尘环·标准", "jump", "gale_jade", frames=16, power=0.55,
            skill_tags=["movement", "environment", "feedback"], use_cases=["起跳位移", "平台跳跃", "落地反馈"], tags=["jump", "launch", "dust"]),
    _mk_vfx("fx_jump_double_arc", "二段跳气环·标准", "jump", "arcane_violet", frames=18, power=0.68, size=1.02,
            skill_tags=["movement", "tutorial", "feedback"], use_cases=["二段跳提示", "空中位移", "跳跃教学"], tags=["jump", "double", "arc"]),
    _mk_vfx("fx_grapple_zip_line", "钩索滑索·标准", "grapple", "steel_ash", frames=20, power=0.62,
            skill_tags=["movement", "combat", "environment"], use_cases=["钩索滑索位移", "钩索点位提示", "横向机动"], tags=["grapple", "zipline", "hook"]),
    # === B3 转场主题 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_rift_gate", "虚空裂隙门", "rift", "void_crimson", hero=True, hero_key="rift_gate", frames=24, power=0.72,
            skill_tags=["transition", "boss", "environment", "combat"], use_cases=["Boss 房间转场", "裂隙传送门", "场景切换"], tags=["rift", "gate", "transition", "hero"], hitstop=0, shake=3),
    _mk_vfx("fx_hero_warp_circle", "星环转场", "teleport", "arcane_violet", hero=True, hero_key="warp_circle", frames=22, power=0.7,
            skill_tags=["transition", "movement", "feedback", "tutorial"], use_cases=["回城/传送阵转场", "关卡切换", "转场教学反馈"], tags=["teleport", "circle", "transition", "hero"], hitstop=0, shake=0),
    _mk_vfx("fx_hero_curtain_wipe", "星幕擦除", "wipe", "neon_magenta", hero=True, hero_key="curtain_wipe", frames=24, power=0.72,
            skill_tags=["transition", "ui", "feedback", "boss"], use_cases=["屏幕擦除转场", "Boss 阶段切换", "章节过渡"], tags=["wipe", "curtain", "screen", "hero"], hitstop=0, shake=0),
    _mk_vfx("fx_teleport_in", "转移入场·标准", "teleport", "volt_cyan", frames=18, power=0.55, variant="in",
            skill_tags=["transition", "movement", "feedback"], use_cases=["传送入场", "传送点到达", "闪现出现"], tags=["teleport", "in", "warp"]),
    _mk_vfx("fx_teleport_out", "转移离场·标准", "teleport", "arcane_violet", frames=18, power=0.62, variant="out",
            skill_tags=["transition", "movement", "feedback", "tutorial"], use_cases=["传送离场", "回城读条结束", "场景退出"], tags=["teleport", "out", "warp"]),
    _mk_vfx("fx_rift_open", "虚空裂隙·展开", "rift", "neon_magenta", frames=20, power=0.58, variant="open",
            skill_tags=["transition", "boss", "environment"], use_cases=["裂隙展开", "Boss 入场", "场景撕裂"], tags=["rift", "open", "void"]),
    _mk_vfx("fx_rift_collapse", "虚空裂隙·闭合", "rift", "arcane_violet", frames=20, power=0.66, variant="collapse",
            skill_tags=["transition", "boss", "environment", "combat"], use_cases=["裂隙闭合", "Boss 退场", "转场收尾"], tags=["rift", "collapse", "void"]),
    _mk_vfx("fx_scene_crossfade", "场景交接·标准", "scene", "holy_gold", frames=20, power=0.58,
            skill_tags=["transition", "environment", "tutorial"], use_cases=["场景切换", "章节过渡", "新手区域切换"], tags=["scene", "crossfade", "transition"]),
    _mk_vfx("fx_wipe_band", "宽幕擦除·标准", "wipe", "arcane_violet", frames=20, power=0.62, variant="band",
            skill_tags=["transition", "ui", "feedback"], use_cases=["宽屏擦除转场", "关卡过渡", "章节切换"], tags=["wipe", "band", "curtain"]),
    _mk_vfx("fx_wipe_iris", "光圈擦除·标准", "wipe", "volt_cyan", frames=18, power=0.55, variant="iris",
            skill_tags=["transition", "ui", "feedback", "tutorial"], use_cases=["光圈擦除", "镜头转场", "转场教学"], tags=["wipe", "iris", "circle"]),
    # === B4 天气主题 ×10（3 hero + 7 标准，含 4 套无缝循环 VFX）===
    _mk_vfx("fx_hero_thunderstorm", "雷暴天幕", "thunderstorm", "volt_cyan", hero=True, hero_key="thunderstorm", frames=24, power=0.74,
            skill_tags=["weather", "combat", "boss", "environment"], use_cases=["雷暴天气命中", "Boss 落雷预警", "户外场景战斗"], tags=["weather", "thunderstorm", "rain", "hero"], hitstop=40, shake=5),
    _mk_vfx("fx_hero_sandstorm", "沙暴之眼", "sandstorm", "holy_gold", hero=True, hero_key="sandstorm", frames=24, power=0.72,
            skill_tags=["weather", "environment", "combat", "movement"], use_cases=["沙尘暴区域", "Boss 场地压制", "沙漠关卡氛围"], tags=["weather", "sandstorm", "dust", "hero"], hitstop=15, shake=3),
    _mk_vfx("fx_hero_blizzard", "暴雪领域", "blizzard", "frost_azure", hero=True, hero_key="blizzard", frames=24, power=0.72,
            skill_tags=["weather", "status", "environment", "boss"], use_cases=["暴风雪天气", "寒冷减速区域", "Boss 冰原阶段"], tags=["weather", "blizzard", "snow", "hero"], hitstop=12, shake=2),
    _mk_vfx("fx_weather_rain_loop", "雨幕循环·标准", "rain_loop", "frost_azure", frames=24, power=0.58, variant="rain", loop=True,
            skill_tags=["weather", "environment", "feedback"], use_cases=["雨天环境循环", "水面关卡铺底", "场景天气层"], tags=["weather", "rain", "loop"]),
    _mk_vfx("fx_weather_snow_loop", "飘雪循环·标准", "snow_loop", "frost_azure", frames=24, power=0.55, variant="snow", loop=True,
            skill_tags=["weather", "environment", "status"], use_cases=["雪天环境循环", "冰原关卡铺底", "寒冷氛围"], tags=["weather", "snow", "loop"]),
    _mk_vfx("fx_weather_fog_loop", "薄雾循环·标准", "fog_loop", "steel_ash", frames=24, power=0.55, variant="fog", loop=True,
            skill_tags=["weather", "environment", "tutorial"], use_cases=["雾天环境循环", "探索氛围铺底", "视野限制提示"], tags=["weather", "fog", "loop"]),
    _mk_vfx("fx_weather_sand_loop", "沙尘循环·标准", "sand_loop", "holy_gold", frames=24, power=0.58, variant="sand", loop=True,
            skill_tags=["weather", "environment", "movement"], use_cases=["沙尘环境循环", "沙漠关卡铺底", "风沙移动提示"], tags=["weather", "sand", "loop"]),
    _mk_vfx("fx_weather_wind_gust", "狂风阵风·标准", "wind", "gale_jade", frames=18, power=0.6, direction=0,
            skill_tags=["weather", "movement", "environment"], use_cases=["阵风击退", "风场机关", "户外位移反馈"], tags=["weather", "wind", "gust"]),
    _mk_vfx("fx_weather_rain_splash", "雨滴溅落·标准", "rain_splash", "frost_azure", frames=16, power=0.52,
            skill_tags=["weather", "environment", "feedback"], use_cases=["雨滴落地溅射", "湿地脚步反馈", "雨天场景点缀"], tags=["weather", "rain", "splash"]),
    _mk_vfx("fx_weather_hail_impact", "冰雹砸落·标准", "hail", "frost_azure", frames=18, power=0.62,
            skill_tags=["weather", "combat", "status"], use_cases=["冰雹命中", "冰雹砸地", "寒冷伤害反馈"], tags=["weather", "hail", "impact"]),
    # === B5 地形与元素地砖主题 ×10（3 hero + 4 标准 + 3 环境循环）===
    _mk_vfx("fx_hero_lava_eruption", "熔岩喷涌", "lava_eruption", "fire_ember", hero=True, hero_key="lava_eruption", frames=24, power=0.74,
            skill_tags=["environment", "combat", "status", "boss"], use_cases=["熔岩地形喷发", "Boss 地面技能", "火山关卡陷阱"], tags=["environment", "terrain", "lava", "hero"], hitstop=35, shake=4),
    _mk_vfx("fx_hero_ice_field", "霜寒冰域", "ice_field", "frost_azure", hero=True, hero_key="ice_field", frames=24, power=0.72,
            skill_tags=["environment", "status", "movement", "boss"], use_cases=["冰面领域展开", "湿滑地形控制", "Boss 冰原阶段"], tags=["environment", "terrain", "ice", "hero"], hitstop=10, shake=2),
    _mk_vfx("fx_hero_sand_vortex", "流沙漩涡", "sand_vortex", "holy_gold", hero=True, hero_key="sand_vortex", frames=24, power=0.72,
            skill_tags=["environment", "movement", "combat", "boss"], use_cases=["流沙地形控制", "沙地陷阱", "Boss 场地压制"], tags=["environment", "terrain", "sand", "hero"], hitstop=12, shake=2),
    _mk_vfx("fx_terrain_heat_haze", "热浪升腾·循环", "heat_haze", "fire_ember", frames=24, power=0.55, variant="heat", loop=True,
            skill_tags=["environment", "weather", "feedback"], use_cases=["熔岩地形热浪", "沙漠高温氛围", "地面热扭曲"], tags=["environment", "terrain", "heat", "loop"]),
    _mk_vfx("fx_terrain_cold_aura", "寒气缭绕·循环", "cold_aura", "frost_azure", frames=24, power=0.55, variant="cold", loop=True,
            skill_tags=["environment", "status", "weather"], use_cases=["冰面地形寒气", "寒冷区域氛围", "减速地形提示"], tags=["environment", "terrain", "cold", "loop"]),
    _mk_vfx("fx_terrain_sand_whirl", "沙卷气流·循环", "sand_whirl", "holy_gold", frames=24, power=0.55, variant="sand", loop=True,
            skill_tags=["environment", "movement", "weather"], use_cases=["沙地地形气流", "流沙区域氛围", "沙漠关卡铺底"], tags=["environment", "terrain", "sand", "loop"]),
    _mk_vfx("fx_terrain_lava_bubble", "熔岩气泡·标准", "lava_bubble", "fire_ember", frames=18, power=0.58,
            skill_tags=["environment", "combat", "feedback"], use_cases=["熔岩气泡破裂", "地面灼烧点", "火山场景互动"], tags=["environment", "terrain", "lava", "bubble"], hitstop=4, shake=1),
    _mk_vfx("fx_terrain_ice_shatter", "冰面碎裂·标准", "ice_shatter", "frost_azure", frames=18, power=0.6,
            skill_tags=["environment", "combat", "feedback"], use_cases=["冰面碎裂", "冰层陷阱触发", "寒冷命中反馈"], tags=["environment", "terrain", "ice", "shatter"], hitstop=8, shake=2),
    _mk_vfx("fx_terrain_quicksand_grip", "流沙下陷·标准", "quicksand_grip", "holy_gold", frames=20, power=0.58,
            skill_tags=["environment", "movement", "status"], use_cases=["流沙下陷", "沙地陷阱触发", "移动限制"], tags=["environment", "terrain", "sand", "quicksand"]),
    _mk_vfx("fx_terrain_gear_spark", "齿轮火花·标准", "gear_spark", "steel_ash", frames=18, power=0.55,
            skill_tags=["environment", "combat", "feedback"], use_cases=["机关齿轮触发", "机关陷阱火花", "机械地形反馈"], tags=["environment", "terrain", "mechanism", "spark"], hitstop=4, shake=1),
    # === B6 Boss 一阶段主题 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_boss_telegraph", "Boss 预警领域", "boss_warning", "void_crimson", hero=True, hero_key="boss_telegraph", frames=24, power=0.72,
            skill_tags=["boss", "combat", "feedback", "tutorial"], use_cases=["Boss 全屏预警", "阶段一技能预告", "新手机制教学"], tags=["boss", "warning", "telegraph", "hero"], hitstop=0, shake=3),
    _mk_vfx("fx_hero_boss_slam", "Boss 震地重击", "boss_slam", "void_crimson", hero=True, hero_key="boss_slam", frames=24, power=0.74,
            skill_tags=["boss", "combat", "environment", "feedback"], use_cases=["Boss 震地范围技", "阶段一近身重击", "地面冲击预警"], tags=["boss", "slam", "quake", "hero"], hitstop=45, shake=6),
    _mk_vfx("fx_hero_boss_beam_sweep", "Boss 横扫光束", "boss_beam", "neon_magenta", hero=True, hero_key="boss_beam_sweep", frames=24, power=0.72,
            skill_tags=["boss", "combat", "feedback", "tutorial"], use_cases=["Boss 扇形光束扫射", "阶段一远程技能", "预警走位教学"], tags=["boss", "beam", "sweep", "hero"], hitstop=25, shake=3),
    _mk_vfx("fx_boss_warning_circle", "预警法阵·标准", "boss_warning", "void_crimson", frames=20, power=0.58,
            skill_tags=["boss", "combat", "tutorial"], use_cases=["Boss 技能预警圈", "范围技能提示", "阶段一预警"], tags=["boss", "warning", "circle"], hitstop=0, shake=2),
    _mk_vfx("fx_boss_summon_motes", "召唤魂火·标准", "boss_summon", "arcane_violet", frames=22, power=0.6, variant="motes",
            skill_tags=["boss", "combat", "feedback"], use_cases=["Boss 召唤小怪魂火", "召唤特效", "阶段一召唤"], tags=["boss", "summon", "motes"], hitstop=0, shake=2),
    _mk_vfx("fx_boss_summon_gate", "召唤裂隙门·标准", "boss_summon", "arcane_violet", frames=22, power=0.64, variant="gate",
            skill_tags=["boss", "combat", "transition", "environment"], use_cases=["Boss 召唤裂隙门", "小怪入场", "阶段一召唤"], tags=["boss", "summon", "gate"], hitstop=0, shake=2),
    _mk_vfx("fx_boss_slam_shockwave", "震地冲击波·标准", "boss_slam", "steel_ash", frames=20, power=0.6, variant="shockwave",
            skill_tags=["boss", "combat", "environment"], use_cases=["Boss 震地冲击波", "地面范围预警", "阶段一震地"], tags=["boss", "slam", "shockwave"], hitstop=35, shake=5),
    _mk_vfx("fx_boss_slam_rubble", "震地碎石·标准", "boss_slam", "steel_ash", frames=22, power=0.66, variant="rubble",
            skill_tags=["boss", "combat", "environment", "feedback"], use_cases=["Boss 震地落石", "碎石场面反馈", "阶段一震地"], tags=["boss", "slam", "rubble"], hitstop=30, shake=4),
    _mk_vfx("fx_boss_beam_cannon", "蓄能光束炮·标准", "boss_beam", "neon_magenta", frames=20, power=0.62,
            skill_tags=["boss", "combat", "feedback"], use_cases=["Boss 蓄能光束炮", "远程弹道预警", "阶段一光束"], tags=["boss", "beam", "cannon"], hitstop=20, shake=3),
    _mk_vfx("fx_boss_phase_flash", "阶段切换闪光·标准", "boss_phase", "arcane_violet", frames=22, power=0.64,
            skill_tags=["boss", "transition", "feedback", "tutorial"], use_cases=["Boss 阶段切换", "阶段一结束转场", "全屏提示"], tags=["boss", "phase", "flash"], hitstop=0, shake=3),
    # === B7 Boss 二阶段主题 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_boss_enrage", "Boss 狂暴咆哮", "boss_enrage", "void_crimson", hero=True, hero_key="boss_enrage", frames=24, power=0.74,
            skill_tags=["boss", "combat", "status", "feedback"], use_cases=["Boss 二阶段狂暴", "全屏怒吼", "狂暴预警"], tags=["boss", "enrage", "roar", "hero"], hitstop=30, shake=5),
    _mk_vfx("fx_hero_boss_ultimate", "Boss 全屏大招", "boss_ultimate", "neon_magenta", hero=True, hero_key="boss_ultimate", frames=24, power=0.76,
            skill_tags=["boss", "combat", "feedback", "transition"], use_cases=["Boss 二阶段全屏大招", "团灭预警", "全屏冲击"], tags=["boss", "ultimate", "fullscreen", "hero"], hitstop=45, shake=6),
    _mk_vfx("fx_hero_boss_finisher", "Boss 终结审判", "boss_finisher", "void_crimson", hero=True, hero_key="boss_finisher", frames=24, power=0.78, direction=90.0,
            skill_tags=["boss", "combat", "feedback", "tutorial"], use_cases=["Boss 终结技", "二阶段斩杀", "审判光柱"], tags=["boss", "finisher", "verdict", "hero"], hitstop=60, shake=8),
    _mk_vfx("fx_boss_enrage_roar", "狂暴咆哮·标准", "boss_enrage", "void_crimson", frames=20, power=0.6,
            skill_tags=["boss", "combat", "status"], use_cases=["Boss 狂暴怒吼", "二阶段开场地波", "范围威吓"], tags=["boss", "enrage", "roar"], hitstop=25, shake=5),
    _mk_vfx("fx_boss_enrage_aura", "狂暴气息·循环", "boss_enrage_loop", "void_crimson", frames=24, power=0.58, loop=True,
            skill_tags=["boss", "status", "weather", "feedback"], use_cases=["Boss 二阶段狂暴氛围", "狂暴常驻环", "怒气光环"], tags=["boss", "enrage", "aura", "loop"]),
    _mk_vfx("fx_boss_ultimate_ring", "大招冲击环·标准", "boss_ultimate", "neon_magenta", frames=22, power=0.64,
            skill_tags=["boss", "combat", "feedback"], use_cases=["Boss 全屏冲击波", "二阶段范围技", "团灭预警"], tags=["boss", "ultimate", "ring"], hitstop=45, shake=6),
    _mk_vfx("fx_boss_ultimate_rain", "星陨光雨·标准", "boss_ultimate", "arcane_violet", frames=22, power=0.62, variant="rain",
            skill_tags=["boss", "combat", "weather", "feedback"], use_cases=["Boss 天降弹幕", "二阶段落点预警", "星陨光雨"], tags=["boss", "ultimate", "rain"], hitstop=35, shake=4),
    _mk_vfx("fx_boss_shield_raise", "护盾展开·标准", "boss_shield", "arcane_violet", frames=20, power=0.6,
            skill_tags=["boss", "status", "tutorial", "feedback"], use_cases=["Boss 二阶段护盾展开", "护盾阶段提示", "破盾教学"], tags=["boss", "shield", "raise"], hitstop=0, shake=0),
    _mk_vfx("fx_boss_shield_break", "护盾破碎·标准", "boss_shield", "arcane_violet", frames=20, power=0.62, variant="break",
            skill_tags=["boss", "status", "combat", "feedback"], use_cases=["Boss 护盾击破", "破盾反馈", "二阶段破防"], tags=["boss", "shield", "break"], hitstop=20, shake=3),
    _mk_vfx("fx_boss_shield_loop", "护盾维持·循环", "boss_shield_loop", "arcane_violet", frames=24, power=0.56, loop=True,
            skill_tags=["boss", "status", "weather", "feedback"], use_cases=["Boss 护盾常驻循环", "二阶段护盾氛围", "无敌护盾提示"], tags=["boss", "shield", "loop"]),
    # === B8 状态主题 ×10（3 hero + 4 施加 + 2 持续循环 + 1 消失）===
    _mk_vfx("fx_hero_shield_burst", "圣盾庇护", "status_shield", "arcane_violet", hero=True, hero_key="status_shield_burst", frames=24, power=0.68,
            skill_tags=["status", "combat", "feedback", "tutorial"], use_cases=["护盾施加", "圣盾爆发", "状态教学"], tags=["status", "shield", "buff", "hero"]),
    _mk_vfx("fx_hero_revive_miracle", "复苏奇迹", "status_revive", "holy_gold", hero=True, hero_key="status_revive_miracle", frames=24, power=0.72,
            skill_tags=["status", "combat", "feedback", "tutorial"], use_cases=["复活施放", "复活仪式", "团队救援"], tags=["status", "revive", "hero"]),
    _mk_vfx("fx_hero_lifesteal_drain", "汲血领域", "status_lifesteal", "void_crimson", hero=True, hero_key="status_lifesteal_drain", frames=24, power=0.72, direction=180.0,
            skill_tags=["status", "combat", "feedback"], use_cases=["吸血施放", "生命汲取", "吸血技能"], tags=["status", "lifesteal", "drain", "hero"], hitstop=8, shake=1),
    _mk_vfx("fx_status_shield_apply", "护盾施加·标准", "status_shield", "arcane_violet", frames=20, power=0.56, variant="shield",
            skill_tags=["status", "combat", "feedback"], use_cases=["护盾施加", "增益附加", "护盾提示"], tags=["status", "shield", "apply"]),
    _mk_vfx("fx_status_stun_apply", "眩晕施加·标准", "status_stun", "volt_cyan", frames=20, power=0.58, variant="stun",
            skill_tags=["status", "combat", "feedback"], use_cases=["眩晕施加", "控制命中", "眩晕提示"], tags=["status", "stun", "apply"], hitstop=6, shake=1),
    _mk_vfx("fx_status_slow_apply", "减速施加·标准", "status_slow", "frost_azure", frames=20, power=0.56, variant="slow",
            skill_tags=["status", "movement", "feedback"], use_cases=["减速施加", "冰缓命中", "减速提示"], tags=["status", "slow", "apply"]),
    _mk_vfx("fx_status_burn_apply", "灼烧施加·标准", "status_burn", "fire_ember", frames=20, power=0.58, variant="burn",
            skill_tags=["status", "combat", "feedback"], use_cases=["灼烧施加", "点燃命中", "灼烧提示"], tags=["status", "burn", "apply"], hitstop=4, shake=1),
    _mk_vfx("fx_status_lifesteal_loop", "吸血循环·持续", "status_lifesteal_loop", "void_crimson", frames=24, power=0.55, variant="lifesteal", loop=True,
            skill_tags=["status", "combat", "weather", "feedback"], use_cases=["吸血持续", "生命汲取循环", "吸血状态提示"], tags=["status", "lifesteal", "loop"]),
    _mk_vfx("fx_status_burn_loop", "灼烧循环·持续", "status_burn_loop", "fire_ember", frames=24, power=0.55, variant="burn", loop=True,
            skill_tags=["status", "combat", "weather", "feedback"], use_cases=["灼烧持续", "点燃循环", "灼烧状态提示"], tags=["status", "burn", "loop"]),
    _mk_vfx("fx_status_cleanse_expire", "状态净化消失·标准", "status_expire", "frost_azure", frames=18, power=0.55,
            skill_tags=["status", "feedback", "ui", "tutorial"], use_cases=["减益消失", "净化驱散", "状态到期"], tags=["status", "cleanse", "expire"]),
    # === B9 治疗/辅助/召唤/连携主题 ×10（3 hero + 7 标准，全部 ownership=ally）===
    _mk_vfx("fx_hero_heal_bloom", "生命绽放", "support_heal", "gale_jade", hero=True, hero_key="heal_bloom", frames=24, power=0.72, ownership="ally",
            skill_tags=["status", "feedback", "ui", "tutorial"], use_cases=["友方单体治疗", "群体治疗光效", "治疗技能展示"], tags=["support", "heal", "bloom", "ally", "hero"], intent=["治疗光效", "友方", "生命绽放"]),
    _mk_vfx("fx_hero_support_chorus", "辅助共鸣", "support_buff", "holy_gold", hero=True, hero_key="support_chorus", frames=24, power=0.7, ownership="ally",
            skill_tags=["status", "combat", "feedback", "ui"], use_cases=["友方增益光环", "团队增益", "辅助技能展示"], tags=["support", "buff", "aura", "ally", "hero"], intent=["增益光环", "友方", "辅助共鸣"]),
    _mk_vfx("fx_hero_summon_guardian", "守护召唤", "summon_guardian", "frost_azure", hero=True, hero_key="summon_guardian", frames=24, power=0.72, ownership="ally",
            skill_tags=["status", "transition", "feedback", "combat"], use_cases=["友方守护召唤", "召唤物出现与存在", "召唤技能展示"], tags=["support", "summon", "guardian", "ally", "hero"], intent=["召唤物", "友方", "守护"]),
    _mk_vfx("fx_support_heal_tick", "治疗脉冲·标准", "support_heal_tick", "gale_jade", frames=18, power=0.56, ownership="ally",
            skill_tags=["status", "feedback", "ui"], use_cases=["持续治疗跳", "友方治疗提示", "治疗跳字光效"], tags=["support", "heal", "tick", "ally"], intent=["治疗光效", "友方"]),
    _mk_vfx("fx_support_heal_aura", "治疗光环·循环", "support_heal_loop", "gale_jade", frames=24, power=0.54, variant="heal", loop=True, ownership="ally",
            skill_tags=["status", "weather", "feedback"], use_cases=["友方治疗光环", "持续恢复区域", "辅助常驻光环"], tags=["support", "heal", "aura", "loop", "ally"], intent=["治疗光效", "友方", "光环"]),
    _mk_vfx("fx_support_buff_aura", "增益光环·循环", "support_buff_loop", "holy_gold", frames=24, power=0.54, variant="buff", loop=True, ownership="ally",
            skill_tags=["status", "weather", "feedback"], use_cases=["友方增益光环", "攻击/防御增益常驻", "辅助光环"], tags=["support", "buff", "aura", "loop", "ally"], intent=["增益光环", "友方"]),
    _mk_vfx("fx_summon_appear_circle", "召唤出现法阵·标准", "summon_appear", "frost_azure", frames=20, power=0.58, ownership="ally",
            skill_tags=["status", "transition", "feedback"], use_cases=["召唤物出现", "友方召唤阵", "召唤登场"], tags=["support", "summon", "appear", "ally"], intent=["召唤物", "出现", "友方"]),
    _mk_vfx("fx_summon_presence_loop", "召唤物存在光环·循环", "summon_presence_loop", "frost_azure", frames=24, power=0.54, loop=True, ownership="ally",
            skill_tags=["status", "weather", "feedback"], use_cases=["召唤物存在提示", "召唤物常驻光环", "召唤持续阶段"], tags=["support", "summon", "presence", "loop", "ally"], intent=["召唤物", "存在", "友方"]),
    _mk_vfx("fx_summon_dismiss", "召唤物消失·标准", "summon_dismiss", "frost_azure", frames=18, power=0.56, ownership="ally",
            skill_tags=["status", "transition", "feedback"], use_cases=["召唤物消失", "召唤到期", "召唤退场"], tags=["support", "summon", "dismiss", "ally"], intent=["召唤物", "消失", "友方"]),
    _mk_vfx("fx_combo_link_line", "连携连接线·标准", "combo_link", "volt_cyan", frames=20, power=0.56, ownership="ally",
            skill_tags=["combat", "feedback", "status", "ui"], use_cases=["友方连携连线", "双人合击连接", "连携技能提示"], tags=["support", "combo", "link", "ally"], intent=["连携", "连线", "友方"]),
    # === B10 技能树/装备/背包/物品栏 UI 主题 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_skill_unlock", "技能觉醒", "ui_skill_unlock", "arcane_violet", hero=True, hero_key="skill_unlock", frames=24, power=0.72,
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能节点解锁", "技能树大节点点亮", "技能学习反馈"], tags=["ui", "skill_tree", "unlock", "hero"], intent=["UI", "技能树", "节点解锁"], ownership="neutral"),
    _mk_vfx("fx_hero_equipment_forge", "装备锻造", "ui_equip_forge", "steel_ash", hero=True, hero_key="equip_forge", frames=24, power=0.7,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["装备锻造强化", "装备升阶", "铁匠铺反馈"], tags=["ui", "equipment", "forge", "hero"], intent=["UI", "装备", "锻造"], ownership="neutral"),
    _mk_vfx("fx_hero_inventory_upgrade", "背包扩容", "ui_inventory_upgrade", "gale_jade", hero=True, hero_key="inventory_upgrade", frames=24, power=0.7,
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["背包扩容升级", "物品栏扩展", "格子解锁反馈"], tags=["ui", "inventory", "upgrade", "hero"], intent=["UI", "背包", "扩容"], ownership="neutral"),
    _mk_vfx("fx_ui_skill_node_activate", "技能节点激活·标准", "ui_node_activate", "arcane_violet", frames=18, power=0.56,
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能节点激活", "技能树小节点点亮", "学习反馈"], tags=["ui", "skill_tree", "node", "activate"], intent=["UI", "技能树节点"], ownership="neutral"),
    _mk_vfx("fx_ui_skill_node_ready", "技能节点可点亮·循环", "ui_node_ready", "arcane_violet", frames=24, power=0.54, variant="ready", loop=True,
            skill_tags=["ui", "weather", "feedback"], use_cases=["技能节点可点亮提示", "技能点可用循环", "技能树引导"], tags=["ui", "skill_tree", "node", "ready", "loop"], intent=["UI", "技能节点", "循环"], ownership="neutral"),
    _mk_vfx("fx_ui_equipment_equip_flash", "装备穿戴闪光·标准", "ui_equip_flash", "steel_ash", frames=18, power=0.56,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["装备穿戴闪光", "换装反馈", "装备槽激活"], tags=["ui", "equipment", "equip", "flash"], intent=["UI", "装备", "穿戴"], ownership="neutral"),
    _mk_vfx("fx_ui_equipment_set_bonus", "套装共鸣连线·标准", "ui_set_bonus", "holy_gold", frames=20, power=0.58,
            skill_tags=["ui", "combat", "feedback"], use_cases=["套装件共鸣连线", "装备槽联动", "套装激活"], tags=["ui", "equipment", "set", "link"], intent=["UI", "装备", "套装共鸣"], ownership="neutral"),
    _mk_vfx("fx_ui_inventory_item_glow", "物品栏稀有度光效·循环", "ui_item_glow", "holy_gold", frames=24, power=0.54, variant="item", loop=True,
            skill_tags=["ui", "weather", "feedback"], use_cases=["物品栏稀有度光效", "背包物品呼吸光", "拾取高亮"], tags=["ui", "inventory", "item", "glow", "loop"], intent=["UI", "物品栏", "循环"], ownership="neutral"),
    _mk_vfx("fx_ui_inventory_full_warning", "背包已满警告·标准", "ui_inventory_full", "void_crimson", frames=20, power=0.56,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["背包已满警告", "物品栏溢出提示", "拾取失败反馈"], tags=["ui", "inventory", "full", "warning"], intent=["UI", "背包", "警告"], ownership="neutral"),
    _mk_vfx("fx_ui_item_merge_flash", "物品合成闪光·标准", "ui_item_merge", "gale_jade", frames=20, power=0.58,
            skill_tags=["ui", "feedback", "status"], use_cases=["物品堆叠合成", "背包整理合并", "合成反馈"], tags=["ui", "inventory", "item", "merge"], intent=["UI", "背包", "合成"], ownership="neutral"),
    # === B11 场景机关/陷阱/宝箱/探索交互 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_chest_open_burst", "宝箱开启", "explore_chest", "holy_gold", hero=True, hero_key="explore_chest_open", frames=24, power=0.72,
            skill_tags=["environment", "tutorial", "feedback", "ui"], use_cases=["宝箱开启", "奖励爆发", "探索奖励反馈"], tags=["explore", "chest", "open", "hero"], intent=["宝箱", "交互反馈", "场景"], ownership="neutral"),
    _mk_vfx("fx_hero_trap_spike_erupt", "陷阱尖刺爆发", "explore_trap", "fire_ember", hero=True, hero_key="explore_trap_erupt", frames=24, power=0.72,
            skill_tags=["environment", "combat", "feedback"], use_cases=["陷阱触发", "地刺爆发", "场景伤害反馈"], tags=["explore", "trap", "spike", "hero"], hitstop=20, shake=4, intent=["陷阱", "交互反馈", "场景"], ownership="neutral"),
    _mk_vfx("fx_hero_mechanism_unlock", "机关解锁", "explore_mechanism", "gale_jade", hero=True, hero_key="explore_mechanism_unlock", frames=24, power=0.7,
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关解锁", "探索解谜反馈", "机关开启"], tags=["explore", "mechanism", "unlock", "hero"], intent=["机关", "交互反馈", "场景"], ownership="neutral"),
    _mk_vfx("fx_interact_highlight_ring", "可交互高亮环·循环", "explore_interact_highlight", "volt_cyan", frames=24, power=0.55, variant="interact", loop=True,
            skill_tags=["environment", "ui", "tutorial", "feedback"], use_cases=["可交互物高亮", "探索提示环", "交互热点循环"], tags=["explore", "interact", "highlight", "loop"], intent=["可交互高亮", "循环", "场景"], ownership="neutral"),
    _mk_vfx("fx_trap_warning_loop", "陷阱预警环·循环", "explore_trap_warning", "fire_ember", frames=24, power=0.55, variant="warning", loop=True,
            skill_tags=["environment", "combat", "feedback"], use_cases=["陷阱预警循环", "危险区域提示", "场景机关预警"], tags=["explore", "trap", "warning", "loop"], intent=["陷阱", "预警", "循环"], ownership="neutral"),
    _mk_vfx("fx_trap_trigger_snap", "陷阱触发收束·标准", "explore_trap_snap", "fire_ember", frames=18, power=0.58,
            skill_tags=["environment", "combat", "feedback"], use_cases=["陷阱触发收束", "地刺收合反馈", "机关命中"], tags=["explore", "trap", "snap"], hitstop=8, shake=2, intent=["陷阱", "触发", "场景"], ownership="neutral"),
    _mk_vfx("fx_mechanism_switch_on", "机关开启·标准", "explore_mechanism_on", "gale_jade", frames=20, power=0.58, variant="on",
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关开启", "开关点亮", "探索解谜反馈"], tags=["explore", "mechanism", "on"], intent=["机关", "开启", "场景"], ownership="neutral"),
    _mk_vfx("fx_mechanism_switch_off", "机关关闭·标准", "explore_mechanism_off", "steel_ash", frames=18, power=0.55, variant="off",
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关关闭", "开关熄灭", "探索解谜复位"], tags=["explore", "mechanism", "off"], intent=["机关", "关闭", "场景"], ownership="neutral"),
    _mk_vfx("fx_chest_lock_pop", "宝箱锁扣弹开·标准", "explore_chest_lock", "holy_gold", frames=18, power=0.56,
            skill_tags=["environment", "tutorial", "ui", "feedback"], use_cases=["宝箱锁扣弹开", "开启瞬间反馈", "探索交互"], tags=["explore", "chest", "lock"], intent=["宝箱", "开合", "场景"], ownership="neutral"),
    _mk_vfx("fx_explore_discovery_ping", "探索发现提示·标准", "explore_discovery_ping", "gale_jade", frames=20, power=0.56,
            skill_tags=["environment", "tutorial", "ui", "feedback"], use_cases=["探索发现提示", "隐藏点提示", "探索交互反馈"], tags=["explore", "discovery", "ping"], intent=["探索", "发现", "交互反馈"], ownership="neutral"),
    # === B12 关卡结算/奖励/任务完成/过渡 ×10（3 hero + 2 循环 + 5 标准）===
    _mk_vfx("fx_hero_stage_clear", "关卡结算·通关", "settle_clear", "holy_gold", hero=True, hero_key="settle_stage_clear", frames=24, power=0.74,
            skill_tags=["ui", "transition", "feedback", "tutorial"], use_cases=["关卡结算通关", "胜利盖章", "结算面板主视觉"], tags=["settle", "stage_clear", "stamp", "hero"], intent=["结算", "通关", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_hero_mission_complete", "任务完成", "settle_mission", "gale_jade", hero=True, hero_key="settle_mission_complete", frames=24, power=0.72,
            skill_tags=["ui", "tutorial", "feedback", "status"], use_cases=["任务完成", "任务链达成", "任务面板主视觉"], tags=["settle", "mission", "complete", "hero"], intent=["结算", "任务完成", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_hero_reward_reveal", "奖励揭晓", "reward_reveal", "neon_magenta", hero=True, hero_key="reward_reveal", frames=24, power=0.74,
            skill_tags=["ui", "feedback", "transition", "tutorial"], use_cases=["奖励揭晓", "奖励弹出主视觉", "领取奖励节奏"], tags=["settle", "reward", "reveal", "hero"], intent=["奖励", "揭晓", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_settlement_star_pop", "星级弹出·标准", "settle_star", "holy_gold", frames=20, power=0.58,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["星级弹出", "单颗星点亮", "评分展示"], tags=["settle", "star", "pop"], intent=["结算", "星级", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_settlement_glow_loop", "结算面板循环光·循环", "settle_loop", "holy_gold", frames=24, power=0.54, loop=True,
            skill_tags=["ui", "weather", "feedback"], use_cases=["结算面板常驻光效", "星级背景循环", "结算待机氛围"], tags=["settle", "glow", "loop"], intent=["结算", "循环", "面板"], ownership="neutral"),
    _mk_vfx("fx_reward_pop_burst", "奖励弹出爆发·标准", "reward_pop", "neon_magenta", frames=20, power=0.58,
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["奖励弹出爆发", "道具获得闪光", "奖励节奏点"], tags=["settle", "reward", "pop"], intent=["奖励", "弹出", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_reward_item_float_loop", "奖励物品悬浮循环·循环", "reward_loop", "gale_jade", frames=24, power=0.54, loop=True,
            skill_tags=["ui", "weather", "feedback"], use_cases=["奖励物品悬浮光效", "奖励展示台常驻光", "待领取循环"], tags=["settle", "reward", "float", "loop"], intent=["奖励", "循环", "展示"], ownership="neutral"),
    _mk_vfx("fx_mission_progress_tick", "任务进度推进·标准", "mission_tick", "gale_jade", frames=18, power=0.56,
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["任务进度推进", "任务条目完成", "进度条跳动"], tags=["settle", "mission", "tick"], intent=["任务", "进度", "奖励节奏"], ownership="neutral"),
    _mk_vfx("fx_mission_badge_stamp", "任务徽章盖章·标准", "mission_stamp", "gale_jade", frames=20, power=0.56,
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["任务徽章盖章", "任务完成确认", "结算徽记"], tags=["settle", "mission", "badge", "stamp"], intent=["任务", "徽章", "结算"], ownership="neutral"),
    _mk_vfx("fx_next_stage_transition", "下一关过渡·标准", "next_stage", "arcane_violet", frames=22, power=0.6,
            skill_tags=["transition", "ui", "feedback", "tutorial"], use_cases=["下一关过渡", "关卡切换", "继续前进"], tags=["settle", "next_stage", "transition"], intent=["过渡", "下一关", "结算"], ownership="neutral"),
    # === B13 终局收口：多元素反应与覆盖补齐 ×10（3 hero + 7 标准）===
    _mk_vfx("fx_hero_reaction_overload", "雷火超载", "reaction_overload", "fire_ember", hero=True, hero_key="reaction_overload", frames=24, power=0.76, ownership="neutral",
            skill_tags=["combat", "boss", "feedback", "status"], use_cases=["雷火超载", "双元素反应终局", "Boss 终局爆发"], tags=["reaction", "overload", "fire", "thunder", "endgame", "hero"], intent=["终局", "元素反应", "多元素"]),
    _mk_vfx("fx_hero_reaction_superconduct", "冰雷超导", "reaction_superconduct", "frost_azure", hero=True, hero_key="reaction_superconduct", frames=24, power=0.74, ownership="neutral",
            skill_tags=["combat", "boss", "feedback", "weather"], use_cases=["冰雷超导", "冰雷反应终局", "Boss 终局控制"], tags=["reaction", "superconduct", "ice", "thunder", "endgame", "hero"], intent=["终局", "元素反应", "控制"]),
    _mk_vfx("fx_hero_reaction_resonance", "万象共鸣", "reaction_resonance", "neon_magenta", hero=True, hero_key="reaction_resonance", frames=24, power=0.76, ownership="neutral",
            skill_tags=["combat", "boss", "feedback", "movement"], use_cases=["三元素共鸣", "终局终结技", "全屏元素冲击"], tags=["reaction", "resonance", "endgame", "hero"], intent=["终局", "元素共鸣", "多元素"]),
    _mk_vfx("fx_reaction_chain_lightning", "元素连锁·雷链", "reaction_chain", "volt_cyan", frames=20, power=0.58, ownership="neutral",
            skill_tags=["combat", "weather", "feedback", "boss"], use_cases=["元素连锁雷链", "双目标雷电传导", "连锁反应"], tags=["reaction", "chain", "lightning", "weather"], intent=["元素反应", "连锁", "雷"]),
    _mk_vfx("fx_reaction_steam_burst", "蒸汽爆发", "reaction_steam", "frost_azure", frames=20, power=0.58, ownership="neutral",
            skill_tags=["combat", "weather", "status", "feedback"], use_cases=["水冰蒸汽爆发", "反应雾团", "蒸汽遮蔽"], tags=["reaction", "steam", "weather", "status"], intent=["元素反应", "蒸汽", "覆盖"]),
    _mk_vfx("fx_reaction_melt_shards", "融化碎晶", "reaction_melt", "fire_ember", frames=20, power=0.58, ownership="neutral",
            skill_tags=["combat", "status", "feedback", "environment"], use_cases=["冰火融化碎晶", "破冰反应", "碎晶飞溅"], tags=["reaction", "melt", "shard", "status"], intent=["元素反应", "融化", "碎晶"]),
    _mk_vfx("fx_endgame_arena_transition", "终局场地转场", "endgame_transition", "arcane_violet", frames=24, power=0.60, ownership="neutral",
            skill_tags=["transition", "boss", "ui", "feedback"], use_cases=["终局场地转场", "Boss 场景切换", "终局阶段过渡"], tags=["endgame", "transition", "arena"], intent=["过渡", "终局", "场地"]),
    _mk_vfx("fx_endgame_portal_shift", "终局传送门切换", "endgame_portal", "neon_magenta", frames=22, power=0.60, ownership="neutral",
            skill_tags=["transition", "weather", "movement", "feedback"], use_cases=["终局传送门切换", "跨区传送", "终局机动转场"], tags=["endgame", "portal", "transition", "movement"], intent=["过渡", "传送", "终局"]),
    _mk_vfx("fx_endgame_blink_dash", "终局瞬步", "endgame_blink", "gale_jade", frames=20, power=0.58, ownership="neutral",
            skill_tags=["movement", "combat", "feedback", "transition"], use_cases=["终局瞬步", "位移连携", "终局闪避"], tags=["endgame", "blink", "dash", "movement"], intent=["位移", "终局", "连携"]),
    _mk_vfx("fx_endgame_guard_crack", "终局护盾崩解", "endgame_guard", "arcane_violet", frames=20, power=0.60, ownership="neutral",
            skill_tags=["boss", "status", "combat", "feedback"], use_cases=["终局护盾崩解", "Boss 护盾破裂", "终局破盾"], tags=["endgame", "guard", "crack", "boss"], intent=["终局", "护盾", "破盾"]),
]


def _mk_art(cid, name, builder, palette, *, kind, stencil=None, pattern=None, animated=False, fx_frames=None, ornament=None, x=4, y=4, fx_x=4, fx_y=4, seed=0,
            skill_tags=None, use_cases=None, genre=None, phase=None, description=None, intent=None, tags=None,
            bg_role=None, pattern_role=None, pattern_name="dots", orn_name="orn_diamond", reskin_supported=False, ownership=None, **extra):
    cfg = {
        "id": cid, "name": name, "builder": builder, "palette": palette, "kind": kind,
        "stencil": stencil, "pattern": pattern, "animated": animated, "fx_frames": fx_frames,
        "ornament": ornament, "x": x, "y": y, "fx_x": fx_x, "fx_y": fx_y, "seed": seed,
        "skill_tags": list(skill_tags or []), "use_cases": list(use_cases or []),
        "genre": list(genre or GENRE_DEFAULT), "phase": list(phase or ["loop"]),
        "description": description or f"{name}：{kind} 美术配方（工厂矩阵生成）。",
        "intent": list(intent or use_cases or []), "tags": list(tags or []),
        "reskin_supported": reskin_supported,
        "loop": bool(animated or builder == "hero_gate"),
    }
    if ownership is not None:
        cfg["ownership"] = ownership
    if bg_role:
        cfg["bg_role"] = bg_role
    if pattern_role:
        cfg["pattern_role"] = pattern_role
    if builder == "ui_panel":
        cfg["pattern"] = pattern_name
        cfg["ornament"] = orn_name
    cfg.update(extra)
    return cfg


ART_ASSETS = [
    # 图标 ×12
    _mk_art("fx_icon_steel_blade", "精钢长剑", "icon", "steel_ash", kind="art.icon", stencil="icon_sword",
            skill_tags=["combat", "ui"], use_cases=["装备栏图标", "近战武器提示", "背包"], tags=["icon", "sword", "equipment"], intent=["图标", "武器"]),
    _mk_art("fx_icon_frost_guard", "寒霜护盾", "icon", "frost_azure", kind="art.icon", stencil="icon_shield",
            skill_tags=["combat", "status", "ui"], use_cases=["防御状态图标", "Boss 护盾提示", "装备栏"], tags=["icon", "shield", "defense"], intent=["图标", "护盾"]),
    _mk_art("fx_icon_jade_tonic", "翠玉药水", "icon", "gale_jade", kind="art.icon", stencil="icon_potion",
            skill_tags=["status", "ui", "tutorial"], use_cases=["治疗药水", "回复状态", "新手引导"], tags=["icon", "potion", "heal"], intent=["图标", "药水"]),
    _mk_art("fx_icon_gold_mark", "金币标记", "icon", "holy_gold", kind="art.icon", stencil="icon_coin",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["货币图标", "金币计数", "奖励提示"], tags=["icon", "coin", "currency"], intent=["图标", "货币"]),
    _mk_art("fx_icon_arcane_key", "奥术钥匙", "icon", "arcane_violet", kind="art.icon", stencil="icon_key",
            skill_tags=["tutorial", "environment", "ui"], use_cases=["钥匙道具", "关卡解锁", "背包"], tags=["icon", "key", "unlock"], intent=["图标", "钥匙"]),
    _mk_art("fx_icon_ember_cache", "余烬宝箱", "icon", "fire_ember", kind="art.icon", stencil="icon_chest",
            skill_tags=["ui", "tutorial", "boss"], use_cases=["奖励图标", "Boss 掉落提示", "宝箱"], tags=["icon", "chest", "reward"], intent=["图标", "宝箱"]),
    _mk_art("fx_icon_neon_gem", "霓虹宝石", "icon", "neon_magenta", kind="art.icon", stencil="icon_gem",
            skill_tags=["ui", "status", "feedback"], use_cases=["稀有掉落图标", "镶嵌提示", "奖励结算"], tags=["icon", "gem", "loot"], intent=["图标", "宝石"]),
    _mk_art("fx_icon_wind_arrow", "疾风箭", "icon", "gale_jade", kind="art.icon", stencil="icon_arrow",
            skill_tags=["movement", "combat", "tutorial"], use_cases=["方向指引", "移动技能图标", "新手引导"], tags=["icon", "arrow", "wind"], intent=["图标", "箭头"]),
    _mk_art("fx_icon_ember_bow", "炎木长弓", "icon", "fire_ember", kind="art.icon", stencil="icon_bow",
            skill_tags=["combat", "ui", "boss"], use_cases=["远程武器图标", "Boss 装备栏", "技能冷却"], tags=["icon", "bow", "ranged"], intent=["图标", "弓"]),
    _mk_art("fx_icon_crimson_staff", "猩红法杖", "icon", "void_crimson", kind="art.icon", stencil="icon_staff",
            skill_tags=["combat", "status", "ui"], use_cases=["法系武器图标", "诅咒状态", "装备栏"], tags=["icon", "staff", "magic"], intent=["图标", "法杖"]),
    _mk_art("fx_icon_volt_boots", "伏特战靴", "icon", "volt_cyan", kind="art.icon", stencil="icon_boots",
            skill_tags=["movement", "combat", "ui"], use_cases=["移速装备图标", "冲刺提示", "装备栏"], tags=["icon", "boots", "speed"], intent=["图标", "靴子"]),
    _mk_art("fx_icon_vital_heart", "生命之心", "icon", "pal_hit_danger_red", kind="art.icon", stencil="icon_heart",
            skill_tags=["status", "ui", "feedback"], use_cases=["生命值图标", "低血量提示", "受击反馈"], tags=["icon", "heart", "health"], intent=["图标", "生命"]),
    # 道具 ×8（含 2 个 4 帧循环动画）
    _mk_art("fx_prop_torch_loop", "营火火把", "prop", "fire_ember", kind="art.prop", stencil="prop_torch_base", animated=True,
            fx_frames=["prop_flame_a", "prop_flame_b", "prop_flame_c", "prop_flame_d"], x=4, y=6, fx_x=4, fx_y=4,
            skill_tags=["environment", "weather", "tutorial"], use_cases=["营地光源", "场景氛围", "地牢探索"], phase=["loop"], tags=["prop", "torch", "animated"], intent=["道具", "火把"]),
    _mk_art("fx_prop_crystal_loop", "奥术水晶", "prop", "arcane_violet", kind="art.prop", stencil="prop_crystal_base", animated=True,
            fx_frames=["prop_crystal_glow_a", "prop_crystal_glow_b", "prop_crystal_glow_c", "prop_crystal_glow_d"], x=4, y=7, fx_x=4, fx_y=6,
            skill_tags=["environment", "transition", "status"], use_cases=["水晶矿点", "传送锚点提示", "场景氛围"], phase=["loop"], tags=["prop", "crystal", "animated"], intent=["道具", "水晶"]),
    _mk_art("fx_prop_barrel_ash", "灰铁炸药桶", "prop", "steel_ash", kind="art.prop", stencil="prop_barrel", x=4, y=5,
            skill_tags=["environment", "combat", "boss"], use_cases=["场景掩体", "爆炸物提示", "Boss 场地"], tags=["prop", "barrel", "explosive"], intent=["道具", "木桶"]),
    _mk_art("fx_prop_chest_gold", "鎏金宝箱", "prop", "holy_gold", kind="art.prop", stencil="prop_chest", x=4, y=5,
            skill_tags=["tutorial", "ui", "environment"], use_cases=["宝箱奖励", "新手引导", "探索"], tags=["prop", "chest", "loot"], intent=["道具", "宝箱"]),
    _mk_art("fx_prop_sign_moss", "苔藓路牌", "prop", "gale_jade", kind="art.prop", stencil="prop_sign", x=4, y=5,
            skill_tags=["tutorial", "environment", "ui"], use_cases=["路牌提示", "新手引导", "关卡说明"], tags=["prop", "sign", "guide"], intent=["道具", "路牌"]),
    _mk_art("fx_prop_rock_ash", "灰岩巨石", "prop", "steel_ash", kind="art.prop", stencil="prop_rock", x=4, y=5,
            skill_tags=["environment", "boss", "movement"], use_cases=["场景障碍", "Boss 场地", "地图装饰"], tags=["prop", "rock", "obstacle"], intent=["道具", "岩石"]),
    _mk_art("fx_prop_coin_cache", "金币堆", "prop", "holy_gold", kind="art.prop", stencil="prop_coin_pile", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["金币堆", "奖励结算", "拾取提示"], tags=["prop", "coin", "reward"], intent=["道具", "金币"]),
    _mk_art("fx_prop_spike_trap", "猩红尖刺陷阱", "prop", "pal_hit_danger_red", kind="art.prop", stencil="prop_spikes", x=4, y=5,
            skill_tags=["combat", "boss", "environment"], use_cases=["陷阱提示", "Boss 场地危险", "场景机关"], tags=["prop", "spikes", "trap"], intent=["道具", "陷阱"]),
    # 地砖 ×4（16 帧自动地砖）
    _mk_art("fx_tile_cobble_dungeon", "地牢卵石地砖", "tileset", "steel_ash", kind="art.tileset", pattern="cobble", seed=11, scale=2,
            skill_tags=["environment", "movement", "boss"], use_cases=["地牢地面", "Boss 场地", "可行走区域"], phase=["loop"], tags=["tileset", "cobble", "dungeon"], intent=["地砖", "地牢"]),
    _mk_art("fx_tile_moss_grove", "苔藓林地地砖", "tileset", "gale_jade", kind="art.tileset", pattern="moss", seed=23, scale=2,
            skill_tags=["environment", "weather", "tutorial"], use_cases=["林地地面", "天气氛围", "新手村场景"], phase=["loop"], tags=["tileset", "moss", "forest"], intent=["地砖", "林地"]),
    _mk_art("fx_tile_water_shore", "霜蓝水岸地砖", "tileset", "frost_azure", kind="art.tileset", pattern="water", seed=37, scale=2,
            skill_tags=["environment", "weather", "movement"], use_cases=["水岸地形", "雨天场景", "移动限制"], phase=["loop"], tags=["tileset", "water", "shore"], intent=["地砖", "水岸"]),
    _mk_art("fx_tile_planks_ember", "余烬木桥地砖", "tileset", "fire_ember", kind="art.tileset", pattern="planks", seed=41, scale=2,
            skill_tags=["environment", "transition", "tutorial"], use_cases=["木桥地面", "过渡房间", "引导路径"], phase=["loop"], tags=["tileset", "planks", "bridge"], intent=["地砖", "木桥"]),
    # UI ×6
    _mk_art("fx_ui_panel_dark", "灰铁面板", "ui_panel", "steel_ash", kind="art.ui_panel", pattern_name="dots", orn_name="ui_corner",
            skill_tags=["ui", "tutorial", "status"], use_cases=["菜单面板", "技能冷却面板", "教程说明"], tags=["ui", "panel", "dark"], intent=["UI", "面板"]),
    _mk_art("fx_ui_panel_dialog_gold", "鎏金对话框", "ui_panel", "holy_gold", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="orn_diamond",
            skill_tags=["ui", "tutorial", "transition"], use_cases=["对话弹窗", "任务说明", "转场提示"], tags=["ui", "panel", "dialog"], intent=["UI", "对话框"]),
    _mk_art("fx_ui_button_ember", "余烬按钮", "ui_button", "fire_ember", kind="art.ui_button",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["菜单确认按钮", "技能槽反馈", "新手引导"], tags=["ui", "button", "ember"], intent=["UI", "按钮"]),
    _mk_art("fx_ui_bar_frost", "霜蓝状态条", "ui_bar_fill", "frost_azure", kind="art.ui_bar", 
            skill_tags=["ui", "status", "feedback"], use_cases=["技能冷却条", "法力条", "状态提示"], tags=["ui", "bar", "fill"], intent=["UI", "状态条"]),
    _mk_art("fx_ui_bar_frame_ash", "灰铁血条框", "ui_bar_frame", "steel_ash", kind="art.ui_bar",
            skill_tags=["ui", "status", "boss"], use_cases=["Boss 血条框", "状态条框", "冷却框"], tags=["ui", "bar", "frame"], intent=["UI", "血条框"]),
    _mk_art("fx_ui_cursor_marker", "指针光标", "ui_cursor", "pal_ui_neutral", kind="art.ui_cursor", stencil="ui_cursor",
            skill_tags=["ui", "feedback", "movement"], use_cases=["菜单指针", "点击反馈", "拖拽操作"], tags=["ui", "cursor", "pointer"], intent=["UI", "光标"]),
    # === B2 位移主题美术 ×12（1 hero + 11 标准）===
    _mk_art("fx_hero_wind_gate", "风痕跃迁门", "hero_gate", "gale_jade", kind="art.prop", stencil="prop_door", frames=6, hero=True,
            skill_tags=["movement", "tutorial", "feedback", "transition"], use_cases=["位移起点/终点门", "冲刺训练入口", "风痕跃迁提示"], phase=["loop"], tags=["prop", "gate", "wind", "hero"], intent=["道具", "跃迁门"]),
    _mk_art("fx_icon_dash_boots", "疾影战靴", "icon", "gale_jade", kind="art.icon", stencil="icon_boots",
            skill_tags=["movement", "combat", "ui"], use_cases=["冲刺技能图标", "移速装备", "技能槽"], tags=["icon", "boots", "dash"], intent=["图标", "战靴"]),
    _mk_art("fx_icon_dodge_feather", "闪避羽饰", "icon", "volt_cyan", kind="art.icon", stencil="icon_feather",
            skill_tags=["movement", "feedback", "tutorial"], use_cases=["闪避技能图标", "闪避教学", "轻装提示"], tags=["icon", "feather", "dodge"], intent=["图标", "羽饰"]),
    _mk_art("fx_icon_grapple_claw", "钩索箭爪", "icon", "steel_ash", kind="art.icon", stencil="icon_arrow",
            skill_tags=["movement", "combat", "feedback"], use_cases=["钩索技能图标", "位移装备", "锁定提示"], tags=["icon", "grapple", "hook"], intent=["图标", "钩索"]),
    _mk_art("fx_icon_compass_waypoint", "疾行罗盘", "icon", "arcane_violet", kind="art.icon", stencil="icon_compass",
            skill_tags=["movement", "tutorial", "ui"], use_cases=["路径点图标", "探索指引", "新手导航"], tags=["icon", "compass", "waypoint"], intent=["图标", "罗盘"]),
    _mk_art("fx_icon_map_route", "路线图", "icon", "gale_jade", kind="art.icon", stencil="icon_map",
            skill_tags=["movement", "tutorial", "environment"], use_cases=["路线规划图标", "区域地图", "引导面板"], tags=["icon", "map", "route"], intent=["图标", "地图"]),
    _mk_art("fx_prop_gale_flag", "疾风旗", "prop", "gale_jade", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["movement", "feedback", "tutorial"], use_cases=["赛道风向提示", "冲刺计时点", "引导旗"], tags=["prop", "flag", "wind"], intent=["道具", "旗帜"]),
    _mk_art("fx_prop_hook_anchor", "钩索锚点", "prop", "volt_cyan", kind="art.prop", stencil="prop_rock", x=4, y=5,
            ornament={"ref": "orn_rune_a", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["movement", "combat", "environment"], use_cases=["钩索落点标记", "攀爬锚点", "场景互动"], tags=["prop", "anchor", "grapple"], intent=["道具", "锚点"]),
    _mk_art("fx_prop_ledge_platform", "落脚踏台", "prop", "steel_ash", kind="art.prop", stencil="prop_shelf", x=4, y=5,
            ornament={"ref": "ui_arrow", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["movement", "environment", "tutorial"], use_cases=["跳跃平台", "落脚点提示", "平台教学"], tags=["prop", "ledge", "platform"], intent=["道具", "平台"]),
    _mk_art("fx_ui_bar_dash_stamina", "冲刺体力条", "ui_bar_fill", "gale_jade", kind="art.ui_bar",
            skill_tags=["movement", "feedback", "ui"], use_cases=["冲刺体力条", "闪避冷却条", "位移能量提示"], tags=["ui", "bar", "stamina"], intent=["UI", "体力条"]),
    _mk_art("fx_ui_panel_waypoint", "路线指引面板", "ui_panel", "arcane_violet", kind="art.ui_panel", pattern_name="dots", pattern_role="edge", orn_name="ui_corner",
            skill_tags=["movement", "tutorial", "ui"], use_cases=["路线任务面板", "位移教学弹窗", "地图提示"], tags=["ui", "panel", "waypoint"], intent=["UI", "路线面板"]),
    _mk_art("fx_ui_button_dash", "疾行按钮", "ui_button", "gale_jade", kind="art.ui_button",
            skill_tags=["movement", "ui", "feedback"], use_cases=["冲刺技能按钮", "闪避触控键", "位移确认键"], tags=["ui", "button", "dash"], intent=["UI", "按钮"]),
    # === B3 转场主题美术 ×12（1 hero + 11 标准）===
    _mk_art("fx_hero_rift_arch", "裂隙拱门", "hero_gate", "arcane_violet", kind="art.prop", stencil="prop_door", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 3), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 3, 14)],
                [("orn_rune_b", 8, 2), ("orn_spark", 14, 3)],
            ],
            art_tags=["prop", "hero", "rift_arch", "transition", "art"], hero_intent=["道具", "裂隙拱门", "转场"],
            skill_tags=["transition", "tutorial", "boss", "environment"], use_cases=["关卡入口拱门", "裂隙转场门", "Boss 房间入口"], phase=["loop"], tags=["prop", "arch", "rift", "hero"], intent=["道具", "裂隙拱门", "转场"]),
    _mk_art("fx_icon_portal_ring", "传送门环", "icon", "arcane_violet", kind="art.icon", stencil="icon_ring",
            skill_tags=["transition", "movement", "ui"], use_cases=["传送技能图标", "传送点标记", "场景切换按钮"], tags=["icon", "portal", "ring"], intent=["图标", "传送门"]),
    _mk_art("fx_icon_rift_shard", "裂隙碎片", "icon", "neon_magenta", kind="art.icon", stencil="icon_gem",
            skill_tags=["transition", "boss", "ui"], use_cases=["裂隙道具图标", "Boss 转场提示", "稀有掉落"], tags=["icon", "rift", "shard"], intent=["图标", "裂隙"]),
    _mk_art("fx_icon_stage_scroll", "关卡卷轴", "icon", "holy_gold", kind="art.icon", stencil="icon_scroll",
            skill_tags=["transition", "tutorial", "ui"], use_cases=["关卡选择图标", "章节入口", "转场提示"], tags=["icon", "scroll", "stage"], intent=["图标", "卷轴"]),
    _mk_art("fx_icon_warp_hourglass", "转场沙漏", "icon", "frost_azure", kind="art.icon", stencil="icon_hourglass",
            skill_tags=["transition", "ui", "feedback"], use_cases=["转场冷却图标", "传送读条提示", "过场计时"], tags=["icon", "hourglass", "warp"], intent=["图标", "沙漏"]),
    _mk_art("fx_icon_exit_key", "离场钥匙", "icon", "void_crimson", kind="art.icon", stencil="icon_key",
            skill_tags=["transition", "tutorial", "environment"], use_cases=["关卡出口钥匙", "区域解锁", "转场道具"], tags=["icon", "key", "exit"], intent=["图标", "钥匙"]),
    _mk_art("fx_prop_rift_anchor", "裂隙锚点", "prop", "void_crimson", kind="art.prop", stencil="prop_rock", x=4, y=5,
            ornament={"ref": "orn_rune_b", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["transition", "environment", "boss"], use_cases=["裂隙落点标记", "传送锚点", "Boss 房间入口"], tags=["prop", "anchor", "rift"], intent=["道具", "锚点"]),
    _mk_art("fx_prop_gate_arch", "转场门框", "prop", "arcane_violet", kind="art.prop", stencil="prop_door", x=4, y=5,
            ornament={"ref": "orn_rune_a", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["transition", "environment", "tutorial"], use_cases=["场景门框", "关卡入口", "转场教学"], tags=["prop", "gate", "arch"], intent=["道具", "门框"]),
    _mk_art("fx_prop_stage_sign", "关卡路标", "prop", "frost_azure", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["transition", "tutorial", "environment"], use_cases=["关卡方向提示", "章节路标", "转场引导"], tags=["prop", "sign", "stage"], intent=["道具", "路标"]),
    _mk_art("fx_ui_bar_transition_progress", "转场进度条", "ui_bar_fill", "arcane_violet", kind="art.ui_bar",
            skill_tags=["transition", "ui", "feedback"], use_cases=["关卡加载进度条", "传送读条", "章节切换进度"], tags=["ui", "bar", "progress"], intent=["UI", "进度条"]),
    _mk_art("fx_ui_panel_chapter_select", "章节选择面板", "ui_panel", "void_crimson", kind="art.ui_panel", pattern_name="dots", pattern_role="edge", orn_name="ui_corner",
            skill_tags=["transition", "tutorial", "ui"], use_cases=["章节选择面板", "关卡切换弹窗", "场景菜单"], tags=["ui", "panel", "chapter"], intent=["UI", "章节面板"]),
    _mk_art("fx_ui_button_next_stage", "下一关按钮", "ui_button", "frost_azure", kind="art.ui_button",
            skill_tags=["transition", "ui", "feedback"], use_cases=["下一关按钮", "章节切换确认", "转场继续键"], tags=["ui", "button", "next"], intent=["UI", "按钮"]),
    # === B4 天气主题美术 ×12（1 hero + 11 标准，含 1 套 4 帧循环道具）===
    _mk_art("fx_hero_storm_shrine", "雷云祭坛", "hero_gate", "volt_cyan", kind="art.prop", stencil="prop_door", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 3), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 3)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "storm_shrine", "weather", "art"], hero_intent=["道具", "雷云祭坛", "天气"],
            skill_tags=["weather", "boss", "tutorial", "environment"], use_cases=["雷暴祭坛入口", "天气机制教学", "Boss 场地地标"], phase=["loop"], tags=["prop", "shrine", "storm", "hero"], intent=["道具", "雷云祭坛", "天气"]),
    _mk_art("fx_icon_rain_ward", "避雨结界", "icon", "frost_azure", kind="art.icon", stencil="icon_shield",
            skill_tags=["weather", "status", "ui"], use_cases=["避雨增益图标", "天气防护提示", "状态栏"], tags=["icon", "rain", "ward"], intent=["图标", "避雨结界"]),
    _mk_art("fx_icon_snow_amulet", "冰晶护符", "icon", "frost_azure", kind="art.icon", stencil="icon_gem",
            skill_tags=["weather", "status", "ui"], use_cases=["抗寒护符图标", "暴雪装备提示", "背包"], tags=["icon", "snow", "charm"], intent=["图标", "护符"]),
    _mk_art("fx_icon_fog_scroll", "雾隐卷轴", "icon", "steel_ash", kind="art.icon", stencil="icon_scroll",
            skill_tags=["weather", "tutorial", "ui"], use_cases=["雾天提示图标", "天气教学", "任务卷轴"], tags=["icon", "fog", "scroll"], intent=["图标", "卷轴"]),
    _mk_art("fx_icon_sand_ring", "沙暴指环", "icon", "holy_gold", kind="art.icon", stencil="icon_ring",
            skill_tags=["weather", "status", "ui"], use_cases=["抗沙装备图标", "沙漠状态提示", "饰品栏"], tags=["icon", "sand", "ring"], intent=["图标", "指环"]),
    _mk_art("fx_prop_rain_barrel", "蓄雨木桶", "prop", "steel_ash", kind="art.prop", stencil="prop_barrel", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["weather", "environment", "tutorial"], use_cases=["雨天蓄水机关", "场景道具", "天气互动"], tags=["prop", "rain", "barrel"], intent=["道具", "木桶"]),
    _mk_art("fx_prop_sand_totem", "沙暴图腾", "prop", "holy_gold", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_rune_b", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["weather", "environment", "boss"], use_cases=["沙暴机关图腾", "沙漠路标", "Boss 场地装饰"], tags=["prop", "sand", "totem"], intent=["道具", "图腾"]),
    _mk_art("fx_prop_storm_vane", "雷暴风标", "prop", "volt_cyan", kind="art.prop", stencil="prop_sign", animated=True,
            fx_frames=["orn_rune_a", "ui_bolt", "orn_rune_b", "orn_rune_a"], fx_x=14, fx_y=3, x=4, y=5,
            skill_tags=["weather", "environment", "feedback"], use_cases=["天气预警机关", "雷暴风向标", "场景循环装饰"], phase=["loop"], tags=["prop", "storm", "vane", "loop"], intent=["道具", "风标", "循环动画"]),
    _mk_art("fx_tile_rain_puddle", "雨洼石砖", "tileset", "frost_azure", kind="art.tileset", pattern="cobble", seed=53, scale=2,
            skill_tags=["weather", "environment", "movement"], use_cases=["雨天湿滑地砖", "城市雨夜地面", "水洼关卡"], tags=["tileset", "rain", "puddle"], intent=["地砖", "雨天", "自动地砖"]),
    _mk_art("fx_tile_sand_dune", "风蚀沙地", "tileset", "holy_gold", kind="art.tileset", pattern="noise", seed=61, scale=2,
            skill_tags=["weather", "environment", "movement"], use_cases=["沙漠风蚀地砖", "沙暴关卡地面", "荒原地形"], tags=["tileset", "sand", "dune"], intent=["地砖", "沙地", "自动地砖"]),
    _mk_art("fx_ui_panel_weather_forecast", "天气预告面板", "ui_panel", "frost_azure", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="orn_rune_a",
            skill_tags=["weather", "ui", "tutorial"], use_cases=["天气预告面板", "关卡天气提示", "天气教学弹窗"], tags=["ui", "panel", "weather"], intent=["UI", "天气面板"]),
    _mk_art("fx_ui_bar_storm_meter", "雷暴充能条", "ui_bar_fill", "volt_cyan", kind="art.ui_bar",
            skill_tags=["weather", "ui", "boss", "feedback"], use_cases=["雷暴技能充能条", "天气能量提示", "Boss 天气读条"], tags=["ui", "bar", "storm"], intent=["UI", "充能条"]),
    # === B5 地形与元素地砖主题美术 ×12（1 hero + 4 地砖 + 4 图标 + 2 道具 + 1 UI）===
    _mk_art("fx_hero_mechanism_gate", "机关闸门", "hero_gate", "steel_ash", kind="art.prop", stencil="prop_door", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 3), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 3)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "mechanism_gate", "environment", "art"], hero_intent=["道具", "机关闸门", "地形机关"],
            skill_tags=["environment", "tutorial", "feedback", "boss"], use_cases=["机关地牢闸门", "地形机关教学", "Boss 房间门扉"], phase=["loop"], tags=["prop", "gate", "mechanism", "hero"], intent=["道具", "机关闸门", "地形机关"]),
    _mk_art("fx_tile_lava_crust", "熔岩地壳地砖", "tileset", "fire_ember", kind="art.tileset", pattern="lava", seed=71, scale=2,
            skill_tags=["environment", "combat", "status"], use_cases=["熔岩地形地面", "火山关卡地砖", "灼烧区域"], tags=["tileset", "terrain", "lava", "autotile"], intent=["地砖", "熔岩", "自动地砖"]),
    _mk_art("fx_tile_ice_sheet", "冰面地砖", "tileset", "frost_azure", kind="art.tileset", pattern="water", seed=79, scale=2,
            skill_tags=["environment", "status", "movement"], use_cases=["冰面地形地面", "湿滑关卡地砖", "冰原区域"], tags=["tileset", "terrain", "ice", "autotile"], intent=["地砖", "冰面", "自动地砖"]),
    _mk_art("fx_tile_sand_ripple", "流沙波纹地砖", "tileset", "holy_gold", kind="art.tileset", pattern="noise", seed=83, scale=2,
            skill_tags=["environment", "movement", "weather"], use_cases=["流沙地形地面", "沙漠关卡地砖", "陷沙区域"], tags=["tileset", "terrain", "sand", "autotile"], intent=["地砖", "流沙", "自动地砖"]),
    _mk_art("fx_tile_gear_plate", "机关齿轮地砖", "tileset", "steel_ash", kind="art.tileset", pattern="bricks", seed=89, scale=2,
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关地形地面", "机械地牢地砖", "机关触发区域"], tags=["tileset", "terrain", "mechanism", "autotile"], intent=["地砖", "机关", "自动地砖"]),
    _mk_art("fx_icon_lava_heart", "熔火之心", "icon", "fire_ember", kind="art.icon", stencil="icon_heart",
            skill_tags=["environment", "status", "ui"], use_cases=["熔岩地形图标", "灼烧状态提示", "火山关卡标记"], tags=["icon", "terrain", "lava"], intent=["图标", "熔火之心"]),
    _mk_art("fx_icon_ice_prism", "冰棱晶", "icon", "frost_azure", kind="art.icon", stencil="icon_gem",
            skill_tags=["environment", "status", "ui"], use_cases=["冰面地形图标", "寒冷状态提示", "冰原关卡标记"], tags=["icon", "terrain", "ice"], intent=["图标", "冰棱晶"]),
    _mk_art("fx_icon_quicksand_clock", "流沙时钟", "icon", "holy_gold", kind="art.icon", stencil="icon_hourglass",
            skill_tags=["environment", "movement", "ui"], use_cases=["流沙地形图标", "下陷计时提示", "沙漠关卡标记"], tags=["icon", "terrain", "sand"], intent=["图标", "流沙时钟"]),
    _mk_art("fx_icon_gear_key", "机关齿轮钥", "icon", "steel_ash", kind="art.icon", stencil="icon_key",
            skill_tags=["environment", "tutorial", "ui"], use_cases=["机关地形图标", "机关解锁提示", "地牢机关标记"], tags=["icon", "terrain", "mechanism"], intent=["图标", "机关钥匙"]),
    _mk_art("fx_prop_lava_geyser", "熔岩喷口", "prop", "fire_ember", kind="art.prop", stencil="prop_spikes", animated=True,
            fx_frames=["prop_flame_a", "prop_flame_b", "prop_flame_c", "prop_flame_d"], fx_x=4, fx_y=3, x=4, y=6,
            skill_tags=["environment", "combat", "feedback"], use_cases=["熔岩地形喷口", "火山机关", "场景循环喷焰"], phase=["loop"], tags=["prop", "terrain", "lava", "loop"], intent=["道具", "熔岩喷口", "循环动画"]),
    _mk_art("fx_prop_mech_switch", "机关拉杆", "prop", "steel_ash", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关地形拉杆", "地形变化开关", "机关教学"], tags=["prop", "terrain", "mechanism"], intent=["道具", "机关拉杆"]),
    _mk_art("fx_ui_panel_terrain_hazard", "地形警报面板", "ui_panel", "fire_ember", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["environment", "ui", "tutorial", "boss"], use_cases=["危险地形提示面板", "地形机关说明", "Boss 场地警报"], tags=["ui", "panel", "terrain", "hazard"], intent=["UI", "地形警报面板"]),
    # === B6 Boss 一阶段主题美术 ×12（1 hero + 4 图标 + 4 道具 + 3 UI）===
    _mk_art("fx_hero_boss_phase_gate", "Boss 阶段闸门", "hero_gate", "void_crimson", kind="art.prop", stencil="prop_door", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 3), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 3)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "boss_phase_gate", "boss", "art"], hero_intent=["道具", "Boss 阶段闸门", "Boss 战"],
            skill_tags=["boss", "transition", "tutorial", "feedback"], use_cases=["Boss 阶段门扉", "Boss 房间入口", "阶段切换教学"], phase=["loop"], tags=["prop", "gate", "boss", "hero"], intent=["道具", "Boss 阶段闸门", "Boss 战"]),
    _mk_art("fx_icon_boss_crest", "Boss 纹章", "icon", "void_crimson", kind="art.icon", stencil="icon_shield",
            skill_tags=["boss", "ui", "combat"], use_cases=["Boss 标识图标", "Boss 血条徽记", "阶段一提示"], tags=["icon", "boss", "crest"], intent=["图标", "Boss 纹章"]),
    _mk_art("fx_icon_warning_eye", "预警之眼", "icon", "void_crimson", kind="art.icon", stencil="icon_compass",
            skill_tags=["boss", "feedback", "tutorial"], use_cases=["Boss 预警图标", "技能预告提示", "走位教学"], tags=["icon", "boss", "warning"], intent=["图标", "预警之眼"]),
    _mk_art("fx_icon_summon_rune", "召唤符文", "icon", "arcane_violet", kind="art.icon", stencil="icon_scroll",
            skill_tags=["boss", "status", "ui"], use_cases=["Boss 召唤技能图标", "小怪波次提示", "召唤读条"], tags=["icon", "boss", "summon"], intent=["图标", "召唤符文"]),
    _mk_art("fx_icon_beam_core", "光束核心", "icon", "neon_magenta", kind="art.icon", stencil="icon_gem",
            skill_tags=["boss", "combat", "ui"], use_cases=["Boss 光束技能图标", "蓄能提示", "远程技能"], tags=["icon", "boss", "beam"], intent=["图标", "光束核心"]),
    _mk_art("fx_prop_boss_sigil", "Boss 预警符印", "prop", "void_crimson", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_rune_b", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["boss", "environment", "feedback"], use_cases=["Boss 预警符印道具", "阶段一场景标记", "技能范围提示"], tags=["prop", "boss", "sigil"], intent=["道具", "预警符印"]),
    _mk_art("fx_prop_summon_obelisk", "召唤方尖碑", "prop", "arcane_violet", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["boss", "status", "environment"], use_cases=["Boss 召唤方尖碑", "召唤阵眼", "阶段一场景机关"], tags=["prop", "boss", "summon", "obelisk"], intent=["道具", "召唤方尖碑"]),
    _mk_art("fx_prop_slam_pillar", "震地石柱", "prop", "steel_ash", kind="art.prop", stencil="prop_shelf", x=4, y=5,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["boss", "combat", "environment"], use_cases=["Boss 震地石柱", "震地落点标记", "阶段一机关"], tags=["prop", "boss", "slam", "pillar"], intent=["道具", "震地石柱"]),
    _mk_art("fx_prop_beam_emitter", "光束发射器", "prop", "neon_magenta", kind="art.prop", stencil="prop_rock", x=4, y=5,
            ornament={"ref": "orn_rune_a", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["boss", "combat", "environment"], use_cases=["Boss 光束发射器", "光束轨迹起点", "阶段一机关"], tags=["prop", "boss", "beam", "emitter"], intent=["道具", "光束发射器"]),
    _mk_art("fx_ui_panel_boss_warning", "Boss 预警说明面板", "ui_panel", "void_crimson", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["boss", "ui", "tutorial", "feedback"], use_cases=["Boss 技能预警说明", "阶段一教学面板", "机制提示弹窗"], tags=["ui", "panel", "boss", "warning"], intent=["UI", "预警面板"]),
    _mk_art("fx_ui_bar_boss_cast", "Boss 施法条", "ui_bar_fill", "void_crimson", kind="art.ui_bar",
            skill_tags=["boss", "ui", "feedback"], use_cases=["Boss 施法读条", "技能预警进度条", "阶段一蓄力提示"], tags=["ui", "bar", "boss", "cast"], intent=["UI", "施法条"]),
    _mk_art("fx_ui_button_phase_shift", "阶段切换按钮", "ui_button", "arcane_violet", kind="art.ui_button",
            skill_tags=["boss", "ui", "transition", "feedback"], use_cases=["阶段切换确认按钮", "Boss 转阶段继续", "过场交互"], tags=["ui", "button", "boss", "phase"], intent=["UI", "阶段切换按钮"]),
    # === B7 Boss 二阶段主题美术 ×12（1 hero + 4 图标 + 4 道具 + 3 UI）===
    _mk_art("fx_hero_boss_shield_core", "Boss 护盾核心", "hero_gate", "arcane_violet", kind="art.prop", stencil="prop_crystal_base", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 4)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "boss_shield_core", "boss", "art"], hero_intent=["道具", "Boss 护盾核心", "Boss 二阶段"],
            skill_tags=["boss", "status", "feedback", "tutorial"], use_cases=["Boss 护盾核心", "二阶段护盾机关", "破盾教学"], phase=["loop"], tags=["prop", "boss", "shield", "hero"], intent=["道具", "Boss 护盾核心", "Boss 二阶段"]),
    _mk_art("fx_icon_enrage_flame", "狂暴之焰", "icon", "void_crimson", kind="art.icon", stencil="icon_heart",
            skill_tags=["boss", "status", "ui"], use_cases=["Boss 狂暴状态图标", "二阶段提示", "怒气图标"], tags=["icon", "boss", "enrage"], intent=["图标", "狂暴之焰"]),
    _mk_art("fx_icon_ultimate_star", "终焉星核", "icon", "neon_magenta", kind="art.icon", stencil="icon_gem",
            skill_tags=["boss", "combat", "ui"], use_cases=["Boss 全屏大招图标", "二阶段预警", "终焉技能标记"], tags=["icon", "boss", "ultimate"], intent=["图标", "终焉星核"]),
    _mk_art("fx_icon_finisher_blade", "终结之刃", "icon", "void_crimson", kind="art.icon", stencil="icon_sword",
            skill_tags=["boss", "combat", "ui"], use_cases=["Boss 终结技图标", "处决提示", "二阶段斩杀"], tags=["icon", "boss", "finisher"], intent=["图标", "终结之刃"]),
    _mk_art("fx_icon_barrier_sigil", "壁垒纹章", "icon", "arcane_violet", kind="art.icon", stencil="icon_shield",
            skill_tags=["boss", "status", "ui"], use_cases=["Boss 护盾图标", "二阶段护盾提示", "破盾机制标记"], tags=["icon", "boss", "shield"], intent=["图标", "壁垒纹章"]),
    _mk_art("fx_prop_enrage_brazier", "狂暴火盆", "prop", "void_crimson", kind="art.prop", stencil="prop_torch_base", animated=True,
            fx_frames=["prop_flame_a", "prop_flame_b", "prop_flame_c", "prop_flame_d"], fx_x=4, fx_y=3, x=4, y=6,
            skill_tags=["boss", "environment", "feedback"], use_cases=["Boss 狂暴火盆", "二阶段场景氛围", "狂暴阶段点火"], phase=["loop"], tags=["prop", "boss", "enrage", "loop"], intent=["道具", "狂暴火盆", "循环动画"]),
    _mk_art("fx_prop_ultimate_crystal", "大招储能晶", "prop", "neon_magenta", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["boss", "environment", "combat"], use_cases=["Boss 大招储能晶", "全屏大招阵眼", "二阶段场景机关"], tags=["prop", "boss", "ultimate"], intent=["道具", "大招储能晶"]),
    _mk_art("fx_prop_finisher_monument", "终结纪念碑", "prop", "void_crimson", kind="art.prop", stencil="prop_shelf", x=4, y=5,
            ornament={"ref": "orn_rune_b", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["boss", "environment", "combat"], use_cases=["Boss 终结纪念碑", "二阶段斩杀场地", "终结技背景"], tags=["prop", "boss", "finisher"], intent=["道具", "终结纪念碑"]),
    _mk_art("fx_prop_shield_pylon", "护盾发生器", "prop", "arcane_violet", kind="art.prop", stencil="prop_spikes", x=4, y=5,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["boss", "environment", "status"], use_cases=["Boss 护盾发生器", "二阶段护盾塔", "破盾目标"], tags=["prop", "boss", "shield"], intent=["道具", "护盾发生器"]),
    _mk_art("fx_ui_panel_boss_enrage", "狂暴阶段面板", "ui_panel", "void_crimson", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["boss", "ui", "status", "feedback"], use_cases=["Boss 狂暴阶段面板", "二阶段状态说明", "狂暴提示弹窗"], tags=["ui", "panel", "boss", "enrage"], intent=["UI", "狂暴阶段面板"]),
    _mk_art("fx_ui_bar_boss_shield", "Boss 护盾条", "ui_bar_fill", "arcane_violet", kind="art.ui_bar",
            skill_tags=["boss", "ui", "status", "feedback"], use_cases=["Boss 二阶段护盾条", "护盾剩余量提示", "破盾进度"], tags=["ui", "bar", "boss", "shield"], intent=["UI", "护盾条"]),
    _mk_art("fx_ui_button_boss_execute", "终结处决按钮", "ui_button", "void_crimson", kind="art.ui_button",
            skill_tags=["boss", "ui", "feedback", "combat"], use_cases=["Boss 终结处决按钮", "二阶段斩杀 QTE", "处决提示"], tags=["ui", "button", "boss", "execute"], intent=["UI", "终结处决按钮"]),
    # === B8 状态主题美术 ×12（1 hero + 6 图标 + 2 道具 + 3 UI）===
    _mk_art("fx_hero_revive_altar", "复苏祭坛", "hero_gate", "holy_gold", kind="art.prop", stencil="prop_crystal_base", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 4)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "revive_altar", "status", "art"], hero_intent=["道具", "复苏祭坛", "状态"],
            skill_tags=["status", "feedback", "tutorial", "ui"], use_cases=["复活祭坛", "复苏仪式", "复活教学"], phase=["loop"], tags=["prop", "status", "revive", "hero"], intent=["道具", "复苏祭坛", "状态"]),
    _mk_art("fx_icon_shield_ward", "护盾纹章", "icon", "arcane_violet", kind="art.icon", stencil="icon_shield",
            skill_tags=["status", "combat", "ui"], use_cases=["护盾状态图标", "增益栏图标", "护盾提示"], tags=["icon", "status", "shield"], intent=["图标", "护盾纹章"]),
    _mk_art("fx_icon_revive_ember", "复苏心火", "icon", "holy_gold", kind="art.icon", stencil="icon_heart",
            skill_tags=["status", "ui", "feedback"], use_cases=["复活状态图标", "救援提示", "增益栏图标"], tags=["icon", "status", "revive"], intent=["图标", "复苏心火"]),
    _mk_art("fx_icon_lifesteal_fang", "汲血之刃", "icon", "void_crimson", kind="art.icon", stencil="icon_sword",
            skill_tags=["status", "combat", "ui"], use_cases=["吸血状态图标", "生命偷取提示", "增益栏图标"], tags=["icon", "status", "lifesteal"], intent=["图标", "汲血之刃"]),
    _mk_art("fx_icon_stun_spiral", "眩晕星标", "icon", "volt_cyan", kind="art.icon", stencil="icon_star",
            glyph={"text": "Z", "x": 10, "y": 2, "role": "core", "scale": 1, "spacing": 1},
            skill_tags=["status", "combat", "ui"], use_cases=["眩晕状态图标", "控制减益提示", "减益栏图标"], tags=["icon", "status", "stun"], intent=["图标", "眩晕星标"]),
    _mk_art("fx_icon_slow_frost", "减速霜靴", "icon", "frost_azure", kind="art.icon", stencil="icon_boots",
            skill_tags=["status", "movement", "ui"], use_cases=["减速状态图标", "冰缓减益提示", "减益栏图标"], tags=["icon", "status", "slow"], intent=["图标", "减速霜靴"]),
    _mk_art("fx_icon_burn_flame", "灼烧火晶", "icon", "fire_ember", kind="art.icon", stencil="icon_gem",
            skill_tags=["status", "combat", "ui"], use_cases=["灼烧状态图标", "点燃减益提示", "减益栏图标"], tags=["icon", "status", "burn"], intent=["图标", "灼烧火晶"]),
    _mk_art("fx_prop_cleanse_totem", "净化图腾", "prop", "frost_azure", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["status", "environment", "feedback"], use_cases=["净化图腾", "驱散点", "状态清除机关"], tags=["prop", "status", "cleanse"], intent=["道具", "净化图腾"]),
    _mk_art("fx_prop_revive_brazier", "复苏火盆", "prop", "holy_gold", kind="art.prop", stencil="prop_torch_base", animated=True,
            fx_frames=["prop_flame_a", "prop_flame_b", "prop_flame_c", "prop_flame_d"], fx_x=4, fx_y=3, x=4, y=6,
            skill_tags=["status", "environment", "feedback"], use_cases=["复苏火盆", "复活点", "状态恢复场景"], phase=["loop"], tags=["prop", "status", "revive", "loop"], intent=["道具", "复苏火盆", "循环动画"]),
    _mk_art("fx_ui_panel_status_legend", "状态图例面板", "ui_panel", "steel_ash", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["status", "ui", "tutorial", "feedback"], use_cases=["状态图例面板", "增益减益说明", "状态教学"], tags=["ui", "panel", "status", "legend"], intent=["UI", "状态图例面板"]),
    _mk_art("fx_ui_bar_debuff_stack", "减益叠层条", "ui_bar_fill", "neon_magenta", kind="art.ui_bar",
            skill_tags=["status", "ui", "feedback", "boss"], use_cases=["减益叠层条", "状态层数提示", "叠层进度显示"], tags=["ui", "bar", "status", "debuff", "stack"], intent=["UI", "减益叠层条"]),
    _mk_art("fx_ui_button_cleanse", "净化驱散按钮", "ui_button", "frost_azure", kind="art.ui_button",
            skill_tags=["status", "ui", "feedback"], use_cases=["净化驱散按钮", "状态清除交互", "解控提示"], tags=["ui", "button", "status", "cleanse"], intent=["UI", "净化驱散按钮"]),
    # === B9 治疗/辅助/召唤/连携主题美术 ×12（1 hero + 4 图标 + 4 道具 + 3 UI）===
    _mk_art("fx_hero_ally_beacon", "友方召唤信标", "hero_gate", "gale_jade", kind="art.prop", stencil="prop_crystal_base", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 4)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["prop", "hero", "ally_beacon", "support", "ally", "art"], hero_intent=["道具", "友方召唤信标", "辅助"],
            skill_tags=["status", "feedback", "tutorial", "ui"], use_cases=["友方召唤信标", "召唤物锚点", "辅助技能教学"], phase=["loop"], tags=["prop", "support", "summon", "ally", "hero"], intent=["道具", "友方召唤信标", "辅助"], ownership="ally"),
    _mk_art("fx_icon_heal_sprout", "治疗露瓶", "icon", "gale_jade", kind="art.icon", stencil="icon_potion",
            skill_tags=["status", "feedback", "ui"], use_cases=["治疗图标", "友方恢复提示", "辅助技能栏"], tags=["icon", "support", "heal", "ally"], intent=["图标", "治疗露瓶", "友方"], ownership="ally"),
    _mk_art("fx_icon_support_bell", "辅助铃环", "icon", "holy_gold", kind="art.icon", stencil="icon_ring",
            skill_tags=["status", "combat", "ui"], use_cases=["增益光环图标", "辅助技能提示", "团队增益标识"], tags=["icon", "support", "buff", "ally"], intent=["图标", "辅助铃环", "友方"], ownership="ally"),
    _mk_art("fx_icon_summon_sigil", "召唤契约", "icon", "frost_azure", kind="art.icon", stencil="icon_scroll",
            skill_tags=["status", "transition", "ui"], use_cases=["召唤物图标", "友方召唤提示", "召唤持续时间标识"], tags=["icon", "support", "summon", "ally"], intent=["图标", "召唤契约", "友方"], ownership="ally"),
    _mk_art("fx_icon_combo_chain", "连携箭标", "icon", "volt_cyan", kind="art.icon", stencil="icon_arrow",
            skill_tags=["combat", "feedback", "ui"], use_cases=["连携技能图标", "合击连接提示", "连携按钮标记"], tags=["icon", "support", "combo", "ally"], intent=["图标", "连携箭标", "友方"], ownership="neutral"),
    _mk_art("fx_prop_heal_fountain", "治疗泉眼", "prop", "gale_jade", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["status", "environment", "feedback"], use_cases=["治疗泉眼", "友方恢复点", "辅助场景机关"], tags=["prop", "support", "heal", "ally"], intent=["道具", "治疗泉眼", "友方"], ownership="ally"),
    _mk_art("fx_prop_support_banner", "辅助战旗", "prop", "holy_gold", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_diamond", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["status", "environment", "feedback"], use_cases=["辅助战旗", "增益范围标识", "友方据点"], tags=["prop", "support", "buff", "ally"], intent=["道具", "辅助战旗", "友方"], ownership="ally"),
    _mk_art("fx_prop_summon_altar", "召唤石台", "prop", "frost_azure", kind="art.prop", stencil="prop_rock", x=4, y=5,
            ornament={"ref": "orn_rune_a", "x": 14, "y": 3, "w": 8, "h": 8},
            skill_tags=["status", "environment", "transition"], use_cases=["召唤石台", "友方召唤点", "召唤物归属地标"], tags=["prop", "support", "summon", "ally"], intent=["道具", "召唤石台", "友方"], ownership="ally"),
    _mk_art("fx_prop_combo_totem", "连携图腾", "prop", "volt_cyan", kind="art.prop", stencil="prop_spikes", x=4, y=5,
            ornament={"ref": "orn_rune_b", "x": 8, "y": 2, "w": 8, "h": 8},
            skill_tags=["combat", "environment", "feedback"], use_cases=["连携图腾", "合击站位标记", "连携范围提示"], tags=["prop", "support", "combo", "ally"], intent=["道具", "连携图腾", "友方"], ownership="neutral"),
    _mk_art("fx_ui_panel_party_support", "队伍支援面板", "ui_panel", "gale_jade", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["status", "ui", "tutorial", "feedback"], use_cases=["队伍支援面板", "治疗与增益说明", "辅助教学弹窗"], tags=["ui", "panel", "support", "ally"], intent=["UI", "队伍支援面板", "友方"], ownership="ally"),
    _mk_art("fx_ui_bar_summon_duration", "召唤持续时间条", "ui_bar_fill", "frost_azure", kind="art.ui_bar",
            skill_tags=["status", "ui", "feedback", "transition"], use_cases=["召唤持续时间条", "召唤物存续提示", "召唤到期预警"], tags=["ui", "bar", "support", "summon", "ally"], intent=["UI", "召唤持续时间条", "友方"], ownership="ally"),
    _mk_art("fx_ui_button_combo_skill", "连携技能按钮", "ui_button", "volt_cyan", kind="art.ui_button",
            skill_tags=["combat", "ui", "feedback"], use_cases=["连携技能按钮", "合击触发交互", "连携提示按钮"], tags=["ui", "button", "support", "combo", "ally"], intent=["UI", "连携技能按钮", "友方"], ownership="neutral"),
    # === B10 技能树/装备/背包/物品栏 UI 主题美术 ×12（1 hero + 3 面板 + 1 四态按钮 + 4 拼装件 + 1 条 + 2 图标）===
    _mk_art("fx_hero_skill_tree_core", "技能树核心", "hero_gate", "arcane_violet", kind="art.prop", stencil="icon_star", frames=6, hero=True,
            wind_poses=[
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
                [("orn_rune_b", 8, 2), ("ui_bolt", 14, 8)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 13)],
                [("orn_rune_b", 8, 3), ("ui_bolt", 2, 10)],
                [("orn_rune_a", 8, 2), ("orn_spark", 14, 4)],
                [("orn_rune_a", 8, 2), ("orn_spark", 2, 8)],
            ],
            art_tags=["ui", "hero", "skill_tree_core", "icon", "art"], hero_intent=["UI", "技能树核心", "图标"],
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能树核心节点", "技能树图标", "核心大节点"], phase=["loop"], tags=["ui", "skill_tree", "core", "icon", "hero"], intent=["UI", "技能树核心", "图标"], ownership="neutral"),
    _mk_art("fx_ui_panel_skill_tree", "技能树面板", "ui_panel", "arcane_violet", kind="art.ui_panel", pattern_name="checker", pattern_role="edge", orn_name="ui_corner",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能树面板", "技能树九宫格背景", "天赋界面"], tags=["ui", "panel", "skill_tree", "nine_slice"], intent=["UI", "面板", "技能树", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_panel_equipment", "装备面板", "ui_panel", "steel_ash", kind="art.ui_panel", pattern_name="bricks", pattern_role="edge", orn_name="orn_rivet",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["装备面板", "装备界面九宫格背景", "角色装备页"], tags=["ui", "panel", "equipment", "nine_slice"], intent=["UI", "面板", "装备", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_panel_inventory", "背包面板", "ui_panel", "gale_jade", kind="art.ui_panel", pattern_name="dots", pattern_role="edge", orn_name="orn_diamond",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["背包面板", "物品栏九宫格背景", "背包界面"], tags=["ui", "panel", "inventory", "nine_slice"], intent=["UI", "面板", "背包", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_button_tree_states", "技能树按钮·四态条", "ui_button_states", "arcane_violet", kind="art.ui_button",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["技能树按钮四态", "normal/hover/pressed/disabled 状态条", "可拉伸按钮"], tags=["ui", "button", "four_state", "states", "nine_slice"], intent=["UI", "按钮四态", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_slot_skill_node", "技能树节点槽", "ui_slot", "arcane_violet", kind="art.ui_panel", variant="skill_node",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能树节点槽", "技能节点拼接", "节点选中框"], tags=["ui", "slot", "skill_node", "composable", "nine_slice"], intent=["UI", "技能树节点", "可拼装"], ownership="neutral"),
    _mk_art("fx_ui_slot_equipment", "装备槽", "ui_slot", "steel_ash", kind="art.ui_panel", variant="equipment",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["装备槽", "装备栏拼接", "装备位"], tags=["ui", "slot", "equipment", "composable", "nine_slice"], intent=["UI", "装备槽", "可拼装"], ownership="neutral"),
    _mk_art("fx_ui_slot_inventory", "背包格", "ui_slot", "gale_jade", kind="art.ui_panel", variant="inventory",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["背包格", "物品栏格子拼接", "物品格"], tags=["ui", "slot", "inventory", "grid", "composable", "nine_slice"], intent=["UI", "背包格", "可拼装"], ownership="neutral"),
    _mk_art("fx_ui_link_skill_h", "技能树连接线·横", "ui_connector", "arcane_violet", kind="art.ui_panel",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能树节点连接线", "节点横向拉伸连线", "技能树拼装"], tags=["ui", "connector", "skill_tree", "composable", "nine_slice"], intent=["UI", "连接线", "技能树", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_link_skill_v", "技能树连接线·竖", "ui_connector_v", "arcane_violet", kind="art.ui_panel",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能树节点竖向连接线", "节点纵向拉伸连线", "技能树拼装"], tags=["ui", "connector", "skill_tree", "composable", "nine_slice", "vertical"], intent=["UI", "连接线", "竖向", "九宫格"], ownership="neutral"),
    _mk_art("fx_ui_bar_skill_points", "技能点进度条", "ui_bar_skill_points", "arcane_violet", kind="art.ui_bar",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["技能点进度条", "技能树点数条", "可拉伸进度条"], tags=["ui", "bar", "skill_points", "nine_slice"], intent=["UI", "技能点条", "九宫格"], ownership="neutral"),
    _mk_art("fx_icon_gear_blade", "装备剑徽", "icon", "steel_ash", kind="art.icon", stencil="icon_sword",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["装备图标", "装备面板配套图标", "装备分类标记"], tags=["icon", "equipment", "ui"], intent=["图标", "装备", "UI"], ownership="neutral"),
    _mk_art("fx_icon_bag_chest", "背包箱徽", "icon", "gale_jade", kind="art.icon", stencil="icon_chest",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["背包图标", "背包面板配套图标", "物品栏分类标记"], tags=["icon", "inventory", "ui"], intent=["图标", "背包", "UI"], ownership="neutral"),    # === B11 场景机关/陷阱/宝箱/探索交互主题美术 ×12（1 hero + 6 状态对道具 + 1 信标 + 2 图标 + 2 UI）===
    _mk_art("fx_hero_chest_radiance", "宝箱辉光·英雄", "hero_gate", "holy_gold", kind="art.prop", stencil="prop_chest", frames=6, hero=True,
            wind_poses=[
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
                [("orn_rune_a", 8, 2), ("ui_star", 14, 10)],
                [("orn_rune_b", 8, 2), ("orn_spark", 2, 5)],
                [("orn_rune_a", 8, 2), ("ui_star", 2, 10)],
                [("orn_rune_b", 8, 3), ("orn_spark", 14, 5)],
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
            ],
            art_tags=["prop", "hero", "chest_radiance", "explore", "art"], hero_intent=["道具", "宝箱辉光", "探索"],
            skill_tags=["environment", "tutorial", "feedback", "ui"], use_cases=["宝箱待开启辉光", "探索奖励点", "宝箱循环提示"], phase=["loop"], tags=["prop", "explore", "chest", "hero", "loop"], ownership="neutral", intent=["宝箱", "英雄", "场景"]),
    _mk_art("fx_prop_chest_closed", "宝箱·关闭态", "prop", "steel_ash", kind="art.prop", stencil="prop_chest", x=4, y=5,
            anchor_group="chest", state="closed", pair_asset="fx_prop_chest_opened",
            skill_tags=["environment", "tutorial", "ui"], use_cases=["宝箱关闭态", "未开启宝箱", "探索场景拼接"], tags=["prop", "explore", "chest", "closed", "state_pair"], ownership="neutral", intent=["宝箱", "关闭态", "场景"]),
    _mk_art("fx_prop_chest_opened", "宝箱·开启态", "prop", "holy_gold", kind="art.prop", stencil="prop_chest", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            anchor_group="chest", state="opened", pair_asset="fx_prop_chest_closed",
            skill_tags=["environment", "tutorial", "ui", "feedback"], use_cases=["宝箱开启态", "已开启宝箱", "探索奖励拼接"], tags=["prop", "explore", "chest", "opened", "state_pair"], ownership="neutral", intent=["宝箱", "开启态", "场景"]),
    _mk_art("fx_prop_trap_idle", "陷阱·待机", "prop", "steel_ash", kind="art.prop", stencil="prop_spikes", x=4, y=6,
            anchor_group="trap", state="idle", pair_asset="fx_prop_trap_triggered",
            skill_tags=["environment", "combat", "tutorial"], use_cases=["陷阱待机态", "地刺未触发", "场景陷阱拼接"], tags=["prop", "explore", "trap", "idle", "state_pair"], ownership="neutral", intent=["陷阱", "待机", "场景"]),
    _mk_art("fx_prop_trap_triggered", "陷阱·触发", "prop", "fire_ember", kind="art.prop", stencil="prop_spikes", x=4, y=6,
            ornament={"ref": "orn_spark", "x": 14, "y": 2, "w": 8, "h": 8},
            anchor_group="trap", state="triggered", pair_asset="fx_prop_trap_idle",
            skill_tags=["environment", "combat", "feedback"], use_cases=["陷阱触发态", "地刺已触发", "陷阱反馈拼接"], tags=["prop", "explore", "trap", "triggered", "state_pair"], ownership="neutral", intent=["陷阱", "触发", "场景"]),
    _mk_art("fx_prop_mechanism_off", "机关·关闭", "prop", "steel_ash", kind="art.prop", stencil="prop_sign", x=4, y=5,
            anchor_group="mechanism", state="off", pair_asset="fx_prop_mechanism_on",
            skill_tags=["environment", "tutorial", "ui"], use_cases=["机关关闭态", "开关未激活", "探索机关拼接"], tags=["prop", "explore", "mechanism", "off", "state_pair"], ownership="neutral", intent=["机关", "关闭", "场景"]),
    _mk_art("fx_prop_mechanism_on", "机关·开启", "prop", "gale_jade", kind="art.prop", stencil="prop_sign", x=4, y=5,
            ornament={"ref": "orn_spark", "x": 14, "y": 2, "w": 8, "h": 8},
            anchor_group="mechanism", state="on", pair_asset="fx_prop_mechanism_off",
            skill_tags=["environment", "tutorial", "feedback"], use_cases=["机关开启态", "开关已激活", "探索机关拼接"], tags=["prop", "explore", "mechanism", "on", "state_pair"], ownership="neutral", intent=["机关", "开启", "场景"]),
    _mk_art("fx_prop_interact_beacon", "可交互信标", "prop", "volt_cyan", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            anchor_group="interact", state="active", pair_asset="",
            skill_tags=["environment", "ui", "tutorial", "feedback"], use_cases=["可交互信标", "交互热点", "探索目标标记"], tags=["prop", "explore", "interact", "beacon"], ownership="neutral", intent=["可交互", "信标", "场景"]),
    _mk_art("fx_icon_trap_alert", "陷阱警示", "icon", "fire_ember", kind="art.icon", stencil="icon_hourglass",
            skill_tags=["environment", "combat", "ui", "tutorial"], use_cases=["陷阱计时提示", "陷阱警示图标", "探索提示"], tags=["icon", "explore", "trap", "alert"], ownership="neutral", intent=["图标", "陷阱警示"]),
    _mk_art("fx_icon_explore_map", "探索地图", "icon", "gale_jade", kind="art.icon", stencil="icon_map",
            skill_tags=["environment", "ui", "tutorial"], use_cases=["探索地图图标", "区域探索提示", "导航"], tags=["icon", "explore", "map"], ownership="neutral", intent=["图标", "探索地图"]),
    _mk_art("fx_ui_panel_explore_prompt", "探索交互提示面板", "ui_panel", "gale_jade", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["environment", "ui", "tutorial", "feedback"], use_cases=["探索交互提示面板", "可交互说明", "探索教学弹窗"], tags=["ui", "panel", "explore", "prompt"], ownership="neutral", intent=["UI", "探索交互提示面板"]),
    _mk_art("fx_ui_button_interact", "交互按钮", "ui_button", "volt_cyan", kind="art.ui_button",
            skill_tags=["environment", "ui", "feedback", "tutorial"], use_cases=["交互按钮", "探索交互确认", "可交互操作"], tags=["ui", "button", "explore", "interact"], ownership="neutral", intent=["UI", "交互按钮"]),    # === B12 关卡结算/奖励/任务完成/过渡主题美术 ×12（1 hero + 3 面板 + 3 按钮 + 2 星级 + 评分条 + 任务图标 + 奖励台）===
    _mk_art("fx_hero_settlement_emblem", "结算徽章·英雄", "hero_gate", "holy_gold", kind="art.prop", stencil="icon_star", frames=6, hero=True,
            wind_poses=[
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
                [("orn_rune_a", 8, 2), ("ui_star", 14, 10)],
                [("orn_rune_b", 8, 2), ("orn_spark", 2, 5)],
                [("orn_rune_a", 8, 2), ("ui_star", 2, 10)],
                [("orn_rune_b", 8, 3), ("orn_spark", 14, 5)],
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
            ],
            art_tags=["prop", "hero", "settlement_emblem", "settle", "art"], hero_intent=["道具", "结算徽章", "结算"],
            skill_tags=["ui", "tutorial", "feedback", "transition"], use_cases=["结算面板主徽章", "星级展示底座", "关卡结算"], phase=["loop"], tags=["prop", "settle", "emblem", "hero", "loop"], ownership="neutral", intent=["结算", "英雄", "徽章"]),
    _mk_art("fx_ui_panel_settlement", "结算面板", "ui_panel", "holy_gold", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["ui", "tutorial", "feedback", "transition"], use_cases=["关卡结算面板", "星级与评分汇总", "结算界面拼接"], tags=["ui", "panel", "settle", "settlement"], ownership="neutral", intent=["UI", "结算面板"]),
    _mk_art("fx_ui_panel_mission_complete", "任务完成面板", "ui_panel", "gale_jade", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["ui", "tutorial", "feedback", "status"], use_cases=["任务完成面板", "任务奖励汇总", "任务界面拼接"], tags=["ui", "panel", "settle", "mission"], ownership="neutral", intent=["UI", "任务完成面板"]),
    _mk_art("fx_ui_panel_reward_popup", "奖励弹出面板", "ui_panel", "arcane_violet", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["奖励弹出面板", "获得奖励弹窗", "奖励界面拼接"], tags=["ui", "panel", "settle", "reward"], ownership="neutral", intent=["UI", "奖励弹出面板"]),
    _mk_art("fx_ui_button_claim_reward", "领取奖励按钮", "ui_button", "holy_gold", kind="art.ui_button",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["领取奖励按钮", "奖励弹窗确认", "结算领取"], tags=["ui", "button", "settle", "reward", "claim"], ownership="neutral", intent=["UI", "领取奖励按钮"]),
    _mk_art("fx_ui_button_mission_done", "任务完成按钮", "ui_button", "gale_jade", kind="art.ui_button",
            skill_tags=["ui", "tutorial", "feedback", "status"], use_cases=["任务完成确认按钮", "任务面板继续", "任务完成"], tags=["ui", "button", "settle", "mission", "done"], ownership="neutral", intent=["UI", "任务完成按钮"]),
    _mk_art("fx_ui_button_advance", "前进下一关按钮", "ui_button", "arcane_violet", kind="art.ui_button",
            skill_tags=["transition", "ui", "feedback", "tutorial"], use_cases=["下一关按钮", "关卡过渡触发", "继续下一关"], tags=["ui", "button", "settle", "next_stage"], ownership="neutral", intent=["UI", "下一关按钮"]),
    _mk_art("fx_ui_button_continue", "继续按钮", "ui_button", "volt_cyan", kind="art.ui_button",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["结算继续按钮", "返回主界面", "任务完成继续"], tags=["ui", "button", "settle", "continue"], ownership="neutral", intent=["UI", "继续按钮"]),
    _mk_art("fx_ui_star_filled", "星级·点亮", "icon", "holy_gold", kind="art.icon", stencil="icon_star",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["星级点亮状态", "评分星图标", "结算星级拼装"], tags=["icon", "settle", "star", "filled"], ownership="neutral", intent=["图标", "星", "点亮"]),
    _mk_art("fx_ui_star_empty", "星级·未点亮", "icon", "steel_ash", kind="art.icon", stencil="icon_star",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["星级未点亮状态", "空星槽", "结算星级拼装"], tags=["icon", "settle", "star", "empty"], ownership="neutral", intent=["图标", "星", "未点亮"]),
    _mk_art("fx_ui_bar_score", "评分进度条", "ui_bar_fill", "volt_cyan", kind="art.ui_bar",
            skill_tags=["ui", "feedback", "tutorial"], use_cases=["评分进度条", "结算分数条", "奖励进度显示"], tags=["ui", "bar", "settle", "score"], ownership="neutral", intent=["UI", "评分条"]),
    _mk_art("fx_icon_mission_log", "任务日志", "icon", "gale_jade", kind="art.icon", stencil="icon_scroll",
            skill_tags=["ui", "tutorial", "feedback"], use_cases=["任务日志图标", "任务列表标记", "委托追踪"], tags=["icon", "settle", "mission", "log"], ownership="neutral", intent=["图标", "任务日志"]),
    _mk_art("fx_prop_reward_pedestal", "奖励展示台", "prop", "neon_magenta", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            anchor_group="reward", state="idle", pair_asset="",
            skill_tags=["ui", "feedback", "environment"], use_cases=["奖励展示台", "奖励弹出底座", "领取界面拼接"], tags=["prop", "settle", "reward", "pedestal"], ownership="neutral", intent=["道具", "奖励展示台", "结算"]),
    # === B13 终局收口：元素核心 hero + 反应图标/面板/元素槽/终局道具 ×11（1 hero + 10 标准）===
    _mk_art("fx_hero_elements_core", "万象元素核心·英雄", "hero_gate", "neon_magenta", kind="art.prop", stencil="icon_gem", frames=6, hero=True,
            wind_poses=[
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
                [("orn_rune_a", 8, 2), ("ui_star", 14, 10)],
                [("orn_rune_b", 8, 2), ("orn_spark", 2, 5)],
                [("orn_rune_a", 8, 2), ("ui_star", 2, 10)],
                [("orn_rune_b", 8, 3), ("orn_spark", 14, 5)],
                [("orn_spark", 2, 8), ("orn_spark", 14, 8)],
            ],
            art_tags=["prop", "hero", "elements_core", "endgame", "art"], hero_intent=["道具", "元素核心", "终局"],
            skill_tags=["boss", "status", "feedback", "ui"], use_cases=["终局元素核心", "元素反应主视觉", "多元素终局展示"], phase=["loop"], tags=["prop", "endgame", "elements", "core", "hero", "loop"], ownership="neutral", intent=["终局", "英雄", "元素核心"]),
    _mk_art("fx_ui_panel_endgame_reaction", "元素反应图鉴面板", "ui_panel", "neon_magenta", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["status", "ui", "tutorial", "feedback"], use_cases=["元素反应图鉴", "反应规则说明", "终局教学"], tags=["ui", "panel", "endgame", "reaction", "tutorial"], ownership="neutral", intent=["UI", "元素反应图鉴面板"]),
    _mk_art("fx_ui_panel_element_combo", "元素连携面板", "ui_panel", "volt_cyan", kind="art.ui_panel", pattern_name="dots", pattern_role="dark", orn_name="ui_corner",
            skill_tags=["ui", "combat", "tutorial", "feedback"], use_cases=["元素连携面板", "多元素组合提示", "终局连携"], tags=["ui", "panel", "endgame", "combo"], ownership="neutral", intent=["UI", "元素连携面板"]),
    _mk_art("fx_icon_reaction_overload", "超载反应图标", "icon", "fire_ember", kind="art.icon", stencil="icon_gem",
            skill_tags=["status", "combat", "weather", "ui"], use_cases=["超载反应图标", "雷火反应提示", "终局图鉴"], tags=["icon", "reaction", "overload", "endgame"], ownership="neutral", intent=["图标", "超载反应"]),
    _mk_art("fx_icon_reaction_superconduct", "超导反应图标", "icon", "frost_azure", kind="art.icon", stencil="icon_compass",
            skill_tags=["status", "weather", "ui", "feedback"], use_cases=["超导反应图标", "冰雷反应提示", "终局图鉴"], tags=["icon", "reaction", "superconduct", "endgame"], ownership="neutral", intent=["图标", "超导反应"]),
    _mk_art("fx_icon_reaction_resonance", "共鸣反应图标", "icon", "neon_magenta", kind="art.icon", stencil="icon_ring",
            skill_tags=["status", "ui", "feedback", "boss"], use_cases=["共鸣反应图标", "三元素共鸣提示", "终局图鉴"], tags=["icon", "reaction", "resonance", "endgame"], ownership="neutral", intent=["图标", "共鸣反应"]),
    _mk_art("fx_prop_elemental_pylon", "元素共鸣柱", "prop", "arcane_violet", kind="art.prop", stencil="prop_crystal_base", x=4, y=4,
            ornament={"ref": "orn_spark", "x": 14, "y": 3, "w": 8, "h": 8},
            anchor_group="element", state="active", pair_asset="",
            skill_tags=["environment", "weather", "boss", "feedback"], use_cases=["元素共鸣柱", "终局场地装置", "多元素环境机关"], tags=["prop", "endgame", "element", "pylon", "environment"], ownership="neutral", intent=["道具", "元素共鸣柱", "终局"]),
    _mk_art("fx_prop_arena_gate", "终局场地门", "prop", "steel_ash", kind="art.prop", stencil="prop_door", x=4, y=5,
            ornament={"ref": "orn_rune_a", "x": 8, "y": 2, "w": 8, "h": 8},
            anchor_group="arena_gate", state="open", pair_asset="",
            skill_tags=["transition", "boss", "environment", "feedback"], use_cases=["终局场地门", "Boss 场地入口", "场景切换门"], tags=["prop", "endgame", "arena", "gate", "transition"], ownership="neutral", intent=["道具", "终局场地门", "过渡"]),
    _mk_art("fx_ui_bar_reaction_gauge", "元素反应槽", "ui_bar_fill", "neon_magenta", kind="art.ui_bar",
            skill_tags=["ui", "status", "weather", "feedback"], use_cases=["元素反应槽", "反应能量条", "终局机制条"], tags=["ui", "bar", "endgame", "reaction", "gauge"], ownership="neutral", intent=["UI", "元素反应槽"]),
    _mk_art("fx_icon_endgame_route", "终局路线图", "icon", "gale_jade", kind="art.icon", stencil="icon_map",
            skill_tags=["transition", "tutorial", "ui", "feedback"], use_cases=["终局路线图", "多阶段关卡路线", "终局导航"], tags=["icon", "endgame", "route", "transition"], ownership="neutral", intent=["图标", "终局路线"]),
]

# 3 个 local_asset / source_asset_id 占位配方（不复制用户原图；需 本地素材库素材才可渲染）
LOCAL_PLACEHOLDERS = [
    {
        "id": "fx_local_hit_overlay",
        "name": "本机素材命中叠加（占位）",
        "kind": "hit",
        "palette": "pal_hit_danger_red",
        "skill_tags": ["combat", "feedback"],
        "use_cases": ["用户自有素材命中叠加", "本地素材二次创作"],
        "source_asset_id": "local:a_placeholder",
        "local_asset_slot": "user_asset",
    },
    {
        "id": "fx_local_coin_overlay",
        "name": "本机素材金币叠加（占位）",
        "kind": "ui",
        "palette": "holy_gold",
        "skill_tags": ["ui", "feedback", "tutorial"],
        "use_cases": ["用户自有道具拾取叠加", "本地素材二次创作"],
        "source_asset_id": "local:a_placeholder",
        "local_asset_slot": "user_asset",
    },
    {
        "id": "fx_local_portal_overlay",
        "name": "本机素材传送叠加（占位）",
        "kind": "ambient",
        "palette": "arcane_violet",
        "skill_tags": ["transition", "movement"],
        "use_cases": ["用户自有传送特效叠加", "本地素材二次创作"],
        "source_asset_id": "local:a_placeholder",
        "local_asset_slot": "user_asset",
    },
]


def build_local_placeholder(cfg):
    hints = {
        "body": cfg["kind"],
        "skill_tags": cfg["skill_tags"],
        "use_cases": cfg["use_cases"],
        "genre": GENRE_DEFAULT,
        "phase": ["windup", "impact", "fade"],
        "audio_hints": {},
        "source_asset_id": cfg["source_asset_id"],
        "local_asset_slot": cfg["local_asset_slot"],
        "reskin_supported": True,
        "requires_user_asset": True,
    }
    template = {
        "kind": cfg["kind"],
        "license": "user_owned",
        "canvas": {"width": 64, "height": 64},
        "timing": {"fps": 24, "frames": 16, "loop": False},
        "pivot": {"x": 32, "y": 32},
        "anchors": {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}},
        "palette": "${palette}",
        "seed": "${seed}",
        "engine_hints": hints,
        "events": [{"name": "windup", "frame": 0}, {"name": "release", "frame": 2}, {"name": "impact", "frame": 3}, {"name": "fade_start", "frame": 12}],
        "layers": [
            {"id": "user_sprite", "at": 0, "origin": "origin", "duration": 16, "blend": "normal",
             "atom": {"type": "local_asset", "asset_id": "${user_asset}", "fit": "contain", "tone": "none", "anchor": "center"}},
            {"id": "ring", "at": "impact", "origin": "origin", "duration": 10, "blend": "add",
             "atom": {"type": "shockwave", "radius": [3, 16], "thickness": [3, 1], "aspect": 1.0, "ease": "ease_out_quad", "role": "edge"}},
            {"id": "glow", "at": "impact", "origin": "origin", "duration": 12, "blend": "add",
             "atom": {"type": "glow", "radius": 10, "falloff": "quad", "intensity": 0.5, "pulse": "ease_in_out_sine", "role": "hot"},
             "opacity": [[0, 0.45], [5, 0.35], [11, 0.2]]},
            {"id": "sparks", "at": "impact", "origin": "origin", "duration": 9, "blend": "add",
             "atom": {"type": "spark", "count": 10, "speed": [20, 42], "angle": 0, "spread": 360, "length": [3, 1], "life": [4, 8], "gravity": 40, "role": "spark"}},
        ],
    }
    return {
        "id": cfg["id"],
        "name": cfg["name"],
        "kind": cfg["kind"],
        "domain": "vfx",
        "recipe_version": 1,
        "intent": cfg["use_cases"],
        "tags": ["factory_v1", "local_asset", "placeholder"] + [f"skill:{s}" for s in cfg["skill_tags"]],
        "description": f"{cfg['name']}：引用 本地素材库用户素材（local_asset），不复制原图；需绑定 user_asset 后渲染。",
        "slots": _vfx_slots(
            cfg["palette"], 0.6, 1.0, 0.0,
            {"user_asset": {"type": "string", "default": cfg["source_asset_id"], "intent": "本地素材库素材 id（local:a_xxx）"}},
        ),
        "derived": {},
        "template": template,
    }


def build_vfx_recipe(cfg):
    if cfg["hero"]:
        return HERO_BUILDERS[cfg["hero_key"]](dict(cfg))
    return VFX_BUILDERS[cfg["category"]](dict(cfg))


def build_art_cfg_recipe(cfg):
    return ART_BUILDERS[cfg["builder"]](dict(cfg))


def all_recipe_defs():
    for cfg in VFX_ASSETS:
        yield "vfx", cfg, build_vfx_recipe(cfg)
    for cfg in ART_ASSETS:
        yield "art", cfg, build_art_cfg_recipe(cfg)
    for cfg in LOCAL_PLACEHOLDERS:
        yield "local", cfg, build_local_placeholder(cfg)


# ------------------------------------------------------------------ 校验与渲染管线
def _edge_stats(frames: list[np.ndarray]) -> dict:
    max_px = 0
    frames_with_edge = 0
    for fr in frames:
        alpha = fr[..., 3] > 0
        edge = (alpha[0, :].any() or alpha[-1, :].any() or alpha[:, 0].any() or alpha[:, -1].any())
        cnt = int(alpha[0, :].sum() + alpha[-1, :].sum() + alpha[:, 0].sum() + alpha[:, -1].sum())
        max_px = max(max_px, cnt)
        if edge:
            frames_with_edge += 1
    return {"edge_pixels_max": max_px, "frames_with_edge": frames_with_edge}


def _quant_stats(frames: list[np.ndarray]) -> dict:
    fs = frame_stats(frames)
    es = _edge_stats(frames)
    palette_colors: set[tuple[int, int, int]] = set()
    for fr in frames:
        opaque = fr[fr[..., 3] > 0]
        rgb = opaque[:, :3]
        palette_colors.update(map(tuple, np.unique(rgb, axis=0).tolist()))
    fs.update(es)
    fs["unique_rgb_colors"] = len(palette_colors)
    fs["frames_with_edge"] = es["frames_with_edge"]
    return fs


def _art_metrics(frames: list[np.ndarray], art_meta: dict, cfg_extra: dict | None = None) -> dict:
    fs = _quant_stats(frames)
    fs["colors"] = max(fs.get("colors", 0), fs.get("unique_rgb_colors", 0))
    # max_frame_colors 保持逐帧实测最大值（整段并集色数由 colors/unique_rgb_colors 表示）
    seam_vals = [t.get("seam_ratio") for t in (art_meta.get("tiles") or []) if isinstance(t, dict) and t.get("seam_ratio") is not None]
    fs["seam_ratio"] = round(max(seam_vals), 4) if seam_vals else 0.0
    fs["bbox"] = art_meta.get("bbox")
    # 循环接缝：与 check.py 同口径（首尾帧 RGBA 差异像素数 vs 相邻帧最大差）
    if len(frames) >= 2:
        diff = lambda a, b: int(np.count_nonzero(np.any(a != b, axis=-1)))
        fs["loop_seam"] = diff(frames[-1], frames[0])
        fs["loop_max_adjacent"] = max(diff(frames[i], frames[i + 1]) for i in range(len(frames) - 1))
    else:
        fs["loop_seam"] = 0
        fs["loop_max_adjacent"] = 0
    return fs


def verify_recipe_entry(domain: str, cfg: dict, recipe: dict, palettes: dict, recipes_map: dict, style: dict) -> dict:
    rid = recipe["id"]
    result: dict[str, Any] = {"id": rid, "domain": domain, "ok": False}
    palette_ids = set(palettes)
    recipe_ids = set(recipes_map) - {rid}
    rec_errors = validate_recipe(recipe, palette_ids=palette_ids, recipe_ids=recipe_ids)
    if rec_errors:
        result["errors"] = rec_errors
        return result
    if domain == "local":
        # 占位配方仅做结构校验（缺少用户本机素材时不能也不应实际渲染）
        draft = compose_recipe(recipe, None, palettes)["draft"]
        v = validate_spec(draft, palettes=palettes)
        result["ok"] = bool(v.get("ok"))
        result["errors"] = v.get("errors", [])
        result["warnings"] = v.get("warnings", [])
        result["requires_user_asset"] = True
        result["source_asset_id"] = recipe["template"]["engine_hints"].get("source_asset_id")
        result["local_asset_slot"] = recipe["template"]["engine_hints"].get("local_asset_slot")
        return result
    if domain == "vfx":
        composed = compose_recipe(recipe, None, palettes)
        draft = composed["draft"]
        v = validate_spec(draft, palettes=palettes)
        if not v.get("ok"):
            result["errors"] = v.get("errors", [])
            result["warnings"] = v.get("warnings", [])
            return result
        spec = v["spec"]
        report = check_spec(spec, palettes=palettes)
        if not report.get("ok"):
            result["errors"] = report.get("errors") or report.get("diagnostics") or []
            result["warnings"] = report.get("warnings", [])
            return result
        stats = report.get("stats") or {}
        act = report.get("act") or spec.get("act") or {}
        layer_count = len(spec.get("layers") or [])
        result.update({
            "ok": True,
            "warnings": report.get("warnings", []),
            "errors": [],
            "fps": spec["timing"]["fps"],
            "frames": spec["timing"]["frames"],
            "layers": layer_count,
            "palette": spec["palette"],
            "colors": stats.get("colors", 0),
            "max_frame_colors": stats.get("max_frame_colors", 0),
            "unique_rgb_colors": stats.get("colors", 0),
            "empty_frames": stats.get("empty_frames", 0),
            "overexposed_ratio": stats.get("overexposed_ratio", 0.0),
            "edge_pixels_max": stats.get("edge_pixels_max", 0),
            "frames_with_edge": stats.get("edge_frames", 0),
            "max_coverage": stats.get("max_coverage", 0.0),
            "mean_coverage": stats.get("mean_coverage", 0.0),
            "deterministic": stats.get("deterministic", True),
            "act": act,
            "events": [{"name": e["name"], "frame": e["frame"]} for e in (spec.get("events") or [])],
            "hero": bool(cfg.get("hero")),
            "layer_ids": [l["id"] for l in (spec.get("layers") or [])],
            "audio_hints": (spec.get("engine_hints") or {}).get("audio_hints", {}),
            "loop": bool(spec["timing"].get("loop", False)),
            "loop_expected": bool(cfg.get("loop", False)),
            "loop_seam": stats.get("loop_seam"),
            "loop_max_adjacent": stats.get("loop_seam_max_adjacent"),
        })
        if cfg.get("hero"):
            result["hero_checks"] = {
                "frames_16_24": 16 <= spec["timing"]["frames"] <= 24,
                "layers_3plus": layer_count >= 3,
                "has_keyframes": any(isinstance(l.get("opacity"), list) and len(l["opacity"]) >= 3 for l in spec.get("layers") or []),
                "windup_frames": int(act.get("windup_frames", 0) or 0),
                "recovery_frames": int(act.get("recovery_frames", 0) or 0),
                "windup_ok": int(act.get("windup_frames", 0) or 0) >= 2,
                "recovery_ok": int(act.get("recovery_frames", 0) or 0) >= 2,
                "has_impact": any(e.get("name") == "impact" for e in (spec.get("events") or [])),
            }
        return result

    # art
    composed = compose_recipe(recipe, None, palettes)
    draft = composed["draft"]
    v = validate_spec(draft, palettes=palettes)
    if not v.get("ok"):
        result["errors"] = v.get("errors", [])
        result["warnings"] = v.get("warnings", [])
        return result
    spec = v["spec"]
    frames, art_meta = render_art_with_meta(spec, palettes, style=style)
    metrics = _art_metrics(frames, art_meta)
    is_tileset = str(spec.get("kind")) == "art.tileset"
    raw_warnings = list(v.get("warnings", []))
    informational = [w for w in raw_warnings if w.get("code") == "W_ART_UI_FIXED" and str(spec.get("kind")) == "art.ui_cursor"]
    warnings = [w for w in raw_warnings if w not in informational]
    art_layers = spec.get("layers") or []
    is_hero = bool(cfg.get("hero"))
    result.update({
        "ok": True,
        "warnings": warnings,
        "informational_warnings": informational,
        "errors": [],
        "fps": spec["timing"]["fps"],
        "frames": spec["timing"]["frames"],
        "layers": len(art_layers),
        "palette": spec["palette"],
        "colors": metrics["colors"],
        "max_frame_colors": metrics["max_frame_colors"],
        "unique_rgb_colors": metrics["unique_rgb_colors"],
        "empty_frames": metrics.get("empty_frames", 0),
        "overexposed_ratio": metrics.get("overexposed_ratio", 0.0),
        "edge_pixels_max": metrics["edge_pixels_max"],
        "frames_with_edge": metrics["frames_with_edge"],
        "tileable": bool(is_tileset),
        "seam_ratio": metrics.get("seam_ratio"),
        "bbox": metrics.get("bbox"),
        "art_meta": art_meta,
        "hero": is_hero,
        "layer_ids": [l["id"] for l in art_layers],
        "events": [],
        "loop": bool(spec["timing"].get("loop", False)),
        "loop_expected": bool(cfg.get("loop", False)),
        "loop_seam": metrics.get("loop_seam"),
        "loop_max_adjacent": metrics.get("loop_max_adjacent"),
    })
    if is_hero:
        result["hero_checks"] = {
            "multi_frame": int(spec["timing"]["frames"]) >= 4,
            "layers_3plus": len(art_layers) >= 3,
            "timing_loop": bool(spec["timing"].get("loop", False)),
        }
    return result


def _quality_gate(metrics: dict, domain: str) -> list[str]:
    fails: list[str] = []
    if metrics.get("fps") != 24:
        fails.append(f"fps={metrics.get('fps')} != 24")
    if metrics.get("empty_frames", 0) > 0:
        fails.append(f"empty_frames={metrics.get('empty_frames')}")
    if metrics.get("overexposed_ratio", 0) > 0:
        fails.append(f"overexposed_ratio={metrics.get('overexposed_ratio')}")
    if metrics.get("colors", 99) > 6 or metrics.get("max_frame_colors", 99) > 6 or metrics.get("unique_rgb_colors", 99) > 6:
        fails.append(f"colors>{6}: colors={metrics.get('colors')} max_frame={metrics.get('max_frame_colors')} unique={metrics.get('unique_rgb_colors')}")
    if domain == "art" and metrics.get("tileable"):
        sr = metrics.get("seam_ratio")
        if sr is not None and sr > 0.08:
            fails.append(f"tileset seam_ratio={sr}")
    else:
        if metrics.get("edge_pixels_max", 0) > 0:
            fails.append(f"edge_pixels_max={metrics.get('edge_pixels_max')}")
    if metrics.get("warnings"):
        fails.append(f"warnings={len(metrics['warnings'])}")
    if metrics.get("hero"):
        hc = metrics.get("hero_checks") or {}
        keys = ("multi_frame", "layers_3plus", "timing_loop") if domain == "art" else ("frames_16_24", "layers_3plus", "has_keyframes", "windup_ok", "recovery_ok", "has_impact")
        for k in keys:
            if not hc.get(k):
                fails.append(f"hero check failed: {k}")
    # 循环完整性：loop 标记与期望一致；loop=true 必须做首尾接缝检查
    if metrics.get("loop") != bool(metrics.get("loop_expected")):
        fails.append(f"loop flag mismatch: loop={metrics.get('loop')} expected={metrics.get('loop_expected')}")
    if metrics.get("loop"):
        seam = metrics.get("loop_seam")
        adj = int(metrics.get("loop_max_adjacent") or 0)
        if seam is None:
            fails.append("loop seam missing")
        else:
            threshold = max(12, int(adj * 1.5) + 1)
            if int(seam) > threshold:
                fails.append(f"loop_seam={seam} > threshold {threshold} (adjacent_max={adj})")
    return fails


def build_recipes(out_dir: Path, write: bool = True) -> dict:
    palettes = load_palettes()
    builtin = load_recipes()
    recipes_dir = out_dir / "recipes"
    local_dir = out_dir / "local_placeholders"
    if write:
        if recipes_dir.exists():
            shutil.rmtree(recipes_dir)
        if local_dir.exists():
            shutil.rmtree(local_dir)
        recipes_dir.mkdir(parents=True, exist_ok=True)
        local_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict] = {"vfx": {}, "art": {}, "local": {}, "cfgs": {}, "recipes_map": {k: v for k, v in builtin.items()}}
    seen: set[str] = set()
    for domain, cfg, recipe in all_recipe_defs():
        rid = recipe["id"]
        if rid in seen:
            raise RuntimeError(f"重复 recipe id: {rid}")
        if rid in builtin:
            # 已安装到内置目录：内容一致则允许幂等重建；内容不同则拒绝覆盖
            if builtin[rid] != recipe:
                raise RuntimeError(f"recipe id 与内置配方冲突（内容不同，拒绝覆盖）：{rid}")
        seen.add(rid)
        if write:
            target = (local_dir if domain == "local" else recipes_dir) / f"{rid}.json"
            target.write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        out[domain][rid] = recipe
        out["cfgs"][rid] = cfg
        out["recipes_map"][rid] = recipe
    return out


def _recipe_has_local_asset(recipe: dict) -> bool:
    for layer in ((recipe.get("template") or {}).get("layers") or []):
        if isinstance(layer, dict) and (layer.get("atom") or {}).get("type") == "local_asset":
            return True
    return False


def load_factory_recipes(out_dir: Path) -> dict:
    recipes: dict[str, dict] = {}
    for sub in ("recipes", "local_placeholders"):
        d = out_dir / sub
        if d.is_dir():
            for p in sorted(d.glob("*.json")):
                rec = json.loads(p.read_text(encoding="utf-8"))
                recipes[rec["id"]] = rec
    return recipes


def default_builtin_dir() -> Path:
    return PKG_DIR / "recipes" / "builtin"


def install_recipes(out_dir: Path, builtin_dir: Path | None = None, *, verify_loader: bool | None = None) -> dict:
    """把工厂生成的 60 套 recipe 安装到内置配方目录。

    规则：
    - 不覆盖同名旧配方；已有同名文件/同 id 且内容不同 → 冲突报错，且整批不写入（先全量预检）。
    - 同名且内容完全一致 → 视为已安装，跳过（幂等）。
    - 安装后默认验证 `list_recipes()` 与 `compose_effect()` 能直接加载全部 60 套。
    """
    builtin_dir = Path(builtin_dir) if builtin_dir else default_builtin_dir()
    src_dir = out_dir / "recipes"
    src_files = sorted(src_dir.glob("*.json"))
    local_dir = out_dir / "local_placeholders"
    if local_dir.is_dir():
        src_files += sorted(local_dir.glob("*.json"))
    if not src_files:
        return {"ok": False, "error": f"未找到工厂配方：{src_dir}", "installed": 0, "already_installed": 0, "conflicts": []}

    existing_by_file: dict[str, dict] = {}
    existing_by_id: dict[str, tuple[Path, dict]] = {}
    if builtin_dir.is_dir():
        for p in sorted(builtin_dir.glob("*.json")):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            existing_by_file[p.name] = raw
            if isinstance(raw, dict) and raw.get("id"):
                existing_by_id[raw["id"]] = (p, raw)

    plan: list[tuple[Path, Path, str]] = []
    already: list[str] = []
    conflicts: list[dict] = []
    src_entries: list[tuple[Path, str, dict]] = []
    for src in src_files:
        raw = json.loads(src.read_text(encoding="utf-8"))
        rid = raw.get("id", "")
        src_entries.append((src, rid, raw))
        target = builtin_dir / src.name
        if target.exists():
            old = existing_by_file.get(src.name)
            if old is None:
                try:
                    old = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    old = None
            if old is not None and old.get("id") == rid:
                if old == raw:
                    already.append(rid)
                else:
                    conflicts.append({
                        "id": rid, "file": src.name, "target": str(target), "reason": "recipe_id_conflict",
                        "message": f"内置配方 {rid} 已存在且内容不同，拒绝覆盖",
                    })
            else:
                conflicts.append({
                    "id": rid, "file": src.name, "target": str(target), "reason": "file_conflict",
                    "message": f"目标文件 {src.name} 已存在且不是同一配方，拒绝覆盖",
                })
            continue
        if rid in existing_by_id:
            old_path, _old = existing_by_id[rid]
            conflicts.append({
                "id": rid, "file": src.name, "target": str(old_path), "reason": "recipe_id_conflict",
                "message": f"内置配方 id {rid} 已存在于 {old_path.name}，拒绝覆盖",
            })
            continue
        plan.append((src, target, rid))

    if conflicts:
        return {
            "ok": False,
            "builtin_dir": str(builtin_dir),
            "installed": 0,
            "already_installed": len(already),
            "planned": len(plan),
            "conflicts": conflicts,
            "error": f"{len(conflicts)} 项冲突，未写入任何文件",
        }

    builtin_dir.mkdir(parents=True, exist_ok=True)
    plan_ids = [rid for _, _, rid in plan]
    for src, target, _rid in plan:
        shutil.copy2(src, target)

    if verify_loader is None:
        verify_loader = builtin_dir.resolve() == default_builtin_dir().resolve()
    verification: dict[str, Any] = {"performed": False}
    ok = True
    if verify_loader:
        prev_env = os.environ.pop("PIXELLOOM_RECIPE_DIR", None)
        try:
            listed_ids = {r["id"] for r in list_recipes()}
            loaded = load_recipes()
            missing_listed = [rid for _, rid, _ in src_entries if rid not in listed_ids]
            missing_loaded = [rid for _, rid, _ in src_entries if rid not in loaded]
            compose_fail: list[dict] = []
            tmp_home = Path(tempfile.mkdtemp(prefix="loom-install-verify-"))
            try:
                settings = load_settings(str(tmp_home))
                settings.ensure_dirs()
                for _src, rid, _raw in src_entries:
                    try:
                        res = compose_effect(settings, recipe_id=rid, preview=False, lint=False)
                        if not res.get("ok"):
                            compose_fail.append({"id": rid, "diagnostics": res.get("diagnostics") or res.get("errors") or []})
                    except Exception as exc:  # noqa: BLE001
                        compose_fail.append({"id": rid, "error": f"{exc.__class__.__name__}: {exc}"})
            finally:
                shutil.rmtree(tmp_home, ignore_errors=True)
        finally:
            if prev_env is not None:
                os.environ["PIXELLOOM_RECIPE_DIR"] = prev_env
        ok = not (missing_listed or missing_loaded or compose_fail)
        verification = {
            "performed": True,
            "list_recipes_total": len(listed_ids),
            "factory_visible_in_list": len(src_entries) - len(missing_listed),
            "factory_visible_in_load": len(src_entries) - len(missing_loaded),
            "compose_ok": len(src_entries) - len(compose_fail),
            "missing_in_list": missing_listed,
            "missing_in_load": missing_loaded,
            "compose_failures": compose_fail,
        }
    return {
        "ok": ok,
        "builtin_dir": str(builtin_dir),
        "installed": len(plan),
        "installed_ids": plan_ids,
        "already_installed": len(already),
        "already_installed_ids": already,
        "conflicts": [],
        "verification": verification,
    }


def run_verify(out_dir: Path) -> dict:
    from .style import build_style

    palettes = load_palettes()
    builtin = load_recipes()
    recipes_map = dict(builtin)
    factory = load_factory_recipes(out_dir)
    recipes_map.update(factory)
    style = build_style("dark_fantasy_16", {"rules": {"max_colors_per_asset": 6}}, palettes)
    results: dict[str, dict] = {}
    failures: dict[str, list[str]] = {}
    for rid, recipe in sorted(factory.items()):
        domain = recipe.get("domain", "vfx")
        cfg = {"hero": rid.startswith("fx_hero_"), "id": rid}
        if domain == "vfx":
            cfg_meta = next((c for c in VFX_ASSETS if c["id"] == rid), {})
            cfg = {**cfg_meta, "id": rid}
        elif domain == "art":
            cfg_meta = next((c for c in ART_ASSETS if c["id"] == rid), {})
            cfg = {**cfg, **cfg_meta, "id": rid}
        metrics = verify_recipe_entry("local" if domain == "vfx" and _recipe_has_local_asset(recipe) else domain, cfg, recipe, palettes, recipes_map, style)
        results[rid] = metrics
        if not metrics.get("ok"):
            failures[rid] = metrics.get("errors") or ["verify failed"]
            continue
        if metrics.get("requires_user_asset"):
            continue
        fails = _quality_gate(metrics, "art" if domain == "art" else "vfx")
        if fails:
            failures[rid] = fails
    report = {
        "ok": not failures,
        "total": len(factory),
        "verified": sum(1 for r in results.values() if r.get("ok") and not r.get("requires_user_asset")),
        "placeholders": sum(1 for r in results.values() if r.get("requires_user_asset")),
        "failures": failures,
        "assets": results,
    }
    (out_dir / "validation-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


# ------------------------------------------------------------------ 渲染落盘 + 预览 + 目录
def _ensure_settings(out_dir: Path, recipes_dir: Path):
    home = out_dir / ".factory_home"
    factory = load_factory_recipes(out_dir)
    # 若这批配方已经完整安装到 builtin（且内容一致），优先走默认内置加载，避免重复 env 目录
    prev_env = os.environ.pop("PIXELLOOM_RECIPE_DIR", None)
    try:
        builtin = load_recipes()
    finally:
        if prev_env is not None:
            os.environ["PIXELLOOM_RECIPE_DIR"] = prev_env
    installed_all = all(
        (not _recipe_has_local_asset(rec)) and builtin.get(rid) == rec
        for rid, rec in factory.items()
    )
    if installed_all:
        os.environ.pop("PIXELLOOM_RECIPE_DIR", None)
    else:
        os.environ["PIXELLOOM_RECIPE_DIR"] = str(recipes_dir)
    settings = load_settings(str(home))
    settings.out_dir = out_dir / "rendered"
    settings.ensure_dirs()
    return settings


def run_render(out_dir: Path) -> dict:
    from .service import art as art_service
    from .service import core as core_service

    for stale in (out_dir / "rendered", out_dir / ".factory_home"):
        if stale.exists():
            shutil.rmtree(stale)
    palettes = load_palettes()
    builtin = load_recipes()
    recipes_map = {**builtin, **load_factory_recipes(out_dir)}
    settings = _ensure_settings(out_dir, out_dir / "recipes")
    rendered: dict[str, dict] = {}
    errors: dict[str, list[str]] = {}
    for rid, recipe in sorted(load_factory_recipes(out_dir).items()):
        if recipe.get("domain") == "vfx" and _recipe_has_local_asset(recipe):
            continue
        if recipe.get("domain") == "art":
            res = art_service.render_art_service(settings, recipe_id=rid, logical_id=f"factory_v1/art/{rid}", preview_mode="none")
        else:
            res = core_service.render_effect(settings, recipe_id=rid, logical_id=f"factory_v1/vfx/{rid}")
        if not res.get("ok"):
            errors[rid] = res.get("diagnostics") or res.get("errors") or ([res.get("error")] if res.get("error") else [str(res)])
            continue
        files = res.get("files") or {}
        asset_dir = files.get("dir") or files.get("frames_dir") or res.get("asset_dir") or ""
        if asset_dir and Path(str(asset_dir)).name == "frames":
            asset_dir = str(Path(str(asset_dir)).parent)
        rendered[rid] = {
            "asset_dir": str(asset_dir) if asset_dir else "",
            "asset_id": res.get("asset_id"),
            "files": files,
            "domain": res.get("domain"),
            "audio": res.get("audio") or [],
            "events": res.get("events") or [],
            "act": res.get("act"),
            "cached": res.get("cached", False),
            "warnings": res.get("warnings") or [],
            "style_check": res.get("style_check"),
        }
    report = _sanitize_report_paths({"ok": not errors, "rendered": len(rendered), "errors": errors, "assets": rendered}, out_dir)
    (out_dir / "render-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def _rel_report_path(value: str, out_dir: Path) -> str:
    """把构建机绝对路径改写为相对 factory_v1 的路径或占位，避免写入报告。"""
    if not isinstance(value, str) or not value:
        return value
    s = value.replace("\\", "/")
    out_posix = out_dir.resolve().as_posix()
    pkg_posix = PKG_DIR.resolve().as_posix()
    if s.startswith(out_posix + "/"):
        return s[len(out_posix) + 1:]
    if s == out_posix:
        return "."
    if s.startswith(pkg_posix + "/"):
        return "pixelloom/" + s[len(pkg_posix) + 1:]
    # 其它绝对路径统一脱敏为占位
    if s.startswith("/") or (len(s) > 1 and s[1] == ":"):
        return "<external>/" + Path(s).name
    return s


def _sanitize_report_paths(obj, out_dir: Path):
    if isinstance(obj, dict):
        return {k: _sanitize_report_paths(v, out_dir) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_report_paths(v, out_dir) for v in obj]
    if isinstance(obj, str):
        return _rel_report_path(obj, out_dir)
    return obj


def _find_frames_for_asset(asset_dir: str | None, base_dir: str | Path | None = None) -> list[np.ndarray]:
    if not asset_dir:
        return []
    d = Path(asset_dir)
    candidates: list[Path] = []
    if d.is_absolute():
        candidates.append(d)
    else:
        if base_dir:
            candidates.append(Path(base_dir) / d)
        candidates.extend([PKG_DIR.parent / d, PKG_DIR / d, d])
    for cand in candidates:
        if cand.exists():
            return load_asset_frames(cand)
    return []


def _sample_indices(n: int, k_min: int = 4, k_max: int = 8) -> list[int]:
    if n <= 0:
        return []
    if n == 1:
        return [0, 0, 0, 0]
    k = min(k_max, max(k_min, min(n, 6)))
    k = min(k, n)
    if k <= 1:
        return [0] * k_min
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def make_contact_sheet(frames: list[np.ndarray], out_path: Path, title: str, indices: list[int] | None = None) -> dict:
    if not frames:
        raise RuntimeError(f"no frames for {title}")
    idxs = indices or _sample_indices(len(frames))
    cell = 96 if max(frames[0].shape[:2]) <= 64 else 128
    pad = 10
    header = 26
    footer = 16
    cols = len(idxs)
    W = pad + cols * (cell + pad)
    H = header + cell + footer + pad
    img = Image.new("RGB", (W, H), (22, 24, 30))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    draw.text((pad, 6), f"{title}  [{cols} frames]", fill=(230, 234, 242), font=font)
    for i, fi in enumerate(idxs):
        fr = frames[min(max(fi, 0), len(frames) - 1)]
        im = Image.fromarray(fr, "RGBA")
        # 深色透明底格
        bg = Image.new("RGBA", im.size, (32, 35, 44, 255))
        bg.alpha_composite(im)
        scale = max(1, cell // max(im.size))
        if im.size[0] < cell and im.size[1] < cell:
            im2 = bg.resize((im.size[0] * scale, im.size[1] * scale), Image.NEAREST)
        else:
            im2 = bg
        ox = pad + i * (cell + pad) + (cell - im2.size[0]) // 2
        oy = header + (cell - im2.size[1]) // 2
        img.paste(im2.convert("RGB"), (ox, oy))
        draw.text((pad + i * (cell + pad) + 2, header + cell + 2), f"f{fi}", fill=(170, 178, 192), font=font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return {"path": str(out_path), "frames": idxs, "size": [W, H]}


def run_previews(out_dir: Path, validation: dict, rendered: dict) -> dict:
    prev_dir = out_dir / "previews"
    if prev_dir.exists():
        shutil.rmtree(prev_dir)
    prev_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict] = {}
    for rid in sorted(validation.get("assets", {})):
        info = rendered.get("assets", {}).get(rid)
        if not info:
            continue
        frames = _find_frames_for_asset(info.get("asset_dir"), out_dir)
        if not frames:
            continue
        title = rid
        out[rid] = make_contact_sheet(frames, prev_dir / f"{rid}.png", title)
    return out


PACK_DEFS = [
    {
        "id": "pack_combat_feedback",
        "name": "战斗命中与连击反馈",
        "summary": "近战命中、处决、重击、连击计数与基础爆炸反馈，覆盖动作游戏最常用的战斗反馈闭环。",
        "assets": [
            "fx_hero_hit_execution", "fx_hit_spark_slash", "fx_hit_crimson_crush",
            "fx_hero_combo_surge", "fx_combo_ui_counter", "fx_combo_milestone_gold",
            "fx_hero_fire_nova", "fx_explosion_ember_burst", "fx_laser_volt_burst",
            "fx_hero_lightning_tempest",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_combat_feedback",
            "summary": "3 个 impact 系 SFX + 1 个连击 tick，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "impact_slash_light", "type": "impact", "duration_ms": 180, "loop": False, "tags": ["slash", "hit"], "ref_asset": "fx_hit_spark_slash", "event": "impact"},
                {"id": "impact_slash_heavy", "type": "impact", "duration_ms": 260, "loop": False, "tags": ["heavy", "crush"], "ref_asset": "fx_hit_crimson_crush", "event": "impact"},
                {"id": "impact_explosion_medium", "type": "impact", "duration_ms": 600, "loop": False, "tags": ["explosion", "boom"], "ref_asset": "fx_hero_fire_nova", "event": "impact"},
                {"id": "combo_tick", "type": "ui_tick", "duration_ms": 120, "loop": False, "tags": ["combo", "counter"], "ref_asset": "fx_combo_ui_counter", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_boss_encounters",
        "name": "Boss 战预警与技能",
        "summary": "Boss 蓄力、震地、光束、雷暴、冰霜控制，配套护盾/宝箱图标、陷阱与血条框，面向 Boss 战场景。",
        "assets": [
            "fx_hero_boss_quake", "fx_hero_laser_judgement", "fx_laser_arcane_sweep",
            "fx_hero_lightning_storm", "fx_hero_frost_prison", "fx_icon_frost_guard",
            "fx_icon_ember_cache", "fx_icon_crimson_staff", "fx_prop_spike_trap", "fx_ui_bar_frame_ash",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_boss_encounters",
            "summary": "Boss 蓄力/光束/雷击/预警提示音，适合与 Boss 技能预警窗口对齐。",
            "cues": [
                {"id": "boss_charge", "type": "cast_loop", "duration_ms": 900, "loop": True, "tags": ["boss", "charge", "warning"], "ref_asset": "fx_hero_boss_quake", "event": "windup"},
                {"id": "beam_loop", "type": "beam", "duration_ms": 1200, "loop": True, "tags": ["laser", "beam"], "ref_asset": "fx_hero_laser_judgement", "event": "release"},
                {"id": "thunder_clap", "type": "impact", "duration_ms": 800, "loop": False, "tags": ["thunder", "zap"], "ref_asset": "fx_hero_lightning_storm", "event": "impact"},
                {"id": "warning_alert", "type": "ui_alert", "duration_ms": 400, "loop": False, "tags": ["warning", "boss"], "ref_asset": "fx_ui_bar_frame_ash", "event": "windup"},
            ],
        },
    },
    {
        "id": "pack_element_status",
        "name": "元素状态：冰霜 / 毒 / 治疗",
        "summary": "冰霜控制与寒冷、毒雾与孢子、治疗与群体回复，附带治疗药水与生命之心图标，覆盖状态技能与增益减益反馈。",
        "assets": [
            "fx_frost_azure_nova", "fx_frost_neon_storm", "fx_hero_poison_miasma",
            "fx_poison_lime_cloud", "fx_poison_jade_spore", "fx_hero_heal_sanctuary",
            "fx_heal_gold_bloom", "fx_heal_jade_blessing", "fx_icon_jade_tonic", "fx_icon_vital_heart",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_element_status",
            "summary": "冰霜碎裂、毒雾循环、治疗风铃 3 个状态系 SFX。",
            "cues": [
                {"id": "ice_crackle", "type": "impact", "duration_ms": 500, "loop": False, "tags": ["ice", "freeze"], "ref_asset": "fx_frost_azure_nova", "event": "impact"},
                {"id": "poison_hiss", "type": "ambient_loop", "duration_ms": 900, "loop": True, "tags": ["poison", "gas"], "ref_asset": "fx_hero_poison_miasma", "event": "fade_start"},
                {"id": "heal_chime", "type": "buff", "duration_ms": 700, "loop": False, "tags": ["heal", "chime"], "ref_asset": "fx_hero_heal_sanctuary", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_transition_world",
        "name": "场景氛围与转场：传送 / 天气 / 地形",
        "summary": "传送门与裂隙转场、雷暴与毒孢子天气、火把/水晶/岩石道具与苔藓/水岸/木桥地砖，覆盖世界氛围与关卡过渡。",
        "assets": [
            "fx_hero_portal_gate", "fx_portal_violet_ring", "fx_portal_void_rift",
            "fx_lightning_volt_chain", "fx_prop_torch_loop", "fx_prop_crystal_loop",
            "fx_prop_rock_ash", "fx_tile_moss_grove", "fx_tile_water_shore", "fx_tile_planks_ember",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_transition_world",
            "summary": "传送 whoosh 与风/水环境循环音，适合转场与场景铺底。",
            "cues": [
                {"id": "portal_whoosh", "type": "transition", "duration_ms": 800, "loop": False, "tags": ["portal", "warp"], "ref_asset": "fx_hero_portal_gate", "event": "release"},
                {"id": "wind_loop", "type": "weather_loop", "duration_ms": 1500, "loop": True, "tags": ["wind", "weather"], "ref_asset": "fx_portal_void_rift", "event": "fade_start"},
                {"id": "water_loop", "type": "ambient_loop", "duration_ms": 1500, "loop": True, "tags": ["water", "shore"], "ref_asset": "fx_tile_water_shore", "event": "loop"},
            ],
        },
    },
    {
        "id": "pack_ui_tutorial_rewards",
        "name": "新手引导与 UI 奖励反馈",
        "summary": "金币拾取/喷泉/赏金、引导图标（金币/钥匙/指引/战靴）、菜单面板与确认按钮，覆盖 UI 反馈、奖励结算与新手引导。",
        "assets": [
            "fx_hero_coin_fountain", "fx_coin_gold_pickup", "fx_coin_jade_bounty",
            "fx_icon_gold_mark", "fx_icon_arcane_key", "fx_icon_wind_arrow", "fx_icon_volt_boots",
            "fx_ui_panel_dark", "fx_ui_panel_dialog_gold", "fx_ui_button_ember",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_ui_tutorial",
            "summary": "UI 套件建议配 click / confirm / error + coin_pickup。",
            "cues": [
                {"id": "ui_click", "type": "ui_click", "duration_ms": 80, "loop": False, "tags": ["ui", "click"], "ref_asset": "fx_ui_button_ember", "event": "tick"},
                {"id": "ui_confirm", "type": "ui_confirm", "duration_ms": 160, "loop": False, "tags": ["ui", "confirm"], "ref_asset": "fx_ui_panel_dark", "event": "release"},
                {"id": "ui_error", "type": "ui_error", "duration_ms": 220, "loop": False, "tags": ["ui", "error"], "ref_asset": "fx_ui_panel_dialog_gold", "event": "impact"},
                {"id": "coin_pickup", "type": "pickup", "duration_ms": 240, "loop": False, "tags": ["coin", "reward"], "ref_asset": "fx_coin_gold_pickup", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_dungeon_art_kit",
        "name": "地牢美术基础套件",
        "summary": "武器/宝石/长弓图标，木桶/宝箱/路牌/金币堆道具，卵石地砖与状态条/光标 UI，补齐场景与界面基础美术。",
        "assets": [
            "fx_icon_steel_blade", "fx_icon_neon_gem", "fx_icon_ember_bow",
            "fx_prop_barrel_ash", "fx_prop_chest_gold", "fx_prop_sign_moss", "fx_prop_coin_cache",
            "fx_tile_cobble_dungeon", "fx_ui_bar_frost", "fx_ui_cursor_marker",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_dungeon_art",
            "summary": "地牢环境循环、宝箱开启、陷阱触发与图标弹出提示音。",
            "cues": [
                {"id": "chest_open", "type": "pickup", "duration_ms": 450, "loop": False, "tags": ["chest", "reward"], "ref_asset": "fx_prop_chest_gold", "event": "impact"},
                {"id": "trap_snap", "type": "impact", "duration_ms": 200, "loop": False, "tags": ["trap", "spike"], "ref_asset": "fx_prop_spike_trap", "event": "impact"},
                {"id": "icon_pop", "type": "ui_click", "duration_ms": 120, "loop": False, "tags": ["ui", "pop"], "ref_asset": "fx_icon_gold_mark", "event": "tick"},
                {"id": "dungeon_ambience", "type": "ambient_loop", "duration_ms": 2000, "loop": True, "tags": ["ambient", "dungeon"], "ref_asset": "fx_tile_cobble_dungeon", "event": "loop"},
            ],
        },
    },
    {
        "id": "pack_dash_mobility",
        "name": "疾行位移：冲刺与钩索",
        "summary": "冲刺爆发与钩索牵引 VFX、残影/余烬冲刺与钩索滑索，配套战靴/箭爪/罗盘图标、疾风旗/锚点道具与疾行按钮，覆盖位移、战斗与操作反馈闭环。",
        "assets": [
            "fx_hero_dash_surge", "fx_hero_grapple_hook", "fx_dash_afterimage",
            "fx_dash_ember_trail", "fx_grapple_zip_line", "fx_icon_dash_boots",
            "fx_icon_grapple_claw", "fx_icon_compass_waypoint", "fx_prop_gale_flag",
            "fx_prop_hook_anchor", "fx_ui_button_dash",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_dash_mobility",
            "summary": "冲刺 whoosh、钩索命中、滑索循环与按钮点击 4 个位移系 SFX，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "dash_whoosh", "type": "movement", "duration_ms": 260, "loop": False, "tags": ["dash", "whoosh"], "ref_asset": "fx_hero_dash_surge", "event": "release"},
                {"id": "grapple_hook", "type": "impact", "duration_ms": 320, "loop": False, "tags": ["grapple", "hook"], "ref_asset": "fx_hero_grapple_hook", "event": "impact"},
                {"id": "zipline_loop", "type": "ambient_loop", "duration_ms": 600, "loop": True, "tags": ["zipline", "slide"], "ref_asset": "fx_grapple_zip_line", "event": "release"},
                {"id": "ui_dash_click", "type": "ui_click", "duration_ms": 90, "loop": False, "tags": ["ui", "dash"], "ref_asset": "fx_ui_button_dash", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_dodge_jump_evasion",
        "name": "闪避跳跃：翻滚与二段跳",
        "summary": "幻步闪避、翻滚烟尘、完美闪避、起跳尘环与二段跳气环，配套闪避羽饰/路线图图标、落脚踏台、风痕跃迁门 hero 与冲刺体力条/路线面板，覆盖闪避、跳跃、引导与 UI。",
        "assets": [
            "fx_hero_dodge_blink", "fx_dodge_roll_dust", "fx_dodge_perfect_evade",
            "fx_jump_launch_dust", "fx_jump_double_arc", "fx_icon_dodge_feather",
            "fx_icon_map_route", "fx_prop_ledge_platform", "fx_hero_wind_gate",
            "fx_ui_bar_dash_stamina", "fx_ui_panel_waypoint",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_dodge_jump",
            "summary": "闪避 whoosh、完美闪避提示、起跳与二段跳弹跳音 4 个位移反馈 SFX，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "dodge_whoosh", "type": "movement", "duration_ms": 220, "loop": False, "tags": ["dodge", "evade"], "ref_asset": "fx_hero_dodge_blink", "event": "release"},
                {"id": "perfect_evade", "type": "buff", "duration_ms": 180, "loop": False, "tags": ["evade", "perfect"], "ref_asset": "fx_dodge_perfect_evade", "event": "impact"},
                {"id": "jump_launch", "type": "movement", "duration_ms": 240, "loop": False, "tags": ["jump", "launch"], "ref_asset": "fx_jump_launch_dust", "event": "release"},
                {"id": "double_jump", "type": "movement", "duration_ms": 220, "loop": False, "tags": ["jump", "double"], "ref_asset": "fx_jump_double_arc", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_portal_rift_transition",
        "name": "传送与裂隙：入场 / 离场 / 裂隙门",
        "summary": "虚空裂隙门与星环转场 hero、传送入场/离场、裂隙展开，配套门环/碎片/钥匙图标、裂隙锚点/门框道具与章节面板，覆盖传送与裂隙转场闭环。",
        "assets": [
            "fx_hero_rift_gate", "fx_hero_warp_circle", "fx_teleport_in",
            "fx_teleport_out", "fx_rift_open", "fx_icon_portal_ring",
            "fx_icon_rift_shard", "fx_icon_exit_key", "fx_prop_rift_anchor",
            "fx_prop_gate_arch", "fx_ui_panel_chapter_select",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_portal_rift",
            "summary": "传送 warp、裂隙展开与离场 whoosh 4 个转场系 SFX，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "teleport_warp", "type": "transition", "duration_ms": 360, "loop": False, "tags": ["teleport", "warp"], "ref_asset": "fx_hero_warp_circle", "event": "release"},
                {"id": "rift_open", "type": "impact", "duration_ms": 520, "loop": False, "tags": ["rift", "void"], "ref_asset": "fx_hero_rift_gate", "event": "impact"},
                {"id": "teleport_out", "type": "transition", "duration_ms": 300, "loop": False, "tags": ["teleport", "out"], "ref_asset": "fx_teleport_out", "event": "release"},
                {"id": "rift_ambience", "type": "ambient_loop", "duration_ms": 700, "loop": True, "tags": ["rift", "ambient"], "ref_asset": "fx_rift_open", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_scene_wipe_transition",
        "name": "关卡转场：场景切换 / 屏幕擦除",
        "summary": "星幕擦除 hero、裂隙闭合、场景交接、宽幕擦除与光圈擦除，配套裂隙拱门美术 hero、关卡卷轴/沙漏图标、路标道具与转场进度条/下一关按钮。",
        "assets": [
            "fx_hero_curtain_wipe", "fx_rift_collapse", "fx_scene_crossfade",
            "fx_wipe_band", "fx_wipe_iris", "fx_hero_rift_arch",
            "fx_icon_stage_scroll", "fx_icon_warp_hourglass", "fx_prop_stage_sign",
            "fx_ui_bar_transition_progress", "fx_ui_button_next_stage",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_scene_wipe",
            "summary": "屏幕擦除 sweep、场景过渡 swell、裂隙闭合与章节按钮提示 4 个转场系 SFX，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "wipe_sweep", "type": "transition", "duration_ms": 300, "loop": False, "tags": ["wipe", "sweep"], "ref_asset": "fx_hero_curtain_wipe", "event": "impact"},
                {"id": "scene_swell", "type": "transition", "duration_ms": 600, "loop": False, "tags": ["scene", "swell"], "ref_asset": "fx_scene_crossfade", "event": "release"},
                {"id": "rift_collapse", "type": "impact", "duration_ms": 420, "loop": False, "tags": ["rift", "collapse"], "ref_asset": "fx_rift_collapse", "event": "impact"},
                {"id": "ui_next_stage", "type": "ui_confirm", "duration_ms": 160, "loop": False, "tags": ["ui", "next"], "ref_asset": "fx_ui_button_next_stage", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_weather_storm_fronts",
        "name": "强天气战斗：雷暴 / 沙暴 / 暴雪",
        "summary": "雷暴天幕、沙暴之眼、暴雪领域 3 套天气 hero，配套冰雹砸落、雷云祭坛、雷暴风标循环道具、天气图标/面板/充能条，覆盖天气战斗、Boss 环境与 UI 提示。",
        "assets": [
            "fx_hero_thunderstorm", "fx_hero_sandstorm", "fx_hero_blizzard",
            "fx_weather_hail_impact", "fx_hero_storm_shrine", "fx_ui_bar_storm_meter",
            "fx_icon_snow_amulet", "fx_icon_sand_ring", "fx_prop_sand_totem",
            "fx_prop_storm_vane", "fx_ui_panel_weather_forecast",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_weather_storm",
            "summary": "雷暴落雷、沙暴循环、暴雪呼啸与冰雹命中 4 个强天气 SFX；环境循环项按 loop 无缝衔接，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "thunderstorm_clap", "type": "impact", "duration_ms": 680, "loop": False, "tags": ["thunder", "storm"], "ref_asset": "fx_hero_thunderstorm", "event": "impact"},
                {"id": "sandstorm_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["sand", "storm", "loop"], "ref_asset": "fx_hero_sandstorm", "event": "sustain"},
                {"id": "blizzard_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["snow", "blizzard", "loop"], "ref_asset": "fx_hero_blizzard", "event": "sustain"},
                {"id": "hail_impact", "type": "impact", "duration_ms": 240, "loop": False, "tags": ["hail", "ice"], "ref_asset": "fx_weather_hail_impact", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_weather_ambient_loops",
        "name": "天气氛围循环：雨 / 雪 / 雾 / 沙尘 / 风",
        "summary": "雨幕/飘雪/薄雾/沙尘 4 套首尾无缝循环 VFX，配套狂风阵风与雨滴溅落、避雨/雾隐图标、蓄雨木桶与雨洼/沙地地砖，覆盖环境循环与天气交互。",
        "assets": [
            "fx_weather_rain_loop", "fx_weather_snow_loop", "fx_weather_fog_loop",
            "fx_weather_sand_loop", "fx_weather_wind_gust", "fx_weather_rain_splash",
            "fx_icon_rain_ward", "fx_icon_fog_scroll", "fx_prop_rain_barrel",
            "fx_tile_rain_puddle", "fx_tile_sand_dune",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_weather_ambient",
            "summary": "雨/雪/雾/沙尘 4 条环境循环底噪 + 阵风与雨滴溅落，全部 loop 项首尾无缝，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "rain_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["rain", "loop"], "ref_asset": "fx_weather_rain_loop", "event": "sustain"},
                {"id": "snow_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["snow", "loop"], "ref_asset": "fx_weather_snow_loop", "event": "sustain"},
                {"id": "fog_loop", "type": "weather_loop", "duration_ms": 1800, "loop": True, "tags": ["fog", "loop"], "ref_asset": "fx_weather_fog_loop", "event": "sustain"},
                {"id": "wind_gust", "type": "movement", "duration_ms": 420, "loop": False, "tags": ["wind", "gust"], "ref_asset": "fx_weather_wind_gust", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_elemental_terrain_fronts",
        "name": "元素地形战斗：熔岩 / 冰面 / 流沙",
        "summary": "熔岩喷涌、霜寒冰域、流沙漩涡 3 套地形 hero，配套熔岩气泡/冰面碎裂/流沙下陷与熔火之心/冰棱晶/流沙时钟图标、熔岩喷口循环道具和地形警报面板。",
        "assets": [
            "fx_hero_lava_eruption", "fx_hero_ice_field", "fx_hero_sand_vortex",
            "fx_terrain_lava_bubble", "fx_terrain_ice_shatter", "fx_terrain_quicksand_grip",
            "fx_icon_lava_heart", "fx_icon_ice_prism", "fx_icon_quicksand_clock",
            "fx_prop_lava_geyser", "fx_ui_panel_terrain_hazard",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_elemental_terrain",
            "summary": "熔岩喷发、冰面碎裂、流沙下陷与环境熔岩循环 4 个元素地形 SFX，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "lava_eruption", "type": "impact", "duration_ms": 720, "loop": False, "tags": ["lava", "eruption"], "ref_asset": "fx_hero_lava_eruption", "event": "impact"},
                {"id": "ice_shatter", "type": "impact", "duration_ms": 300, "loop": False, "tags": ["ice", "shatter"], "ref_asset": "fx_terrain_ice_shatter", "event": "impact"},
                {"id": "quicksand_grip", "type": "impact", "duration_ms": 360, "loop": False, "tags": ["sand", "grip"], "ref_asset": "fx_terrain_quicksand_grip", "event": "impact"},
                {"id": "lava_magma_loop", "type": "ambient_loop", "duration_ms": 1400, "loop": True, "tags": ["lava", "magma", "loop"], "ref_asset": "fx_hero_lava_eruption", "event": "sustain"},
            ],
        },
    },
    {
        "id": "pack_terrain_ambient_mechanism",
        "name": "地形氛围与机关：热浪 / 寒气 / 齿轮地砖",
        "summary": "热浪升腾/寒气缭绕/沙卷气流 3 套无缝循环 VFX 与齿轮火花、机关闸门美术 hero，配套熔岩/冰面/流沙/齿轮 4 套 16 帧 autotile 地砖、机关齿轮钥图标与机关拉杆道具。",
        "assets": [
            "fx_terrain_heat_haze", "fx_terrain_cold_aura", "fx_terrain_sand_whirl",
            "fx_terrain_gear_spark", "fx_hero_mechanism_gate", "fx_tile_lava_crust",
            "fx_tile_ice_sheet", "fx_tile_sand_ripple", "fx_tile_gear_plate",
            "fx_icon_gear_key", "fx_prop_mech_switch",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_terrain_ambient",
            "summary": "热浪、寒气、沙卷 3 条地形环境循环 + 齿轮机关滴答，全部 loop 项首尾无缝，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "heat_haze_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["heat", "haze", "loop"], "ref_asset": "fx_terrain_heat_haze", "event": "sustain"},
                {"id": "cold_aura_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["cold", "frost", "loop"], "ref_asset": "fx_terrain_cold_aura", "event": "sustain"},
                {"id": "sand_whirl_loop", "type": "weather_loop", "duration_ms": 1600, "loop": True, "tags": ["sand", "whirl", "loop"], "ref_asset": "fx_terrain_sand_whirl", "event": "sustain"},
                {"id": "gear_spark", "type": "impact", "duration_ms": 300, "loop": False, "tags": ["gear", "mechanism"], "ref_asset": "fx_terrain_gear_spark", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_boss_phase1_warning_slam",
        "name": "Boss 一阶段：预警与震地",
        "summary": "Boss 预警领域、震地重击 2 套 hero，配套预警法阵、震地冲击波/碎石与 Boss 纹章/预警之眼/Boss 预警符印/震地石柱/预警面板/施法条，突出预警-释放-收尾节奏。",
        "assets": [
            "fx_hero_boss_telegraph", "fx_hero_boss_slam", "fx_boss_warning_circle",
            "fx_boss_slam_shockwave", "fx_boss_slam_rubble", "fx_icon_boss_crest",
            "fx_icon_warning_eye", "fx_prop_boss_sigil", "fx_prop_slam_pillar",
            "fx_ui_panel_boss_warning", "fx_ui_bar_boss_cast",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_boss_phase1_front",
            "summary": "预警蓄力（loop）、震地重击、碎石崩塌与 UI 警报 4 个 Boss 一阶段 SFX；impact 对齐事件帧，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "boss_warning_charge", "type": "cast_loop", "duration_ms": 900, "loop": True, "tags": ["boss", "warning", "charge"], "ref_asset": "fx_hero_boss_telegraph", "event": "windup"},
                {"id": "boss_slam_impact", "type": "impact", "duration_ms": 640, "loop": False, "tags": ["boss", "slam", "quake"], "ref_asset": "fx_hero_boss_slam", "event": "impact"},
                {"id": "boss_rubble_crumble", "type": "impact", "duration_ms": 520, "loop": False, "tags": ["boss", "rubble", "debris"], "ref_asset": "fx_boss_slam_rubble", "event": "impact"},
                {"id": "boss_ui_warning", "type": "ui_alert", "duration_ms": 300, "loop": False, "tags": ["boss", "ui", "alert"], "ref_asset": "fx_ui_panel_boss_warning", "event": "windup"},
            ],
        },
    },
    {
        "id": "pack_boss_phase1_summon_beam",
        "name": "Boss 一阶段：召唤 / 光束 / 阶段切换",
        "summary": "Boss 横扫光束 hero 与阶段闸门美术 hero，配套召唤魂火/召唤裂隙门、蓄能光束炮、阶段切换闪光与召唤符文/光束核心/方尖碑/发射器/阶段按钮。",
        "assets": [
            "fx_hero_boss_beam_sweep", "fx_boss_summon_motes", "fx_boss_summon_gate",
            "fx_boss_beam_cannon", "fx_boss_phase_flash", "fx_hero_boss_phase_gate",
            "fx_icon_summon_rune", "fx_icon_beam_core", "fx_prop_summon_obelisk",
            "fx_prop_beam_emitter", "fx_ui_button_phase_shift",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_boss_phase1_back",
            "summary": "光束扫射（loop）、召唤裂隙、阶段切换冲击与阶段按钮 4 个 Boss 一阶段 SFX；impact 与阶段事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "boss_beam_sweep", "type": "beam_loop", "duration_ms": 800, "loop": True, "tags": ["boss", "beam", "sweep"], "ref_asset": "fx_hero_boss_beam_sweep", "event": "release"},
                {"id": "boss_summon_whoosh", "type": "transition", "duration_ms": 520, "loop": False, "tags": ["boss", "summon", "gate"], "ref_asset": "fx_boss_summon_gate", "event": "impact"},
                {"id": "boss_phase_flash", "type": "transition", "duration_ms": 700, "loop": False, "tags": ["boss", "phase", "flash"], "ref_asset": "fx_boss_phase_flash", "event": "impact"},
                {"id": "boss_phase_confirm", "type": "ui_confirm", "duration_ms": 260, "loop": False, "tags": ["boss", "ui", "phase"], "ref_asset": "fx_ui_button_phase_shift", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_boss_phase2_enrage_finisher",
        "name": "Boss 二阶段：狂暴与终结",
        "summary": "Boss 狂暴咆哮与终结审判 2 套 hero，配套狂暴怒吼/气息循环/大招冲击环、狂暴之焰/终结之刃/火盆/纪念碑/狂暴面板/处决按钮，覆盖前摇-爆发-收尾。",
        "assets": [
            "fx_hero_boss_enrage", "fx_hero_boss_finisher", "fx_boss_enrage_roar",
            "fx_boss_enrage_aura", "fx_boss_ultimate_ring", "fx_icon_enrage_flame",
            "fx_icon_finisher_blade", "fx_prop_enrage_brazier", "fx_prop_finisher_monument",
            "fx_ui_panel_boss_enrage", "fx_ui_button_boss_execute",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_boss_phase2_enrage",
            "summary": "狂暴怒吼、终结重斩、狂暴氛围（loop）、处决按钮 4 个 Boss 二阶段 SFX；impact 与事件帧对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "boss_enrage_roar", "type": "impact", "duration_ms": 680, "loop": False, "tags": ["boss", "enrage", "roar"], "ref_asset": "fx_hero_boss_enrage", "event": "impact"},
                {"id": "boss_finisher_verdict", "type": "impact", "duration_ms": 820, "loop": False, "tags": ["boss", "finisher", "verdict"], "ref_asset": "fx_hero_boss_finisher", "event": "impact"},
                {"id": "boss_enrage_aura_loop", "type": "cast_loop", "duration_ms": 1100, "loop": True, "tags": ["boss", "enrage", "loop"], "ref_asset": "fx_boss_enrage_aura", "event": "sustain"},
                {"id": "boss_execute_ui", "type": "ui_confirm", "duration_ms": 260, "loop": False, "tags": ["boss", "ui", "execute"], "ref_asset": "fx_ui_button_boss_execute", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_boss_phase2_ultimate_shield",
        "name": "Boss 二阶段：全屏大招与护盾",
        "summary": "Boss 全屏大招 hero 与护盾核心美术 hero，配套星陨光雨、护盾展开/破碎/循环与终焉星核/壁垒纹章/储能晶/护盾发生器/护盾条。",
        "assets": [
            "fx_hero_boss_ultimate", "fx_boss_ultimate_rain", "fx_boss_shield_raise",
            "fx_boss_shield_break", "fx_boss_shield_loop", "fx_hero_boss_shield_core",
            "fx_icon_ultimate_star", "fx_icon_barrier_sigil", "fx_prop_ultimate_crystal",
            "fx_prop_shield_pylon", "fx_ui_bar_boss_shield",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_boss_phase2_ultimate",
            "summary": "全屏大招蓄力（loop）、星陨落点冲击、护盾展开（loop）与护盾破碎 4 个 Boss 二阶段 SFX；全屏事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "boss_ultimate_charge", "type": "cast_loop", "duration_ms": 1000, "loop": True, "tags": ["boss", "ultimate", "charge"], "ref_asset": "fx_hero_boss_ultimate", "event": "windup"},
                {"id": "boss_ultimate_rain_impact", "type": "impact", "duration_ms": 620, "loop": False, "tags": ["boss", "ultimate", "rain"], "ref_asset": "fx_boss_ultimate_rain", "event": "impact"},
                {"id": "boss_shield_loop", "type": "shield_loop", "duration_ms": 1200, "loop": True, "tags": ["boss", "shield", "loop"], "ref_asset": "fx_boss_shield_loop", "event": "sustain"},
                {"id": "boss_shield_break", "type": "impact", "duration_ms": 520, "loop": False, "tags": ["boss", "shield", "break"], "ref_asset": "fx_boss_shield_break", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_status_buffs_shield_revive",
        "name": "状态增益：护盾 / 复活 / 吸血",
        "summary": "圣盾庇护、复苏奇迹、汲血领域 3 套 hero，配套护盾施加/吸血循环、复活祭坛与护盾/复活/吸血三枚状态图标及复苏火盆/状态图例面板，施加与持续阶段清晰。",
        "assets": [
            "fx_hero_shield_burst", "fx_hero_revive_miracle", "fx_hero_lifesteal_drain",
            "fx_status_shield_apply", "fx_status_lifesteal_loop", "fx_hero_revive_altar",
            "fx_icon_shield_ward", "fx_icon_revive_ember", "fx_icon_lifesteal_fang",
            "fx_prop_revive_brazier", "fx_ui_panel_status_legend",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_status_buffs",
            "summary": "护盾展开、复活圣咏、吸血循环（loop）与状态面板提示 4 个增益状态 SFX；impact 对齐事件帧，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "status_shield_raise", "type": "impact", "duration_ms": 420, "loop": False, "tags": ["status", "shield", "buff"], "ref_asset": "fx_hero_shield_burst", "event": "impact"},
                {"id": "status_revive_chime", "type": "impact", "duration_ms": 640, "loop": False, "tags": ["status", "revive", "chime"], "ref_asset": "fx_hero_revive_miracle", "event": "impact"},
                {"id": "status_lifesteal_drain_loop", "type": "cast_loop", "duration_ms": 1200, "loop": True, "tags": ["status", "lifesteal", "loop"], "ref_asset": "fx_status_lifesteal_loop", "event": "sustain"},
                {"id": "status_panel_open", "type": "ui_open", "duration_ms": 240, "loop": False, "tags": ["status", "ui", "legend"], "ref_asset": "fx_ui_panel_status_legend", "event": "release"},
            ],
        },
    },
    {
        "id": "pack_status_debuffs_cleanse",
        "name": "减益与净化：眩晕 / 减速 / 灼烧 / 叠层",
        "summary": "眩晕、减速、灼烧三套施加 VFX 与灼烧循环、净化消散，配套三枚状态图标、净化图腾与减益叠层条/净化按钮；各减益按色板与符号区分，叠层独立显示。",
        "assets": [
            "fx_status_stun_apply", "fx_status_slow_apply", "fx_status_burn_apply",
            "fx_status_burn_loop", "fx_status_cleanse_expire", "fx_icon_stun_spiral",
            "fx_icon_slow_frost", "fx_icon_burn_flame", "fx_prop_cleanse_totem",
            "fx_ui_bar_debuff_stack", "fx_ui_button_cleanse",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_status_debuffs",
            "summary": "眩晕星鸣、减速霜响、灼烧噼啪（loop）与净化驱散 4 个减益/净化 SFX；施加与循环事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "status_stun_ring", "type": "impact", "duration_ms": 340, "loop": False, "tags": ["status", "stun", "dizzy"], "ref_asset": "fx_status_stun_apply", "event": "impact"},
                {"id": "status_slow_frost", "type": "impact", "duration_ms": 360, "loop": False, "tags": ["status", "slow", "frost"], "ref_asset": "fx_status_slow_apply", "event": "impact"},
                {"id": "status_burn_loop", "type": "aura_loop", "duration_ms": 1200, "loop": True, "tags": ["status", "burn", "loop"], "ref_asset": "fx_status_burn_loop", "event": "sustain"},
                {"id": "status_cleanse_whoosh", "type": "transition", "duration_ms": 300, "loop": False, "tags": ["status", "cleanse", "expire"], "ref_asset": "fx_status_cleanse_expire", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_heal_support_aura",
        "name": "治疗与辅助：生命绽放 / 增益光环",
        "summary": "生命绽放与辅助共鸣 2 套友方 hero，配套治疗脉冲/治疗光环循环/增益光环循环、友方召唤信标与治疗/辅助图标、泉眼/战旗与队伍支援面板；全部 ownership=ally，以 gale_jade/holy_gold 与敌方红紫技能区分。",
        "assets": [
            "fx_hero_heal_bloom", "fx_hero_support_chorus", "fx_support_heal_tick",
            "fx_support_heal_aura", "fx_support_buff_aura", "fx_hero_ally_beacon",
            "fx_icon_heal_sprout", "fx_icon_support_bell", "fx_prop_heal_fountain",
            "fx_prop_support_banner", "fx_ui_panel_party_support",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_ally_heal_support",
            "summary": "治疗绽放、治疗脉冲、增益共鸣与治疗光环（loop）4 个友方治疗/辅助 SFX；impact 对齐事件帧，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "ally_heal_bloom", "type": "impact", "duration_ms": 620, "loop": False, "tags": ["ally", "heal", "bloom"], "ref_asset": "fx_hero_heal_bloom", "event": "impact"},
                {"id": "ally_heal_tick", "type": "impact", "duration_ms": 280, "loop": False, "tags": ["ally", "heal", "tick"], "ref_asset": "fx_support_heal_tick", "event": "impact"},
                {"id": "ally_support_chorus", "type": "impact", "duration_ms": 600, "loop": False, "tags": ["ally", "support", "buff"], "ref_asset": "fx_hero_support_chorus", "event": "impact"},
                {"id": "ally_heal_aura_loop", "type": "aura_loop", "duration_ms": 1200, "loop": True, "tags": ["ally", "heal", "loop"], "ref_asset": "fx_support_heal_aura", "event": "sustain"},
            ],
        },
    },
    {
        "id": "pack_summon_combo_link",
        "name": "召唤与连携：守护 / 连接线",
        "summary": "守护召唤 hero + 召唤物出现/存在循环/消失三段独立资产 + 连携连接线，配套召唤契约/连携箭标/召唤石台/连携图腾/持续时间条/连携按钮；全部 ownership=ally 且以 frost_azure/volt_cyan 与敌方召唤区分。",
        "assets": [
            "fx_hero_summon_guardian", "fx_summon_appear_circle", "fx_summon_presence_loop",
            "fx_summon_dismiss", "fx_combo_link_line", "fx_icon_summon_sigil",
            "fx_icon_combo_chain", "fx_prop_summon_altar", "fx_prop_combo_totem",
            "fx_ui_bar_summon_duration", "fx_ui_button_combo_skill",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_ally_summon_combo",
            "summary": "召唤出现、召唤存在（loop）、召唤消失与连携连线 4 个友方召唤/连携 SFX；出现/存在/消失三段事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "ally_summon_appear", "type": "transition", "duration_ms": 480, "loop": False, "tags": ["ally", "summon", "appear"], "ref_asset": "fx_summon_appear_circle", "event": "impact"},
                {"id": "ally_summon_presence_loop", "type": "summon_loop", "duration_ms": 1200, "loop": True, "tags": ["ally", "summon", "loop"], "ref_asset": "fx_summon_presence_loop", "event": "sustain"},
                {"id": "ally_summon_dismiss", "type": "transition", "duration_ms": 320, "loop": False, "tags": ["ally", "summon", "dismiss"], "ref_asset": "fx_summon_dismiss", "event": "impact"},
                {"id": "ally_combo_link", "type": "impact", "duration_ms": 360, "loop": False, "tags": ["ally", "combo", "link"], "ref_asset": "fx_combo_link_line", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_skill_tree_equipment_kit",
        "name": "技能树与装备：解锁 / 节点 / 装备槽",
        "summary": "技能觉醒与装备锻造 2 套 hero + 节点激活/可点亮循环/穿戴闪光，配套技能树与装备九宫格面板、技能节点槽、装备槽、横向连接线与技能树核心 hero 图标；节点/连接线/槽位全部带 nine_slice 可直接拼装。",
        "assets": [
            "fx_hero_skill_unlock", "fx_hero_equipment_forge", "fx_ui_skill_node_activate",
            "fx_ui_skill_node_ready", "fx_ui_equipment_equip_flash", "fx_hero_skill_tree_core",
            "fx_ui_panel_skill_tree", "fx_ui_panel_equipment", "fx_ui_slot_skill_node",
            "fx_ui_slot_equipment", "fx_ui_link_skill_h", "fx_ui_link_skill_v",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_skill_tree_equipment",
            "summary": "技能解锁、节点激活、节点可点亮（loop）与装备锻造 4 个技能树/装备 UI SFX；impact 对齐事件帧，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "ui_skill_unlock", "type": "impact", "duration_ms": 560, "loop": False, "tags": ["ui", "skill", "unlock"], "ref_asset": "fx_hero_skill_unlock", "event": "impact"},
                {"id": "ui_node_activate", "type": "impact", "duration_ms": 300, "loop": False, "tags": ["ui", "skill", "node"], "ref_asset": "fx_ui_skill_node_activate", "event": "impact"},
                {"id": "ui_node_ready_loop", "type": "ui_loop", "duration_ms": 1200, "loop": True, "tags": ["ui", "skill", "ready", "loop"], "ref_asset": "fx_ui_skill_node_ready", "event": "sustain"},
                {"id": "ui_equip_forge", "type": "impact", "duration_ms": 480, "loop": False, "tags": ["ui", "equipment", "forge"], "ref_asset": "fx_hero_equipment_forge", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_inventory_ui_kit",
        "name": "背包与物品栏：扩容 / 合成 / 四态按钮与图标",
        "summary": "背包扩容 hero + 稀有度循环/背包警告/合成闪光/套装共鸣连线，配套背包九宫格面板、四态按钮条（normal/hover/pressed/disabled）、背包格、技能点条以及装备/背包配套图标；UI 九宫格边距与状态映射齐备。",
        "assets": [
            "fx_hero_inventory_upgrade", "fx_ui_equipment_set_bonus", "fx_ui_inventory_item_glow",
            "fx_ui_inventory_full_warning", "fx_ui_item_merge_flash", "fx_ui_panel_inventory",
            "fx_ui_button_tree_states", "fx_ui_slot_inventory", "fx_ui_bar_skill_points",
            "fx_icon_gear_blade", "fx_icon_bag_chest",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_inventory_ui",
            "summary": "背包扩容、稀有度光效（loop）、物品合成与背包已满警告 4 个背包/物品栏 UI SFX；按 MIT 许可证开源，22050Hz/16bit 程序合成，循环类与 loop 事件对齐。",
            "cues": [
                {"id": "ui_inventory_upgrade", "type": "impact", "duration_ms": 520, "loop": False, "tags": ["ui", "inventory", "upgrade"], "ref_asset": "fx_hero_inventory_upgrade", "event": "impact"},
                {"id": "ui_item_glow_loop", "type": "item_loop", "duration_ms": 1200, "loop": True, "tags": ["ui", "inventory", "glow", "loop"], "ref_asset": "fx_ui_inventory_item_glow", "event": "sustain"},
                {"id": "ui_item_merge", "type": "impact", "duration_ms": 300, "loop": False, "tags": ["ui", "item", "merge"], "ref_asset": "fx_ui_item_merge_flash", "event": "impact"},
                {"id": "ui_inventory_full", "type": "warning", "duration_ms": 320, "loop": False, "tags": ["ui", "inventory", "full"], "ref_asset": "fx_ui_inventory_full_warning", "event": "impact"},
            ],
        },
    },    {
        "id": "pack_traps_mechanisms",
        "name": "陷阱与机关：预警 / 触发 / 开关状态对",
        "summary": "陷阱爆发与机关解锁 2 套 hero + 陷阱预警循环/触发收束/机关开/关反馈，配套待机↔触发陷阱、关闭↔开启机关四件状态对道具（同锚点同位置可原位替换）与陷阱警示图标。",
        "assets": [
            "fx_hero_trap_spike_erupt", "fx_trap_warning_loop", "fx_trap_trigger_snap",
            "fx_hero_mechanism_unlock", "fx_mechanism_switch_on", "fx_mechanism_switch_off",
            "fx_prop_trap_idle", "fx_prop_trap_triggered", "fx_prop_mechanism_off",
            "fx_prop_mechanism_on", "fx_icon_trap_alert",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_traps_mechanisms",
            "summary": "陷阱预警循环、陷阱触发、机关解锁、机关关闭 4 个场景机关 SFX；impact 对齐事件帧，循环类与 loop 事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "trap_warning_loop", "type": "warning_loop", "duration_ms": 1200, "loop": True, "tags": ["explore", "trap", "warning", "loop"], "ref_asset": "fx_trap_warning_loop", "event": "sustain"},
                {"id": "trap_trigger_snap", "type": "impact", "duration_ms": 280, "loop": False, "tags": ["explore", "trap", "snap"], "ref_asset": "fx_trap_trigger_snap", "event": "impact"},
                {"id": "mechanism_unlock", "type": "impact", "duration_ms": 520, "loop": False, "tags": ["explore", "mechanism", "unlock"], "ref_asset": "fx_hero_mechanism_unlock", "event": "impact"},
                {"id": "mechanism_off", "type": "transition", "duration_ms": 340, "loop": False, "tags": ["explore", "mechanism", "off"], "ref_asset": "fx_mechanism_switch_off", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_chest_explore",
        "name": "宝箱与探索交互：开合 / 高亮 / 提示面板",
        "summary": "宝箱开启 hero 与宝箱辉光 hero 道具，配套关闭↔开启宝箱状态对、宝箱锁扣弹开、可交互高亮循环、探索发现提示、交互信标、探索地图图标及交互提示面板/按钮；锚点与状态对一致，可直接拼入探索场景。",
        "assets": [
            "fx_hero_chest_open_burst", "fx_interact_highlight_ring", "fx_chest_lock_pop",
            "fx_explore_discovery_ping", "fx_hero_chest_radiance", "fx_prop_chest_closed",
            "fx_prop_chest_opened", "fx_prop_interact_beacon", "fx_icon_explore_map",
            "fx_ui_panel_explore_prompt", "fx_ui_button_interact",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_chest_explore",
            "summary": "宝箱开启、宝箱辉光循环、可交互高亮循环与探索发现提示 4 个探索交互 SFX；循环类与 loop 事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "chest_open", "type": "impact", "duration_ms": 620, "loop": False, "tags": ["explore", "chest", "open"], "ref_asset": "fx_hero_chest_open_burst", "event": "impact"},
                {"id": "chest_radiance_loop", "type": "ambient_loop", "duration_ms": 1300, "loop": True, "tags": ["explore", "chest", "radiance", "loop"], "ref_asset": "fx_hero_chest_radiance", "event": "sustain"},
                {"id": "interact_highlight_loop", "type": "ui_loop", "duration_ms": 1300, "loop": True, "tags": ["explore", "interact", "highlight", "loop"], "ref_asset": "fx_interact_highlight_ring", "event": "sustain"},
                {"id": "explore_discovery_ping", "type": "ui", "duration_ms": 280, "loop": False, "tags": ["explore", "discovery", "ping"], "ref_asset": "fx_explore_discovery_ping", "event": "impact"},
            ],
        },
    },    {
        "id": "pack_settlement_stars_score",
        "name": "关卡结算：面板 / 星级 / 评分",
        "summary": "通关结算 hero 与循环光效、星级弹出、任务徽章盖章，配套结算面板、点亮/未点亮星级对、评分进度条、继续按钮、任务日志图标与结算徽章 hero 道具；面板/星级/评分条/按钮可直接拼成结算界面。",
        "assets": [
            "fx_hero_stage_clear", "fx_settlement_star_pop", "fx_settlement_glow_loop",
            "fx_hero_settlement_emblem", "fx_ui_panel_settlement", "fx_ui_star_filled",
            "fx_ui_star_empty", "fx_ui_bar_score", "fx_ui_button_continue",
            "fx_icon_mission_log", "fx_mission_badge_stamp",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_settlement_stars_score",
            "summary": "通关盖章、星级弹出、结算循环光与任务徽章 4 个结算 SFX；impact 对齐事件帧，循环类与 loop 事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "settle_stage_clear", "type": "impact", "duration_ms": 760, "loop": False, "tags": ["settle", "stage_clear", "stamp"], "ref_asset": "fx_hero_stage_clear", "event": "impact"},
                {"id": "settle_star_pop", "type": "impact", "duration_ms": 280, "loop": False, "tags": ["settle", "star", "pop"], "ref_asset": "fx_settlement_star_pop", "event": "impact"},
                {"id": "settle_glow_loop", "type": "ambient_loop", "duration_ms": 1300, "loop": True, "tags": ["settle", "glow", "loop"], "ref_asset": "fx_settlement_glow_loop", "event": "sustain"},
                {"id": "mission_badge_stamp", "type": "impact", "duration_ms": 300, "loop": False, "tags": ["settle", "mission", "stamp"], "ref_asset": "fx_mission_badge_stamp", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_mission_reward_next_stage",
        "name": "任务完成 / 奖励弹出 / 下一关过渡",
        "summary": "任务完成与奖励揭晓 2 套 hero，配合奖励弹出爆发、奖励悬浮循环、任务进度推进、下一关过渡，以及任务完成/奖励弹出面板、领取奖励/任务完成按钮、奖励展示台；从任务完成到领奖再到下一关过渡可成套拼接。",
        "assets": [
            "fx_hero_mission_complete", "fx_hero_reward_reveal", "fx_reward_pop_burst",
            "fx_reward_item_float_loop", "fx_mission_progress_tick", "fx_next_stage_transition",
            "fx_ui_panel_mission_complete", "fx_ui_panel_reward_popup", "fx_ui_button_claim_reward",
            "fx_ui_button_mission_done", "fx_prop_reward_pedestal",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_mission_reward_next_stage",
            "summary": "任务完成、奖励揭晓、奖励悬浮循环与下一关过渡 4 个任务/奖励/过渡 SFX；循环类与 loop 事件对齐，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "mission_complete", "type": "impact", "duration_ms": 680, "loop": False, "tags": ["settle", "mission", "complete"], "ref_asset": "fx_hero_mission_complete", "event": "impact"},
                {"id": "reward_reveal", "type": "impact", "duration_ms": 640, "loop": False, "tags": ["settle", "reward", "reveal"], "ref_asset": "fx_hero_reward_reveal", "event": "impact"},
                {"id": "reward_float_loop", "type": "ambient_loop", "duration_ms": 1300, "loop": True, "tags": ["settle", "reward", "float", "loop"], "ref_asset": "fx_reward_item_float_loop", "event": "sustain"},
                {"id": "next_stage_transition", "type": "transition", "duration_ms": 620, "loop": False, "tags": ["settle", "transition", "next_stage"], "ref_asset": "fx_next_stage_transition", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_endgame_element_reactions",
        "name": "终局多元素反应：超载 / 超导 / 共鸣",
        "summary": "3 套多元素反应 hero（雷火超载、冰雷超导、万象共鸣）与元素核心 hero 道具，配套雷链、蒸汽爆发、融化碎晶 3 套反应标准 VFX、3 个反应图标与元素反应图鉴面板；覆盖 combine/boss/status/weather 等终局场景。",
        "assets": [
            "fx_hero_reaction_overload", "fx_hero_reaction_superconduct", "fx_hero_reaction_resonance",
            "fx_reaction_chain_lightning", "fx_reaction_steam_burst", "fx_reaction_melt_shards",
            "fx_hero_elements_core", "fx_icon_reaction_overload", "fx_icon_reaction_superconduct",
            "fx_icon_reaction_resonance", "fx_ui_panel_endgame_reaction",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_endgame_element_reactions",
            "summary": "超载 / 超导 / 共鸣 3 个多元素 hero 音效与雷链连锁音效共 4 个 SFX；impact 对齐事件帧，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "reaction_overload", "type": "impact", "duration_ms": 720, "loop": False, "tags": ["reaction", "overload", "fire", "thunder"], "ref_asset": "fx_hero_reaction_overload", "event": "impact"},
                {"id": "reaction_superconduct", "type": "impact", "duration_ms": 680, "loop": False, "tags": ["reaction", "superconduct", "ice", "thunder"], "ref_asset": "fx_hero_reaction_superconduct", "event": "impact"},
                {"id": "reaction_resonance", "type": "impact", "duration_ms": 760, "loop": False, "tags": ["reaction", "resonance", "endgame"], "ref_asset": "fx_hero_reaction_resonance", "event": "impact"},
                {"id": "reaction_chain", "type": "impact", "duration_ms": 320, "loop": False, "tags": ["reaction", "chain", "lightning"], "ref_asset": "fx_reaction_chain_lightning", "event": "impact"},
            ],
        },
    },
    {
        "id": "pack_endgame_transition_coverage",
        "name": "终局过渡与覆盖补齐：场地 / 传送 / 瞬步 / 破盾",
        "summary": "终局场地转场、传送门切换、瞬步、护盾崩解 4 套标准 VFX，配套元素连携面板、元素反应槽、元素共鸣柱、终局场地门、终局路线图图标与前进下一关按钮；补齐 transition/movement/status/boss/environment 场景。",
        "assets": [
            "fx_endgame_arena_transition", "fx_endgame_portal_shift", "fx_endgame_blink_dash",
            "fx_endgame_guard_crack", "fx_ui_panel_element_combo", "fx_ui_bar_reaction_gauge",
            "fx_prop_elemental_pylon", "fx_prop_arena_gate", "fx_icon_endgame_route",
            "fx_ui_button_advance",
        ],
        "audio_pack": {
            "suggested_id": "sfx_pack_endgame_transition_coverage",
            "summary": "终局场地转场、传送门切换、瞬步与破盾 4 个 SFX；含 transition/movement 类型，按 MIT 许可证开源，22050Hz/16bit 程序合成。",
            "cues": [
                {"id": "endgame_transition", "type": "transition", "duration_ms": 720, "loop": False, "tags": ["endgame", "transition", "arena"], "ref_asset": "fx_endgame_arena_transition", "event": "impact"},
                {"id": "endgame_portal", "type": "transition", "duration_ms": 640, "loop": False, "tags": ["endgame", "portal", "shift"], "ref_asset": "fx_endgame_portal_shift", "event": "impact"},
                {"id": "endgame_blink", "type": "movement", "duration_ms": 300, "loop": False, "tags": ["endgame", "blink", "dash"], "ref_asset": "fx_endgame_blink_dash", "event": "impact"},
                {"id": "endgame_guard", "type": "impact", "duration_ms": 440, "loop": False, "tags": ["endgame", "guard", "crack"], "ref_asset": "fx_endgame_guard_crack", "event": "impact"},
            ],
        },
    },
]


# 总览预览：每个套件固定选 2 个代表资产 + 代表帧（手工挑选，确保一眼能看出套件定位）
PACK_OVERVIEW_REPS = {
    "pack_combat_feedback": [("fx_hero_fire_nova", 9), ("fx_hero_combo_surge", 8)],
    "pack_boss_encounters": [("fx_hero_laser_judgement", 9), ("fx_hero_boss_quake", 10)],
    "pack_element_status": [("fx_hero_frost_prison", 8), ("fx_hero_heal_sanctuary", 9)],
    "pack_transition_world": [("fx_hero_portal_gate", 9), ("fx_prop_torch_loop", 1)],
    "pack_ui_tutorial_rewards": [("fx_hero_coin_fountain", 7), ("fx_ui_panel_dialog_gold", 0)],
    "pack_dungeon_art_kit": [("fx_prop_chest_gold", 0), ("fx_tile_cobble_dungeon", 5)],
    "pack_dash_mobility": [("fx_hero_dash_surge", 9), ("fx_hero_grapple_hook", 9)],
    "pack_dodge_jump_evasion": [("fx_hero_dodge_blink", 8), ("fx_hero_wind_gate", 2)],
    "pack_portal_rift_transition": [("fx_hero_rift_gate", 9), ("fx_hero_warp_circle", 8)],
    "pack_scene_wipe_transition": [("fx_hero_curtain_wipe", 12), ("fx_hero_rift_arch", 2)],
    "pack_weather_storm_fronts": [("fx_hero_thunderstorm", 10), ("fx_hero_sandstorm", 10)],
    "pack_weather_ambient_loops": [("fx_weather_rain_loop", 10), ("fx_hero_storm_shrine", 2)],
    "pack_elemental_terrain_fronts": [("fx_hero_lava_eruption", 10), ("fx_hero_ice_field", 10)],
    "pack_terrain_ambient_mechanism": [("fx_terrain_heat_haze", 10), ("fx_hero_mechanism_gate", 2)],
    "pack_boss_phase1_warning_slam": [("fx_hero_boss_telegraph", 12), ("fx_hero_boss_slam", 10)],
    "pack_boss_phase1_summon_beam": [("fx_hero_boss_beam_sweep", 10), ("fx_hero_boss_phase_gate", 2)],
    "pack_boss_phase2_enrage_finisher": [("fx_hero_boss_enrage", 10), ("fx_hero_boss_finisher", 10)],
    "pack_boss_phase2_ultimate_shield": [("fx_hero_boss_ultimate", 12), ("fx_hero_boss_shield_core", 2)],
    "pack_status_buffs_shield_revive": [("fx_hero_shield_burst", 10), ("fx_hero_revive_miracle", 10)],
    "pack_status_debuffs_cleanse": [("fx_status_stun_apply", 10), ("fx_icon_burn_flame", 0)],
    "pack_heal_support_aura": [("fx_hero_heal_bloom", 10), ("fx_hero_support_chorus", 10)],
    "pack_summon_combo_link": [("fx_hero_summon_guardian", 10), ("fx_combo_link_line", 8)],
    "pack_skill_tree_equipment_kit": [("fx_hero_skill_unlock", 9), ("fx_hero_skill_tree_core", 2)],
    "pack_inventory_ui_kit": [("fx_hero_inventory_upgrade", 9), ("fx_ui_button_tree_states", 1)],
    "pack_traps_mechanisms": [("fx_hero_trap_spike_erupt", 10), ("fx_hero_mechanism_unlock", 10)],
    "pack_chest_explore": [("fx_hero_chest_open_burst", 10), ("fx_hero_chest_radiance", 2)],
    "pack_settlement_stars_score": [("fx_hero_stage_clear", 10), ("fx_ui_panel_settlement", 0)],
    "pack_mission_reward_next_stage": [("fx_hero_reward_reveal", 9), ("fx_ui_panel_reward_popup", 0)],
    "pack_endgame_element_reactions": [("fx_hero_reaction_overload", 9), ("fx_hero_reaction_resonance", 9)],
    "pack_endgame_transition_coverage": [("fx_endgame_arena_transition", 7), ("fx_ui_panel_element_combo", 0)],
}


def _load_overview_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def run_overview(out_dir: Path, rendered: dict, workspace_root: Path | None = None) -> dict:
    """生成全部套件总览图 contact-sheet-overview.png（每套件 2 个代表帧，带套件名）。"""
    margin, gap, header_h = 24, 20, 72
    card_w, card_h = 588, 236
    cols = 2
    rows = (len(PACK_DEFS) + cols - 1) // cols
    W = margin * 2 + cols * card_w + (cols - 1) * gap
    H = header_h + rows * card_h + (rows - 1) * gap + margin
    bg = (16, 18, 24)
    img = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(img)
    f_title = _load_overview_font(24, bold=True)
    f_sub = _load_overview_font(13)
    f_name = _load_overview_font(21, bold=True)
    f_meta = _load_overview_font(12)
    f_label = _load_overview_font(10)
    accents = [(255, 154, 74), (255, 92, 118), (110, 205, 255), (160, 130, 255), (255, 205, 96), (120, 215, 160), (80, 220, 190), (190, 170, 255), (255, 170, 210), (120, 190, 255), (255, 214, 120), (100, 200, 235), (255, 130, 90), (150, 215, 200), (255, 110, 90), (220, 130, 255), (255, 170, 60), (255, 120, 180), (120, 240, 200), (230, 100, 140), (150, 240, 170), (255, 225, 140), (130, 215, 255), (205, 165, 255), (255, 185, 130), (150, 205, 255), (255, 235, 160), (180, 240, 210), (255, 120, 220), (120, 235, 255)]
    asset_total = sum(1 for rid in load_factory_recipes(out_dir) if not rid.startswith("fx_local_"))

    draw.text((margin, 14), f"PixelLoom 素材工厂 · {len(PACK_DEFS)} 大套件总览", fill=(238, 241, 247), font=f_title)
    draw.text((margin, 46), f"每套件 2 个代表帧（实际渲染） · {asset_total} 套 · 24fps / ≤6 色 / 无空帧 / 无过曝 / 无溢出", fill=(158, 166, 182), font=f_sub)
    rendered_assets = rendered.get("assets", {})
    chosen: list[dict] = []
    for i, pdef in enumerate(PACK_DEFS):
        row, col = divmod(i, cols)
        x0 = margin + col * (card_w + gap)
        y0 = header_h + row * (card_h + gap)
        accent = accents[i % len(accents)]
        draw.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=10, fill=(28, 31, 40), outline=(58, 65, 82), width=1)
        draw.rectangle([x0, y0 + 10, x0 + 4, y0 + card_h - 10], fill=accent)
        draw.text((x0 + 18, y0 + 11), pdef["name"], fill=(240, 243, 249), font=f_name)
        meta = f"{pdef['id']} · {len(pdef['assets'])} 套资产"
        draw.text((x0 + 18, y0 + 40), meta, fill=(160, 170, 188), font=f_meta)
        reps = PACK_OVERVIEW_REPS.get(pdef["id"], [])
        if not reps:
            reps = [(rid, 0) for rid in pdef["assets"][:2]]
        pack_reps = []
        for j, (rid, frame_idx) in enumerate(reps[:2]):
            info = rendered_assets.get(rid) or {}
            frames = _find_frames_for_asset(info.get("asset_dir"), out_dir)
            if not frames:
                continue
            fidx = min(max(0, int(frame_idx)), len(frames) - 1)
            fr = frames[fidx]
            col_x = x0 + 20 + j * 280
            box_x, box_y, box = col_x, y0 + 64, 136
            draw.rounded_rectangle([box_x, box_y, box_x + 156, box_y + 148], radius=6, fill=(20, 22, 29), outline=(46, 51, 64), width=1)
            im = Image.fromarray(fr, "RGBA")
            w, h = im.size
            scale = min(box // w, box // h)
            if scale < 1:
                scale = 1
            im2 = im.resize((w * scale, h * scale), Image.NEAREST) if scale > 1 else im
            # 透明底合成到深色格
            cell = Image.new("RGBA", (156, 148), (20, 22, 29, 255))
            cell.alpha_composite(im2, ((156 - im2.size[0]) // 2, (148 - im2.size[1]) // 2))
            img.paste(cell.convert("RGB"), (box_x, box_y))
            label = f"{rid} · f{fidx}"
            draw.text((col_x + 2, y0 + 216), label, fill=(176, 184, 198), font=f_label)
            pack_reps.append({"id": rid, "frame": fidx})
        chosen.append({"id": pdef["id"], "name": pdef["name"], "reps": pack_reps})

    out_path = out_dir / "contact-sheet-overview.png"
    img.save(out_path)
    result: dict[str, Any] = {"path": str(out_path), "size": [W, H], "packs": chosen}
    if workspace_root is not None:
        dst = Path(workspace_root) / "contact-sheet-overview.png"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, dst)
        result["workspace_path"] = str(dst)
    return result


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _rel_to(p: str | Path | None, root: Path) -> str:
    if not p:
        return ""
    try:
        return Path(p).resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return str(p)


def _audio_file_check(asset_dir: str, audio: list[dict]) -> list[dict]:
    import wave

    out = []
    for a in audio or []:
        rel = a.get("file", "")
        p = (Path(asset_dir) / rel) if asset_dir else Path(rel)
        item = dict(a)
        item["file_exists"] = p.exists()
        if p.exists():
            try:
                with wave.open(str(p), "rb") as wf:
                    item["wav_sample_rate"] = wf.getframerate()
                    item["wav_channels"] = wf.getnchannels()
                    item["wav_bits"] = wf.getsampwidth() * 8
                    item["wav_ok"] = wf.getframerate() == 22050 and wf.getnchannels() == 1 and wf.getsampwidth() == 2
            except Exception as exc:  # noqa: BLE001
                item["wav_ok"] = False
                item["wav_error"] = str(exc)
        out.append(item)
    return out


def run_catalog(out_dir: Path, validation: dict, rendered: dict, previews: dict) -> dict:
    factory = load_factory_recipes(out_dir)
    assets: dict[str, dict] = {}
    for rid, recipe in sorted(factory.items()):
        if rid.startswith("fx_local_"):
            continue
        metrics = validation.get("assets", {}).get(rid) or {}
        rinfo = rendered.get("assets", {}).get(rid) or {}
        hints = (recipe.get("template") or {}).get("engine_hints") or {}
        pinfo = previews.get(rid) or {}
        category = next((c["category"] for c in VFX_ASSETS if c["id"] == rid), "")
        if not category:
            category = next((c["builder"] for c in ART_ASSETS if c["id"] == rid), "")
        audio = _audio_file_check(rinfo.get("asset_dir", ""), rinfo.get("audio") or []) if recipe.get("domain") == "vfx" else []
        rec_path = (out_dir / "recipes" / f"{rid}.json")
        preview_rel = _rel_to(pinfo.get("path"), out_dir) if pinfo else ""
        rendered_dir_rel = _rel_to(rinfo.get("asset_dir"), out_dir) if rinfo else ""
        assets[rid] = {
            "id": rid,
            "name": recipe["name"],
            "domain": recipe["domain"],
            "kind": recipe["kind"],
            "category": category,
            "hero": bool(metrics.get("hero")),
            "standard": not bool(metrics.get("hero")),
            "palette": (recipe.get("slots") or {}).get("palette", {}).get("default", ""),
            "frames": metrics.get("frames", (recipe.get("template") or {}).get("timing", {}).get("frames")),
            "fps": metrics.get("fps", 24),
            "layers": metrics.get("layers", len((recipe.get("template") or {}).get("layers") or [])),
            "skill_tags": list(hints.get("skill_tags") or []),
            "use_cases": list(hints.get("use_cases") or []),
            "genre": list(hints.get("genre") or []),
            "phase": list(hints.get("phase") or []),
            "engine_hints": {k: v for k, v in hints.items() if k not in ("skill_tags", "use_cases", "genre", "phase", "audio_hints")},
            "audio_hints": hints.get("audio_hints") or {},
            "source_asset_id": hints.get("source_asset_id", ""),
            "reskin_supported": bool(hints.get("reskin_supported", False)),
            "description": recipe.get("description", ""),
            "recipe": f"recipes/{rid}.json",
            "recipe_sha256": _sha256_file(rec_path) if rec_path.exists() else "",
            "preview": preview_rel,
            "preview_frames": len(pinfo.get("frames") or []),
            "rendered_asset_id": rinfo.get("asset_id"),
            "rendered_dir": rendered_dir_rel,
            "events": metrics.get("events") or rinfo.get("events") or [],
            "act": metrics.get("act") or rinfo.get("act") or {},
            "audio": audio,
            "validation": {
                "ok": bool(metrics.get("ok")),
                "fps": metrics.get("fps"),
                "colors": metrics.get("colors"),
                "max_frame_colors": metrics.get("max_frame_colors"),
                "empty_frames": metrics.get("empty_frames", 0),
                "overexposed_ratio": metrics.get("overexposed_ratio", 0.0),
                "edge_pixels_max": metrics.get("edge_pixels_max", 0),
                "tileable": bool(metrics.get("tileable", False)),
                "seam_ratio": metrics.get("seam_ratio"),
                "warnings": metrics.get("warnings", []),
                "hero_checks": metrics.get("hero_checks"),
                "loop": bool(metrics.get("loop", False)),
                "loop_expected": bool(metrics.get("loop_expected", False)),
                "loop_seam": metrics.get("loop_seam"),
                "loop_max_adjacent": metrics.get("loop_max_adjacent"),
            },
        }

    # 套件：按使用场景/技能域组织，覆盖全部 60 套
    all_ids = set(assets)
    seen: dict[str, str] = {}
    packs = []
    for pdef in PACK_DEFS:
        ids = list(pdef["assets"])
        if not (8 <= len(ids) <= 12):
            raise RuntimeError(f"pack {pdef['id']} 资产数 {len(ids)} 不在 8-12")
        for rid in ids:
            if rid not in all_ids:
                raise RuntimeError(f"pack {pdef['id']} 引用了未知资产 {rid}")
            if rid in seen:
                raise RuntimeError(f"资产 {rid} 同时出现在 {seen[rid]} 和 {pdef['id']}")
            seen[rid] = pdef["id"]
        missing = all_ids - set(seen)
        if not missing and len(seen) == len(all_ids):
            pass
        p_assets = [assets[rid] for rid in ids]
        skill_domains = sorted({s for a in p_assets for s in a["skill_tags"]})
        coverage = {
            "skill_domains": skill_domains,
            "skill_domain_labels": {s: SKILL_LABELS.get(s, s) for s in skill_domains},
            "use_cases": sorted({u for a in p_assets for u in a["use_cases"]}),
            "genres": sorted({g for a in p_assets for g in a["genre"]}),
            "phases": sorted({ph for a in p_assets for ph in a["phase"]}),
            "vfx_count": sum(1 for a in p_assets if a["domain"] == "vfx"),
            "art_count": sum(1 for a in p_assets if a["domain"] == "art"),
            "hero_count": sum(1 for a in p_assets if a["hero"]),
            "has_hero_audio": any(a["audio"] for a in p_assets),
            "audio_hints_covered": sorted({(a["audio_hints"].get("impact_type") or "") for a in p_assets if a["audio_hints"]} - {""}),
        }
        audio_pack = {
            **pdef["audio_pack"],
            "format": "PCM 22050Hz/16bit mono WAV",
            "source": "procedural (numpy synthesized, no third-party samples)",
            "license": "MIT",
        }
        packs.append({
            "id": pdef["id"],
            "name": pdef["name"],
            "summary": pdef["summary"],
            "asset_count": len(ids),
            "assets": ids,
            "coverage": coverage,
            "audio_pack": audio_pack,
            "previews": [f"previews/{rid}.png" for rid in ids],
            "catalog_ref": f"#pack-{pdef['id']}",
        })
    if set(seen) != all_ids:
        raise RuntimeError(f"套件未覆盖全部 {len(all_ids)} 套：missing={sorted(all_ids - set(seen))}")
    local_placeholders = []
    for p in LOCAL_PLACEHOLDERS:
        rid = p["id"]
        rec = factory.get(rid, {})
        local_placeholders.append({
            "id": rid,
            "name": p["name"],
            "source_asset_id": p["source_asset_id"],
            "local_asset_slot": p["local_asset_slot"],
            "kind": p["kind"],
            "recipe": f"local_placeholders/{rid}.json",
            "usage": "通过 user_asset 槽位绑定 本地素材库素材 id（local:a_xxx）；只读引用，不复制用户原图。",
            "structural_validation": validation.get("assets", {}).get(rid, {}),
        })
    packs_doc = {
        "schema_version": 1,
        "factory_version": "asset-factory-v1",
        "generator": "pixelloom.asset_factory",
        "audio_policy": {
            "format": "PCM 22050Hz/16bit mono WAV",
            "source": "procedural (numpy synthesized, no third-party samples)",
            "license": "MIT",
            "hero_skeleton_sfx": ["cast", "impact", "tail"],
        },
        "pack_count": len(packs),
        "asset_total": len(assets),
        "packs": packs,
        "local_asset_placeholders": local_placeholders,
    }
    (out_dir / "packs.json").write_text(json.dumps(packs_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 技能域覆盖
    domain_counts = {d: 0 for d in SKILL_DOMAINS}
    domain_assets = {d: [] for d in SKILL_DOMAINS}
    for a in assets.values():
        for s in a["skill_tags"]:
            if s in domain_counts:
                domain_counts[s] += 1
                domain_assets[s].append(a["id"])
    vfx_list = [a for a in assets.values() if a["domain"] == "vfx"]
    art_list = [a for a in assets.values() if a["domain"] == "art"]
    vfx_hero_list = [a for a in vfx_list if a["hero"]]
    art_hero_list = [a for a in art_list if a["hero"]]
    hero_all = vfx_hero_list + art_hero_list
    hero_audio_ok = all(
        len([x for x in a["audio"] if x.get("id") in ("cast", "impact", "tail")]) == 3
        and all(x.get("aligned") and x.get("wav_ok") for x in a["audio"])
        for a in vfx_hero_list
    )

    lines: list[str] = []
    lines.append("# PixelLoom 素材工厂 v1 · 资产目录（ASSET-CATALOG）")
    lines.append("")
    lines.append("> 自动生成：`python -m pixelloom.asset_factory all --out pixelloom/factory_v1`。本目录为独立扩展配方，不修改 `recipes/builtin` 的核心语义与内置数量。")
    lines.append("")
    lines.append("## 1. 交付概览")
    lines.append("")
    lines.append(f"- 资产总数：**{len(assets)} 套**（B1 首批 60 套 + B2 位移 22 套 + B3 转场 22 套 + B4 天气 22 套 + B5 地形与元素地砖 22 套 + B6 Boss 一阶段 22 套 + B7 Boss 二阶段 22 套 + B8 状态主题 22 套 + B9 治疗/辅助/召唤/连携 22 套 + B10 技能树/装备/背包/物品栏 UI 22 套 + B11 场景机关/陷阱/宝箱/探索交互 22 套 + 1 条竖向连接线修复资产 + B12 关卡结算/奖励/任务完成/过渡 22 套 + B13 终局收口 20 套（10 VFX + 10 美术）+ B12 补 1 个任务完成按钮（fx_ui_button_mission_done）；VFX {len(vfx_list)} 套：{len(vfx_hero_list)} 套 hero + {len(vfx_list) - len(vfx_hero_list)} 套标准；美术 {len(art_list)} 套：{len(art_hero_list)} 套美术 hero + 图标 {sum(1 for a in art_list if a['kind']=='art.icon')} / 道具 {sum(1 for a in art_list if a['kind']=='art.prop')} / 地砖 {sum(1 for a in art_list if a['kind']=='art.tileset')} / UI {sum(1 for a in art_list if a['kind'].startswith('art.ui'))}）。")
    lines.append("- 规格门禁：全部 **24fps**、单帧与整段 **≤6 色**、**0 空帧**、**0 过曝**、**0 边缘溢出**（可平铺地砖按 tileable 接缝检查，不适用边缘溢出）；VFX 全部通过 `pixelloom check`（含确定性复渲染）。")
    loop_assets = [a for a in assets.values() if a["validation"].get("loop")]
    loop_ok = all(
        a["validation"].get("loop") == bool(a["validation"].get("loop_expected"))
        and a["validation"].get("loop_seam") is not None
        and int(a["validation"]["loop_seam"]) <= max(12, int(a["validation"].get("loop_max_adjacent") or 0) * 1.5 + 1)
        for a in loop_assets
    )
    lines.append(f"- 套件：**{len(packs)} 个**（每个 8–12 套，均含 `coverage` 与 `audio_pack`），完整覆盖 {len(assets)} 套且不重复。")
    lines.append(f"- **收口状态（B13 后最终）：{len(assets)} 套资产、{len(packs)} 个套件；10 个技能域每域均 ≥25 套（最终计数见 §2）。**")
    lines.append(f"- 循环素材：**{len(loop_assets)} 套** `loop=true`（天气/地形循环 VFX、美术 hero 与 4 帧循环道具），loop 标记与首尾无缝检查：{'通过' if loop_ok else '需检查'}（VFX 与美术统一按首尾帧差异像素 ≤ max(12px, 1.5×相邻帧最大差+1) 判定，详见 §4/§5 各行）。")
    if "fx_ui_panel_endgame_reaction" in assets:
        lines += [
            "",
            "## 终局多元素反应与覆盖补齐索引（B13）",
            "",
            "| 组 | 资产组合 | 说明 |",
            "|---|---|---|",
            "| 超载（雷+火） | `fx_hero_reaction_overload` + `fx_reaction_chain_lightning` + `fx_reaction_melt_shards` + `fx_icon_reaction_overload` + `fx_ui_panel_endgame_reaction` | 24f 多元素 hero（impact=6），雷链 20f（chain 光束 32px 不溢屏）；6 色以内通过 hot/spark/edge 角色叠出双元素 |",
            "| 超导（冰+雷） | `fx_hero_reaction_superconduct` + `fx_reaction_steam_burst` + `fx_icon_reaction_superconduct` | 24f 多元素 hero（impact=6），蒸汽爆发 20f（烟雾上浮 + 白芯闪光），覆盖 weather/status |",
            "| 共鸣（三元素） | `fx_hero_reaction_resonance` + `fx_ui_bar_reaction_gauge` + `fx_icon_reaction_resonance` + `fx_ui_panel_endgame_reaction` + `fx_hero_elements_core` | 24f 三元素 hero（impact=7）+ 6 帧循环元素核心 hero 道具；反应槽与图标/面板成套 |",
            "| 终局过渡与机动 | `fx_endgame_arena_transition` + `fx_endgame_portal_shift` + `fx_endgame_blink_dash` + `fx_endgame_guard_crack` + `fx_ui_panel_element_combo` + `fx_prop_elemental_pylon` + `fx_prop_arena_gate` + `fx_icon_endgame_route` | 场地转场 24f（impact=6）、传送门切换 22f（impact=5）、瞬步 20f（双锚点 14→50）、护盾崩解 20f（impact=4）；道具锚点沿用 origin(12,20)/base(12,22) |",
            "",
            "B13 覆盖补齐：优先补强 transition / weather / movement / status / boss 场景；多元素 hero 全部 24fps、≤6 色、0 空帧/过曝/溢出，均含 impact 与 cast/impact/tail 3 个骨架音。",
        ]

    if "fx_ui_panel_settlement" in assets:
        lines += [
            "",
            "## 结算 / 奖励 UI 成套与拼装索引（B12）",
            "",
            "| 场景组 | 资产组合 | 拼装与奖励节奏 |",
            "|---|---|---|",
            "| 关卡结算 | `fx_ui_panel_settlement` + `fx_hero_settlement_emblem` + `fx_settlement_glow_loop` + `fx_settlement_star_pop` + `fx_ui_star_filled` / `fx_ui_star_empty` + `fx_ui_bar_score` + `fx_ui_button_continue` | 面板 48×48 九宫格 12 / content_margin=6 仅文本内衬（槽位按 24px 内区）；星级图标 16×16 点亮/未点亮成对；评分条 48×16；hero 通关 6f 预备→7f `impact`→17f 收尾，标准星级弹出 2f→4f→14f |",
            "| 任务完成 | `fx_ui_panel_mission_complete` + `fx_hero_mission_complete` + `fx_mission_badge_stamp` + `fx_mission_progress_tick` + `fx_icon_mission_log` + `fx_ui_button_mission_done` + `fx_ui_button_continue` | 任务进度推进 18f（impact=3），徽章盖章 20f（impact=4），任务完成 hero 24f（impact=7）；先推进进度再盖章再弹面板 |",
            "| 奖励弹出 | `fx_ui_panel_reward_popup` + `fx_hero_reward_reveal` + `fx_reward_pop_burst` + `fx_reward_item_float_loop` + `fx_prop_reward_pedestal` + `fx_ui_button_claim_reward` | 奖励揭晓 5f 预备→6f `impact`→17f 收尾；展示台锚点 origin(12,20)/base(12,22)（`anchor_group=reward`），物品可原位叠放；悬浮循环 24f 首尾无缝 |",
            "| 下一关过渡 | `fx_next_stage_transition` + `fx_ui_button_advance` | 点击按钮后播放 22f 过渡（release=3 / impact=5），结束时切场景；与结算继续按钮（`fx_ui_button_continue`）区分使用 |",
            "",
            "奖励节奏约定：结算/任务 hero 为 6f 预备 → 7f impact → 17f 收尾；奖励揭晓为 5f → 6f → 17f；标准弹出类为 2f → 4f → 14f（重置类 2f→3f→12f）；常驻循环为 24f 首尾无缝。面板/按钮/评分条九宫格边距沿用 B10 约定（面板 12、按钮 7,5,7,5、条 6,4,6,4）。",
        ]

    if "fx_prop_chest_closed" in assets:
        lines += [
            "",
            "## 道具状态对与锚点索引（B11）",
            "",
            "| 状态对 | 资产 | 锚点 (pivot / origin / base) | 拼接与交互约定 |",
            "|---|---|---|---|",
            "| 宝箱开合 | `fx_prop_chest_closed` ↔ `fx_prop_chest_opened`（hero `fx_hero_chest_radiance`） | (12,12) / (12,20) / (12,22) | 同 canvas 24×24、同 x=4,y=5、`anchor_group=chest`；关闭/开启原位替换不移动锚点；base 点落地面格 |",
            "| 陷阱前后 | `fx_prop_trap_idle` ↔ `fx_prop_trap_triggered` | (12,12) / (12,20) / (12,22) | 同 canvas 与 x=4,y=6、`anchor_group=trap`；触发时原位替换；配合 `fx_trap_warning_loop` / `fx_trap_trigger_snap` |",
            "| 机关开关 | `fx_prop_mechanism_off` ↔ `fx_prop_mechanism_on` | (12,12) / (12,20) / (12,22) | 同 canvas 与 x=4,y=5、`anchor_group=mechanism`；配合 `fx_mechanism_switch_on/off` 同步切换 |",
            "| 可交互高亮 | `fx_prop_interact_beacon` + `fx_interact_highlight_ring` + `fx_ui_button_interact` | prop (12,12)/(12,20)/(12,22) | `anchor_group=interact, state=active`；高亮环 VFX 以 prop origin 为中心叠加；面板 `fx_ui_panel_explore_prompt` 与 `fx_icon_explore_map` 配套 |",
            "",
            "所有 B11 状态对道具在 `engine_hints` 写入 `prop_anchor=base`、`anchor_group`、`state`、`pair_asset`；同组锚点与 x/y 完全一致（已自动核对）。",
        ]

    if "fx_ui_button_tree_states" in assets:
        lines += [
            "",
            "## UI 九宫格与拼装索引（B10）",
            "",
            "| 资产 | 尺寸 | 九宫格边距 (L,T,R,B) | content_margin | 拼装 / 状态说明 |",
            "|---|---|---|---|---|",
            "| `fx_ui_panel_skill_tree` / `fx_ui_panel_equipment` / `fx_ui_panel_inventory` | 48×48 | 12,12,12,12 | 6 | 面板九宫格可拉伸；分别配套技能树核心 / 装备剑徽 / 背包箱徽图标 |",
            "| `fx_ui_button_tree_states` | 32×16×4f | 7,5,7,5 | 4 | 四态条：帧 0 normal / 1 hover / 2 pressed / 3 disabled；映射写入 `engine_hints.state_frames` |",
            "| `fx_ui_slot_skill_node` | 16×16 | 4,4,4,4 | 3 | 技能树节点槽，九宫格拉伸，可直接拼接；星形标记 |",
            "| `fx_ui_slot_equipment` | 16×16 | 4,4,4,4 | 3 | 装备槽，九宫格拉伸；2px 高亮边 + 宝石标记 |",
            "| `fx_ui_slot_inventory` | 16×16 | 4,4,4,4 | 3 | 背包格，九宫格拉伸；四角格点，可与背包面板拼成网格 |",
            "| `fx_ui_link_skill_h` | 16×8 | 4,2,4,2 | 2 | 横向技能树连接线，沿 X 九宫格拉伸直连节点 |",
            "| `fx_ui_link_skill_v` | 8×16 | 2,4,2,4 | 2 | 竖向技能树连接线，沿 Y 九宫格拉伸；与横向边距旋转一致（左右 2、上下 4），横/竖可混拼 |",
            "| `fx_ui_bar_skill_points` | 48×16 | 6,4,6,4 | 2 | 技能点进度条，九宫格拉伸；3 道刻度线，与 Boss 施法条 / 减益叠层条区分 |",
            "| `fx_hero_skill_tree_core` / `fx_icon_gear_blade` / `fx_icon_bag_chest` | 24×24(hero) / 16×16 | - | 2 | 三套面板配套图标：技能树核心（6 帧循环）、装备、背包 |",
            "",
            "按钮四态条帧映射：`normal=0, hover=1, pressed=2, disabled=3`；所有面板/条/槽位/按钮/连接线的九宫格边距写入 `art.nine_slice`，其中 B10 新增按钮/槽位/连接线/技能点条同时写入 `engine_hints.nine_slice_margins`。",
            "注意：面板的 `content_margin=6` 是 **文本内衬**（正文留白），不是槽位布局边距；技能树节点/装备/背包槽位请按面板 24px 内区（48−2×12）计算，槽位本体 16×16（内区 10px、content_margin=3）。横向/竖向连接线为 `fx_ui_link_skill_h`（16×8，L4/T2/R4/B2）与 `fx_ui_link_skill_v`（8×16，L2/T4/R2/B4）两种。",
        ]

    if "fx_hero_heal_bloom" in assets:
        lines += [
            "",
            "## 层级与归属索引（B9）",
            "",
            "B9 全部 VFX 在 `engine_hints.ownership` 标记为 `ally`，并在 `tags` 中带 `ally`；B9 美术 12 套同步补齐 `engine_hints.ownership`：治疗/辅助/召唤/信标（`fx_hero_ally_beacon`、`fx_icon_heal_sprout`、`fx_icon_support_bell`、`fx_icon_summon_sigil`、`fx_prop_heal_fountain`、`fx_prop_support_banner`、`fx_prop_summon_altar`、`fx_ui_panel_party_support`、`fx_ui_bar_summon_duration`）为 `ally`，连携图标/道具/按钮（`fx_icon_combo_chain`、`fx_prop_combo_totem`、`fx_ui_button_combo_skill`）及其余美术（B1–B8、B10）默认 `neutral`；色板限定为 `gale_jade`（治疗/治疗光环）、`holy_gold`（增益光环/辅助）与 `frost_azure`（友方召唤）、`volt_cyan`（连携连线），不使用敌方常用的 `void_crimson` / `neon_magenta` / `arcane_violet`。",
            "",
            "| 类别 | 资产 | 色板 | 层级 / 时机 | 归属与防混淆 |",
            "|---|---|---|---|---|",
            "| 治疗光效 | `fx_hero_heal_bloom` / `fx_support_heal_tick` / `fx_support_heal_aura` | gale_jade | 角色脚下光环 + 上升微粒，位于角色下层/同层柔和叠加 | ownership=ally，绿色系不与敌方红紫技能混淆 |",
            "| 增益光环 | `fx_hero_support_chorus` / `fx_support_buff_aura` | holy_gold | 角色外环光环 + 上升光点，叠加在角色外圈 | ownership=ally，暖金辅助色，不抢治疗绿 |",
            "| 召唤物：出现 | `fx_summon_appear_circle` / `fx_hero_summon_guardian`（前段） | frost_azure | 地面法阵 → impact 闪光登场，前摇明确 | ownership=ally；与 B6 敌方召唤（arcane_violet）区分 |",
            "| 召唤物：存在 | `fx_summon_presence_loop`（+ `fx_hero_summon_guardian` 中段脉冲） | frost_azure | 常驻脚下光环，`loop=true` 首尾 0 接缝 | ownership=ally；独立资产，不混入敌方领域 |",
            "| 召唤物：消失 | `fx_summon_dismiss`（+ `fx_hero_summon_guardian` 尾段） | frost_azure | 收缩环 + 上升消散微粒，明确退场 | ownership=ally；与出现资产成对使用 |",
            "| 连携连接线 | `fx_combo_link_line` + `fx_ui_button_combo_skill` | volt_cyan | 双友方锚点 origin→target 连线，光束只连接友方 | ownership=ally；电青连线与敌方光束（neon_magenta）区分 |",
        ]

    if "fx_icon_shield_ward" in assets:
        lines += [
            "",
            "## 状态图标辨识索引（B8）",
            "",
            "| 状态 | 图标资产 | 色板 | 辨识要点 |",
            "|---|---|---|---|",
            "| 护盾 shield | `fx_icon_shield_ward` | arcane_violet | 盾形+紫罗兰，与冰蓝减速区分 |",
            "| 复活 revive | `fx_icon_revive_ember` | holy_gold | 心形+圣金，与橙红灼烧区分 |",
            "| 吸血 lifesteal | `fx_icon_lifesteal_fang` | void_crimson | 剑刃+暗红，与金红灼烧区分 |",
            "| 眩晕 stun | `fx_icon_stun_spiral` | volt_cyan | 星形主体 + 右上角 `Z` 眩晕标签，电青唯一高亮 |",
            "| 减速 slow | `fx_icon_slow_frost` | frost_azure | 霜靴+冰蓝，与紫罗兰护盾区分 |",
            "| 灼烧 burn | `fx_icon_burn_flame` | fire_ember | 火晶+橙红，与暗红吸血区分 |",
            "| 减益叠层 | `fx_ui_bar_debuff_stack` | neon_magenta | 洋红独立叠层条，与 Boss 施法条（void_crimson 暗红）像素级区分 |",
            "| 净化消散 | `fx_ui_button_cleanse` + `fx_status_cleanse_expire` | frost_azure | 净化按钮与消散 VFX 同色系 |",
            "",
            "状态 VFX 阶段口径：施加类（`fx_status_*_apply`）走 windup/release/impact/fade；持续类（`fx_status_*_loop`）`loop=true` 且首尾接缝为 0；消失类（`fx_status_cleanse_expire`）单独标识到期/驱散。",
        ]

    tileset_list = [a for a in art_list if a["kind"] == "art.tileset"]
    tile_seams = [float(a["validation"].get("seam_ratio") or 0) for a in tileset_list]
    tile_ok = all(a["frames"] == 16 for a in tileset_list) and all(s <= 0.08 for s in tile_seams)
    lines.append(f"- 地砖：**{len(tileset_list)} 套**均为 16 帧 bitmask4 autotile 图集，tileable 接缝 ≤0.08（实测最大 {max(tile_seams) if tile_seams else 0}）：{'通过' if tile_ok else '需检查'}；地砖为图集不按时间循环，`timing.loop=false`（循环类 VFX/动画才置 `loop=true`）。")
    lines.append(f"- 音频：所有 VFX 渲染产物自带 3 个程序合成骨架音（cast/impact/tail，22050Hz/16bit/单声道，峰值对齐事件帧 ≤16ms）；{len(vfx_hero_list)} 套 VFX hero 对齐信息见 §3，校验结果：{'通过' if hero_audio_ok else '需检查'}（美术 hero 不音频，随套件音频由 `audio_pack` 建议覆盖）。")
    lines.append("- 用户素材：另附 3 个 `local_asset` 占位配方（见 §6），只读引用 本地素材库素材 `local:a_xxx`，不复制用户原图。")
    lines.append(f"- 总览预览：`contact-sheet-overview.png`（{len(packs)} 个套件 × 2 个代表帧，带套件名；同文件也放在工作区根目录）。")
    lines.append(f"- 默认加载：`python -m pixelloom.asset_factory install` 可将 {len(assets)} 套安装到 `pixelloom/recipes/builtin/`（不覆盖同名旧配方，冲突报错），安装后 `list_recipes`/`compose_effect` 默认可直接看到 {len(assets)} 套。")
    lines.append("- 每个资产含元数据：`skill_tags` / `use_cases` / `genre` / `phase` / `engine_hints` / `audio_hints`（VFX）/ `source_asset_id`，写入配方 `template.engine_hints` 并同步汇总到 `manifest.json`。")
    lines.append("")
    lines.append("### 目录结构")
    lines.append("")
    lines.append("```")
    lines.append("factory_v1/")
    lines.append(f"├── recipes/                  # {len(assets)} 套配方 JSON（VFX {len(vfx_list)} + 美术 {len(art_list)}）")
    lines.append("├── local_placeholders/       # 3 个 local_asset 占位配方")
    lines.append(f"├── contact-sheet-overview.png # {len(packs)} 套件总览（每套件 2 个代表帧，带套件名）")
    lines.append(f"├── previews/                 # {len(assets)} 张 contact sheet（每张 4–8 帧）")
    lines.append("├── rendered/                 # 渲染产物（frames/spritesheet/metadata/audio/LICENSE 等）")
    lines.append("├── ASSET-CATALOG.md          # 本目录")
    lines.append(f"├── packs.json                # {len(packs)} 个套件（含 coverage / audio_pack）")
    lines.append("├── manifest.json             # 全量元数据与校验结果")
    lines.append("├── validation-report.json    # 质量门禁明细")
    lines.append("└── render-report.json        # 渲染与音频对齐明细")
    lines.append("```")
    lines.append("")
    lines.append("## 2. 技能域与使用场景覆盖（10 域）")
    lines.append("")
    lines.append("| 技能域 | 中文 | 资产数 | 代表资产 |")
    lines.append("|---|---|---:|---|")
    for d in SKILL_DOMAINS:
        reps = ", ".join(f"`{x}`" for x in domain_assets[d][:4])
        lines.append(f"| `{d}` | {SKILL_LABELS[d]} | {domain_counts[d]} | {reps} |")
    lines.append("")
    lines.append(f"## 3. Hero 资产（手工关键帧 / 多帧 stencil · {len(hero_all)} 套 = VFX {len(vfx_hero_list)} + 美术 {len(art_hero_list)}）")
    lines.append("")
    lines.append("Hero 标准：VFX hero 手工编排图层与 opacity 关键帧、≥3 视觉层、16–24 帧、统一含 `windup / release / impact / fade_start`（`hit_frames` 非空；治疗类 `impact` 为柔和脉冲帧）、含预备与收尾，全部 24fps；美术 hero 为手工多帧 stencil（≥4 帧循环、≥3 层/帧）。")
    lines.append("")
    lines.append("| 资产 | 名称 | 域/类别 | 帧数 | 层数 | 色数 | windup / recovery | 关键帧/多帧 |")
    lines.append("|---|---|---|---:|---:|---:|---|---|")
    for a in hero_all:
        act = a.get("act") or {}
        hc = a.get("validation", {}).get("hero_checks") or {}
        kf = "是" if (hc.get("has_keyframes") or hc.get("multi_frame")) else "否"
        kind_label = a["category"]
        timing = f"{act.get('windup_frames', '-')}f / {act.get('recovery_frames', '-')}f" if a["domain"] == "vfx" else f"多帧循环 {a['frames']}f"
        lines.append(f"| [`{a['id']}`](recipes/{a['id']}.json) | {a['name']} | {a['domain']}/{kind_label} | {a['frames']} | {a['layers']} | {a['validation']['max_frame_colors']} | {timing} | {kf} |")
    lines.append("")
    lines.append("### Hero 骨架音事件帧与对齐（cast / impact / tail）")
    lines.append("")
    lines.append("| 资产 | 音效 | 事件 | 事件帧 | 事件时间(ms) | 峰值偏移(ms) | 对齐≤16ms | WAV 校验 | 文件 |")
    lines.append("|---|---|---|---:|---:|---:|---|---|---|")
    for a in vfx_hero_list:
        for cue in a["audio"]:
            rel = cue.get("file", "")
            lines.append(
                f"| `{a['id']}` | {cue.get('id')} | {cue.get('event')} | {cue.get('frame')} | {cue.get('event_time_ms')} | {cue.get('peak_offset_ms')} | "
                f"{'是' if cue.get('aligned') else '否'} | {'22050Hz/16bit 通过' if cue.get('wav_ok') else '失败'} | `{a.get('rendered_dir','')}/{rel}` |"
            )
    lines.append("")
    lines.append("> 音频由 `pixelloom/audio` 程序合成（无第三方采样），随资产/套件授权可商用；`cast` 对齐 release/tick，`impact` 对齐 impact，`tail` 对齐 fade_start。")
    lines.append("")
    vfx_cats = list(dict.fromkeys(a["category"] for a in vfx_list))
    lines.append(f"## 4. VFX 资产（{len(vfx_list)} 套 · {len(vfx_cats)} 类）")
    lines.append("")
    lines.append("| 类别 | 资产 | 名称 | 类型 | 色板 | 帧数 | 层数 | 色数 | use_cases | skill_tags | audio_hints | 预览 |")
    lines.append("|---|---|---|---|---|---:|---:|---:|---|---|---|---|")
    for cat in vfx_cats:
        for a in [x for x in vfx_list if x["category"] == cat]:
            kind_label = "hero" if a["hero"] else ("标准·loop" if a["validation"].get("loop") else "标准")
            ah = a.get("audio_hints") or {}
            ah_s = f"{ah.get('impact_type','')}/{ah.get('freq_bias','')}/{ah.get('duration_ms','')}ms/{'loop' if ah.get('loop') else 'oneshot'}"
            lines.append(
                f"| {cat} | [`{a['id']}`](recipes/{a['id']}.json) | {a['name']} | {kind_label} | `{a['palette']}` | {a['frames']} | {a['layers']} | {a['validation']['max_frame_colors']} | "
                f"{'; '.join(a['use_cases'])} | {', '.join(a['skill_tags'])} | {ah_s} | [png]({a['preview']}) |"
            )
    lines.append("")
    lines.append(f"## 5. 美术资产（{len(art_list)} 套 · 图标 / 道具 / 地砖 / UI）")
    lines.append("")
    lines.append("| 类型 | 资产 | 名称 | 色板 | 帧数 | 色数 | use_cases | skill_tags | 校验 | 预览 |")
    lines.append("|---|---|---|---|---:|---:|---|---|---|---|")
    for group, kinds in [("图标 icon", ["art.icon"]), ("道具 prop（含 hero）", ["art.prop"]), ("地砖 tileset", ["art.tileset"]), ("UI", ["art.ui_panel", "art.ui_button", "art.ui_bar", "art.ui_cursor"])]:
        for a in [x for x in art_list if x["kind"] in kinds]:
            val = a["validation"]
            q = f"24fps · {val['max_frame_colors']}色 · 0空帧 · 0过曝 · " + (
                "tileable 接缝 " + str(val.get("seam_ratio")) if val.get("tileable")
                else ("0边缘溢出" + (f" · loop接缝 {val.get('loop_seam')}px" if val.get("loop") else ""))
            )
            lines.append(
                f"| {group} | [`{a['id']}`](recipes/{a['id']}.json) | {a['name']} | `{a['palette']}` | {a['frames']} | {val['max_frame_colors']} | "
                f"{'; '.join(a['use_cases'])} | {', '.join(a['skill_tags'])} | {q} | [png]({a['preview']}) |"
            )
    lines.append("")
    lines.append("## 6. 本地素材库用户素材占位（local_asset / source_asset_id）")
    lines.append("")
    lines.append(f"以下 3 个占位配方不复制用户原图，仅通过 `local_asset` 只读引用 本地素材库素材；需绑定 `user_asset`（`local:a_xxx`）后渲染。{len(assets)} 套可验收资产不依赖用户素材。")
    lines.append("")
    lines.append("| 占位配方 | 名称 | source_asset_id | 槽位 | 结构校验 | 配方 |")
    lines.append("|---|---|---|---|---|---|")
    for p in local_placeholders:
        sv = p["structural_validation"]
        lines.append(f"| `{p['id']}` | {p['name']} | `{p['source_asset_id']}` | `{p['local_asset_slot']}` | {'通过' if sv.get('ok') else '失败'} | [json]({p['recipe']}) |")
    lines.append("")
    lines.append("可换肤说明：所有 VFX/美术资产的 `engine_hints` 均带 `source_asset_id`（空字符串表示程序化生成）与 `reskin_supported` 标记；需要叠加用户素材时优先使用上述 `local_asset` 占位或扩展少量本地引用。")
    lines.append("")
    lines.append("## 7. 套件（packs.json）")
    lines.append("")
    lines.append("| 套件 | 名称 | 资产数 | 覆盖技能域 | 代表场景 | 音频建议 |")
    lines.append("|---|---|---:|---|---|---|")
    for p in packs:
        cov = p["coverage"]
        lines.append(
            f"| `{p['id']}` | {p['name']} | {p['asset_count']} | {', '.join(cov['skill_domains'])} | "
            f"{'; '.join(cov['use_cases'][:5])} | {p['audio_pack']['summary']} |"
        )
    lines.append("")
    for p in packs:
        lines.append(f"### <a id=\"pack-{p['id']}\"></a>`{p['id']}` · {p['name']}")
        lines.append("")
        lines.append(f"- 资产数：**{p['asset_count']}**")
        lines.append(f"- 资产（{p['asset_count']}）：" + ", ".join(f"`{x}`" for x in p["assets"]))
        lines.append(f"- `coverage`：技能域 {', '.join(p['coverage']['skill_domains'])}；场景 {', '.join(p['coverage']['use_cases'])}")
        lines.append(f"- `audio_pack`：`{p['audio_pack']['suggested_id']}` — {p['audio_pack']['summary']}")
        lines.append("")
    lines.append("## 8. 复现与验证")
    lines.append("")
    lines.append("```bash")
    lines.append("# 仅生成配方 + 校验 + 目录/套件/预览（不写渲染产物）")
    lines.append("python -m pixelloom.asset_factory build  --out pixelloom/factory_v1")
    lines.append("python -m pixelloom.asset_factory verify --out pixelloom/factory_v1")
    lines.append("")
    lines.append("# 安装到默认内置配方目录（不覆盖同名旧配方；同 id 内容不同会整批报错不写入；可重复执行幂等）")
    lines.append("python -m pixelloom.asset_factory install --out pixelloom/factory_v1")
    lines.append("")
    lines.append("# 使用现有 CLI 对扩展配方跑 check / render（通过环境变量指向工厂配方目录；安装后可省略前缀）")
    lines.append("PIXELLOOM_RECIPE_DIR=pixelloom/factory_v1/recipes python -m pixelloom check fx_hero_fire_nova fx_hero_boss_quake")
    lines.append("PIXELLOOM_RECIPE_DIR=pixelloom/factory_v1/recipes python -m pixelloom render --recipe fx_hero_fire_nova --out output/factory_check")
    lines.append("")
    lines.append("# 一键全流程（生成 + 校验 + 渲染 + 预览 + 目录 + 套件 + zip）")
    lines.append("python -m pixelloom.asset_factory all --out pixelloom/factory_v1")
    lines.append("```")
    lines.append("")
    lines.append("说明：check 使用既有 `pixelloom/check.py` 的质量口径；美术资产复用 `render_art_with_meta` 并额外执行同一套帧/色数/过曝/边缘/接缝门禁。`phase` 取值限定 `windup / impact / fade / loop`；单帧美术与可平铺地砖按常驻循环展示记为 `loop`。")
    lines.append("")
    (out_dir / "ASSET-CATALOG.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "factory_version": "asset-factory-v1",
        "generator": "pixelloom.asset_factory",
        "engine_version": ENGINE_VERSION,
        "pixelloom_version": __version__,
        "counts": {
            "total": len(assets),
            "vfx": len(vfx_list),
            "vfx_hero": len(vfx_hero_list),
            "vfx_standard": len(vfx_list) - len(vfx_hero_list),
            "art": len(art_list),
            "art_hero": len(art_hero_list),
            "hero_total": len(hero_all),
            "icons": sum(1 for a in art_list if a["kind"] == "art.icon"),
            "props": sum(1 for a in art_list if a["kind"] == "art.prop"),
            "tilesets": sum(1 for a in art_list if a["kind"] == "art.tileset"),
            "ui": sum(1 for a in art_list if a["kind"].startswith("art.ui")),
            "packs": len(packs),
            "local_placeholders": len(local_placeholders),
        },
        "skill_domains": {d: {"label": SKILL_LABELS[d], "count": domain_counts[d], "assets": domain_assets[d]} for d in SKILL_DOMAINS},
        "quality": {
            "all_24fps": all(a["validation"]["fps"] == 24 for a in assets.values()),
            "all_colors_le_6": all(a["validation"]["max_frame_colors"] <= 6 and a["validation"]["colors"] <= 6 for a in assets.values()),
            "all_no_empty": all(a["validation"]["empty_frames"] == 0 for a in assets.values()),
            "all_no_overexposed": all(a["validation"]["overexposed_ratio"] == 0 for a in assets.values()),
            "all_no_edge": all(a["validation"]["edge_pixels_max"] == 0 for a in assets.values() if not a["validation"].get("tileable")),
            "tilesets_tileable": all(a["validation"].get("tileable") and (a["validation"].get("seam_ratio") or 0) <= 0.08 for a in art_list if a["kind"] == "art.tileset"),
            "tilesets_16f_autotile": all(a["frames"] == 16 for a in art_list if a["kind"] == "art.tileset"),
            "all_check_ok": all(a["validation"]["ok"] for a in assets.values()),
            "loop_assets": len([a for a in assets.values() if a["validation"].get("loop")]),
            "loop_flags_ok": all(a["validation"].get("loop") == bool(a["validation"].get("loop_expected")) for a in assets.values()),
            "loop_seam_ok": all(
                (not a["validation"].get("loop")) or (
                    a["validation"].get("loop_seam") is not None
                    and int(a["validation"]["loop_seam"]) <= max(12, int(a["validation"].get("loop_max_adjacent") or 0) * 1.5 + 1)
                )
                for a in assets.values()
            ),
            "hero_audio_ok": hero_audio_ok,
            "hero_vfx_count": len(vfx_hero_list),
            "hero_art_count": len(art_hero_list),
            "hero_count": len(hero_all),
        },
        "packs": [{"id": p["id"], "name": p["name"], "asset_count": p["asset_count"], "coverage": p["coverage"], "audio_pack": p["audio_pack"]} for p in packs],
        "local_asset_placeholders": local_placeholders,
        "assets": list(assets.values()),
        "files": {
            "catalog": "ASSET-CATALOG.md",
            "packs": "packs.json",
            "validation_report": "validation-report.json",
            "render_report": "render-report.json",
            "recipes_dir": "recipes",
            "previews_dir": "previews",
            "rendered_dir": "rendered",
        },
        "baseline": {
            "repo": "PixelLoom",
            "branch": "main",
            "note": "工厂配方目录独立于 recipes/builtin；通过 PIXELLOOM_RECIPE_DIR 加载，不改变内置配方数量与语义。",
        },
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "packs": len(packs), "assets": len(assets), "manifest": manifest}


def run_zip(out_dir: Path, shared_dir: Path | None = None, workspace_zip: Path | None = None) -> dict:
    target_dir = shared_dir or (out_dir.parent / "dist")
    target_dir.mkdir(parents=True, exist_ok=True)
    zip_path = target_dir / "asset-factory-v1.zip"
    if zip_path.exists():
        zip_path.unlink()
    skip_parts = {".factory_home", "__pycache__", ".pixelloom"}
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(out_dir.rglob("*")):
            if not p.is_file():
                continue
            if any(part in skip_parts for part in p.relative_to(out_dir).parts):
                continue
            if p.name == "zip-report.json":
                continue
            zf.write(p, f"asset-factory-v1/{p.relative_to(out_dir).as_posix()}")
        script = PKG_DIR / "asset_factory.py"
        zf.write(script, "asset-factory-v1/scripts/asset_factory.py")
    sha = _sha256_file(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        n_files = len(zf.namelist())
    report: dict[str, Any] = {"ok": True, "zip": "asset-factory-v1.zip", "sha256": sha, "bytes": zip_path.stat().st_size, "files": n_files}
    if workspace_zip is not None:
        dst = Path(workspace_zip)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(zip_path, dst)
        report["workspace_zip"] = "asset-factory-v1.zip"
        report["workspace_sha256"] = _sha256_file(dst)
    (out_dir / "zip-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def run_build(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    built = build_recipes(out_dir, write=True)
    return {"ok": True, "written": len(built["vfx"]) + len(built["art"]), "vfx": len(built["vfx"]), "art": len(built["art"]), "local": len(built["local"])}


def run_all(out_dir: Path, shared_dir: Path | None = None, workspace_zip: Path | None = None, workspace_root: Path | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    build_info = run_build(out_dir)
    validation = run_verify(out_dir)
    if not validation.get("ok"):
        return {"ok": False, "stage": "verify", "build": build_info, "validation": validation}
    rendered = run_render(out_dir)
    if not rendered.get("ok"):
        return {"ok": False, "stage": "render", "build": build_info, "validation": validation, "render": rendered}
    previews = run_previews(out_dir, validation, rendered)
    catalog = run_catalog(out_dir, validation, rendered, previews)
    overview = run_overview(out_dir, rendered, workspace_root if workspace_root is not None else PKG_DIR.parent)
    zip_info = run_zip(out_dir, shared_dir, workspace_zip)
    home = out_dir / ".factory_home"
    if home.exists():
        shutil.rmtree(home)
    return {
        "ok": True,
        "build": build_info,
        "verify": {"ok": validation["ok"], "verified": validation["verified"], "placeholders": validation["placeholders"], "failures": validation["failures"]},
        "render": {"ok": rendered["ok"], "rendered": rendered["rendered"], "errors": rendered["errors"]},
        "previews": len(previews),
        "overview": overview,
        "packs": catalog["packs"],
        "assets": catalog["assets"],
        "quality": catalog["manifest"]["quality"],
        "zip": zip_info,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PixelLoom 素材工厂 v1")
    ap.add_argument("command", choices=["build", "verify", "render", "catalog", "overview", "install", "zip", "all"], nargs="?", default="all")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="工厂输出目录（默认 pixelloom/factory_v1）")
    ap.add_argument("--shared", default="", help="zip 目标共享目录（可选）")
    ap.add_argument("--workspace-zip", default="", help="zip 复制到工作区的目标路径（可选）")
    ap.add_argument("--builtin", default="", help="install 目标内置配方目录（默认 pixelloom/recipes/builtin）")
    args = ap.parse_args(argv)
    out_dir = Path(args.out).resolve()
    shared = Path(args.shared).resolve() if args.shared else None
    ws_zip = Path(args.workspace_zip).resolve() if args.workspace_zip else None
    cmd = args.command
    if cmd == "build":
        res = run_build(out_dir)
    elif cmd == "verify":
        res = run_verify(out_dir)
    elif cmd == "render":
        res = run_render(out_dir)
    elif cmd == "zip":
        res = run_zip(out_dir, shared, ws_zip)
    elif cmd == "install":
        builtin = Path(args.builtin).resolve() if args.builtin else None
        res = install_recipes(out_dir, builtin)
    elif cmd == "overview":
        rendered = json.loads((out_dir / "render-report.json").read_text(encoding="utf-8"))
        res = run_overview(out_dir, rendered, PKG_DIR.parent)
    elif cmd == "catalog":
        validation = json.loads((out_dir / "validation-report.json").read_text(encoding="utf-8"))
        rendered = json.loads((out_dir / "render-report.json").read_text(encoding="utf-8"))
        previews = {rid: {"path": str(out_dir / "previews" / f"{rid}.png"), "frames": []} for rid in validation.get("assets", {}) if (out_dir / "previews" / f"{rid}.png").exists()}
        res = run_catalog(out_dir, validation, rendered, previews)
    else:
        res = run_all(out_dir, shared, ws_zip)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())



