# QTracker 100× 性能与识别能力方案补充（对 `performance-100x-plan.md` 的补遗）

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-24 |
| 状态 | 分析补充稿；仅追加文档，未修改项目代码或主方案文档 |
| 对象 | `docs/v3/performance-100x-plan.md` |
| 范围 | 主文档未覆盖的实测机会、等价性风险、识别能力下界与目标口径修正 |
| 依据 | 当前仓库源码；`docs/benchmarks/v3.2.md`、`v3.5.md`；本机只读 profiling 与临时原型 |

---

## 1. 目的与口径

主文档对「端到端 100× 不可达」的判断、缺陷清单与 P0–P3 工程骨架均成立；本补充只记录**主文档未考虑到、另一轮独立复核补充的证据与修正**，供合并实施时直接采用。

复核环境：Windows 11 / Intel i7-1165G7（4 物理核、8 逻辑核）/ Python 3.12.14 / OpenCV 4.14.0（IPP+AVX2，OpenCL 可用）/ NumPy 2.5.5 / PyAV 13.1.0 / SciPy 1.18.1。样本为 `tools/bench/bench_v32.generate_video` 生成的 1920×1080×1000 帧、100 个半径 3 px 亮斑 H.264（与 `docs/benchmarks/v3.2.json` 同口径）。

> 实测期间机器存在 **76–99% 的外部 CPU 占用**，绝对值在轮次间可波动 2–3×。文中以同进程交错 A/B、min-of-N 以及与主文档交叉验证的相对倍数为准；凡受负载影响的数字均注明口径。

---

## 2. 主文档未覆盖的 8 项要点

### 2.1 已安装 OpenCV 自带 OpenCL `UMat` 路径（零新依赖，主文档整类排除过早）

主文档「暂不做」将 GPU/OpenCL 整体排除，但当前 `opencv-python-headless` wheel 已启用 OpenCL：

- `cv2.ocl.setUseOpenCL(True)` 后 `cv2.ocl.useOpenCL() == True`。
- `cv2.connectedComponentsWithStats(cv2.UMat(binary), 8)` 返回 `UMat` 形式的 stats/centroids；`.get()` 同步后与 numpy 版**面积总和与质心逐位一致**。

| 方式（1080p，100 个 r=3 亮斑，交错 30 次） | 中位耗时 |
| --- | --- |
| `connectedComponentsWithStats` + `np.bincount` 现有组合 | 23.35 ms（仅 CC 阶段） |
| `cv2.UMat` CC（含 `.get()` 同步） | **8.99 ms（2.6×）** |

**建议**：作为 P1 稀疏 CCL 之外的低风险备选/组合路径评估，不引入任何新依赖。注意多进程共享同一 iGPU 时可能竞争，需在最终选定的 worker 配置下实测，再决定是否启用；参数等价性用主文档 7.2 的检测差分把关。

### 2.2 稀疏 CCL 必须是 8-邻接，否则与主文档原型存在正确性缺口

主文档第 3.2 节与 P1 写明稀疏原型使用「4 方向邻接边」，而现实现 `qtracker/core/detection/blobs.py:258` 为 `cv2.connectedComponentsWithStats(binary, connectivity=8)`。对角相切的两颗粒子在 4-邻接下会被判为 2 个分量、在 8-邻接下为 1 个分量，直接改变粒子数与面积/质心。

独立复核原型使用 **8 邻接**（偏移 `(1,0),(0,1),(1,1),(-1,1)`，去重后建稀疏图），在 100 斑 1080p 帧上与现有 `detect_components` 的输出对比：`x / y / areas / intensities` **最大绝对误差均为 0.0**（每项 100 个分量）。

- 8 邻接的边构建实测约 0.79 ms（含 `unique` 0.16、`scipy.csgraph.connected_components` 0.94、`bincount` 统计/质心 0.18 ms），相比 4 邻接仅小幅增加。
- **建议**：P1 的稀疏快速路径按 `connectivity=8` 实现；若未来需要 4-连通语义则按参数切换边集。差分测试必须包含对角相切/斜向粘连掩膜（主文档 7.2 已列「4/8 连通」，但与 P1 的「4 方向邻接边」描述冲突，需统一）。

### 2.3 识别能力的量化基线与信息论下界（主文档缺少下界与分层真值数据）

「100× 识别能力」不能作为倍数目标，除带宽/Amdahl 外还需说明**定位精度下界**：固定 SNR 下高斯斑中心估计的 Cramér–Rao 下界约为 `σ_psf / (SNR · √N_pixels)`，要在同等光照下把 RMSE 降 100× 需约 10⁴× 光子数。因此识别目标应表述为「失败场景召回率从 0 提升到 ≥0.9」与「RMSE 逼近 CRLB」，与 P0 识别基准配套。

已在 512×512、40 个已知亚像素中心的高斯真值图上实测的 6 类场景（可直接作为 P0 首批回归用例）：

| 场景 | 当前表现 |
| --- | --- |
| σ=2.5, amp=120, noise=2/6/12/20 | 召回/精确 1.00，RMSE 0.019 / 0.058 / 0.128 / 0.214 px，autotune 0.83–1.11 s |
| 光照梯度 120 + noise=3 | 召回 1.00，RMSE 0.044 px |
| σ=1.2, amp=80, noise=12 | **召回 0.20**，精确 1.00，RMSE 0.287 px |
| σ=2.0, amp=40, noise=15 | **autotune 崩溃**（`autotune.py:1236`），0 检出 |
| σ=2.0, amp=30, noise=20 | 召回 0.93，**精确 0.52**，RMSE 0.981 px |
| 粘连对 d=5 px, σ=3 | **召回 0.00**（30 个真值合成 15 个，split 未启用） |

复核还独立确认了主文档的 1080p 清晰小粒子缺陷：`analyze_image_profile` 返回 `estimated_radius_px=9.16`（真值 3 px，高估约 3 倍），`min_area≈100` 大于实际面积 ~29，全部候选 0 检出，1415 ms 后抛 `ValueError`。根因在 `autotune.py:162-176` 的 DoG 评分 `percentile(dog, 99.5) * sqrt(s)` 偏向大尺度，且 `autotune.py:252` 在空前景分支直接返回 `dog_radius`。

**建议**：P3 修复顺序固定为「先修 `autotune.py:1236` 空数组崩溃（稳定性）→ 再修 DoG 尺度偏置（否则修完崩溃仍是 0 检出）」；低 SNR/小斑点的可执行算法候选为 LoG/匹配滤波预检 + 3×3/5×5 高斯亚像素拟合，粘连场景为距离变换峰 + 形状先验/marker 分水岭，各项以上表真值集证明 recall/precision/RMSE 不劣化后再默认启用。

### 2.4 零风险即取收益：`np.any(binary)` → `cv2.countNonZero`

`qtracker/core/detection/blobs.py:255` 每帧对 2M 像素做 `np.any(binary)`，实测约 **4.4 ms/帧**（占单帧检测约 8%）；`cv2.countNonZero(binary) > 0` 实测 **0.35 ms**（约 12×）。主文档列出了全图重复扫描与诊断中的 `mask>0`，但未点名检测入口这一处；改动一行、语义完全等价，建议放入 P1 首批。

### 2.5 硬件解码不可达的实测证据

主文档将硬件解码归入「放宽前提」，本复核补充可直接引用的证据：

- PyAV 13.1.0 虽在 `av.codecs_available` 列出 `h264_mf`，`av.CodecContext.create("h264_mf", "r")` 抛 `UnknownCodecError`；`h264` 解码器 `hw_configs` 为空（0 项 HW config）。
- OpenCV `cv2.VideoCapture(..., cv2.CAP_MSMF)` 报 `not opened`，`GSTREAMER` 同样不可用，默认 backend 为 `FFMPEG`。
- 结论：在不替换依赖/构建配置的前提下，1080p H.264 只能走 CPU 软件解码，主文档的 Amdahl 判断有实证支撑。

### 2.6 可选的 Y 平面直解路径（默认关闭，需显式验收）

`PyAVSource._convert_frame`（`pyav_source.py:377-389`）固定输出 `rgb24`，再由 `to_gray` 做 `COLOR_RGB2GRAY`。实测同一 H.264 帧：

| 输出格式 | `to_ndarray` 耗时（波动区间） |
| --- | --- |
| `rgb24` / `bgr24` | 7.39–19.48 ms |
| `gray` | 12.86–22.22 ms（PyAV 转灰度反而更慢） |
| `yuv420p`（取 Y 平面，无色彩转换） | 2.37–8.72 ms |

原始 Y 平面与 `cv2.cvtColor(rgb, RGB2GRAY)` 的差异：最大 17、均值 14（limited range 16–219 vs full range 0–255），需 `(Y-16)*255/219` 一类范围映射才能接近；且彩色粒子场景的亮度语义可能与 RGB2GRAY 略有差异。

**建议**：与主文档「不改变输出数值语义」的口径保持一致，此项**默认关闭**；若后续需要进一步压缩解码+灰度成本，可作为显式门控快速路径单独验收（灰度源、已校准范围映射、差分容差明确），不计入 P0/P1 的等价优化承诺。

### 2.7 4K 下「局部 100×」的真实边界

| 分辨率 | 稠密 `detect_components` | 稀疏前景（100 斑，近似与分辨率无关） |
| --- | --- | --- |
| 1920×1080 | 28.99 ms | ~3–6 ms |
| 3840×2160 | **106.48 ms**（3.7×） | ~3–6 ms |

稀疏 CCL 在 4K 稀疏场景下可带来约 **20–35× 的检测阶段加速**，仍不是端到端 100×（解码随像素数线性增长）。若需要对外定义「某个 100×」，只能限定在这一类局部口径，并同时披露端到端实际倍数。

### 2.8 性能目标的前提与内存口径需收紧

- 本机为 **4 物理核 / 8 逻辑核**，且存在高外部 CPU 负载；复核中 4 进程并行解码实测 74.5 fps vs 单进程 64.0 fps，**未观察到线性扩展**。主文档「8 逻辑核批量 150–300 fps」应标注为「干净 CPU / 多核解码扩展理想值（中乐观）」，而非基准承诺。
- 持久进程池每个 worker 都会独立加载 Python + OpenCV + PyAV + NumPy/SciPy；主文档给出「峰值 RSS 不高于 672.3 MB 基线」，但未核算 worker 基础内存叠加。建议 P2 增加「每 worker 基础 RSS × worker 数 + 在途 chunk 预算」的量化上限与 1000/2000 帧实测验收，避免仅靠静态声明。

---

## 3. 对主文档的具体修订建议

| 主文档位置 | 修订 |
| --- | --- |
| 第 3.2 节、P1「4 方向邻接边」 | 改为 **8-邻接**（或按 `connectivity` 切换），否则对角粘连与 CCWA 不等价；补 `blobs.py:255` 的 `np.any→cv2.countNonZero`；把 `UMat` OpenCL CC 纳入低风险备选评估 |
| 第 5 节、P2「150–300 fps」 | 标注「4 物理核 / 干净 CPU」前提与中乐观置信度；补每 worker 基础 RSS 预算与实测门禁 |
| P0 识别基准、P3 | 纳入 2.3 的 6 类真值场景与 CRLB 下界；修复顺序明确为「先 `autotune.py:1236` 崩溃、后 DoG 尺度偏置」；算法候选补 LoG/匹配滤波 + 高斯亚像素拟合、marker 分水岭 |
| 「暂不做」GPU/OpenCL | 区分「不引入新 GPU SDK/依赖」与「评估已装 OpenCV 的 `UMat` 路径」，避免过早排除零成本机会 |

---

## 4. 合并后的推荐路线

1. **P0 基线冻结 + 立即修复**：golden 快照与 6 类真值集；`autotune.py:1236` 崩溃、`execution="auto"` 路由、`np.any→countNonZero`、`freeze_support`。
2. **P1 等价热路径**：8-邻接稀疏 CCL（含 4K 稠密回退）/ `UMat` 备选、向量化 bincount 统计、去 list↔ndarray 往返；预览复用灰度与 counts、诊断异常记日志；跟踪向量化 + 门控连通分量分解 Hungarian + CSR 直构。
3. **P2 调度与内存**：共享索引一次构建、GOP 对齐分块、`cv2.setNumThreads(1)`、持久进程池与 worker RSS 预算、Windows/Nuitka 打包冒烟。
4. **P3 识别能力**：DoG 尺度估计重写（面积/距离变换峰为主）、画像降采样与缓存、低 SNR 与粘连算法改进，逐项按真值集门禁启用。

---

## 5. 补充验证方法

- **8-邻接等价性**：随机二值掩膜（含对角相切、孔洞、边界截断）+ `DetectionPipeline.detect` 逐字段差分，要求 `x/y/areas/intensities` 与排序一致（容差 ≤1e-5）。
- **`UMat` 等价性**：同一批掩膜上 UMat CC 的 `.get()` stats/centroids 与 numpy 版逐位比对。
- **识别真值**：2.3 表格 6 类场景固定种子生成，报告 recall/precision@2px、质心 RMSE，并与 CRLB 对照；autotune 崩溃率目标 0。
- **内存与扩展**：1000/2000 帧下分别记录单进程、线程、持久进程池的峰值 RSS 与吞吐，明确干净 CPU 与共享负载两种口径。
