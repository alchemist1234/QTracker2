# Bundled license texts

This directory collects the upstream license texts for the principal third-party
components redistributed with QTracker. The binding summary and component/usage
table are in `THIRD_PARTY_NOTICES.md`. When preparing a release, refresh these
texts from the exact dependency versions recorded in `uv.lock` / the build
environment (for example from each package's `*.dist-info/licenses/` folder or
the upstream project repositories) and include the `packaging/licenses/`
directory in the installer and archive alongside `LICENSE` and
`THIRD_PARTY_NOTICES.md`.

Licenses covered:
- `MIT.txt` — QTracker, Pydantic, openpyxl
- `BSD-3-Clause.txt` — NumPy, SciPy, PyAV
- `Apache-2.0.txt` — OpenCV and Nuitka build tooling notices as applicable
- `LGPL-3.0.txt` — PySide6 / Qt (dynamic linking; see notices)
- `FFmpeg-NOTICE.md` — FFmpeg configuration/source availability template
- `Inno-Setup-License.txt` — Inno Setup (build-time tool, not redistributed)
