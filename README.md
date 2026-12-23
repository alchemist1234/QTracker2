# QTracker

QTracker 是一个面向显微镜微纳粒子视频的轨迹分析工具：输入视频，完成粒子检测、跟踪、手动校正、比例尺/帧率校准与运动指标计算，并导出标注视频和结构化数据。v3.5.0 提供全新 Qt/PySide6 界面、后台分析/渲染/导出、项目自动恢复、中文/英文界面、智能参数调参（一键推荐/样本拾取）与检查更新/自动更新，以及命令行工具。

QTracker is a desktop tool for detecting and tracking micro/nanoscale particles in microscopy videos. It provides a modern PySide6 interface, background analysis/rendering/export, crash-safe projects, Chinese/English UI and user guides, smart parameter tuning (one-click recommend / sample picking), update checking and auto-update, and a headless CLI.

![QTracker 主界面](docs/images/main.png)

## 安装与启动

### 从源码运行（开发/研究）
要求 Python 3.12 与 [uv](https://docs.astral.sh/uv/)（或 pip）：

```bash
uv sync --extra xlsx          # 安装运行依赖 + 可选 XLSX 导出
uv run python app.py          # 启动图形界面
uv run python app.py --version
QT_QPA_PLATFORM=offscreen uv run python app.py --smoke-test
```

也可以 `uv run python -m qtracker.cli --version`。Linux 无显示环境可用 `QT_QPA_PLATFORM=offscreen`。

### 安装包
- **Windows**：从 Releases 下载 `QTracker-Setup-3.5.0.exe`，运行安装；支持当前用户（默认）或所有用户安装，注册 `.qtrk` 项目文件关联和视频“打开方式”候选，不劫持默认播放器；卸载保留个人配置与恢复文件。
- **macOS**：下载 `QTracker-3.5.0-arm64.dmg`（或对应架构），拖入 Applications；首次运行如为未签名版本，需在“系统设置 → 隐私与安全性”中允许打开（正式发布版经 Developer ID 签名与公证后可双击直接运行）。
- 其他平台可按下方“构建”使用 Nuitka/PyInstaller 从源码构建。

## 快速上手
1. 启动后在欢迎页 **打开视频**、**打开项目**，或点 **示例视频**（内置 640×360、约 3 秒亮斑移动视频）。
2. 右侧“分析”页默认使用「智能简明」模式：选择目标外观、粒子直径、灵敏度等即可，画布显示 150 ms 防抖单帧预览；可点击 **✨ 智能推荐参数** 一键选参，或用拾取工具（`P`）在画布点选/框选典型粒子反推参数；预览异常时可用诊断条一键修复。点击 **开始分析**（F5）。
3. 分析完成后，在画布或粒子列表选择粒子进行拖拽、微调、添加、删除、合并、拆分、重命名或补齐缺口；所有编辑支持撤销/重做（Ctrl+Z / Ctrl+Y）。
4. 在校准页输入 px/µm 或使用测距工具；未校准时指标以 px、px/s 显示。
5. 在结果面板查看明细、轨迹汇总、汇总卡片与速度曲线，可切换全部/筛选/选中范围。
6. Ctrl+E 打开导出向导，导出标注视频（MP4/MOV/AVI/WebM）或数据（CSV/JSON/XLSX）。
7. Ctrl+S 保存 `.qtrk` 项目；程序定时自动保存，异常退出后可恢复。
8. 需要返回欢迎页时，使用 **文件 → 关闭项目** 或工具栏 **关闭项目** 并确认；未保存的更改会先提示保存。
9. 需要更新时，使用 **帮助 → 检查更新…** 检查最新版本；安装版支持下载校验后自动安装并重启，源码运行会跳转发布页。

![分析结果界面](docs/images/results.png)

![偏好设置](docs/images/settings.png)

## 检查更新
- **帮助 → 检查更新…** 通过 GitHub Releases 检查 `alchemist1234/QTracker2` 的最新版本；API 限流或临时不可用时自动回退到 `releases.atom`，检查结果缓存 6 小时（“重新检查”可强制刷新）。
- 偏好设置中可勾选 **启动时自动检查更新**：每次启动在后台检查，发现新版本时自动弹窗提示是否更新（检查失败不打扰用户）。
- Windows 安装版与 macOS `.app` 安装版支持后台下载、SHA-256 校验、自动安装并重启；源码运行或暂无可直接安装的包时会引导前往 GitHub Releases 下载。
- 更新缓存与下载文件位于应用缓存目录的 `updates/`。

## 核心概念
- **检测**：阈值、大津 Otsu、自适应阈值、梯度模式；支持预处理、形态学、面积过滤、亚像素质心和粘连粒子分裂。
- **跟踪**：Kalman 预测 + 匈牙利匹配；搜索半径、最大丢失帧、最小确认帧、过程/观测噪声可调。
- **智能参数调校**：默认「智能简明」面板将目标外观、粒径范围、灵敏度、场景增强和运动档位自动映射到底层检测/跟踪参数；「专业完整」保留全部参数。支持一键智能推荐、`P` 拾取粒子样本调参、撤销推荐恢复原参数，以及预览诊断条一键修复。
- **校准与单位**：帧号内部 0-based，界面和导出以 1-based 原始帧号展示；角度 0° 指向图像 +y 方向（向下），顺时针增加；速度 = 位移/时间。
- **项目 `.qtrk`**：zip 容器（`project.json` + `tracks.npz` CSR 轨迹 + 缩略图），原子写入；记录参数、显示、校准、ROI、帧范围、当前帧与选择。源视频缺失时可重新定位（校验大小/指纹/尺寸）或只读打开（仅查看轨迹与导出数据）。
- **撤销与脏状态**：粒子编辑和重新分析进入撤销栈；参数/显示/校准/ROI/帧范围修改立刻生效并标脏但不入撤销栈。
- **自动保存与恢复**：主线程克隆快照、后台写盘；欢迎页列出恢复项，可恢复或丢弃。
- **性能特性**：单解码线程 + 预算缓存 + 预取；后台并行检测/顺序跟踪；纯数据 `DisplayList` + 单次 QPainter 自绘，屏幕与导出共用；导出后台执行、可取消、`.part-` 临时文件原子替换。

## 从旧版迁移
- 首次启动 v3.4+ 自动检测旧 `config.ini`：备份为 `config.ini.v2.bak`，写入 `legacy-v2.qpreset` 预设，并弹出迁移提示；旧轨迹数据文件不自动迁移，使用新分析引擎重跑。
- 旧设置中的显示/分析参数会映射到新参数模型（梯度检测模式保留为 `gradient`，轨迹回溯保留 `all`）；建议迁移后先用预览核对再分析。
- 旧版 `src/` 界面已退役删除；旧导出格式（AVI/FLV/OGV 等）改为 MP4/MOV/AVI/WebM；数据导出列名随校准单位动态变化。

## 快捷键
打开视频 `Ctrl+O`、打开项目 `Ctrl+Shift+O`、保存 `Ctrl+S`、另存为 `Ctrl+Shift+S`、导出向导 `Ctrl+E`、撤销 `Ctrl+Z`、重做 `Ctrl+Y`（macOS `Cmd+Shift+Z`）、删除观测 `Delete`、删除轨迹 `Ctrl+Delete`、全选可见粒子 `Ctrl+A`、取消选择 `Ctrl+Shift+A`、选择/手型移动/添加/ROI/测距/拾取粒子工具 `V`/`H`/`A`/`R`/`M`/`P`、适配窗口 `F`、100% `Ctrl+1`、放大/缩小 `Ctrl+=`/`Ctrl+-`、开始分析 `F5`、播放/暂停 `Space`、步进 `←`/`→`（有选中粒子时微调）、首/末帧 `Home`/`End`、结果面板 `Ctrl+R`、任务中心 `Ctrl+Shift+T`。

## 文件格式
- `.qtrk` 项目（`project.json` schema_version=1 + `tracks.npz` CSR-v1 + `thumbnail.png`）。
- `.qpreset` 预设（内置：`default`、`brightfield-microbeads`、`darkfield-fluorescence`、`fluid-tracer-fast`、`legacy-gradient`；用户预设位于配置目录 `presets/`）。
- `settings.json`（schema_version=1，损坏自动备份重建）。
- 导出：CSV（UTF-8-SIG、动态单位列、NaN 空值）、JSON（schema_version=1，含 units/calibration/可选 summary）、XLSX（需 `openpyxl`）。
- 视频导出：MP4(H.264)、MOV、AVI(MPEG-4/MJPEG)、WebM(VP9)，`yuv420p`，偶数尺寸。
- 详细字段定义见 [docs/formats.md](docs/formats.md)。

## 配置文件与日志位置
- Windows：配置 `%LOCALAPPDATA%\QTracker\QTracker\settings.json`，日志 `%LOCALAPPDATA%\QTracker\QTracker\logs\qtracker.log`。
- macOS：配置 `~/Library/Preferences/QTracker/QTracker/`（Qt 标准配置路径），日志 `~/Library/Logs/QTracker/qtracker.log`。
- 应用内“帮助”菜单可打开用户指南（随界面语言提供中文/英文版本）、日志目录、第三方许可、检查更新… 和“关于”对话框（含版本/构建 SHA/Qt/FFmpeg 信息）。

## 命令行（无 GUI）
CLI 不导入 Qt，可用于批处理/服务器：
```bash
# 分析视频并写出项目（可同时导出数据）
uv run python -m qtracker.cli analyze input.mp4 --project out.qtrk --preset default
uv run python -m qtracker.cli analyze input.mp4 --frames 1:90 --out results.csv
# 对已有项目导出数据
uv run python -m qtracker.cli export-data out.qtrk --format json --output out.json
# 查看帮助/版本
uv run python -m qtracker.cli --help
uv run python -m qtracker.cli --version
```
CLI 退出码：0 成功，2 参数错误，3 视频打开/解码错误，4 分析/导出任务错误，130 取消（Ctrl+C）。详见 `uv run python -m qtracker.cli <cmd> --help`。

## 构建与发布（开发者）
```bash
# 1. 翻译提取/编译（需要 pyside6-lupdate / pyside6-lrelease）
uv run python scripts/update_translations.py
# 2. 生成示例视频
uv run python scripts/make_sample.py
# 3. 检查构建命令（不实际打包）
uv run python scripts/build.py --dry-run
# 4. 实际构建（需安装 requirements-build.txt 中的 Nuitka 等）
uv pip install -r requirements-build.txt
uv run python scripts/build.py
# Windows 安装包（Inno Setup 6）
powershell -ExecutionPolicy Bypass -File scripts/build_windows.ps1
# macOS .app/.dmg + 签名公证
bash scripts/build_macos.sh
# 校验构建产物
uv run python scripts/verify_bundle.py dist/windows/QTracker-3.5.0 --exe QTracker.exe
```
GitHub Actions：`.github/workflows/ci.yml` 在 Windows/macOS 跑 lint、翻译编译、测试与启动冒烟；`.github/workflows/release.yml` 在 `v*` tag 构建 Windows 安装包和 macOS dmg（有 secrets 时签名/公证），生成 `SHA256SUMS.txt` 并发布 Release。详见 [docs/dev/release.md](docs/dev/release.md)。

## 开发与测试
```bash
uv sync --extra xlsx
uv run ruff check .
QT_QPA_PLATFORM=offscreen uv run pytest -q
uv run python app.py --smoke-test
uv run python tools/bench/bench_v35.py
```
架构说明见 [docs/dev/architecture.md](docs/dev/architecture.md)；翻译术语见 [docs/dev/glossary.md](docs/dev/glossary.md)；完整用户文档见 [docs/user-guide.md](docs/user-guide.md) 与 [docs/user-guide.en.md](docs/user-guide.en.md)；v3 迭代设计与重构方案见 `docs/v3/` 和 `docs/重构方案.md`。

## 故障排查
- **无法打开/播放视频**：确认 FFmpeg 支持该编码，查看日志中的解码错误。
- **导出失败提示编码器缺失**：使用包含目标编码器的 PyAV/FFmpeg 构建，或改用其他视频格式/编码器（错误码 `export_encoder_missing`）。
- **XLSX 导出不可用**：安装 `openpyxl`（`uv sync --extra xlsx`），或导出 CSV/JSON；官方安装包已包含。
- **旧配置未迁移**：自动迁移只在首次启动且配置目录中还没有 `settings.json` 时执行；确认旧 `config.ini` 位于旧版配置目录。迁移会生成 `config.ini.v2.bak` 与 `legacy-v2.qpreset`。
- **界面语言**：偏好设置切换后重启；英文界面加载 `translations/qtracker_en.qm`，英文用户指南为 `docs/user-guide.en.md`。
- **检查更新失败**：确认可访问 GitHub Releases；API 限流或临时不可用时会自动回退到 `releases.atom`，结果缓存 6 小时，可点“重新检查”强制刷新。
- **长视频卡顿**：轨迹回溯选择“最近 30 帧”而非“全部”；分析/导出在后台执行，可随时取消。

## 已知限制
- 1080p/1000 帧/100 粒子分析吞吐约 31 fps，低于 60 fps 规划目标（相对 v3.0 同口径加速约 6.5×，达标项为 ≥5× 与内存 ≤1.5 GB）。
- 视频导出按恒定输出 FPS（VFR 输入按时间轴取样）；`all` 长历史轨迹绘制成本高于默认 30 帧窗口。
- XLSX 依赖可选 `openpyxl`；PyInstaller 为备选方案，主发布使用 Nuitka；macOS x86_64 构建视依赖 wheel 可得性另行提供。
- 签名/公证需要相应平台证书与 Apple Developer 凭据；缺少凭据时产出未签名测试包并给出警告。

## 许可证与第三方声明
QTracker 以 MIT License 发布，见 [LICENSE](LICENSE)。PySide6/Qt（LGPLv3）、OpenCV（Apache-2.0）、NumPy/SciPy/PyAV（BSD-3-Clause）、FFmpeg（按 PyAV wheel 配置）、Pydantic（MIT）、openpyxl（MIT，可选）等第三方组件及其许可说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

### English quick start
QTracker analyzes particle trajectories in microscopy videos. Install with `uv sync --extra xlsx`, launch with `uv run python app.py`, open a video or the bundled sample, tune parameters with live preview (Smart Simple mode, one-click Suggest and `P` sample picking), run analysis (F5), edit/undo tracks, calibrate, inspect results and export annotated video or CSV/JSON/XLSX data. Projects (`.qtrk`) are saved atomically and autosaved for crash recovery. Use **Help → Check for Updates…** to check the latest release; packaged builds can download, verify and install updates automatically. Headless batch usage: `python -m qtracker.cli analyze input.mp4 --project out.qtrk`. Build bundles with `scripts/build.py` (Nuitka) and platform scripts under `packaging/`. See `docs/user-guide.en.md` for details.
