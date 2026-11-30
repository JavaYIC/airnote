# AirNote 项目约定

本约定适用于本目录及子目录。AirNote 源码发布到 `JavaYIC/airnote` 的默认分支 `main`。

## 提交与推送

- 完成本项目已授权的改动后，运行相关验证，提交本次改动并自动推送到 GitHub。保留工作区已有的无关修改。
- 每次推送前在根目录的中文 `CHANGELOG.md` 新增本次版本小节，写明这次更新带来的变化。
- 保持 README 顶部的下载入口和更新日志链接可用。

## 版本与发布

- 每次改动完成并推送时，次版本号加一，补丁号归零，例如 `v0.2.0` → `v0.3.0`。同步更新 `AirNote.spec` 的版本和 README 的打包路径。
- 运行 `python -m unittest -v`。打包到独立的 `dist\vX.Y.Z\` 与 `build\vX.Y.Z\`，启动本次 `AirNote.exe` 验证改动和已有配置兼容性。
- 推送后创建同版本 GitHub Release，上传 `AirNote.exe`，使用更新日志中对应的中文条目作为发布说明。确认 README 的最新版下载入口可访问本次发布。
