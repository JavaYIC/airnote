# AirNote 桌面便签

Windows 桌面文字组件。桌面显示只有字形，周围的透明区域可直接点到下方窗口。可以固定显示一段文字，也可以按前台应用显示不同的提示。

**[下载 AirNote.exe](https://github.com/JavaYIC/airnote/releases/latest/download/AirNote.exe)** · **[更新日志](CHANGELOG.md)** · Windows 10/11（64 位），下载后双击运行。

![桌面文字叠加示例](screenshots/pure-text/floating-over-window.png)

上图由两个实际窗口截图按运行时位置合成。

[深色文字原图](screenshots/pure-text/light.png) · [浅色文字原图](screenshots/pure-text/dark.png) · [编辑框](screenshots/pure-text/edit.png) · [右键菜单](screenshots/pure-text/menu.png)

## 使用

1. 双击 `AirNote.exe`。首次打开会显示一行置顶文字。
2. 点击 Windows 系统托盘里的 AirNote 图标、双击文字或按 `Ctrl + Alt + E` 打开编辑框。点击「保存」或按 `Ctrl + Enter` 提交，点击「取消」或按 `Esc` 放弃本次改动。
3. 拖动字形可移动文字。右键文字可调整置顶、切换显示模式或文字颜色、打开设置，以及隐藏或退出。
4. 右键点击托盘图标可编辑、显示或隐藏浮窗、打开设置和退出。也可以按 `Ctrl + Alt + H` 显示或隐藏文字。隐藏或清空文字后，托盘图标仍可用。

AirNote 图标在 Windows 通知区域，也可能收在向上箭头（`^`）里的隐藏图标列表中。

「固定便签」保留换行、空格和 `|` 等文字。「跟随应用」会按程序完整路径或进程名匹配提示，未绑定时显示通用文字。跟随模式支持 `快捷键 | 说明` 两列排版，空行分组。较长内容会换行，并可用滚轮滚动。

右键文字或托盘图标，选择「设置」即可管理应用绑定。可从正在运行的程序中选择，也可填写文件名或浏览 `.exe`。编辑提示内容后点击「保存」提交。固定便签与跟随模式的通用提示共用同一份文字。

「外观」有纸白、石墨、鸢尾、松绿、暖砂和玫瑰六种主题，也可调整桌面文字不透明度。外观设置即时保存，提示文字使用独立的保存操作。

## 数据

便签、绑定和外观保存在 `%APPDATA%\DeskHint\config.json`，AirNote 会直接读取原有 DeskHint 数据。复制该文件即可备份。读取出错时会保留原文件。运行时无需联网或管理员权限。

## 从源码运行

需要 Windows 10/11 和带 Tk 的 Python 3.10+。应用运行时只使用 Python 标准库。

```powershell
python app.py
python -m unittest -v
```

使用 PyInstaller 构建 Windows 单文件程序。本地快捷方式可一直指向 `dist\AirNote.exe`。更新前先退出当前运行的 AirNote。

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --distpath dist --workpath build AirNote.spec
```

历史版本可在 [GitHub Releases](https://github.com/JavaYIC/airnote/releases) 找到。

## 界面规范

- **表面**采用 Windows 透明色键显示独立字形。编辑区域和设置使用实体底色，菜单只在交互时显示。默认使用 100% 文字不透明度。
- **布局**采用 4、8、12、16、24 像素间距。桌面文字使用 20 像素微软雅黑 UI，长文换行并可滚动。
- **反馈**支持鼠标悬停、按下、键盘焦点及选中态。主题过渡 160 ms，右键菜单淡入 200 ms。系统关闭客户端动画时直接呈现最终状态。
- **窗口**通过 Windows 工作区坐标恢复窗口与定位弹层。混合 DPI 由系统按显示器缩放。

`app.py` 负责浮窗、编辑和菜单，`settings.py` 负责绑定和外观，`overlay.py` 负责文字布局，`themes.py` 集中管理界面参数，`win_api.py` 负责 Windows 窗口和快捷键。
