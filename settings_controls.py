"""Shared semantic palettes and native ttk controls for NotePop dialogs."""
import tkinter as tk
from tkinter import ttk

from glyph_bitmap import photo_mask, text_mask
from themes import FONT_BODY, FONT_SMALL, RADIUS_SMALL, THEME_NAMES, THEMES


def _ellipsize(text, width, font, *, middle=False):
    # Some Windows fallback fonts round advances down in Tk's measure()
    # but draw whole pixels. Leave proportional room for CJK at narrow widths.
    width = max(1, (width - 3) * 16 // 17)
    if len(text) > 1024:
        text = text[:512] + "…" + (text[-511:] if middle else "")
    # Measuring long runs with fallback fonts is expensive on Windows. Find a
    # prefix that already overflows before measuring the rest of the label.
    last = len(text)
    probe = 16
    while probe < len(text):
        if font.measure(text[:probe]) > width:
            # Middle truncation keeps only half of the prefix on the left.
            last = min(last, 2 * probe if middle else probe)
            break
        probe *= 2
    else:
        if font.measure(text) <= width:
            return text

    def abbreviated(length):
        if middle:
            return text[:(length + 1) // 2] + "…" + text[len(text) - length // 2:]
        return text[:length] + "…"

    start = 0
    while start < last:
        length = (start + last + 1) // 2
        if font.measure(abbreviated(length)) <= width:
            start = length
        else:
            last = length - 1
    return abbreviated(start)


def sync_scrollbar(bar, first, last):
    bar.set(first, last)
    needed = float(first) > 0 or float(last) < 1
    if needed and not bar.winfo_manager():
        bar.grid()
    elif not needed and bar.winfo_manager():
        bar.grid_remove()


_PAPER = {
    "bg": "#fcfcfc", "panel": "#ffffff", "input": "#ffffff", "toolbar": "#fcfcfc",
    "text": "#181818", "muted": "#606060", "border": "#e9e9e9", "input_border": "#d8d8d8",
    "control": "#f3f3f3", "hover": "#f0f0f0", "pressed": "#e0e0e0", "selected": "#eaeaea",
    "selection_text": "#181818", "focus": "#767676", "accent": "#181818",
    "accent_hover": "#303030", "accent_ink": "#181818", "sidebar": "#f6f6f6",
    "sidebar_border": "#e9e9e9", "primary": "#181818", "primary_ink": "#ffffff",
    "primary_hover": "#303030", "primary_pressed": "#0b0b0b",
    "segment": "#f4f4f4", "segment_selected": "#ffffff", "segment_border": "#d8d8d8",
}
_SLATE = {
    "bg": "#141414", "panel": "#191919", "input": "#191919", "toolbar": "#141414",
    "text": "#f1f1f1", "muted": "#b1b1b1", "border": "#2a2a2a", "input_border": "#383838",
    "control": "#202020", "hover": "#242424", "pressed": "#333333", "selected": "#292929",
    "selection_text": "#f1f1f1", "focus": "#969696", "accent": "#f1f1f1",
    "accent_hover": "#ffffff", "accent_ink": "#f1f1f1", "sidebar": "#171717",
    "sidebar_border": "#2a2a2a", "primary": "#f1f1f1", "primary_ink": "#141414",
    "primary_hover": "#ffffff", "primary_pressed": "#d7d7d7",
    "segment": "#181818", "segment_selected": "#212121", "segment_border": "#383838",
}


def settings_palette(theme):
    """Use the workbench neutrals for the two quick theme choices."""
    if theme["name"] == THEME_NAMES["paper"]:
        return {**theme, **_PAPER}
    if theme["name"] == THEME_NAMES["slate"]:
        return {**theme, **_SLATE}
    return {
        **theme, "sidebar": theme["panel"], "sidebar_border": theme["border"],
        "primary": theme["text"], "primary_ink": theme["bg"],
        "primary_hover": theme["selection_text"], "primary_pressed": theme["text"],
        "segment": theme["control"], "segment_selected": theme["panel"],
        "segment_border": theme["input_border"],
    }


def _layout(element, family, child):
    return [(element, {"sticky": "nsew", "children": [
        (f"{family}.padding", {"sticky": "nsew", "children": [(child, {"sticky": "nsew"})]}),
    ]})]


def watch_write(widget, variable, callback):
    """Tie a Tcl variable trace to its owning control, not the interpreter."""
    token = variable.trace_add("write", callback)

    def release(event):
        if event.widget is widget:
            variable.trace_remove("write", token)

    widget.bind("<Destroy>", release, add="+")


def invoke_on_return(event, *, button=None):
    # Only Ctrl+Enter belongs to the editor. Windows Tk sets bit 0x8
    # for Num Lock even when the user presses Return on its own.
    if not event.state & 0x4:
        (button if button is not None else event.widget).invoke()
        return "break"


def _surfaces(root, name, png):
    """Retain Tk images per interpreter. Timer previews have their own scope."""
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    groups = getattr(root, "_notepop_plates", {})
    if not groups and not root.bind_class("TButton", "<Return>"):
        root.bind_class("TButton", "<Return>", invoke_on_return)
    root._notepop_plates = groups
    images: dict[tuple[str, str], tk.PhotoImage] = groups.setdefault(name, {})
    if not hasattr(root, "_notepop_plate_keys"):
        root._notepop_plate_keys = {}
    signatures = root._notepop_plate_keys.setdefault(name, {})
    first = not images

    def plate(element, radius, tile, normal, *, sticky="nsew", **states):
        for state, colors in (("normal", normal), *states.items()):
            key = element, state
            if colors is None:
                if first:
                    trim = 2 * (radius + 1)
                    images[key] = tk.PhotoImage(master=root, width=trim + tile[0], height=trim + tile[1])
                continue
            signature = colors, radius, tile
            if not first and signatures.get(key) == signature:
                continue
            data = png(*colors, radius, tile=tile)
            if first:
                images[key] = tk.PhotoImage(master=root, data=data, format="png")
            else:
                images[key].configure(data=data)
            signatures[key] = signature
        if first:
            priority = ("disabled", "invalid", "focus selected", "pressed", "focus", "selected", "active")
            variants = [(state, images[element, state]) for state in priority if state in states]
            style.element_create(element, "image", images[element, "normal"], *variants,
                                 sticky=sticky, border=(radius + 1,) * 4, padding=0)
    return style, images, first, plate


def _scale_style(style, plate, name, t):
    trough, thumb = name + "Scale.trough", name + "Scale.slider"
    plate(trough, 2, (32, 1), (t["control"], t["control"]), sticky="ew")
    plate(thumb, 6, (1, 1), (t["accent"], t["accent"]),
          active=(t["accent_hover"], t["accent_hover"]), focus=(t["accent"], t["focus"]),
          pressed=(t["accent_hover"], t["focus"]))
    layout = [(trough, {"sticky": "we", "children": [(thumb, {"side": "left"})]})]
    style.layout(name + ".Horizontal.TScale", layout)
    style.configure(name + ".Horizontal.TScale", background=t["bg"])


def _theme_dropdown(picker, palette):
    # Tk creates a Tcl-only listbox on first open and reuses it. Defaults
    # affect future listboxes, while an existing one needs a live update.
    colors = {"background": palette["panel"], "foreground": palette["text"],
              "selectBackground": palette["selected"], "selectForeground": palette["selection_text"]}
    for option, color in colors.items():
        picker.option_add("*TCombobox*Listbox." + option, color)
    tkapp = picker.tk
    pending = [str(picker)]
    while pending:
        parent = pending.pop()
        for child in tkapp.splitlist(tkapp.call("winfo", "children", parent)):
            if tkapp.call("winfo", "class", child) == "Listbox":
                for option, color in colors.items():
                    tkapp.call(child, "configure", "-" + option.lower(), color)
            else:
                pending.append(child)


def configure_timer_styles(root, t, png, *pickers):
    if getattr(root, "_notepop_timer_palette", None) == t:
        return
    style, images, first, plate = _surfaces(root, "Timer", png)
    bg, edge, surface, focus = t["bg"], t["input_border"], t["input"], t["focus"]
    primary = t["primary"]
    plate("TimerButton.plate", RADIUS_SMALL, (22, 10), (surface, edge),
          active=(t["hover"], edge), pressed=(t["pressed"], edge), focus=(surface, focus))
    plate("TimerPrimary.plate", RADIUS_SMALL, (22, 10), (primary, primary),
          active=(t["primary_hover"], t["primary_hover"]), pressed=(t["primary_pressed"], t["primary_pressed"]),
          focus=(primary, focus))
    plate("TimerGhost.plate", RADIUS_SMALL, (12, 10), None, active=(t["hover"], t["hover"]),
          pressed=(t["pressed"], t["pressed"]), focus=(bg, focus))
    plate("TimerEntry.plate", RADIUS_SMALL, (40, 10), (surface, edge),
          focus=(surface, focus), invalid=(surface, t["danger"]))
    for name, element, ink, padding in (("Timer.TButton", "TimerButton", t["text"], 12),
                                        ("Ghost.Timer.TButton", "TimerGhost", t["muted"], 12),
                                        ("Primary.Timer.TButton", "TimerPrimary", t["primary_ink"], 18)):
        if first:
            style.layout(name, _layout(element + ".plate", "Button", "Button.label"))
        style.configure(name, font=FONT_BODY, foreground=ink, anchor="center", padding=(padding, 7), width=0)
        style.map(name, foreground=[("disabled", t["muted"])], background=[("", bg)])
    if first:
        images["Timer", "arrow"] = tk.PhotoImage(master=root, width=12, height=8)
        style.element_create("TimerChoice.downarrow", "image", images["Timer", "arrow"])
        style.layout("Timer.TEntry", _layout("TimerEntry.plate", "Entry", "Entry.textarea"))
        style.layout("Timer.TCombobox", _combo_layout())
    arrow = images["Timer", "arrow"]
    for offset in range(5):
        for x in (1 + offset, 10 - offset):
            arrow.put(t["muted"], to=(x, 1 + offset, x + 1, 3 + offset))
    for name in ("Timer.TEntry", "Timer.TCombobox"):
        style.configure(name, padding=(9, 6), foreground=t["text"], insertcolor=t["text"],
                        fieldbackground=surface, background=bg, arrowcolor=t["muted"], arrowsize=14,
                        selectbackground=t["selected"], selectforeground=t["selection_text"])
        style.map(name, foreground=[("disabled", t["muted"]), ("", t["text"])], background=[("", bg)],
                  fieldbackground=[("disabled", t["control"]), ("", surface)], selectbackground=[("readonly", surface)],
                  selectforeground=[("readonly", t["text"])])
    style.configure("Timer.TFrame", background=bg)
    style.configure("Timer.TLabel", font=FONT_BODY, background=bg, foreground=t["text"])
    style.map("Timer.TLabel", foreground=[("disabled", t["muted"])])
    style.configure("Timer.TCheckbutton", font=FONT_BODY, background=bg, foreground=t["text"],
                    indicatorbackground=surface, indicatorforeground=t["text"], indicatorcolor=surface,
                    bordercolor=edge, lightcolor=edge, darkcolor=edge, focuscolor=focus, padding=(0, 2))
    style.map("Timer.TCheckbutton", foreground=[("", t["text"])], background=[("", bg)],
              indicatorbackground=[("active", t["hover"]), ("selected", t["selected"])],
              indicatorcolor=[("active", t["hover"]), ("selected", t["selected"])],
              bordercolor=[("focus", focus), ("active", focus), ("selected", t["muted"])])
    for picker in pickers:
        _theme_dropdown(picker, t)
    _scale_style(style, plate, "Timer", t)
    root._notepop_timer_palette = t.copy()


def _combo_layout():
    return [("TimerEntry.plate", {"sticky": "nsew", "children": [
        ("Combobox.padding", {"sticky": "nsew", "children": [
            ("TimerChoice.downarrow", {"side": "right", "sticky": "e"}),
            ("Combobox.textarea", {"sticky": "nsew"}),
        ]}),
    ]})]


def configure_theme_choices(root, background, png):
    """Use native radio selection and one set of preview images per Tk session."""
    style, images, first, plate = _surfaces(root, "Choice", png)
    if first:
        sample = text_mask("Aa", "Segoe UI", 24, weight=600)
        check = text_mask("✓", "Segoe UI Symbol", 16, bold=True)
        images["Choice", "empty"] = tk.PhotoImage(master=root, width=check.width, height=check.height)
    for key, theme in THEMES.items():
        name = key + ".Choice"
        if first:
            ink, surface = theme["accent_ink"], theme["surface"]
            plate(name + ".plate", 10, (84, 24), (surface, theme["border"]),
                  active=(theme["hover"], theme["input_border"]), pressed=(theme["pressed"], ink),
                  selected=(theme["chip"], ink), focus=(surface, theme["text"]),
                  **{"focus selected": (theme["chip"], theme["text"])})
            images[key, "sample"] = photo_mask(root, sample.width, sample.height, ink, sample.pixels)
            images[key, "check"] = photo_mask(root, check.width, check.height, ink, check.pixels)
            style.element_create(name + ".sample", "image", images[key, "sample"])
            style.element_create(name + ".check", "image", images["Choice", "empty"],
                                 ("selected", images[key, "check"]))
            style.layout(name + ".TRadiobutton", [(name + ".plate", {"sticky": "nsew", "children": [
                ("Radiobutton.padding", {"sticky": "nsew", "children": [
                    (name + ".sample", {"side": "left", "sticky": "w"}),
                    (name + ".check", {"side": "right", "sticky": "e"}),
                    ("Radiobutton.label", {"sticky": "nsew"}),
                ]}),
            ]})])
        style.configure(name + ".TRadiobutton", font=FONT_BODY, padding=(14, 15),
                        foreground=theme["text"], background=background, anchor="center")
        style.map(name + ".TRadiobutton", background=[("", background)], foreground=[("", theme["text"])])


def configure_settings_styles(root, palette, png):
    """Install the workbench elements once, then update only their palette."""
    if getattr(root, "_notepop_workbench_palette", None) == palette:
        return
    style, images, first, plate = _surfaces(root, "Workbench", png)
    t = palette
    _scale_style(style, plate, "Workbench", t)

    bg, surface = t["bg"], t["input"]
    focus, border = t["focus"], t["input_border"]
    face, hover, pressed = t["panel"], t["hover"], t["pressed"]
    primary, segment = t["primary"], t["segment"]
    # ttk repeats the center tile rather than stretching it. A tile matched to
    # the control keeps the compositor from drawing thousands of single pixels.
    plate("WorkbenchButton.plate", RADIUS_SMALL, (15, 10), (face, border),
          active=(hover, border), pressed=(pressed, border), focus=(face, focus),
          disabled=(face, t["border"]))
    plate("WorkbenchPrimary.plate", RADIUS_SMALL, (20, 10), (primary, primary),
          active=(t["primary_hover"], t["primary_hover"]), pressed=(t["primary_pressed"], t["primary_pressed"]),
          focus=(primary, focus), disabled=(face, t["border"]))
    plate("WorkbenchGhost.plate", RADIUS_SMALL, (7, 10), None,
          active=(hover, hover), pressed=(pressed, pressed), focus=(bg, focus))
    plate("WorkbenchSegmentGroup.plate", RADIUS_SMALL, (36, 8), (segment, t["sidebar_border"]))
    plate("WorkbenchSegment.plate", 6, (12, 10), (segment, segment),
          active=(hover, hover), pressed=(pressed, pressed), focus=(segment, focus))
    plate("WorkbenchActiveSegment.plate", 6, (12, 10), (t["segment_selected"], t["segment_border"]),
          focus=(t["segment_selected"], focus))
    plate("WorkbenchEntry.plate", RADIUS_SMALL, (96, 10), (surface, border),
          focus=(surface, focus), disabled=(face, t["border"]))
    plate("WorkbenchSidebar.plate", 10, (112, 40), (t["sidebar"], t["sidebar_border"]))
    plate("WorkbenchTree.row", 7, (60, 12), None, selected=(t["selected"], t["selected"]),
          **{"focus selected": (t["selected"], focus)})

    buttons = (
        ("Workbench.TButton", "WorkbenchButton", bg, t["text"], FONT_BODY, (12, 7)),
        ("Sidebar.Workbench.TButton", "WorkbenchButton", t["sidebar"], t["text"], FONT_BODY, (12, 7)),
        ("Primary.Workbench.TButton", "WorkbenchPrimary", bg, t["primary_ink"], (*FONT_BODY, "bold"), (19, 7)),
        ("Ghost.Workbench.TButton", "WorkbenchGhost", bg, t["muted"], FONT_BODY, (9, 7)),
        ("Sidebar.Ghost.Workbench.TButton", "WorkbenchGhost", t["sidebar"], t["muted"], FONT_BODY, (9, 7)),
        ("Segment.Workbench.TButton", "WorkbenchSegment", segment, t["muted"], FONT_SMALL, (7, 3)),
        ("Selected.Segment.Workbench.TButton", "WorkbenchActiveSegment", segment, t["text"], (*FONT_SMALL, "bold"), (7, 3)),
    )
    for name, element, background, ink, font, padding in buttons:
        if first:
            style.layout(name, _layout(f"{element}.plate", "Button", "Button.label"))
        style.configure(name, foreground=ink, background=background, font=font, padding=padding,
                        anchor="center", width=0)
        # The transparent corners reveal the element's background. Clam's
        # inherited state map would otherwise put beige behind dark controls.
        style.map(name, foreground=[("disabled", t["muted"])], background=[("", background)])

    underline, tab_gap = 23, 21
    for state in ("normal", "active", "selected", "focus", "focus selected"):
        key = "WorkbenchTab.line", state
        if first:
            images[key] = tk.PhotoImage(master=root, width=underline + tab_gap, height=3)
        photo = images[key]
        photo.put(bg, to=(0, 0, underline + tab_gap, 3))
        photo.put(t["border"], to=(0, 2, underline + tab_gap, 3))
        if state in ("active", "selected", "focus", "focus selected"):
            ink = t["text"] if state == "selected" else focus
            photo.put(ink, to=(0, 1 if "selected" in state else 2, underline, 3))

    if first:
        style.element_create("WorkbenchTab.line", "image", images["WorkbenchTab.line", "normal"],
                             *((state, images["WorkbenchTab.line", state])
                               for state in ("focus selected", "selected", "focus", "active")),
                             border=(0, 0, tab_gap, 3), sticky="nsew", padding=0)
        style.layout("Workbench.TNotebook", [("Notebook.padding", {"sticky": "nsew"})])
        style.layout("Workbench.TNotebook.Tab", _layout("WorkbenchTab.line", "Notebook", "Notebook.label"))
        style.layout("Workbench.TEntry", _layout("WorkbenchEntry.plate", "Entry", "Entry.textarea"))
        style.layout("Sidebar.Workbench.TFrame", [("WorkbenchSidebar.plate", {"sticky": "nsew"})])
        style.layout("SegmentGroup.Workbench.TFrame", [("WorkbenchSegmentGroup.plate", {"sticky": "nsew"})])
        style.layout("Workbench.Treeview.Row", [("WorkbenchTree.row", {"sticky": "nsew"})])
        style.layout("Workbench.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
            "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nsew"})],
        })])

    style.configure("Workbench.TNotebook", background=bg, borderwidth=0, tabmargins=0)
    tab_padding = (0, 10, tab_gap, 12)
    style.configure("Workbench.TNotebook.Tab", font=FONT_BODY, foreground=t["muted"],
                    background=bg, padding=tab_padding, borderwidth=0)
    style.map("Workbench.TNotebook.Tab", font=[("selected", (*FONT_BODY, "bold"))],
              foreground=[("selected", t["text"]), ("active", t["text"])],
              background=[("", bg)], padding=[("", tab_padding)], expand=[("", (0, 0, 0, 0))])
    style.configure("Workbench.TEntry", padding=(10, 7), font=FONT_BODY, background=bg,
                    fieldbackground=surface,
                    foreground=t["text"], insertcolor=t["text"], selectbackground=t["selected"],
                    selectforeground=t["selection_text"])
    style.map("Workbench.TEntry", foreground=[("disabled", t["muted"])],
              background=[("", bg)], fieldbackground=[("", surface)])
    style.configure("Sidebar.Workbench.TFrame", background=bg)
    style.configure("Workbench.TSizegrip", background=bg)
    style.configure("SegmentGroup.Workbench.TFrame", background=bg)
    style.configure("Workbench.Treeview", rowheight=34, font=FONT_BODY, borderwidth=0, relief="flat",
                    background=t["sidebar"], fieldbackground=t["sidebar"], foreground=t["text"],
                    bordercolor=t["sidebar"], lightcolor=t["sidebar"], darkcolor=t["sidebar"])
    style.map("Workbench.Treeview", foreground=[("selected", t["text"])],
              bordercolor=[("", t["sidebar"])])
    style.configure("Workbench.Vertical.TScrollbar", background=border, troughcolor=face,
                    bordercolor=face, borderwidth=0, arrowsize=7, lightcolor=border, darkcolor=border)
    style.map("Workbench.Vertical.TScrollbar", background=[("active", t["muted"])])
    root._notepop_workbench_palette = palette.copy()
