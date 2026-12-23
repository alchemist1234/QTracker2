# QTracker User Guide

## 1. Overview
QTracker detects, tracks, edits, calibrates, measures and exports microscale particles in microscopy videos.
Main workflow: **Open video → Adjust parameters / single-frame preview → Analyze → Edit / Undo → Calibrate → Review results → Export**.

## 2. Quick Start
1. Launch QTracker, then click **Open video**, **Open project**, or **Sample video** on the welcome page to load the bundled sample (640×360, about 3 seconds, several trackable bright spots).
2. Opening a video shows only the first frame and does not analyze automatically (enable "Analyze automatically after opening" in Preferences to change this). Adjust parameters in the **Analyze** tab on the right; the canvas shows a debounced single-frame preview (150 ms, translucent green mask + cyan detection crosses).
3. Click **Start analysis** (or press F5). The task runs in the background; the status bar shows progress and allows cancellation. When finished, the Results panel shows Details / Summary / Chart, and Ctrl+Z can undo the re-analysis.
4. Select particles on the canvas or in the particle list and drag them or nudge them with the arrow keys. The context menu can split, rename, merge tracks or interpolate gaps. Changes to parameters, display, calibration or ROI mark the project as unsaved but do not enter the undo stack.
5. Set the scale (px/µm) in the Calibration tab, or use the measure tool to measure a known length. Without calibration, results are shown in px / px/s with a reminder.
6. Switch the scope of the Results panel (All / Current filter / Selected). The Details table shows per-frame time, coordinates, displacement, speed and angle; the Summary page shows summary cards and per-track values; the Chart page shows speed curves. After floating or dragging out the Results panel, click **Dock back to main window** at the top of the floating window to restore it to the bottom of the main window.
7. Press Ctrl+E to open the export wizard and export annotated video (MP4/MOV/AVI/WebM) or data (CSV/JSON/XLSX). Exports run in the background and can be cancelled; completion is reported by a toast and in the task center.
8. Ctrl+S saves the `.qtrk` project. The application also saves automatically at intervals, and unsaved recovery files can be restored or discarded from the welcome page after an unexpected exit.
9. To return to the welcome page, click **File → Close project** or the **Close project** toolbar button and confirm the prompt. If there are unsaved changes, you will be asked to save first.

### Main Window Tool Windows
- The left **Particle list**, the central video and timeline, and the right **Settings** are full-height tool windows. Drag the splitters between them to adjust widths.
- Click the vertical tool window strip buttons on the left/right edge, or the "−" button in a tool window title bar, to collapse or expand the corresponding sidebar.
- The unified bottom tool window contains the **Results / Tasks / Messages** tabs. Click a tab to expand it; click the active tab again or the collapse button to collapse it. Drag the top edge of the bottom panel to adjust its height. Click "×" to hide the whole bottom panel; reopen it from **View → Results / Task Center / Messages**, `Ctrl+R` or `Ctrl+Shift+T`.
- The **Messages** page keeps the full notification history; its tab shows the unread count when there are unseen messages.
- Sidebar widths, visibility, the active bottom tab and the bottom panel height are remembered automatically.

## 3. Parameters (Analyze Tab)

### Smart Simple Mode (Default)
- Switch between **Smart Simple** and **Expert Full** at the top of the panel. Simple mode exposes only five intuitive groups of settings while deriving area limits, split radius, background/adaptive kernels and tracking parameters automatically.
- **Target appearance**: Auto / bright particles on dark background (dark field, fluorescence) / dark beads on bright background (bright field).
- **Particle diameter range**: minimum to maximum pixel diameter (px). The system compiles `min_area`/`max_area`/`split_radius`/`background_kernel`/`adaptive_block_size` from the equivalent particle radius.
- **Detection sensitivity**: 0–100 slider mapped to threshold / Otsu / adaptive C.
- **Scene enhancements**: uneven illumination / shadow correction, smoothing denoise, automatic splitting of touching/overlapping particles.
- **Particle motion profile**: slow / medium / fast, plus allow brief blinking/occlusion, automatically setting search radius, max missing frames and min confirm frames.
- **Recommend**: quickly profiles the current frame and evenly sampled frames (polarity, illumination unevenness, noise σ, typical particle size, touching ratio), scores four candidate detection parameter sets, and calibrates tracking parameters from nearest-neighbor displacement between adjacent frames. Results are applied in one click with a confidence value; click **Undo** to restore the previous parameters.
- **Pick** (shortcut `P`): click or drag-select 1–3 target particles on the canvas (`Alt+click` marks background/noise negative samples). The system compares each local box with its surrounding ring background, infers polarity, area range, split radius and threshold, and refreshes the preview immediately. This is useful when the frame contains particles of different sizes and you only want to track one type. Press `Esc`, click **Exit picking** in the toolbar, click **Pick** again, or choose **Exit sample picking** from the canvas context menu to cancel picking.
- **Preview diagnostics**: when a preview has 0 detections, reversed polarity, min/max area filtering out everything, too many background fragments or suspected touching clusters, the area below the preview shows a plain-language reason and a **one-click fix** button.

### Expert Full Mode
- **Frame range**: 1-based inclusive range; defaults to the whole video. ROI is the analysis region (full frame or x, y, w, h), selectable with the ROI tool on the canvas.
- **Detection mode**: Threshold (fixed threshold, optional invert for bright/dark), Otsu (automatic threshold), Adaptive (block size / C, for uneven backgrounds) and Gradient (legacy-compatible Sobel derivative).
- **Preprocessing**: histogram equalization / CLAHE, Gaussian / median / bilateral filters, background correction, opening/closing, sub-pixel centroid, touching particle splitting.
- **Area filter**: minimum / maximum area (pixel²) to remove noise and small fragments.
- **Tracking**: search radius (px), max missing frames, min confirm frames, prediction (constant velocity / none), process noise and measurement noise.
- When parameters are invalid, an error is shown at the top of the panel and Start analysis is disabled. Presets can be saved/deleted from the preset drop-down (overwriting or deleting a preset asks for confirmation; after editing parameters or using Recommend, the preset box shows "Custom parameters"). `.qpreset` files remain in the configuration directory `presets/` and can also be passed with `--preset <path>` on the command line. If parameters were manually customized in Expert mode, switching back to Simple mode displays a reminder so your changes are not overwritten silently.
- When scrolling the right parameter panel, the mouse wheel over numeric inputs, combo boxes or sliders only scrolls the panel; hold `Ctrl` while scrolling to adjust that control.

## 4. Display and Calibration
- The Display page controls visibility of particles / labels / trajectories / frame number / scale bar, color lists, sizes, fonts, trajectory width and speed coloring gradient, trajectory trail (last N frames or all history) and frame number position. Changes take effect immediately without re-running analysis.
- The Calibration page sets px/µm (unchecked means uncalibrated) and FPS override (used for speed calculations and playback time; VFR videos are explained in the tooltip). After drawing a measurement line, enter the known length to derive the scale.
- Angle convention: 0° points toward +y in the image (downward) and increases clockwise; speed = displacement between adjacent observations / time difference.

## 5. Editing
- Select / Move: click to select, Ctrl/Shift to multi-select, drag on empty space to box-select. Drag selected particles to move them (hold Shift to lock horizontal/vertical and clamp to image bounds); arrow keys nudge by 1 px (Shift by 10 px).
- Add particle: press A to switch to the Add tool. The "Next ID" field in the toolbar is editable; click the canvas to place a particle. The ID automatically advances to the next unused value. The context menu can also add with a specified ID.
- Delete: Delete removes selected observations in the current frame; Ctrl+Delete removes whole tracks; the context menu can delete observations or tracks.
- Merge: select at least two tracks, then merge from the context menu or toolbar (overlapping frames keep the smaller ID).
- Split / Rename / Interpolate gap: available from the context menu; gap interpolation uses linear interpolation between adjacent observations.
- Undo / Redo: Ctrl+Z / Ctrl+Y (Cmd+Shift+Z on macOS), including re-analysis (`ReplaceTracksCommand`).

## 6. Projects, Recovery and Export
- `.qtrk` stores tracks, parameters, display settings, calibration, analysis/export ROIs, frame range, current frame and selection. If the source video is missing or mismatched, you can relocate it or open read-only (read-only mode allows viewing tracks and exporting data but disables analysis, editing and video export).
- The autosave interval is configured in Preferences (default 120 s). Snapshots are cloned on the main thread and written on a background thread. After an unexpected exit, the welcome page lists recovery files that can be restored or discarded. Choosing "Don't save" when closing deletes the corresponding recovery file.
- Data export:
  - CSV: UTF-8-SIG; per-frame observation columns; unit suffixes change with calibration (`x_um`/`x_px`, `speed_px_s`, etc.); NaN is written as an empty string.
  - JSON: `schema_version=1`, including `units`, `calibration`, `tracks[].observations` and optional `summary`.
  - XLSX: requires the optional `openpyxl` dependency (included in official builds); contains `Observations` and `Tracks` worksheets.
- Video export: supports MP4 (H.264) / MOV / AVI / WebM, frame range, export crop, scaling, per-item overlay switches and high/medium/low quality. Missing encoders produce a readable error in the task center.

## 7. Shortcuts
| Action | Shortcut |
| --- | --- |
| Open video / Open project | Ctrl+O / Ctrl+Shift+O |
| Save / Save as | Ctrl+S / Ctrl+Shift+S |
| Export wizard | Ctrl+E |
| Undo / Redo | Ctrl+Z / Ctrl+Y (Cmd+Shift+Z on macOS) |
| Delete observations / Delete track | Delete / Ctrl+Delete |
| Select all visible particles / Clear selection | Ctrl+A / Ctrl+Shift+A |
| Tools: Select / Pan / Add / ROI / Measure | V / H / A / R / M |
| Pick particle samples for auto-tuning | P |
| Fit to window / 100% | F / Ctrl+1 |
| Zoom in / Zoom out | Ctrl+= / Ctrl+- |
| Start analysis | F5 |
| Play / Pause | Space |
| Previous frame / Next frame / First frame / Last frame | ← / → / Home / End (with selected particles on the canvas, ←/→ nudge particles) |

After zooming with the mouse wheel or panning the canvas, a "Fit to window" button appears in the lower-right corner of the canvas; click it to return to the best centered fit.

Single-key shortcuts do not trigger while typing in text controls such as the filter box or numeric inputs.

## 8. Troubleshooting
- Log location: Windows `%LOCALAPPDATA%\QTracker\QTracker\logs\qtracker.log`; macOS `~/Library/Logs/QTracker/qtracker.log` (Help → Open log directory).
- Cannot open a video: verify that the format/codec is supported by FFmpeg and check the decoding error in the log.
- Missing encoder during export: install a PyAV/FFmpeg build containing the required encoder, or choose another format/encoder.
- Project source video moved/missing: follow the prompt to relocate it (verify fingerprint/size/dimensions) or open read-only and export data only.
- XLSX export unavailable: install the optional dependency `openpyxl` (`uv sync --extra xlsx`) or use CSV/JSON.
- Language switching: takes effect after saving Preferences and restarting; the English UI loads `translations/qtracker_en.qm`.
- Known limitations: `all` trajectory mode is expensive for long videos; VFR video export uses a constant output FPS; prefer the Last N frames trail window for long videos.
