#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vs_theme_pkg.py — 把 Monet 色板套到 Visual Studio 的整壳主题上。

做法：不发明主题格式，直接以 VS 自带的 Theme.Dark.pkgdef / Theme.Light.pkgdef
以及各包追加的 pkgdef 为模板，收集该主题的全部组件（VS 2026 的 Dark 是 83 个、
约 3000 个颜色项），只替换每个颜色项的 4 个字节（RGBA），
其余结构、长度、组件顺序、GUID 一字不动；再按官方注册形状写 pkgdef，
打成 VSIX 交给 VSIXInstaller。

    python vs_theme_pkg.py                # 生成 out/vs/MonetMaterial.vsix
    python vs_theme_pkg.py --seed 618D6A
    python vs_theme_pkg.py --print-colors # 只打印重上色映射统计
"""
from __future__ import annotations

import argparse
import os
import re
import struct
import subprocess
import uuid
import zipfile
from pathlib import Path

import monet_theme as mt

BASE = {
    "dark": ("Theme.Dark.pkgdef", "{1DED0138-47CE-435E-84EF-9EC1F439B749}"),
    "light": ("Theme.Light.pkgdef", "{DE3DBBCD-F642-433C-8353-8F1DF4370ABA}"),
}
NS = uuid.UUID("6f1a3c62-9d1e-4c6a-9a57-8f2f4b1c7d10")
OUR_GUID = {
    "dark": "{" + str(uuid.uuid5(NS, "monet-material.dark")).upper() + "}",
    "light": "{" + str(uuid.uuid5(NS, "monet-material.light")).upper() + "}",
}
LABEL = {"dark": "Monet Dark", "light": "Monet Light"}

BLOCK_RE = re.compile(
    r"\[\$RootKey\$\\Themes\\(\{[0-9a-fA-F-]+\})(?:\\([^\]]*))?\]\s*\r?\n\"Data\"=hex:([0-9a-fA-F,\r\n]+)"
)

_VS_ROOT: Path | None = None


def _vswhere() -> Path | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if not base:
            continue
        candidate = Path(base) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
        if candidate.exists():
            return candidate
    return None


def _vswhere_query(*args: str) -> str:
    vswhere = _vswhere()
    if not vswhere:
        return ""
    try:
        return subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-prerelease", *args],
            capture_output=True, text=True, timeout=60,
        ).stdout.strip()
    except OSError:
        return ""


def find_vs_root() -> Path:
    """定位 Visual Studio：环境变量 MONET_VS_ROOT → vswhere → 常见安装路径。"""
    override = os.environ.get("MONET_VS_ROOT")
    if override:
        root = Path(override)
        if (root / "Common7" / "IDE" / "devenv.exe").exists():
            return root
        raise RuntimeError(f"MONET_VS_ROOT 不是有效的 Visual Studio 目录：{root}")

    for line in reversed(_vswhere_query("-property", "installationPath").splitlines()):
        root = Path(line.strip())
        if line.strip() and (root / "Common7" / "IDE" / "devenv.exe").exists():
            return root

    for base in (Path(r"D:\Program Files\Microsoft Visual Studio"),
                 Path(r"C:\Program Files\Microsoft Visual Studio")):
        if not base.exists():
            continue
        for devenv in sorted(base.glob("*/*/Common7/IDE/devenv.exe")):
            return devenv.parents[2]
    raise RuntimeError("没找到 Visual Studio 安装目录；可设置环境变量 MONET_VS_ROOT 指向它。")


def vs_root() -> Path:
    global _VS_ROOT
    if _VS_ROOT is None:
        _VS_ROOT = find_vs_root()
    return _VS_ROOT


def ide_dir() -> Path:
    return vs_root() / "Common7" / "IDE"


def platform_dir() -> Path:
    return ide_dir() / "CommonExtensions" / "Platform"


def vs_target_range() -> str:
    """VSIX 的 InstallationTarget 版本区间，按已安装的 VS 主版本号推导。"""
    major = None
    version = _vswhere_query("-property", "installationVersion")
    if version:
        try:
            major = int(version.split(".")[0])
        except ValueError:
            major = None
    if major is None:
        for part in vs_root().parts:
            if part.isdigit() and len(part) <= 2:
                major = int(part)
                break
    major = major or 18
    return f"[{major}.0,{major + 1}.0)"


def collect_blocks(guid: str) -> dict[str, bytes]:
    """VS 的主题不是一个文件：基础 34 个组件来自 Theme.*.pkgdef，
    其余（Shell、EditorColors、ShellInternal…）由各个包的 pkgdef 追加。
    必须把同一个主题 GUID 的全部组件都克隆过来，否则外壳组件缺失，
    VS 会把整个主题当成不完整而回退到基准主题。"""
    pattern = re.compile(
        r"\[\$RootKey\$\\Themes\\" + re.escape(guid) + r"\\([^\]]+)\]\s*\r?\n\"Data\"=hex:([0-9a-fA-F,\r\n]+)",
        re.I,
    )
    comps: dict[str, bytes] = {}
    needle = guid.lower().encode()
    for path in vs_root().rglob("*.pkgdef"):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if needle not in raw.lower():
            continue
        text = raw.decode("utf-8-sig", "replace")
        # pkgdef 长值用行尾反斜杠续行，先把续行拼回单行
        text = re.sub(r"\\\r?\n", "", text)
        for comp, hexdata in pattern.findall(text):
            if comp in comps:
                continue
            comps[comp] = bytes(int(x, 16) for x in re.findall(r"[0-9a-fA-F]{2}", hexdata))
    return comps


def color_offsets(blob: bytes) -> tuple[list[int], int]:
    size, _a, _b = struct.unpack_from("<III", blob, 0)
    if size != len(blob):
        raise ValueError(f"块长度与头部不一致: {size} != {len(blob)}")
    count = struct.unpack_from("<I", blob, 28)[0]
    off = 32
    offsets = []
    for _ in range(count):
        n = struct.unpack_from("<I", blob, off)[0]
        off += 4 + n
        for _ in range(2):
            flag = blob[off]
            off += 1
            if flag:
                offsets.append(off)
                off += 4
    if off != len(blob):
        raise ValueError(f"解析未对齐: {off} != {len(blob)}")
    return offsets, count


def remap(rgba: bytes, seed_h: float) -> bytes:
    r, g, b, a = rgba
    if a == 0:
        return rgba
    L, C, h = mt.lab_to_lch(mt.rgb_to_lab((r / 255, g / 255, b / 255)))
    if L <= 0.6 or L >= 99.4:
        return rgba
    if C < 8:
        # 中性灰要带一点种子色相，否则重上色后表面看起来和原主题一模一样
        new = mt.tone_color(L, 5.0, seed_h)
    elif 60 <= h < 105:
        new = mt.tone_color(L, min(max(C, 28), 50), 80.0)
    elif h < 60 or h >= 345:
        new = mt.tone_color(L, min(max(C, 30), 55), 32.0)
    else:
        new = mt.tone_color(L, min(max(C, 16), 40), seed_h)
    rr, gg, bb = mt.hex_to_rgb(new)
    return bytes((round(rr * 255), round(gg * 255), round(bb * 255), a))


def recolor(blob: bytes, seed_h: float) -> tuple[bytes, int]:
    offsets, count = color_offsets(blob)
    buf = bytearray(blob)
    for off in offsets:
        buf[off:off + 4] = remap(bytes(buf[off:off + 4]), seed_h)
    return bytes(buf), count


def pkgdef_text(entries: dict[str, list[tuple[str, bytes]]]) -> str:
    lines = []
    for variant in ("dark", "light"):
        lines.append(f"[$RootKey$\\Themes\\{OUR_GUID[variant]}]")
        lines.append(f'@="{LABEL[variant]}"')
        lines.append(f'"Name"="{LABEL[variant]}"')
        lines.append(f'"FallbackId"="{BASE[variant][1]}"')
        lines.append("")
        for comp, blob in entries[variant]:
            lines.append(f"[$RootKey$\\Themes\\{OUR_GUID[variant]}\\{comp}]")
            lines.append('"Data"=hex:' + ",".join(f"{b:02x}" for b in blob))
            lines.append("")
    return "\n".join(lines)


MANIFEST_TMPL = """<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011"
                 xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="Pattisland.MonetMaterial.Themes" Version="{version}" Publisher="Pattisland" />
    <DisplayName>Monet Material Themes</DisplayName>
    <Description xml:space="preserve">由 Windows 强调色推导的 Monet / Material Design 3 主题（暗色与亮色）。</Description>
    <Tags>theme, material, monet, dark, light</Tags>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Community" Version="{target}">
      <ProductArchitecture>amd64</ProductArchitecture>
    </InstallationTarget>
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.VsPackage" d:Source="File" Path="MonetMaterial.pkgdef" />
  </Assets>
</PackageManifest>
"""

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="vsixmanifest" ContentType="text/xml" />
  <Default Extension="pkgdef" ContentType="text/plain" />
</Types>
"""

RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="R1" Type="http://schemas.microsoft.com/developer/vsx-schema/2011"
                Target="/extension.vsixmanifest" />
</Relationships>
"""


def build(seed: str, out_dir: Path, version: str = "0.1.3", target: str | None = None) -> dict:
    palettes = mt.make_palettes(seed)
    seed_h = palettes["primary"].hue
    entries: dict[str, list[tuple[str, bytes]]] = {}
    stats = {}
    for variant, (_fname, base_guid) in BASE.items():
        blocks = collect_blocks(base_guid)
        recolored = []
        entries_total = 0
        for comp, blob in blocks.items():
            new_blob, count = recolor(blob, seed_h)
            entries_total += count
            recolored.append((comp, new_blob))
        entries[variant] = recolored
        stats[variant] = {"components": len(blocks), "colors": entries_total}

    out_dir.mkdir(parents=True, exist_ok=True)
    pkg = pkgdef_text(entries)
    (out_dir / "MonetMaterial.pkgdef").write_text(pkg, encoding="utf-8")

    vsix = out_dir / "MonetMaterial.vsix"
    with zipfile.ZipFile(vsix, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("extension.vsixmanifest",
                   MANIFEST_TMPL.format(version=version, target=target or vs_target_range()))
        z.writestr("MonetMaterial.pkgdef", pkg)
    stats["pkgdef_bytes"] = len(pkg)
    stats["vsix_bytes"] = vsix.stat().st_size
    stats["seed"] = seed
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description="打包 Monet 整壳主题为 VSIX")
    ap.add_argument("--seed", help="覆盖种子色")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "out" / "vs"))
    ap.add_argument("--print-colors", action="store_true", help="只打印颜色映射示例")
    ap.add_argument("--version", default="0.1.3", help="VSIX 版本号")
    args = ap.parse_args()

    info = mt.detect_windows_theme(args.seed)
    seed = info["seed"]
    if args.print_colors:
        palettes = mt.make_palettes(seed)
        samples = ["#1E1E1E", "#2D2D30", "#007ACC", "#569CD6", "#F44747", "#D7BA7D", "#B5CEA8", "#68217A"]
        print(f"种子 {seed} · 色相 {palettes['primary'].hue:.1f}")
        for s in samples:
            rgba = mt.hex_to_rgb(s)
            out = remap(bytes((round(rgba[0] * 255), round(rgba[1] * 255), round(rgba[2] * 255), 255)), palettes["primary"].hue)
            print(f"  {s} -> #{out[0]:02X}{out[1]:02X}{out[2]:02X}")
        return 0

    try:
        stats = build(seed, Path(args.out), args.version)
    except RuntimeError as exc:
        print(f"错误：{exc}")
        return 1
    print(f"种子 {seed}")
    for variant in ("dark", "light"):
        print(f"  {variant:5} 组件 {stats[variant]['components']}  颜色项 {stats[variant]['colors']}")
    print(f"pkgdef {stats['pkgdef_bytes']} 字节 · vsix {stats['vsix_bytes']} 字节")
    print(f"输出 {Path(args.out)}")
    for variant in ("dark", "light"):
        print(f"  {LABEL[variant]:12} GUID {OUR_GUID[variant]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
