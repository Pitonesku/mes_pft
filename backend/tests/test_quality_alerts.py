"""Quality watcher rules (pure) and one DB pass with a fake Telegram sender."""

import unittest
from datetime import datetime, timedelta, timezone

from app import models
from app.services import quality_alerts as qa
from tests.db_support import DbTestCase

T0 = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
SPEC = {"diameter": (7.72, 7.78, 7.75)}
USUAL = {"diameter": 0.011}


def sample(minute, values):
    return (T0 + timedelta(minutes=minute), {"diameter": list(values)})


def normal(minute, center=7.75):
    return sample(minute, [center + d for d in (-0.01, 0.0, 0.01, -0.005, 0.005) * 6])


class RuleTests(unittest.TestCase):
    def conds(self, samples, now_min=None, in_use=True, mismatch=0):
        now = T0 + timedelta(minutes=now_min if now_min is not None else samples[-1][0].minute + 1)
        return qa.run_conditions(samples, SPEC, USUAL, T0, now, in_use, mismatch)

    def test_normal_production_is_quiet(self):
        self.assertEqual(self.conds([normal(m) for m in range(0, 200, 10)], now_min=200), {})

    def test_wrong_spec_fires_far_at_once(self):
        c = self.conds([sample(1, [6.55] * 30)])
        self.assertIn(("FAR", "diameter"), c)

    def test_drift_needs_consecutive_samples_after_warmup(self):
        s = [normal(m) for m in range(0, 30, 10)] + [normal(m, 7.785) for m in (30, 40)]
        self.assertNotIn(("DRIFT", "diameter"), self.conds(s))  # one bad window is not enough
        s += [normal(m, 7.785) for m in (50, 60, 70, 80)]
        self.assertIn(("DRIFT", "diameter"), self.conds(s))

    def test_drift_ignored_during_warmup(self):
        s = [normal(m, 7.78) for m in (1, 5, 10, 15)]
        self.assertNotIn(("DRIFT", "diameter"), self.conds(s))

    def test_spread_compares_with_usual_sd(self):
        wide = lambda m: sample(m, [7.75 + d for d in (-0.04, 0.04, -0.03, 0.03, 0.0) * 6])  # noqa: E731
        s = [wide(m) for m in (30, 40, 50, 60)]
        self.assertIn(("SPREAD", "diameter"), self.conds(s))

    def test_gap_only_when_station_in_use(self):
        s = [normal(0)]
        self.assertIn(("GAP", "-"), self.conds(s, now_min=125))
        self.assertNotIn(("GAP", "-"), self.conds(s, now_min=100))
        self.assertNotIn(("GAP", "-"), self.conds(s, now_min=125, in_use=False))

    def test_mismatch(self):
        self.assertIn(("MISMATCH", "-"), self.conds([normal(0)], mismatch=2))

    def test_messages_render(self):
        c = self.conds([sample(1, [6.55] * 30)])
        text = qa.format_alert("FAR", "diameter", c[("FAR", "diameter")], "M2 · 2612/134")
        self.assertIn("far out of spec", text)
        self.assertIn("7.720-7.780", text)


class TickTests(DbTestCase):
    def test_fire_once_then_resolve(self):
        sent = []
        sender = lambda chat, msg: sent.append((chat, msg))  # noqa: E731
        qa.save_settings(self.db, enabled=True, mode="live", chat_id=-100123)
        shift = self.make_shift()
        run = models.ProductionRun(shift_id=shift.id, seq=1, po_id=self.po_a.id, mo_ref="ZZ/QA",
                                   machine_id=self.m1.id, started_at=T0, status="OPEN")
        self.db.add(run)
        self.db.flush()
        qa._spec_cache[run.id] = SPEC
        smp = models.QualitySample(shift_id=shift.id, run_id=run.id, machine_id=self.m1.id,
                                   link_status="LINKED", kind="PRODUCTION", produced_at=T0 + timedelta(minutes=1),
                                   file_sha256="qa-test-1", is_triacetin=False)
        self.db.add(smp)
        self.db.flush()
        for i in range(30):
            self.db.add(models.QualityMeasurement(sample_id=smp.id, shift_id=shift.id, run_id=run.id,
                                                  machine_id=self.m1.id, measured_at=smp.produced_at,
                                                  rod_no=i + 1, diameter=6.55))
        self.db.flush()
        self.db.commit = self.db.flush  # stay inside the rolled-back test transaction
        now = T0 + timedelta(minutes=5)
        stats = qa.tick(self.db, now=now, sender=sender)
        self.assertEqual(stats["fired"], 1)
        self.assertEqual(sent[0][0], "-100123")
        self.assertIn("far out of spec", sent[0][1])
        # Same condition on the next pass: nothing new.
        self.assertEqual(qa.tick(self.db, now=now + timedelta(minutes=2), sender=sender)["fired"], 0)
        # The bad sample is gone (relinked): the alert resolves with a message.
        smp.run_id = None
        for m in self.db.query(models.QualityMeasurement).filter_by(sample_id=smp.id):
            m.run_id = None
        self.db.flush()
        stats = qa.tick(self.db, now=now + timedelta(minutes=4), sender=sender)
        self.assertEqual(stats["resolved"], 1)
        self.assertIn("back to normal", sent[-1][1])

    def test_disabled_does_nothing(self):
        qa.save_settings(self.db, enabled=False)
        self.assertEqual(qa.tick(self.db, sender=lambda c, m: None)["fired"], 0)


if __name__ == "__main__":
    unittest.main()
