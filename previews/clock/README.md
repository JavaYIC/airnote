# 番茄钟桌面数字预览

在 Windows 上从项目根目录运行 `python previews/clock/gallery.py`。预览器复用 NotePop 的字体和透明窗口渲染，只操作独立的静音演示计时器，不读取或保存用户设置。

按 **1–5** 或左右方向键切换软糖、秒轨、斜章、竞速和远山。选「莓果」和「浅色」可让五款使用同一种浅粉底色和莓果配色。「换个时间」会在几组示例之间切换，空格播放或暂停。

按回车或点「桌面试放」可在真实壁纸上试用当前数字。拖动数字移动，按住 Ctrl 滚动滚轮缩放，右键收起。关闭预览器会一起关闭试放窗口。

## 验证和打包

运行 `python previews/clock/check_preview.py` 检查字形、布局和原生窗口交互。使用已装好的 PyInstaller 从项目根目录生成独立预览，产物保存在 Git 忽略的 build 目录。

```powershell
$project = (Resolve-Path .).Path
python -m PyInstaller --onefile --windowed --name NotePop-Clock-Study --paths "$project" --paths "$project/previews/clock" --icon "$project/assets/notepop.ico" --add-data "$project/assets/notepop.ico:assets" --specpath build/clock-study --workpath build/clock-study/work --distpath build/clock-study "$project/previews/clock/gallery.py"
```
