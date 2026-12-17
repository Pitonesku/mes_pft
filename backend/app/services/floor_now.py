"""'Floor now': what is happening on every machine right now.

One card per active machine for managers (app screen, Telegram bot):
free / working, operator, MO and product, since when; quality of the open
shift (rods measured, share in spec, SD status, minutes since the last
automatic measurement and the last manual check) and the alarms a manager
should act on. Machine counters (GD) are added here when they are connected.

Read-only. The quality helpers live in ``app.v2_routes`` and are imported
lazily (that module imports the services).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.services import shift_lifecycle

#: Without station data for this long the machine counts as idle.
IDLE_MINUTES = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _minutes_since(at: Optional[datetime], now: datetime) -> Optional[int]:
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return max(0, int((now - at).total_seconds() // 60))


def _iso(at: Optional[datetime]) -> Optional[str]:
    return at.isoformat() if at is not None else None


def product_label(po: Optional[models.PurchaseOrder]) -> Optional[str]:
    """'7.75 x 108 mm, PD 375' from the MO's specs."""
    if po is None:
        return None
    parts = []
    if po.diameter and po.length:
        parts.append("%s x %s mm" % (_num(po.diameter), _num(po.length)))
    elif po.diameter:
        parts.append("dia %s" % _num(po.diameter))
    if po.pd:
        parts.append("PD %s" % _num(po.pd))
    return ", ".join(parts) or None


def _num(value) -> str:
    text = ("%.2f" % float(value)).rstrip("0").rstrip(".")
    return text


def _open_shift(db: Session, machine_id: int) -> Optional[models.ShiftSession]:
    return (
        db.query(models.ShiftSession)
        .filter(models.ShiftSession.machine_id == machine_id, models.ShiftSession.ended_at.is_(None))
        .order_by(models.ShiftSession.started_at.desc())
        .first()
    )


def _quality(db: Session, machine: models.Machine, shift: models.ShiftSession, now: datetime) -> Dict[str, Any]:
    """Station quality of the open shift (since its start)."""
    from app import v2_routes as v2  # lazy: v2_routes imports the services

    specs = v2._load_machine_specs(db, machine.id)
    rods = v2._range_rods(db, machine.id, shift.started_at, now)
    rod_dicts = [{k: getattr(r, k) for k in v2._MEASURE_PARAM_KEYS} for r in rods]
    stats = v2.compute_run_stats(rod_dicts, specs)
    params = stats.get("parameters", {})
    pd_warn, pd_fail, dia_warn, dia_fail = v2._sd_thresholds(db)
    pd, dia = params.get("pd") or {}, params.get("diameter") or {}

    def _rate(p):
        rate = p.get("pass_rate")
        return round(float(rate) * 100.0, 1) if rate is not None else None

    tri = v2._triacetin_summary(db, machine.id, specs)
    return {
        "rods_measured": int(stats.get("rods_total", 0) or 0),
        "pd_mean": pd.get("mean"),
        "pd_in_spec_pct": _rate(pd),
        "pd_status": v2._sd_status(pd.get("sd_samp"), pd_warn, pd_fail),
        "dia_mean": dia.get("mean"),
        "dia_in_spec_pct": _rate(dia),
        "dia_status": v2._sd_status(dia.get("sd_samp"), dia_warn, dia_fail),
        "triacetin_last": tri.get("last"),
        "triacetin_status": tri.get("status"),
        "has_specs": bool(specs),
    }


def machine_card(db: Session, machine: models.Machine, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or _utcnow()
    shift = _open_shift(db, machine.id)
    card: Dict[str, Any] = {
        "machine_id": machine.id,
        "machine": machine.name,
        "is_combiner": bool(machine.is_combiner),
        "state": "free",
        "alarms": [],
    }
    if shift is None:
        return card

    operator = db.get(models.User, shift.operator_id) if shift.operator_id else None
    run = shift_lifecycle.active_run(db, shift.id)
    po = db.get(models.PurchaseOrder, run.po_id) if (run is not None and run.po_id) else None
    last_auto = (
        db.query(func.max(models.QualityMeasurement.measured_at))
        .filter(models.QualityMeasurement.machine_id == machine.id,
                models.QualityMeasurement.measured_at >= shift.started_at)
        .scalar()
    )
    checks = (
        db.query(models.ManualQualityCheck)
        .filter(models.ManualQualityCheck.shift_id == shift.id, models.ManualQualityCheck.voided_at.is_(None))
        .all()
    )
    last_manual = max((c.measured_at or c.created_at for c in checks if (c.measured_at or c.created_at)),
                      default=None)
    since_auto = _minutes_since(last_auto, now)
    since_manual = _minutes_since(last_manual, now)
    card.update({
        "state": "working" if (since_auto is not None and since_auto < IDLE_MINUTES) else "idle",
        "shift_id": shift.id,
        "shift_name": shift.shift_name,
        "operator": operator.username if operator else None,
        "started_at": _iso(shift.started_at),
        "minutes_open": _minutes_since(shift.started_at, now),
        "mo_ref": run.mo_ref if run is not None else None,
        "product": product_label(po),
        "combined_mo": shift_lifecycle.is_combined_po(db, po),
        "last_auto_at": _iso(last_auto),
        "minutes_since_auto": since_auto,
        "last_manual_at": _iso(last_manual),
        "minutes_since_manual": since_manual,
        "manual_checks": len(checks),
        "manual_failed": sum(1 for c in checks if c.overall_status == "FAIL"),
        "quality": _quality(db, machine, shift, now),
    })

    alarms: List[str] = []
    if not card["mo_ref"]:
        alarms.append("No MO selected")
    auto_limit = machine.auto_measurement_alarm_minutes
    shift_age = card["minutes_open"] or 0
    if auto_limit and (since_auto if since_auto is not None else shift_age) >= auto_limit:
        alarms.append("No station measurements for %d min" % (since_auto if since_auto is not None else shift_age))
    manual_limit = machine.reminder_interval_minutes
    if manual_limit and (since_manual if since_manual is not None else shift_age) >= manual_limit:
        alarms.append("Manual QC overdue (%s)" % ("last %d min ago" % since_manual if since_manual is not None
                                                  else "none this shift"))
    if card["manual_failed"]:
        alarms.append("%d manual check(s) failed" % card["manual_failed"])
    q = card["quality"]
    for key, label in (("pd_status", "PD spread"), ("dia_status", "Diameter spread")):
        if q.get(key) == "red":
            alarms.append("%s out of limits" % label)
    card["alarms"] = alarms
    return card


def floor_now(db: Session) -> Dict[str, Any]:
    now = _utcnow()
    machines = (
        db.query(models.Machine)
        .filter(models.Machine.is_inactive.isnot(True))
        .order_by(models.Machine.is_combiner, models.Machine.name)
        .all()
    )
    return {"generated_at": now.isoformat(), "machines": [machine_card(db, m, now) for m in machines]}


def machine_detail(db: Session, machine_id: int) -> Optional[Dict[str, Any]]:
    """The card plus the shift's runs, manual checks and reports."""
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return None
    card = machine_card(db, machine)
    shift_id = card.get("shift_id")
    if not shift_id:
        return card
    runs = (
        db.query(models.ProductionRun)
        .filter(models.ProductionRun.shift_id == shift_id)
        .order_by(models.ProductionRun.seq)
        .all()
    )
    card["runs"] = [{"seq": r.seq, "mo_ref": r.mo_ref, "started_at": _iso(r.started_at),
                     "ended_at": _iso(r.ended_at)} for r in runs]
    checks = (
        db.query(models.ManualQualityCheck)
        .filter(models.ManualQualityCheck.shift_id == shift_id, models.ManualQualityCheck.voided_at.is_(None))
        .order_by(models.ManualQualityCheck.id.desc())
        .limit(10)
        .all()
    )
    card["checks"] = [{
        "at": _iso(c.measured_at or c.created_at),
        "mo_ref": c.mo_ref,
        "status": c.overall_status,
        "weight": float(c.sample_weight) if c.sample_weight is not None else None,
        "length": float(c.length_mm) if c.length_mm is not None else None,
        "hardness": float(c.hardness) if c.hardness is not None else None,
        "triacetin_pct": float(c.triacetin_pct) if c.triacetin_pct is not None else None,
    } for c in checks]
    reports = (
        db.query(models.ProductionReport)
        .filter(models.ProductionReport.shift_id == shift_id, models.ProductionReport.is_deleted.is_(False))
        .all()
    )
    card["reports"] = [{"id": r.id, "mo_ref": r.mo_number, "boxes": r.boxes_produced,
                        "status": r.verification_status} for r in reports]
    return card


def _hhmm(minutes: Optional[int]) -> str:
    if minutes is None:
        return "-"
    return "%dh%02d" % divmod(minutes, 60) if minutes >= 60 else "%d min" % minutes


def telegram_text(db: Session) -> str:
    """The same cards as a short Telegram message (HTML)."""
    from html import escape

    data = floor_now(db)
    lines = ["🏭 <b>Floor now</b>"]
    for c in data["machines"]:
        name = escape(c["machine"])
        if c["state"] == "free":
            lines.append("\n⚪ <b>%s</b>: free" % name)
            continue
        icon = "🟢" if c["state"] == "working" and not c["alarms"] else ("🟡" if not c["alarms"] else "🔴")
        lines.append("\n%s <b>%s</b>: %s, %s" % (icon, name, escape(c.get("operator") or "?"),
                                              _hhmm(c.get("minutes_open"))))
        mo = c.get("mo_ref") or "no MO"
        lines.append("MO %s%s" % (escape(mo), (" · " + escape(c["product"])) if c.get("product") else ""))
        q = c.get("quality") or {}
        if q.get("rods_measured"):
            lines.append("Quality: %d rods, PD %s%% / dia %s%% in spec" % (
                q["rods_measured"], _pct(q.get("pd_in_spec_pct")), _pct(q.get("dia_in_spec_pct"))))
        lines.append("Last station %s ago · manual %s" % (
            _hhmm(c.get("minutes_since_auto")),
            ("%s ago" % _hhmm(c["minutes_since_manual"])) if c.get("minutes_since_manual") is not None else "none"))
        for alarm in c["alarms"]:
            lines.append("⚠️ %s" % escape(alarm))
    return "\n".join(lines)


def _pct(value) -> str:
    return "-" if value is None else ("%.0f" % value)
