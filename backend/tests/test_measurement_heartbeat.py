"""measurement_heartbeat.evaluate_heartbeat: pure rules for the tablet alarm."""

import unittest
from datetime import datetime, timedelta, timezone

from app.services.measurement_heartbeat import (
    STATUS_MISMATCH,
    STATUS_NO_SHIFT,
    STATUS_OK,
    STATUS_STALE,
    evaluate_heartbeat,
    is_test_mo,
)

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


def _eval(**kw):
    base = dict(
        now=NOW,
        open_mo="2610/108",
        last_measurement_at=NOW - timedelta(minutes=5),
        mismatch_count_recent=0,
        staleness_minutes=30,
        mismatch_enabled=True,
        run_started_at=NOW - timedelta(hours=2),
    )
    base.update(kw)
    return evaluate_heartbeat(**base)


class EvaluateHeartbeatTests(unittest.TestCase):
    def test_no_open_order_is_no_shift(self):
        self.assertEqual(_eval(open_mo=None), STATUS_NO_SHIFT)
        self.assertEqual(_eval(open_mo=""), STATUS_NO_SHIFT)

    def test_fresh_measurements_are_ok(self):
        self.assertEqual(_eval(last_measurement_at=NOW - timedelta(minutes=5)), STATUS_OK)

    def test_stale_fires_after_interval(self):
        self.assertEqual(
            _eval(last_measurement_at=NOW - timedelta(minutes=31)), STATUS_STALE)

    def test_stale_fires_with_no_measurements_at_all(self):
        self.assertEqual(_eval(last_measurement_at=None), STATUS_STALE)

    def test_stale_is_opt_in(self):
        self.assertEqual(
            _eval(staleness_minutes=None, last_measurement_at=None), STATUS_OK)
        self.assertEqual(
            _eval(staleness_minutes=0, last_measurement_at=None), STATUS_OK)

    def test_stale_respects_grace_period_after_run_start(self):
        self.assertEqual(
            _eval(run_started_at=NOW - timedelta(minutes=10), last_measurement_at=None),
            STATUS_OK)
        self.assertEqual(
            _eval(run_started_at=NOW - timedelta(minutes=31), last_measurement_at=None),
            STATUS_STALE)

    def test_mismatch_beats_stale(self):
        # Measurements ARE arriving (wrong MO) -> the stale message would mislead.
        self.assertEqual(
            _eval(last_measurement_at=NOW - timedelta(minutes=2),
                  mismatch_count_recent=3),
            STATUS_MISMATCH)

    def test_mismatch_can_be_disabled_per_machine(self):
        self.assertEqual(
            _eval(mismatch_enabled=False, mismatch_count_recent=3), STATUS_OK)

    def test_mismatch_is_default_on_even_without_staleness_setting(self):
        self.assertEqual(
            _eval(staleness_minutes=None, mismatch_count_recent=1), STATUS_MISMATCH)

    def test_test_orders_suppress_the_mismatch_alarm(self):
        self.assertEqual(
            _eval(open_mo="J103 NWA test to FC6", mismatch_count_recent=5), STATUS_OK)

    def test_is_test_mo(self):
        self.assertTrue(is_test_mo("J103 NWA test to FC6"))
        self.assertTrue(is_test_mo("j101"))
        self.assertFalse(is_test_mo("2610/108"))
        self.assertFalse(is_test_mo(None))
        self.assertFalse(is_test_mo("  "))


if __name__ == "__main__":
    unittest.main()
