"""Layout regressions that only show up with wrapped or scrolled content."""
import tkinter as tk
import unittest
from itertools import pairwise
from unittest.mock import patch

from PIL import Image

import win_api
from comic_text import draw_comic_text
from overlay import WIDTH, HintList
from preview_ui import window_image
from raster_surface import RasterFrame, RasterSurface
from themes import THEMES, get_theme


class OverlayLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.card = HintList(self.root)
        self.card.pack()

    def tearDown(self):
        self.root.destroy()

    def test_native_preview_preserves_child_color_row_order_and_transparency(self):
        self.card.pack_forget()
        self.root.overrideredirect(True)
        self.root.geometry("120x80+20+40")
        self.root.configure(background="#123456")
        tk.Frame(self.root, background="#b146cc").place(x=10, y=10, width=30, height=20)
        self.root.deiconify()
        self.root.update()
        opaque = window_image(self.root)
        self.assertEqual(opaque.getpixel((22, 18)), (177, 70, 204))
        self.assertEqual(opaque.getpixel((22, 62)), (18, 52, 86))
        self.root.attributes("-transparentcolor", "#123456")
        self.root.update()
        transparent = window_image(self.root)
        self.assertEqual(transparent.getpixel((22, 18)), (177, 70, 204, 255))
        self.assertEqual(transparent.getpixel((22, 62))[3], 0)

    def test_failed_bitmap_selection_frees_drawing_objects_and_allows_tk_fallback(self):
        gdi = win_api.gdi32
        with patch.object(gdi, "SelectObject", return_value=0), \
                patch.object(gdi, "DeleteObject", wraps=gdi.DeleteObject) as delete_bitmap, \
                patch.object(gdi, "DeleteDC", wraps=gdi.DeleteDC) as delete_dc, \
                patch.object(win_api.user32, "UpdateLayeredWindow") as paint:
            self.assertFalse(win_api.paint_layered(None, 0, 0, 1, bytes(4)))
            paint.assert_not_called()
            delete_bitmap.assert_called_once()
            delete_dc.assert_called_once()

    def test_raster_maps_first_frame_and_recovers_without_resizing(self):
        canvas = tk.Canvas(self.root, width=72, height=36)
        canvas.pack()
        surface = RasterSurface(canvas)
        self.root.update_idletasks()
        frame = Image.new("RGBA", (32, 12), "#237876")
        surface.present([RasterFrame(0, 0, frame)])
        self.assertIsNone(surface.job)
        with patch("win_api.paint_layered", return_value=False) as paint:
            self.root.deiconify()
            self.root.update()
            paint.assert_called()
            self.assertIsNotNone(surface.fallback_photo)
            self.assertFalse(surface.layer.visible)
        self.root.withdraw()
        self.root.update()
        self.root.deiconify()
        self.root.update()
        self.assertTrue(surface.layer.visible)
        self.assertIsNone(surface.fallback_photo)
        self.assertEqual(surface.frames[0].frame, frame)

    def test_wrapped_keys_and_descriptions_stay_inside_rows(self):
        height = self.card.render(
            "Ctrl + Shift + Super + Enter | 很长的快捷键说明用于检查换行显示，而且不会与下一行重叠\n"
            "E | 编辑\n\n"
            "一段不含分隔符的普通文本可以独立占满整行，文字较长时也应该正确换行。"
        )
        self.root.update_idletasks()
        items = {self.card.itemcget(item, "text"): self.card.bbox(item)
                 for item in self.card.find_all()}
        for box in items.values():
            self.assertGreaterEqual(box[0], 0)
            self.assertLessEqual(box[2], WIDTH)
            self.assertLessEqual(box[3], height)
        first_key = items["Ctrl + Shift + Super + Enter"]
        first_description = next(box for text, box in items.items() if text.startswith("很长的"))
        next_row = items["E"]
        self.assertLess(first_key[2], first_description[0])
        self.assertLess(max(first_key[3], first_description[3]), next_row[1])

    def test_theme_changes_preserve_content_and_scroll(self):
        content = "\n".join(f"Ctrl + {index} | 快捷键 {index}" for index in range(80))
        self.card.render(content)
        self.root.update_idletasks()
        self.card.yview_moveto(.45)
        before = self.card.yview()[0]
        self.assertGreater(before, .4)
        for theme_id in THEMES:
            theme = get_theme(theme_id)
            self.card.set_theme(theme)
            self.root.update_idletasks()
            self.assertEqual(self.card.text, content)
            self.assertAlmostEqual(self.card.yview()[0], before, delta=.01)
            self.assertEqual(self.card.cget("bg"), theme["panel"])
            for item in self.card.find_all():
                is_key = self.card.itemcget(item, "text").startswith("Ctrl +")
                self.assertEqual(self.card.itemcget(item, "fill"),
                                 theme["accent_ink"] if is_key else theme["text"])

    def test_long_plain_text_is_paged_without_losing_blank_lines_or_visible_height(self):
        content = "\n".join(["目标\n下一步", "很长的中文文本和 English words " * 3] * 20 + [""] * 69 + ["结尾", ""])
        self.card.render(content, plain=True)
        items = self.card.find_withtag("body")
        self.assertGreater(len(items), 1)
        self.assertEqual("\n".join(self.card.itemcget(i, "text") for i in items), content)
        measured = [self.card.bbox(item) for item in items]
        for first, second in pairwise(measured):
            self.assertEqual(first[3], second[1])
        reference = self.card.create_text(16, 14, text=content, anchor="nw", font=self.card.font,
                                          width=WIDTH - 32)
        self.assertEqual(measured[-1][3], self.card.bbox(reference)[3])

    def test_comic_pages_match_native_wrap_and_keep_all_characters(self):
        card = HintList(self.root, transparent=True)
        card.set_text_effect("comic")
        for scale in (.7, 1., 2.):
            card.set_scale(scale, reflow=False)
            value = "首行\n\n" + ("中文📝ABC🙂\t一二三  longword_" * 32) + "\n\n结束"
            card.render(value, plain=True)
            pages = card.comic_pages
            if pages is None:
                self.fail("Expected a paged comic layout")
            joined = "".join(page.text for page in pages.pages)
            self.assertEqual(joined.replace("\n", ""), value.replace("\n", ""))
            item = draw_comic_text(card, 4, 2, text=value, font=card.font, width=WIDTH - 8)
            _, _, right, bottom = card.bbox(item)
            self.assertEqual((pages.right, card.content_height), (right, bottom + 4))
            self.assertEqual(card.text, value)

    def test_long_comic_scroll_paints_nearby_rows_and_releases_previous_pages(self):
        card = HintList(self.root, transparent=True)
        card.pack()
        self.root.deiconify()
        card.set_text_effect("comic")
        card.set_text_color("#ab34cd")
        value = "\n".join(f"键{i} | 内容{i}" for i in range(400))
        for plain in (True, False):
            card.render(value, plain=plain)
            self.root.update()
            geometry = card.fitted_width, card.content_height
            self.assertGreater(card.content_height, card.max_height)
            for fraction, expected, offscreen in ((0, "内容0", "内容399"), (1, "内容399", "内容0"),
                                                  (0, "内容0", "内容399")):
                card.yview_moveto(fraction)
                self.root.update()
                painted = card.find_withtag("comic_text")
                text = "\n".join(card.itemcget(i, "text") for i in painted
                                 if card.itemcget(i, "fill") == "#ab34cd")
                self.assertIn(expected, text)
                self.assertNotIn(offscreen, text)
                self.assertLess(len(painted), 900)
                self.assertEqual((card.fitted_width, card.content_height), geometry)
        card.render("短文", plain=True)
        self.root.update()
        self.assertIsNone(card.comic_pages)
        self.assertEqual({card.itemcget(i, "text") for i in card.find_withtag("comic_text")}, {"短文"})
        card.set_text_effect("plain")
        self.assertFalse(card.find_withtag("comic_text"))


if __name__ == "__main__":
    unittest.main()
