"""Run without the model SDK or a database."""

from collections import deque
from unittest import TestCase
from unittest.mock import patch

from app import chat_metrics as metrics


class TestChatMetrics(TestCase):
    def setUp(self):
        self.now = 0.0
        for target, value in (
            ("monotonic", lambda: self.now),
            ("_samples", deque(maxlen=metrics._MAX_SAMPLES)),
        ):
            scoped = patch.object(metrics, target, value)
            scoped.start()
            self.addCleanup(scoped.stop)

    def test_percentiles_only_include_observed_stages_of_completed_turns(self):
        for ms in range(1, 21):
            turn = metrics.ChatTiming(buffered=False, outcome="completed")
            self.now += ms / 1000
            turn.first_answer_ms = turn.elapsed_ms()
            turn.record()
        metrics.ChatTiming(outcome="completed", first_answer_ms=410).record()
        metrics.ChatTiming(outcome="failed", first_answer_ms=900).record()
        metrics.ChatTiming().record()

        report = metrics.chat_metrics()
        self.assertEqual(report["stream"]["completed"], 20)
        self.assertEqual(report["stream"]["firstAnswer"], {"samples": 20, "p50Ms": 10, "p95Ms": 19})
        self.assertEqual(report["buffered"]["firstAnswer"], {"samples": 1, "p50Ms": 410, "p95Ms": 410})
        self.assertEqual(report["buffered"]["firstModelText"], {"samples": 0, "p50Ms": None, "p95Ms": None})
        self.assertEqual((report["failed"], report["cancelled"]), (1, 1))

    def test_bounds_and_expires_the_window_without_new_requests(self):
        metrics.ChatTiming(outcome="failed").record()
        for _ in range(metrics._MAX_SAMPLES):
            metrics.ChatTiming().record()
        self.assertEqual(metrics.chat_metrics()["failed"], 0)
        self.assertEqual(metrics.chat_metrics()["cancelled"], metrics._MAX_SAMPLES)
        self.now += metrics._WINDOW_SECONDS
        self.assertEqual(metrics.chat_metrics()["cancelled"], 0)
        self.assertEqual(len(metrics._samples), 0)
