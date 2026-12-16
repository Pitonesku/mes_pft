"""Operator analytics: fact pipeline + admin endpoints (real PostgreSQL)."""

import unittest
from datetime import timedelta

from fastapi import HTTPException

from app import models, v2_routes as v2
from app.services import analytics_pipeline, shift_lifecycle as lc
from tests.db_support import DbTestCase


class OperatorAnalyticsDbTests(DbTestCase):
    def setUp(self):
        super().setUp()
        # A fresh machine keeps counter deltas deterministic (no history).
        self.machine = models.Machine(name="TEST-ANALYTICS-M")
        self.db.add(self.machine)
        self.db.flush()
        self.opened = v2.open_shift(
            v2.ShiftOpen(machine_id=self.machine.id, po_id=self.po_a.id,
                         shift_name="TEST-ONLY"),
            db=self.db, current_user=self.user)
        self.shift_id = self.opened["id"]
        self.run = self.db.get(models.ProductionRun, self.opened["run"]["id"])

    def _close_run(self):
        now = lc.utcnow()
        # Prior run on the same machine: gives the counter delta a baseline.
        self.db.add(models.ProductionRun(
            shift_id=self.shift_id, seq=0, machine_id=self.machine.id,
            po_id=self.po_a.id, mo_ref=self.po_a.mo_number,
            started_at=now - timedelta(hours=6), ended_at=now - timedelta(hours=5),
            status="CLOSED", end_counter=500_000, operator_id=self.user.id))
        self.db.flush()
        self.run.started_at = now - timedelta(hours=4)
        self.run.ended_at = now
        self.run.status = "CLOSED"
        self.run.end_counter = 2_000_000
        self.db.flush()

    def _manager(self):
        role = type("R", (), {"role_name": "manager", "can_view_analytics": False})()
        return type("U", (), {"username": "boss", "role": role,
                              "can_edit_report": False, "id": self.user.id})()

    def _add_inputs(self):
        self.db.add(models.ScrapLog(
            shift_id=self.shift_id, run_id=self.run.id,
            reason_code="STARTUP", qty_kg=6))
        self.db.add(models.MaterialLog(
            shift_id=self.shift_id, run_id=self.run.id,
            category="UNSPECIFIED", qty_kg=700))
        self.db.add(models.ManualQualityCheck(
            shift_id=self.shift_id, mo_id=self.run.id,
            machine_id=self.machine.id, operator_id=self.user.id,
            glue_seam_ok=True, measured_at=lc.utcnow()))
        self.db.add(models.NonConformityReport(
            po_id=self.po_a.id, mo_ref=self.po_a.mo_number, doc_seq=1,
            run_id=self.run.id, machine_id=self.machine.id,
            description="test", created_by=self.user.id))
        self.db.flush()

    def test_open_shift_snapshots_operator_on_run(self):
        self.assertEqual(self.run.operator_id, self.user.id)

    def test_facts_are_materialized(self):
        self._close_run()
        self._add_inputs()
        analytics_pipeline.recompute_shift(self.db, self.shift_id)
        self.db.commit()
        row = (
            self.db.query(models.OperatorPerformance)
            .filter(models.OperatorPerformance.run_id == self.run.id)
            .one()
        )
        self.assertEqual(row.operator_id, self.user.id)
        self.assertEqual(row.machine_id, self.machine.id)
        self.assertEqual(row.rods_produced, 1_500_000)
        self.assertEqual(row.rods_expected, 240 * 4700)
        self.assertIsNotNone(row.efficiency_pct)
        self.assertAlmostEqual(float(row.input_kg), 700.0, places=2)
        self.assertAlmostEqual(float(row.waste_kg), 6.0, places=2)
        self.assertEqual(row.scrap_by_reason.get("STARTUP"), 6.0)
        self.assertEqual(row.manual_checks_count, 1)
        self.assertEqual(row.ncr_count, 1)

    def test_analytics_endpoints_are_gated(self):
        plain = type("U", (), {"username": "op", "role": None, "id": 0})()
        with self.assertRaises(HTTPException) as ctx:
            v2.operator_analytics(db=self.db, current_user=plain)
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(HTTPException) as ctx:
            v2.operator_analytics_detail(self.user.id, db=self.db, current_user=plain)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_analytics_list_and_detail(self):
        self._close_run()
        self._add_inputs()
        analytics_pipeline.recompute_shift(self.db, self.shift_id)
        self.db.commit()
        manager = self._manager()

        listing = v2.operator_analytics(
            group_by="operator", operator_id=self.user.id,
            db=self.db, current_user=manager)
        self.assertEqual(listing["fact_rows"], 2)  # prior baseline run + main run
        self.assertEqual(listing["rows"][0]["dimension"], "operator")
        totals = listing["rows"][0]["totals"]
        self.assertEqual(totals["rods_produced"], 1_500_000)

        detail = v2.operator_analytics_detail(
            self.user.id, db=self.db, current_user=manager)
        self.assertEqual(detail["operator"]["id"], self.user.id)
        self.assertEqual(len(detail["runs"]), 2)
        self.assertEqual(detail["runs"][-1]["mo_ref"], self.po_a.mo_number)
        self.assertIsNotNone(detail["totals"]["efficiency_pct"])

    def test_events_are_logged(self):
        events = v2.operator_events(
            operator_id=self.user.id, limit=100,
            db=self.db, current_user=self._manager())
        types = {e["event_type"] for e in events}
        self.assertIn(analytics_pipeline.EVENT_SHIFT_OPEN, types)


if __name__ == "__main__":
    unittest.main()
