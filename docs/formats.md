# QTracker 文件格式与单位

## 1. `.qtrk` 项目文件（schema v1）
`.qtrk` 是 zip 容器，包含：
- `project.json`：manifest（`schema_version=1`）；字段：`app_version`、`created_at`、`updated_at`、`source`（源文件相对/绝对路径、大小、`sha256:` 指纹、视频元数据）、顶层 `frame_range`（0-based 左闭右开）、`analysis_roi`/`export_roi`（`[x,y,w,h]` 像素）、`analysis`（AnalysisParams，保存时同步顶层 ROI/帧范围）、`calibration`、`display`、`tracks`（计数/next_id/编码）、`ui`（`current_frame` 0-based、`selection` track id 列表；非法值加载时忽略并警告）。
- `tracks.npz`：CSR-v1 数组：`offsets(int64)`、`track_ids(int32)`、`frames(int32, 0-based 升序)`、`xs/ys(float32)`、`sources(uint8: 0=auto,1=manual,2=interpolated)`、`next_id(int32)`。轨迹 ID 从 1 开始，`next_id` 单调不复用。
- `thumbnail.png`（可选）：≤320×180 PNG 缩略图。
写入采用临时文件 + `os.replace` 原子替换。加载时源文件缺失/不匹配可只读打开；源文件移动可重新定位（校验大小/指纹/尺寸）。

## 2. `.qpreset` 预设
JSON：`{schema_version:1, name, description, analysis: AnalysisParams, display: DisplaySettings|null}`。内置预设位于 `qtracker/resources/presets/`（`default`、`brightfield-microbeads`、`darkfield-fluorescence`、`fluid-tracer-fast`、`legacy-gradient`）；用户预设位于配置目录 `presets/*.qpreset`，同名保存会覆盖。

## 3. `settings.json`
位于 `QStandardPaths.AppConfigLocation/QTracker/settings.json`；`schema_version=1`；字段包括 `language`、`theme`、`cache_budget_mb`、`auto_analyze_on_open`、`auto_preview`、`auto_tune_on_open`、`parameter_panel_mode`（`simple`/`expert`）、`auto_check_updates`、`autosave_interval_s`、`default_preset`、`log_level`、`recent_projects`/`recent_videos`（最多 10 项）、`last_open_dir`、`export_defaults`、`window_geometry`、`window_state`、`pending_migration_notice`。损坏文件会备份为 `.bak` 并重建默认。首次启动检测到旧 `config.ini` 时迁移为 `legacy-v2.qpreset` 并备份 `config.ini.v2.bak`。

## 4. 数据导出
### CSV
UTF-8-SIG（带 BOM），逗号分隔，表头固定顺序：
`track_id, frame(1-based), time_s, x_px, y_px, x<space_unit>, y<space_unit>, dx<space_unit>, dy<space_unit>, distance_<unit>, dt_s, speed_<speed_unit>, angle_deg`
已校准时空间带单位列名为 `x_um`/`y_um`/`dx_um`/`dy_um`；未校准时 `x_px`/`y_px` 始终是原始像素，规范坐标/位移列不加后缀（`x`/`y`/`dx`/`dy`），避免与 `x_px`/`y_px` 重名。距离/速度列始终带单位后缀（未校准：`distance_px`/`speed_px_s`；已校准：`distance_um`/`speed_um_s`）。NaN/无穷写为空字符串；数字以 `%.6g` 输出；临时文件 `.part-<name>` 后原子替换。

### JSON
```json
{
  "schema_version": 1,
  "exported_at": "UTC ISO8601",
  "units": {"space": "um|px", "speed": "um/s|px/s", "distance": "um|px"},
  "calibration": {"px_per_um": 2.0, "fps_num": 30, "fps_den": 1},
  "tracks": [{"track_id": 1, "observations": [{"frame":1,"time_s":0.0,"x_px":...,"y_px":...,"x":...,"y":...,"dx":...,"dy":...,"distance":...,"dt_s":...,"speed":...,"angle_deg":...}], "summary": {...}}]
}
```
`include_summary=false` 时省略 `summary`；NaN 序列化为 `null`。开启可选 `include_motion_stats` 时在顶层增加 `motion`（含 `space_unit`、MSD/扩散、角度直方图、漂移 `drift.unit=px`、矢量场/密度等）；开启 `include_smoothed_speed` 时增加 `smoothed_speed` 或运动数据中对应字段。上述扩展默认关闭，不影响既有必需字段。

### XLSX
需要 `openpyxl`；工作表 `Observations`（列同 CSV 表头）和 `Tracks`（`track_id,n_obs,first_frame,last_frame,duration_s,path_length_*,net_displacement_*,mean_speed_*,median_speed_*,max_speed_*`），首末帧为 1-based。开启 `include_motion_stats` 时追加 `Motion`、`MSD`、`Angles`、`Drift` 工作表；开启 `include_smoothed_speed` 时 `Observations` 末尾追加 `speed_smoothed<speed_unit>` 列。CSV 的 `include_motion_stats` 扩展字段暂不支持（记录警告并忽略），平滑列可选追加。缺少依赖时抛 `ExportError(code="export_xlsx_unavailable")`。

## 5. 视频导出
支持扩展名 `.mp4`（默认 `libx264`，备选 `h264`）、`.mov`（`libx264`/`prores_ks`）、`.avi`（`mpeg4`/`mjpeg`）、`.webm`（`libvpx-vp9`/`libvpx`）。`yuv420p` 输出宽高向下取偶且至少 2；缩放范围 0.05–4.0；临时文件 `.part-<name>`，成功后原子替换，失败/取消清理并抛可读错误（编码器缺失 code=`export_encoder_missing`）。

### 输入格式与位深
- 视频：PyAV 支持的容器/编码（如 MP4/MOV/AVI/WebM）。
- 图像栈：单页/多页 TIFF 及单通道 OME-TIFF（`.tif`/`.tiff`，可含 `.ome.`）；支持 8/16-bit 灰度、32-bit float 灰度及 8-bit RGB。支持常见压缩 TIFF（依赖 `imagecodecs`，如 LZW/Deflate/JPEG 等）。多通道高位深 TIFF 及 planar 多通道 TIFF 暂返回明确的不支持错误。无时间元数据时默认帧率 1 fps，可在校准中覆盖帧率。
- 12/16-bit 与 float 输入：分割前将图像鲁棒线性归一化到 8-bit 用于阈值/形态学处理；亚像素质心仍使用原始灰度值，检测强度为原始灰度均值。`.qtrk` 元数据记录 `bit_depth` 与 `pixel_format`。
- 视频导出仍输出 8-bit RGB，不新增 16-bit/TIFF 视频导出。

## 6. 单位与角度
- 帧号：核心内部 0-based；界面/导出 CSV/JSON 中 frame 为 1-based 原始视频帧号。
- 未校准：空间 px，速度 px/s，距离 px；已校准：`px_per_um` 换算 µm、µm/s。
- 角度：0° 指向图像 +y，顺时针增加，范围 [0,360)。
- 平均速度（汇总卡片）：各轨迹有效段速度平均值的平均。
