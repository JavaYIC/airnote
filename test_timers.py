import unittest

from timers import (
    Timer,
    TimerInputError,
    TimerService,
    format_time,
    parse_timer_fields,
    timer_preferences,
)


class Clock:
    def __init__(self):
        self.now = 50

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TimerTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def test_command_settles_both_expiries_before_applying_a_new_schedule(self):
        for action, running, remaining in (("configure", True, 295), ("reset", False, 600),
                                           ("restart", True, 600), ("toggle", True, 295)):
            with self.subTest(action=action):
                service = TimerService({"countdown_seconds": 1500}, clock=self.clock)
                for timer in service.clocks.values():
                    timer.start()
                self.clock.advance(1505)
                ended = service.advance("pomodoro", action, {"short_break_seconds": 600})
                self.assertEqual(ended, {"countdown": "countdown", "pomodoro": "focus"})
                self.assertEqual(service.advance(), {})
                p = service.clocks["pomodoro"]
                self.assertEqual((p.phase, p.completed_focus, p.running, p.seconds_left),
                                 ("short_break", 1, running, remaining))

    def test_countdown_pauses_resumes_and_finishes_only_once(self):
        timer = Timer("countdown", {"countdown_seconds": 10}, clock=self.clock)
        self.assertTrue(timer.start())
        self.assertFalse(timer.start())
        self.clock.advance(2.25)
        self.assertEqual(timer.seconds_left, 8)
        self.assertTrue(timer.toggle())
        self.clock.advance(3600)
        self.assertEqual(timer.seconds_left, 8)
        self.assertIsNone(timer.tick())
        self.assertTrue(timer.toggle())

        self.clock.advance(7.5)
        self.assertEqual(timer.seconds_left, 1)
        self.assertIsNone(timer.tick())
        self.clock.advance(.25)
        self.assertEqual(timer.tick(), "countdown")
        self.assertEqual(timer.seconds_left, 0)
        self.assertFalse(timer.running)
        self.assertIsNone(timer.tick())
        self.assertTrue(timer.start())
        self.assertEqual(timer.seconds_left, 10)

    def test_pause_at_deadline_does_not_lose_completion(self):
        timer = Timer("countdown", {"countdown_seconds": 2}, clock=self.clock)
        timer.start()
        self.clock.advance(3)
        self.assertTrue(timer.pause())
        self.assertFalse(timer.start())
        self.assertEqual(timer.tick(), "countdown")

    def test_pomodoro_waits_before_each_phase_and_takes_a_long_break_after_four_focuses(self):
        timer = Timer("pomodoro", clock=self.clock)
        self.assertEqual(timer.seconds_left, 25 * 60)
        for focus_count in range(1, 5):
            with self.subTest(focus_count=focus_count):
                timer.start()
                self.clock.advance(3600)
                self.assertEqual(timer.tick(), "focus")
                self.assertEqual(timer.completed_focus, focus_count)
                expected = "short_break" if focus_count < 4 else "long_break"
                minutes = 5 if focus_count < 4 else 15
                self.assertEqual(timer.phase, expected)
                self.assertFalse(timer.running)
                self.clock.advance(3600)
                self.assertIsNone(timer.tick())
                self.assertEqual(timer.seconds_left, minutes * 60)
                timer.start()
                self.clock.advance(minutes * 60)
                self.assertEqual(timer.tick(), expected)
                self.assertEqual(timer.phase, "focus")
                self.assertFalse(timer.running)

    def test_configure_preserves_started_phase_and_reset_uses_latest_settings(self):
        timer = Timer("pomodoro", {"focus_seconds": 20}, clock=self.clock)
        timer.start()
        self.clock.advance(3)
        timer.pause()
        timer.configure({"focus_seconds": 30, "short_break_seconds": 8})
        self.assertEqual(timer.seconds_left, 17)
        timer.start()
        self.clock.advance(17)
        self.assertEqual(timer.tick(), "focus")
        self.assertEqual(timer.seconds_left, 8)
        timer.start()
        self.clock.advance(5)
        timer.reset()
        self.assertEqual(timer.seconds_left, 8)
        self.assertEqual(timer.completed_focus, 1)
        self.assertFalse(timer.running)
        self.assertIsNone(timer.tick())
        timer.configure({"short_break_seconds": 12})
        self.assertEqual(timer.seconds_left, 12)

    def test_one_completion_then_long_break_when_frequency_is_one(self):
        timer = Timer("pomodoro", {"focus_seconds": 1, "long_break_every": 1}, clock=self.clock)
        timer.start()
        self.clock.advance(200)
        self.assertEqual(timer.tick(), "focus")
        self.assertIsNone(timer.tick())
        self.assertEqual(timer.phase, "long_break")

    def test_auto_rest_counts_from_deadline_and_waits_for_the_next_focus(self):
        timer = Timer("pomodoro", timer_preferences({"countdown_seconds": 10}), clock=self.clock)
        timer.configure({"focus_seconds": 60, "short_break_seconds": 120, "long_break_every": 1})
        timer.start()
        self.clock.advance(62.4)
        self.assertEqual(timer.tick(), "focus")
        self.assertEqual((timer.phase, timer.seconds_left, timer.completed_focus), ("short_break", 118, 1))
        self.assertTrue(timer.running)
        timer.pause()
        self.clock.advance(20)
        self.assertIsNone(timer.tick())
        self.assertEqual(timer.seconds_left, 118)
        timer.start()
        self.clock.advance(118)
        self.assertEqual(timer.tick(), "short_break")
        self.assertEqual((timer.phase, timer.started, timer.seconds_left), ("focus", False, 60))
        self.clock.advance(500)
        self.assertIsNone(timer.tick())
        self.assertEqual(timer.completed_focus, 1)

    def test_auto_rest_uses_long_break_and_catches_up_after_sleep(self):
        timer = Timer("pomodoro", {"auto_start_break": True, "long_break_enabled": True,
                                   "long_break_every": 2, "focus_seconds": 60, "short_break_seconds": 30,
                                   "long_break_seconds": 180}, clock=self.clock)
        timer.start()
        self.clock.advance(90)
        self.assertEqual(timer.tick(), "focus")
        self.assertEqual((timer.phase, timer.running, timer.completed_focus), ("focus", False, 1))
        self.assertIsNone(timer.tick())
        timer.start()
        self.clock.advance(60)
        timer.tick()
        self.assertEqual((timer.phase, timer.running, timer.seconds_left), ("long_break", True, 180))
        self.clock.advance(3600)
        self.assertEqual(timer.tick(), "long_break")
        self.assertEqual((timer.phase, timer.running, timer.completed_focus), ("focus", False, 2))

    def test_legacy_and_simple_clocks_have_explicit_schedules(self):
        legacy = Timer("pomodoro", timer_preferences({"focus_seconds": 60, "long_break_every": 1}),
                       clock=self.clock)
        legacy.start()
        self.clock.advance(60)
        legacy.tick()
        self.assertEqual((legacy.phase, legacy.running), ("long_break", False))
        modern = Timer("pomodoro", timer_preferences({}), clock=self.clock)
        self.assertTrue(modern.auto_start_break)
        self.assertFalse(modern.long_break_enabled)
        with self.assertRaises(ValueError):
            modern.configure({"focus_seconds": 120, "long_break_enabled": 1})
        self.assertEqual(modern.seconds_left, 1500)
        self.assertEqual(parse_timer_fields("pomodoro", {"focus_seconds": "45", "short_break_seconds": "8"},
                                            long_break_enabled=False),
                         {"focus_seconds": 2700, "short_break_seconds": 480})

    def test_invalid_settings_leave_the_previous_configuration_available(self):
        timer = Timer("countdown", {"countdown_seconds": 10}, clock=self.clock)
        with self.assertRaises(ValueError):
            timer.configure({"countdown_seconds": 20, "long_break_every": False})
        timer.reset()
        self.assertEqual(timer.seconds_left, 10)

    def test_format_time(self):
        self.assertEqual(format_time(-1), "00:00")
        self.assertEqual(format_time(.1), "00:01")
        self.assertEqual(format_time(61), "01:01")
        self.assertEqual(format_time(3661), "1:01:01")

    def test_editor_limits_and_invalid_field_focus(self):
        self.assertEqual(parse_timer_fields("countdown", {"minutes": "１４４０", "seconds": "0"}),
                         {"countdown_seconds": 86400})
        for minutes, seconds, target in (("1440", "1", "seconds"), ("0", "0", "seconds"),
                                         ("1", "60", "seconds"), ("1_0", "10", "minutes"),
                                         ("-1", "2", "minutes"), ("9" * 5000, "2", "minutes")):
            with self.subTest(target=target), self.assertRaises(TimerInputError) as caught:
                parse_timer_fields("countdown", {"minutes": minutes, "seconds": seconds})
            self.assertEqual(caught.exception.field, target)
        fields = {"focus_seconds": "25", "short_break_seconds": "5", "long_break_seconds": "15",
                  "long_break_every": "4"}
        self.assertEqual(parse_timer_fields("pomodoro", fields)["focus_seconds"], 1500)
        for name in fields:
            with self.subTest(name=name), self.assertRaises(TimerInputError) as caught:
                parse_timer_fields("pomodoro", {**fields, name: "0"})
            self.assertEqual(caught.exception.field, name)


if __name__ == "__main__":
    unittest.main()
