"""Plausibility checks for production reports (app/services/report_checks.py)."""

import unittest

from app.services.report_checks import check_values

NORMS = {
    "gap": {"M2": 0.6},
    "waste": {"M2": 4.7},
    "acetate": {("M2", 7.72, 108): 571.0},
    "paper": {("M2", 7.72, 108): 22.0},
}


def good(**over):
    v = {
        "machine_name": "M2", "po_number": "2612/135", "diameter": 7.72, "length": 108,
        "produced_rods": 2_000_000, "machine_counter": 2_012_000, "machine_efficiency": 85,
        "waste_kg": 9, "total_acetate": 1140, "total_paper": 44,
        "acetate_list": [{"type": "Cerdia", "start": "480", "stop": "60"}],
    }
    v.update(over)
    return v


def codes(v):
    return [c["code"] for c in check_values(v, NORMS)]


class ReportChecksTests(unittest.TestCase):
    def test_normal_report_has_no_warnings(self):
        self.assertEqual(codes(good()), [])

    def test_missing_digit_in_rods(self):
        # 200 000 instead of 2 000 000: counter and output disagree.
        self.assertIn("counter_gap", codes(good(produced_rods=200_000, total_acetate=114, total_paper=4.4, waste_kg=1)))

    def test_counter_far_below_output(self):
        self.assertIn("counter_gap", codes(good(machine_counter=1_800_000)))

    def test_small_negative_gap_is_normal(self):
        self.assertNotIn("counter_gap", codes(good(machine_counter=1_960_000)))

    def test_efficiency_out_of_range(self):
        self.assertIn("efficiency", codes(good(machine_efficiency=120)))
        self.assertIn("efficiency", codes(good(machine_efficiency=8)))

    def test_acetate_off_norm(self):
        self.assertIn("acetate_norm", codes(good(total_acetate=600)))
        self.assertNotIn("acetate_norm", codes(good(total_acetate=1250)))

    def test_unknown_product_has_no_material_norm(self):
        self.assertNotIn("acetate_norm", codes(good(diameter=6.03, total_acetate=1)))

    def test_waste_much_higher(self):
        self.assertIn("waste", codes(good(waste_kg=60)))
        self.assertNotIn("waste", codes(good(waste_kg=20)))

    def test_stop_greater_than_start(self):
        self.assertIn("material_reading", codes(good(acetate_list=[{"type": "x", "start": "60", "stop": "480"}])))

    def test_empty_stop_on_glue_is_fine(self):
        self.assertEqual(codes(good(pva_list=[{"type": "glue", "start": "25", "stop": ""}])), [])

    def test_no_mo(self):
        self.assertIn("no_mo", codes(good(po_number="Unknown")))
        self.assertIn("no_mo", codes(good(po_number=None, mo_number=None)))

    def test_stored_report_reads_materials_json(self):
        v = good(acetate_list=None, materials_json='{"acetate_list": [{"type": "x", "start": "1", "stop": "5"}]}')
        self.assertIn("material_reading", codes(v))

    def test_tiny_output_skips_ratio_rules(self):
        self.assertEqual(codes(good(produced_rods=12_600, machine_counter=50_000, machine_efficiency=5,
                                    total_acetate=32, waste_kg=10)), [])


if __name__ == "__main__":
    unittest.main()
