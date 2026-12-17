"""Manager reminder: live items, re-check shows what was fixed, tasks, once-a-day send."""

import unittest
from datetime import datetime, timedelta, timezone

from app import models
from app.services import manager_digest as md
from app.services import shift_lifecycle as lc
from tests.db_support import DbTestCase


class DigestTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.db.commit = self.db.flush  # stay inside the rolled-back test transaction
        # Only items created by the test matter: park existing pending reports and tasks.
        self.db.query(models.ProductionReport).update({"verification_status": "approved"})
        self.db.query(models.ProductionReport).filter(
            (models.ProductionReport.mo_number.is_(None)) | (models.ProductionReport.mo_number == "")
        ).update({"is_deleted": True}, synchronize_session=False)
        self.db.query(models.OdooOutbox).update({"status": "sent"})
        self.db.query(models.PurchaseOrder).update({"odoo_state": None})
        self.db.flush()
        md.save_settings(self.db, since="2000-01-01")  # test reports are dated 2026-10-10

    def _old_shift(self):
        s = self.make_shift()
        s.started_at = lc.utcnow() - timedelta(hours=30)
        s.ended_at = lc.utcnow() - timedelta(hours=22)
        self.db.flush()
        return s

    def test_pending_report_listed_until_approved(self):
        rep = self.make_report(self._old_shift(), self.po_a, produced_rods=1_000_000,
                               verification_status="pending")
        keys = [i.key for i in md.collect(self.db)]
        self.assertIn(f"approval:{rep.id}", keys)
        # Re-check flow: first check stores the snapshot, approval makes it "fixed".
        items, fixed = md.check_for(self.db, self.user.id)
        self.assertEqual(fixed, [])
        rep.verification_status = "approved"
        self.db.flush()
        items, fixed = md.check_for(self.db, self.user.id)
        self.assertNotIn(f"approval:{rep.id}", [i.key for i in items])
        self.assertEqual(len(fixed), 1)
        self.assertIn("Fixed since the last check", md.render(items, fixed))

    def test_reports_before_since_ignored(self):
        rep = self.make_report(self._old_shift(), self.po_a, verification_status="pending")
        md.save_settings(self.db, since="2026-10-16")
        self.assertNotIn(f"approval:{rep.id}", [i.key for i in md.collect(self.db)])

    def test_fresh_report_not_listed(self):
        rep = self.make_report(self.make_shift(), self.po_a, verification_status="pending")
        self.assertNotIn(f"approval:{rep.id}", [i.key for i in md.collect(self.db)])

    def test_report_without_mo(self):
        rep = self.make_report(self._old_shift(), self.po_a, verification_status="approved")
        rep.report_date = datetime.now().date().isoformat()
        rep.mo_number = None
        self.db.flush()
        self.assertIn(f"no_mo:{rep.id}", [i.key for i in md.collect(self.db)])

    def test_wrong_diameter_spec(self):
        po = self.po_a
        po.diameter, po.odoo_state, po.completion_status = 6.56, "open", "active"
        self.db.query(models.QualitySpec).filter_by(scope="po", po_id=po.id).delete()
        self.db.add(models.QualitySpec(scope="po", po_id=po.id, parameter="diameter",
                                       nominal=5.65, lower_limit=5.62, upper_limit=5.68))
        self.db.add(models.QualitySpec(scope="po", po_id=po.id, parameter="pd",
                                       nominal=540, lower_limit=0, upper_limit=1080))
        self.db.flush()
        item = [i for i in md.collect(self.db) if i.key == f"spec:{po.id}"]
        self.assertEqual(len(item), 1)
        self.assertIn("diameter spec 5.65, product 6.56", item[0].text)
        self.assertIn("PD tolerance", item[0].text)

    def test_task_answer_close(self):
        t = md.add_task(self.db, self.user, "Where is the production of shift X?", None)
        self.assertIn(("✍️ Reply to task #%d" % t.id, f"mgr_reply_{t.id}"),
                      [b for row in md.keyboard(md.collect(self.db, assignee_id=self.user.id)) for b in row])
        md.answer_task(self.db, t.id, self.user.id, "Posted under MO Y")
        self.assertEqual(t.status, "answered")
        md.close_task(self.db, t.id)
        self.assertNotIn(f"task:{t.id}", [i.key for i in md.collect(self.db)])
        md.close_task(self.db, t.id, reopen=True)
        self.assertIn(f"task:{t.id}", [i.key for i in md.collect(self.db)])

    def test_daily_sends_once(self):
        if not self.user.telegram_id:
            self.user.telegram_id = 999000111
        self.make_report(self._old_shift(), self.po_a, verification_status="pending")
        md.save_settings(self.db, recipients=[self.user.id], hour=0, last_sent=None)
        sent = []
        now = datetime.now(timezone.utc)
        self.assertEqual(md.daily(self.db, lambda c, t, r: sent.append((c, t, r)), now), 1)
        self.assertTrue(any("Good morning" in t for _, t, _ in sent))
        self.assertEqual(md.daily(self.db, lambda c, t, r: sent.append((c, t, r)), now), 0)


if __name__ == "__main__":
    unittest.main()
