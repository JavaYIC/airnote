"""Palette and native ttk controls for the two-dial Pomodoro editor."""
from PIL import Image, ImageDraw, ImageTk

from glyph_bitmap import text_mask
from settings_controls import _layout, _scale_style, _surfaces
from themes import FONT_BODY, FONT_SMALL, THEMES, mix_color

# Surface, raised surface, preview, focus hand, primary button and its text.
_TONES = {
    "slate": ("#222325", "#2c2d2f", "#17181a", "#f2b66e", "#f2b66e", "#2a1b0d"),
    "paper": ("#fbfaf8", "#ffffff", "#f1f2f4", "#ad5418", "#a75017", "#ffffff"),
    "iris": ("#24232b", "#34313e", "#1a1921", "#c7bbff", "#cec5fa", "#24202f"),
    "jade": ("#192522", "#253731", "#111c19", "#96d6b8", "#a9ddc5", "#11291e"),
    "sand": ("#fbf9f4", "#fffefb", "#f1eee8", "#8a5220", "#624122", "#ffffff"),
    "rose": ("#fff9f9", "#ffffff", "#f8efef", "#a03552", "#982e49", "#ffffff"),
}
SWATCHES = {"slate": "#353538", "paper": "#fafaf9", "iris": "#ab9bf4", "jade": "#77b598",
            "sand": "#dac7a8", "rose": "#da859a"}


def dial_palette(theme):
    key = next((k for k, t in THEMES.items() if t["name"] == theme["name"]), "slate")
    bg, raised, inset, amber, primary, on_primary = _TONES[key]
    dark = theme["mode"] == "dark"
    ink = "#f3f3f4" if dark else "#202124"
    mint = "#90c7b3" if dark else "#236b5a"
    if key == "jade":
        mint = "#f1c08a"
    return {
        **theme, "bg": bg, "text": ink, "amber": amber, "mint": mint, "primary": primary,
        "primary_ink": on_primary, "muted": "#b0b1b5" if dark else "#62656a",
        "border": mix_color(bg, ink, .10), "tick": mix_color(bg, ink, .24),
        "hover": mix_color(bg, ink, .08), "pressed": mix_color(bg, ink, .13),
        "core": mix_color(bg, "#ffffff", .018) if dark else "#fefdfb",
        "raised": raised, "inset": inset,
        "focus": amber, "accent": amber, "accent_hover": mix_color(amber, ink, .13),
        "control": mix_color(bg, ink, .2), "off": "#494a4e" if dark else "#d1d2d5",
        "switch": {"jade": primary, "sand": "#815d38", "rose": "#a0445a"}.get(key, amber),
        "switch_ink": {"iris": "#2d2537", "jade": "#1a2923"}.get(key, "#2c2114" if dark else "#ffffff"),
    }


def _switch(t, selected, hover, focus):
    # Four-times sampling keeps the 19 px thumb crisp under system DPI scaling.
    image = Image.new("RGBA", (164, 108))
    draw = ImageDraw.Draw(image)
    rail = t["switch" if selected else "off"]
    if hover:
        rail = mix_color(rail, t["text"], .14)
    if focus:
        draw.rounded_rectangle((3, 3, 160, 104), 51, outline=t["focus"], width=5)
    draw.rounded_rectangle((16, 16, 147, 91), 38, fill=rail)
    x = 80 if selected else 24
    draw.ellipse((x, 26, x + 59, 86), fill="#00000030")
    draw.ellipse((x, 24, x + 59, 83), fill=t["switch_ink"] if selected else "#ffffff")
    return image.resize((41, 27), Image.Resampling.LANCZOS)


def _swatch(t, color, selected, focus):
    img = Image.new("RGBA", (104, 104))
    draw = ImageDraw.Draw(img)
    draw.ellipse((14, 14, 89, 89), fill=color, outline=mix_color(color, "#888888", .3), width=3)
    if selected or focus:
        draw.ellipse((2, 2, 101, 101), outline=t["focus" if focus else "text"], width=6)
    return img.resize((26, 26), Image.Resampling.LANCZOS)


def _chevron(ink, up):
    image = Image.new("RGBA", (80, 52))
    a, b = (35, 20) if up else (16, 31)
    ImageDraw.Draw(image).line([(25, a), (40, b), (55, a)], fill=ink, width=5, joint="curve")
    return image.resize((20, 13), Image.Resampling.LANCZOS)


def icon(root, glyph, ink, size, family="Segoe MDL2 Assets"):
    mask = text_mask(glyph, family, 48)
    coverage = Image.frombytes("L", (mask.width, mask.height), mask.pixels)
    bounds = coverage.getbbox()
    if bounds:
        coverage = coverage.crop(bounds)
    coverage.thumbnail((size, size), Image.Resampling.LANCZOS)
    result = Image.new("RGBA", (size, size), ink)
    result.putalpha(0)
    result.paste(ink, ((size - coverage.width) // 2, (size - coverage.height) // 2,
                       (size + coverage.width) // 2, (size + coverage.height) // 2), coverage)
    return ImageTk.PhotoImage(result, master=root)


def configure_dial_styles(root, t, png):
    if getattr(root, "_notepop_dial_theme", None) == t:
        return
    style, images, first, plate = _surfaces(root, "Dial", png)
    bg, ink, amber = t["bg"], t["text"], t["amber"]
    main, alt = t["primary"], t["raised"]
    plate("DialMain.plate", 17, (24, 2), (main, main),
          active=(mix_color(main, "#ffffff", .09), main), pressed=(mix_color(main, "#000000", .09), main),
          focus=(main, ink))
    plate("DialAlt.plate", 17, (24, 2), (alt, t["border"]),
          active=(t["hover"], t["border"]), pressed=(t["pressed"], t["border"]), focus=(alt, amber))
    plate("DialTool.plate", 7, (10, 10), None, active=(t["hover"], t["hover"]),
          pressed=(t["pressed"], t["pressed"]), focus=(bg, amber))
    plate("DialSegment.plate", 7, (14, 10), (t["inset"], t["inset"]),
          active=(t["hover"], t["hover"]), selected=(alt, t["border"]), focus=(t["inset"], amber),
          **{"focus selected": (alt, amber)})
    plate("DialField.plate", 8, (22, 10), (t["inset"], t["border"]),
          focus=(t["inset"], amber), invalid=(t["inset"], t["danger"]))
    for name, color in (("DialMain", t["primary_ink"]), ("DialAlt", ink), ("DialTool", t["muted"])):
        key = name + ".TButton"
        if first:
            style.layout(key, _layout(name + ".plate", "Button", "Button.label"))
        style.configure(key, font=(FONT_BODY[0], -13, "bold" if name == "DialMain" else "normal"),
                        foreground=color, background=bg, anchor="center", padding=0, width=0)
        style.map(key, foreground=[("disabled", t["muted"]), ("", color)], background=[("", bg)])
    if first:
        style.layout("Minute.TEntry", [("Entry.textarea", {"sticky": "nsew"})])
        style.layout("Dial.TRadiobutton", _layout("DialSegment.plate", "Radiobutton", "Radiobutton.label"))
    for key, surface in (("Minute.TEntry", t["core"]), ("Rule.TSpinbox", t["inset"])):
        entry_bg = surface if key == "Minute.TEntry" else bg
        style.configure(key, foreground=ink, insertcolor=ink, background=bg, fieldbackground=surface,
                        padding=0 if key == "Minute.TEntry" else (6, 2, 4, 2),
                        selectforeground=ink, selectbackground=mix_color(surface, amber, .28))
        style.map(key, foreground=[("invalid", t["danger"]), ("", ink)],
                  selectbackground=[("!focus", surface)], selectforeground=[("!focus", ink)],
                  background=[("", entry_bg)], fieldbackground=[("", surface)])
    # Auto-focus allows immediate typing. Show its focus on the ring without
    # drawing an opaque selection rectangle over the first number on entry.
    style.configure("Ready.Minute.TEntry", insertcolor=t["core"], selectbackground=t["core"])
    style.configure("Dial.TRadiobutton", anchor="center", font=FONT_SMALL, width=0, padding=0)
    style.map("Dial.TRadiobutton", background=[("", bg)],
              foreground=[("selected", ink), ("active", ink), ("", t["muted"])])

    def element(name, frames):
        for state, image in frames.items():
            key = (name, state)
            if first:
                images[key] = ImageTk.PhotoImage(image, master=root)
            else:
                images[key].paste(image)
        if first:
            alternatives = [(state, images[name, state]) for state in frames if state]
            style.element_create(name, "image", images[name, ""], *alternatives)

    for direction in ("up", "down"):
        element(f"Dial.{direction}arrow", {state: _chevron(color, direction == "up")
                                         for state, color in (("pressed", amber), ("active", ink), ("", t["muted"]))})
    if first:
        arrows = [("Dial.uparrow", {"side": "top"}), ("Dial.downarrow", {"side": "bottom"})]
        inside = [("null", {"side": "right", "children": arrows}), ("Spinbox.textarea", {"sticky": "nsew"})]
        content = [("Spinbox.padding", {"sticky": "nsew", "children": inside})]
        style.layout("Rule.TSpinbox", [("DialField.plate", {"sticky": "nsew", "children": content})])
    element("Dial.switch", {state: _switch(t, "selected" in state, "active" in state, "focus" in state)
                            for state in ("focus selected", "focus", "active selected", "active", "selected", "")})
    if first:
        style.layout("Switch.TCheckbutton", [("Dial.switch", {"sticky": ""})])
    style.configure("Switch.TCheckbutton", background=bg)
    style.map("Switch.TCheckbutton", background=[("", bg)])
    for theme_id, color in SWATCHES.items():
        name = "Dial." + theme_id
        element(name, {state: _swatch(t, color, "selected" in state, "focus" in state)
                       for state in ("focus selected", "focus", "selected", "")})
        if first:
            style.layout(name + ".TRadiobutton", [(name, {"sticky": ""})])
        style.configure(name + ".TRadiobutton", background=bg)
        style.map(name + ".TRadiobutton", background=[("", bg)])
    _scale_style(style, plate, "Dial", t)
    root._notepop_dial_theme = t.copy()
