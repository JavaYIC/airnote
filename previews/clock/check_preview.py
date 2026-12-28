"""Windows checks for the standalone gallery. No screenshots or user settings."""

import sys
import tkinter as tk
from collections import Counter
from itertools import product
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faces import FACES, clock_frame
from gallery import Gallery, Sample

import win_api
from raster_surface import WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN

counts: Counter[str] = Counter()


def check(key, passed, *details):
    if not passed:
        raise AssertionError((key, *details))
    counts[key] += 1


def check_sample():
    now = 0.0
    demo = Sample(lambda: now)
    now += 20
    check("initial", not demo.playing and demo.read()[0] == 2400)
    demo.toggle()
    now += 9.25
    demo.toggle()
    now += 120
    check("pause", demo.read()[0] == 2391)
    demo.toggle()
    now += 0.8
    check("resume", demo.read()[0] == 2390)
    demo.toggle()
    demo.choose(True)
    check("rest", not demo.playing and demo.read()[0] == 600)


def check_frames():
    check("designs", len(FACES) == 5)
    times = (*range(10), 59, 60, 599, 600, 2399, 2400, 3599, 3600, 86399, 86400)
    for dark, rest, zoom in product((False, True), (False, True), (0.75, 2, 3)):
        designs = set()
        for i in range(len(FACES)):
            sizes, digits = set(), set()
            for seconds in times:
                frame = clock_frame(i, seconds, 86400, dark=dark, rest=rest, scale=zoom, desktop=True)
                case = (i, seconds, dark, rest, zoom, frame.size)
                check("rgba", frame.mode == "RGBA", *case)
                alpha = frame.getchannel("A")
                check("transparent", alpha.histogram()[0] > frame.width * frame.height * 0.2, *case)
                check("solid", alpha.getextrema()[1] >= 220, *case)
                box = alpha.point(lambda v: 255 if v >= 32 else 0).getbbox()
                check("bounds", box and min(box[:2]) > 0 and box[2] < frame.width
                      and box[3] < frame.height, box, *case)
                if seconds < 3600:
                    sizes.add(frame.size)
                    digits.add(alpha.tobytes())
                if seconds == 2400:
                    designs.add(alpha.tobytes())
            check("stable-size", len(sizes) == 1, i, sizes)
            check("digits", len(digits) == sum(t < 3600 for t in times), i, zoom)
        check("distinct", len(designs) == 5, dark, rest, zoom)
    for i in range(len(FACES)):
        variants = {clock_frame(i, 517, 600, dark=d, rest=r, scale=2).tobytes()
                    for d, r in product((False, True), repeat=2)}
        check("theme-phase", len(variants) == 4, i)
    print("Five transparent faces, 00:00 to 24:00:00, both phases and themes OK", flush=True)


def check_layout(g):
    root = g.root
    check("start", not g.dark and g.index == 1 and g.percent == 200 and not g.sample.playing)
    for dpi, size, dark in product((96, 144, 192), ("700x480", "960x600"), (True, False)):
        root.tk.call("tk", "scaling", dpi / 72)
        root.geometry(size)
        (g.dark_button if dark else g.light_button).invoke()
        root.update()
        check("theme", g.dark == dark)
        for w in [*g.buttons, *g.tiles, *(label for label, _ in g.labels)]:
            x, y = w.winfo_rootx() - root.winfo_rootx(), w.winfo_rooty() - root.winfo_rooty()
            check("visible", w.winfo_ismapped() and min(x, y) >= 0 and x + w.winfo_width() <= root.winfo_width()
                  and y + w.winfo_height() <= root.winfo_height(), dpi, size, w, x, y)
            check("allocation", w.winfo_width() >= w.winfo_reqwidth() and w.winfo_height() >= w.winfo_reqheight(),
                  dpi, size, w, w.winfo_width(), w.winfo_reqwidth())
        for i, tile in enumerate(g.tiles):
            x, y, right, bottom = tile.bbox(tile.sample)
            check("thumbnail", min(x, y, tile.winfo_width() - right, tile.bbox(tile.label)[1] - bottom) >= 3,
                  dpi, size, i, tile.bbox(tile.sample))
            tile.event_generate("<ButtonPress-1>", x=24, y=24)
            tile.event_generate("<ButtonRelease-1>", x=24, y=24)
            root.update()
            check("choose", g.index == i and g.description.cget("text") == FACES[i].detail, i)
            for zoom in (75, 200, 300):
                g.zoom(zoom - g.percent)
                root.update()
                x, y, right, bottom = g.stage.bbox(g.hero)
                check("stage", g.percent == zoom and min(x, y) >= 0 and right <= g.stage.winfo_width()
                      and bottom <= g.stage.winfo_height(), i, size, dpi, zoom, g.stage.bbox(g.hero))
        g.percent_button.invoke()
        check("reset-zoom", g.percent == 200)
    print("Tk scaling 96/144/192 DPI, two window sizes, zoom 75/200/300% OK", flush=True)


def check_trial(g):
    root = g.root
    for expected in (1428, 366, 7, 2400):
        g.time_button.invoke()
        root.update()
        check("jump", not g.sample.playing and g.sample.read()[0] == expected)
    for berry in (True, False):
        (g.berry_button if berry else g.original_button).invoke()
        root.update()
        check("palette", g.berry == berry and g.sample.read()[0] == 2400)
        check("reference-background", (g.stage.cget("bg") == "#FFF4FA") == berry)
        for i in range(len(FACES)):
            g.select(i)
            root.update()
            frame = g.frame(i, 2400, 2)
            other = clock_frame(i, 2400, 2400, scale=2, berry=not berry)
            check("ink-change", frame.size == other.size and frame.tobytes() != other.tobytes(), i)
    g.rest_button.invoke()
    check("rest", g.sample.rest and g.sample.read()[0] == 600)
    g.focus_button.invoke()
    check("focus", not g.sample.rest and g.sample.read()[0] == 2400)
    root.focus_force()
    root.update()
    for key, index in (("5", 4), ("<Right>", 0), ("<Left>", 4), ("3", 2)):
        root.event_generate(key)
        root.update()
        check("keyboard", g.index == index, key, g.index)
    for expected in (True, False):
        root.event_generate("<space>")
        root.update()
        check("play-from-selection", g.sample.playing == expected)
    g.toggle_button.invoke()
    check("playing", g.sample.playing and g.job is not None)
    g.trial_button.invoke()
    root.update()
    trial = g.trial
    layer = trial.surface.layer
    for i in range(len(FACES)):
        g.select(i)
        root.update()
        check("layer", layer.visible and trial.surface.fallback_photo is None, i)
        check("trial-size", trial.size == (trial.root.winfo_width(), trial.root.winfo_height()), i, trial.size)
        check("topmost", trial.root.attributes("-topmost"), i)

    # RasterLayer queues events for Tk. Drain the queue without depending on wall time.
    point = 13 | (16 << 16)
    layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, point)
    layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, point)
    layer.dispatch_events()
    root.update()
    check("click-pause", not g.sample.playing and g.job is None)
    x, y = win_api.window_position(trial.root)
    dx = 13 if x + trial.size[0] + 20 < win_api.work_area(trial.root)[2] else -13
    dy = 18 if y + trial.size[1] + 25 < win_api.work_area(trial.root)[3] else -18
    trial.canvas.event_generate("<ButtonPress-1>", x=30, y=24)
    trial.canvas.event_generate("<ButtonRelease-1>", x=30 + dx, y=24 + dy)
    root.update()
    check("drag", win_api.window_position(trial.root) == (x + dx, y + dy) and not g.sample.playing)
    trial.canvas.event_generate("<Control-MouseWheel>", delta=120)
    root.update()
    check("wheel", g.percent == 225)
    layer.handle_message(layer.hwnd, WM_RBUTTONDOWN, 0, point)
    layer.dispatch_events()
    root.update()
    check("dismiss", g.trial is None and not layer.hwnd)
    with patch.object(win_api, "paint_layered", return_value=False):
        g.toggle_trial()
        root.update()
        check("fallback", g.trial.surface.fallback_photo is not None and not g.trial.surface.layer.visible)
        g.end_trial()
    for i in range(5):
        g.toggle_trial()
        g.select(i)
        root.update()
        g.end_trial()
        root.update()
    check("cleanup", not any(isinstance(w, tk.Toplevel) for w in root.winfo_children()))
    check("no-timer", not root.tk.splitlist(root.tk.call("after", "info")))


if __name__ == "__main__":
    win_api.enable_dpi_awareness()
    check_sample()
    check_frames()
    window = tk.Tk()
    errors: list[BaseException] = []
    window.report_callback_exception = lambda kind, value, tb: errors.append(value.with_traceback(tb))
    gallery = Gallery(window)
    try:
        window.update()
        check_layout(gallery)
        check_trial(gallery)
    finally:
        gallery.close()
    if errors:
        raise errors[0]
    print("PASS", sum(counts.values()), dict(counts))
