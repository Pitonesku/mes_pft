"""Combined filters: base rods reported in whole boxes (owner decision 2026-12-16).

Run from backend/:
    python -m unittest tests.test_base_rods -v
"""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

from app.services.odoo import client as odoo_client
from app.services.odoo import consumption, inbound
from app import legacy_routes


def report_with(materials):
    return SimpleNamespace(materials_json=json.dumps(materials))


class ParseBaseRodConsumptionTests(unittest.TestCase):
    def test_base_rods_are_counted_in_boxes(self):
        items = consumption.parse_report_consumption(report_with({
            "base_rod_list": [
                {"type": "7.65*80 310PD 0Cu Base rod", "batch": "L-0412", "boxes": 10, "used": 10},
                {"type": "7.65*80 310PD 0Cu Base rod", "batch": "L-0415", "boxes": 4, "used": 4},
            ],
            "paper_list": [{"type": "Delfort 27mm/6000m", "batch": "P1", "used": 2.0}],
        }))
        base = [i for i in items if i["category"] == "base_rod"]
        self.assertEqual(len(base), 2)
        self.assertTrue(all(i["unit"] == "box" for i in base))
        self.assertEqual([i["used"] for i in base], [10.0, 4.0])

    def test_aggregate_sums_boxes_of_one_type_over_batches(self):
        reports = [report_with({"base_rod_list": [
            {"type": "7.64*84 NWA Filter rod", "batch": "A", "boxes": 10},
            {"type": "7.64*84 NWA Filter rod", "batch": "B", "boxes": 10},
        ]})]
        agg = consumption.aggregate_consumption(reports)
        self.assertEqual(len(agg), 1)
        self.assertEqual(agg[0]["used"], 20.0)
        self.assertEqual(agg[0]["unit"], "box")


class BaseRodWriteBackTests(unittest.TestCase):
    def _client(self, moves, rods_per_box=4800):
        c = odoo_client.OdooClient.__new__(odoo_client.OdooClient)
        c.search_read = mock.Mock(return_value=moves)
        c.read = mock.Mock()
        c._product_tracking = mock.Mock(return_value="none")
        c.uom_category_name = mock.Mock(return_value="Unit")
        c._uom_rounding = mock.Mock(return_value=0.001)
        c.resolve_uom_ratio = mock.Mock(return_value=1000.0)  # 1000pcs
        c.rods_per_box = mock.Mock(return_value=rods_per_box)
        return c

    def _move(self, mid, pid, name):
        return {"id": mid, "product_id": [pid, name], "product_uom": [9, "1000pcs"],
                "product_uom_qty": 600.0, "quantity": 0.0, "state": "assigned",
                "bom_line_id": [mid, name]}

    def test_boxes_become_rods_in_move_uom(self):
        c = self._client([self._move(11, 1544, "7.65*80 310PD 0Cu Base rod")])
        items = [{"category": "base_rod", "type_name": "7.65*80 310PD 0Cu Base rod", "used": 100.0, "unit": "box"}]
        plan = c.plan_consumption(1, items)
        self.assertEqual(plan["skipped"], [])
        # 100 boxes x 4800 rods = 480 000 rods = 480 x 1000pcs
        self.assertEqual(plan["actions"][0]["qty"], 480.0)
        c.rods_per_box.assert_called_with(1544)

    def test_exact_name_wins_over_substring(self):
        moves = [self._move(11, 1, "7.65*120 465PD 0Cu Base rod"),
                 self._move(12, 2, "7.65*80 310PD 0Cu Base rod")]
        c = self._client(moves)
        items = [{"category": "base_rod", "type_name": "7.65*80 310PD 0Cu Base rod", "used": 1.0, "unit": "box"}]
        plan = c.plan_consumption(1, items)
        self.assertEqual(plan["actions"][0]["move_id"], 12)

    def test_unknown_box_size_is_skipped_not_guessed(self):
        c = self._client([self._move(11, 1544, "7.65*80 310PD 0Cu Base rod")], rods_per_box=None)
        items = [{"category": "base_rod", "type_name": "7.65*80 310PD 0Cu Base rod", "used": 5.0, "unit": "box"}]
        plan = c.plan_consumption(1, items)
        self.assertEqual(plan["actions"], [])
        self.assertIn("unit mismatch", plan["skipped"][0]["reason"])

    def test_rods_per_box_reads_base_packaging(self):
        c = odoo_client.OdooClient.__new__(odoo_client.OdooClient)
        c.search_read = mock.Mock(return_value=[{"qty": 4.8, "product_uom_id": [9, "1000pcs"]}])
        c.resolve_uom_ratio = mock.Mock(return_value=1000.0)
        self.assertEqual(c.rods_per_box(1544), 4800)
        self.assertEqual(c.rods_per_box(1544), 4800)
        self.assertEqual(c.search_read.call_count, 1)  # cached

    def test_rods_per_box_none_without_packaging(self):
        c = odoo_client.OdooClient.__new__(odoo_client.OdooClient)
        c.search_read = mock.Mock(return_value=[])
        self.assertIsNone(c.rods_per_box(7))


class InboundBaseRodTests(unittest.TestCase):
    def test_base_rod_is_a_synced_group_but_never_guessed_by_name(self):
        self.assertIn("base_rod", inbound._SYNCED_GROUPS)
        self.assertIsNone(inbound._classify_material("7.65*80 310PD 0Cu Base rod"))
        self.assertIsNone(inbound._classify_material("7.64*84 NWA Filter rod"))

    def test_material_types_ignore_base_rods(self):
        po = SimpleNamespace(acetate_type="", paper_type="", triacetin_type="",
                             hm_glue_type="", pva_glue_type="")
        inbound._apply_material_types(po, [
            {"category": "base_rod", "product_name": "7.65*80 310PD 0Cu Base rod"},
            {"category": "paper", "product_name": "Plug wrap paper"},
        ])
        self.assertEqual(po.acetate_type, "")
        self.assertEqual(po.paper_type, "Plug wrap paper")


class KeepBaseRodsOnEditTests(unittest.TestCase):
    def test_edit_without_base_rods_keeps_them(self):
        old = json.dumps({"paper_list": [], "base_rod_list": [{"type": "X", "boxes": 3}]})
        new = json.dumps({"paper_list": [{"type": "P", "used": 1}]})
        merged = json.loads(legacy_routes._keep_base_rods(old, new))
        self.assertEqual(merged["base_rod_list"], [{"type": "X", "boxes": 3}])
        self.assertEqual(merged["paper_list"], [{"type": "P", "used": 1}])

    def test_explicit_base_rods_in_edit_win(self):
        old = json.dumps({"base_rod_list": [{"type": "X", "boxes": 3}]})
        new = json.dumps({"base_rod_list": [{"type": "X", "boxes": 5}]})
        self.assertEqual(legacy_routes._keep_base_rods(old, new), new)


if __name__ == "__main__":
    unittest.main()


class FindBackorderTests(unittest.TestCase):
    def test_first_split_does_not_return_the_completed_mo_itself(self):
        # The MO header is read before button_mark_done (sequence 0); Odoo then
        # renumbers it to -001 (sequence 1), so it must be excluded explicitly.
        c = odoo_client.OdooClient.__new__(odoo_client.OdooClient)
        c.search_read = mock.Mock(return_value=[{"id": 898, "backorder_sequence": 2}])
        found = c.find_backorder({"id": 897, "procurement_group_id": [5, "G"], "backorder_sequence": 0})
        self.assertEqual(found, 898)
        domain = c.search_read.call_args[0][1]
        self.assertIn(["id", "!=", 897], domain)
