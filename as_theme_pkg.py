#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
as_theme_pkg.py — 把 Monet / Material Design 3 色板套到 Android Studio 上。

做法和 vs_theme_pkg.py 一样：不自己发明主题格式，直接读取 Android Studio
自带的 Islands Dark / Islands Light 主题（含父主题链）和编辑器配色方案，
只重上色，再打包成标准的本机主题插件：

    themes/monet-dark.theme.json      UI 主题（Islands Dark 的完整重上色版）
    themes/monet-light.theme.json     UI 主题（Islands Light）
    colorSchemes/MonetDark.xml        编辑器配色（Islands Dark → Darcula 链）
    colorSchemes/MonetLight.xml       编辑器配色（Light → Default 链）
    META-INF/plugin.xml               themeProvider + editorScheme 资源声明

插件会被装进 %APPDATA%\\Google\\<数据目录>\\plugins\\MonetTheme\\lib\\，
并把主题选择写进 options\\laf.xml（需要先关掉 Android Studio）。

    python as_theme_pkg.py                 # 生成 out/as/MonetTheme.jar
    python as_theme_pkg.py --seed 618D6A
    python as_theme_pkg.py --apply         # 安装并把主题切成 Monet（AS 需已关闭）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import monet_theme as mt

PLUGIN_ID = "pattisland.monet.theme"
THEME_IDS = {"dark": "pattisland.monet.dark", "light": "pattisland.monet.light"}
LABEL = {"dark": "Monet Dark", "light": "Monet Light"}
BASE_THEME_IDS = {"dark": "Islands Dark", "light": "Islands Light"}
SCHEME_RES = {"dark": "colorSchemes/MonetDark.xml", "light": "colorSchemes/MonetLight.xml"}
THEME_RES = {"dark": "themes/monet-dark.theme.json", "light": "themes/monet-light.theme.json"}

COLOR_FIELDS = {"FOREGROUND", "BACKGROUND", "EFFECT_COLOR", "ERROR_STRIPE_COLOR"}
_HEX_IN_TEXT = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
_GRAY_KEY = re.compile(r"^gray-(\d+)$")
_RAMP_KEY = re.compile(r"^(blue|green|red|yellow|orange|purple|teal)-\d+$")
_EXPUI_KEY = re.compile(r"^(Gray|Blue|Green|Yellow|Red|Orange|Purple|Teal)(\d+)$")

# 旧版 Actions/Objects 图标色（UIThemeKt 里的默认色板）以及一些常见的旧字面色。
_DEFAULT_ICON_COLORS = {
    "#DB5860": "error", "#C75450": "error", "#F26522": "error", "#E05555": "error",
    "#DB5C5C": "error", "#DB3B4B": "error", "#E55765": "error", "#F98B9E": "error",
    "#EDA200": "warning", "#F0A732": "warning", "#F4AF3D": "warning", "#D9A343": "warning",
    "#E66D17": "warning", "#F2C55C": "warning", "#FFAF0F": "warning", "#C77D55": "warning",
    "#59A869": "secondary", "#499C54": "secondary", "#62B543": "secondary",
    "#3DDC84": "secondary", "#57965C": "secondary", "#55A76A": "secondary", "#208A3C": "secondary",
    "#389FD6": "primary", "#3592C4": "primary", "#40B6E0": "primary", "#3574F0": "primary",
    "#548AF7": "primary", "#4682FA": "primary", "#4A88F5": "primary",
    "#B99BF8": "complement", "#834DF0": "complement",
    "#6E6E6E": "neutral", "#AFB1B3": "neutral", "#7F8B91": "neutral", "#9AA7B0": "neutral",
    "#231F20": "neutral", "#A8ADBD": "neutral", "#818594": "neutral", "#868A91": "neutral",
}

# 旧 Islands 主题的灰阶亮度梯 → MD3 neutral 色调。表面用 layer-* 覆盖，
# 这里管边框、禁用文字、老 expUI 组件等。
_GRAY_TONES_DARK = {
    10: 6, 20: 10, 30: 12, 40: 17, 50: 24, 60: 31, 70: 38, 80: 48,
    90: 56, 100: 65, 110: 72, 120: 79, 130: 88, 140: 91, 150: 94, 160: 97,
}
_GRAY_TONES_LIGHT = {
    10: 10, 20: 12, 30: 16, 40: 20, 50: 26, 60: 34, 70: 45, 80: 52,
    90: 58, 100: 65, 110: 72, 120: 78, 130: 85, 140: 89, 150: 93, 160: 96,
}

PLUGIN_XML = """<idea-plugin>
  <id>{plugin_id}</id>
  <name>Monet Theme</name>
  <version>{version}</version>
  <vendor url="https://github.com/Pattisland/MonetTheme">Pattisland</vendor>
  <description><![CDATA[
    由当前 Windows 强调色推导的 Monet / Material Design 3 主题，
    为 Android Studio 提供 Monet Dark 与 Monet Light 两套 UI 和编辑器配色。
  ]]></description>
  <idea-version since-build="{since}"/>
  <depends>com.intellij.modules.platform</depends>
  <extensions defaultExtensionNs="com.intellij">
    <themeProvider id="{dark_id}" path="/{dark_theme}" targetUi="islands"/>
    <themeProvider id="{light_id}" path="/{light_theme}" targetUi="islands"/>
  </extensions>
</idea-plugin>
"""


# --------------------------------------------------------------------------
# 1. 定位 Android Studio 与配置目录
# --------------------------------------------------------------------------

def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _valid_root(root: Path) -> bool:
    return bool(root) and (root / "product-info.json").is_file() and (root / "lib").is_dir()


def _registry_roots() -> list[Path]:
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    out = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY, 0):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Android Studio",
                                0, winreg.KEY_READ | view) as key:
                value, _kind = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        root = Path(os.path.expandvars(str(value)))
        if _valid_root(root):
            out.append(root)
    return out


def find_as_root() -> Path:
    """定位 Android Studio：环境变量 MONET_AS_ROOT → 注册表 → 常见安装路径。"""
    override = os.environ.get("MONET_AS_ROOT")
    if override:
        root = Path(override)
        if not _valid_root(root):
            raise RuntimeError(f"MONET_AS_ROOT 不是有效的 Android Studio 目录：{root}")
        return root

    for root in _registry_roots():
        return root

    candidates = [
        Path(r"D:\Android\Ide"),
        Path(r"C:\Program Files\Android\Android Studio"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Android Studio",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Android Studio",
        Path(os.environ.get("PROGRAMFILES", "")) / "Android" / "Android Studio",
    ]
    for root in candidates:
        if _valid_root(root):
            return root
    raise RuntimeError("没找到 Android Studio 安装目录；可设置环境变量 MONET_AS_ROOT 指向它。")


def config_dir(root: Path | None = None, product: dict | None = None) -> Path:
    override = os.environ.get("MONET_AS_CONFIG")
    if override:
        return Path(override)
    if product is None:
        product = AsInstall(root).product
    data_name = product.get("dataDirectoryName") or "AndroidStudio"
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Google" / data_name


def preview_ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


# --------------------------------------------------------------------------
# 2. 读取安装目录里的内置主题与配色方案
# --------------------------------------------------------------------------

def _parse_attr_option(o: ET.Element):
    name = o.get("name")
    if not name:
        return None
    fields: dict[str, dict] = {}
    values = o.findall("value")
    for value in values:
        for f in value.findall("option"):
            fn = f.get("name")
            if fn:
                fields[fn] = dict(f.attrib)
    if not fields:
        # 少数旧格式把字段直接放在 option 下。
        for f in o.findall("option"):
            fn = f.get("name")
            if fn:
                fields[fn] = dict(f.attrib)
    return name, {"base": o.get("baseAttributes"), "fields": fields}


def parse_scheme_bytes(data: bytes | str) -> dict:
    """解析 <scheme> / <list> / <attributes> / <colors> 形式的配色方案。"""
    root = ET.fromstring(data)
    colors: dict[str, str] = {}
    attrs: dict[str, dict] = {}

    def read_colors(el: ET.Element | None):
        if el is None:
            return
        for o in el.findall("option"):
            name = o.get("name")
            if name:
                colors[name] = o.get("value") or ""

    def read_attrs(el: ET.Element | None):
        if el is None:
            return
        for o in el.findall("option"):
            parsed = _parse_attr_option(o)
            if parsed:
                attrs[parsed[0]] = parsed[1]

    if root.tag == "scheme":
        read_colors(root.find("colors"))
        read_attrs(root.find("attributes"))
    elif root.tag == "list":
        read_attrs(root)
    elif root.tag == "attributes":
        read_attrs(root)
    elif root.tag == "colors":
        read_colors(root)
    elif root.tag == "component":
        scheme = root.find("scheme")
        if scheme is not None:
            read_colors(scheme.find("colors"))
            read_attrs(scheme.find("attributes"))
    return {"colors": colors, "attrs": attrs}


def _merge_sources(sources: list[dict]) -> dict:
    colors: dict[str, str] = {}
    attrs: dict[str, dict] = {}
    for src in sources:
        colors.update(src.get("colors") or {})
        attrs.update(src.get("attrs") or {})
    return {"colors": colors, "attrs": attrs}


class AsInstall:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else find_as_root()
        self.product = _read_json(self.root / "product-info.json")
        self.build_number = str(self.product.get("buildNumber") or "")
        self.data_dir_name = str(self.product.get("dataDirectoryName") or "AndroidStudio")
        self._providers: dict[str, tuple[Path, str]] | None = None
        self._bundled: dict[str, tuple[Path, str]] | None = None
        self._defaults: dict[str, dict] | None = None
        self._additional: dict[str, list[dict]] | None = None
        self._entry_indexes: dict[tuple, dict[str, tuple[Path, str]]] = {}

    # ---- jar 读取 ----
    def lib_jars(self) -> list[Path]:
        return sorted((self.root / "lib").glob("*.jar"))

    def all_jars(self) -> list[Path]:
        jars = set(self.lib_jars())
        for sub in ("plugins", "modules"):
            base = self.root / sub
            if base.is_dir():
                jars.update(base.rglob("*.jar"))
        return sorted(jars)

    @staticmethod
    def _read_jar_member(jar: Path, entry: str) -> bytes:
        entry = entry.lstrip("/").replace("\\", "/")
        with zipfile.ZipFile(jar) as z:
            names = z.namelist()
            if entry in names:
                return z.read(entry)
            low = entry.lower()
            for n in names:
                if n.lower() == low or n.lstrip("/").lower() == low:
                    return z.read(n)
        raise KeyError(f"{entry} 不在 {jar} 中")

    def _find_in_any_jar(self, entry: str) -> tuple[Path, str]:
        for jar in self.all_jars():
            try:
                with zipfile.ZipFile(jar) as z:
                    for n in z.namelist():
                        if n.lstrip("/").lower() == entry.lstrip("/").lower() or \
                                n.rsplit("/", 1)[-1].lower() == entry.rsplit("/", 1)[-1].lower():
                            return jar, n
            except (OSError, zipfile.BadZipFile):
                continue
        raise KeyError(entry)

    def _find_entry_near(self, jar: Path, entry: str) -> tuple[Path, str]:
        """在同一插件（或 lib）的一组 jar 里找资源，避免每次全盘扫描。"""
        java_jar = jar.resolve()
        try:
            rel = java_jar.relative_to(self.root.resolve())
        except ValueError:
            rel = None
        if rel is not None and rel.parts and rel.parts[0] == "plugins" and len(rel.parts) > 1:
            key = ("plugin", rel.parts[1])
            group = sorted((self.root / "plugins" / rel.parts[1]).rglob("*.jar"))
        else:
            key = ("lib",)
            group = self.lib_jars()
        index = self._entry_indexes.get(key)
        if index is None:
            index = {}
            for j in group:
                try:
                    with zipfile.ZipFile(j) as z:
                        for n in z.namelist():
                            index.setdefault(n.lstrip("/").lower(), (j, n))
                except (OSError, zipfile.BadZipFile):
                    continue
            self._entry_indexes[key] = index
        found = index.get(entry.lstrip("/").lower())
        if not found:
            raise KeyError(entry)
        return found

    # ---- 内置主题/方案注册表 ----
    def _scan_registry(self) -> None:
        if self._providers is not None:
            return
        providers: dict[str, tuple[Path, str]] = {}
        bundled: dict[str, tuple[Path, str]] = {}
        for jar in self.lib_jars():
            try:
                with zipfile.ZipFile(jar) as z:
                    for n in z.namelist():
                        nl = n.lower()
                        if not nl.endswith(".xml") or "meta-inf/" not in "/" + nl:
                            continue
                        try:
                            text = z.read(n).decode("utf-8", "ignore")
                        except (OSError, zipfile.BadZipFile):
                            continue
                        for tag, bucket in (("themeProvider", providers), ("bundledColorScheme", bundled)):
                            for m in re.finditer(r"<" + tag + r"\b([^>]*)>", text):
                                attrs = dict(re.findall(r'([\w:-]+)\s*=\s*"([^"]*)"', m.group(1)))
                                tid, path = attrs.get("id"), attrs.get("path")
                                if tid and path:
                                    bucket.setdefault(tid, (jar, path))
            except (OSError, zipfile.BadZipFile):
                continue
        self._providers = providers
        self._bundled = bundled

    def providers(self) -> dict[str, tuple[Path, str]]:
        self._scan_registry()
        assert self._providers is not None
        return self._providers

    def bundled_schemes(self) -> dict[str, tuple[Path, str]]:
        self._scan_registry()
        assert self._bundled is not None
        return self._bundled

    def theme_bean(self, theme_id: str) -> dict:
        info = self.providers().get(theme_id)
        if not info:
            raise RuntimeError(f"当前 Android Studio 没有内置主题 {theme_id!r}")
        jar, path = info
        try:
            data = self._read_jar_member(jar, path)
        except KeyError as exc:
            raise RuntimeError(f"找不到主题资源 {path}（{theme_id}）") from exc
        return json.loads(data.decode("utf-8-sig"))

    def theme_chain(self, theme_id: str) -> list[dict]:
        chain = []
        seen = set()
        cur = theme_id
        while cur:
            if cur in seen or len(chain) > 12:
                raise RuntimeError(f"主题继承链出现循环：{theme_id}")
            seen.add(cur)
            bean = self.theme_bean(cur)
            chain.append(bean)
            cur = bean.get("parentTheme")
        chain.reverse()
        return chain

    def merged_theme(self, theme_id: str) -> tuple[dict, str]:
        """按 UIThemeBeanKt.importFromParentTheme 的浅合并语义合并父主题链。"""
        chain = self.theme_chain(theme_id)
        merged: dict = {
            "colors": {}, "ui": {}, "icons": {},
            "background": {}, "emptyFrameBackground": {},
        }
        editor_scheme = ""
        for bean in chain:
            for key in merged:
                value = bean.get(key)
                if isinstance(value, dict):
                    merged[key].update(value)
            if bean.get("editorScheme"):
                editor_scheme = bean["editorScheme"]
        if not merged["colors"] and not merged["ui"]:
            raise RuntimeError(f"主题 {theme_id} 没有可用的 UI 数据")
        return merged, editor_scheme

    def bundled_scheme(self, name: str) -> dict:
        info = self.bundled_schemes().get(name)
        if info:
            jar, path = info
            data = self._read_jar_member(jar, path)
        else:
            # 名称可能是主题里给的 ID；退回到已知的内置方案文件名。
            fallback = {
                "Islands Dark": "themes/islands/IslandSchemeDark.xml",
                "Light": "themes/expUI/expUI_lightScheme.xml",
                "Dark": "themes/expUI/expUI_darkScheme.xml",
                "Darcula": "DefaultColorSchemesManager.xml",
            }.get(name)
            if not fallback:
                raise RuntimeError(f"找不到内置编辑器配色 {name!r}")
            jar, entry = self._find_in_any_jar(fallback)
            data = self._read_jar_member(jar, entry)
        return parse_scheme_bytes(data)

    def default_schemes(self) -> dict[str, dict]:
        if self._defaults is not None:
            return self._defaults
        for jar in self.lib_jars():
            try:
                with zipfile.ZipFile(jar) as z:
                    for n in z.namelist():
                        if n.rsplit("/", 1)[-1].lower() != "defaultcolorschemesmanager.xml":
                            continue
                        root = ET.fromstring(z.read(n))
                        out = {}
                        for s in root.iter("scheme"):
                            if s.get("name") in ("Default", "Darcula"):
                                out[s.get("name")] = parse_scheme_bytes(ET.tostring(s))
                        if out:
                            self._defaults = out
                            return out
            except (OSError, zipfile.BadZipFile):
                continue
        raise RuntimeError("找不到 DefaultColorSchemesManager.xml")

    def additional_schemes(self) -> dict[str, list[dict]]:
        """收集插件通过 additionalTextAttributes 为 Default/Darcula 追加的属性。"""
        if self._additional is not None:
            return self._additional
        result: dict[str, list[dict]] = {"Default": [], "Darcula": []}
        seen: set[tuple[str, str]] = set()
        for jar in self.all_jars():
            try:
                with zipfile.ZipFile(jar) as z:
                    names = z.namelist()
                    for n in names:
                        nl = n.lower()
                        if not nl.endswith(".xml"):
                            continue
                        # 插件描述文件只会在 jar 根或 META-INF 下；避免读取语言资源里的同名 XML。
                        if "/" in n and (not nl.startswith("meta-inf/") or nl.count("/") != 1):
                            continue
                        base = nl.rsplit("/", 1)[-1]
                        if "plugin" not in base and base != "platformextensions.xml":
                            continue
                        try:
                            data = z.read(n)
                        except (OSError, zipfile.BadZipFile):
                            continue
                        if b"additionalTextAttributes" not in data:
                            continue
                        text = data.decode("utf-8", "ignore")
                        for m in re.finditer(r"<additionalTextAttributes\b([^>]*)>", text):
                            attrs = dict(re.findall(r'([\w:-]+)\s*=\s*"([^"]*)"', m.group(1)))
                            scheme, file = attrs.get("scheme"), attrs.get("file")
                            if scheme not in result or not file:
                                continue
                            key = (str(jar), file.lower())
                            if key in seen:
                                continue
                            seen.add(key)
                            try:
                                fdata = self._read_jar_member(jar, file)
                            except KeyError:
                                try:
                                    other, entry = self._find_entry_near(jar, file)
                                    fdata = self._read_jar_member(other, entry)
                                except KeyError:
                                    continue
                            try:
                                parsed = parse_scheme_bytes(fdata)
                            except ET.ParseError:
                                continue
                            if parsed["colors"] or parsed["attrs"]:
                                result[scheme].append(parsed)
            except (OSError, zipfile.BadZipFile):
                continue
        self._additional = result
        return result


# --------------------------------------------------------------------------
# 3. LAB 重上色
# --------------------------------------------------------------------------

def _parse_json_hex(value: str) -> tuple[tuple[float, float, float], str] | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) not in (6, 8) or not re.fullmatch(r"[0-9a-fA-F]+", s):
        return None
    rgb = tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    alpha = s[6:8].upper() if len(s) == 8 else ""
    return rgb, alpha  # type: ignore[return-value]


def _parse_editor_hex(value: str):
    """编辑器 XML 里的颜色：6 位 RGB、8 位 RGBA，或省略前导零的短写法。"""
    if not isinstance(value, str):
        return None
    s = value.strip().lstrip("#")
    if not s or not re.fullmatch(r"[0-9a-fA-F]+", s):
        return None
    if len(s) == 8:
        rgb_s, alpha = s[:6], s[6:8].upper()
    elif len(s) <= 6:
        rgb_s, alpha = s.zfill(6), ""
    else:
        return None
    rgb = tuple(int(rgb_s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return rgb, alpha  # type: ignore[return-value]


def _remap_rgb(rgb: tuple[float, float, float], seed_h: float, kind: str) -> str:
    """按 LAB 的 L（以及色相/彩度）重上色，返回 #RRGGBB。"""
    L, C, h = mt.lab_to_lch(mt.rgb_to_lab(rgb))
    if L <= 0.6 or L >= 99.4:
        return mt.rgb_to_hex(rgb)
    if kind == "neutral":
        return mt.tone_color(L, 4.0, seed_h)
    if kind == "primary":
        return mt.tone_color(L, min(max(C, 16.0), 40.0), seed_h)
    if kind == "secondary":
        return mt.tone_color(L, min(max(C, 10.0), 26.0), seed_h)
    if kind == "tertiary":
        return mt.tone_color(L, min(max(C, 16.0), 32.0), (seed_h + 60.0) % 360.0)
    if kind == "complement":
        return mt.tone_color(L, min(max(C, 16.0), 32.0), (seed_h + 180.0) % 360.0)
    if kind == "warning":
        return mt.tone_color(L, min(max(C, 28.0), 50.0), 80.0)
    if kind == "error":
        return mt.tone_color(L, min(max(C, 30.0), 55.0), 32.0)
    # 默认：按原色相家族映射（与 VS 主题同一套规则）
    if C < 8:
        return mt.tone_color(L, 5.0, seed_h)
    if 60 <= h < 105:
        return mt.tone_color(L, min(max(C, 28.0), 50.0), 80.0)
    if h < 60 or h >= 345:
        return mt.tone_color(L, min(max(C, 30.0), 55.0), 32.0)
    if h < 265:
        return mt.tone_color(L, min(max(C, 16.0), 40.0), seed_h)
    return mt.tone_color(L, min(max(C, 20.0), 35.0), (seed_h + 60.0) % 360.0)


def _remap_json_color(value: str, seed_h: float) -> str:
    parsed = _parse_json_hex(value)
    if parsed is None:
        return value
    rgb, alpha = parsed
    return _remap_rgb(rgb, seed_h, "family") + alpha


def _remap_json_kind(value: str, seed_h: float, kind: str) -> str:
    parsed = _parse_json_hex(value)
    if parsed is None:
        return value
    rgb, alpha = parsed
    return _remap_rgb(rgb, seed_h, kind) + alpha


def _editor_strip(value: str) -> str:
    return value.lstrip("#").upper()


def _remap_editor(value: str, seed_h: float, kind: str = "family") -> str:
    parsed = _parse_editor_hex(value)
    if parsed is None:
        return value
    rgb, alpha = parsed
    return _editor_strip(_remap_rgb(rgb, seed_h, kind)) + alpha


# ---- UI 主题 ----

def _ui_token_overrides(mode: str, scheme: dict[str, str]) -> dict[str, str]:
    dark = mode == "dark"
    return {
        # Islands 的 layer 顺序：dark 是 编辑器/工具窗 < 主窗 < 弹层；
        # light 反过来，主窗最深、编辑器最浅。
        "layer-0-bg": scheme["surface"] if dark else scheme["surfaceContainerHigh"],
        "layer-1-bg": scheme["surfaceContainer"] if dark else scheme["surfaceContainerLow"],
        "layer-2-bg": scheme["surfaceContainerHigh"] if dark else scheme["surface"],
        "tool-window-bg-alt": scheme["surfaceContainerLow"],
        "main-window-bg-alt": scheme["surfaceContainerHigh"] if dark else scheme["surfaceContainer"],
        "text-default": scheme["onSurface"],
        "text-secondary": scheme["onSurfaceVariant"],
        "text-muted": scheme["outline"],
        "text-disabled": mt.mix(scheme["outline"], scheme["surface"], 0.45),
        "text-link": scheme["primary"],
        "text-error": scheme["error"],
        "text-warning": scheme["warning"],
        "text-success": scheme["secondary"],
        "editor-text": scheme["onSurface"],
        "icon-default-stroke": scheme["onSurfaceVariant"],
    }


def _map_theme_colors(base: dict, mode: str, scheme: dict[str, str], palettes: dict) -> dict:
    seed_h = palettes["primary"].hue
    overrides = _ui_token_overrides(mode, scheme)
    gray_tones = _GRAY_TONES_DARK if mode == "dark" else _GRAY_TONES_LIGHT
    mapped: dict[str, str] = {}

    for key, value in base.items():
        if key in overrides:
            mapped[key] = overrides[key]
            continue
        gm = _GRAY_KEY.match(key)
        if gm and isinstance(value, str):
            tone = gray_tones.get(int(gm.group(1)))
            if tone is not None:
                mapped[key] = palettes["neutral"].tone(tone)
                continue
        rm = _RAMP_KEY.match(key)
        if rm and isinstance(value, str) and _parse_json_hex(value):
            family = {"blue": "primary", "green": "secondary", "teal": "tertiary",
                      "purple": "complement", "red": "error", "yellow": "warning",
                      "orange": "warning"}[rm.group(1)]
            mapped[key] = _remap_json_kind(value, seed_h, family)
            continue
        em = _EXPUI_KEY.match(key)
        if em and isinstance(value, str) and _parse_json_hex(value):
            family = {"Gray": "neutral", "Blue": "primary", "Green": "secondary",
                      "Yellow": "warning", "Red": "error", "Orange": "warning",
                      "Purple": "complement", "Teal": "tertiary"}[em.group(1)]
            mapped[key] = _remap_json_kind(value, seed_h, family)
            continue
        if isinstance(value, str) and _parse_json_hex(value):
            mapped[key] = _remap_json_color(value, seed_h)
        else:
            mapped[key] = value

    # 解析别名（text-default: gray-130、editor-bg: layer-0-bg…）
    final: dict[str, str] = {}

    def resolve(k: str, stack: tuple[str, ...] = ()) -> str:
        v = mapped.get(k)
        if not isinstance(v, str) or _parse_json_hex(v):
            return v  # type: ignore[return-value]
        if v in mapped and v not in stack:
            return resolve(v, stack + (k,))
        return v

    for key in mapped:
        final[key] = resolve(key)
    return final


def _transform_ui(node, colors: dict[str, str], seed_h: float):
    if isinstance(node, dict):
        return {k: _transform_ui(v, colors, seed_h) for k, v in node.items()}
    if isinstance(node, list):
        return [_transform_ui(v, colors, seed_h) for v in node]
    if isinstance(node, str):
        if node in colors:
            return colors[node]
        if "#" in node:
            return _HEX_IN_TEXT.sub(lambda m: _remap_json_color(m.group(0), seed_h), node)
    return node


def _transform_icons(icons: dict, colors: dict[str, str], seed_h: float, mode: str,
                     scheme: dict[str, str], base_colors: dict) -> dict:
    out = {}
    palette: dict[str, str] = {}
    for key, value in icons.items():
        if key == "ColorPalette" and isinstance(value, dict):
            for ck, cv in value.items():
                if isinstance(cv, str) and cv not in colors and _parse_json_hex(cv):
                    palette[ck] = _remap_json_color(cv, seed_h)
                else:
                    palette[ck] = cv
        else:
            out[key] = value

    # 平台默认的 Actions/Objects 图标色（老字面色）
    for raw, kind in _DEFAULT_ICON_COLORS.items():
        hex_key = raw.upper()
        if hex_key not in palette:
            palette[hex_key] = _remap_json_kind(hex_key, seed_h, kind)

    # expUI 和 Islands 的命名色阶（Gray1..Gray14、Blue6、gray-10…）里，
    # 很多 SVG 直接写死了原色值。把「原色 → 新角色色」补进图标调色板，
    # 这样复选框、欢迎页加号、工具按钮等硬编码 SVG 也会跟着换色。
    for name, original in base_colors.items():
        if not (_EXPUI_KEY.match(name) or _GRAY_KEY.match(name) or _RAMP_KEY.match(name)):
            continue
        if not isinstance(original, str):
            continue
        parsed = _parse_json_hex(original)
        if parsed is None:
            continue
        rgb, alpha = parsed
        base_key = "#" + original.lstrip("#").upper()
        if len(original.lstrip("#")) in (6, 8) and original.lstrip("#")[:6].upper() in ("000000", "FFFFFF"):
            continue  # 白/黑细节（勾、高光）保持原样
        target = colors.get(name)
        if not isinstance(target, str) or _parse_json_hex(target) is None:
            continue
        palette.setdefault(base_key, target)

    # 复选框（及树/其他 checkbox scope）按元素 id 换色。
    def pick(token: str, fallback: str) -> str:
        value = colors.get(token)
        return value if isinstance(value, str) and _parse_json_hex(value) else scheme[fallback]

    # 欢迎页加号/复选框 SVG 的硬编码蓝 #3574F0 统一映射到品牌按钮底色，
    # 这样图标、边框、选中控件和按钮是同一个颜色。
    brand = pick("control-brand-bg", "primary")
    palette["#3574F0"] = brand
    primary = pick("text-link", "primary")
    palette.update({
        "Checkbox.Background.Default": pick("control-bg", "surface"),
        "Checkbox.Border.Default": pick("control-border", "outlineVariant"),
        "Checkbox.Foreground.Selected": "#FFFFFF",
        "Checkbox.Background.Selected": brand,
        "Checkbox.Border.Selected": brand,
        "Checkbox.Focus.Wide": primary,
        "Checkbox.Foreground.Disabled": pick("text-disabled", "outline"),
        "Checkbox.Background.Disabled": pick("control-bg-disabled", "surfaceContainerHigh"),
        "Checkbox.Border.Disabled": pick("control-border-disabled", "outlineVariant"),
    })
    # 欢迎页「最近项目」的移除按钮：remove(_dark).svg / remove-hover(_dark).svg 里
    # 写死了几个只在 JetBrains 深/浅色主题里有意义的蓝灰（#93A8CF / #C9D4E7 / #AFC8EF）。
    palette.update({
        "#93A8CF": pick("icon-default-stroke", "onSurfaceVariant"),
        "#C9D4E7": pick("text-default", "onSurface"),
        "#AFC8EF": pick("icon-default-stroke", "onSurfaceVariant"),
    })
    out["ColorPalette"] = palette
    return out


def _ui_property_overrides(mode: str, scheme: dict[str, str], colors: dict,
                           seed_h: float) -> dict:
    """补上 Islands 主题浅合并时丢掉、会退回代码默认蓝色的一些 UI 键。"""
    def pick(token: str, fallback: str) -> str:
        value = colors.get(token)
        return value if isinstance(value, str) and _parse_json_hex(value) else scheme[fallback]

    brand = pick("control-brand-bg", "primary")
    return {
        # 设置页左侧分类栏；Darcula 自带的 #3E434C 在 Monet 深色里过亮，改用低一层表面色。
        "SidePanel.background": scheme["surfaceContainerLow"],
        "WelcomeScreen.background": pick("main-window-bg", "surfaceContainerLow"),
        "WelcomeScreen.headerBackground": scheme["surfaceContainerLow"],
        "WelcomeScreen.headerForeground": pick("text-default", "onSurface"),
        "WelcomeScreen.borderColor": pick("main-window-border", "outlineVariant"),
        "WelcomeScreen.groupIconBorderColor": brand,
        "WelcomeScreen.footerBackground": scheme["surfaceContainer"],
        "WelcomeScreen.footerForeground": pick("text-secondary", "onSurfaceVariant"),
        "WelcomeScreen.captionBackground": scheme["surfaceContainerLow"],
        "WelcomeScreen.captionForeground": pick("text-default", "onSurface"),
        # 鼠标悬停移除/设置按钮时的底色；用品牌色底 + 白色图标，浅色主题也看得清。
        "WelcomeScreen.Projects.actions.selectionBackground": pick("control-brand-bg", "primary"),
        "WelcomeScreen.Projects.actions.selectionBorderColor": brand,
    }


def build_theme_doc(install: AsInstall, seed: str, mode: str,
                    scheme: dict[str, str], palettes: dict) -> tuple[dict, str, dict]:
    base_id = BASE_THEME_IDS[mode]
    merged, base_scheme_name = install.merged_theme(base_id)
    colors = _map_theme_colors(merged["colors"], mode, scheme, palettes)
    seed_h = palettes["primary"].hue
    ui = _transform_ui(merged["ui"], colors, seed_h)
    ui.update(_ui_property_overrides(mode, scheme, colors, seed_h))
    doc = {
        "name": LABEL[mode],
        "dark": mode == "dark",
        "author": "Pattisland",
        "parentTheme": base_id,
        "editorScheme": "/" + SCHEME_RES[mode],
        "colors": colors,
        "ui": ui,
    }
    icons = _transform_icons(merged.get("icons") or {}, colors, seed_h, mode,
                             scheme, merged["colors"])
    if icons:
        doc["icons"] = icons
    for key in ("background", "emptyFrameBackground"):
        if merged.get(key):
            doc[key] = merged[key]
    return doc, base_scheme_name, {"colors": len(colors)}


# --------------------------------------------------------------------------
# 4. 编辑器配色方案（XML）
# --------------------------------------------------------------------------

def _editor_roles(scheme: dict[str, str], palettes: dict, mode: str) -> dict[str, str]:
    roles = {
        "keyword": scheme["syn.keyword"], "string": scheme["syn.string"],
        "number": scheme["syn.number"], "type": scheme["syn.type"],
        "func": scheme["syn.func"], "constant": scheme["syn.constant"],
        "comment": scheme["syn.comment"], "operator": scheme["syn.operator"],
        "tag": scheme["syn.tag"], "attr": scheme["syn.attr"],
        "punct": scheme["syn.punct"], "invalid": scheme["syn.invalid"],
        "primary": scheme["primary"], "error": scheme["error"],
        "warning": scheme["warning"], "secondary": scheme["secondary"],
        "tertiary": scheme["tertiary"], "quaternary": scheme["quaternary"],
        "onSurface": scheme["onSurface"], "onSurfaceVariant": scheme["onSurfaceVariant"],
        "outline": scheme["outline"], "outlineVariant": scheme["outlineVariant"],
        "background": scheme["background"], "surface": scheme["surface"],
        "surfaceVariant": scheme["surfaceVariant"],
        "surfaceContainerLow": scheme["surfaceContainerLow"],
        "surfaceContainerHigh": scheme["surfaceContainerHigh"],
        "surfaceContainerHighest": scheme["surfaceContainerHighest"],
        "primaryContainer": scheme["primaryContainer"],
        "errorContainer": scheme["errorContainer"],
        "warningContainer": palettes["warning"].tone(90 if mode == "light" else 30),
        "diff": mt.mix(scheme["surface"], scheme["primary"], 0.18),
    }
    return {k: _editor_strip(v) for k, v in roles.items()}


def _attr_role(name: str) -> str | None:
    u = name.upper()
    if u == "TEXT":
        return "onSurface"
    if u.startswith("BREADCRUMBS_"):
        if "INACTIVE" in u:
            return "outline"
        return "onSurfaceVariant" if u == "BREADCRUMBS_DEFAULT" else "onSurface"
    if "COMMENT" in u:
        if "TAG_VALUE" in u:
            return "string"
        if "TAG" in u:
            return "tag"
        return "comment"
    if "KEYWORD" in u:
        return "keyword"
    if "STRING" in u:
        if "INVALID" in u or "BAD" in u:
            return "invalid"
        if "ESCAPE" in u:
            return "number"
        return "string"
    if "NUMBER" in u:
        return "number"
    if "CONSTANT" in u:
        return "constant"
    if "FUNCTION" in u or "METHOD" in u:
        return "func"
    if any(x in u for x in ("CLASS", "INTERFACE", "ENUM", "TYPE")):
        return "type"
    if "ANNOTATION" in u or "METADATA" in u:
        return "attr"
    if "FIELD" in u:
        return "constant"
    if "TAG" in u:
        return "tag"
    if "ATTRIBUTE" in u:
        return "attr"
    if "ENTITY" in u:
        return "tag"
    if "OPERATION" in u or "OPERATOR" in u:
        return "operator"
    if any(x in u for x in ("BRACE", "BRACKET", "PAREN", "COMMA", "SEMICOLON", "PUNCT")):
        return "punct"
    if "HYPERLINK" in u or "LINK" in u:
        return "primary"
    if any(x in u for x in ("INVALID", "BAD_CHARACTER", "UNMATCHED", "WRONG", "UNRESOLVED")):
        return "invalid"
    if "WARNING" in u or "WARN" in u:
        return "warning"
    if "ERROR" in u:
        return "error"
    if "TODO" in u:
        return "warning"
    if "VCS" in u or "DIFF" in u:
        return "primary"
    if any(x in u for x in ("INLAY", "HINT", "CODE_LENS")):
        return "outline"
    if any(x in u for x in ("VARIABLE", "PARAMETER", "IDENTIFIER")):
        return "onSurface"
    if "LABEL" in u:
        return "tag"
    return None


def _attr_bg_role(name: str) -> str | None:
    u = name.upper()
    if u == "TEXT":
        return "background"
    if "INLINE_PARAMETER_HINT_CURRENT" in u:
        return "primaryContainer"
    if "WRITE" in u and ("SEARCH" in u or "UNDER_CARET" in u):
        return "errorContainer"
    if "SEARCH" in u:
        return "primaryContainer"
    if any(x in u for x in ("ERROR", "WRONG", "BREAKPOINT", "MARKED_FOR_REMOVAL",
                            "RUNTIME_ERROR", "UNMATCHED")):
        return "errorContainer"
    if "WARNING" in u or "TODO" in u:
        return "warningContainer"
    if "DIFF" in u:
        return "diff"
    if "EXECUTIONPOINT" in u or "NOT_TOP_FRAME" in u:
        return "primaryContainer"
    if any(x in u for x in ("MATCHED", "UNDER_CARET", "INLINE_PARAMETER_HINT",
                            "KOTLIN_SMART", "INJECTED", "FOLDED", "INLAY",
                            "DOC_CODE", "TEMPLATE_LANGUAGE", "QUTE")):
        return "surfaceContainerHigh"
    return None


def _stripe_color(name: str, role: str | None, value: str, roles: dict[str, str],
                  seed_h: float) -> str:
    u = name.upper()
    if "WRITE" in u:
        return roles["error"]
    if "WARNING" in u or "TODO" in u:
        return roles["warning"]
    if "SEARCH" in u:
        return roles["primary"]
    if any(x in u for x in ("ERROR", "WRONG", "BREAKPOINT", "RUNTIME", "UNMATCHED")):
        return roles["error"]
    if role in ("invalid", "error"):
        return roles["error"]
    if role in roles:
        return roles[role]
    return _remap_editor(value, seed_h)


def _map_attr_option(name: str, attr: dict, roles: dict[str, str], seed_h: float) -> dict:
    role = _attr_role(name)
    bg_role = _attr_bg_role(name)
    out_fields: dict[str, dict] = {}
    for fname, fattr in (attr.get("fields") or {}).items():
        nf = dict(fattr)
        value = fattr.get("value")
        if value:
            if fname == "FOREGROUND":
                nv = roles[role] if role in roles else _remap_editor(value, seed_h)
            elif fname == "BACKGROUND":
                nv = roles[bg_role] if bg_role in roles else _remap_editor(value, seed_h, "neutral")
            elif fname == "EFFECT_COLOR":
                if role in ("onSurface", "onSurfaceVariant", "outline"):
                    nv = roles["outline"]
                elif role in roles and role not in ("background", "surface", "surfaceVariant",
                                                    "surfaceContainerLow", "surfaceContainerHigh",
                                                    "surfaceContainerHighest", "primaryContainer",
                                                    "errorContainer", "warningContainer", "diff"):
                    nv = roles[role]
                else:
                    nv = _remap_editor(value, seed_h)
            elif fname == "ERROR_STRIPE_COLOR":
                nv = _stripe_color(name, role, value, roles, seed_h)
            else:
                nv = value
            nf["value"] = nv
            for alt in ("deuteranopia", "protanopia"):
                if nf.get(alt):
                    nf[alt] = _remap_editor(nf[alt], seed_h)
        out_fields[fname] = nf
    return {"base": attr.get("base"), "fields": out_fields}


def _editor_global_value(key: str, value: str, scheme: dict[str, str],
                         roles: dict[str, str], seed_h: float) -> str:
    if not value:
        return value
    if _parse_editor_hex(value) is None:
        return value
    u = key.upper()
    role: str | None = None
    if u in ("CARET_COLOR",):
        role = "onSurface"
    elif u in ("CARET_ROW_COLOR",):
        role = "surfaceContainerLow"
    elif u in ("CONSOLE_BACKGROUND_KEY", "GUTTER_BACKGROUND", "EDITOR_GUTTER_BACKGROUND"):
        role = "background"
    elif u == "SELECTION_BACKGROUND":
        return _editor_strip(mt.hex8(scheme["primary"], 30))
    elif u == "LINE_NUMBERS_COLOR":
        role = "outline"
    elif u == "LINE_NUMBER_ON_CARET_ROW_COLOR":
        role = "onSurfaceVariant"
    elif u in ("WHITESPACES", "WHITESPACES_MODIFIED_LINES_COLOR", "TEARLINE_COLOR",
               "INDENT_GUIDE", "SELECTED_INDENT_GUIDE", "VISUAL_INDENT_GUIDE",
               "MATCHED_BRACES_INDENT_GUIDE_COLOR", "RIGHT_MARGIN_COLOR",
               "METHOD_SEPARATORS_COLOR", "FOLDED_TEXT_BORDER_COLOR", "HINT_BORDER"):
        role = "outlineVariant"
    elif u == "ANNOTATIONS_COLOR":
        role = "onSurfaceVariant"
    elif u == "ANNOTATIONS_LAST_COMMIT_COLOR":
        role = "onSurface"
    elif u in ("DOCUMENTATION_COLOR", "LOOKUP_COLOR", "INFORMATION_HINT", "QUESTION_HINT",
               "NOTIFICATION_BACKGROUND", "PROMOTION_PANE", "RECENT_LOCATIONS_SELECTION"):
        role = "surfaceContainerHigh"
    elif u == "ERROR_HINT":
        role = "errorContainer"
    elif u == "DIFF_SEPARATORS_BACKGROUND":
        role = "surfaceVariant"
    elif u.startswith("VCS_ANNOTATIONS_COLOR_"):
        idx = int(u.rsplit("_", 1)[-1]) if u.rsplit("_", 1)[-1].isdigit() else 1
        t = {1: 0.55, 2: 0.42, 3: 0.30, 4: 0.18, 5: 0.08}.get(idx, 0.3)
        return _editor_strip(mt.mix(scheme["surface"], scheme["primaryContainer"], t))
    elif u.startswith("ADDED_LINES_COLOR") or u == "IGNORED_ADDED_LINES_BORDER_COLOR":
        role = "primary"
    elif u.startswith("DELETED_LINES_COLOR") or u == "IGNORED_DELETED_LINES_BORDER_COLOR":
        role = "outline"
    elif u.startswith("MODIFIED_LINES_COLOR") or u == "IGNORED_MODIFIED_LINES_BORDER_COLOR":
        role = "quaternary"
    elif "FILESTATUS" in u:
        if "ADDED" in u or "COPIED" in u:
            role = "primary"
        elif "MODIFIED" in u or "RENAMED" in u or "NOT_CHANGED" in u:
            role = "quaternary"
        elif "DELETED" in u or "IGNORED" in u:
            role = "outline"
        elif "MERGED_WITH" in u or "CONFLICT" in u or "UNKNOWN" in u:
            role = "error"
        elif "MERGED" in u:
            role = "tertiary"
        else:
            role = "outline"
    if role:
        return roles[role]
    return _remap_editor(value, seed_h)


def build_editor_scheme(install: AsInstall, seed: str, mode: str,
                        scheme: dict[str, str], palettes: dict,
                        base_scheme_name: str) -> tuple[str, dict]:
    seed_h = palettes["primary"].hue
    defaults = install.default_schemes()
    extra = install.additional_schemes()
    sources: list[dict] = [defaults["Default"]] + extra.get("Default", [])
    if mode == "dark":
        sources += [defaults["Darcula"]] + extra.get("Darcula", [])
    sources.append(install.bundled_scheme(base_scheme_name or ("Islands Dark" if mode == "dark" else "Light")))
    merged = _merge_sources(sources)
    roles = _editor_roles(scheme, palettes, mode)

    colors = {name: _editor_global_value(name, value, scheme, roles, seed_h)
              for name, value in merged["colors"].items()}
    attrs = {name: _map_attr_option(name, attr, roles, seed_h)
             for name, attr in merged["attrs"].items()}

    root = ET.Element("scheme", {
        "name": LABEL[mode], "version": "142",
        "parent_scheme": "Darcula" if mode == "dark" else "Default",
    })
    colors_el = ET.SubElement(root, "colors")
    for name in sorted(colors):
        ET.SubElement(colors_el, "option", {"name": name, "value": colors[name]})
    attrs_el = ET.SubElement(root, "attributes")
    for name in sorted(attrs):
        attr = attrs[name]
        opt_attrs = {"name": name}
        if attr.get("base"):
            opt_attrs["baseAttributes"] = attr["base"]
        option_el = ET.SubElement(attrs_el, "option", opt_attrs)
        if attr.get("fields"):
            value_el = ET.SubElement(option_el, "value")
            for fname in sorted(attr["fields"]):
                f = dict(attr["fields"][fname])
                f["name"] = fname
                ET.SubElement(value_el, "option", f)
    try:
        ET.indent(root, space="  ")
    except AttributeError:  # Python 3.8
        pass
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    return xml, {"colors": len(colors), "attributes": len(attrs)}


# --------------------------------------------------------------------------
# 5. 打包 / 安装 / 切换主题
# --------------------------------------------------------------------------

def _stamp_version() -> str:
    now = time.localtime()
    days = int((time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))
                - time.mktime((2000, 1, 1, 0, 0, 0, 0, 0, -1))) // 86400)
    return f"1.0.{days}.{now.tm_hour * 60 + now.tm_min}"


def _contrast_rows(schemes: dict[str, dict], colors_by_mode: dict[str, dict]) -> list:
    rows = []
    for mode, s in schemes.items():
        checks = [
            ("editor text/surface", s["onSurface"], s["surface"]),
            ("editor keyword/surface", s["syn.keyword"], s["surface"]),
            ("editor string/surface", s["syn.string"], s["surface"]),
            ("editor number/surface", s["syn.number"], s["surface"]),
            ("editor comment/surface", s["syn.comment"], s["surface"]),
        ]
        c = colors_by_mode.get(mode) or {}
        for label, fg, bg in [
            ("UI text-default/editor-bg", c.get("text-default"), c.get("editor-bg")),
            ("UI text-default/main-bg", c.get("text-default"), c.get("main-window-bg")),
            ("UI text-default/tool-bg", c.get("text-default"), c.get("tool-window-bg")),
            ("UI link/editor-bg", c.get("text-link"), c.get("editor-bg")),
            ("UI error/editor-bg", c.get("text-error"), c.get("editor-bg")),
            ("UI white/control-brand-bg", "#FFFFFF", c.get("control-brand-bg")),
            ("UI white/selection-bg-active", "#FFFFFF", c.get("selection-bg-active")),
        ]:
            checks.append((label, fg, bg))
        for label, fg, bg in checks:
            if not fg or not bg:
                continue
            try:
                rows.append((f"{mode} {label}", fg, bg, round(mt.contrast(fg, bg), 2)))
            except (ValueError, TypeError):
                continue
    return rows


def build(seed: str, out_dir: Path, version: str | None = None, root: Path | None = None) -> dict:
    install = AsInstall(root)
    palettes = mt.make_palettes(seed)
    schemes = {m: mt.build_scheme(palettes, m) for m in ("light", "dark")}
    version = version or _stamp_version()

    out_dir = Path(out_dir)
    plugin_dir = out_dir / "plugin"
    # 清理上次生成的 plugin 源码目录，避免残留旧文件
    if plugin_dir.exists():
        shutil.rmtree(plugin_dir)
    (plugin_dir / "META-INF").mkdir(parents=True)
    (plugin_dir / "themes").mkdir(parents=True)
    (plugin_dir / "colorSchemes").mkdir(parents=True)

    colors_by_mode = {}
    stats: dict = {"seed": seed, "version": version, "themes": {}, "schemes": {}}
    for mode in ("dark", "light"):
        doc, base_scheme_name, theme_stats = build_theme_doc(install, seed, mode, schemes[mode], palettes)
        (plugin_dir / THEME_RES[mode]).write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        colors_by_mode[mode] = doc["colors"]
        xml, scheme_stats = build_editor_scheme(install, seed, mode, schemes[mode], palettes, base_scheme_name)
        (plugin_dir / SCHEME_RES[mode]).write_text(xml, encoding="utf-8")
        stats["themes"][mode] = theme_stats
        stats["schemes"][mode] = scheme_stats

    since = str(install.build_number.split(".")[0] or "262")
    plugin_xml = PLUGIN_XML.format(
        plugin_id=PLUGIN_ID, version=version, since=since,
        dark_id=THEME_IDS["dark"], light_id=THEME_IDS["light"],
        dark_theme=THEME_RES["dark"], light_theme=THEME_RES["light"],
    )
    (plugin_dir / "META-INF" / "plugin.xml").write_text(plugin_xml, encoding="utf-8")

    jar = out_dir / "MonetTheme.jar"
    with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in ("META-INF/plugin.xml", THEME_RES["dark"], THEME_RES["light"],
                    SCHEME_RES["dark"], SCHEME_RES["light"]):
            z.write(plugin_dir / rel, rel)

    # 给「从磁盘安装插件」准备的 zip 包（插件根目录 → MonetTheme/lib/MonetTheme.jar）
    zip_path = out_dir / "MonetTheme-plugin.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(jar, f"MonetTheme/lib/{jar.name}")

    stats["jar"] = str(jar)
    stats["zip"] = str(zip_path)
    stats["jar_bytes"] = jar.stat().st_size
    stats["base_version"] = str(install.product.get("version") or "")
    stats["config_dir"] = str(config_dir(install.root, install.product))
    stats["contrast"] = _contrast_rows(schemes, colors_by_mode)
    return stats


def studio_process_count() -> int:
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).stdout
    except OSError:
        return 0
    n = 0
    for line in out.splitlines():
        low = line.lower()
        if '"studio64.exe"' in low or '"studio.exe"' in low:
            n += 1
    return n


def wait_for_close(timeout: int, say=print) -> bool:
    count = studio_process_count()
    if count == 0:
        return True
    say(f"检测到 {count} 个 Android Studio 进程。")
    say("请先保存并关闭 Android Studio，关闭后会自动继续……")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(2)
        if studio_process_count() == 0:
            say("Android Studio 已关闭，继续。")
            return True
    say(f"等待 {timeout} 秒仍未见关闭，跳过 Android Studio。")
    return False


def install_plugin(out_dir: Path, install: AsInstall | None = None) -> Path:
    install = install or AsInstall()
    cfg = config_dir(install.root, install.product)
    jar = Path(out_dir) / "MonetTheme.jar"
    if not jar.is_file():
        raise RuntimeError(f"没有找到插件包：{jar}（先运行 build）")
    target = cfg / "plugins" / "MonetTheme"
    if target.exists():
        shutil.rmtree(target)
    (target / "lib").mkdir(parents=True)
    shutil.copy2(jar, target / "lib" / "MonetTheme.jar")
    return target


def _load_app_xml(path: Path) -> ET.Element:
    if path.exists():
        return ET.fromstring(path.read_text(encoding="utf-8-sig"))
    return ET.Element("application")


def _component(root: ET.Element, name: str) -> ET.Element:
    for comp in root.findall("component"):
        if comp.get("name") == name:
            return comp
    return ET.SubElement(root, "component", {"name": name})


def _backup(path: Path, backup_dir: Path) -> None:
    if path.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_dir / f"{path.name}.monet-backup-{preview_ts()}")


def write_theme_selection(mode: str, install: AsInstall | None = None) -> dict:
    """写 options/laf.xml 和 options/colors.scheme.xml；AS 开着时调用方应先等它关闭。"""
    install = install or AsInstall()
    if studio_process_count():
        raise RuntimeError("Android Studio 正在运行，配置会被退出时覆盖；请关闭后再应用。")
    cfg = config_dir(install.root, install.product)
    options = cfg / "options"
    options.mkdir(parents=True, exist_ok=True)
    backup_dir = cfg / "monet-backups"
    current = "light" if mode == "light" else "dark"

    # 1) UI 主题：LafManager 的 state 子元素直接写在 component 下（没有 <state> 包裹层）。
    #    可用真实持久化结果作参照：
    #    <component name="LafManager"><laf themeId="…"/></component>
    laf_path = options / "laf.xml"
    _backup(laf_path, backup_dir)
    app = _load_app_xml(laf_path)
    comp = _component(app, "LafManager")
    stale = {"state", "laf", "preferred-light-laf", "preferred-dark-laf",
             "preferred-light-editor-scheme", "preferred-dark-editor-scheme",
             "lafs-to-previous-schemes"}
    for old in list(comp):
        if old.tag in stale:
            comp.remove(old)
    ET.SubElement(comp, "laf", {"themeId": THEME_IDS[current]})
    ET.SubElement(comp, "preferred-light-laf", {"themeId": THEME_IDS["light"]})
    ET.SubElement(comp, "preferred-dark-laf", {"themeId": THEME_IDS["dark"]})
    ET.SubElement(comp, "preferred-light-editor-scheme", {"editorSchemeId": LABEL["light"]})
    ET.SubElement(comp, "preferred-dark-editor-scheme", {"editorSchemeId": LABEL["dark"]})
    try:
        ET.indent(app, space="  ")
    except AttributeError:
        pass
    laf_path.write_text(ET.tostring(app, encoding="unicode") + "\n", encoding="utf-8")

    # 2) 当前编辑器方案
    colors_path = options / "colors.scheme.xml"
    _backup(colors_path, backup_dir)
    app2 = _load_app_xml(colors_path)
    comp2 = _component(app2, "EditorColorsManagerImpl")
    for old in comp2.findall("global_color_scheme"):
        comp2.remove(old)
    ET.SubElement(comp2, "global_color_scheme", {"name": LABEL[current]})
    try:
        ET.indent(app2, space="  ")
    except AttributeError:
        pass
    colors_path.write_text(ET.tostring(app2, encoding="unicode") + "\n", encoding="utf-8")
    return {"laf": str(laf_path), "colors": str(colors_path), "backup_dir": str(backup_dir)}


def launch(install: AsInstall | None = None) -> subprocess.Popen:
    install = install or AsInstall()
    exe = install.root / "bin" / "studio64.exe"
    if not exe.exists():
        exe = install.root / "bin" / "studio.exe"
    if not exe.exists():
        raise RuntimeError(f"找不到 Android Studio 启动器：{install.root / 'bin'}")
    return subprocess.Popen([str(exe)], close_fds=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 Android Studio 的 Monet 主题插件")
    ap.add_argument("--seed", help="覆盖种子色，如 #618D6A")
    ap.add_argument("--out", default=str(mt.ROOT / "out" / "as"),
                    help="输出目录（默认 ./out/as）")
    ap.add_argument("--version", help="插件版本号（默认按分钟递增）")
    ap.add_argument("--apply", action="store_true", help="生成后安装并把 Android Studio 切到 Monet（需先关闭 AS）")
    args = ap.parse_args(argv)

    info = mt.detect_windows_theme(args.seed)
    mode = "light" if info["light"] else "dark"
    try:
        stats = build(info["seed"], Path(args.out), args.version)
    except RuntimeError as exc:
        print(f"生成失败：{exc}")
        return 1

    print(f"种子 {info['seed']} · 目标 {LABEL[mode]} · Android Studio {stats['base_version']}")
    print(f"插件：{stats['jar']}  ({stats['jar_bytes'] / 1024:.1f} KB)")
    for m in ("dark", "light"):
        print(f"  {LABEL[m]}: 主题颜色 {stats['themes'][m]['colors']}，"
              f"编辑器颜色 {stats['schemes'][m]['colors']}，属性 {stats['schemes'][m]['attributes']}")
    print("对比度：")
    for label, fg, bg, ratio in stats["contrast"]:
        flag = "OK " if ratio >= 4.5 else "LOW"
        print(f"  {flag} {label:<32} {fg} on {bg}  {ratio}")

    if args.apply:
        try:
            install = AsInstall()
            target = install_plugin(Path(args.out), install)
            paths = write_theme_selection(mode, install)
        except RuntimeError as exc:
            print(f"安装失败：{exc}")
            return 1
        print(f"已安装插件：{target}")
        print(f"已写入：{paths['laf']}")
        print(f"已写入：{paths['colors']}")
        print(f"备份：{paths['backup_dir']}")
        print("启动 Android Studio 后即是新配色。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
