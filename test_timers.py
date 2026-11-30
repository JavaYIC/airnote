import unittest

from timers import Timer, format_time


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


if __name__ == "__main__":
    unittest.main()
