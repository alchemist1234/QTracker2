# QTracker v3 架构与开发说明

## 分层
- `qtracker/core`：无 Qt 依赖的领域核心（models、params、detection、tracking、analysis、render 数据、video source/cache/writer、project、config、io/export、util、errors 带 code/context）。测试 `tests/unit/core/test_no_qt.py` 强制。
- `qtracker/engine`：`TaskManager`（线程池、进度/取消、主线程回调、`exclusive_key`/`replace_existing`、最近 20 条历史）、`FrameProvider`（单解码线程 + 字节预算 LRU 缓存 + 预取 + 立即最新请求、`clear()`/`set_cache_budget()`）、`analysis_runner`（分块并行检测 + 顺序跟踪、单帧预览）、`export_runner`（PyAV 独立解码/离屏渲染/编码、原子落盘）。
- `qtracker/render`：只依赖 QtGui 的 QPainter 后端（`paint_display_list`、`render_offscreen`、字体回退）；屏幕与导出共用同一 `DisplayList`。
- `qtracker/ui`：`MainWindow` 壳、`CanvasWidget` 自绘画布、`PlaybackController`、`DocumentController`（文档/撤销/任务协调/自动保存/恢复）、`PreviewController`、`MetricsController`、`ExportController`、面板/对话框/模型/主题/i18n。
- `qtracker/compat`：旧配置迁移（无 Qt 依赖的旧 key 常量与迁移逻辑；Qt 侧仅 QSettings/QColor/QFont 读取旧 INI）与只读转换；旧 `src/` 已退役。

## 线程与数据流
- 主线程：所有 UI 与 `DocumentController` 状态修改、撤销栈（`QUndoStack`）、DrawList 构建、导出快照克隆。
- 后台线程：TaskManager 执行分析/预览/指标/导出/自动保存；FrameProvider 专用解码线程。任务通过 Qt queued signal 回主线程回调；所有回调校验 document/token/seq，过期结果丢弃。
- 图像：`FrameProvider` → `QImage`（拷贝）→ `CanvasWidget` 缓存一个 `QPixmap`（换帧时创建）；DisplayList 仅依赖当前帧与回溯窗口；导出用 `render_offscreen` 在同一线程渲染 QImage，不触碰 widget。
- 项目保存：`Document.snapshot_for_save()` 在主线程快速复制（`TrackSet.copy()` 直接复制数组与帧索引）→ 后台线程 zip/npz 原子写入；自动保存按项目路径 hash（未保存为会话 ID）命名并在欢迎页扫描恢复。

## 关键不变量
- 帧号内部 0-based，显示/导出 1-based 原始帧号。
- 粒子 ID 从 1 开始；`TrackSet.next_id` 单调不复用（编辑命令撤销/重做保持）。
- 帧范围左闭右开；ROI 整数像素 `[x,x+w)×[y,y+h)` 且在画面内。
- 角度 0° 指向 +y，顺时针；未校准用 px 单位。
- `ProjectData` 顶层 `frame_range`/`analysis_roi`/`export_roi` 权威；`AnalysisParams` 同名字段保存时同步。
- 禁 `except: pass`，异常带稳定 `code`（`qtracker/core/errors.py`），UI 通过 `qtracker/ui/errors.py`+`translations/` 本地化。

## 测试与工具
- `uv run pytest -q`（`QT_QPA_PLATFORM=offscreen`）；`uv run ruff check . / uv run ruff format --check . / uv run mypy`；`uv run python app.py --smoke-test`。
- 基准：`tools/bench/bench_baseline.py`(v3.0), `bench_v32.py`, `bench_v33.py`, `bench_v34.py`, `bench_v35.py`；报告 `docs/benchmarks/`。
- 打包：`scripts/build.py --dry-run`、`scripts/build_windows.ps1`、`scripts/build_macos.sh`、`scripts/verify_bundle.py`；翻译：`scripts/update_translations.py`；示例视频：`scripts/make_sample.py`。
- CLI：`python -m qtracker.cli analyze|export-data`（不导入 Qt）。
