"""Telegram bot admin menus as buttons (text + button rows), no aiogram here.

Each ``*_menu(db)`` returns ``(text, rows)`` where rows are lists of
``(button text, callback_data)``. ``bot_handlers`` turns them into inline
keyboards; tests check them directly. Callback prefixes:

- ``qa_*``  quality alerts   (qa_menu, qa_mode_<off|shadow|live>, qa_recent)
- ``mr_*``  manager reminder (mr_menu, mr_tog_<user id>, mr_hour_<h>, mr_cc, mr_send, mr_preview)
- ``tk_*``  tasks            (tk_menu, tk_new, tk_for_<user id>); closing reuses mgr_close_<id>
"""

from datetime import datetime, timedelta, timezone
from typing import List, Tuple

from sqlalchemy.orm import Session

from app import models
from app.services import manager_digest as md
from app.services import quality_alerts

Rows = List[List[Tuple[str, str]]]

QUALITY_MODES = {
    "off": "Off",
    "shadow": "Test (only you get the alerts)",
    "live": "Live (alerts go to the quality group)",
}
REMINDER_HOURS = (6, 7, 8, 9)


def settings_menu() -> Tuple[str, Rows]:
    return "⚙️ Settings", [
        [("👥 User Management", "user_mgmt")],
        [("🔔 Quality alerts", "qa_menu")],
        [("⏰ Manager reminder", "mr_menu")],
        [("📝 Tasks", "tk_menu")],
        [("🔙 Main Menu", "main_menu")],
    ]


def telegram_users(db: Session) -> List[models.User]:
    """Active MES users linked to Telegram, by name."""
    return (db.query(models.User)
            .filter(models.User.telegram_id.isnot(None), models.User.is_inactive.isnot(True))
            .order_by(models.User.username).all())


# --------------------------------------------------------------------------- #
# Quality alerts
# --------------------------------------------------------------------------- #
def quality_mode(settings: dict) -> str:
    return settings.get("mode") if settings.get("enabled") else "off"


def quality_menu(db: Session) -> Tuple[str, Rows]:
    s = quality_alerts.get_settings(db)
    mode = quality_mode(s)
    week = (db.query(models.QualityAlert)
            .filter(models.QualityAlert.fired_at >= datetime.now(timezone.utc) - timedelta(days=7)).count())
    group = s.get("chat_id") or "not set"
    text = (f"🔔 Quality alerts\n\nMode: {QUALITY_MODES.get(mode, mode)}\n"
            f"Quality group: {group}\nAlerts in the last 7 days: {week}")
    if not s.get("chat_id"):
        text += ("\n\nTo choose the group: add the bot to the quality group "
                 "and send /quality_here there once.")
    mark = lambda m: ("• " if m == mode else "") + m.capitalize()  # noqa: E731
    return text, [
        [(mark("off"), "qa_mode_off"), (mark("shadow"), "qa_mode_shadow"), (mark("live"), "qa_mode_live")],
        [("📜 Last alerts", "qa_recent")],
        [("🔙 Settings", "settings")],
    ]


def set_quality_mode(db: Session, mode: str) -> str:
    """Returns an error text, or '' when the mode was set."""
    if mode not in QUALITY_MODES:
        return "Unknown mode."
    if mode == "live" and not quality_alerts.get_settings(db).get("chat_id"):
        return "Choose the quality group first: add the bot there and send /quality_here in the group."
    if mode == "off":
        quality_alerts.save_settings(db, enabled=False)
    else:
        quality_alerts.save_settings(db, enabled=True, mode=mode)
    return ""


def recent_alerts_text(db: Session, limit: int = 10) -> str:
    since = datetime.now(timezone.utc) - timedelta(days=7)
    recent = (db.query(models.QualityAlert).filter(models.QualityAlert.fired_at >= since)
              .order_by(models.QualityAlert.fired_at.desc()).limit(limit).all())
    if not recent:
        return "No quality alerts in the last 7 days."
    lines = [f"Last {len(recent)} alert(s), 7 days:"]
    for a in recent:
        lines.append(f"- {a.fired_at.astimezone().strftime('%m-%d %H:%M')} {a.rule} {a.parameter}"
                     + (" (resolved)" if a.resolved_at else ""))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Manager reminder
# --------------------------------------------------------------------------- #
def reminder_menu(db: Session) -> Tuple[str, Rows]:
    s = md.get_settings(db)
    users = telegram_users(db)
    names = [u.username for u in users if u.id in s["recipients"]]
    text = (f"⏰ Manager reminder\n\nEvery day at {s['hour']}:00 to: {', '.join(names) or 'nobody'}\n"
            f"Copy of the summary to you: {'yes' if s.get('cc_admin') else 'no'}\n\n"
            "Tap a name to add or remove it.")
    rows: Rows = [[(("✅ " if u.id in s["recipients"] else "➕ ") + u.username, f"mr_tog_{u.id}")]
                  for u in users]
    rows.append([(("• " if h == s["hour"] else "") + f"{h}:00", f"mr_hour_{h}") for h in REMINDER_HOURS])
    rows.append([(f"Copy to me: {'on' if s.get('cc_admin') else 'off'}", "mr_cc")])
    rows.append([("👁 Preview all items", "mr_preview"), ("📨 Send now", "mr_send")])
    rows.append([("🔙 Settings", "settings")])
    return text, rows


def toggle_recipient(db: Session, user_id: int) -> None:
    rec = list(md.get_settings(db)["recipients"])
    if user_id in rec:
        rec.remove(user_id)
    elif db.get(models.User, user_id) is not None:
        rec.append(user_id)
    md.save_settings(db, recipients=rec)


# --------------------------------------------------------------------------- #
# Tasks
# --------------------------------------------------------------------------- #
def tasks_menu(db: Session) -> Tuple[str, Rows]:
    open_tasks = (db.query(models.ManagerTask).filter(models.ManagerTask.status != "closed")
                  .order_by(models.ManagerTask.id).all())
    lines = ["📝 Tasks", ""]
    rows: Rows = []
    for t in open_tasks:
        who = db.get(models.User, t.assignee_id)
        name = who.username if who else "?"
        lines.append(f"#{t.id} [{t.status}] {name}: {t.text[:120]}")
        if t.answer:
            lines.append(f"   ↳ answer: {t.answer[:200]}")
        rows.append([(f"✅ Close #{t.id} ({name})", f"mgr_close_{t.id}")])
    if not open_tasks:
        lines.append("No open tasks.")
    rows.append([("➕ New task", "tk_new")])
    rows.append([("🔙 Settings", "settings")])
    return "\n".join(lines), rows


def task_user_menu(db: Session) -> Tuple[str, Rows]:
    rows: Rows = [[(u.username, f"tk_for_{u.id}")] for u in telegram_users(db)]
    rows.append([("Cancel", "tk_menu")])
    return "Who is the task for?", rows
