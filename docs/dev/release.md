# QTracker 发布与构建手册

## 版本与发布流程
1. 确认 `qtracker/__init__.py` 与 `pyproject.toml` 版本一致（当前 `3.5.0`），更新 `CHANGELOG.md`。
2. 本地验证：`uv sync --extra xlsx`、`uv run ruff check .`、`uv run python scripts/update_translations.py --compile-only`、`QT_QPA_PLATFORM=offscreen uv run pytest -q`、`uv run python app.py --smoke-test`、`uv run python tools/bench/bench_v35.py`。
3. 打 tag `v3.5.0` 触发 `.github/workflows/release.yml`（或本地执行对应平台脚本）。
4. 校验产物：`scripts/verify_bundle.py <bundle> --exe <exe>`、`scripts/verify_windows.ps1`、`packaging/macos/verify_macos.sh`；生成 `SHA256SUMS.txt`。
5. 在干净 Windows/macOS 机器按验收清单人工走查后发布 Release；回滚时撤回 Release 并递增版本号。

## 依赖与构建
- 构建依赖：`requirements-build.txt`（Nuitka >=2.4、zstandard、openpyxl）。主方案为 Nuitka standalone（`qtracker` 包 + `app.py` 薄入口）；PyInstaller 作为备选（`pysidedeploy.spec` 输入已指向 `app.py`）。
- `scripts/build.py` 会生成 `qtracker/_build_info.py`（git sha/时间/渠道）、运行测试（可用 `--skip-tests`）、编译翻译、收集 `qtracker/resources`、`translations`、`LICENSE`、`THIRD_PARTY_NOTICES.md`，并精简 Qt 模块；同时收集 `packaging/licenses/` 下的第三方许可文本（发布前需按实际依赖版本刷新完整文本）。
- 产物：Windows `dist/windows/QTracker-<version>/` + `QTracker-Setup-<version>.exe`；macOS `dist/macos/QTracker.app` + `QTracker-<version>-<arch>.dmg`。
- 无 Nuitka/Inno Setup 环境可运行 `uv run python scripts/build.py --dry-run` 检查完整构建命令。

## Windows 安装包（Inno Setup 6）
- 脚本：`packaging/windows/QTracker.iss`。固定 AppId，默认 per-user（`PrivilegesRequired=lowest`，`PrivilegesRequiredOverridesAllowed=dialog`），支持 `{autopf}` 全用户覆盖安装。
- 文件关联：写入 `HKCU\Software\Classes\.qtrk` 与 `QTracker.Project\shell\open\command`；视频注册为 “打开方式” 候选，不劫持默认播放器。
- 卸载保留用户配置/自动保存目录；升级同 AppId 覆盖安装保留配置。
- 签名（可选）：设置 Inno `SignTool` 与 Windows 证书（PFX 可通过 CI secrets 导入）；未签名时 SmartScreen 会提示，文档说明。

## macOS .app / 签名 / 公证
- `packaging/macos/Info.plist.template`（Bundle ID `org.qtracker.qtracker`、最低系统 13.0、文档类型 `.qtrk` 与视频）、`entitlements.plist`（最小权限；如三方库加载需要 `disable-library-validation`，记录原因）。
- 签名流程：对 bundle 内所有 Mach-O 逐签名 → 签 `.app` → 制作 dmg（Applications 符号链接）→ `xcrun notarytool submit --wait` → `xcrun stapler staple` → `spctl/codesign` 验证。脚本：`packaging/macos/sign_notarize.sh`。
- 无证书回退：`scripts/build_macos.sh` 检测凭据缺失时跳过签名并输出警告，产物标注未签名（仅内部测试，首次打开需在系统设置允许）。
- Intel 支持：优先 arm64；x86_64 视 PySide6/PyAV/OpenCV wheel 可得性使用 `macos-13` 单独构建，否则作为已知限制记录。

## CI Secrets（可选）
Windows：`WINDOWS_CERT_PFX_BASE64`、`WINDOWS_CERT_PASSWORD`（配置签名步骤时使用）。
macOS：`MACOS_CERTIFICATE_P12_BASE64`、`MACOS_CERTIFICATE_PASSWORD`、`MACOS_KEYCHAIN_PASSWORD`、`MACOS_SIGN_IDENTITY`、`MACOS_NOTARY_APPLE_ID`、`MACOS_NOTARY_TEAM_ID`、`MACOS_NOTARY_PASSWORD`（或 `MACOS_NOTARY_PROFILE` 钥匙串配置）。
缺少签名 secrets 时 `release.yml` 跳过签名/公证并生成未签名产物，日志中明确记录。

## 发布产物与校验和
工作流在 `release` job 汇总双平台安装包/dmg，生成 `SHA256SUMS.txt` 并创建 GitHub Release（正文取自 `CHANGELOG.md` 的 v3.5 段）。本地无 GitHub 时按相同步骤手工上传并与产物一起分发校验和。
