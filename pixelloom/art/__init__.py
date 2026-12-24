"""美术（art）能力：10 类美术原子、Stencil 部件库、ArtSpec 渲染与质检。"""
from __future__ import annotations

from .stencils import STENCIL_DIR, get_stencil, list_stencils, load_stencils
from .atoms import ART_ATOM_TYPES, art_atom_specs

__all__ = [
    "STENCIL_DIR",
    "ART_ATOM_TYPES",
    "art_atom_specs",
    "get_stencil",
    "list_stencils",
    "load_stencils",
    "render_art_frames",
    "render_art_with_meta",
    "art_frame_stats",
]


def __getattr__(name):
    # 延迟导入渲染器，避免 spec.model → art.atoms → art.__init__ → render → palettes 的循环导入
    if name in ("render_art_frames", "render_art_with_meta", "art_frame_stats"):
        from . import render

        return getattr(render, name)
    raise AttributeError(name)
