# Changelog

## v3.0.1 (feature-v3)

### 优化

- 基于 v3.0.1 优化批次计划推进版本收口、输入能力与工程质量改进。

## v3.0.0 (feature-v3)

首个正式发布版本，包含以下 v3 迭代内容。

### 依赖与构建

- 依赖升级：PySide6 `>=6.9,<6.10` → `>=6.12,<6.13`（Qt 6.12.1）；`requirements-build.txt` 的 Nuitka 下限提升到 4.4。适配 Qt 6.12 `QSettings` 的懒反序列化行为，并为旧配置中的 Python 对象（速度渐变颜色）增加受限的安全解码；测试改用未弃用的 `QMouseEvent` 构造函数。

### v3.0.0-6

- 帮助菜单新增「检查更新…」：通过 GitHub Releases API 检查 `alchemist1234/QTracker2` 最新版本，API 限流/临时不可用时自动回退到 `releases.atom`；检查结果缓存 6 小时以限制请求频率，「重新检查」强制刷新；安装版支持后台下载、SHA-256 校验、自动静默安装并重启（Windows 使用 `SHA256SUMS.txt`/PowerShell 更新脚本，macOS 使用 dmg 替换 `.app`），源码运行时可跳转发布页下载。
- 新增智能参数核心 `qtracker/core/detection/autotune.py`（无 Qt 依赖）：多帧图像统计画像（背景明暗极性、光照不均度、噪声 σ 与脉冲比例、多尺度典型粒径及粘连比例）、4 组候选检测参数无监督评分优选、相邻帧 KDTree 位移估计跟踪参数、基于用户样本框的局部特征反推（`infer_params_from_samples`）、5 项简明配置与标准 `AnalysisParams` 双向编译/反编译（`compile_semantic_to_params`/`extract_semantic_from_params`）以及预览诊断与修复建议（`diagnose_preview`）；高分辨率帧（>1280px）自动降采样评估并回缩尺度。
- `DetectionPipeline.preview` 自动附带 `diagnostics`；`blobs.py` 过滤统计细分 `rejected_too_small`/`rejected_too_large` 及其最大/最小面积，用于精确给出修复建议。
- 引擎与控制器：`analysis_runner.py` 新增 `sample_autotune_indices`/`run_autotune`（后台读取抽样帧、可取消）；`DocumentController` 新增 `request_autotune`（支持一键推荐与样本拾取、结果应用、撤销推荐恢复原参数、过期结果丢弃）；`AppSettings` 新增可选字段 `parameter_panel_mode`（默认 `simple`）与 `auto_tune_on_open`（默认 `false`）并接入偏好设置与 `docs/formats.md`。
- UI：`ParameterPanel` 增加「智能简明 / 专业完整」双模式切换、5 组直观语义控件、`✨ 智能推荐参数` / `🎯 拾取粒子调参` / `撤销推荐` 按钮与置信度状态、可操作预览诊断条（一键修复）；`CanvasTool.SAMPLE_PICK` 支持点击/框选/Alt 负样本并绘制采样框；主窗口新增拾取工具动作（快捷键 `P`）、工具栏页、样本清除与自动调参信号联动。
- 预设与翻译：新增内置场景预设 `darkfield-fluorescence.json`、`fluid-tracer-fast.json`；`translations/qtracker_en.ts` 补齐新文案并重新编译 `.qm`；更新 `docs/user-guide.md` 与 `docs/formats.md`。
- 移除分析参数面板的预设导入/导出按钮（保留 `.qpreset` 读写、CLI `--preset` 与程序化 `import_preset`/`export_preset` 能力）。
- 测试：新增 `tests/unit/core/test_autotune.py`（6 类合成显微场景：暗场亮斑、明场暗球、强光照梯度、高斯/脉冲噪声、粘连双粒子、大小混杂样本拾取 + 语义往返 + 诊断修复）与 `tests/unit/ui/test_autotune_ui.py`（简明/专家模式、画布拾取、自动调参/撤销、预览诊断一键修复、设置序列化）。

### v3.0.0-5 (feature-v3)

- 版本与构建信息：`qtracker/__init__.py`/`pyproject.toml` 版本统一为 `3.0.0`；新增 `qtracker/build_info.py` 与生成的 `qtracker/_build_info.py`，`--version` 输出 `QTracker 3.0.0 (build <sha>, Qt ..., PySide6 ...)`；新增 `--smoke-test`（offscreen 输出 `SMOKE_OK`，退出码 0）。
- 国际化：新增 `qtracker/i18n.py`（语言解析/翻译器安装卸载/Qt 与应用翻译加载）、`translations/qtracker_en.ts` 与编译后的 `.qm`；新增 `scripts/update_translations.py` 调用 `pyside6-lupdate`/`lrelease`，含 370 条源文案英文翻译；错误消息按稳定错误码本地化。
- 错误体系：core 异常增加稳定 `code`、`context` 与 `to_dict()`（取消/编码器缺失/xlsx 不可用等）；UI 错误映射改为按错误码查询并支持英文。
- CLI：新增不依赖 Qt 的 `qtracker/cli.py`（`analyze`、`export-data`）与 `qtracker/__main__.py`；支持帧范围/预设/输出项目与 CSV/JSON 导出，退出码 0 成功/2 参数/3 视频解码/4 任务/130 取消；导入 CLI 不加载 PySide6。
- 应用与帮助：应用路径增加 `samples_dir()`/`translations_dir()`/`user_guide_path()`/`third_party_notices_path()`；新增内置示例视频 `qtracker/resources/samples/sample.mp4`（640×360/30fps/90 帧，约 21 KB）；日志支持 faulthandler；帮助菜单增加用户指南、打开日志目录、第三方许可，重写“关于”对话框展示版本/SHA/Qt/PySide6/Python/PyAV/构建时间。
- 主题与平台：新增 `SystemThemeWatcher` 跟随系统主题变化；示例视频生成脚本 `scripts/make_sample.py`/`tools/make_sample.py`。
- 打包与发布：新增 Nuitka 构建脚本 `scripts/build.py`（测试/翻译/资源收集/Qt 模块精简/`_build_info` 生成/dry-run）、`requirements-build.txt`、`scripts/verify_bundle.py`（检查预设、翻译、示例、图标、Qt 平台插件、FFmpeg 库、许可及可执行文件冒烟）、`packaging/windows/QTracker.iss`（per-user/全用户可选、.qtrk 关联、视频“打开方式”、卸载保留用户数据）、`packaging/macos/{Info.plist.template,entitlements.plist,sign_notarize.sh,verify_macos.sh}`、`scripts/build_windows.ps1`、`scripts/build_macos.sh`、`scripts/verify_windows.ps1`；更新 `.github/workflows/ci.yml`（Windows+macOS 矩阵）并新增 `release.yml`（tag 构建、可选签名公证、校验和、Release Notes）。
- 文档与资源：重写 `README.md`（中文为主+英文简述、截图、安装/快速上手/概念/迁移/快捷键/格式/配置/CLI/构建/测试/排查/许可/已知限制）；新增 `docs/user-guide.md`、`docs/formats.md`、`docs/dev/{architecture,release,glossary}.md`、`LICENSE`（MIT）、`THIRD_PARTY_NOTICES.md` 与 `docs/images/{main,results,settings}.png`；v3.5 UI/示例/指引文本全部经过翻译提取（370 条，英文覆盖 100%）。
- 最终验收：新增 `tools/bench/soak_v35.py`（反复打开/预览/分析/导出/关闭的浸泡与线程/RSS 检查）与 `tools/bench/bench_v35.py`，汇总 v3.0 基线与 v3.2–v3.4 指标生成 `docs/benchmarks/v3.5.{md,json}`：3 轮浸泡 RSS 119.6→120.2 MB（+0.5%），线程稳定；百万观测打开 0.48 s、画布重绘 13.82 ms、导出 302.57 fps、预览 0.162 s，均满足目标；1080p 分析吞吐 31.62 fps 仍未达 60 fps 绝对目标（同口径加速 6.52×）。
- 测试：新增/更新 app 冒烟、i18n/CLI/构建/帮助/示例视频等覆盖；所有测试在 offscreen 下通过，ruff clean。

### v3.0.0-4 (feature-v3)

- 新增 `qtracker.app` 与新版 `MainWindow`：欢迎页、编辑器壳（左粒子列表/中自绘画布+时间线/右分析·显示·校准面板）、结果停靠面板、任务中心、状态栏任务摘要、Toast 通知、浅/深/系统主题、偏好设置、拖放与命令行打开；删除整个旧 `src/` 应用代码与旧导出/结果窗口。
- 新增配置与迁移：`qtracker.app_paths`（`QStandardPaths` 路径）、`settings.json`、首次启动旧 `config.ini` → `legacy-v2.qpreset` 预设 + `config.ini.v2.bak` 备份 + 迁移提示；内置/用户预设保存/删除/导入/导出。
- 新增无 Qt 的 `core/project/document.py`（`Document`/顶层参数合并/快照复制）与 `TrackSet.copy()/subset()`；`core/io/export.py` 支持 CSV（UTF-8-SIG、动态单位列、NaN 空值）、JSON（schema_version=1/units/calibration/可选 summary）、XLSX（可选 `openpyxl`，缺失时清晰错误）及原子临时文件/取消清理。
- 新增 `ui/commands.py` 全套 `QUndoCommand`（添加/移动、删除观测/轨迹、合并、拆分、重命名、补齐缺口、重新分析 `ReplaceTracksCommand`），保证撤销/重做往返与 `next_id` 单调不复用。
- 新增 `DocumentController`：文档生命周期、撤销栈与 dirty 规则（参数/显示/校准/ROI/帧范围非撤销标脏）、`maybe_save`/保存/另存/自动保存/崩溃恢复、最近项目/视频、只读源缺失流程、源重定位校验、分析与预览任务协调、导出快照与默认值记忆；`PreviewController` 150 ms 防抖/取消/过期丢弃；`MetricsController` 后台计算/令牌校验；`ExportController` 视频/数据后台导出与通知。
- 新增粒子列表/指标明细/轨迹汇总模型、速度曲线图、颜色与渐变编辑器、时间线滑块、参数/显示/校准页、结果面板、任务中心、导出向导与源定位/偏好/关于/保存预设对话框；`TaskManager` 支持 `replace_existing`、历史快照 `tasks_snapshot()/history()`（最近 20 条）与 `remove_finished()`；`FrameProvider` 增加 `clear()`/`set_cache_budget()`/`sig_meta_indexed`。
- 画布增量：`set_preview_result` 预览掩膜/青色检测点、无源只读时在深色底绘制轨迹、分析 ROI 青色虚线/导出 ROI 绿色实线、右键补齐缺口/在光标处添加观测；ADD 工具支持可编辑编号并在添加后自动跳到未使用编号。
- 新 UI 用户可见文案使用 `tr()`（为 v3.5 提取准备）；`ui/errors.py` 将 core 异常映射为本地化消息。
- 新增 `tools/bench/bench_v34.py` 与 `docs/benchmarks/v3.4.{md,json}`：100 万观测大项目保存约 0.57 s、打开约 0.48 s（≤2 s 目标）、预览包含防抖约 0.16 s（≤0.3 s 目标）、自动保存后台写入期间主线程事件循环最大间隔约 20 ms。
- 测试：重写并新增 core document/io export/commands/controllers/migration/新主窗口全流程与启动冒烟测试；`src/` 相关旧测试移除。

### v3.0.0-3 (feature-v3)

- 新增 `qtracker.core.render`：纯数据 `DisplayList` 图元（点/轨迹/标签/矩形/线/比例尺）、`build_display_list`
  （30 帧窗口/all、速度渐变、筛选/选中、1-based 帧号、比例尺）、布局与颜色渐变辅助；`DisplaySettings` 增补
  `scale_bar_color`/`scale_bar_font_size_pt`（schema_version=1 往返测试）。
- 新增 `qtracker.render.qpainter_backend`：屏幕与离屏导出共用 QPainter 后端（只依赖 QtGui，可工作线程运行），
  字体回退链/解析缓存、选中光晕、轨迹批量绘制与路径缓存、文字测量缓存、裁切/缩放离屏渲染与像素对齐测试。
- 新增 `qtracker.ui.canvas` 自绘画布：缩放/平移（滚轮锚点、空格/中键拖拽、F 适配）、点选/Ctrl 多选/框选、
  拖拽移动（Shift 约束、越界钳制）、方向键微调、添加粒子、ROI 创建/移动/8 手柄缩放/清除、测距、右键菜单、
  预览掩膜接口；QImage→QPixmap 换帧缓存与 `QPolygonF` 轨迹缓存。
- 新增 `qtracker.ui.playback.PlaybackController`：真实时间播放时钟、倍速/步进/循环、丢帧不排队、
  FrameProvider 请求/预取与取消；`TrackController` 过渡控制器统一持有 TrackSet/选中/帧/ROI/显示/校准并缓存 DisplayList。
- 新增 `qtracker.core.video.writer` + `qtracker.engine.export_runner`：PyAV 编码、编码器探测/质量档位、
  MP4/MOV/AVI/WebM 导出（替代旧 AVI/FLV/OGV）、裁切/缩放/偶数尺寸、叠加层离屏渲染、后台任务进度/取消/原子落盘；
  `ExportVideoDialog` 最小导出对话框。
- 旧 MainWindow 壳接入新画布/控制器/播放/导出：工具栏按钮映射新工具，筛选框、结果对话框（改用 core metrics）、
  测距校准、ROI 裁切、显示设置桥接（`qtracker.compat.display_bridge`）全部接通。
- 退役并删除 `VideoScene`、`VideoView`、`DataHelper`、`ParticlePositions`、QGraphicsItem 粒子/轨迹/裁切类、
  `src/worker.py` 与旧同步导出/播放计时器；颜色/渐变控件拆分到 `src/view/color_widgets.py`。
- 新增 `tools/bench/bench_v33.py` 与 `docs/benchmarks/v3.3.{md,json}`：1080p/200 粒子/30 帧轨迹画布重绘中位
  13.82 ms（≤16 ms 目标），导出 303 帧/秒，取消 15 ms 且无 `.part` 残留，主线程事件循环中位间隔 5 ms。
- 行为变化：导出格式改为 MP4/MOV/AVI/WebM；添加粒子改为点击直接添加（默认 max+1，指定编号走右键菜单）；
  裁切改为 ROI 工具有手柄可移动缩放；粒子/轨迹/标记由统一渲染后端绘制，按钮/字体细节略有差异；旧界面显示桥接
  轨迹回溯为 `all` 保持视觉一致。

### v3.0.0-2 (feature-v3)

- 新增 `qtracker.core.detection`（阈值/Otsu/自适应/旧梯度模式、ROI、形态学、亚像素质心、粒子分裂、预览掩膜）。
- 新增 `qtracker.core.tracking`（Kalman2D、轨迹生命周期、匈牙利匹配、合并/拆分/重标/插值/增删改编辑原语）。
- 新增 `qtracker.core.analysis.compute_metrics`（逐帧速度/角度/位移与轨迹汇总，支持 µm/px 与 VFR 时间轴）。
- 新增 `qtracker.engine`：`TaskManager`、`FrameProvider`、`run_analysis`/`run_preview`，支持进度、取消、并行检测、有界内存缓存与任务冲突控制。
- 旧界面切换到新引擎：删除 `src/worker.py`、`frames_base64` 全量帧存储与 `QtAsyncio`；`VideoScene`/`MainWindow` 通过 `TrackSetAdapter`、`TaskManager`、`FrameProvider` 工作。
  - 状态栏显示分析进度，工具栏新增“停止分析”；切换文件/关闭窗口会取消后台任务并丢弃旧源结果。
  - 帧号显示为原始视频 1-based 帧号；分析范围由旧起始/结束帧设置桥接。
  - 旧界面手工编辑（移动/添加/删除/合并）直接作用于 `TrackSet`；结果计算使用新指标引擎。
  - 导出视频改为使用独立顺序解码器读取源视频并同步渲染（后台离屏导出计划于 v3.3）。
- 新增 `tests/fixtures/{synthetic_images,legacy_gradient_reference}.py` 及大量检测/跟踪/指标/引擎/旧界面集成测试。
- 新增 `tools/bench/bench_v32.py` 与 `docs/benchmarks/v3.2.{md,json}`（同口径较 v3.0 基线约 6.5× 分析提速，1080p1000 帧分析峰值内存 672 MB，2000 帧 741 MB）。

### v3.0.0-1

- 新增无 Qt 依赖的 `qtracker.core`：领域模型、Pydantic 参数/显示模型、PyAV 视频源、有界帧缓存、`.qtrk` 项目存储、配置/预设模型。
- 新增 `qtracker.compat.legacy_config` 旧配置迁移器与内置预设。
- 依赖新增 `av`、`pydantic`、`scipy`。

### v3.0.0-0 工程基线

- 建立工程基线：`pyproject.toml`/`uv.lock`、pytest/ruff/CI、日志与异常钩子、配置迁移到系统应用目录、性能基线工具与报告。
- 修复：粒子编号从 1 开始、添加默认编号、播放末尾回绕、加载取消与会话隔离、导出扩展名大小写/临时文件/错误提示、CSV UTF-8 BOM、帧范围校验、无效设置项标识、无视频时动作禁用。
