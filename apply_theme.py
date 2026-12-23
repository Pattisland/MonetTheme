#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键把当前 Windows 主题色变成 VS Code / Visual Studio / Android Studio 的 Monet 主题。

流程：
  1. 读系统强调色与明暗模式
  2. 重新生成色板（VS Code 主题 JSON + VS 的 pkgdef/VSIX + Android Studio 主题插件）
  3. VS Code：更新扩展、切换 workbench.colorTheme
  4. Visual Studio：等 VS 关闭 → 安装/升级 VSIX → 合并配置
  5. Android Studio：等 AS 关闭 → 安装主题插件 → 写入 laf.xml / colors.scheme.xml

用法：
    python apply_theme.py            # 一键应用（VS 没关会等你关）
    python apply_theme.py --no-vs    # 只处理 VS Code
    python apply_theme.py --no-as    # 跳过 Android Studio
    python apply_theme.py --vscode-live   # 额外写入 colorCustomizations，免重载立即生效
    python apply_theme.py --launch   # 结束后打开 Visual Studio
    python apply_theme.py --launch-as # 结束后打开 Android Studio
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import monet_theme as mt
import vs_theme_pkg as vp
import as_theme_pkg as atp

def vs_tools() -> tuple[Path, Path]:
    """返回 (VSIXInstaller, devenv)，VS 安装目录由 vs_theme_pkg 自动定位。"""
    ide = vp.ide_dir()
    return ide / "VSIXInstaller.exe", ide / "devenv.exe"


def say(msg: str = "") -> None:
    print(msg, flush=True)


def vs_process_count() -> int:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq devenv.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).stdout
    except OSError:
        return 0
    return sum(1 for line in out.splitlines() if "devenv.exe" in line.lower())


def wait_for_vs_close(timeout: int) -> bool:
    count = vs_process_count()
    if count == 0:
        return True
    say(f"检测到 {count} 个 Visual Studio 进程。")
    say("请先保存并关闭 Visual Studio，关闭后会自动继续……")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(2)
        if vs_process_count() == 0:
            say("Visual Studio 已关闭，继续。")
            return True
    say(f"等待 {timeout} 秒仍未见关闭，跳过 Visual Studio。")
    return False


def stamp_version() -> str:
    """按分钟递增的版本号，保证重复应用也能升级同一扩展。"""
    now = time.localtime()
    days = int((time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))
                - time.mktime((2000, 1, 1, 0, 0, 0, 0, 0, -1))) // 86400)
    return f"1.0.{days}.{now.tm_hour * 60 + now.tm_min}"


def bump(version: str) -> str:
    head, _, last = version.rpartition(".")
    return f"{head}.{int(last) + 1}"


def install_vs(seed: str, out_dir: Path, base_version: str) -> bool:
    installer, devenv = vs_tools()
    if not installer.exists():
        say(f"找不到 VSIXInstaller：{installer}")
        return False

    version = base_version
    for attempt in range(3):
        say(f"打包主题（版本 {version}）……")
        vp.build(seed, out_dir, version)
        vsix = out_dir / "MonetMaterial.vsix"
        proc = subprocess.run([str(installer), "/quiet", str(vsix)],
                              capture_output=True, text=True, errors="replace")
        if proc.returncode == 0:
            say("  已安装。")
            break
        say(f"  安装器返回 {proc.returncode}，升级版本后重试。")
        version = bump(version)
    else:
        say("安装失败，Visual Studio 这一步跳过。")
        return False

    say("合并 VS 配置（/UpdateConfiguration）……")
    subprocess.run([str(devenv), "/UpdateConfiguration"], capture_output=True, timeout=300)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一键应用 Monet 主题")
    ap.add_argument("--seed", help="覆盖系统强调色，如 #618D6A")
    ap.add_argument("--no-vscode", action="store_true", help="跳过 VS Code")
    ap.add_argument("--no-vs", action="store_true", help="跳过 Visual Studio")
    ap.add_argument("--no-as", action="store_true", help="跳过 Android Studio")
    ap.add_argument("--vscode-live", action="store_true",
                    help="额外写 colorCustomizations（无需重载，但会覆盖其它主题）")
    ap.add_argument("--launch", action="store_true", help="结束后启动 Visual Studio")
    ap.add_argument("--launch-as", action="store_true", help="结束后启动 Android Studio")
    ap.add_argument("--wait", type=int, default=300, help="等 VS / Android Studio 关闭的秒数，默认 300")
    ap.add_argument("--no-pause", action="store_true",
                    help="打包成 exe 后结束时不要等待回车（脚本调用时用）")
    args = ap.parse_args(argv)

    info = mt.detect_windows_theme(args.seed)
    seed = info["seed"]
    mode = "light" if info["light"] else "dark"
    label = "Monet Light" if mode == "light" else "Monet Dark"
    say(f"系统强调色 {seed}（{info['source']}）· 当前{'浅色' if info['light'] else '深色'}模式 · 目标主题 {label}")
    say("")

    t0 = time.time()
    say("生成色板……")
    result = mt.write_outputs(seed, info)
    custom = result["customizations"][mode]
    say(f"  完成（{time.time() - t0:.1f}s）")
    say("")

    if not args.no_vscode:
        say("VS Code：")
        try:
            ext = mt.install_extension()
            say(f"  扩展已更新：{ext}")
            settings_path = mt.vscode_settings_path()
            data = mt.load_settings(settings_path)
            data["workbench.colorTheme"] = label
            if args.vscode_live:
                data["workbench.colorCustomizations"] = custom["workbench"]
                token = data.get("editor.tokenColorCustomizations")
                if not isinstance(token, dict):
                    token = {}
                token["textMateRules"] = custom["token"]
                data["editor.tokenColorCustomizations"] = token
            backup = mt.save_settings(settings_path, data)
            say(f"  workbench.colorTheme = {label}")
            say(f"  备份：{backup.name if backup else '（文件原本不存在）'}")
            if args.vscode_live:
                say("  已写入 colorCustomizations，保存即生效。")
            else:
                say("  重载窗口后生效：Ctrl+Shift+P → Developer: Reload Window")
        except Exception as exc:  # noqa: BLE001
            say(f"  失败：{exc}")
        say("")

    if not args.no_vs:
        say("Visual Studio：")
        if wait_for_vs_close(args.wait):
            try:
                ok = install_vs(seed, mt.OUT / "vs", stamp_version())
                if ok:
                    say("  完成。打开 Visual Studio 即是新配色。")
                    if args.launch:
                        subprocess.Popen([str(vp.ide_dir() / "devenv.exe")], close_fds=True)
                else:
                    say("  未完成。")
            except Exception as exc:  # noqa: BLE001
                say(f"  失败：{exc}")
        say("")

    if not args.no_as:
        say("Android Studio：")
        if atp.wait_for_close(args.wait, say):
            try:
                stats = atp.build(seed, mt.OUT / "as", stamp_version())
                say(f"  插件已生成：{stats['jar']}")
                target = atp.install_plugin(mt.OUT / "as")
                paths = atp.write_theme_selection(mode)
                say(f"  已安装插件：{target}")
                say(f"  已选择主题：{label}")
                say(f"  备份：{paths['backup_dir']}")
                if args.launch_as:
                    atp.launch()
                    say("  已启动 Android Studio。")
                else:
                    say("  启动 Android Studio 后生效。")
            except Exception as exc:  # noqa: BLE001
                say(f"  失败：{exc}")
        say("")

    say("全部完成。")
    if getattr(sys, "frozen", False) and not args.no_pause:
        try:
            if sys.stdin is not None and sys.stdin.isatty():
                input("\n按回车键退出……")
        except EOFError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
