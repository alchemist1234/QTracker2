# QTracker2 `feature-v3` 分支优化建议

| 项 | 内容 |
|---|---|
| 分析对象 | `https://github.com/alchemist1234/QTracker2.git` |
| 分支 | `feature-v3`（81 commits，CHANGELOG 已更新至 v3.6） |
| 文档日期 | 2026-12-27 |
| 分析依据 | 源码、`pyproject.toml`、`CHANGELOG.md`、`docs/dev/architecture.md`、`docs/v3/`、`docs/benchmarks/v3.5.md`、测试与基准脚本 |
| 参考方案 | 「Python 分析内核 + PySide6/Qt 桌面界面 + 热点编译加速 + 可选 AI 模型 + 跨平台打包」 |

---

## 1. 总体结论

`feature-v3` 分支**已经按推荐技术栈落地**，且工程化程度高于一般原型项目：

- 分层清晰：`core`（无 Qt 依赖，由 `tests/unit/core/test_no_qt.py` 强制约束）、`engine`、`render`、`ui`、`compat`；
- 工程能力完整：稳定错误码、`.qtrk` 原子项目格式、撤销/重做、自动保存与崩溃恢复、中英双语、主题、自动更新、无 Qt CLI、GitHub Actions 双平台 CI/Release；
- 算法与性能有实测：稀疏前景连通域快路径、关键帧对齐分块、共享视频索引、有界内存帧缓存、QPainter `DisplayList` 屏幕/导出共用，并配有基准与浸泡测试。

因此本建议**不主张更换技术栈**，而是聚焦在：

1. 修复明确的工程缺陷（版本号漂移、过宽 lint 门禁）；
2. 补齐显微科研场景的核心输入与指标能力（16-bit / 原始图像格式、MSD / 扩散 / 漂移校正）；
3. 在保持默认纯 CPU、确定性、小体积的前提下，为「智能自动分析」和性能留出可插拔的升级路径。

---

## 2. 与推荐方案的对照

| 维度 | 推荐方案 | `feature-v3` 现状 | 评价 |
|---|---|---|---|
| 桌面界面 | PySide6/Qt + 高性能自绘 | PySide6 + 自绘 `QPainter` `DisplayList`，屏幕与导出共用 | 优于预期，导出一致性与绘制性能有保障 |
| 架构分层 | UI / 应用 / 管线 / 加速层 | `core` / `engine` / `render` / `ui` / `compat`，且有架构不变量测试 | 优于预期 |
| 视频与图像 I/O | tifffile、BioIO、OpenCV、PyAV | 仅 PyAV，且统一降为 `rgb24` uint8 | **明显缺口**（见 P0-2） |
| 粒子检测 | OpenCV/scikit-image + 可选深度学习 | 阈值/Otsu/自适应/梯度 + CCL + 距离变换分裂 + 加权亚像素质心 | 传统算法扎实，缺低 SNR / 密集场景的 learned 检测器 |
| 多目标跟踪 | Kalman + 匈牙利 + 外观特征 / 全局关联 | 批量 Kalman + 门控匈牙利 + 连通分量分解 + 并行分块检测 | 基础良好，外观与多帧全局关联未实现 |
| 智能自动 | 自动整参 + 人工修正闭环 | v3.6 已实现语义简明模式、一键推荐、样本拾取、诊断条、一键修复 | 超出预期，但为一次性启发式，尚未形成学习闭环 |
| 统计分析 | 速度、方向、MSD、扩散系数、漂移校正、流场 | 逐帧速度/角度/位移、路程、净位移、速度曲线、标定 | **最大功能缺口**（见 P1-4） |
| 性能加速 | Numba / C++ / CUDA 热点加速 | 纯 NumPy + OpenCV + SciPy，无编译加速与 GPU 路径 | 受既定约束限制；1080p 实测 31.62 fps，未达 60 fps |
| 批处理 | 模板化整批自动分析 | CLI 仅单视频 `analyze` / `export-data` | 缺目录批处理与实验清单 |
| 打包发布 | Windows 为主 + macOS 兼容 | Nuitka + Inno Setup + dmg + 签名公证 + 自动更新 + CI | 非常完整，仅版本号不一致 |

**当前基线指标**（`docs/benchmarks/v3.5.md`，Windows 11 / 8 逻辑核 / 31.7 GB）：

| 指标 | 目标 | 实测 | 状态 |
|---|---|---|---|
| 1080p / 1000 帧 / 100 粒子分析吞吐 | ≥60 fps 且较 v3.0 ≥5× | 31.62 fps（同口径 6.52×） | 绝对吞吐未达标 |
| 分析峰值 RSS | ≤1.5 GB 且不随帧数线性增长 | 672.3 MB（2000 帧 740.6 MB） | 达标 |
| 画布重绘（200 粒子 + 30 帧轨迹） | ≤16 ms | 13.82 ms | 达标 |
| 视频导出（H.264） | ≥30 fps | 302.57 fps | 达标 |
| 百万观测项目打开 | ≤2 s | 0.48 s | 达标 |
| 浸泡测试（3 轮） | 无持续增长 | RSS 121.2 → 120.7 MB | 达标 |

---

## 3. 分级优化清单

### P0：优先修复（风险低、收益确定）

#### P0-1 统一版本号，建立单一来源

- **位置**：`qtracker/__init__.py:3`、`pyproject.toml:3`、`README.md`、`CHANGELOG.md`、`packaging/windows/QTracker.iss`
- **问题**：代码版本仍是 `3.0.0`，而 CHANGELOG / README 已到 v3.5/v3.6，安装包名也是 `QTracker-Setup-3.0.0.exe`。`docs/v3/v3.5.md:43` 明确要求「版本单一来源」，但未落实。
- **影响**：`--version` 输出、检查更新（`qtracker/core/update.py` 用 `__version__` 与 GitHub Release 比较）、`.qtrk` 项目中的 `app_version` 全部错报，用户会被反复提示更新。
- **建议**：
  1. 统一升级到当前实际版本（如 `3.6.x`）；
  2. 在 CI/测试中增加断言：`pyproject.toml [project].version == qtracker.__version__ == git tag`；
  3. 发布脚本从该单一来源生成安装包名、校验和文件名与 Release Notes。

#### P0-2 支持 12/16-bit 位深与显微原始图像格式

- **位置**：
  - `qtracker/core/video/pyav_source.py:175-180`（`bit_depth > 8` 仅记录 warning）
  - `qtracker/core/video/pyav_source.py:423-425`（`to_ndarray(format="rgb24")` 强制转 uint8）
  - `qtracker/core/detection/pipeline.py:50-51`（拒绝非 uint8 输入）
  - `qtracker/core/video/source.py`（`VideoSource` 抽象）
- **问题**：所有输入被降为 8-bit RGB，且不支持 TIFF 栈 / OME-TIFF / CZI / ND2。科研显微镜（sCMOS）最常见的恰恰是 **12/16-bit 灰度 + TIFF 序列**，8-bit 量化会直接损失弱荧光粒子的动态范围与亚像素定位精度。
- **建议**：
  1. 在 `VideoSource` 下新增 `TiffStackSource`（`tifffile`），中长期可扩展 `BioIOSource`（`bioio`）支持 CZI/ND2/OME-TIFF；
  2. 检测链路支持 `uint16` / `float32`：阈值与面积参数按位深归一化；或使用鲁棒百分位线性拉伸映射到 8-bit 用于分割，但**亚像素加权质心仍用原始灰度值**；
  3. 无损图像序列天然支持按帧随机读取，可减少 MP4 关键帧索引与解码开销。
- **验收**：16-bit 合成粒子视频的定位 RMSE 不劣于 8-bit；`.qtrk` 元数据正确记录 `bit_depth`。

#### P0-3 加强静态检查门禁

- **位置**：`pyproject.toml:40`
- **问题**：`ruff.lint.select = ["E9", "F63", "F7", "F82"]`，仅覆盖语法错误与未定义名，无法发现未使用变量、危险布尔逻辑、重复判断等常见缺陷。
- **建议**：
  1. 逐步开启 `E,F,W,B,C4,SIM,UP` 并引入 `ruff format --check`；
  2. 对 `qtracker/core` 启用 `mypy --strict`（或 `pyright`），先以 `core` 为范围，避免一次性全量改造；
  3. 保持现有 `test_no_qt.py` 的架构边界测试，并补一条「版本号一致」测试。

---

### P1：智能化与分析能力

#### P1-4 补齐科研级运动统计指标

- **位置**：`qtracker/core/analysis/metrics.py:62-191`、`qtracker/core/io/export.py`、`qtracker/ui/panels/results_dock.py`
- **问题**：目前只提供逐帧 `speed`、`angle`、`distance`、`dx/dy` 与 `path_length` / `net_displacement` / mean/median/max speed。缺少微纳粒子研究中最常用的统计量与噪声治理。
- **建议新增**：
  - **MSD(Δt) 曲线**（按滞后帧数/时间计算）、**扩散系数 D**（线性拟合 `MSD = 4DΔt`，2D）、**反常扩散指数 α**（`MSD ∝ Δt^α`，区分布朗 / 定向 / 受限运动）；
  - **整体漂移校正**：估计共同位移场（中位帧间位移或互相关）并扣减，避免载物台漂移/整体流污染单粒子速度；
  - **方向分布 / 角度直方图 / 速度矢量场 / 密度热图**；
  - **速度平滑开关**：`metrics.py:125` 用原始相邻帧差分，亚像素抖动会被放大；提供 Savitzky–Golay 或 Kalman 平滑后的速度列，同时保留原始列。
- **兼容性**：新增字段写入导出与结果的扩展部分，不改变现有 `schema_version=1` 必需字段。

#### P1-5 激活已声明的跟踪参数并实现多帧全局关联

- **位置**：`qtracker/core/params.py:121-129`、`qtracker/core/tracking/tracker.py:153-156`、`:29-35`
- **问题**：
  - `TrackingParams.adaptive_gate` 与 `appearance_weight` 已存在但 `Tracker.__init__` 对非默认值直接抛异常；
  - `TrackStats.id_switches` 为占位字段；
  - 匹配为逐帧 Euclid 距离 + Kalman + 匈牙利，密集交叉、长时闪烁遮挡时易发生 ID 切换。
- **建议分两阶段**：
  1. 实现 Mahalanobis 自适应门控（`adaptive_gate`）与轻量外观代价（面积、平均强度差，`appearance_weight`），让已有参数成为真实能力；
  2. 增加第二级 **tracklet 拼接 / 全局最优关联**（多帧 LAP 或贝叶斯跟踪，参考 btrack），处理超过 `max_missing_frames` 的缺口及轨迹合并/拆分，并真实统计 `id_switches`。

#### P1-6 检测后端插件化，建立人工修正数据闭环

- **位置**：`qtracker/core/detection/pipeline.py`、`qtracker/core/detection/autotune.py:1047-1115`、`qtracker/ui/commands.py`
- **问题**：`autotune.py` 基于 3 帧抽样（`engine/analysis_runner.py:672-695`）+ 4 组候选参数的无监督质量分 Q，属于确定性启发式；对低 SNR、强粘连、形态不规则粒子存在精度天花板。项目已有人工校正与撤销/重做，但校正结果未用于任何模型改进。
- **建议**：
  1. 定义 `DetectionBackend` 协议，默认仍是现有 OpenCV 管线，保证默认包体积与确定性不变；
  2. 新增可选 **ONNX Runtime 后端**，部署轻量实例分割/检测模型（U-Net、Cellpose、StarDist 类；优先 BSD/Apache/MIT 许可模型，注意 YOLO 系列的 AGPL 商用限制）；
  3. 将用户校正过的帧导出为训练标注，支持半自动微调与模型回灌，形成「自动检测 → 人工复核 → 数据积累 → 模型迭代」闭环；
  4. Windows 用 DirectML / CPU 兜底，Apple Silicon 用 CoreML/MPS，NVIDIA 用 CUDA，推理接口一致。

#### P1-7 输出置信度与 QC 报告

- **位置**：`qtracker/core/detection/result.py`、`qtracker/core/project/schema.py`、`qtracker/ui/panels/results_dock.py`
- **问题**：v3.6 的诊断条只服务调参阶段；分析完成后缺少逐帧/逐轨迹置信度与异常汇总。
- **建议**：在 `DetectionFrame` 与项目中附带检测/匹配置信度，在结果面板高亮低置信轨迹供人工复核，并在导出中增加 QC 摘要（检出数、被面积过滤数、ID 切换数、轨迹缺口率、autotune 质量分）。

---

### P2：性能与自动化

#### P2-8 冲击 1080p ≥60 fps 目标

- **位置**：`qtracker/engine/analysis_runner.py:40-48`、`:562-622`；`qtracker/core/detection/blobs.py:516`、`:311-431`；`qtracker/core/analysis/metrics.py:94`
- **现状**：实测 31.62 fps，相对 v3.0 已提升 6.52×，但低于 60 fps 规划目标。
- **建议按投入产出排序**：
  1. **动态进程预算**：`_AUTO_TREE_RSS_BUDGET_MB = 672.3` 硬编码使 `auto` 在 8 核机器上几乎总退回线程模式，Windows `spawn` 多核能力未被利用。改为依据 `psutil.virtual_memory().available` 与用户可选「性能/内存」档位动态决定 workers；
  2. **热点编译加速**：用 Numba 或小型 C++/pybind11 模块替换 `_detect_components` 的逐连通域 Python 循环、`_split_component` 的标记循环、`metrics.py` 的逐轨迹时间戳循环。相比引入 GPU SDK，这是风险最低、收益最直接的方案；
  3. **流式跟踪**：`run_analysis` 当前先收集所有帧的 `DetectionFrame` 列表再交给 `Tracker.run`，改为分块边检测边跟踪，降低长视频峰值内存；
  4. OpenCV `UMat`/OpenCL 已在 `docs/v3/performance-100x-plan-supplement.md` 评估为当前环境更慢，仅保留按机器门控的可选项。

#### P2-9 增加目录批处理与实验清单

- **位置**：`qtracker/cli.py:324-343`
- **问题**：仅支持单视频 `analyze` / `export-data`，批量文件夹 GUI 在 `docs/v3/v3.5.md:30` 中被明确排除。
- **建议**：新增 `batch` 子命令：读取 manifest（视频列表 + 预设/完整参数文件 + 标定 + 输出目录），多视频并行、断点续跑、失败隔离，产出汇总 CSV/JSON 与每个视频的 `.qtrk`。因为 `core` 与 `cli` 完全不导入 Qt，该功能几乎无 UI 风险。

#### P2-10 精度指标纳入发布基准

- **位置**：`docs/benchmarks/v3.5.md`、`tests/unit/core/test_p3_autotune_recognition.py`、`tools/bench/bench_p0.py`
- **问题**：仓库已有较好的检测真值门禁（recall、precision@2px、质心 RMSE），但发布的基准报告只报告吞吐/内存/UI 延迟，且缺少跟踪身份指标与真实数据评测。
- **建议**：
  1. 将分层真值集（亮/暗极性、不均匀光照、高斯/脉冲噪声、2–30 px 粒径、密集粘连、边界截断、闪烁粒子）的 recall / precision / RMSE 纳入每次发布报告；
  2. 增加跟踪 **IDF1 / MOTA / ID 切换率** 指标；
  3. 建立小规模真实显微视频人工标注集，用于回归对比，避免只依赖合成数据。

---

### P3：工程可维护性

| 编号 | 位置 | 问题 | 建议 |
|---|---|---|---|
| P3-11 | `ui/main_window.py`（105 KB）、`ui/controllers/document_controller.py`（86 KB）、`core/detection/autotune.py`（70 KB）、`ui/panels/parameter_panel.py`（60 KB） | 单文件职责过重，后续迭代冲突与回归风险高 | 按职责拆分子模块/子包，保留现有公开接口与测试 |
| P3-12 | `core/params.py:128-129`、`core/tracking/tracker.py:153-156` | 存在无法启用的「死参数」，易误导用户与预设作者 | 要么实现（见 P1-5），要么从预设 schema 中显式标为保留/弃用并隐藏 |
| P3-13 | `packaging/licenses/`、`scripts/build.py`、`scripts/verify_bundle.py` | Qt LGPLv3 + Nuitka standalone 商业分发需确认 Qt 为动态链接、用户可替换 | 在 `verify_bundle.py` 增加链接方式校验，随发布清单留档 |

---

## 4. 建议实施路线

| 阶段 | 内容 | 预期收益 | 风险 |
|---|---|---|---|
| 第 1 步（1–2 天） | P0-1 版本号统一、P0-3 lint/版本断言 | 消除更新误报与静默缺陷 | 极低 |
| 第 2 步（2–4 周） | P0-2 16-bit / TIFF 输入 + P1-4 MSD/扩散/漂移校正 | 打开科研级显微数据与核心分析指标，产品价值提升最大 | 中，需保持 8-bit 路径等价 |
| 第 3 步（2–3 周） | P2-8 动态进程预算 + Numba 热点加速；P2-9 CLI 批处理 | 逼近 60 fps，支持实验批量自动化 | 中，需以基准与真值集把关 |
| 第 4 步（3–6 周） | P1-5 外观与全局关联、P1-7 置信度/QC | 密集与遮挡场景轨迹更稳，结果可复核 | 中高 |
| 第 5 步（按需） | P1-6 可选 ONNX 检测后端 + 人工修正闭环 | 低 SNR / 粘连场景精度上限提升 | 高，模型训练与跨平台推理部署成本 |

---

## 5. 约束与注意事项

1. **保持 v3 的设计约束**：`docs/v3/performance-100x-plan.md:255` 与 `docs/v3/v3.5.md:30` 明确不引入新 GPU/专用 SDK、不做深度学习检测器。所有 AI 与编译加速建议都应做成**可选/可插拔开关**，不破坏默认纯 CPU、确定性、小体积分发路径。
2. **兼容性优先**：`.qtrk`（`project.json` + `tracks.npz` CSR）、`.qpreset`、`settings.json` 与 0-based/1-based 帧号、单位和角度约定都已有明确不变量（`docs/dev/architecture.md`），新增能力应向后兼容，并继续用现有黄金快照测试把关。
3. **性能与精度同时度量**：任何算法或加速改动，都必须先在带真值基准上证明 recall / precision / RMSE / IDF1 不劣化，再进入默认路径。
