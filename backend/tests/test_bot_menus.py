"""Bot admin menus as buttons: quality mode, reminder recipients/hour, tasks, send now."""

import unittest
from datetime import datetime, timedelta, timezone

from app import models
from app.services import bot_menus
from app.services import manager_digest as md
from app.services import quality_alerts
from app.services import shift_lifecycle as lc
from tests.db_support import DbTestCase


def _callbacks(rows):
    return [d for row in rows for _, d in row]


class BotMenuTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.db.commit = self.db.flush  # stay inside the rolled-back test transaction
        if not self.user.telegram_id:
            self.user.telegram_id = 999000222
        self.user.is_inactive = False
        self.db.flush()

    def test_settings_menu_has_all_sections(self):
        _, rows = bot_menus.settings_menu()
        self.assertEqual(_callbacks(rows), ["user_mgmt", "qa_menu", "mr_menu", "tk_menu", "main_menu"])

    def test_quality_mode_buttons(self):
        quality_alerts.save_settings(self.db, enabled=True, mode="shadow", chat_id=None)
        text, rows = bot_menus.quality_menu(self.db)
        self.assertIn("Test", text)
        self.assertIn("/quality_here", text)
        self.assertIn("• Shadow", [t for row in rows for t, _ in row])
        # Live needs a group first.
        self.assertIn("quality group", bot_menus.set_quality_mode(self.db, "live"))
        self.assertEqual(quality_alerts.get_settings(self.db)["mode"], "shadow")
        quality_alerts.save_settings(self.db, chat_id=-100123)
        self.assertEqual(bot_menus.set_quality_mode(self.db, "live"), "")
        self.assertEqual(bot_menus.quality_mode(quality_alerts.get_settings(self.db)), "live")
        self.assertEqual(bot_menus.set_quality_mode(self.db, "off"), "")
        self.assertFalse(quality_alerts.get_settings(self.db)["enabled"])
        self.assertEqual(bot_menus.set_quality_mode(self.db, "bogus"), "Unknown mode.")

    def test_reminder_toggle_and_hour(self):
        md.save_settings(self.db, recipients=[], hour=7)
        _, rows = bot_menus.reminder_menu(self.db)
        self.assertIn(f"mr_tog_{self.user.id}", _callbacks(rows))
        self.assertIn("• 7:00", [t for row in rows for t, _ in row])
        bot_menus.toggle_recipient(self.db, self.user.id)
        self.assertTrue(md.is_recipient(self.db, self.user.id))
        text, rows = bot_menus.reminder_menu(self.db)
        self.assertIn(self.user.username, text)
        self.assertIn(f"✅ {self.user.username}", [t for row in rows for t, _ in row])
        bot_menus.toggle_recipient(self.db, self.user.id)
        self.assertFalse(md.is_recipient(self.db, self.user.id))
        bot_menus.toggle_recipient(self.db, 987654321)  # unknown user is ignored
        self.assertEqual(md.get_settings(self.db)["recipients"], [])

    def test_tasks_menu_lists_open_tasks_with_close_buttons(self):
        task = md.add_task(self.db, self.user, "Check shift 651", None)
        text, rows = bot_menus.tasks_menu(self.db)
        self.assertIn("Check shift 651", text)
        self.assertIn(f"mgr_close_{task.id}", _callbacks(rows))
        self.assertIn("tk_new", _callbacks(rows))
        md.close_task(self.db, task.id)
        _, rows = bot_menus.tasks_menu(self.db)
        self.assertNotIn(f"mgr_close_{task.id}", _callbacks(rows))
        _, rows = bot_menus.task_user_menu(self.db)
        self.assertIn(f"tk_for_{self.user.id}", _callbacks(rows))

    def test_send_now_keeps_the_morning_schedule(self):
        self.db.query(models.ProductionReport).update({"verification_status": "approved"})
        s = self.make_shift()
        s.started_at = lc.utcnow() - timedelta(hours=30)
        s.ended_at = lc.utcnow() - timedelta(hours=22)
        self.db.flush()
        self.make_report(s, self.po_a, verification_status="pending")
        md.save_settings(self.db, recipients=[self.user.id], hour=23, last_sent=None, since="2000-01-01")
        sent = []
        now = datetime.now(timezone.utc).replace(hour=1)
        self.assertEqual(md.daily(self.db, lambda c, t, r: sent.append(c), now), 0)  # not yet due
        self.assertEqual(md.daily(self.db, lambda c, t, r: sent.append(c), now, force=True), 1)
        self.assertIsNone(md.get_settings(self.db).get("last_sent"))


if __name__ == "__main__":
    unittest.main()
