"""Report-less runs must not block a shift, and one report is posted only once."""

import unittest
from datetime import timedelta

from app.services.odoo import outbound
from app.services import shift_lifecycle as lc
from app import models
from tests.db_support import DbTestCase


class RunReportResolutionTests(DbTestCase):
    def _run(self, shift, seq, minutes, mo, report_id=None, offset=0):
        start = lc.utcnow() - timedelta(hours=5) + timedelta(minutes=offset)
        run = models.ProductionRun(
            shift_id=shift.id, seq=seq, po_id=self.po_a.id, mo_ref=mo, machine_id=self.m1.id,
            started_at=start, ended_at=start + timedelta(minutes=minutes), status="CLOSED",
            report_id=report_id)
        self.db.add(run)
        self.db.flush()
        return run

    def _shift(self):
        shift = self.make_shift()
        shift.started_at = lc.utcnow() - timedelta(hours=6)
        shift.ended_at = lc.utcnow()
        return shift

    def test_short_toggle_run_is_nothing_to_post(self):
        shift = self._shift()
        run = self._run(shift, 1, 2, "ZZ/TOGGLE")
        with self.assertRaises(outbound.NothingToPost):
            outbound._verified_reports(self.db, run)

    def test_long_run_without_report_still_waits(self):
        shift = self._shift()
        run = self._run(shift, 1, 120, "ZZ/LONG")
        with self.assertRaises(outbound.AwaitingVerification):
            outbound._verified_reports(self.db, run)

    def test_report_owned_by_sibling_is_not_posted_twice(self):
        shift = self._shift()
        mo = self.po_a.mo_number
        rep = self.make_report(shift, self.po_a, produced_rods=500_000, verification_status="approved")
        rep.submitted_at_utc = lc.utcnow() - timedelta(minutes=30)
        main = self._run(shift, 2, 180, mo, report_id=rep.id, offset=60)
        rep.run_id = main.id
        other = self._run(shift, 1, 45, mo)  # same MO, long enough, no own report
        self.db.flush()
        self.assertEqual(outbound.verified_produced_rods(self.db, main), 500_000)
        with self.assertRaises(outbound.NothingToPost):
            outbound._verified_reports(self.db, other)


if __name__ == "__main__":
    unittest.main()
