"""Plausibility checks stored on reports and re-run before Approve."""

import unittest

from app import legacy_routes
from tests.db_support import DbTestCase


class ReportChecksDbTests(DbTestCase):
    def test_checks_endpoint_rechecks_current_values(self):
        shift = self.make_shift()
        rep = self.make_report(shift, self.po_a, produced_rods=2_000_000, machine_counter=2_010_000,
                               machine_efficiency=85)
        res = legacy_routes.report_checks_now(rep.id, current_user=self.user, db=self.db)
        self.assertEqual([c["code"] for c in res["checks"]], [])

        # A later edit breaks the numbers: the re-check before Approve sees it.
        rep.produced_rods = 200_000
        res = legacy_routes.report_checks_now(rep.id, current_user=self.user, db=self.db)
        self.assertIn("counter_gap", [c["code"] for c in res["checks"]])
        self.assertIsNotNone(rep.plausibility_checks)

    def test_clean_report_clears_old_warnings(self):
        shift = self.make_shift()
        rep = self.make_report(shift, self.po_a, produced_rods=200_000, machine_counter=2_010_000,
                               machine_efficiency=85, checks_acknowledged=True)
        legacy_routes._apply_report_checks(self.db, rep)
        self.assertIsNotNone(rep.plausibility_checks)
        rep.produced_rods = 2_000_000
        legacy_routes._apply_report_checks(self.db, rep)
        self.assertIsNone(rep.plausibility_checks)
        self.assertIsNone(rep.checks_acknowledged)


if __name__ == "__main__":
    unittest.main()
