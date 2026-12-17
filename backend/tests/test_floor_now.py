"""'Floor now' cards (services/floor_now) against the real schema."""

import unittest
from types import SimpleNamespace

from app import models
from app.services import floor_now as fn
from app.services import shift_lifecycle as lc
from tests.db_support import DbTestCase


class ProductLabelTests(unittest.TestCase):
    def test_label(self):
        po = SimpleNamespace(diameter=7.75, length=108, pd=375)
        self.assertEqual(fn.product_label(po), "7.75 x 108 mm, PD 375")
        self.assertIsNone(fn.product_label(None))


class FloorNowTests(DbTestCase):
    def setUp(self):
        super().setUp()
        for m in (self.m1, self.m2):
            m.is_combiner = False
            m.auto_measurement_alarm_minutes = None
            m.reminder_interval_minutes = 30
        self.db.flush()

    def _card(self, machine):
        return next(c for c in fn.floor_now(self.db)["machines"] if c["machine_id"] == machine.id)

    def test_free_machine(self):
        self.assertEqual(self._card(self.m2)["state"], "free")

    def test_open_shift_card(self):
        s = self.make_shift(self.m1)
        lc.start_first_run(self.db, s, self.po_a)
        card = self._card(self.m1)
        self.assertEqual(card["shift_id"], s.id)
        self.assertEqual(card["operator"], self.user.username)
        self.assertEqual(card["mo_ref"], self.po_a.mo_number)
        self.assertIn(card["state"], ("working", "idle"))
        self.assertGreaterEqual(card["minutes_open"], 59)
        # One hour open, no manual check, interval 30 min.
        self.assertTrue(any(a.startswith("Manual QC overdue") for a in card["alarms"]))

    def test_shift_without_mo_is_flagged(self):
        lc.start_first_run(self.db, self.make_shift(self.m1), None)
        self.assertIn("No MO selected", self._card(self.m1)["alarms"])

    def test_detail_and_telegram_text(self):
        s = self.make_shift(self.m1)
        lc.start_first_run(self.db, s, self.po_a)
        detail = fn.machine_detail(self.db, self.m1.id)
        self.assertEqual(detail["runs"][0]["mo_ref"], self.po_a.mo_number)
        self.assertEqual(detail["checks"], [])
        text = fn.telegram_text(self.db)
        self.assertIn("Floor now", text)
        self.assertIn(self.m1.name, text)
        self.assertIn(self.po_a.mo_number, text)
