"""Layout regressions that only show up with wrapped or scrolled content."""
import tkinter as tk
import unittest
from itertools import pairwise

from overlay import WIDTH, HintList
from themes import THEMES, get_theme


class OverlayLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.card = HintList(self.root)
        self.card.pack()

    def tearDown(self):
        self.root.destroy()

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


if __name__ == "__main__":
    unittest.main()
