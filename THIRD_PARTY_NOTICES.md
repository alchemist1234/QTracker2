# Third-Party Notices / 第三方许可与声明

QTracker is distributed under the MIT License (see `LICENSE`). It uses the
following third-party components; please consult each project's license text
and source distribution for full terms.

| Component | Version / note | License | Usage |
| --- | --- | --- | --- |
| PySide6 / Qt 6 | 6.12.x | LGPLv3 / GPLv3 (commercial available) | Cross-platform GUI (dynamically linked Qt libraries). Users may replace Qt libraries as permitted by LGPLv3. |
| OpenCV (opencv-python-headless) | 4.14.x | Apache License 2.0 | Image filtering and video fixture tooling (no GUI plugin used). |
| NumPy | 2.x | BSD-3-Clause | Numerical arrays and metrics computation. |
| SciPy | 1.18.x | BSD-3-Clause | Distance transform / component splitting helpers. |
| PyAV | 13.1.x | BSD-3-Clause | Python bindings to FFmpeg for video decode/encode. |
| tifffile | 2026.x | BSD-3-Clause | TIFF / OME-TIFF image stack decoding. |
| imagecodecs | 2026.x | BSD-3-Clause | Compressed TIFF (LZW/Deflate/JPEG etc.) codec support. |
| FFmpeg libraries bundled by PyAV | 6.x/7.x per PyAV wheel | LGPL 2.1+ / GPL 2+ depending on build configuration | Video decoding and H.264/VP9/MJPEG/MPEG-4 encoding. See PyAV wheel documentation for the exact configuration and source availability; QTracker does not statically link FFmpeg. |
| Pydantic | 2.x | MIT | Validation for parameters, settings, presets and project schema. |
| openpyxl (optional) | 3.1.x | MIT | Optional XLSX data export. Included in official builds; optional for source runs. |
| Inno Setup | 6.x | Inno Setup License | Build-time tool used to create the Windows installer (not included in the runtime bundle). |
| pytest / pytest-qt / ruff | dev tooling | MIT / MIT / MIT | Development and CI only, not distributed. |

## LGPL / FFmpeg compliance notes

- Qt/PySide6 and FFmpeg dynamic libraries are shipped as separate shared
  libraries and loaded dynamically so they can be replaced by the user.
- FFmpeg licensing depends on the build configuration of the PyAV wheel
  installed at build time. Release engineers should record the FFmpeg
  configuration (`av.library_versions`) in the release notes and provide a
  source offer/link if the chosen configuration requires it. If a particular
  encoder (for example libx264) is not available under the chosen FFmpeg
  build, QTracker detects encoders at runtime and reports a readable error;
  video decoding remains available.
- The macOS signing entitlements are minimal; if library validation must be
  disabled for signed third-party libraries, the reason must be documented in
  `docs/dev/release.md`.

## Trademarks

All product names, logos and trademarks are the property of their respective
owners.
