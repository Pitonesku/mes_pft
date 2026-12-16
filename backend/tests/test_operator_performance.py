"""operator_performance: pure KPI math (compute_facts / aggregate_facts)."""

import unittest
from datetime import datetime, timedelta, timezone

from app.services.operator_performance import (
    DEFAULT_RATED_RODS_PER_MIN,
    aggregate_facts,
    compute_facts,
    effective_rated_speed,
)


def _facts(**kw):
    base = dict(
        duration_min=480.0,
        rated_rods_per_min=None,
        rods_produced=2_000_000,
        input_kg=700.0,
        waste_kg=7.0,
        scrap_by_reason={"STARTUP": 7.0},
        rods_tested=300,
        rods_rejected=6,
        quality_status="PASS",
        parameter_pass_rates={"pd": 0.98, "diameter": 0.96},
        manual_checks_count=6,
        manual_checks_expected=6.0,
        ncr_count=0,
    )
    base.update(kw)
    return compute_facts(**base)


class ComputeFactsTests(unittest.TestCase):
    def test_theoretical_efficiency(self):
        f = _facts()
        self.assertEqual(f["rated_rods_per_min"], DEFAULT_RATED_RODS_PER_MIN)
        self.assertEqual(f["rods_expected"], 480 * DEFAULT_RATED_RODS_PER_MIN)
        self.assertAlmostEqual(
            f["efficiency_pct"],
            2_000_000 / (480 * DEFAULT_RATED_RODS_PER_MIN) * 100, places=2)

    def test_per_machine_rated_speed(self):
        self.assertEqual(effective_rated_speed(5000), 5000)
        self.assertEqual(effective_rated_speed(None), DEFAULT_RATED_RODS_PER_MIN)
        self.assertEqual(effective_rated_speed(0), DEFAULT_RATED_RODS_PER_MIN)

    def test_waste_rates(self):
        f = _facts(waste_kg=10.0, input_kg=500.0, rods_produced=2_000_000)
        self.assertAlmostEqual(f["waste_rate_pct"], 2.0, places=3)
        self.assertAlmostEqual(f["waste_per_million"], 5.0, places=2)

    def test_reject_rate(self):
        f = _facts(rods_tested=400, rods_rejected=8)
        self.assertAlmostEqual(f["reject_rate_pct"], 2.0, places=3)

    def test_quality_compliance_is_mean_of_pass_rates(self):
        f = _facts(parameter_pass_rates={"pd": 0.98, "diameter": 0.94, "hardness": 0.90})
        self.assertAlmostEqual(f["quality_compliance_pct"], 94.0, places=2)

    def test_adherence_is_capped_at_100(self):
        f = _facts(manual_checks_count=99, manual_checks_expected=6.0)
        self.assertEqual(f["manual_adherence_pct"], 100.0)

    def test_missing_inputs_yield_none(self):
        f = _facts(input_kg=None, waste_kg=None, rods_tested=None,
                   parameter_pass_rates={}, duration_min=None,
                   manual_checks_expected=None)
        self.assertIsNone(f["efficiency_pct"])
        self.assertIsNone(f["waste_rate_pct"])
        self.assertIsNone(f["quality_compliance_pct"])
        self.assertIsNone(f["manual_adherence_pct"])


class AggregateFactsTests(unittest.TestCase):
    def _row(self, rods, waste, tested, rejected, pass_rates):
        return {
            "duration_min": 480.0, "rods_produced": rods,
            "rods_expected": 480 * DEFAULT_RATED_RODS_PER_MIN,
            "input_kg": 700.0, "waste_kg": waste,
            "scrap_by_reason": {"STARTUP": waste},
            "rods_tested": tested, "rods_rejected": rejected,
            "quality_status": "PASS", "parameter_pass_rates": pass_rates,
            "manual_checks_count": 6, "manual_checks_expected": 6.0,
            "ncr_count": 1,
        }

    def test_rates_are_rederived_from_sums(self):
        rods_each = 480 * DEFAULT_RATED_RODS_PER_MIN  # 100% theoretical each
        rows = [
            self._row(rods_each, 5.0, 200, 4, {"pd": 0.98}),
            self._row(rods_each, 5.0, 200, 4, {"pd": 0.90}),
        ]
        totals = aggregate_facts(rows)
        self.assertEqual(totals["runs"], 2)
        self.assertEqual(totals["rods_produced"], rods_each * 2)
        self.assertAlmostEqual(totals["efficiency_pct"], 100.0, places=2)
        self.assertAlmostEqual(totals["waste_kg"], 10.0, places=3)
        self.assertAlmostEqual(totals["reject_rate_pct"], 2.0, places=3)
        self.assertAlmostEqual(totals["quality_compliance_pct"], 94.0, places=2)
        self.assertEqual(totals["ncr_count"], 2)
        self.assertEqual(totals["scrap_by_reason"]["STARTUP"], 10.0)

    def test_worst_status_wins(self):
        rows = [
            self._row(1_000_000, 5.0, 200, 4, {"pd": 0.98}),
            dict(self._row(1_000_000, 5.0, 200, 4, {"pd": 0.98}),
                 quality_status="FAIL"),
        ]
        self.assertEqual(aggregate_facts(rows)["quality_status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
