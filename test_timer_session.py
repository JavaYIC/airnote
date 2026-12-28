import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_timers import Clock
from timer_session import TimerSession
from timers import TimerService


class ResumeClocks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.clock, self.wall = Clock(), Clock()
        self.settings = {"countdown_seconds": 90, "focus_seconds": 60, "short_break_seconds": 120,
                         "auto_start_break": True, "long_break_enabled": False}
        self.setup_service()

    def setup_service(self):
        self.session = TimerSession(self.directory, wall_clock=self.wall)
        self.service = TimerService(self.settings, clock=self.clock)
        self.session.load(self.service)
        self.p = self.service.clocks["pomodoro"]
        self.c = self.service.clocks["countdown"]

    def test_clean_shutdown_pauses_both_clocks(self):
        self.p.start()
        self.c.start()
        self.clock.advance(12.25)
        self.c.pause()
        self.clock.advance(8)
        self.assertTrue(self.session.save(self.service.checkpoint(closing=True)))
        self.wall.advance(3600)
        self.setup_service()
        self.assertEqual((self.c.seconds_left, self.p.seconds_left), (78, 40))
        self.assertTrue(self.c.started and self.p.started)
        self.assertFalse(self.c.running or self.p.running)
        self.assertEqual(self.service.advance("pomodoro", "toggle"), {})
        self.clock.advance(39.75)
        self.assertEqual(self.service.advance(), {"pomodoro": "focus"})
        self.assertEqual(self.c.seconds_left, 78)

    def test_interruption_catches_up_once_and_keeps_paused_clock(self):
        self.c.start()
        self.c.pause()
        self.p.start()
        self.session.save(self.service.checkpoint())
        self.wall.advance(75)
        self.setup_service()
        self.assertEqual((self.c.seconds_left, self.p.seconds_left), (90, 105))
        self.assertEqual((self.p.phase, self.p.completed_focus, self.p.running), ("short_break", 1, False))
        self.assertEqual(self.service.advance(), {})
        self.wall.advance(900)
        self.setup_service()
        self.assertEqual((self.c.seconds_left, self.p.seconds_left), (90, 105))
        self.assertFalse(self.c.running or self.p.running)

    def test_expired_countdown_and_break_are_not_replayed(self):
        self.c.start()
        self.p.start()
        self.session.save(self.service.checkpoint())
        self.wall.advance(400)
        self.setup_service()
        self.assertEqual((self.c.seconds_left, self.c.started), (0, False))
        self.assertEqual((self.p.phase, self.p.completed_focus, self.p.running), ("focus", 1, False))
        self.assertEqual(self.service.advance(), {})
        self.service.advance("countdown", "toggle")
        self.assertEqual(self.c.seconds_left, 90)

    def test_clock_rollback_never_grants_extra_time(self):
        self.p.start()
        self.clock.advance(10)
        self.session.save(self.service.checkpoint())
        self.wall.advance(-40)
        self.setup_service()
        self.assertEqual(self.p.seconds_left, 50)

    def test_invalid_session_does_not_partially_restore_or_touch_notes(self):
        self.c.start()
        self.p.start()
        data = self.service.checkpoint()
        data["pomodoro"]["remaining"] = float("nan")
        raw = json.dumps({"version": 1, "saved_at": 10, "clocks": data}).encode()
        self.session.path.write_bytes(raw)
        self.setup_service()
        self.assertTrue(self.session.error)
        self.assertFalse(self.c.started or self.p.started)
        self.assertEqual(self.session.path.read_bytes(), raw)
        self.c.start()
        self.assertTrue(self.session.save(self.service.checkpoint()))
        self.assertEqual(next(self.directory.glob("*.bak")).read_bytes(), raw)
        self.assertFalse(self.session.error)
        self.assertFalse((self.directory / "config.json").exists())

    def test_missing_or_boolean_fields_cannot_be_treated_as_seconds(self):
        self.c.start()
        state = self.service.checkpoint()
        for field in ("phase", "remaining", "saved_at"):
            for bad in (None, False, True):
                with self.subTest(field=field, value=bad):
                    data: dict = {"version": 1, "saved_at": 10, "clocks": {"countdown": state["countdown"].copy()}}
                    fields = data if field == "saved_at" else data["clocks"]["countdown"]
                    if bad is None:
                        fields.pop(field)
                    else:
                        fields[field] = bad
                    raw = json.dumps(data).encode()
                    self.session.path.write_bytes(raw)
                    self.setup_service()
                    self.assertTrue(self.session.error)
                    self.assertFalse(self.c.started)
                    self.assertEqual(self.session.path.read_bytes(), raw)

    def test_failed_checkpoint_is_retriable_and_cannot_clobber_an_external_update(self):
        self.c.start()
        self.session.save(self.service.checkpoint())
        before = self.session.path.read_bytes()
        self.c.pause()
        with patch("timer_session.atomic_write", side_effect=OSError("模拟磁盘错误")):
            self.assertFalse(self.session.save(self.service.checkpoint()))
        self.assertEqual(before, self.session.path.read_bytes())
        self.assertTrue(self.session.save(self.service.checkpoint()))
        self.assertFalse(self.session.error)
        self.session.path.write_bytes(b"external")
        self.assertFalse(self.session.save({}))
        self.assertEqual(self.session.path.read_bytes(), b"external")
