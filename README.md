# MonetTheme

读取 Windows 当前的强调色与明暗模式，按 Monet / Material Design 3 生成明暗色板，并应用为
**VS Code**、**Visual Studio** 和 **Android Studio** 主题。

![preview](docs/preview.png)
![visualstudio-preview](docs/visualstudio-preview.png)
![vscode-preview](docs/vscode-preview.png)

## 支持范围

| 应用 | 产出 | 说明 |
| --- | --- | --- |
| VS Code | 主题扩展（`Monet Dark` / `Monet Light`） | workbench、TextMate 规则、语义 token、终端 ANSI 色 |
| Visual Studio 2022/2026 | 整壳 VSIX（`MonetMaterial.vsix`） | 克隆并重上色内置主题的全部组件；编辑器语法色按颜色项角色区分 |
| Android Studio 2026.x | 本机主题插件（`MonetTheme.jar`） | Islands UI 主题 + 编辑器配色方案；包含图标与欢迎页的颜色修正 |
| 其它 | `out/palette.json`、`out/preview.html`、`out/preview.png` | 色板数据与预览 |

## 环境要求

- Windows 10/11
- Python 3.9+（源码运行只需要标准库）
- 可选：VS Code；Visual Studio；Android Studio（Islands UI，2026.x 测试通过）

路径发现方式：

- Visual Studio：`vswhere`；可用环境变量 `MONET_VS_ROOT` 覆盖。
- Android Studio：Windows 注册表 `SOFTWARE\Android Studio`；可用 `MONET_AS_ROOT` 覆盖。
- Android Studio 的用户配置目录按 `product-info.json` 的 `dataDirectoryName` 推导，位于
  `%APPDATA%\Google\AndroidStudio<版本>`；可用 `MONET_AS_CONFIG` 覆盖。

## 快速开始

### 从源码运行

```bash
python apply_theme.py            # 或双击 ApplyTheme.cmd
```

流程：

1. 读取当前 Windows 强调色与明暗模式；
2. 生成三端主题到 `out/`；
3. 更新 VS Code 扩展并切换主题（可跳过）；
4. 关闭 Visual Studio 后安装/升级 VSIX（可跳过）；
5. 关闭 Android Studio 后安装主题插件并写入主题选择（可跳过）。

VS Code 需要执行一次 `Developer: Reload Window`；Visual Studio 和 Android Studio 因为主题插件
在启动时加载，重新打开后生效。

### 使用可执行文件

从 [Releases](https://github.com/Pattisland/MonetTheme/releases) 下载
`MonetTheme-<版本>-win64.exe`，直接运行即可（参数与 `apply_theme.py` 相同）。程序把 `out/`
生成在 exe 所在目录旁。普通双击运行结束时等待回车；脚本调用可加 `--no-pause`。

发布页同时提供独立的源码包 `MonetTheme-<版本>-source.zip` 和 `SHA256SUMS.txt`；
GitHub 自己生成的 `Source code (zip)` 也包含完整源码。

## 命令行参数

`apply_theme.py` / exe：

```bash
python apply_theme.py
python apply_theme.py --seed "#597D35"         # 临时换种子色
python apply_theme.py --no-vs --no-as          # 只处理 VS Code
python apply_theme.py --no-vscode --no-vs      # 只处理 Android Studio
python apply_theme.py --no-as                  # 跳过 Android Studio
python apply_theme.py --vscode-live            # VS Code 额外写 colorCustomizations，保存即生效
python apply_theme.py --launch                 # 结束后启动 Visual Studio
python apply_theme.py --launch-as              # 结束后启动 Android Studio
python apply_theme.py --wait 300               # 等 VS / Android Studio 关闭的秒数
python apply_theme.py --no-pause               # exe 结束时不等回车
```

单独生成或应用某一端：

```bash
python monet_theme.py --info                   # 只打印检测到的 Windows 颜色
python monet_theme.py                          # 只生成 VS Code / VS 的 out 产物
python monet_theme.py --apply-vscode live      # VS Code 热通道：写 settings.json
python monet_theme.py --apply-vscode theme     # VS Code 扩展通道：安装并切换主题
python monet_theme.py --open-preview           # 生成后用浏览器打开预览

python vs_theme_pkg.py                         # 生成 out/vs/MonetMaterial.vsix
python vs_theme_pkg.py --print-colors          # 查看 UI / 编辑器的颜色映射示例

python as_theme_pkg.py                         # 生成 out/as/MonetTheme.jar
python as_theme_pkg.py --apply                 # 安装到 Android Studio 并切换主题
python as_theme_pkg.py --out out/as            # 指定输出目录
```

## 各平台说明

### VS Code

- **扩展通道**：`out/vscode/` 是一个可放进 `~/.vscode/extensions/` 的主题扩展，
  主题名为 `Monet Dark` / `Monet Light`。扩展在启动时扫描，安装或修改主题 JSON 后需要重载窗口。
- **热通道**：`--apply-vscode live` 把颜色写进 `%APPDATA%\Code\User\settings.json` 的
  `workbench.colorCustomizations` 与 `editor.tokenColorCustomizations`，保存即生效；
  它会覆盖其它主题的自定义色。写入前自动备份原文件。

主题使用完整的 MD3 角色：界面背景/容器使用 surface 系列，强调色使用 primary，
语法高亮使用 keyword / string / number / type / function / constant / comment 等角色，
保留多色相以利于辨认。

### Visual Studio

`vs_theme_pkg.py` 不自己维护主题表，而是收集内置 `Theme.Dark` / `Theme.Light` 的全部
pkgdef 组件（2026 的 Dark 共 83 个），只替换每个颜色项的 4 字节 RGBA，再按官方形状写成
独立的 pkgdef 和 VSIX。

- 外壳、控件、菜单等 UI 颜色按色相家族合并到种子色（primary），保持 Monet 整体风格；
- 编辑器组件（C# / XAML / XML / C++ / Razor / 终端等）按颜色项名字映射到 `syn.*` 角色，
  例如 `Keyword`、`class name`、`XAML Name`、`XAML Attribute`、`XAML Attribute Value`、
  `method name` 分别使用不同色相；这样 C# 和 XAML 不会变成清一色的绿；
- 终端 ANSI 颜色按红/绿/黄/蓝/品红/青分别保留色相差异；
- 安装主题必须关闭 Visual Studio；`apply_theme.py` 会等待其退出，再升级 VSIX 并执行
  `/UpdateConfiguration`。隔离实例调试方法见下文“开发与调试”。

如果只需要文本编辑器颜色，也可以导入 `out/vs/Monet-*.vssettings`：
`工具 → 导入和导出设置`，只选择「常规设置 → 字体和颜色」。

### Android Studio

插件是纯资源、无代码的本地主题插件，装在：

```
%APPDATA%\Google\AndroidStudio<版本>\plugins\MonetTheme\lib\MonetTheme.jar
```

主题选择写入 `options/laf.xml`，编辑器方案写入 `options/colors.scheme.xml`；
写入前备份到 `monet-backups/`。脚本会先等待 Android Studio 关闭，因为运行中的 IDE
会覆盖这些配置。

- 主题基于本机 Android Studio 自带的 `Islands Dark` / `Islands Light` 及其父主题链生成；
- 表面、文字、链接、错误、警告等语义 token 使用 MD3 角色；
- 硬编码在 SVG 图标里的默认色（`#3574F0`、`Actions.*`/`Objects.*` 旧色、
  expUI `Gray*`/`Blue*` 等）通过 `icons.ColorPalette` 映射到同一套角色色；
- 补上 Islands 浅合并会丢失的 `WelcomeScreen.groupIconBorderColor`、欢迎页最近项目移除按钮
  `#93A8CF`/`#C9D4E7`/`#AFC8EF` 等颜色；设置页左侧分类栏 `SidePanel.background`
  使用低一层表面色，避免过亮；
- 编辑器配色方案合并 `Default`/`Darcula`、插件追加的 `additionalTextAttributes`
  （Kotlin、Compose、XML、YAML、Markdown、Groovy 等）以及 Islands 编辑器方案，
  按语法角色映射到 `syn.*`；
- 只注册 `targetUi="islands"`；主题文件与编辑器方案在启动时加载，修改后需要重新应用并重启。

生成插件后，也可在 `Settings → Appearance & Behavior → Appearance → Theme` 里手动选择
`Monet Dark` / `Monet Light`。

## 产物

| 路径 | 内容 |
| --- | --- |
| `out/palette.json` | 全部 MD3 角色色值（明/暗） |
| `out/preview.html` / `out/preview.png` | 色块与语法示例预览 |
| `out/vscode/themes/*.json` | VS Code 明/暗主题 |
| `out/vscode/package.json` | VS Code 扩展清单 |
| `out/vscode/color-customizations.*.json` | VS Code 热通道片段 |
| `out/vs/Monet-*.vssettings` | Visual Studio 文本编辑器设置 |
| `out/vs/MonetMaterial.vsix` | Visual Studio 整壳主题包 |
| `out/as/MonetTheme.jar` | Android Studio 主题插件（可直接放进插件目录） |
| `out/as/MonetTheme-plugin.zip` | 同上的分发 zip（用于「从磁盘安装插件」） |
| `out/as/plugin/` | 可读中间产物：主题 JSON、编辑器 XML、`plugin.xml` |

## 设计与实现

### 色板

- sRGB → CIELAB / LCh；每个色板由种子色的色相 + 固定彩度构成，用 L\* 作为 tone（0–100），
  超出 sRGB 时二分收缩彩度做 gamut 映射；
- `primary` 取种子色，`secondary` 同色相降彩度，`tertiary` 色相 +60°，
  `quaternary` +120°，`complement` +180°，另含 `warning`（琥珀）和 `error`（红）；
- 明暗方案采用 MD3 基线角色（primary/primaryContainer/surface/outline 等）；
- 生成时打印主要配对的 WCAG 对比度。

### 各端映射

- **VS Code**：主题 JSON 完全按语义角色生成。
- **Visual Studio**：二进制颜色项被重上色，外壳 UI 使用种子色，编辑器语法按颜色项角色或
  色相家族分配不同角色色；不改变二进制结构、组件顺序和 GUID。
- **Android Studio**：读取并合并 Islands 主题链与编辑器方案，生成完整主题 JSON 和
  XML 配色方案；同时通过 `icons.ColorPalette` 重上色常见硬编码图标色。

## 已知限制

- **VS Code 主题文件是冷通道**：修改扩展内的 JSON 不会热更新，需要重载窗口；
  热通道是 `settings.json` 里的 `colorCustomizations`。
- **Visual Studio 主题安装必须关闭 VS**；VS 2022/2026 的整壳主题通过 pkgdef/VSIX 提供。
  内置主题组件可能随 VS 版本变化，升级 IDE 后重新运行生成脚本即可。
- **Android Studio 只支持 Islands UI**（2026.x 默认）；旧版 classic/new UI 不会出现主题。
  升级 Android Studio 后建议重新生成插件，以匹配新的内置主题。
- `.vssettings` 的颜色字节序按 Windows COLORREF 写成 `0x00BBGGRR`；如导入后红蓝互换，
  用 `--vs-order rgb` 重新生成。
- Android Studio 的 `text-over-accent` 保持白色，带文字的品牌按钮沿用原主题亮度，
  只改变色相与彩度，以保持原有对比度关系。

## 开发与调试

### 生成 Release 产物

```bash
python -m pip install pyinstaller
python build_release.py --version 0.2.0
python build_release.py --skip-exe       # 只生成源码 zip
```

产物位于 `release/`：

- `MonetTheme-<version>-win64.exe`
- `MonetTheme-<version>-source.zip`
- `SHA256SUMS.txt`

仓库内有 GitHub Actions 工作流 `.github/workflows/release.yml`：推送 `v*` 标签时，
在 Windows 运行器上构建 exe 与源码包，并自动创建一个 GitHub Release，
把可执行文件和源码包作为两个独立资产上传。

```bash
git tag v0.2.0
git push origin v0.2.0
```

### Visual Studio 隔离实例

```powershell
$IDE = "C:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE"   # 按实际安装路径替换
& "$IDE\VSIXInstaller.exe" /quiet /rootSuffix:MonetTest out\vs\MonetMaterial.vsix
& "$IDE\devenv.exe" /RootSuffix MonetTest /UpdateConfiguration
& "$IDE\devenv.exe" /RootSuffix MonetTest
& "$IDE\VSIXInstaller.exe" /quiet /rootSuffix:MonetTest /u:Pattisland.MonetMaterial.Themes
```

隔离实例数据在 `%LOCALAPPDATA%\Microsoft\VisualStudio\<实例><后缀>` 目录下。

### 实现语言

当前实现是纯 Python 3.9+ 标准库，运行时开销主要在读取 IDE 安装目录和图片/主题文件，
不在计算，因此后续是否改用 Go / Rust / C# 重写主要是发布体积与启动速度的权衡。
目前用 PyInstaller 生成单文件 exe 即可满足 Windows 分发需求。

## 故障排查

| 现象 | 处理 |
| --- | --- |
| VS Code 主题列表里没有 Monet | `Developer: Reload Window`；确认扩展已放进 `~/.vscode/extensions/` |
| VS Code 改了主题不生效 | 主题 JSON 是冷通道，重载窗口或重新选择主题；热通道用 `--vscode-live` |
| VS 颜色没变 / 还是旧配色 | 完全关闭 VS 后重新运行 `apply_theme.py`；确认安装的是新 VSIX 版本 |
| Android Studio 主题没切换 | 关闭 AS 后执行 `apply_theme.py` 或 `as_theme_pkg.py --apply`；检查 `Settings → Appearance & Behavior → Appearance → Theme` |
| Android Studio 插件未加载 | 检查 `%APPDATA%\Google\AndroidStudio<版本>\plugins\MonetTheme\lib\MonetTheme.jar`，重启 AS |
| 某些图标仍是原色 | 把截图发给维护者，补充该图标的硬编码颜色到 `icons.ColorPalette` 映射 |

## License

MIT，见 [LICENSE](LICENSE)。
