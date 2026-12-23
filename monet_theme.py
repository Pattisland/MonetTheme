#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
monet_theme.py — 读取 Windows 当前主题（强调色 + 明暗模式），
按 Monet / Material Design 3 的 L* 色调梯生成明暗两套主题：

  * VS Code  : 两个可直接选用的颜色主题 JSON（附扩展清单）
  * Visual Studio : 两个 .vssettings（导入后覆盖「文本编辑器」颜色）

用法:
    python monet_theme.py                # 检测系统色并生成全部产物到 ./out
    python monet_theme.py --info         # 只打印检测到的系统色
    python monet_theme.py --seed 618D6A  # 手动指定种子色（# 可省略）
    python monet_theme.py --apply-vscode live   # 立即写进 VS Code settings.json（热生效）
    python monet_theme.py --apply-vscode theme  # 安装扩展并切换主题（需重载窗口）
    python monet_theme.py --open-preview         # 生成后用浏览器打开预览

设计说明见 README.md。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import time
import winreg
from pathlib import Path

# 源码运行时输出在脚本旁；PyInstaller 打包后输出在 exe 旁。
ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
OUT = ROOT / "out"

# --------------------------------------------------------------------------
# 1. 颜色基础运算（sRGB / CIELAB / LCh）
# --------------------------------------------------------------------------

def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def hex_to_rgb(value: str) -> tuple[float, float, float]:
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    if len(v) != 6:
        raise ValueError(f"不是 #RRGGBB: {value!r}")
    return tuple(int(v[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in rgb)


def _rgb_to_xyz(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = (_srgb_to_linear(c) for c in rgb)
    return (
        0.4124564 * r + 0.3575761 * g + 0.1804375 * b,
        0.2126729 * r + 0.7151522 * g + 0.0721750 * b,
        0.0193339 * r + 0.1191920 * g + 0.9503041 * b,
    )


def _xyz_to_rgb(xyz: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = xyz
    r = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    g = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    b = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    return (_linear_to_srgb(r), _linear_to_srgb(g), _linear_to_srgb(b))


_WHITE = (0.95047, 1.00000, 1.08883)
_EPS = (6 / 29) ** 3


def _f(t: float) -> float:
    return t ** (1 / 3) if t > _EPS else t / (3 * (6 / 29) ** 2) + 4 / 29


def _f_inv(t: float) -> float:
    return t ** 3 if t > 6 / 29 else 3 * (6 / 29) ** 2 * (t - 4 / 29)


def rgb_to_lab(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = _rgb_to_xyz(rgb)
    fx, fy, fz = _f(x / _WHITE[0]), _f(y / _WHITE[1]), _f(z / _WHITE[2])
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def lab_to_rgb(lab: tuple[float, float, float]) -> tuple[float, float, float]:
    L, a, b = lab
    fy = (L + 16) / 116
    fx = fy + a / 500
    fz = fy - b / 200
    xyz = (_WHITE[0] * _f_inv(fx), _WHITE[1] * _f_inv(fy), _WHITE[2] * _f_inv(fz))
    return _xyz_to_rgb(xyz)


def lab_to_lch(lab: tuple[float, float, float]) -> tuple[float, float, float]:
    L, a, b = lab
    return (L, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360)


def lch_to_lab(L: float, C: float, h: float) -> tuple[float, float, float]:
    rad = math.radians(h)
    return (L, C * math.cos(rad), C * math.sin(rad))


def _in_gamut(rgb: tuple[float, float, float]) -> bool:
    return all(-1e-4 <= c <= 1.0001 for c in rgb)


def tone_color(L: float, C: float, h: float) -> str:
    """在 CIELAB 的 LCh 空间取色；超出 sRGB 时二分收缩 chroma 做 gamut 映射。"""
    if L <= 0:
        return "#000000"
    if L >= 100:
        return "#FFFFFF"
    rgb = lab_to_rgb(lch_to_lab(L, C, h))
    if _in_gamut(rgb):
        return rgb_to_hex(rgb)
    lo, hi = 0.0, C
    for _ in range(40):
        mid = (lo + hi) / 2
        if _in_gamut(lab_to_rgb(lch_to_lab(L, mid, h))):
            lo = mid
        else:
            hi = mid
    return rgb_to_hex(lab_to_rgb(lch_to_lab(L, lo, h)))


def mix(a: str, b: str, t: float) -> str:
    """在线性光空间把 b 混入 a（t=0 全 a，t=1 全 b）。"""
    ra, ga, ba = (hex_to_rgb(a)[i] for i in range(3))  # noqa: E501
    rb, gb, bb = (hex_to_rgb(b)[i] for i in range(3))
    la, lg, lb = (_srgb_to_linear(c) for c in (ra, ga, ba))
    l2, g2, b2 = (_srgb_to_linear(c) for c in (rb, gb, bb))
    return rgb_to_hex((
        _linear_to_srgb(la + (l2 - la) * t),
        _linear_to_srgb(lg + (g2 - lg) * t),
        _linear_to_srgb(lb + (b2 - lb) * t),
    ))


def hex8(value: str, alpha_pct: float) -> str:
    alpha = int(round(max(0.0, min(100.0, alpha_pct)) * 255 / 100))
    return f"{value.upper()}{alpha:02X}"


def relative_luminance(value: str) -> float:
    r, g, b = (_srgb_to_linear(c) for c in hex_to_rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# --------------------------------------------------------------------------
# 2. 读 Windows 当前主题
# --------------------------------------------------------------------------

def _reg_dword(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return int(value)
    except OSError:
        return None


def _reg_binary(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return bytes(value)
    except OSError:
        return None


def detect_windows_theme(seed_override: str | None = None) -> dict:
    """AccentColor 是 0xAABBGGRR，ColorizationColor 是 0xAARRGGBB。"""
    info: dict = {"seed": None, "source": None, "light": None, "accent_menu": None}
    accent = _reg_dword(r"Software\Microsoft\Windows\DWM", "AccentColor")
    if accent is not None:
        info["accent_menu"] = rgb_to_hex(((accent & 0xFF) / 255, ((accent >> 8) & 0xFF) / 255, ((accent >> 16) & 0xFF) / 255))
    colorization = _reg_dword(r"Software\Microsoft\Windows\DWM", "ColorizationColor")
    if colorization is not None:
        info["colorization"] = rgb_to_hex((((colorization >> 16) & 0xFF) / 255, ((colorization >> 8) & 0xFF) / 255, (colorization & 0xFF) / 255))
    palette = _reg_binary(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent", "AccentPalette")
    if palette and len(palette) >= 32:
        # 8 组 BGRA，第 5 组是 UI 强调色
        b, g, r = palette[16], palette[17], palette[18]
        info["accent_palette"] = rgb_to_hex((r / 255, g / 255, b / 255))
    apps_light = _reg_dword(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme")
    sys_light = _reg_dword(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "SystemUsesLightTheme")
    info["light"] = bool(apps_light) if apps_light is not None else False
    info["system_light"] = bool(sys_light) if sys_light is not None else False

    if seed_override:
        info["seed"], info["source"] = normalize_hex(seed_override), "命令行 --seed"
    elif info.get("accent_menu"):
        info["seed"], info["source"] = info["accent_menu"], "DWM\\AccentColor"
    elif info.get("colorization"):
        info["seed"], info["source"] = info["colorization"], "DWM\\ColorizationColor"
    else:
        info["seed"], info["source"] = "#618D6A", "内置回退值"
    return info


def normalize_hex(value: str) -> str:
    v = value.strip()
    if not v.startswith("#"):
        v = "#" + v
    if len(v) == 4:
        v = "#" + "".join(ch * 2 for ch in v[1:])
    if len(v) != 7:
        raise ValueError(f"色值格式不对: {value!r}")
    return v.upper()


# --------------------------------------------------------------------------
# 3. 调色板与 MD3 方案
# --------------------------------------------------------------------------

class Palette:
    def __init__(self, name: str, hue: float, chroma: float):
        self.name = name
        self.hue = hue % 360
        self.chroma = max(0.0, chroma)
        self._cache: dict[float, str] = {}

    def tone(self, t: float) -> str:
        key = round(float(t), 2)
        if key not in self._cache:
            self._cache[key] = tone_color(key, self.chroma, self.hue)
        return self._cache[key]


def make_palettes(seed: str) -> dict[str, Palette]:
    L, C, H = lab_to_lch(rgb_to_lab(hex_to_rgb(seed)))
    if C < 4:  # 近灰色种子的色相不稳定，落到橄榄绿
        H = 140.0
    return {
        "primary": Palette("primary", H, max(C, 36.0)),
        "secondary": Palette("secondary", H, 16.0),
        "tertiary": Palette("tertiary", H + 60, 24.0),
        "quaternary": Palette("quaternary", H + 120, 30.0),
        "complement": Palette("complement", H + 180, 30.0),
        "warning": Palette("warning", 80.0, 55.0),
        "error": Palette("error", 32.0, 58.0),
        "neutral": Palette("neutral", H, 4.0),
        "neutral_variant": Palette("neutral_variant", H, 8.0),
    }


# 角色 -> (色板, 色调)。明暗两套是 MD3 基线方案。
_LIGHT_ROLES = {
    "primary": ("primary", 40), "onPrimary": ("primary", 100),
    "primaryContainer": ("primary", 90), "onPrimaryContainer": ("primary", 10),
    "secondary": ("secondary", 40), "onSecondary": ("secondary", 100),
    "secondaryContainer": ("secondary", 90), "onSecondaryContainer": ("secondary", 10),
    "tertiary": ("tertiary", 35), "onTertiary": ("tertiary", 100),
    "tertiaryContainer": ("tertiary", 90), "onTertiaryContainer": ("tertiary", 10),
    "error": ("error", 40), "onError": ("error", 100),
    "errorContainer": ("error", 90), "onErrorContainer": ("error", 10),
    "background": ("neutral", 99), "onBackground": ("neutral", 10),
    "surface": ("neutral", 98), "onSurface": ("neutral", 10),
    "surfaceVariant": ("neutral_variant", 90), "onSurfaceVariant": ("neutral_variant", 30),
    "surfaceDim": ("neutral", 86), "surfaceBright": ("neutral", 98),
    "surfaceContainerLowest": ("neutral", 100), "surfaceContainerLow": ("neutral", 96),
    "surfaceContainer": ("neutral", 94), "surfaceContainerHigh": ("neutral", 92),
    "surfaceContainerHighest": ("neutral", 90),
    "inverseSurface": ("neutral", 20), "inverseOnSurface": ("neutral", 95),
    "inversePrimary": ("primary", 80),
    "outline": ("neutral_variant", 50), "outlineVariant": ("neutral_variant", 80),
    "shadow": ("neutral", 0), "scrim": ("neutral", 0),
}

_DARK_ROLES = {
    "primary": ("primary", 80), "onPrimary": ("primary", 20),
    "primaryContainer": ("primary", 30), "onPrimaryContainer": ("primary", 90),
    "secondary": ("secondary", 80), "onSecondary": ("secondary", 20),
    "secondaryContainer": ("secondary", 30), "onSecondaryContainer": ("secondary", 90),
    "tertiary": ("tertiary", 80), "onTertiary": ("tertiary", 20),
    "tertiaryContainer": ("tertiary", 30), "onTertiaryContainer": ("tertiary", 90),
    "error": ("error", 80), "onError": ("error", 20),
    "errorContainer": ("error", 30), "onErrorContainer": ("error", 90),
    "background": ("neutral", 6), "onBackground": ("neutral", 90),
    "surface": ("neutral", 6), "onSurface": ("neutral", 90),
    "surfaceVariant": ("neutral_variant", 30), "onSurfaceVariant": ("neutral_variant", 80),
    "surfaceDim": ("neutral", 6), "surfaceBright": ("neutral", 24),
    "surfaceContainerLowest": ("neutral", 4), "surfaceContainerLow": ("neutral", 10),
    "surfaceContainer": ("neutral", 12), "surfaceContainerHigh": ("neutral", 17),
    "surfaceContainerHighest": ("neutral", 22),
    "inverseSurface": ("neutral", 90), "inverseOnSurface": ("neutral", 20),
    "inversePrimary": ("primary", 40),
    "outline": ("neutral_variant", 60), "outlineVariant": ("neutral_variant", 30),
    "shadow": ("neutral", 0), "scrim": ("neutral", 0),
}

# 语法高亮角色 -> 明/暗 (色板, 色调)
_SYNTAX_ROLES = {
    "syn.keyword": (("tertiary", 35), ("tertiary", 80)),
    "syn.string": (("primary", 35), ("primary", 80)),
    "syn.number": (("warning", 40), ("warning", 80)),
    "syn.type": (("quaternary", 30), ("quaternary", 82)),
    "syn.func": (("complement", 38), ("complement", 78)),
    "syn.constant": (("warning", 32), ("warning", 85)),
    "syn.comment": (("neutral_variant", 40), ("neutral_variant", 70)),
    "syn.operator": (("neutral_variant", 40), ("neutral_variant", 75)),
    "syn.tag": (("tertiary", 30), ("tertiary", 80)),
    "syn.attr": (("secondary", 38), ("secondary", 80)),
    "syn.punct": (("neutral_variant", 55), ("neutral_variant", 60)),
    "syn.invalid": (("error", 40), ("error", 80)),
}


def build_scheme(palettes: dict[str, Palette], mode: str) -> dict[str, str]:
    roles = _LIGHT_ROLES if mode == "light" else _DARK_ROLES
    scheme = {}
    for name, (pal, tone) in roles.items():
        scheme[name] = palettes[pal].tone(tone)
    idx = 0 if mode == "light" else 1
    for name, spec in _SYNTAX_ROLES.items():
        pal, tone = spec[idx]
        scheme[name] = palettes[pal].tone(tone)
    scheme["warning"] = palettes["warning"].tone(40 if mode == "light" else 80)
    scheme["quaternary"] = palettes["quaternary"].tone(40 if mode == "light" else 80)
    return scheme


def ansi_colors(palettes: dict[str, Palette], mode: str) -> dict[str, str]:
    dark = mode == "dark"
    hue = palettes["primary"].hue
    chroma = max(26.0, min(46.0, palettes["primary"].chroma * 0.9))
    normal = 78 if dark else 38
    bright = 86 if dark else 30
    pairs = [
        ("black", "neutral", hue, 90 if dark else 20),
        ("red", None, 32.0, normal),
        ("green", "primary", hue, normal),
        ("yellow", None, 80.0, normal),
        ("blue", None, 250.0, normal),
        ("magenta", None, 330.0, normal),
        ("cyan", None, 200.0, normal),
        ("white", "neutral", hue, 88 if dark else 92),
    ]
    out = {}
    for name, pal_name, h, tone in pairs:
        if pal_name:
            base = palettes[pal_name].tone(tone)
            hi = palettes[pal_name].tone(bright if dark else max(0, tone - 12))
        else:
            base = tone_color(normal, chroma, h)
            hi = tone_color(bright, chroma, h)
        out[f"terminal.ansi{name[:1].upper()}{name[1:]}"] = base
        out[f"terminal.ansiBright{name[:1].upper()}{name[1:]}"] = hi
    return out


# --------------------------------------------------------------------------
# 4. VS Code 主题
# --------------------------------------------------------------------------

_COMMON_COLORS = {
    "foreground": "onSurface",
    "descriptionForeground": "onSurfaceVariant",
    "errorForeground": "error",
    "focusBorder": "primary",
    "widget.border": "outlineVariant",
    "selection.background": "primary",
    "icon.foreground": "onSurfaceVariant",
    "textLink.foreground": "primary",
    "textLink.activeForeground": "primary",
    "textPreformat.foreground": "tertiary",
    "textBlockQuote.background": "surfaceContainerLow",
    "textBlockQuote.border": "outlineVariant",
    "textSeparator.foreground": "outlineVariant",
    "sash.hoverBorder": "primary",
    "activityBar.background": "surfaceContainer",
    "activityBar.foreground": "onSurface",
    "activityBar.inactiveForeground": "onSurfaceVariant",
    "activityBar.border": "outlineVariant",
    "activityBarBadge.background": "primary",
    "activityBarBadge.foreground": "onPrimary",
    "activityBar.activeBorder": "primary",
    "sideBar.background": "surfaceContainerLow",
    "sideBar.foreground": "onSurfaceVariant",
    "sideBar.border": "outlineVariant",
    "sideBarTitle.foreground": "onSurface",
    "sideBarSectionHeader.background": "surfaceContainer",
    "sideBarSectionHeader.foreground": "onSurface",
    "sideBarSectionHeader.border": "outlineVariant",
    "list.activeSelectionBackground": "secondaryContainer",
    "list.activeSelectionForeground": "onSecondaryContainer",
    "list.inactiveSelectionBackground": "surfaceContainerHigh",
    "list.inactiveSelectionForeground": "onSurface",
    "list.hoverBackground": "surfaceContainerHigh",
    "list.hoverForeground": "onSurface",
    "list.focusBackground": "secondaryContainer",
    "list.focusForeground": "onSecondaryContainer",
    "list.focusOutline": "primary",
    "list.highlightForeground": "primary",
    "list.errorForeground": "error",
    "list.warningForeground": "warning",
    "editor.background": "surface",
    "editor.foreground": "onSurface",
    "editorLineNumber.foreground": "outline",
    "editorLineNumber.activeForeground": "onSurface",
    "editorCursor.foreground": "primary",
    "editorLink.activeForeground": "primary",
    "editorBracketMatch.border": "primary",
    "editorCodeLens.foreground": "outline",
    "editorLightBulb.foreground": "warning",
    "editorLightBulbAutoFix.foreground": "primary",
    "editorError.foreground": "error",
    "editorWarning.foreground": "warning",
    "editorInfo.foreground": "primary",
    "editorGutter.background": "surface",
    "editorGutter.modifiedBackground": "tertiary",
    "editorGutter.addedBackground": "primary",
    "editorGutter.deletedBackground": "error",
    "editorWidget.background": "surfaceContainerHigh",
    "editorWidget.foreground": "onSurface",
    "editorWidget.border": "outlineVariant",
    "editorSuggestWidget.background": "surfaceContainerHigh",
    "editorSuggestWidget.border": "outlineVariant",
    "editorSuggestWidget.foreground": "onSurface",
    "editorSuggestWidget.selectedBackground": "secondaryContainer",
    "editorSuggestWidget.selectedForeground": "onSecondaryContainer",
    "editorSuggestWidget.highlightForeground": "primary",
    "editorHoverWidget.background": "surfaceContainerHigh",
    "editorHoverWidget.foreground": "onSurface",
    "editorHoverWidget.border": "outlineVariant",
    "editorGroup.border": "outlineVariant",
    "editorGroupHeader.tabsBackground": "surfaceContainerLow",
    "editorGroupHeader.tabsBorder": "outlineVariant",
    "editorGroupHeader.noTabsBackground": "surface",
    "tab.activeBackground": "surface",
    "tab.activeForeground": "onSurface",
    "tab.inactiveBackground": "surfaceContainerLow",
    "tab.inactiveForeground": "onSurfaceVariant",
    "tab.activeBorderTop": "primary",
    "tab.unfocusedActiveBorderTop": "outlineVariant",
    "tab.hoverBackground": "surfaceContainerHigh",
    "tab.unfocusedHoverBackground": "surfaceContainer",
    "panel.background": "surfaceContainerLow",
    "panel.border": "outlineVariant",
    "panelTitle.activeForeground": "onSurface",
    "panelTitle.activeBorder": "primary",
    "panelTitle.inactiveForeground": "onSurfaceVariant",
    "panelSection.border": "outlineVariant",
    "panelSectionHeader.background": "surfaceContainer",
    "statusBar.background": "surfaceContainerHigh",
    "statusBar.foreground": "onSurfaceVariant",
    "statusBar.border": "outlineVariant",
    "statusBar.noFolderBackground": "surfaceContainerHigh",
    "statusBar.debuggingBackground": "error",
    "statusBar.debuggingForeground": "onError",
    "statusBarItem.remoteBackground": "primary",
    "statusBarItem.remoteForeground": "onPrimary",
    "statusBarItem.errorBackground": "error",
    "statusBarItem.errorForeground": "onError",
    "titleBar.activeBackground": "surfaceContainer",
    "titleBar.activeForeground": "onSurface",
    "titleBar.inactiveBackground": "surfaceContainerLow",
    "titleBar.inactiveForeground": "onSurfaceVariant",
    "titleBar.border": "outlineVariant",
    "menubar.selectionBackground": "surfaceContainerHigh",
    "menubar.selectionForeground": "onSurface",
    "menu.background": "surfaceContainer",
    "menu.foreground": "onSurface",
    "menu.selectionBackground": "secondaryContainer",
    "menu.selectionForeground": "onSecondaryContainer",
    "menu.border": "outlineVariant",
    "menu.separatorBackground": "outlineVariant",
    "input.background": "surfaceContainerHighest",
    "input.foreground": "onSurface",
    "input.border": "outline",
    "input.placeholderForeground": "onSurfaceVariant",
    "inputOption.activeBackground": "primary",
    "inputOption.activeBorder": "primary",
    "inputOption.activeForeground": "onSurface",
    "button.background": "primary",
    "button.foreground": "onPrimary",
    "button.secondaryBackground": "secondaryContainer",
    "button.secondaryForeground": "onSecondaryContainer",
    "badge.background": "error",
    "badge.foreground": "onError",
    "dropdown.background": "surfaceContainer",
    "dropdown.foreground": "onSurface",
    "dropdown.border": "outlineVariant",
    "checkbox.background": "surfaceContainerHighest",
    "checkbox.border": "outline",
    "pickerGroup.foreground": "primary",
    "pickerGroup.border": "outlineVariant",
    "breadcrumb.foreground": "onSurfaceVariant",
    "breadcrumb.background": "surface",
    "breadcrumb.focusForeground": "onSurface",
    "breadcrumb.activeSelectionForeground": "primary",
    "peekView.border": "primary",
    "peekViewEditor.background": "surfaceContainerLow",
    "peekViewResult.background": "surfaceContainer",
    "peekViewResult.selectionBackground": "secondaryContainer",
    "peekViewResult.selectionForeground": "onSecondaryContainer",
    "gitDecoration.addedResourceForeground": "primary",
    "gitDecoration.modifiedResourceForeground": "tertiary",
    "gitDecoration.deletedResourceForeground": "error",
    "gitDecoration.untrackedResourceForeground": "onSurfaceVariant",
    "gitDecoration.conflictingResourceForeground": "error",
    "terminal.background": "surface",
    "terminal.foreground": "onSurface",
    "terminalCursor.foreground": "primary",
    "extensionButton.prominentBackground": "primary",
    "extensionButton.prominentForeground": "onPrimary",
    "editorStickyScroll.background": "surfaceContainerLow",
    "editorStickyScrollHover.background": "surfaceContainerHigh",
    "notifications.background": "surfaceContainerHigh",
    "notifications.border": "outlineVariant",
    "notificationCenterHeader.background": "surfaceContainer",
    "notificationLink.foreground": "primary",
    "symbolIcon.classForeground": "quaternary",
    "symbolIcon.functionForeground": "quaternary",
    "symbolIcon.methodForeground": "quaternary",
    "symbolIcon.variableForeground": "onSurface",
    "symbolIcon.propertyForeground": "secondary",
}

_EDITOR_OVERLAYS = {
    "widget.shadow": ("#000000", 36, 16),
    "scrollbar.shadow": ("#000000", 30, 12),
    "editor.selectionBackground": ("primary", 26, 30),
    "editor.inactiveSelectionBackground": ("primary", 12, 14),
    "editor.selectionHighlightBackground": ("primary", 16, 18),
    "editor.wordHighlightBackground": ("tertiary", 18, 20),
    "editor.wordHighlightStrongBackground": ("tertiary", 28, 30),
    "editor.findMatchBackground": ("tertiary", 42, 30),
    "editor.findMatchHighlightBackground": ("tertiary", 22, 16),
    "editor.findRangeHighlightBackground": ("tertiary", 14, 10),
    "editor.hoverHighlightBackground": ("primary", 16, 18),
    "editorBracketMatch.background": ("primary", 18, 20),
    "editorWhitespace.foreground": ("outlineVariant", 70, 60),
    "editorIndentGuide.background1": ("outlineVariant", 60, 50),
    "editorIndentGuide.activeBackground1": ("outline", 90, 80),
    "editorRuler.foreground": ("outlineVariant", 50, 45),
    "editorOverviewRuler.border": ("outlineVariant", 70, 60),
    "scrollbarSlider.background": ("onSurface", 18, 16),
    "scrollbarSlider.hoverBackground": ("onSurface", 28, 26),
    "scrollbarSlider.activeBackground": ("onSurface", 36, 34),
    "statusBarItem.hoverBackground": ("onSurface", 8, 10),
    "diffEditor.insertedLineBackground": ("primary", 10, 12),
    "diffEditor.insertedTextBackground": ("primary", 22, 26),
    "diffEditor.removedLineBackground": ("error", 10, 12),
    "diffEditor.removedTextBackground": ("error", 22, 26),
    "list.filterMatchBackground": ("tertiary", 26, 22),
    "peekViewEditor.matchHighlightBackground": ("tertiary", 30, 26),
    "peekViewResult.matchHighlightBackground": ("tertiary", 30, 26),
    "gitDecoration.ignoredResourceForeground": ("onSurfaceVariant", 65, 55),
}


def vscode_colors(scheme: dict[str, str], mode: str) -> dict[str, str]:
    dark = mode == "dark"
    colors: dict[str, str] = {}
    for key, role in _COMMON_COLORS.items():
        colors[key] = scheme[role]
    colors["editor.lineHighlightBackground"] = scheme["surfaceContainerLow"]

    for key, spec in _EDITOR_OVERLAYS.items():
        role, alpha_dark, alpha_light = spec
        alpha = alpha_dark if dark else alpha_light
        base = scheme[role] if role != "#000000" else "#000000"
        colors[key] = hex8(base, alpha)

    colors["button.hoverBackground"] = mix(scheme["primary"], scheme["onPrimary"], 0.10)
    colors["button.secondaryHoverBackground"] = mix(scheme["secondaryContainer"], scheme["onSecondaryContainer"], 0.08)
    colors["list.focusOutline"] = scheme["primary"]
    colors["inputOption.activeBackground"] = hex8(scheme["primary"], 22)
    colors["extensionButton.prominentHoverBackground"] = mix(scheme["primary"], scheme["onPrimary"], 0.12)
    colors["editorGutter.foldingControlForeground"] = scheme["onSurfaceVariant"]
    colors["editor.foldBackground"] = hex8(scheme["primary"], 12)
    colors["editor.rangeHighlightBackground"] = hex8(scheme["primary"], 12)
    return colors


def token_rules(scheme: dict[str, str]) -> list[dict]:
    s = scheme
    def rule(scopes, color, style=None):
        settings: dict = {"foreground": color}
        if style:
            settings["fontStyle"] = style
        return {"scope": scopes, "settings": settings}

    return [
        rule(["comment", "punctuation.definition.comment", "string.comment"], s["syn.comment"], "italic"),
        rule(["string", "string.quoted", "string.template", "punctuation.definition.string",
              "constant.other.symbol", "string.unquoted"], s["syn.string"]),
        rule(["string.regexp", "string.regexp.group"], s["syn.keyword"]),
        rule(["constant.numeric", "constant.language", "constant.character", "support.constant"],
             s["syn.number"]),
        rule(["keyword", "keyword.control", "keyword.operator.new", "keyword.operator.expression",
              "keyword.other", "storage", "storage.type", "storage.modifier"], s["syn.keyword"]),
        rule(["entity.name.type", "entity.name.class", "entity.name.struct", "entity.name.interface",
              "entity.name.enum", "entity.name.namespace", "entity.name.type.class",
              "support.type", "support.class", "storage.type.primitive"], s["syn.type"]),
        rule(["entity.name.function", "support.function", "meta.function-call",
              "entity.name.function.member", "support.function.builtin"], s["syn.func"]),
        rule(["variable", "variable.other", "variable.other.readwrite", "variable.language",
              "variable.other.object"], s["onSurface"]),
        rule(["variable.parameter", "variable.other.constant", "variable.other.enummember",
              "constant.other.enum"], s["syn.constant"]),
        rule(["variable.other.property", "meta.object-literal.key", "support.type.property-name",
              "entity.name.tag.css"], s["syn.attr"]),
        rule(["keyword.operator", "punctuation.separator", "punctuation.term"], s["syn.operator"]),
        rule(["punctuation", "meta.brace", "punctuation.definition.tag"], s["syn.punct"]),
        rule(["entity.name.tag", "meta.tag", "entity.name.tag.html", "entity.name.tag.xml"],
             s["syn.tag"]),
        rule(["entity.other.attribute-name", "meta.attribute"], s["syn.attr"]),
        rule(["invalid", "invalid.illegal", "invalid.deprecated"], s["syn.invalid"]),
        rule(["markup.heading", "entity.name.section"], s["syn.type"], "bold"),
        rule(["markup.bold"], s["onSurface"], "bold"),
        rule(["markup.italic"], s["onSurface"], "italic"),
        rule(["markup.inline.raw", "markup.fenced_code.block"], s["syn.string"]),
        rule(["markup.inserted"], s["syn.string"]),
        rule(["markup.deleted"], s["syn.invalid"]),
        rule(["markup.changed"], s["syn.keyword"]),
        rule(["markup.underline.link"], s["primary"]),
        rule(["support.type.property-name.json", "meta.structure.dictionary.key.json"], s["syn.attr"]),
        rule(["keyword.other.unit"], s["syn.number"]),
        rule(["entity.name.function.decorator", "meta.decorator"], s["syn.func"]),
        rule(["constant.other.color.rgb-value", "support.constant.color"], s["syn.number"]),
        rule(["punctuation.definition.heading", "punctuation.definition.list"], s["syn.punct"]),
        rule(["meta.preprocessor", "keyword.control.import", "keyword.control.from"], s["syn.keyword"]),
        rule(["entity.name.function.preprocessor"], s["syn.func"]),
    ]


def semantic_rules(scheme: dict[str, str]) -> dict[str, dict]:
    s = scheme
    return {
        "namespace": {"foreground": s["syn.type"]},
        "type": {"foreground": s["syn.type"]},
        "class": {"foreground": s["syn.type"]},
        "enum": {"foreground": s["syn.type"]},
        "interface": {"foreground": s["syn.type"]},
        "struct": {"foreground": s["syn.type"]},
        "typeParameter": {"foreground": s["syn.type"]},
        "function": {"foreground": s["syn.func"]},
        "method": {"foreground": s["syn.func"]},
        "macro": {"foreground": s["syn.func"]},
        "variable": {"foreground": s["onSurface"]},
        "parameter": {"foreground": s["onSurfaceVariant"]},
        "property": {"foreground": s["syn.attr"]},
        "enumMember": {"foreground": s["syn.constant"]},
        "event": {"foreground": s["syn.func"]},
        "operator": {"foreground": s["syn.operator"]},
        "keyword": {"foreground": s["syn.keyword"]},
        "string": {"foreground": s["syn.string"]},
        "number": {"foreground": s["syn.number"]},
        "comment": {"foreground": s["syn.comment"], "italic": True},
        "*.deprecated": {"strikethrough": True},
        "*.static": {"italic": True},
        "*.readonly": {"underline": True},
    }


def build_vscode_theme(scheme: dict[str, str], mode: str, seed: str, palettes: dict[str, Palette]) -> dict:
    label = "Monet Light" if mode == "light" else "Monet Dark"
    theme = {
        "name": label,
        "type": mode,
        "semanticHighlighting": True,
        "colors": vscode_colors(scheme, mode),
        "tokenColors": token_rules(scheme),
        "semanticTokenColors": semantic_rules(scheme),
    }
    colors = theme["colors"]
    colors.update(ansi_colors(palettes, mode))
    return theme


def extension_manifest() -> dict:
    return {
        "name": "monet-material-theme",
        "displayName": "Monet Material",
        "description": "由 Windows 主题色推导的 Monet / Material Design 3 明暗双主题",
        "version": "0.1.0",
        "publisher": "pattisland",
        "engines": {"vscode": "^1.80.0"},
        "categories": ["Themes"],
        "keywords": ["theme", "material", "monet", "md3"],
        "contributes": {
            "themes": [
                {"label": "Monet Light", "uiTheme": "vs", "path": "./themes/monet-light-color-theme.json"},
                {"label": "Monet Dark", "uiTheme": "vs-dark", "path": "./themes/monet-dark-color-theme.json"},
            ]
        },
    }


# --------------------------------------------------------------------------
# 5. Visual Studio .vssettings
# --------------------------------------------------------------------------

VS_THEME_DARK = "{1DED0138-47CE-435E-84EF-9EC1F439B749}"
VS_THEME_LIGHT = "{DE3DBBCD-F642-433C-8353-8F1DF4370ABA}"
VS_TEXT_EDITOR_CATEGORY = "{A27B4E24-A735-4D1D-B8E7-9716E1E3D8E0}"

# .vssettings 的颜色按 Windows COLORREF（0x00BBGGRR）序列化。
# 若某些 VS 版本按 RGB 写出，把这里改成 "rgb" 或运行时加 --vs-order rgb。
VS_COLOR_ORDER = "bgr"


def _vs_color(value: str) -> str:
    r, g, b = (round(c * 255) for c in hex_to_rgb(value))
    if VS_COLOR_ORDER == "rgb":
        return f"0x00{r:02X}{g:02X}{b:02X}"
    return f"0x00{b:02X}{g:02X}{r:02X}"


def vs_items(scheme: dict[str, str], mode: str) -> list[tuple[str, str, str | None]]:
    s = scheme
    bg = s["surface"]
    sel_bg = mix(s["surface"], s["primary"], 0.22)
    line_bg = s["surfaceContainerLow"]
    items = [
        ("Plain Text", s["onSurface"], bg),
        ("Selected Text", s["onSurface"], sel_bg),
        ("Inactive Selected Text", s["onSurface"], mix(s["surface"], s["primary"], 0.12)),
        ("Comment", s["syn.comment"], None),
        ("String", s["syn.string"], None),
        ("Number", s["syn.number"], None),
        ("Keyword", s["syn.keyword"], None),
        ("Preprocessor Keyword", s["syn.keyword"], None),
        ("Operator", s["syn.operator"], None),
        ("Operator - Overloaded", s["syn.operator"], None),
        ("Class", s["syn.type"], None),
        ("Struct", s["syn.type"], None),
        ("Interface", s["syn.type"], None),
        ("Enum", s["syn.type"], None),
        ("Delegate", s["syn.type"], None),
        ("Type Parameter", s["syn.type"], None),
        ("Namespace", s["syn.type"], None),
        ("Enum Member", s["syn.constant"], None),
        ("Constant", s["syn.constant"], None),
        ("Function", s["syn.func"], None),
        ("Function - Overloaded", s["syn.func"], None),
        ("Function  - Overloaded", s["syn.func"], None),
        ("Local Variable", s["onSurface"], None),
        ("Parameter", s["onSurface"], None),
        ("Field", s["onSurface"], None),
        ("Property", s["syn.attr"], None),
        ("Event", s["syn.func"], None),
        ("Identifier", s["onSurface"], None),
        ("XML Doc Comment", s["syn.comment"], None),
        ("XML Doc Tag", s["syn.tag"], None),
        ("XML Comment", s["syn.comment"], None),
        ("XML Tag Name", s["syn.tag"], None),
        ("XML Attribute", s["syn.attr"], None),
        ("XML Attribute Quotes", s["syn.string"], None),
        ("HTML Element Name", s["syn.tag"], None),
        ("HTML Attribute Name", s["syn.attr"], None),
        ("HTML Attribute Value", s["syn.string"], None),
        ("HTML Server Side Script", s["syn.func"], None),
        ("CSS Class Name", s["syn.func"], None),
        ("CSS Property Name", s["syn.attr"], None),
        ("CSS Property Value", s["syn.string"], None),
        ("XAML Name", s["syn.tag"], None),
        ("XAML Attribute", s["syn.attr"], None),
        ("XAML Attribute Quotes", s["syn.string"], None),
        ("XAML Delimiter", s["syn.punct"], None),
        ("XAML Keyword", s["syn.keyword"], None),
        ("XAML Comment", s["syn.comment"], None),
        ("XAML Text", s["onSurface"], None),
    ]
    return items


def build_vssettings(scheme: dict[str, str], mode: str, seed: str) -> str:
    theme_id = VS_THEME_DARK if mode == "dark" else VS_THEME_LIGHT
    label = "Monet Light" if mode == "light" else "Monet Dark"
    lines = [
        '<?xml version="1.0" encoding="us-ascii"?>',
        "<UserSettings>",
        '\t<ApplicationIdentity version="18.0"/>',
        '\t<Category name="Environment_Group" RegisteredName="Environment_Group">',
        '\t\t<Category name="Environment_FontsAndColors" Category="{1EDA5DD4-927A-43a7-810E-7FD247D0DA1D}"'
        ' Package="{DA9FB551-C724-11d0-AE1F-00A0C90FFFC3}" RegisteredName="Environment_FontsAndColors"'
        ' PackageName="Visual Studio Environment Package">',
        '\t\t\t<PropertyValue name="Version">2</PropertyValue>',
        '\t\t\t<FontsAndColors Version="2.0">',
        f'\t\t\t\t<Theme Id="{theme_id}"/>',
        "\t\t\t\t<Categories>",
        f'\t\t\t\t\t<Category GUID="{VS_TEXT_EDITOR_CATEGORY}" FontIsDefault="Yes">',
        "\t\t\t\t\t\t<Items>",
    ]
    seen = set()
    for name, fg, bg in vs_items(scheme, mode):
        if name in seen:
            continue
        seen.add(name)
        attrs = f'<Item Name="{name}" Foreground="{_vs_color(fg)}"'
        if bg:
            attrs += f' Background="{_vs_color(bg)}"'
        attrs += ' Bold="No"/>'
        lines.append("\t\t\t\t\t\t\t" + attrs)
    lines += [
        "\t\t\t\t\t\t</Items>",
        "\t\t\t\t\t</Category>",
        "\t\t\t\t</Categories>",
        "\t\t\t</FontsAndColors>",
        "\t\t</Category>",
        "\t</Category>",
        "</UserSettings>",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 6. 预览 HTML
# --------------------------------------------------------------------------

def preview_html(schemes: dict[str, dict], seed: str) -> str:
    pairs = [
        ("primary", "primary", "onPrimary"),
        ("primary container", "primaryContainer", "onPrimaryContainer"),
        ("secondary", "secondary", "onSecondary"),
        ("secondary container", "secondaryContainer", "onSecondaryContainer"),
        ("tertiary", "tertiary", "onTertiary"),
        ("tertiary container", "tertiaryContainer", "onTertiaryContainer"),
        ("error", "error", "onError"),
        ("warning", "warning", "surface"),
        ("quaternary", "quaternary", "surface"),
        ("surface", "surface", "onSurface"),
        ("surface variant", "surfaceVariant", "onSurfaceVariant"),
        ("surface container", "surfaceContainer", "onSurface"),
        ("surface container high", "surfaceContainerHigh", "onSurface"),
        ("surface container highest", "surfaceContainerHighest", "onSurface"),
        ("outline", "outline", "surface"),
        ("outline variant", "outlineVariant", "surface"),
    ]

    def chips(scheme: dict[str, str]) -> str:
        rows = []
        for label, bg_role, fg_role in pairs:
            bg, fg = scheme[bg_role], scheme[fg_role]
            rows.append(
                f'<div class="chip" style="background:{bg};color:{fg}">'
                f'<span class="role">{label}</span>'
                f'<span class="hex">{bg}</span></div>'
            )
        return "\n".join(rows)

    def syntax(scheme: dict[str, str]) -> str:
        items = [
            ("keyword", scheme["syn.keyword"]),
            ("string", scheme["syn.string"]),
            ("number", scheme["syn.number"]),
            ("type", scheme["syn.type"]),
            ("function", scheme["syn.func"]),
            ("comment", scheme["syn.comment"]),
        ]
        dots = "".join(
            f'<span class="dot" style="background:{color}"></span>{name}&nbsp;&nbsp;'
            for name, color in items
        )
        return f'<div class="syntax" style="color:{scheme["onSurfaceVariant"]}">{dots}</div>'

    def code(scheme: dict[str, str]) -> str:
        s = scheme

        def sp(color: str, text: str, extra: str = "") -> str:
            return f'<span style="color:{color}{extra}">{text}</span>'

        lines = [
            sp(s["syn.keyword"], "def") + " " + sp(s["syn.func"], "monet")
            + sp(s["syn.punct"], "(") + sp(s["onSurface"], "seed") + sp(s["syn.punct"], ")") + sp(s["syn.punct"], ":"),
            "    " + sp(s["syn.comment"], "# 从系统强调色推导整条色板", ";font-style:italic"),
            "    " + sp(s["onSurface"], "hue, chroma, tone") + " " + sp(s["syn.operator"], "=")
            + " " + sp(s["syn.func"], "extract") + sp(s["syn.punct"], "(") + sp(s["onSurface"], "seed") + sp(s["syn.punct"], ")"),
            "    " + sp(s["onSurface"], "palette") + " " + sp(s["syn.operator"], "=") + " " + sp(s["syn.punct"], "[")
            + sp(s["syn.func"], "mix") + sp(s["syn.punct"], "(") + sp(s["onSurface"], "hue, tone") + sp(s["syn.punct"], ")")
            + " " + sp(s["syn.keyword"], "for") + " " + sp(s["onSurface"], "tone")
            + " " + sp(s["syn.keyword"], "in") + " " + sp(s["syn.constant"], "TONES") + sp(s["syn.punct"], "]"),
            "    " + sp(s["syn.keyword"], "return") + " " + sp(s["syn.type"], "Theme") + sp(s["syn.punct"], "(")
            + sp(s["onSurface"], "primary") + sp(s["syn.operator"], "=") + sp(s["syn.string"], '"#2D6A3E"') + sp(s["syn.punct"], ")"),
            "",
            sp(s["syn.keyword"], "class") + " " + sp(s["syn.type"], "Palette") + sp(s["syn.punct"], ":"),
            "    " + sp(s["syn.keyword"], "pass"),
        ]
        return f'<pre style="background:{s["surface"]};color:{s["onSurface"]}">' + "\n".join(lines) + "</pre>"

    light, dark = schemes["light"], schemes["dark"]
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Monet 主题预览</title>
<style>
 body {{ margin:0; padding:36px; background:#0b0d0b; color:#e6e1e5;
        font:15px/1.5 "Segoe UI","Microsoft YaHei UI",system-ui,sans-serif; }}
 h1 {{ font-size:22px; font-weight:600; margin:0 0 6px; }}
 .sub {{ color:#a8a2a6; margin-bottom:26px; font-size:13px; }}
 .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:26px; align-items:start; }}
 .panel {{ border-radius:32px; padding:22px; }}
 .light {{ background:{light["surface"]}; color:{light["onSurface"]}; }}
 .dark  {{ background:{dark["surface"]}; color:{dark["onSurface"]}; }}
 .panel h2 {{ font-size:16px; margin:0 0 16px; font-weight:600; }}
 .chips {{ display:grid; grid-template-columns:repeat(2,1fr); gap:8px; }}
 .chip {{ border-radius:14px; padding:10px 12px; font-size:11px; min-height:54px;
         display:flex; flex-direction:column; justify-content:space-between; }}
 .chip .hex {{ font-family:Consolas,monospace; opacity:.85; }}
 .syntax {{ margin:16px 0 0; font-size:12px; display:flex; flex-wrap:wrap;
           gap:8px 14px; align-items:center; }}
 .dot {{ display:inline-block; width:10px; height:10px; border-radius:50%;
        margin-right:5px; vertical-align:middle; }}
 pre {{ margin:14px 0 0; padding:16px; border-radius:18px; overflow:auto;
        font:13px/1.75 Consolas,"Cascadia Mono",monospace; }}
</style></head><body>
<h1>Monet 主题预览</h1>
<div class="sub">种子 {seed} · MD3 色调梯 · 色块底色为容器色、文字为对应的 on 色（用于核对对比度）</div>
<div class="grid">
  <div class="panel light"><h2>Monet Light</h2><div class="chips">{chips(light)}</div>{syntax(light)}{code(light)}</div>
  <div class="panel dark"><h2>Monet Dark</h2><div class="chips">{chips(dark)}</div>{syntax(dark)}{code(dark)}</div>
</div>
</body></html>
"""
# --------------------------------------------------------------------------# --------------------------------------------------------------------------
# 7. 应用 / 输出
# --------------------------------------------------------------------------

def vscode_settings_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Code" / "User" / "settings.json"


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise SystemExit(f"settings.json 不是合法 JSON，已中止：{path}")


def save_settings(path: Path, data: dict, backup: bool = True) -> Path | None:
    backup_path = None
    if backup and path.exists():
        backup_path = path.with_name(f"settings.json.monet-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    return backup_path


def apply_vscode_live(theme: dict, customizations: dict, base_theme: str) -> tuple[Path, Path | None]:
    path = vscode_settings_path()
    data = load_settings(path)
    data["workbench.colorTheme"] = base_theme
    data["workbench.colorCustomizations"] = customizations["workbench"]
    token = data.get("editor.tokenColorCustomizations")
    if not isinstance(token, dict) or token.get("textMateRules") is None:
        token = {}
    token["textMateRules"] = customizations["token"]
    data["editor.tokenColorCustomizations"] = token
    backup = save_settings(path, data)
    return path, backup


def install_extension(version: str = "0.1.0") -> Path:
    ext_root = Path(os.environ.get("USERPROFILE", Path.home())) / ".vscode" / "extensions"
    target = ext_root / f"pattisland.monet-material-theme-{version}"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    (target / "package.json").write_text(json.dumps(extension_manifest(), ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copytree(OUT / "vscode" / "themes", target / "themes")
    return target


def write_outputs(seed: str, info: dict) -> dict:
    palettes = make_palettes(seed)
    schemes = {m: build_scheme(palettes, m) for m in ("light", "dark")}

    vscode_dir = OUT / "vscode"
    themes_dir = vscode_dir / "themes"
    vs_dir = OUT / "vs"
    for d in (themes_dir, vs_dir):
        d.mkdir(parents=True, exist_ok=True)

    customizations = {}
    for mode in ("light", "dark"):
        theme = build_vscode_theme(schemes[mode], mode, seed, palettes)
        (themes_dir / f"monet-{mode}-color-theme.json").write_text(
            json.dumps(theme, ensure_ascii=False, indent=2), encoding="utf-8")
        customizations[mode] = {
            "workbench": theme["colors"],
            "token": theme["tokenColors"],
        }
        (vscode_dir / f"color-customizations.{mode}.json").write_text(
            json.dumps({
                "workbench.colorCustomizations": theme["colors"],
                "editor.tokenColorCustomizations": {"textMateRules": theme["tokenColors"]},
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        (vs_dir / f"Monet-{'Light' if mode == 'light' else 'Dark'}.vssettings").write_text(
            build_vssettings(schemes[mode], mode, seed), encoding="us-ascii")

    (vscode_dir / "package.json").write_text(
        json.dumps(extension_manifest(), ensure_ascii=False, indent=2), encoding="utf-8")

    palette_dump = {"seed": seed, "source": info.get("source"), "variants": schemes}
    (OUT / "palette.json").write_text(json.dumps(palette_dump, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "preview.html").write_text(preview_html(schemes, seed), encoding="utf-8")

    return {"schemes": schemes, "customizations": customizations, "palettes": palettes}


def check_contrast(schemes: dict[str, dict]) -> list[tuple[str, str, float]]:
    checks = [
        ("onSurface/surface", "onSurface", "surface"),
        ("onPrimary/primary", "onPrimary", "primary"),
        ("onPrimaryContainer/primaryContainer", "onPrimaryContainer", "primaryContainer"),
        ("onSecondaryContainer/secondaryContainer", "onSecondaryContainer", "secondaryContainer"),
        ("onTertiaryContainer/tertiaryContainer", "onTertiaryContainer", "tertiaryContainer"),
        ("onSurfaceVariant/surface", "onSurfaceVariant", "surface"),
    ]
    rows = []
    for mode, s in schemes.items():
        for label, fg, bg in checks:
            rows.append((f"{mode} {label}", s[fg], round(contrast(s[fg], s[bg]), 2)))
    return rows


def print_info(info: dict) -> None:
    print("Windows 主题检测")
    print(f"  种子色      : {info['seed']}  (来源: {info['source']})")
    print(f"  AccentColor : {info.get('accent_menu')}")
    print(f"  Colorization: {info.get('colorization')}")
    print(f"  AccentPalette: {info.get('accent_palette')}")
    print(f"  应用浅色模式: {info['light']}")


def main(argv: list[str] | None = None) -> int:
    global OUT
    ap = argparse.ArgumentParser(description="生成 Monet / MD3 明暗主题（VS Code + Visual Studio；Android Studio 见 as_theme_pkg.py）")
    ap.add_argument("--seed", help="覆盖种子色，如 #618D6A")
    ap.add_argument("--info", action="store_true", help="只打印检测到的系统颜色")
    ap.add_argument("--out", default=str(OUT), help="输出目录（默认 ./out）")
    ap.add_argument("--apply-vscode", choices=["live", "theme"], help="写入 VS Code 设置或安装扩展")
    ap.add_argument("--open-preview", action="store_true", help="生成后打开预览页")
    ap.add_argument("--vs-order", choices=["bgr", "rgb"], default="bgr",
                    help=".vssettings 的颜色字节序，默认 bgr（COLORREF）")
    args = ap.parse_args(argv)
    OUT = Path(args.out)
    global VS_COLOR_ORDER
    VS_COLOR_ORDER = args.vs_order
    info = detect_windows_theme(args.seed)
    if args.info:
        print_info(info)
        return 0

    result = write_outputs(info["seed"], info)
    schemes = result["schemes"]
    print_info(info)
    print()
    print("已生成：")
    for path in sorted(OUT.rglob("*")):
        if path.is_file():
            print(f"  {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    print()
    print("对比度自检（WCAG，正文建议 ≥ 4.5）：")
    for label, color, ratio in check_contrast(schemes):
        flag = "OK " if ratio >= 4.5 else "LOW"
        print(f"  {flag} {label:<40} {color}  {ratio}")
    print()

    if args.apply_vscode == "live":
        mode = "light" if info["light"] else "dark"
        base = "Default Light Modern" if mode == "light" else "Default Dark Modern"
        path, backup = apply_vscode_live(
            build_vscode_theme(schemes[mode], mode, info["seed"], result["palettes"]),
            result["customizations"][mode],
            base,
        )
        print(f"已写入 {path}（立即生效，立即生效的只有 colorCustomizations）")
        if backup:
            print(f"原文件备份：{backup}")
    elif args.apply_vscode == "theme":
        target = install_extension()
        path = vscode_settings_path()
        data = load_settings(path)
        data["workbench.colorTheme"] = "Monet Light" if info["light"] else "Monet Dark"
        backup = save_settings(path, data)
        print(f"已安装扩展到 {target}")
        print(f"已切换 {path} 的 workbench.colorTheme（需要 Developer: Reload Window）")
        if backup:
            print(f"原文件备份：{backup}")

    if args.open_preview:
        os.startfile(OUT / "preview.html")  # noqa: S606
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
