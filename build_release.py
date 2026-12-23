#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_release.py — 生成本项目的发布产物：

    release/MonetTheme-<版本>-win64.exe      单文件可执行程序
    release/MonetTheme-<版本>-source.zip     完整源码包（含构建脚本和工作流）
    release/SHA256SUMS.txt                   上面两个文件的校验和

依赖：Python 3.9+、PyInstaller（`python -m pip install pyinstaller`）。
不依赖网络；PyInstaller 只负责把 Python 标准和源码模块打进 exe。

    python build_release.py
    python build_release.py --version 0.2.0
    python build_release.py --skip-exe         # 只生成源码包（非 Windows 也能跑）
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

# 非中文区域（例如英文/西欧 Windows 的 cp1252）下打印中文不能直接崩掉。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

ROOT = Path(__file__).resolve().parent
RELEASE = ROOT / "release"
BUILD = ROOT / "build"

SKIP_DIRS = {".git", ".idea", ".vscode", "__pycache__", "out", "build", "release", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_exe() -> Path:
    dist = BUILD / "exe"
    work = BUILD / "work"
    if sys.platform != "win32":
        raise RuntimeError("生成 Windows exe 需要在 Windows 上运行；可用 --skip-exe 只打源码包。")
    try:
        import PyInstaller  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("缺少 PyInstaller：先运行 `python -m pip install pyinstaller`。") from exc

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "MonetTheme",
        "--paths", str(ROOT),
        "--distpath", str(dist),
        "--workpath", str(work),
        "--specpath", str(work),
        str(ROOT / "apply_theme.py"),
    ]
    print("打包 exe：", " ".join(cmd))
    subprocess.run(cmd, check=True)
    built = dist / "MonetTheme.exe"
    if not built.is_file():
        raise RuntimeError(f"PyInstaller 没有产出 {built}")
    return built


def source_files() -> list[Path]:
    files: list[Path] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def build_source_zip(version: str) -> Path:
    target = RELEASE / f"MonetTheme-{version}-source.zip"
    prefix = f"MonetTheme-{version}"
    files = source_files()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for path in files:
            z.write(path, f"{prefix}/{path.relative_to(ROOT).as_posix()}")
    print(f"源码包：{target}（{len(files)} 个文件）")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 MonetTheme 的 Release 产物")
    ap.add_argument("--version", default=time.strftime("%Y.%m.%d"),
                    help="发布版本号（文件名和 tag 用，默认当天日期）")
    ap.add_argument("--skip-exe", action="store_true", help="只打源码包")
    args = ap.parse_args(argv)

    version = args.version.lstrip("v")
    RELEASE.mkdir(parents=True, exist_ok=True)
    assets: list[Path] = []

    if not args.skip_exe:
        exe = build_exe()
        exe_asset = RELEASE / f"MonetTheme-{version}-win64.exe"
        shutil.copy2(exe, exe_asset)
        assets.append(exe_asset)

    src_asset = build_source_zip(version)
    assets.append(src_asset)

    checksum_file = RELEASE / "SHA256SUMS.txt"
    lines = []
    for asset in assets:
        digest = sha256(asset)
        lines.append(f"{digest}  {asset.name}")
    checksum_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("校验和：")
    for line in lines:
        print(" ", line)
    print(f"完成，产物在 {RELEASE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
