"""Daily manager reminder in Telegram, with a self-checking "Re-check" button.

Most items are computed live from the data, so pressing "Re-check" after a fix
shows at once whether the fix worked; nobody has to verify by hand:

* approval  - report waiting for approval for more than 12 h
* no_mo     - report without an MO number (last 60 days)
* spec      - open order whose QC spec does not match the product
              (diameter differs from the order's diameter, or PD tolerance
              larger than half the nominal: a value typed into the wrong field)
* odoo      - shift that could not be posted to Odoo for more than 24 h for a
              reason other than a pending approval
* task      - free-text task from the admin (``manager_tasks``); the manager
              answers in the bot, the admin closes or reopens it.

Settings: ``system_settings['manager_digest']`` =
``{"recipients": [user ids], "hour": 7, "cc_admin": true, "last_sent": "YYYY-MM-DD"}``.
Per-recipient snapshot of the keys last shown: ``system_settings['manager_digest_seen']``,
so a re-check can list what was fixed since.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import models

SETTING_KEY = "manager_digest"
SEEN_KEY = "manager_digest_seen"
APPROVAL_AFTER_HOURS = 12
ODOO_STUCK_AFTER_HOURS = 24
NO_MO_DAYS = 60
# Approval in MES started on 2026-10-15; older reports were never meant to be approved.
DEFAULT_SINCE = "2026-10-16"
MAX_PER_GROUP = 15

GROUPS = (
    ("approval", "⏳ Waiting for your approval in MES",
     "Open each report in MES, check it and press Approve (or Reject). Do not enter it in Odoo by hand: "
     "MES posts it to Odoo after approval."),
    ("no_mo", "❓ Reports without an MO number", "Edit the report in MES and set the correct MO."),
    ("spec", "🧪 QC spec on the MO looks wrong",
     "Fix the QC tab of the MO in Odoo (nominal and tolerance in the right fields)."),
    ("odoo", "🔗 Shifts not posted to Odoo", "Check the reason below; ask Maximus if unclear."),
    ("task", "📝 Tasks from Maximus", "Press ✍️ Reply under this message to answer."),
)


@dataclass(frozen=True)
class Item:
    group: str
    key: str
    text: str
    task_id: Optional[int] = None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _get(db: Session, key: str) -> dict:
    row = db.get(models.SystemSetting, key)
    return dict(row.value or {}) if row is not None else {}


def _put(db: Session, key: str, value: dict) -> None:
    row = db.get(models.SystemSetting, key)
    if row is None:
        db.add(models.SystemSetting(key=key, value=value))
    else:
        row.value = value


def get_settings(db: Session) -> dict:
    s = _get(db, SETTING_KEY)
    s.setdefault("recipients", [])
    s.setdefault("hour", 7)
    s.setdefault("cc_admin", True)
    s.setdefault("since", DEFAULT_SINCE)
    return s


def save_settings(db: Session, **changes) -> dict:
    s = get_settings(db)
    s.update(changes)
    _put(db, SETTING_KEY, s)
    db.commit()
    return s


def is_recipient(db: Session, user_id: int) -> bool:
    return user_id in get_settings(db)["recipients"]


# --------------------------------------------------------------------------- #
# Items
# --------------------------------------------------------------------------- #
def _rods(n) -> str:
    return f"{int(n or 0):,}"


def _day(report_date: Optional[str]) -> str:
    try:
        return datetime.strptime(str(report_date)[:10], "%Y-%m-%d").strftime("%d %b")
    except ValueError:
        return str(report_date or "?")


def _report_line(r: models.ProductionReport) -> str:
    mo = (r.mo_number or "").strip() or "no MO"
    return (f"{_day(r.report_date)} {r.shift_name or ''} · {r.machine_name or '?'} · {mo} · "
            f"{_rods(r.produced_rods)} rods ({r.operator_name or '?'})")


def _live_reports(db: Session):
    return db.query(models.ProductionReport).filter(
        or_(models.ProductionReport.is_deleted.is_(None), models.ProductionReport.is_deleted.is_(False)),
        models.ProductionReport.status != "obsolete",
    )


def collect(db: Session, assignee_id: Optional[int] = None, now: Optional[datetime] = None) -> List[Item]:
    """All open items now. ``assignee_id`` limits the free-text tasks to that user."""
    now = now or datetime.now(timezone.utc)
    items: List[Item] = []
    since_setting = get_settings(db)["since"]
    no_mo_filter = or_(models.ProductionReport.mo_number.is_(None),
                       func.btrim(models.ProductionReport.mo_number) == "")

    # Waiting for approval: the shift ended more than 12 h ago (or, without a
    # shift, the report date is before today).
    cutoff = now - timedelta(hours=APPROVAL_AFTER_HOURS)
    pending = (_live_reports(db)
               .outerjoin(models.ShiftSession, models.ShiftSession.id == models.ProductionReport.shift_id)
               .filter(models.ProductionReport.verification_status == "pending",
                       models.ProductionReport.report_date >= since_setting,
                       ~no_mo_filter,
                       or_(models.ShiftSession.ended_at < cutoff,
                           (models.ShiftSession.id.is_(None))
                           & (models.ProductionReport.report_date < now.date().isoformat())))
               .order_by(models.ProductionReport.report_date, models.ProductionReport.id).all())
    items += [Item("approval", f"approval:{r.id}", _report_line(r)) for r in pending]

    since = max((now.date() - timedelta(days=NO_MO_DAYS)).isoformat(), since_setting)
    no_mo = (_live_reports(db)
             .filter(no_mo_filter,
                     models.ProductionReport.report_date >= since,
                     or_(models.ProductionReport.verification_status.is_(None),
                         models.ProductionReport.verification_status != "rejected"))
             .order_by(models.ProductionReport.report_date).all())
    items += [Item("no_mo", f"no_mo:{r.id}", _report_line(r)) for r in no_mo]

    for po in (db.query(models.PurchaseOrder)
               .filter(models.PurchaseOrder.completion_status == "active",
                       models.PurchaseOrder.odoo_state == "open").all()):
        specs = {s.parameter: s for s in db.query(models.QualitySpec).filter(
            models.QualitySpec.scope == "po", models.QualitySpec.po_id == po.id)}
        problems = []
        d = specs.get("diameter")
        if d is not None and d.nominal is not None and po.diameter is not None \
                and abs(float(d.nominal) - float(po.diameter)) > 0.05:
            problems.append(f"diameter spec {float(d.nominal):.2f}, product {float(po.diameter):.2f}")
        p = specs.get("pd")
        if p is not None and p.nominal and p.upper_limit is not None \
                and float(p.upper_limit) - float(p.nominal) > 0.5 * float(p.nominal):
            problems.append(f"PD tolerance ±{float(p.upper_limit) - float(p.nominal):.0f} on nominal "
                            f"{float(p.nominal):.0f} (value in the wrong field?)")
        if problems:
            items.append(Item("spec", f"spec:{po.id}", f"{po.mo_number}: " + "; ".join(problems)))

    stuck_cutoff = now - timedelta(hours=ODOO_STUCK_AFTER_HOURS)
    for o in (db.query(models.OdooOutbox)
              .filter(models.OdooOutbox.aggregate_type == "shift",
                      models.OdooOutbox.status.in_(("pending", "failed"))).all()):
        err = o.last_error or ""
        if o.status == "pending" and (not err or "linked report" in err):
            continue  # waiting for approval: already listed above
        shift = db.get(models.ShiftSession, o.aggregate_id)
        if shift is None or shift.ended_at is None or shift.ended_at > stuck_cutoff:
            continue
        machine = db.get(models.Machine, shift.machine_id) if shift.machine_id else None
        when = shift.started_at.astimezone().strftime("%d %b %H:%M") if shift.started_at else "?"
        reason = err.replace("awaiting verification: ", "")[:160]
        items.append(Item("odoo", f"odoo:{o.id}",
                          f"shift {when} · {machine.name if machine else '?'}: {reason}"))

    tq = db.query(models.ManagerTask).filter(models.ManagerTask.status.in_(("open", "answered")))
    if assignee_id is not None:
        tq = tq.filter(models.ManagerTask.assignee_id == assignee_id)
    for t in tq.order_by(models.ManagerTask.id).all():
        state = " (answered, waiting for Maximus)" if t.status == "answered" else ""
        items.append(Item("task", f"task:{t.id}", f"#{t.id}{state}: {t.text}", task_id=t.id))
    return items


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #
def render(items: List[Item], fixed: Optional[List[str]] = None, title: str = "📋 Open items") -> str:
    lines: List[str] = []
    if fixed:
        lines.append(f"✅ Fixed since the last check: {len(fixed)}")
        lines += [f"  • {t}" for t in fixed[:MAX_PER_GROUP]]
        lines.append("")
    if not items:
        lines.append("✅ Nothing open. Thank you!")
        return "\n".join(lines)
    lines.append(f"{title}: {len(items)}")
    for group, header, hint in GROUPS:
        part = [i for i in items if i.group == group]
        if not part:
            continue
        lines += ["", f"{header} ({len(part)}):"]
        lines += [f"  • {i.text}" for i in part[:MAX_PER_GROUP]]
        if len(part) > MAX_PER_GROUP:
            lines.append(f"  … and {len(part) - MAX_PER_GROUP} more")
        lines.append(f"  → {hint}")
    lines += ["", "After fixing, press 🔄 Re-check. Questions: contact Maximus."]
    return "\n".join(lines)


def keyboard(items: List[Item]) -> List[List[tuple]]:
    """Button rows as (text, callback_data): Re-check + one Reply per open task."""
    rows = [[("🔄 Re-check", "mgr_recheck")]]
    for i in items:
        if i.task_id is not None and "(answered" not in i.text:
            rows.append([(f"✍️ Reply to task #{i.task_id}", f"mgr_reply_{i.task_id}")])
    return rows


def telegram_send(chat_id: str, text: str, rows: Optional[List[List[tuple]]] = None) -> None:
    import requests
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    body = {"chat_id": chat_id, "text": text}
    if rows:
        body["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}
    res = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json=body, timeout=10)
    if res.status_code != 200:
        raise RuntimeError(f"Telegram {res.status_code}: {res.text[:200]}")


def check_for(db: Session, user_id: int, now: Optional[datetime] = None) -> tuple:
    """Items for a recipient + texts fixed since the last check; stores the new snapshot."""
    items = collect(db, assignee_id=user_id, now=now)
    seen_all = _get(db, SEEN_KEY)
    previous: Dict[str, str] = seen_all.get(str(user_id), {})
    current = {i.key: i.text for i in items}
    fixed = [text for key, text in previous.items() if key not in current]
    seen_all[str(user_id)] = current
    _put(db, SEEN_KEY, seen_all)
    db.commit()
    return items, fixed


# --------------------------------------------------------------------------- #
# Tasks
# --------------------------------------------------------------------------- #
def add_task(db: Session, assignee: models.User, text: str, created_by_id: Optional[int]) -> models.ManagerTask:
    t = models.ManagerTask(assignee_id=assignee.id, created_by_id=created_by_id, text=text.strip(), status="open")
    db.add(t)
    db.commit()
    return t


def answer_task(db: Session, task_id: int, user_id: int, answer: str) -> Optional[models.ManagerTask]:
    t = db.get(models.ManagerTask, task_id)
    if t is None or t.assignee_id != user_id or t.status == "closed":
        return None
    t.answer, t.status, t.answered_at = answer.strip(), "answered", datetime.now(timezone.utc)
    db.commit()
    return t


def close_task(db: Session, task_id: int, reopen: bool = False) -> Optional[models.ManagerTask]:
    t = db.get(models.ManagerTask, task_id)
    if t is None:
        return None
    if reopen:
        t.status, t.closed_at = "open", None
    else:
        t.status, t.closed_at = "closed", datetime.now(timezone.utc)
    db.commit()
    return t


def find_user(db: Session, ref: str) -> Optional[models.User]:
    ref = (ref or "").strip().lstrip("@")
    if ref.isdigit():
        u = db.query(models.User).filter(models.User.telegram_id == int(ref)).first()
        if u is not None:
            return u
    return db.query(models.User).filter(func.lower(models.User.username) == ref.lower()).first()


# --------------------------------------------------------------------------- #
# Daily send (worker)
# --------------------------------------------------------------------------- #
def due(settings: dict, now_local: datetime) -> bool:
    return (bool(settings.get("recipients"))
            and now_local.hour >= int(settings.get("hour", 7))
            and settings.get("last_sent") != now_local.date().isoformat())


def daily(db: Session, send=telegram_send, now: Optional[datetime] = None, force: bool = False) -> int:
    """Send the morning reminder once a day. ``send(chat_id, text, rows)``. Returns messages sent.

    ``force`` (the bot's "Send now" button) sends at once and leaves the morning
    schedule alone, so the regular reminder still goes out at the set hour.
    """
    now = now or datetime.now(timezone.utc)
    settings = get_settings(db)
    if not force and not due(settings, now.astimezone()):
        return 0
    sent = 0
    admin_lines = []
    for uid in settings["recipients"]:
        user = db.get(models.User, uid)
        if user is None or not user.telegram_id:
            continue
        items, fixed = check_for(db, uid, now)
        if items or fixed:
            send(str(user.telegram_id), render(items, fixed, title="📋 Good morning! Open items"), keyboard(items))
            sent += 1
        admin_lines.append(f"{user.username}: {len(items)} open" + (f", {len(fixed)} fixed" if fixed else ""))
    owner = os.getenv("INIT_ADMIN_TG_ID", "").strip()
    if settings.get("cc_admin") and owner and admin_lines:
        send(owner, "📋 Manager reminder sent: " + "; ".join(admin_lines), None)
    if not force:
        save_settings(db, last_sent=now.astimezone().date().isoformat())
    return sent

