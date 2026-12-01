# AirNote 桌面便签

Windows 桌面悬浮组件，支持倒计时、自定义文字和番茄钟。平时只显示文字或数字，周围的透明区域可直接点到下方窗口。

**[下载 AirNote.exe](https://github.com/JavaYIC/airnote/releases/latest/download/AirNote.exe)** · **[更新日志](CHANGELOG.md)** · Windows 10/11（64 位），下载后双击运行。

![桌面文字叠加示例](screenshots/pure-text/floating-over-window.png)

上图为自定义文字示例，由两个实际窗口截图按运行时位置合成。

[深色文字原图](screenshots/pure-text/light.png) · [浅色文字原图](screenshots/pure-text/dark.png) · [右键菜单](screenshots/pure-text/menu.png)

## 使用

1. 双击 `AirNote.exe`。首次打开会显示一行置顶文字。
2. 左键点击 Windows 系统托盘里的 AirNote 图标，选择「倒计时」「自定义文字」或「番茄钟」。在计时模式中，单击数字即可开始或暂停。
3. 鼠标靠近悬浮内容时，齿轮会贴着内容出现。点击齿轮或按 `Ctrl + Alt + E`，自定义文字会在桌面原位进入编辑。旁边的工具栏可以选择字体和样式，拖动左侧圆点可以移动便签。计时模式打开时长设置。
4. 右键点击编辑中的文字，或点击工具栏上的「完成」，即可保存并退出。按 `Esc` 放弃改动。计时设置可用右键或「保存」提交。
5. 右键点击托盘图标可打开常用操作。按 `Ctrl + Alt + H` 可显示或隐藏浮窗。隐藏浮窗或清空文字后，仍可以从托盘打开 AirNote。

AirNote 图标在 Windows 通知区域，也可能收在向上箭头（`^`）里的隐藏图标列表中。

在「自定义文字」中，「固定便签」保留换行、空格和 `|` 等文字。「跟随应用」会按程序完整路径或进程名匹配提示，未绑定时显示通用文字。跟随模式支持 `快捷键 | 说明` 两列排版，空行分组。组件宽度随内容长短调整，达到宽度上限后换行，长文可用滚轮滚动。

鼠标放在便签文字或编辑工具栏上，按住 `Ctrl` 滚动滚轮可调整文字大小。

将鼠标悬停在「字体」或「样式」选项上，桌面文字会立即预览。移开鼠标可恢复当前选项，点击可选定。

「样式」菜单提供「漫画风格文字」「逐字波浪文字」「果冻拉伸文字」「ASCII 字符文字」和「科技描边文字」，都以透明底显示。蓝绿色的波浪文字会逐字上下起伏。果冻文字会逐字弹跳，弹起时拉长，落下时摊开。

ASCII 通过 Windows 逐像素透明呈现轻透的字符网格和沿轮廓变化的 RGB 彩边。鼠标经过时字形会轻微倾斜，光标附近会换符号，点击时会扩散字符涟漪。

科技描边会把光标停留的单字渐变为细虚线轮廓，空闲时沿文字扫过。可以单击让字形轻微回弹，也可以拖动单字，松开后归位。关闭 Windows 动画效果时，动态样式会以静态字形显示。

右键文字或托盘图标，选择「设置」即可管理应用绑定。可从正在运行的程序中选择，也可填写文件名或浏览 `.exe`。编辑提示内容后点击「保存」提交。固定便签与跟随模式的通用提示共用同一份文字。

「外观」有纸白、石墨、鸢尾、松绿、暖砂和玫瑰六种主题，也可调整桌面文字不透明度。外观设置即时保存，提示文字使用独立的保存操作。

## 数据

便签、绑定、计时设置和外观保存在 `%APPDATA%\DeskHint\config.json`，AirNote 会直接读取原有 DeskHint 数据。复制该文件即可备份。读取出错时会保留原文件。运行时无需联网或管理员权限。

## 从源码运行

需要 Windows 10/11 和带 Tk 的 Python 3.10+。应用运行时只使用 Python 标准库。

```powershell
python app.py
python -m unittest -v
```

使用 PyInstaller 构建 Windows 单文件程序。本地快捷方式可一直指向 `dist\AirNote.exe`。更新前先退出当前运行的 AirNote。

```powershell
python -m pip install pyinstaller numpy pillow
python -m PyInstaller --noconfirm --distpath dist --workpath build AirNote.spec
```

历史版本可在 [GitHub Releases](https://github.com/JavaYIC/airnote/releases) 找到。

## 界面规范

- **表面**采用 Windows 透明色键显示独立字形。文字原位编辑时保留透明底，格式工具栏、计时设置和应用设置使用实体底色。齿轮在悬停时显示。
- **布局**采用 4、8、12、16、24 像素间距。桌面文字默认使用微软雅黑 UI，可更换已安装的字体并调整大小。长文换行并可滚动。
- **反馈**支持鼠标悬停、按下、键盘焦点及选中态。主题过渡 160 ms，右键菜单淡入 200 ms。系统关闭客户端动画时直接呈现最终状态。
- **窗口**通过 Windows 工作区坐标恢复窗口与定位弹层。混合 DPI 由系统按显示器缩放。

`app.py` 负责浮窗、编辑和菜单，`settings.py` 负责绑定和外观，`overlay.py` 负责文字布局，`themes.py` 集中管理界面参数，`win_api.py` 负责 Windows 窗口和快捷键。
