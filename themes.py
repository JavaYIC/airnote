"""NotePop theme, spacing, radius, and motion tokens.

The optional colored skins use the Radix Colors sRGB scales:
https://www.radix-ui.com/colors/docs/palette-composition/understanding-the-scale
https://github.com/radix-ui/colors/blob/main/src/light.ts
https://github.com/radix-ui/colors/blob/main/src/dark.ts

Scale roles: 1/2 backgrounds; 3 normal, 4 hover and 5 selected controls;
6 separators, 7 control borders; 9/10 solid actions; 10/11 focus; 11/12 text.
Colors are opaque sRGB tokens. Desktop window transparency can alter contrast
against the underlying app; an opaque window is the most legible choice.
"""

DEFAULT_THEME = "slate"
DEFAULT_POMODORO_STYLE = "mountain"
POMODORO_STYLES = {"book": "书页", "classic": "经典", "mountain": "远山"}
STROKE = 1.45
SPACE = (4, 8, 12, 16, 24)
RADIUS_SMALL = 8
RADIUS_PANEL = 14
RADIUS_POPUP = 16
MOTION_MS = 160
POPUP_MS = 200

# Negative Tk font sizes mean logical pixels. Dialogs use small, body and title.
FONT_SMALL = ("Microsoft YaHei UI", -12)
FONT_BODY = ("Microsoft YaHei UI", -14)
TIMER_FAMILY = "Segoe UI Semibold"
FONT_TITLE = ("Microsoft YaHei UI", -18)
FONT_FLOATING = ("Microsoft YaHei UI", -20)
FONT_TRAY = ("Microsoft YaHei UI", -13)
TRAY_MENU_WIDTH = 242
TRAY_MENU_RADIUS = 12
TRAY_MENU_INSET = 6
DEFAULT_FONT_FAMILY = FONT_FLOATING[0]
FONT_FAMILIES = {
    DEFAULT_FONT_FAMILY: "微软雅黑 UI",
    "DengXian": "等线",
    "SimHei": "黑体",
    "SimSun": "宋体",
    "KaiTi": "楷体",
    "FangSong": "仿宋",
    "Noto Sans SC": "Noto 黑体",
    "Noto Serif SC": "Noto 宋体",
}
_FONT_KEYS = {name.casefold(): family for family, label in FONT_FAMILIES.items()
              for name in (family, label)}


def normalize_font_family(family):
    if not isinstance(family, str):
        return DEFAULT_FONT_FAMILY
    return _FONT_KEYS.get(family.strip().casefold(), DEFAULT_FONT_FAMILY)


def _installed_fonts(widget, *, refresh=False):
    # Font enumeration can take longer than an entire preview frame. Keep
    # it local to this window and refresh when the font chooser is opened.
    window = widget.winfo_toplevel()
    if refresh or not hasattr(window, "_notepop_fonts"):
        names = widget.tk.splitlist(widget.tk.call("font", "families"))
        window._notepop_fonts = {name.casefold(): name for name in names}
    return window._notepop_fonts


def font_options(widget):
    """List available font choices with stable keys and Chinese labels."""
    installed = _installed_fonts(widget, refresh=True)
    return {family: label for family, label in FONT_FAMILIES.items()
            if (family == DEFAULT_FONT_FAMILY or family.casefold() in installed
                or label.casefold() in installed)}


def resolve_font_family(widget, family):
    """Use a locally installed family name, including its localized Windows name."""
    family = normalize_font_family(family)
    installed = _installed_fonts(widget)
    localized = installed.get(FONT_FAMILIES[family].casefold(), DEFAULT_FONT_FAMILY)
    return installed.get(family.casefold(), localized)


# Full twelve-step sRGB scales for the colored skins.
PALETTES = {
    "iris_dark": (
        "#13131e", "#171625", "#202248", "#262a65", "#303374", "#3d3e82",
        "#4a4a95", "#5958b1", "#5b5bd6", "#6e6ade", "#b1a9ff", "#e0dffe",
    ),
    "iris": (
        "#fdfdff", "#f8f8ff", "#f0f1fe", "#e6e7ff", "#dadcff", "#cbcdff",
        "#b8baf8", "#9b9ef0", "#5b5bd6", "#5151cd", "#5753c6", "#272962",
    ),
    "jade_dark": (
        "#0d1512", "#121c18", "#0f2e22", "#0b3b2c", "#114837", "#1b5745",
        "#246854", "#2a7e68", "#29a383", "#27b08b", "#1fd8a4", "#adf0d4",
    ),
    "sand": (
        "#fdfdfc", "#f9f9f8", "#f1f0ef", "#e9e8e6", "#e2e1de", "#dad9d6",
        "#cfceca", "#bcbbb5", "#8d8d86", "#82827c", "#63635e", "#21201c",
    ),
    "bronze": (
        "#fdfcfc", "#fdf7f5", "#f6edea", "#efe4df", "#e7d9d3", "#dfcdc5",
        "#d3bcb3", "#c2a499", "#a18072", "#957468", "#7d5e54", "#43302b",
    ),
    "crimson": (
        "#fffcfd", "#fef7f9", "#ffe9f0", "#fedce7", "#facedd", "#f3bed1",
        "#eaacc3", "#e093b2", "#e93d82", "#df3478", "#cb1d63", "#621639",
    ),
}


def mix_color(old, new, fraction):
    values = [round(int(old[i:i + 2], 16) * (1 - fraction)
                    + int(new[i:i + 2], 16) * fraction) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*values)


def _theme(name, mode, neutral, accent=None, accent_text="#ffffff"):
    n = PALETTES[neutral]
    a = PALETTES[accent or neutral]
    # Interpolate adjacent Radix steps where the unmodified step loses
    # contrast on selected rows, pressed buttons and focused fields.
    ink = a[10] if mode == "dark" else mix_color(a[10], a[11], .22)
    return {
        "name": name, "mode": mode,
        "bg": n[0], "panel": n[1], "toolbar": n[1],
        "control": n[2], "hover": n[3], "selected": a[4],
        "text": n[11], "muted": n[10] if mode == "dark" else mix_color(n[10], n[11], .12),
        "accent": a[8], "accent_hover": mix_color(a[8], a[9], .6), "accent_text": accent_text,
        "accent_ink": ink, "border": n[5], "input_border": n[6],
        "focus": mix_color(a[9], a[10], .25), "selection_text": a[11], "surface": n[1],
        "input": n[0], "pressed": n[4], "success": ink,
        "danger": "#ffa6a6" if mode == "dark" else "#9e3131",
        "highlight": n[5] if mode == "dark" else "#ffffff",
        "chip": a[2], "shadow": n[0] if mode == "dark" else n[5],
    }


def _neutral(name, dark):
    return {
        "name": name, "mode": "dark" if dark else "light",
        "bg": "#171717" if dark else "#fafafa",
        "toolbar": "#212121" if dark else "#f7f7f6",
        "panel": "#181818" if dark else "#ffffff",
        "surface": "#212121" if dark else "#ffffff",
        "input": "#0b0b0b" if dark else "#ffffff",
        "control": "#2d2d2d" if dark else "#eeeeeb",
        "hover": "#343434" if dark else "#ebecea",
        "pressed": "#414141" if dark else "#dcdfdb",
        "selected": "#244137" if dark else "#dbede4",
        "text": "#f5f5f5" if dark else "#171717",
        "muted": "#a4a4a4" if dark else "#626762",
        "accent": "#76c8a5" if dark else "#17664c",
        "accent_hover": "#93d9b9" if dark else "#10543e",
        "accent_text": "#10271e" if dark else "#ffffff",
        "accent_ink": "#8ad7b1" if dark else "#17664c",
        "border": "#3a3a3a" if dark else "#dedfda",
        "input_border": "#4c4c4c" if dark else "#d3d7d0",
        "focus": "#70b997" if dark else "#478b70",
        "selection_text": "#c0eed7" if dark else "#154734",
        "success": "#8ad7b1" if dark else "#17664c",
        "danger": "#ffa6a6" if dark else "#9e3131",
        "highlight": "#484848" if dark else "#ffffff",
        "chip": "#2b4037" if dark else "#e6f0e8",
        "shadow": "#121212" if dark else "#d8dbd5",
    }


# White is the fully opaque Radix whiteA12 token. On bright green and warm
# actions a dark Radix foreground gives better text contrast than white.
THEMES = {
    "slate": _neutral("石墨", True),
    "paper": _neutral("纸白", False),
    "iris": _theme("鸢尾", "dark", "iris_dark"),
    "jade": _theme("松绿", "dark", "jade_dark", accent_text="#0d1512"),
    "sand": _theme("暖砂", "light", "sand", "bronze", accent_text="#111113"),
    "rose": _theme("玫瑰", "light", "crimson", accent_text="#111113"),
}

THEME_NAMES = {key: theme["name"] for key, theme in THEMES.items()}
DEFAULT_TEXT_EFFECT = "plain"
TEXT_EFFECT_NAMES = {
    "comic": "漫画风格文字",
    "wave": "逐字波浪文字",
    "jelly": "果冻拉伸文字",
    "ascii": "ASCII 字符文字",
    "tech": "科技描边文字",
    "glitch": "故障文字",
}


def normalize_text_effect(effect):
    if isinstance(effect, str) and effect in TEXT_EFFECT_NAMES:
        return effect
    return DEFAULT_TEXT_EFFECT


def get_theme(theme_id=DEFAULT_THEME):
    """Return an independent token dictionary, tolerating older/future configs."""
    return THEMES.get(theme_id, THEMES[DEFAULT_THEME]).copy()


def interpolate_theme(old, new, fraction):
    return {key: mix_color(old[key], value, fraction) if value.startswith("#") else value
            for key, value in new.items()}
