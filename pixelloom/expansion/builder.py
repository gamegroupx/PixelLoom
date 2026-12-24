"""候选矩阵生成器：从 (type × family × element × style × genre × hero) 生成候选，
可扩展到 3,240 全量（VFX 1,500 含挂载、美术 1,740、300 套件、600 hero）。

试点模式：112 个核心候选 + 14 个近似重复变体 + 15 个边界压力候选 = 141 候选，
经质量/去重门禁后交付 100 个唯一资产。
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any

from . import FULL_SCALE_TARGET
from .builders_art import (
    BACKDROP_IDS,
    BUTTON_LABELS,
    FAMILY_STENCILS,
    P2_CURSOR_STENCILS,
    STAGE_BACKDROPS,
    STAGE_BUTTON_LABELS,
    STAGE_CURSOR_STENCILS,
    STAGE_FAMILY_STENCILS,
    STAGE_UI_LAYOUTS,
    UI_LAYOUTS,
    build_art_spec,
    build_art_spec_p2,
)
from .builders_overlay import build_overlay_spec
from .builders_vfx import build_vfx_spec
from .taxonomy import (
    ART_FAMILIES,
    ART_FAMILY_IDS,
    ELEMENTS,
    FAMILIES,
    FAMILY_ELEMENTS,
    GENRE_IDS,
    GENRES,
    OVERLAY_FAMILIES,
    OVERLAY_FAMILY_IDS,
    STYLES,
    STYLE_IDS,
    VFX_FAMILIES,
    VFX_FAMILY_IDS,
    default_attach_mode,
    default_target,
    palette_for_element,
)

CORE_VFX = 52
CORE_ART = 32
CORE_OVERLAY = 28
NEAR_DUP_N = 14
STRESS_N = 15

# P2：约 610 候选 → 过滤后 500 套唯一资产（含 P1 100 套，原 core/near/stress 保持不变）
P2_TOTAL = 500
P2_CANDIDATE_TARGET = 610
P2_QUOTAS = {"vfx": 220, "overlay": 120, "art": 160}
P2_NEW_VFX = 190
P2_NEW_OVERLAY = 105
P2_NEW_ART = 150
P2_NEAR_N = 20
P2_STRESS_N = 4
NEW_OVERLAY_FAMILIES = ("ui_panel_open", "ui_cooldown_radial", "border_ornate", "screen_chromatic", "screen_dissolve")

# P3：约 1,760 候选 → 1,500 套（vfx 700 + overlay 180 + art 620；VFX 含挂载共 880）
P3_TOTAL = 1500
P3_CANDIDATE_TARGET = 1760
P3_QUOTAS = {"vfx": 700, "overlay": 180, "art": 620}
P3_NEW_VFX = 520
P3_NEW_OVERLAY = 70
P3_NEW_ART = 530
P3_NEAR_N = 24
P3_STRESS_N = 6

# P4：约 3,980 候选 → 3,240 套（vfx 1,200 + overlay 300 + art 1,740；VFX 含挂载共 1,500、美术 1,740）
P4_TOTAL = 3240
P4_CANDIDATE_TARGET = 3980
P4_QUOTAS = {"vfx": 1200, "overlay": 300, "art": 1740}
P4_NEW_VFX = 620
P4_NEW_OVERLAY = 150
P4_NEW_ART = 1420
P4_NEAR_N = 24
P4_STRESS_N = 6

STAGE_LETTER = {"p3": "c", "p4": "d"}
STAGE_QUOTAS = {"p2": P2_QUOTAS, "p3": P3_QUOTAS, "p4": P4_QUOTAS}
STAGE_TOTALS = {"p2": P2_TOTAL, "p3": P3_TOTAL, "p4": P4_TOTAL}
STAGE_CANDIDATE_TARGETS = {"p2": P2_CANDIDATE_TARGET, "p3": P3_CANDIDATE_TARGET, "p4": P4_CANDIDATE_TARGET}


def _seed_for(cid: str) -> int:
    return int.from_bytes(hashlib.sha256(cid.encode("utf-8")).digest()[:4], "little") & 0x7FFFFFFF


def _style_for(idx: int) -> str:
    return STYLE_IDS[idx % len(STYLE_IDS)]


def _genres_for(family_idx: int, variant: int) -> list[str]:
    g1 = GENRE_IDS[(family_idx * 5 + variant * 3) % len(GENRE_IDS)]
    g2 = GENRE_IDS[(family_idx * 5 + variant * 3 + 5) % len(GENRE_IDS)]
    return [g1, g2] if g2 != g1 else [g1]


def _make_candidate(
    *,
    cid: str,
    domain: str,
    family: str,
    element: str,
    genres: list[str],
    style: str,
    hero: bool,
    width: int,
    frames: int,
    fps: float,
    variant: int,
    pool: str,
    extra: dict | None = None,
) -> dict:
    meta_f = FAMILIES[family]
    e = ELEMENTS[element]
    palette = palette_for_element(element)
    zh_suffix = ["", "·II", "·III", "·IV", "·V"][variant % 5]
    title = f"{meta_f['zh']}·{e['zh']}{zh_suffix}"
    if domain == "art":
        cid = cid  # 已是 fxv2_art_ / fxvt_art_
    if hero:
        title = f"Hero {title}"
    synonyms = [
        family, meta_f["zh"], element, e["zh"], domain, *genres,
        *[GENRES[g] for g in genres if g in GENRES],
        *meta_f.get("slots", []), style,
    ]
    if domain == "overlay":
        tgt = default_target(family)
        attach = default_attach_mode(family)
        synonyms += [tgt, attach]
    else:
        tgt = default_target(family)
        attach = default_attach_mode(family)
    cand: dict[str, Any] = {
        "id": cid,
        "name": cid,
        "title": title,
        "type": "overlay" if domain == "overlay" else ("art" if domain == "art" else "vfx"),
        "domain": domain,
        "kind": meta_f["kind"],
        "family": family,
        "effect_family": family,
        "element": element,
        "palette": palette,
        "style": style,
        "genres": genres,
        "hero": bool(hero),
        "width": int(width),
        "height": int(width),
        "frames": int(frames),
        "fps": float(fps),
        "seed": _seed_for(cid),
        "variant": int(variant),
        "target": tgt,
        "attach_mode": attach,
        "blend_mode": meta_f.get("blend", "normal"),
        "compatible_slots": list(meta_f.get("slots", ["primary"])),
        "synonyms": list(dict.fromkeys(synonyms)),
        "pool": pool,
        "created_by": "pixelloom-expansion-v2",
    }
    if extra:
        cand.update(extra)
    return cand


def _vfx_core() -> list[dict]:
    # 18 族：前 16 族各 3 候选，后 2 族各 2 候选 = 52
    counts = [3] * 16 + [2] * 2
    hero_families = {"explosion": 128, "fire": 96, "lightning": 128, "void": 128, "laser": 96, "boss_telegraph": 128, "shockwave": 96, "heal": 96}
    frame_cycle = [16, 18, 20, 22, 24]
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(VFX_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("fire",))
        for v in range(counts[fi]):
            seq += 1
            elem = elems[(v + fi) % len(elems)]
            hero = fam in hero_families and v == 0
            width = hero_families.get(fam, 64) if hero else 64
            frames = (20 + (seq % 2) * 2) if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
            cid = f"fxv2_{fam}_{elem}_{seq:02d}"
            if hero:
                cid = f"fxv2_hero_{fam}_{elem}"
            out.append(
                _make_candidate(
                    cid=cid, domain="vfx", family=fam, element=elem, genres=_genres_for(fi, v),
                    style=_style_for(seq), hero=hero, width=width, frames=frames, fps=24.0,
                    variant=v, pool="core",
                )
            )
    return out


def _art_core() -> list[dict]:
    counts = {"icon_weapon": 4, "icon_item": 4, "icon_status": 4, "prop_container": 4, "prop_tool": 3, "ui_panel": 4, "ui_button": 4, "ui_bar": 3, "ui_cursor": 2}
    hero_plan = {("icon_weapon", 1): 96, ("icon_item", 2): 96, ("prop_tool", 1): 96, ("ui_panel", 1): 128}
    frame_cycle = [6, 8, 10, 12]
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(ART_FAMILIES):
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        for v in range(counts[fam]):
            seq += 1
            elem = elems[(v + fi) % len(elems)]
            hero = (fam, v) in hero_plan
            width = hero_plan.get((fam, v), 64) if hero else 64
            frames = 8 + (v % 3) * 2 if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
            cid = f"fxv2_art_{fam}_{elem}_{seq:02d}"
            if hero:
                cid = f"fxv2_hero_art_{fam}_{elem}"
            out.append(
                _make_candidate(
                    cid=cid, domain="art", family=fam, element=elem, genres=_genres_for(fi + 5, v),
                    style=_style_for(seq + 2), hero=hero, width=width, frames=frames, fps=12.0,
                    variant=v, pool="core",
                )
            )
    return out


def _overlay_core() -> list[dict]:
    # 24 族各 1 + 4 个补充变体（血条/蓝条、护盾、附魔元素、悬停霓虹）= 28
    hero_plan = {"attach_shield": 96, "attach_enchant": 96, "attach_aura": 96, "pixel_scanline": 96, "screen_hit_flash": 128, "screen_vignette": 128}
    extras = [
        ("ui_bar_fill", "ice", 0),
        ("attach_enchant", "ice", 0),
        ("border_rarity", "arcane", 0),
        ("ui_button_hover", "ice", 0),
    ]
    frame_cycle = [16, 18, 20, 22, 24]
    out: list[dict] = []
    seq = 0
    # 仅前 24 个 P1 族进入 core，保证已交付的 P1 100 套 ID/顺序/像素不变；P2 新族在 _p2_overlay 生成
    for fi, fam in enumerate(OVERLAY_FAMILY_IDS[:24]):
        seq += 1
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        elem = elems[fi % len(elems)]
        hero = fam in hero_plan
        width = hero_plan.get(fam, 64) if hero else 64
        frames = (20 + (seq % 2) * 2) if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
        cid = f"fxv2_ovl_{fam}_{elem}_{seq:02d}"
        if hero:
            cid = f"fxv2_hero_ovl_{fam}_{elem}"
        out.append(
            _make_candidate(
                cid=cid, domain="overlay", family=fam, element=elem, genres=_genres_for(fi + 9, 0),
                style=_style_for(seq + 4), hero=hero, width=width, frames=frames, fps=24.0,
                variant=0, pool="core",
            )
        )
    for i, (fam, elem, v) in enumerate(extras):
        seq += 1
        cid = f"fxv2_ovl_{fam}_{elem}_{seq:02d}"
        out.append(
            _make_candidate(
                cid=cid, domain="overlay", family=fam, element=elem, genres=_genres_for(i + 20, 1),
                style=_style_for(seq + 7), hero=False, width=64, frames=frame_cycle[(seq + i) % len(frame_cycle)], fps=24.0,
                variant=v + 1, pool="core",
            )
        )
    return out


def _near_candidates(core: list[dict], n: int = NEAR_DUP_N) -> list[dict]:
    picks: list[dict] = []
    vfx = [c for c in core if c["domain"] == "vfx" and not c["hero"]][:7]
    art = [c for c in core if c["domain"] == "art" and not c["hero"]][:4]
    ovl = [c for c in core if c["domain"] == "overlay" and not c["hero"]][:3]
    picks = vfx + art + ovl
    out = []
    for i, base in enumerate(picks[:n]):
        clone = copy.deepcopy(base)
        clone["id"] = f"fxv2_dup_{i + 1:02d}_{base['family']}"
        clone["name"] = clone["id"]
        clone["title"] = f"{base['title']}·近似变体{i + 1}"
        clone["seed"] = base["seed"] + 1
        clone["variant"] = base["variant"]
        clone["pool"] = "near_dup"
        clone["near_of"] = base["id"]
        clone["near_of_spec_seed"] = base["seed"]
        out.append(clone)
    return out


def _stress_candidates() -> list[dict]:
    """边界压力候选：用于验证门禁确实能识别并隔离垃圾/违规资产。"""
    base_meta = lambda cid, dom, fam, elem, n, w, fps: _make_candidate(
        cid=cid, domain=dom, family=fam, element=elem, genres=["fantasy"], style="crisp_classic",
        hero=False, width=w, frames=n, fps=fps, variant=0, pool="stress",
    )
    out: list[dict] = []
    # 1-3 有效轮廓面积过小
    c = base_meta("fxv2_stress_tiny_spark_01", "vfx", "spark", "fire", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "tiny", "at": 0, "duration": 16, "blend": "add", "atom": {"type": "glow", "radius": 1, "intensity": 0.2, "falloff": "quad", "pulse": "steady", "role": "hot"}}]}
    out.append(c)
    c = base_meta("fxv2_stress_tiny_art_02", "art", "icon_item", "neutral", 8, 64, 12.0)
    c["spec_override"] = {"layers": [{"id": "dot", "at": 0, "duration": 8, "atom": {"type": "rect", "x": 30 + 0, "y": 30, "w": 1, "h": 1, "role": "mid", "fill": True}}], "post": {"outline": "none", "shade": False}, "art": {"quality": "final", "usage": "icon"}}
    out.append(c)
    c = base_meta("fxv2_stress_tiny_vfx_03", "vfx", "shockwave", "earth", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "micro", "at": 0, "duration": 16, "blend": "add", "atom": {"type": "shockwave", "radius": [1, 2], "thickness": [1, 1], "aspect": 1.0, "rotation": 0, "arc": 360, "ease": "linear", "role": "edge"}}]}
    out.append(c)
    # 4-5 单色帧（颜色 <2）
    for i in range(2):
        c = base_meta(f"fxv2_stress_mono_art_0{i + 4}", "art", "icon_status", "neutral", 8, 64, 12.0)
        c["spec_override"] = {
            "layers": [{"id": f"mono_{f}", "at": f, "duration": 1, "atom": {"type": "rect", "x": 20 + f, "y": 24, "w": 18, "h": 16, "role": "mid", "stroke": 0, "fill": True, "shade": False}} for f in range(8)],
            "post": {"outline": "none", "shade": False},
            "art": {"quality": "final", "usage": "icon"},
        }
        out.append(c)
    # 6-7 静态重复帧（>10%）
    for i in range(2):
        c = base_meta(f"fxv2_stress_dup_art_0{i + 6}", "art", "icon_weapon", "earth", 8, 64, 12.0)
        from ..art.stencils import load_stencils
        from .builders_art import _scaled_grid

        st = load_stencils()["icon_sword"]
        c["spec_override"] = {
            "layers": [{"id": "static", "at": 0, "duration": 8, "atom": _scaled_grid(st, 3, 14 + i, 14)}],
            "post": {"outline": "outer1", "shade": False},
            "art": {"quality": "final", "usage": "icon"},
        }
        out.append(c)
    # 8-9 轮廓被裁
    c = base_meta("fxv2_stress_clip_vfx_08", "vfx", "shockwave", "fire", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "clipring", "at": 0, "duration": 16, "blend": "normal", "atom": {"type": "shockwave", "radius": [28, 62], "thickness": [6, 3], "aspect": 1.0, "rotation": 0, "arc": 360, "ease": "linear", "role": "edge"}}]}
    out.append(c)
    c = base_meta("fxv2_stress_clip_art_09", "art", "icon_weapon", "holy", 8, 64, 12.0)
    c["spec_override"] = {"layers": [{"id": f"edge_{f}", "at": f, "duration": 1, "atom": {"type": "rect", "x": 0, "y": 20, "w": 20 + f, "h": 18, "role": "mid", "stroke": 2, "stroke_role": "edge", "fill": True}} for f in range(8)], "post": {"outline": "none", "shade": False}, "art": {"quality": "final", "usage": "icon"}}
    out.append(c)
    # 10 空白帧
    c = base_meta("fxv2_stress_blank_vfx_10", "vfx", "explosion", "fire", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "late", "at": 9, "duration": 6, "blend": "add", "atom": {"type": "glow", "radius": 14, "intensity": 0.7, "falloff": "quad", "pulse": "ease_out_quad", "role": "hot"}}]}
    out.append(c)
    # 11 锚点漂移（内容远离声明锚点）
    c = base_meta("fxv2_stress_drift_vfx_11", "vfx", "spark", "fire", 16, 64, 24.0)
    c["spec_override"] = {
        "layers": [
            {"id": "far_ring", "at": 0, "origin": {"x": 8, "y": 8}, "duration": 16, "blend": "normal", "atom": {"type": "shockwave", "radius": [2, 7], "thickness": [3, 1], "aspect": 1.0, "rotation": 0, "arc": 360, "ease": "ease_out_quad", "role": "edge"}},
            {"id": "far_glow", "at": 0, "origin": {"x": 8, "y": 8}, "duration": 16, "blend": "add", "atom": {"type": "glow", "radius": 4, "intensity": 0.7, "falloff": "quad", "pulse": "steady", "role": "hot"}},
        ],
        "pivot": {"x": 32, "y": 32},
        "anchors": {"origin": {"x": 32, "y": 32}, "target": {"x": 32, "y": 32}},
    }
    out.append(c)
    # 12 静音音频
    c = base_meta("fxv2_stress_silent_vfx_12", "vfx", "spark", "lightning", 16, 64, 24.0)
    c["audio_override"] = "silent"
    out.append(c)
    # 13 音频缺失
    c = base_meta("fxv2_stress_noaudio_vfx_13", "vfx", "impact", "blood", 16, 64, 24.0)
    c["audio_override"] = "missing"
    out.append(c)
    # 14 元数据缺失（删掉必填 compatible_assets）
    c = base_meta("fxv2_stress_nometa_vfx_14", "vfx", "arcane", "arcane", 16, 64, 24.0)
    c["meta_override"] = {"drop": ["compatible_assets", "target"]}
    out.append(c)
    # 15 帧数规格违规（美术 16 帧）
    c = base_meta("fxv2_stress_frames_art_15", "art", "icon_item", "holy", 16, 64, 12.0)
    from ..art.stencils import load_stencils
    from .builders_art import _scaled_grid

    st = load_stencils()["icon_potion"]
    c["spec_override"] = {
        "layers": [{"id": f"f_{f}", "at": f, "duration": 1, "atom": _scaled_grid(st, 3, 14 + f, 14)} for f in range(16)],
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "usage": "icon"},
    }
    out.append(c)
    return out


def _p2_genres(fi: int, v: int) -> list[str]:
    g1 = GENRE_IDS[(fi * 5 + v * 5) % len(GENRE_IDS)]
    g2 = GENRE_IDS[(fi * 5 + v * 5 + 4) % len(GENRE_IDS)]
    return [g1, g2] if g2 != g1 else [g1]


def _p2_make(
    *,
    cid: str,
    domain: str,
    family: str,
    element: str,
    genres: list[str],
    style: str,
    hero: bool,
    width: int,
    frames: int,
    fps: float,
    variant: int,
    extra: dict | None = None,
) -> dict:
    ex = {"p2": True, **(extra or {})}
    cand = _make_candidate(
        cid=cid, domain=domain, family=family, element=element, genres=genres, style=style,
        hero=hero, width=width, frames=frames, fps=fps, variant=variant, pool="p2", extra=ex,
    )
    style_zh = STYLES.get(style, style)
    cand["title"] = f"{FAMILIES[family]['zh']}·{ELEMENTS[element]['zh']}·{style_zh}·{cid.rsplit('_', 1)[-1]}"
    if hero:
        cand["title"] = "Hero " + cand["title"]
    cand["synonyms"] = list(dict.fromkeys(cand["synonyms"] + [style_zh, cand["title"]]))
    return cand


def _p2_vfx() -> list[dict]:
    counts = [11] * 10 + [10] * 8  # 190
    frame_cycle = [16, 18, 20, 22, 24]
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(VFX_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("fire",))
        for v in range(counts[fi]):
            seq += 1
            elem = elems[(v * 2 + fi) % len(elems)]
            style = STYLE_IDS[(seq + fi) % len(STYLE_IDS)]
            hero = seq % 6 == 0
            width = ((128 if ((seq // 6) % 2 == 0) else 96) if hero else 64)
            frames = 20 if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
            cid = f"fxv2b_{fam}_{elem}_{seq:03d}"
            out.append(
                _p2_make(
                    cid=cid, domain="vfx", family=fam, element=elem, genres=_p2_genres(fi, v),
                    style=style, hero=hero, width=width, frames=frames, fps=24.0, variant=10 + v,
                )
            )
    return out


def _p2_overlay() -> list[dict]:
    frame_cycle = [16, 18, 20, 22, 24]
    old_fams = [f for f in OVERLAY_FAMILY_IDS if f not in NEW_OVERLAY_FAMILIES]
    counts: dict[str, int] = {}
    for i, fam in enumerate(old_fams):
        counts[fam] = 3 + (1 if i < 8 else 0)  # 80
    for fam in NEW_OVERLAY_FAMILIES:
        counts[fam] = 5  # 25 → 105
    assert sum(counts.values()) == P2_NEW_OVERLAY, sum(counts.values())
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(OVERLAY_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        for v in range(counts[fam]):
            seq += 1
            elem = elems[(v + fi) % len(elems)]
            style = STYLE_IDS[(seq + fi + 2) % len(STYLE_IDS)]
            hero = seq % 6 == 0
            width = ((96 if ((seq // 6) % 2 == 0) else 128) if hero else 64)
            frames = 20 if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
            cid = f"fxv2b_ovl_{fam}_{elem}_{seq:03d}"
            out.append(
                _p2_make(
                    cid=cid, domain="overlay", family=fam, element=elem, genres=_p2_genres(fi + 9, v),
                    style=style, hero=hero, width=width, frames=frames, fps=24.0, variant=10 + v,
                )
            )
    return out


def _p2_art() -> list[dict]:
    counts = {fam: (17 if i < 6 else 16) for i, fam in enumerate(ART_FAMILY_IDS)}  # 150
    assert sum(counts.values()) == P2_NEW_ART, sum(counts.values())
    frame_cycle = [6, 8, 10, 12]
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(ART_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        for v in range(counts[fam]):
            seq += 1
            elem = elems[(v + fi) % len(elems)]
            style = STYLE_IDS[(seq + fi + 3) % len(STYLE_IDS)]
            hero = seq % 6 == 0
            width = ((96 if ((seq // 6) % 2 == 0) else 128) if hero else 64)
            frames = (8 + (v % 2) * 2) if hero else frame_cycle[(seq + fi) % len(frame_cycle)]
            cid = f"fxv2b_art_{fam}_{elem}_{seq:03d}"
            extra: dict[str, Any] = {}
            if fam in FAMILY_STENCILS:
                sids = FAMILY_STENCILS[fam]
                extra["stencil"] = sids[v % len(sids)]
                extra["backdrop"] = BACKDROP_IDS[(v // len(sids)) % len(BACKDROP_IDS)]
                extra["mirror"] = ("none", "x", "xy")[((v // len(sids)) + v) % 3]
            elif fam == "ui_panel":
                extra["ui_layout"] = UI_LAYOUTS[(v + v // len(UI_LAYOUTS)) % len(UI_LAYOUTS)]
            elif fam == "ui_button":
                extra["label"] = BUTTON_LABELS[(v + v // len(BUTTON_LABELS)) % len(BUTTON_LABELS)]
            elif fam == "ui_cursor":
                extra["stencil"] = P2_CURSOR_STENCILS[v % len(P2_CURSOR_STENCILS)]
                extra["mirror"] = ("none", "x")[v % 2]
            out.append(
                _p2_make(
                    cid=cid, domain="art", family=fam, element=elem, genres=_p2_genres(fi + 5, v),
                    style=style, hero=hero, width=width, frames=frames, fps=12.0, variant=10 + v, extra=extra,
                )
            )
    return out


def _p2_near_candidates(p2_core: list[dict], n: int = P2_NEAR_N) -> list[dict]:
    picks: list[dict] = []
    for dom, k in (("vfx", 8), ("overlay", 7), ("art", 5)):
        pool = [c for c in p2_core if c["domain"] == dom and not c["hero"]]
        step = max(1, len(pool) // k)
        picks += [pool[i * step] for i in range(k)]
    out: list[dict] = []
    for i, base in enumerate(picks[:n]):
        clone = copy.deepcopy(base)
        clone["id"] = f"fxv2b_dup_{i + 1:02d}_{base['family']}"
        clone["name"] = clone["id"]
        clone["title"] = f"{base['title']}·近似变体{i + 1}"
        clone["seed"] = base["seed"] + 3
        clone["pool"] = "p2_near_dup"
        clone["near_of"] = base["id"]
        clone["near_of_spec_seed"] = base["seed"]
        out.append(clone)
    assert len(out) == n, len(out)
    return out


def _p2_stress_candidates() -> list[dict]:
    """P2 新族边界压力候选：验证新族同样受门禁约束。"""
    base_meta = lambda cid, fam, elem, n, w, fps: _p2_make(
        cid=cid, domain="overlay", family=fam, element=elem, genres=["fantasy"], style="crisp_classic",
        hero=False, width=w, frames=n, fps=fps, variant=10,
    )
    out: list[dict] = []
    # 1 有效轮廓面积过小（径向冷却）
    c = base_meta("fxv2b_stress_radial_tiny_01", "ui_cooldown_radial", "ice", 16, 64, 24.0)
    c["pool"] = "p2_stress"
    c["spec_override"] = {"layers": [{"id": "tiny", "at": 0, "duration": 16, "blend": "add", "atom": {"type": "glow", "radius": 1, "intensity": 0.2, "falloff": "quad", "pulse": "steady", "role": "hot"}}]}
    out.append(c)
    # 2 轮廓被裁（装饰边框 ring 触边）
    c = base_meta("fxv2b_stress_border_clip_02", "border_ornate", "holy", 16, 64, 24.0)
    c["pool"] = "p2_stress"
    c["spec_override"] = {"layers": [{"id": "clipring", "at": 0, "duration": 16, "blend": "normal", "atom": {"type": "shockwave", "radius": [28, 62], "thickness": [6, 3], "aspect": 1.0, "rotation": 0, "arc": 360, "ease": "linear", "role": "edge"}}]}
    out.append(c)
    # 3 静音音频（全屏溶解）
    c = base_meta("fxv2b_stress_screen_silent_03", "screen_dissolve", "void", 16, 64, 24.0)
    c["pool"] = "p2_stress"
    c["audio_override"] = "silent"
    out.append(c)
    # 4 元数据缺失（面板开合）
    c = base_meta("fxv2b_stress_panel_nometa_04", "ui_panel_open", "neutral", 16, 64, 24.0)
    c["pool"] = "p2_stress"
    c["meta_override"] = {"drop": ["compatible_assets", "target"]}
    out.append(c)
    return out


def _stage_genres(fi: int, v: int, off: int) -> list[str]:
    g1 = GENRE_IDS[(fi * 7 + v * 5 + off) % len(GENRE_IDS)]
    g2 = GENRE_IDS[(fi * 7 + v * 5 + off + 4) % len(GENRE_IDS)]
    return [g1, g2] if g2 != g1 else [g1]


def _stage_make(
    *,
    cid: str,
    domain: str,
    family: str,
    element: str,
    genres: list[str],
    style: str,
    hero: bool,
    width: int,
    frames: int,
    fps: float,
    variant: int,
    stage: str,
    extra: dict | None = None,
) -> dict:
    ex = {"p2": True, "stage": stage, **(extra or {})}
    cand = _make_candidate(
        cid=cid, domain=domain, family=family, element=element, genres=genres, style=style,
        hero=hero, width=width, frames=frames, fps=fps, variant=variant, pool=stage, extra=ex,
    )
    style_zh = STYLES.get(style, style)
    cand["title"] = f"{FAMILIES[family]['zh']}·{ELEMENTS[element]['zh']}·{style_zh}·{cid.rsplit('_', 1)[-1]}"
    if hero:
        cand["title"] = "Hero " + cand["title"]
    cand["synonyms"] = list(dict.fromkeys(cand["synonyms"] + [style_zh, cand["title"]]))
    return cand


def _balanced_counts(total: int, n: int) -> list[int]:
    base, rem = divmod(total, n)
    return [base + (1 if i < rem else 0) for i in range(n)]


def _stage_vfx(stage: str, total: int) -> list[dict]:
    counts = _balanced_counts(total, len(VFX_FAMILY_IDS))
    frame_cycle = [16, 18, 20, 22, 24]
    letter = STAGE_LETTER[stage]
    off = 1 if stage == "p3" else 4
    hero_mod = 5 if stage == "p3" else 6
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(VFX_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("fire",))
        for v in range(counts[fi]):
            seq += 1
            elem = elems[(v // 6 + fi + off) % len(elems)]
            style = STYLE_IDS[(v + fi + (2 if stage == "p3" else 5)) % len(STYLE_IDS)]
            hero = seq % hero_mod == 0
            width = (128 if ((seq // hero_mod) % 2 == 0) else 96) if hero else 64
            frames = 20 if hero else frame_cycle[(v + fi + off) % len(frame_cycle)]
            cid = f"fxv2{letter}_{fam}_{elem}_{seq:03d}"
            out.append(
                _stage_make(
                    cid=cid, domain="vfx", family=fam, element=elem, genres=_stage_genres(fi, v, off * 3),
                    style=style, hero=hero, width=width, frames=frames, fps=24.0,
                    variant=(30 if stage == "p3" else 100) + v, stage=stage,
                )
            )
    assert len(out) == total and len({c["id"] for c in out}) == total, (len(out), total)
    return out


def _stage_overlay(stage: str, total: int) -> list[dict]:
    counts = _balanced_counts(total, len(OVERLAY_FAMILY_IDS))
    frame_cycle = [16, 18, 20, 22, 24]
    letter = STAGE_LETTER[stage]
    off = 1 if stage == "p3" else 4
    hero_mod = 6 if stage == "p3" else 8
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(OVERLAY_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        for v in range(counts[fi]):
            seq += 1
            elem = elems[(v // 6 + fi + off) % len(elems)]
            style = STYLE_IDS[(v + fi + (3 if stage == "p3" else 6)) % len(STYLE_IDS)]
            hero = seq % hero_mod == 0
            width = (96 if ((seq // hero_mod) % 2 == 0) else 128) if hero else 64
            frames = 20 if hero else frame_cycle[(v + fi + off) % len(frame_cycle)]
            cid = f"fxv2{letter}_ovl_{fam}_{elem}_{seq:03d}"
            out.append(
                _stage_make(
                    cid=cid, domain="overlay", family=fam, element=elem, genres=_stage_genres(fi + 9, v, off * 3),
                    style=style, hero=hero, width=width, frames=frames, fps=24.0,
                    variant=(30 if stage == "p3" else 100) + v, stage=stage,
                )
            )
    assert len(out) == total and len({c["id"] for c in out}) == total, (len(out), total)
    return out


def _stage_art(stage: str, total: int) -> list[dict]:
    counts = _balanced_counts(total, len(ART_FAMILY_IDS))
    frame_cycle = [6, 8, 10, 12]
    letter = STAGE_LETTER[stage]
    off = 1 if stage == "p3" else 4
    hero_mod = 5 if stage == "p3" else 7
    out: list[dict] = []
    seq = 0
    for fi, fam in enumerate(ART_FAMILY_IDS):
        elems = FAMILY_ELEMENTS.get(fam, ("neutral",))
        for v in range(counts[fi]):
            seq += 1
            elem = elems[(v // 6 + fi + off) % len(elems)]
            style = STYLE_IDS[(v + fi + (1 if stage == "p3" else 4)) % len(STYLE_IDS)]
            hero = seq % hero_mod == 0
            width = (96 if ((seq // hero_mod) % 2 == 0) else 128) if hero else 64
            frames = (8 + (v % 2) * 2) if hero else frame_cycle[(v + fi + off) % len(frame_cycle)]
            cid = f"fxv2{letter}_art_{fam}_{elem}_{seq:03d}"
            extra: dict[str, Any] = {}
            if fam in STAGE_FAMILY_STENCILS:
                sids = STAGE_FAMILY_STENCILS[fam]
                bds = STAGE_BACKDROPS
                extra["stencil"] = sids[(v + fi + off) % len(sids)]
                extra["backdrop"] = bds[((v // len(sids)) + fi + off) % len(bds)]
                extra["mirror"] = ("none", "x", "xy")[((v // (len(sids) * len(bds))) + (0 if stage == "p3" else 1)) % 3]
            elif fam == "ui_panel":
                extra["ui_layout"] = STAGE_UI_LAYOUTS[(v + fi + off) % len(STAGE_UI_LAYOUTS)]
            elif fam == "ui_button":
                extra["label"] = STAGE_BUTTON_LABELS[(v + fi + off) % len(STAGE_BUTTON_LABELS)]
            elif fam == "ui_cursor":
                extra["stencil"] = STAGE_CURSOR_STENCILS[(v + fi + off) % len(STAGE_CURSOR_STENCILS)]
                extra["mirror"] = ("none", "x")[(v + fi) % 2]
            out.append(
                _stage_make(
                    cid=cid, domain="art", family=fam, element=elem, genres=_stage_genres(fi + 5, v, off * 3),
                    style=style, hero=hero, width=width, frames=frames, fps=12.0,
                    variant=(30 if stage == "p3" else 100) + v, stage=stage, extra=extra,
                )
            )
    assert len(out) == total and len({c["id"] for c in out}) == total, (len(out), total)
    return out


def _stage_near_candidates(stage_core: list[dict], stage: str, n: int = 24) -> list[dict]:
    picks: list[dict] = []
    for dom, k in (("vfx", 10), ("overlay", 6), ("art", 8)):
        pool = [c for c in stage_core if c["domain"] == dom and not c["hero"]]
        step = max(1, len(pool) // k)
        picks += [pool[i * step] for i in range(k)]
    letter = STAGE_LETTER[stage]
    out: list[dict] = []
    for i, base in enumerate(picks[:n]):
        clone = copy.deepcopy(base)
        clone["id"] = f"fxv2{letter}_dup_{i + 1:02d}_{base['family']}"
        clone["name"] = clone["id"]
        clone["title"] = f"{base['title']}·近似变体{i + 1}"
        clone["seed"] = base["seed"] + (5 if stage == "p3" else 9)
        clone["pool"] = f"{stage}_near_dup"
        clone["near_of"] = base["id"]
        clone["near_of_spec_seed"] = base["seed"]
        out.append(clone)
    assert len(out) == n, len(out)
    return out


def _stage_stress_candidates(stage: str) -> list[dict]:
    from ..art.stencils import load_stencils
    from .builders_art import _scaled_grid

    letter = STAGE_LETTER[stage]
    pool = f"{stage}_stress"

    def base_meta(cid: str, dom: str, fam: str, elem: str, n: int, w: int, fps: float) -> dict:
        c = _stage_make(
            cid=cid, domain=dom, family=fam, element=elem, genres=["fantasy"], style="crisp_classic",
            hero=False, width=w, frames=n, fps=fps, variant=30, stage=stage,
        )
        c["pool"] = pool
        return c

    out: list[dict] = []
    c = base_meta(f"fxv2{letter}_stress_tiny_vfx_01", "vfx", "spark", "fire", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "tiny", "at": 0, "duration": 16, "blend": "add", "atom": {"type": "glow", "radius": 1, "intensity": 0.2, "falloff": "quad", "pulse": "steady", "role": "hot"}}]}
    out.append(c)
    c = base_meta(f"fxv2{letter}_stress_tiny_art_02", "art", "icon_item", "neutral", 8, 64, 12.0)
    c["spec_override"] = {"layers": [{"id": "dot", "at": 0, "duration": 8, "atom": {"type": "rect", "x": 30, "y": 30, "w": 1, "h": 1, "role": "mid", "fill": True}}], "post": {"outline": "none", "shade": False}, "art": {"quality": "final", "usage": "icon"}}
    out.append(c)
    c = base_meta(f"fxv2{letter}_stress_clip_ovl_03", "overlay", "border_ornate", "holy", 16, 64, 24.0)
    c["spec_override"] = {"layers": [{"id": "clipring", "at": 0, "duration": 16, "blend": "normal", "atom": {"type": "shockwave", "radius": [28, 62], "thickness": [6, 3], "aspect": 1.0, "rotation": 0, "arc": 360, "ease": "linear", "role": "edge"}}]}
    out.append(c)
    c = base_meta(f"fxv2{letter}_stress_dup_art_04", "art", "icon_status", "earth", 8, 64, 12.0)
    st = load_stencils()["icon_shield"]
    c["spec_override"] = {
        "layers": [{"id": "static", "at": 0, "duration": 8, "atom": _scaled_grid(st, 3, 14, 14)}],
        "post": {"outline": "outer1", "shade": False},
        "art": {"quality": "final", "usage": "icon"},
    }
    out.append(c)
    c = base_meta(f"fxv2{letter}_stress_silent_vfx_05", "vfx", "spark", "lightning", 16, 64, 24.0)
    c["audio_override"] = "silent"
    out.append(c)
    c = base_meta(f"fxv2{letter}_stress_nometa_art_06", "art", "icon_weapon", "fire", 8, 64, 12.0)
    c["meta_override"] = {"drop": ["compatible_assets", "target"]}
    out.append(c)
    assert len(out) == 6, len(out)
    return out


def generate_candidates(stage: str = "p4") -> list[dict]:
    """生成候选矩阵。

    - p2: 610（P1 141 + P2 469）
    - p3: 1,760（P1/P2 610 + P3 新核心 1,120 + 近似 24 + 压力 6）
    - p4: 3,980（P1/P2/P3 1,760 + P4 新核心 2,190 + 近似 24 + 压力 6）
    """
    if stage not in ("p2", "p3", "p4"):
        raise ValueError(f"unknown stage: {stage}")
    core = _vfx_core() + _art_core() + _overlay_core()
    assert len(core) == CORE_VFX + CORE_ART + CORE_OVERLAY == 112, len(core)
    near = _near_candidates(core, NEAR_DUP_N)
    stress = _stress_candidates()
    assert len(near) == NEAR_DUP_N and len(stress) == STRESS_N, (len(near), len(stress))
    p2_core = _p2_vfx() + _p2_overlay() + _p2_art()
    assert len(p2_core) == P2_NEW_VFX + P2_NEW_OVERLAY + P2_NEW_ART == 445, len(p2_core)
    p2_near = _p2_near_candidates(p2_core, P2_NEAR_N)
    p2_stress = _p2_stress_candidates()
    assert len(p2_stress) == P2_STRESS_N, len(p2_stress)
    all_c = core + near + stress + p2_core + p2_near + p2_stress
    assert len(all_c) == P2_CANDIDATE_TARGET == 610, len(all_c)
    if stage in ("p3", "p4"):
        p3_core = _stage_vfx("p3", P3_NEW_VFX) + _stage_overlay("p3", P3_NEW_OVERLAY) + _stage_art("p3", P3_NEW_ART)
        assert len(p3_core) == P3_NEW_VFX + P3_NEW_OVERLAY + P3_NEW_ART == 1120, len(p3_core)
        p3_near = _stage_near_candidates(p3_core, "p3", P3_NEAR_N)
        p3_stress = _stage_stress_candidates("p3")
        assert len(p3_near) == P3_NEAR_N and len(p3_stress) == P3_STRESS_N
        all_c += p3_core + p3_near + p3_stress
        assert len(all_c) == P3_CANDIDATE_TARGET == 1760, len(all_c)
    if stage == "p4":
        p4_core = _stage_vfx("p4", P4_NEW_VFX) + _stage_overlay("p4", P4_NEW_OVERLAY) + _stage_art("p4", P4_NEW_ART)
        assert len(p4_core) == P4_NEW_VFX + P4_NEW_OVERLAY + P4_NEW_ART == 2190, len(p4_core)
        p4_near = _stage_near_candidates(p4_core, "p4", P4_NEAR_N)
        p4_stress = _stage_stress_candidates("p4")
        assert len(p4_near) == P4_NEAR_N and len(p4_stress) == P4_STRESS_N
        all_c += p4_core + p4_near + p4_stress
        assert len(all_c) == P4_CANDIDATE_TARGET == 3980, len(all_c)
    for c in all_c:
        c["spec"] = build_spec(c)
        c["recipe"] = build_recipe(c, c["spec"])
        c["meta"] = build_meta_skeleton(c, c["spec"])
    return all_c


def build_spec(cand: dict) -> dict:
    domain = cand["domain"]
    if domain == "art":
        spec = build_art_spec_p2(cand) if cand.get("p2") else build_art_spec(cand)
    elif domain == "overlay":
        spec = build_overlay_spec(cand)
    else:
        spec = build_vfx_spec(cand)
    if cand.get("spec_override"):
        ov = copy.deepcopy(cand["spec_override"])
        for k, v in ov.items():
            if k in ("layers", "anchors", "pivot"):
                spec[k] = v
            else:
                spec[k] = v
    return spec


def build_recipe(cand: dict, spec: dict) -> dict:
    template = copy.deepcopy(spec)
    template["palette"] = "${palette}"
    template["seed"] = "${seed}"
    slots: dict[str, Any] = {
        "palette": {"type": "palette", "default": cand["palette"], "intent": "元素/情绪色板"},
        "power": {"type": "number", "default": 0.6, "min": 0, "max": 1, "intent": "威力：控制尺寸/数量/亮度"},
        "size": {"type": "number", "default": 1.0, "min": 0.8, "max": 1.25, "intent": "整体尺寸倍率（像素最近邻，防糊）"},
        "direction_deg": {"type": "number", "default": 0.0, "min": -180, "max": 180, "intent": "方向（0=右，顺时针）"},
        "seed": {"type": "integer", "default": cand["seed"], "min": 0, "max": 2147483647, "intent": "随机种子（确定性）"},
    }
    if cand["type"] == "overlay":
        slots["target_kind"] = {"type": "enum", "default": "auto", "enum": ["auto", "button", "bar", "panel", "text", "sprite", "screen", "environment"], "intent": "挂载目标类型"}
        slots["attach_mode"] = {"type": "enum", "default": cand["attach_mode"], "enum": ["follow", "pinned", "event"], "intent": "挂载方式"}
    stage_note = "扩展 v2 资产（P2）" if str(cand.get("pool", "")).startswith("p2") else "扩展 v2 试点资产"
    return {
        "id": cand["id"],
        "name": cand["title"],
        "kind": spec["kind"],
        "domain": "art" if cand["type"] == "art" else "vfx",
        "recipe_version": 1,
        "intent": cand["synonyms"][:6],
        "tags": [cand["effect_family"], cand["element"], cand.get("target", ""), cand.get("attach_mode", ""), "factory_v2", *cand["genres"]],
        "description": f"{cand['title']}：{FAMILIES[cand['effect_family']]['zh']}（{stage_note}）。",
        "slots": slots,
        "derived": {},
        "template": template,
    }


def build_params(cand: dict) -> dict:
    """资产可调参数（范围 / 默认值），供 describe_asset 与 apply_modifiers 使用。"""
    p = {
        "power": {"type": "number", "min": 0.0, "max": 1.0, "default": 0.6, "desc": "威力/亮度/粒子强度"},
        "size": {"type": "number", "min": 0.8, "max": 1.25, "default": 1.0, "desc": "整体尺寸倍率（最近邻，防糊）"},
        "direction_deg": {"type": "number", "min": -180.0, "max": 180.0, "default": 0.0, "unit": "deg", "desc": "方向"},
        "seed": {"type": "integer", "min": 0, "max": 2147483647, "default": int(cand["seed"]), "desc": "确定性随机种子"},
        "intensity": {"type": "number", "min": 0.5, "max": 2.0, "default": 1.0, "desc": "强度（修改器）"},
        "glow": {"type": "number", "min": 0.0, "max": 1.5, "default": 0.5, "desc": "发光强度（修改器）"},
        "glow_radius": {"type": "integer", "min": 1, "max": 6, "default": 2, "desc": "发光半径（像素）"},
        "color_shift_hue": {"type": "number", "min": -180.0, "max": 180.0, "default": 0.0, "unit": "deg", "desc": "色相偏移"},
    }
    if cand["type"] == "overlay":
        p.update(
            {
                "attach_scale": {"type": "number", "min": 0.5, "max": 2.0, "default": 1.0, "desc": "挂载到目标时的缩放"},
                "attach_opacity": {"type": "number", "min": 0.0, "max": 1.0, "default": 1.0, "desc": "挂载透明度"},
                "attach_offset_x": {"type": "number", "min": -64.0, "max": 64.0, "default": 0.0, "unit": "px", "desc": "相对目标锚点 X 偏移"},
                "attach_offset_y": {"type": "number", "min": -64.0, "max": 64.0, "default": 0.0, "unit": "px", "desc": "相对目标锚点 Y 偏移"},
                "repeat": {"type": "integer", "min": 1, "max": 4, "default": 1, "desc": "循环次数（follow/pinned）"},
            }
        )
    return p


def build_meta_skeleton(cand: dict, spec: dict) -> dict:
    W = int(cand["width"])
    c = W / 2.0
    meta: dict[str, Any] = {
        "schema_version": "1.0",
        "id": cand["id"],
        "name": cand["id"],
        "title": cand["title"],
        "description": f"{cand['title']}：{cand['effect_family']} 族 / {cand['element']} 元素 / {cand['style']} 风格，适用于 {', '.join(cand['genres'])}。",
        "type": cand["type"],
        "domain": "vfx" if cand["domain"] == "overlay" else cand["domain"],
        "kind": cand["kind"],
        "genres": list(cand["genres"]),
        "effect_family": cand["effect_family"],
        "element": cand["element"],
        "palette": cand["palette"],
        "style": cand["style"],
        "tags": list(cand["synonyms"]),
        "hero": bool(cand["hero"]),
        "dimensions": {
            "canvas": {"width": W, "height": int(cand["height"])},
            "frame": {"width": W, "height": int(cand["height"])},
            "sheet": {"width": W, "height": int(cand["height"]), "columns": 1, "rows": 1},
        },
        "frames": int(cand["frames"]),
        "fps": float(cand["fps"]),
        "anchor": {"x": c, "y": c, "space": "canvas_px", "normalized": {"x": 0.5, "y": 0.5}, "pivot": {"x": c, "y": c}, "align": "center"},
        "blend_mode": cand["blend_mode"],
        "target": cand["target"],
        "attach_mode": cand["attach_mode"],
        "params": build_params(cand),
        "compatible_slots": list(cand["compatible_slots"]),
        "compatible_assets": [],
        "examples": [{"title": "直接播放", "usage": f"render_effect(asset_id=\"{cand['id']}\")"}],
        "license": "system",
        "license_terms": {"id": "PXL-OPEN-1.0", "commercial_use": True, "attribution_required": False, "source": "procedural (numpy+Pillow / 程序合成音频)"},
        "seed": int(cand["seed"]),
        "source": "pixelloom-expansion-v2",
        "created_by": "pixelloom-expansion-v2",
    }
    return meta


def scale_plan() -> dict:
    """全量 3,240 扩展计划（矩阵容量、分布与套件/hero 计算方式）。"""
    vfx_fams = len(VFX_FAMILIES)
    art_fams = len(ART_FAMILIES)
    ovl_fams = len(OVERLAY_FAMILIES)
    return {
        "target": FULL_SCALE_TARGET,
        "matrix": {
            "genres": len(GENRE_IDS),
            "vfx_families": vfx_fams,
            "overlay_families": ovl_fams,
            "art_families": art_fams,
            "elements": len(ELEMENTS),
            "styles": len(STYLE_IDS),
            "capacity": len(GENRE_IDS) * (vfx_fams + art_fams + ovl_fams) * len(ELEMENTS) * len(STYLE_IDS),
        },
        "distribution": {
            "vfx_total": 1500,
            "vfx_standard": 1200,
            "overlay_attach": 300,
            "art_total": 1740,
            "art_icon": 600,
            "art_prop": 540,
            "art_ui": 500,
            "art_other": 100,
            "packs": 300,
            "assets_per_pack": {"min": 8, "max": 12, "avg": 10.8},
            "heroes": 600,
            "hero_ratio": round(600 / 3240, 4),
        },
        "pilot_mapping": {"total": 100, "candidates": CORE_VFX + CORE_ART + CORE_OVERLAY + NEAR_DUP_N + STRESS_N, "core": 112, "near_dup": NEAR_DUP_N, "stress": STRESS_N},
        "p2_mapping": {
            "total": P2_TOTAL,
            "candidates": P2_CANDIDATE_TARGET,
            "quotas": P2_QUOTAS,
            "new_core": P2_NEW_VFX + P2_NEW_OVERLAY + P2_NEW_ART,
            "new_core_by_type": {"vfx": P2_NEW_VFX, "overlay": P2_NEW_OVERLAY, "art": P2_NEW_ART},
            "near_dup": P2_NEAR_N,
            "stress": P2_STRESS_N,
            "p2_new_families": list(NEW_OVERLAY_FAMILIES),
        },
        "how_to_scale": "generate_candidates() 的核心矩阵与 family/element/genre/style 循环天然可参数化到任意 N；全量按 1500 VFX（含 300 挂载）+ 1740 美术切分，每 8–12 个同主题资产打成一个套件（300 套），约 18.5% 标记 hero 并使用 96/128 画布。门禁阈值与试点一致。",
    }
