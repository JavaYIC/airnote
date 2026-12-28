"""Import boundaries for the Windows application, independent of the user's desktop."""
import ast
import unittest
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return {name.split(".")[0] for name in names}


class Architecture(unittest.TestCase):
    graph: dict[str, set[str]]

    @classmethod
    def setUpClass(cls):
        cls.graph = {}
        pending = {"app"}
        while pending:
            name = pending.pop()
            modules = imports(ROOT / f"{name}.py")
            cls.graph[name] = modules
            pending.update(m for m in modules if m not in cls.graph and (ROOT / f"{m}.py").is_file())

    def test_application_imports_are_acyclic(self):
        # Include local imports in callbacks, not just imports during startup.
        list(TopologicalSorter(self.graph).static_order())
        for name, modules in self.graph.items():
            with self.subTest(module=name):
                self.assertNotIn("app", modules)
                self.assertFalse(any(m.startswith("test_") for m in modules))

    def test_state_and_persistence_can_run_without_the_desktop(self):
        headless = {"timers", "timer_session", "model", "recovery", "desktop_layout", "wheel_zoom", "themes"}
        self.assertLessEqual(headless, self.graph.keys())
        gui = {"tkinter", "PIL", "ctypes", "winsound", "win_api", "tray"}
        for name in headless:
            with self.subTest(module=name):
                deps = self.graph[name]
                self.assertFalse(deps & gui, deps & gui)
                self.assertLessEqual(deps & self.graph.keys(), headless)
        for name in ("timers", "desktop_layout"):
            with self.subTest(pure=name):
                self.assertFalse(self.graph[name] & {"pathlib", "os", "tempfile", "json", "timer_session"})
