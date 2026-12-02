"""Settings-only tokens and native ttk surfaces."""
import tkinter as tk
from tkinter import ttk

from themes import FONT_BODY, FONT_SMALL, RADIUS_SMALL, THEME_NAMES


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


def configure_settings_styles(root, palette, png):
    """Install the workbench elements once, then update only their palette."""
    if getattr(root, "_airnote_workbench_palette", None) == palette:
        return
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    images = getattr(root, "_airnote_workbench_images", None)
    first = images is None
    if first:
        images = root._airnote_workbench_images = {}
    t = palette

    def plate(element, radius, tile, normal, **states):
        for state, colors in (("normal", normal), *states.items()):
            key = element, state
            if colors is None:
                if first:
                    trim = 2 * (radius + 1)
                    images[key] = tk.PhotoImage(master=root, width=trim + tile[0], height=trim + tile[1])
                continue
            data = png(*colors, radius, tile=tile)
            if first:
                images[key] = tk.PhotoImage(master=root, data=data, format="png")
            else:
                images[key].configure(data=data)
        if first:
            priority = ("disabled", "focus selected", "focus", "pressed", "selected", "active")
            variants = [(state, images[element, state]) for state in priority if state in states]
            style.element_create(element, "image", images[element, "normal"], *variants,
                                 sticky="nsew", border=(radius + 1,) * 4, padding=0)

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
            "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": 1, "sticky": "nsew"})],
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
    style.map("Workbench.Treeview", foreground=[("selected", t["text"])])
    style.configure("Workbench.Vertical.TScrollbar", background=border, troughcolor=face,
                    bordercolor=face, borderwidth=0, arrowsize=7, lightcolor=border, darkcolor=border)
    style.map("Workbench.Vertical.TScrollbar", background=[("active", t["muted"])])
    root._airnote_workbench_palette = palette.copy()
