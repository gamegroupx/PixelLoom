"""P0 资产模式扩展包：受击反馈(C-01)、基础弹道拖尾(C-06)、基础连击计数(C-09)、元素主题变体(C-22)、用户素材换皮(C-26)。"""
from __future__ import annotations

from .catalog import P0_PATTERNS, get_pattern, list_patterns
from .element import (
    ELEMENT_IDS,
    ELEMENT_THEMES,
    apply_element_style,
    compose_element_variants,
    contrast_ratio,
    list_element_themes,
    palette_checks,
    relative_luminance,
)
from .swap import (
    USER_REQUIRED_ROLES,
    check_local_refs,
    inspect_user_asset,
    list_user_palettes,
    make_local_resolver,
    save_user_palette,
    swap_user_asset,
)

__all__ = [
    "P0_PATTERNS",
    "list_patterns",
    "get_pattern",
    "ELEMENT_IDS",
    "ELEMENT_THEMES",
    "list_element_themes",
    "palette_checks",
    "relative_luminance",
    "contrast_ratio",
    "apply_element_style",
    "compose_element_variants",
    "USER_REQUIRED_ROLES",
    "inspect_user_asset",
    "save_user_palette",
    "list_user_palettes",
    "make_local_resolver",
    "check_local_refs",
    "swap_user_asset",
]
