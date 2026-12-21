# Changelog

## v3.4 (feature-v3)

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

## v3.3 (feature-v3)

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

## v3.2 (feature-v3)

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

## v3.1

- 新增无 Qt 依赖的 `qtracker.core`：领域模型、Pydantic 参数/显示模型、PyAV 视频源、有界帧缓存、`.qtrk` 项目存储、配置/预设模型。
- 新增 `qtracker.compat.legacy_config` 旧配置迁移器与内置预设。
- 依赖新增 `av`、`pydantic`、`scipy`。

## v3.0

- 建立工程基线：`pyproject.toml`/`uv.lock`、pytest/ruff/CI、日志与异常钩子、配置迁移到系统应用目录、性能基线工具与报告。
- 修复：粒子编号从 1 开始、添加默认编号、播放末尾回绕、加载取消与会话隔离、导出扩展名大小写/临时文件/错误提示、CSV UTF-8 BOM、帧范围校验、无效设置项标识、无视频时动作禁用。
