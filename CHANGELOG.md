# Changelog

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
