"""Palette and native ttk controls for the Pomodoro mixer."""
from PIL import Image, ImageDraw, ImageTk

from book_clock import CLOCK_PALETTES
from glyph_bitmap import text_mask
from settings_controls import _layout, _scale_style, _surfaces
from themes import FONT_BODY, FONT_SMALL, THEMES, mix_color

# Surface, raised surface, preview, keyboard focus, primary button and its text.
_TONES = {
    "slate": ("#212320", "#30322f", "#141612", "#ccf67b", "#ccf67b", "#182508"),
    "paper": ("#f2f4ef", "#ffffff", "#e7ebe1", "#46662c", "#31491e", "#f5ffd8"),
    "iris": ("#24232b", "#34313e", "#1a1921", "#c7bbff", "#cec5fa", "#24202f"),
    "jade": ("#192522", "#253731", "#111c19", "#96d6b8", "#a9ddc5", "#11291e"),
    "sand": ("#fbf9f4", "#fffefb", "#f1eee8", "#8a5220", "#624122", "#ffffff"),
    "rose": ("#fff9f9", "#ffffff", "#f8efef", "#a03552", "#982e49", "#ffffff"),
}
SWATCHES = {"auto": None, **CLOCK_PALETTES}


def dial_palette(theme):
    key = next((k for k, t in THEMES.items() if t["name"] == theme["name"]), "slate")
    bg, raised, inset, focus, primary, on_primary = _TONES[key]
    dark = theme["mode"] == "dark"
    ink = "#f2f4ee" if dark else "#20231e"
    active = "#d5e5b5" if key == "paper" else mix_color(raised, focus, .055 if dark else .12)
    return {
        **theme, "bg": bg, "text": ink, "primary": primary,
        "primary_ink": on_primary, "muted": "#bac0b7" if dark else "#535a4f",
        "border": mix_color(bg, ink, .10),
        "hover": mix_color(bg, ink, .08), "pressed": mix_color(bg, ink, .13),
        "raised": raised, "inset": inset, "latched": active,
        "focus": focus, "accent": focus, "accent_hover": mix_color(focus, ink, .13),
        "control": mix_color(bg, ink, .2), "off": "#717568" if dark else "#898e84",
        "focus_led": "#caff78", "rest_led": "#94dfea",
    }


def indicator(root, t, selected):
    """A recessed, softly lit indicator to the left of each checkbutton label."""
    image = Image.new("RGBA", (84, 72))
    draw = ImageDraw.Draw(image)
    if selected and t["mode"] == "dark":
        for radius, alpha in ((34, "0a"), (29, "14"), (23, "24"), (18, "38")):
            draw.ellipse((36-radius, 36-radius, 36+radius, 36+radius), fill=t["primary"]+alpha)
    else:
        draw.ellipse((15, 15, 57, 57), fill="#00000020")
    draw.ellipse((22, 22, 50, 50), fill=t["primary" if selected else "off"])
    return ImageTk.PhotoImage(image.resize((21, 18), Image.Resampling.LANCZOS), master=root)


def mixer_header(root, t):
    """A small three-track mark and a separate grille for the idle title bar."""
    sliders = Image.new("RGBA", (100, 80))
    draw = ImageDraw.Draw(sliders)
    for x, y in ((15, 29), (39, 53), (63, 29)):
        draw.rounded_rectangle((x-2, 10, x+2, 69), 2, fill=t["text"])
        draw.ellipse((x-8, y-8, x+8, y+8), fill=t["bg"], outline=t["text"], width=5)
    vents = Image.new("RGB", (220, 64), t["bg"])
    draw = ImageDraw.Draw(vents)
    for x in range(10, 220, 20):
        for y in (10, 30, 50):
            draw.ellipse((x-4, y, x+4, y+8), fill=mix_color(t["bg"], "#ffffff", .12))
            draw.ellipse((x-4, y-4, x+4, y+4), fill=mix_color(t["bg"], "#000000", .42))
    return (ImageTk.PhotoImage(sliders.resize((25, 20), Image.Resampling.LANCZOS), master=root),
            ImageTk.PhotoImage(vents.resize((55, 16), Image.Resampling.LANCZOS), master=root))


def _swatch(t, palette, selected, focus):
    img = Image.new("RGBA", (104, 104))
    draw = ImageDraw.Draw(img)
    box = (14, 14, 89, 89)
    draw.ellipse(box, fill=palette.primary if palette else "#25262B")
    if palette:
        draw.pieslice(box, -45, 45, fill=palette.focus)
        draw.pieslice(box, 45, 135, fill=palette.rest)
    else:
        draw.pieslice(box, -45, 135, fill="#FAFAFA")
    draw.ellipse(box, outline="#88888870", width=3)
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
    bg, ink, focus = t["bg"], t["text"], t["focus"]
    main, alt = t["primary"], t["raised"]
    plate("DialMain.plate", 8, (24, 2), (main, main),
          active=(mix_color(main, "#ffffff", .09), main), pressed=(mix_color(main, "#000000", .09), main),
          focus=(main, ink))
    plate("DialAlt.plate", 8, (24, 2), (alt, t["border"]),
          active=(t["hover"], t["border"]), pressed=(t["pressed"], t["border"]), focus=(alt, focus))
    plate("DialTool.plate", 7, (10, 10), None, active=(t["hover"], t["hover"]),
          pressed=(t["pressed"], t["pressed"]), focus=(bg, focus))
    plate("DialSegment.plate", 7, (14, 10), (t["inset"], t["inset"]),
          active=(t["hover"], t["hover"]), selected=(alt, t["border"]), focus=(t["inset"], focus),
          **{"focus selected": (alt, focus)})
    plate("DialField.plate", 8, (22, 10), (t["inset"], t["border"]),
          focus=(t["inset"], focus), invalid=(t["inset"], t["danger"]))
    for name, color in (("DialMain", t["primary_ink"]), ("DialAlt", ink), ("DialTool", t["muted"])):
        key = name + ".TButton"
        if first:
            style.layout(key, _layout(name + ".plate", "Button", "Button.label"))
        style.configure(key, font=(FONT_BODY[0], -13 if name == "DialTool" else -14,
                                   "bold" if name == "DialMain" else "normal"),
                        foreground=color, background=bg, anchor="center", padding=0, width=0)
        style.map(key, foreground=[("disabled", t["muted"]), ("", color)], background=[("", bg)])
    for name, anchor, color, size in (("Sound", "center", ink, -13), ("File", "e", t["muted"], -12)):
        key = name + ".TButton"
        if first:
            style.layout(key, _layout("DialTool.plate", "Button", "Button.label"))
        style.configure(key, font=(FONT_BODY[0], size), foreground=color, background=bg,
                        anchor=anchor, padding=0, width=0)
        style.map(key, foreground=[("active", ink), ("", color)], background=[("", bg)])
    if first:
        style.layout("Minute.TEntry", [("Entry.textarea", {"sticky": "nsew"})])
        style.layout("Dial.TRadiobutton", _layout("DialSegment.plate", "Radiobutton", "Radiobutton.label"))
    for key, surface in (("Minute.TEntry", bg), ("Rule.TSpinbox", t["inset"])):
        entry_bg = surface if key == "Minute.TEntry" else bg
        style.configure(key, foreground=ink, insertcolor=ink, background=bg, fieldbackground=surface,
                        padding=0 if key == "Minute.TEntry" else (6, 2, 4, 2),
                        selectforeground=ink, selectbackground=mix_color(surface, focus, .28))
        style.map(key, foreground=[("invalid", t["danger"]), ("", ink)],
                  selectbackground=[("!focus", surface)], selectforeground=[("!focus", ink)],
                  background=[("", entry_bg)], fieldbackground=[("", surface)])
    # Auto-focus allows immediate typing. Show its focus on the track without
    # drawing an opaque selection rectangle over the first number on entry.
    style.configure("Ready.Minute.TEntry", insertcolor=bg, selectbackground=bg)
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
                                         for state, color in (("pressed", focus), ("active", ink), ("", t["muted"]))})
    if first:
        arrows = [("Dial.uparrow", {"side": "top"}), ("Dial.downarrow", {"side": "bottom"})]
        inside = [("null", {"side": "right", "children": arrows}), ("Spinbox.textarea", {"sticky": "nsew"})]
        content = [("Spinbox.padding", {"sticky": "nsew", "children": inside})]
        style.layout("Rule.TSpinbox", [("DialField.plate", {"sticky": "nsew", "children": content})])
    plate("MixerKey.plate", 7, (24, 6), (alt, t["border"]),
          selected=(t["latched"], t["border"]), pressed=(t["pressed"], t["border"]),
          active=(t["hover"], t["border"]), focus=(alt, focus),
          **{"focus selected": (t["latched"], focus)})
    if first:
        style.layout("Mixer.TCheckbutton", _layout("MixerKey.plate", "Checkbutton", "Checkbutton.label"))
    style.configure("Mixer.TCheckbutton", background=bg, foreground=ink, anchor="center",
                    font=(FONT_BODY[0], -13), padding=0, width=0)
    style.map("Mixer.TCheckbutton", foreground=[("selected", ink), ("active", ink), ("", t["muted"])],
              background=[("", bg)])
    for palette_id, palette in SWATCHES.items():
        name = "Dial." + palette_id
        element(name, {state: _swatch(t, palette, "selected" in state, "focus" in state)
                       for state in ("focus selected", "focus", "selected", "")})
        if first:
            style.layout(name + ".TRadiobutton", [(name, {"sticky": ""})])
        style.configure(name + ".TRadiobutton", background=bg)
        style.map(name + ".TRadiobutton", background=[("", bg)])
    _scale_style(style, plate, "Dial", t)
    root._notepop_dial_theme = t.copy()
