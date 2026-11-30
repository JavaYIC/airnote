# AirNote 项目约定

本约定适用于本目录及子目录。AirNote 源码发布到 `JavaYIC/airnote` 的默认分支 `main`。

## 提交与推送

- 完成本项目已授权的改动后，运行相关验证，提交本次改动并自动推送到 GitHub。保留工作区已有的无关修改。
- 每次推送前在根目录的中文 `CHANGELOG.md` 新增本次版本小节，写明这次更新带来的变化。
- 保持 README 顶部的下载入口和更新日志链接可用。

## 版本与发布

- 每次改动完成并推送时，次版本号加一，补丁号归零，例如 `v0.3.0` → `v0.4.0`。同步更新 `AirNote.spec` 和中文更新日志。
- 运行 `python -m unittest -v`。将打包产物放在固定路径 `dist\AirNote.exe`，并启动验证改动和已有配置兼容性。可先打包到 Git 忽略的 `build` 目录，正常退出运行中的 AirNote 后再替换固定路径下的文件。
- 推送后创建同版本 GitHub Release，上传 `AirNote.exe`，使用更新日志中对应的中文条目作为发布说明。通过 GitHub Releases 保存历史版本，并确认 README 的最新版下载入口可访问本次发布。
