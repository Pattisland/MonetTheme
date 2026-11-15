# MonetTheme

> Windows accent color → **Monet / Material Design 3** light & dark themes for **VS Code** and **Visual Studio**.

![preview](docs/preview.png)
![visualstudio-preview](docs/visualstudio-preview.png)
![vscode-preview](docs/vscode-preview.png)

Reads the current Windows accent color + light/dark mode, builds an MD3-style
tonal palette in CIELAB (tone 0–100, gamut-mapped to sRGB) and emits:

- **VS Code** — a ready-to-install color-theme extension (light + dark): 213 workbench colors, 30 TextMate rule groups, semantic tokens, a 16-color terminal palette;
- **Visual Studio 2022/2026** — a VSIX that puts `Monet Dark` / `Monet Light` in the theme picker by cloning the built-in theme data (all 83 components for Dark) and recoloring it in place;
- a live `colorCustomizations` snippet, a palette dump, and an HTML/PNG preview.

**Requirements:** Windows 10/11, Python 3.9+ (standard library only), VS Code, and optionally Visual Studio.
Visual Studio is located through `vswhere`; override with the `MONET_VS_ROOT` environment variable.

```bash
python apply_theme.py            # or double-click ApplyTheme.cmd
```

读取 Windows 当前的强调色与明暗模式，按 Monet / Material Design 3 的
L\* 色调梯生成一套色板，再输出成 **VS Code** 与 **Visual Studio** 的明暗双主题。
色板从种子色推导：`primary` 提升到 L\* 40/80，`secondary` 同色相降彩度，
`tertiary` 色相 +60°，`quaternary` +120°、`complement` +180°，中性色只保留
极低彩度的色相记忆，另加 `warning`（琥珀）与 `error`（红）两块功能色板。

## 一键应用

双击 `ApplyTheme.cmd`（等价的命令行是 `python apply_theme.py`）。它会：

1. 读当前 Windows 强调色与明暗模式；
2. 重新生成两边的主题；
3. VS Code：更新扩展并切到 `Monet Dark` / `Monet Light`；
4. Visual Studio：等你关掉 VS（最多 5 分钟）→ 打包并升级 VSIX → 合并配置。

打开 VS 就是新配色；VS Code 需要 `Developer: Reload Window` 一次（或加 `--vscode-live`
写 `colorCustomizations`，保存即生效，代价是会盖住其它主题的自定义色）。

常用参数：

```bash
python apply_theme.py --no-vs            # 只更新 VS Code
python apply_theme.py --vscode-live      # VS Code 免重载立即生效
python apply_theme.py --launch           # 结束后自动打开 Visual Studio
python apply_theme.py --seed "#597D35"   # 临时换种子色
```

## 用法

\`\`\`bash
python monet_theme.py                 # 检测系统色 → 生成全部产物到 ./out
python monet_theme.py --info          # 只打印检测结果
python monet_theme.py --seed 55815E   # 用指定颜色代替系统强调色（# 可省略）
python monet_theme.py --open-preview  # 生成后用浏览器打开预览

# VS Code 两条应用通道
python monet_theme.py --apply-vscode live   # 写进 settings.json，保存即生效
python monet_theme.py --apply-vscode theme  # 安装扩展并切换 workbench.colorTheme（需重载窗口）
\`\`\`

依赖：Python 3.9+，只用标准库（\`winreg\`）。没有网络请求。

## 产物

| 路径 | 内容 |
| --- | --- |
| \`out/palette.json\` | 解析后的全部角色色值（明/暗），供其它工具复用 |
| \`out/vscode/themes/monet-light-color-theme.json\` | VS Code 主题：亮色（workbench 213 个颜色 + 30 组 TextMate 规则） |
| \`out/vscode/themes/monet-dark-color-theme.json\` | VS Code 主题：暗色 |
| \`out/vscode/package.json\` | 可直接放进 \`~/.vscode/extensions/\` 的扩展清单 |
| \`out/vscode/color-customizations.light.json\` | \`workbench.colorCustomizations\` + \`editor.tokenColorCustomizations\` 片段（热通道） |
| \`out/vscode/color-customizations.dark.json\` | 同上，暗色 |
| \`out/vs/Monet-Light.vssettings\` | Visual Studio 设置文件（导入后覆盖「文本编辑器」颜色项） |
| \`out/vs/Monet-Dark.vssettings\` | 同上，暗色 |
| \`out/preview.html\` / \`out/preview.png\` | 两套主题的色块 + 语法示例预览 |

## 怎么应用

### VS Code —— 冷通道（真正的主题扩展）

\`\`\`bash
python monet_theme.py --apply-vscode theme
\`\`\`

等价于手工把 \`out/vscode/\` 复制成
\`%USERPROFILE%\.vscode\extensions\pattisland.monet-material-theme-0.1.0\\\`，
然后 \`Ctrl+Shift+P → Preferences: Color Theme\` 选 **Monet Dark** / **Monet Light**。
扩展是启动时扫描的，装完要 \`Developer: Reload Window\` 才会出现在列表里。

### VS Code —— 热通道（改完立刻看到）

\`\`\`bash
python monet_theme.py --apply-vscode live
\`\`\`

它把当前明暗模式对应的颜色写进
\`%APPDATA%\Code\User\settings.json\` 的 \`workbench.colorCustomizations\` 与
\`editor.tokenColorCustomizations\`，并先备份原文件为
\`settings.json.monet-backup-<时间戳>\`。

### Visual Studio

1. \`工具 → 导入和导出设置…\`
2. 选「导入选定的环境设置」
3. 选择 \`out/vs/Monet-Dark.vssettings\`（或 Light）
4. 只勾选「常规设置 → 字体和颜色」，下一步 → 完成

导入后编辑器画布换成 Monet 配色；\`.vssettings\` 只覆盖「文本编辑器」这一组
Fonts & Colors（48 个 Item：Plain Text / Comment / Keyword / String / Number /
Class / Function / Property / XML / HTML / XAML …）。

## 直接改「正在应用」的调色板文件，会被程序即时应用吗？

**结论：分两种通道，键值不一样。**

| 通道 | 文件 | 改完是否立刻生效 |
| --- | --- | --- |
| VS Code 主题扩展 | \`extensions/…/themes/*.json\` | **不会**。主题在选中时被解析并缓存在内存，工作台不监视这些 JSON；需要 \`Developer: Reload Window\`，或重新选一次该主题 |
| VS Code 设置 | \`settings.json\` 的 \`workbench.colorCustomizations\` / \`editor.tokenColorCustomizations\` | **会**。设置文件被监视，保存即重算，无需重载 |
| Visual Studio 当前设置快照 | \`%LOCALAPPDATA%\Microsoft\VisualStudio\18.0_<id>\Settings\CurrentSettings.vssettings\` | **不会**。这是 VS 导出的快照，不是输入；VS 不会回头读它 |
| Visual Studio 导入文件 | 任意 \`.vssettings\` | 只在「导入」那一刻读一次，之后写进 VS 私有注册表；改文件本身没有任何效果 |

所以想要"改一个数字、编辑器立刻变"的体验，走 \`settings.json\` 的自定义项；
主题文件属于冷通道，是给主题选择器用的成品。本工具把同一份
\`out/palette.json\` 当唯一真源，两条通道都从它生成，所以两边不会漂移。

## 设计说明与已知限制

- **色板算法**：sRGB → CIELAB，用 L\* 当"色调"（tone 0–100），在每个色调上取
  目标色相/彩度，超出 sRGB 时二分收缩彩度做 gamut 映射。这和 MD3/HCT 的
  "色调 + 色相 + 彩度"模型同构；差别是彩度单位是 Lab 而不是 CAM16。
- **对比度自检**：每次生成都会打印 WCAG 对比度，正文配对全部 ≥ 4.5。
- **VS 的外壳配色改不了**：VS 2019 以后菜单、工具窗、标题栏的颜色由主题包
  （\`Theme.*.pkgdef\`，二进制 Data）决定，用户级 \`.vssettings\` 只能改文本编辑器的
  颜色项。想要整壳换色得做 VSIX（Color Theme Designer 那条路），本工具没做。
- **\`.vssettings\` 的颜色字节序**：按 Windows COLORREF 写成 \`0x00BBGGRR\`。
  如果导入后红蓝互换，用 \`--vs-order rgb\` 重跑一次即可。
- **主题 JSON 的颜色值是 6/8 位 hex**，8 位是带 alpha 的叠色（选区、滑块等）。

## Visual Studio 整壳主题（VSIX，可选）

VS 2019 以后，下拉列表里的主题来自 pkgdef 注册 + 二进制主题数据，用户级
`.vssettings` 改不了它。`vs_theme_pkg.py` 用 VS 自带主题当模板，做整壳换色：

```bash
python vs_theme_pkg.py                 # 生成 out/vs/MonetMaterial.vsix
python vs_theme_pkg.py --print-colors  # 只打印颜色映射示例
```

- 模板：`Theme.Dark.pkgdef` / `Theme.Light.pkgdef`（各 34 组件、1806 个颜色项）
- 只替换每个颜色项的 4 字节 RGBA，结构/长度/组件顺序/GUID 不动
- 规则：中性色保留 L* 并带一点种子色相；蓝紫类强调色 → primary；
  红 → error；黄 → warning；纯黑/纯白不动
- 注册项带 `FallbackId` 指回 Dark/Light，写成标准 pkgdef，由 VS 自己合并

### 隔离实例里试（不碰主实例）

```bash
IDE="D:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE"
"$IDE\VSIXInstaller.exe" /quiet /rootSuffix:MonetTest out\vs\MonetMaterial.vsix
"$IDE\devenv.exe" /RootSuffix MonetTest /UpdateConfiguration   # 把 pkgdef 合并进隔离实例的注册表
"$IDE\devenv.exe" /RootSuffix MonetTest                        # 打开隔离实例看 工具→选项→环境→常规
"$IDE\VSIXInstaller.exe" /quiet /rootSuffix:MonetTest /u:Pattisland.MonetMaterial.Themes   # 卸载
```

隔离实例的数据在 `%LOCALAPPDATA%\Microsoft\VisualStudio\<实例><后缀>\`，
和主实例完全分开。

### 打包时踩到的两个坑

- `VSIXInstaller` 在 VS 2026 里位于 `Common7\IDE\`，不在 `Installer\` 目录。
- `InstallationTarget` 必须写 `<ProductArchitecture>amd64</ProductArchitecture>`，
  否则安装器退出码 2003（NoApplicableSKUs，默认按 x86 比对）。
- 主题二进制里颜色是 **RGBA** 顺序（`#68217A` 在 Light 主题里能对上）。

### 为什么 v1 装了却没效果（2026-11-15 复盘）

第一次只克隆了 `Theme.Dark.pkgdef` 的 34 个组件，结果**主题能选、界面一点不变**。
解剖 `privateregistry.bin` 才看清：

- VS 的主题是**多个 pkgdef 拼出来的**：Dark 实际有 **84** 个组件，来自 24 个文件
  （`EditorColors.pkgdef`、`Shell.Dark.pkgdef`、`ShellInternal.Dark.pkgdef`、
  Copilot/WebTools/VB/C# 各自的 Colors.pkgdef…）。
- 少了 `Shell`/`ShellInternal`，VS 认为主题数据不完整，**静默回退到 FallbackId**，
  于是下拉列表里有这一项、也能选中，但整个界面还是基准主题。
- 内置新主题（CoolSlate/MoonlightGlow）只定义 2 个组件（Shell + ShellInternal），
  其余靠 FallbackId —— 说明壳层至少要有这两个。
- 还有两个细节：长值在 pkgdef 里用行尾反斜杠续行（`\` + 换行），
  以及 `hex:` 必须是**逗号分隔**的字节；否则合并出来的 Data 不可用。
- 纯灰（chroma≈0）如果按"保留彩度"重上色，结果和原色一模一样，
  所以中性色要固定给一点种子色相（现在用 chroma=5），否则视觉上等于没换。

现在 `collect_blocks()` 会扫描全部 pkgdef、按主题 GUID 收集 **83 个组件**再重上色。

## License

MIT —— 见 [LICENSE](LICENSE)。


