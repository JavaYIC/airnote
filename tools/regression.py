"""Deterministic layout, window lifetime and rendering checks using real Tk windows."""
import ctypes
import gc
import statistics
import time
import weakref
from collections import Counter
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from unittest.mock import patch

import test_appearance
import test_workflows
from desktop_layout import Builtin
from model import new_text_block
from overlay import AnimationBudget

DPI = (96, 120, 144, 168, 192)
CYCLES = 100
SCROLL_LIMIT_MS = 50
ANIMATED = ("ascii", "glitch", "wave", "tech", "jelly")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


@contextmanager
def fixture(case):
    # Reuse the same fixtures outside TestCase.run and propagate all cleanup errors.
    with ExitStack() as stack, patch.object(case, "addCleanup", side_effect=stack.callback):
        case.setUp()
        yield case


@contextmanager
def desktop(*, dpi=96, **options):
    with fixture(test_workflows.DesktopFlows()) as case:
        case.root.tk.call("tk", "scaling", dpi / 72)
        h = case.start(**options)
        yield h, case


def check_layout():
    results = {}
    for dpi in DPI:
        # Exercise actual controls under each scaling factor, not just a size formula.
        case = test_appearance.AppearanceTests("test_minimum_settings_size_keeps_actions_visible_and_fonts_readable")
        with fixture(case):
            case.root.tk.call("tk", "scaling", dpi / 72)
            case.test_minimum_settings_size_keeps_actions_visible_and_fonts_readable()
        with desktop(dpi=dpi, mode="fixed", fallback="长内容 Aa" * 50) as (h, t):
            h.desktop.add("countdown")
            h.desktop.add("pomodoro")
            h.blocks.open_manager()
            page = h.blocks.manager
            window = page.window
            for width, height in ((548, 430), (816, 494)):
                window.geometry(f"{width}x{height}")
                t.root.update()
                page.select(Builtin("pomodoro"))
                t.root.update()
                for button in (page.add_button, page.global_button, page.visible_button, page.edit_button,
                               page.remove_button, page.run_button, page.size_button, page.opacity_button,
                               page.pin_button, window.save_button):
                    check(button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth()
                          and button.winfo_height() >= button.winfo_reqheight(), (dpi, width, button.cget("text")))
                check(page.listing.winfo_height() >= 34, "List has no full visible row")
                check("…" in page.listing.item("0", "text"), "Long title must be bounded")
            window.close()
            for kind in ("countdown", "pomodoro"):
                h.begin_edit(kind=kind)
                t.root.update()
                check(h.editing and h.timer_save.winfo_viewable(), (dpi, kind, "missing save button"))
                for widget in (h.timer_save, h.timer_cancel, h.timer_first_field):
                    x, y = widget.winfo_rootx() - h.root.winfo_rootx(), widget.winfo_rooty() - h.root.winfo_rooty()
                    check(0 <= x <= h.root.winfo_width() - widget.winfo_width()
                          and 0 <= y <= h.root.winfo_height() - widget.winfo_height(),
                          (dpi, kind, widget, x, y, h.root.winfo_geometry()))
                h.finish_edit()
                t.root.update()
            results[dpi] = True
            print(f"{dpi} DPI: settings, component list and editors passed", flush=True)
    return results


def resources(root):
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    count = ctypes.windll.user32.GetGuiResources
    count.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    call = root.tk.call
    gc.collect()
    return {
        "images": len(call("image", "names")),
        "commands": len(call("info", "commands")),
        "variables": sum(str(k).startswith("PY_VAR") for k in call("info", "globals")),
        "scheduled": len(call("after", "info")),
        "gdi": count(process(), 0),
        "user": count(process(), 1),
    }


def window_cycle(h, case, refs, index):
    started = time.perf_counter()
    window = case.settings()
    elapsed = (time.perf_counter() - started) * 1000
    window.show_components()
    case.root.update()
    refs.extend((weakref.ref(window), weakref.ref(window.components)))
    if index % 10 == 0:
        window.notebook.select(window.appearance_page)
        case.root.update()
        window.notebook.select(window.bindings_page)
        window.add_binding()
        case.root.update()
        picker = next(x for x in test_workflows.descendants(window) if isinstance(x, test_workflows.ApplicationPicker))
        variable = picker.variable
        picker.dialog.destroy()
        check(not variable.trace_info(), "Binding dialog left a Tcl trace")
    window.close()
    check(h.settings is None and h.blocks.manager is None, "A closed manager remains registered")
    case.root.update()
    return elapsed


def check_lifetime():
    with desktop(mode="fixed", fallback="工作台") as (h, case):
        h.desktop.add("countdown")
        h.desktop.add("pomodoro")
        refs: list[weakref.ReferenceType] = []
        for i in range(3):
            window_cycle(h, case, refs, i)
        before = resources(case.root)
        times = []
        for i in range(CYCLES):
            times.append(window_cycle(h, case, refs, i))
            if (i + 1) % 25 == 0:
                gc.collect()
                retained = sum(ref() is not None for ref in refs)
                check(retained == 0, f"{retained} windows or component pages retained at cycle {i + 1}")
                print(f"Settings cycles: {i + 1}, no retained windows", flush=True)
        after = resources(case.root)
        for key, slack in (("images", 0), ("commands", 2), ("variables", 0), ("scheduled", 1),
                           ("gdi", 8), ("user", 8)):
            check(after[key] <= before[key] + slack, (key, "resource growth", before, after))
        return {"cycles": CYCLES, "before": before, "after": after, "retained": 0,
                "open_median_ms": round(statistics.median(times), 2)}


def check_comic(mode):
    document = "\n".join(f"例{i} | This is a short sample" for i in range(400))
    with desktop(mode=mode, fallback=document, text_effect="comic") as (h, case):
        canvas = h.content
        times = []
        for _ in range(13):
            start = time.perf_counter()
            canvas.event_generate("<MouseWheel>", delta=-120)
            case.root.update_idletasks()
            times.append((time.perf_counter() - start) * 1000)
        check(canvas.yview()[0] > 0, "Mouse wheel did not scroll the document")
        canvas.yview_moveto(1)
        case.root.update_idletasks()
        items = canvas.find_withtag("comic_text")
        check(any("399" in canvas.itemcget(i, "text") for i in items), "Missing last comic row")
        # Each page uses a stack of shadow items, eight outline strokes and one fill.
        pages = canvas.comic_pages
        check(len(items) == len(pages.painted) * (pages.depth + 9), "Stale comic layers retained")
        near = canvas.canvasy(0) - pages.MARGIN - pages.step - pages.stroke - pages.depth
        check(all(pages.tops[i] >= near for i in pages.painted), "Offscreen pages retained")
        check(len(pages.painted) < min(200, len(pages.pages)), "Full document redrawn")
        result = {"median_ms": round(statistics.median(times), 2), "max_ms": round(max(times), 2),
                  "visible_pages": len(pages.painted), "canvas_items": len(items)}
        print(f"{mode} comic: {result}", flush=True)
        check(statistics.median(times) < SCROLL_LIMIT_MS, f"{mode} scrolling exceeded {SCROLL_LIMIT_MS} ms")
        return result


def check_animation_budget():
    blocks = {key: {**new_text_block("Note"), "text_effect": key} for key in ANIMATED}
    with desktop(fallback="Note", text_effect="wave", text_blocks=blocks) as (h, case):
        counts: Counter[int] = Counter()
        canvases = [h.content, *(x.content for x in h.blocks.windows.values())]
        for index, canvas in enumerate(canvases):
            def schedule(ms, fn, original=canvas.schedule_frame, i=index):
                counts[i] += 1
                return original(ms, fn)
            canvas.schedule_frame = schedule
        case.animations.return_value = True
        h.next_motion_check = 0
        h.poll()
        case.root.update()

        def sample(ms):
            counts.clear()
            begin = time.perf_counter()
            case.root.after(ms, case.root.quit)
            case.root.mainloop()
            elapsed = time.perf_counter() - begin
            return round(sum(counts.values()) / elapsed, 2)

        playing = sample(1500)
        check(0 < playing <= AnimationBudget.FRAMES_PER_SECOND + len(canvases), ("Frame budget", playing))
        h.toggle_hidden()
        case.root.update()
        hidden = sample(400)
        check(hidden == 0 and not h.content.frame_budget.active, "Hidden canvases kept scheduling frames")
        h.toggle_hidden()
        case.root.update()
        resumed = sample(800)
        check(resumed > 0, "Unhidden effects did not resume")
        return {"playing_fps": playing, "hidden_fps": hidden, "resumed_fps": resumed}


def check_desktop():
    result = {"dpi": check_layout(), "lifetime": check_lifetime(),
              "animations": check_animation_budget(), "comic": {k: check_comic(k) for k in ("fixed", "application")}}
    print(result, flush=True)
    return result
