"""Report MO number from the tablet payload (regression, 2026-12-17).

Tablets send ``po_number``; ReportBase also carries ``mo_number=None``. Passing
both to ProductionReport(**payload) let the None overwrite the MO, so since
2026-11-02 reports without a resolved run were saved with no MO and the
manager retyped it (23 of 32 corrected reports in Nov-Dec 2026)."""

import unittest

from app import legacy_routes, models


class ReportMoNumberTests(unittest.TestCase):
    def _build(self, payload):
        p = dict(payload)
        legacy_routes._normalize_report_mo_number(p)
        return p, models.ProductionReport(**p)

    def test_legacy_po_number_survives_none_mo_number(self):
        p, report = self._build({"po_number": "2612/135", "mo_number": None})
        self.assertNotIn("po_number", p)
        self.assertEqual(report.mo_number, "2612/135")

    def test_mo_number_wins_when_both_given(self):
        _, report = self._build({"po_number": "OLD", "mo_number": "2612/136"})
        self.assertEqual(report.mo_number, "2612/136")

    def test_unknown_and_blank_become_none(self):
        for raw in ("Unknown", "  ", "", None):
            _, report = self._build({"po_number": raw, "mo_number": None})
            self.assertIsNone(report.mo_number, raw)

    def test_value_is_stripped(self):
        _, report = self._build({"po_number": " 2612/135 "})
        self.assertEqual(report.mo_number, "2612/135")


if __name__ == "__main__":
    unittest.main()
