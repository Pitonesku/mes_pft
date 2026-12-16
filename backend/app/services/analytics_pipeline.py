"""Analytics pipeline: materialize operator_performance facts + event log.

DB-facing layer that gathers a run's inputs (counters, scrap, material,
quality summary, manual checks, NCRs) and upserts the denormalized fact row
computed by the pure ``operator_performance`` module. Also writes the
append-only ``operator_events`` log used by the AI advisory layer.

All writes are additive/idempotent and best-effort: a pipeline failure must
never break the business flow that triggered it (same rule as the report
linking helper).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.services import aggregation
from app.services import operator_performance as opf

logger = logging.getLogger("analytics_pipeline")

# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------

EVENT_SHIFT_OPEN = "SHIFT_OPEN"
EVENT_SHIFT_CLOSE = "SHIFT_CLOSE"
EVENT_SHIFT_STOP = "SHIFT_STOP"
EVENT_MO_SWITCH = "MO_SWITCH"
EVENT_MACHINE_CHANGE = "MACHINE_CHANGE"
EVENT_RUN_REASSIGN = "RUN_REASSIGN"
EVENT_REPORT_VERIFIED = "REPORT_VERIFIED"
EVENT_REPORT_REJECTED = "REPORT_REJECTED"
EVENT_MANUAL_CHECK = "MANUAL_CHECK"
EVENT_NCR_OPEN = "NCR_OPEN"


def log_event(
    db: Session,
    event_type: str,
    *,
    operator_id: Optional[int] = None,
    machine_id: Optional[int] = None,
    shift_id: Optional[int] = None,
    run_id: Optional[int] = None,
    payload: Optional[Dict[str, Any]] = None,
    occurred_at: Optional[datetime] = None,
) -> Optional[models.OperatorEvent]:
    """Append one event (best-effort; never raises into the caller)."""
    try:
        row = models.OperatorEvent(
            occurred_at=occurred_at or datetime.now(timezone.utc),
            operator_id=operator_id,
            machine_id=machine_id,
            shift_id=shift_id,
            run_id=run_id,
            event_type=event_type,
            payload=payload or {},
        )
        db.add(row)
        db.flush()
        return row
    except Exception:  # noqa: BLE001
        logger.warning("could not log operator event %s", event_type, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# fact computation
# ---------------------------------------------------------------------------

def _effective_rated(machine: Optional[models.Machine]) -> int:
    if machine is not None and machine.rated_rods_per_min:
        return opf.effective_rated_speed(machine.rated_rods_per_min)
    return opf.DEFAULT_RATED_RODS_PER_MIN


def _previous_counter(db: Session, run: models.ProductionRun) -> Optional[float]:
    """The end counter of the previous closed run on the same machine."""
    if run.end_counter is None:
        return None
    prev = (
        db.query(models.ProductionRun)
        .filter(
            models.ProductionRun.machine_id == run.machine_id,
            models.ProductionRun.end_counter.isnot(None),
            models.ProductionRun.id != run.id,
            models.ProductionRun.ended_at <= run.started_at,
        )
        .order_by(models.ProductionRun.ended_at.desc())
        .first()
    )
    return float(prev.end_counter) if prev is not None else None


def _gather_inputs(db: Session, run: models.ProductionRun) -> Dict[str, Any]:
    """Collect every DB input the pure compute_facts needs."""
    shift = db.get(models.ShiftSession, run.shift_id) if run.shift_id else None
    machine_id = run.machine_id or (shift.machine_id if shift else None)
    machine = db.get(models.Machine, machine_id) if machine_id else None

    duration_min = None
    if run.ended_at is not None and run.started_at is not None:
        duration_min = max(0.0, (run.ended_at - run.started_at).total_seconds() / 60.0)

    rods_produced: Optional[int] = None
    counter_delta = None
    if run.end_counter is not None:
        prev = _previous_counter(db, run)
        if prev is not None:
            counter_delta = int(float(run.end_counter) - prev)
    report = db.get(models.ProductionReport, run.report_id) if run.report_id else None
    if counter_delta is not None and counter_delta >= 0:
        rods_produced = counter_delta
    elif report is not None and report.produced_rods:
        rods_produced = int(report.produced_rods)

    # Waste: reason-coded scrap logs are authoritative; fall back to the
    # operator-entered report waste when the shift sent no scrap rows.
    scrap_rows = (
        db.query(models.ScrapLog)
        .filter(models.ScrapLog.run_id == run.id)
        .all()
    )
    scrap_by_reason: Dict[str, float] = {}
    for s in scrap_rows:
        reason = (s.reason_code or "UNSPECIFIED").strip() or "UNSPECIFIED"
        scrap_by_reason[reason] = scrap_by_reason.get(reason, 0.0) + float(s.qty_kg or 0)
    waste_kg = sum(scrap_by_reason.values()) or None
    if waste_kg is None and report is not None:
        waste_kg = float(report.waste_kg or 0) or None

    input_kg = (
        db.query(func.sum(models.MaterialLog.qty_kg))
        .filter(models.MaterialLog.run_id == run.id)
        .scalar()
    )
    input_kg = float(input_kg) if input_kg else None
    if input_kg is None and report is not None:
        totals = (
            float(report.total_acetate or 0)
            + float(report.total_paper or 0)
            + float(report.total_pva or 0)
            + float(report.total_hm or 0)
            + float(report.total_triacetin or 0)
        )
        input_kg = totals or None

    # Quality: reuse the canonical run summary (rod stats + verdicts).
    summary = aggregation.compute_run_summary(db, run)
    pass_rates: Dict[str, Optional[float]] = {}
    for name, p in (summary.get("parameters") or {}).items():
        rate = p.get("pass_rate") if isinstance(p, dict) else None
        pass_rates[name] = float(rate) if rate is not None else None

    checks_count = (
        db.query(func.count(models.ManualQualityCheck.id))
        .filter(
            models.ManualQualityCheck.mo_id == run.id,
            models.ManualQualityCheck.voided_at.is_(None),
        )
        .scalar()
    ) or 0
    checks_expected = None
    if machine is not None and machine.reminder_interval_minutes:
        interval = max(1, int(machine.reminder_interval_minutes))
        if duration_min is not None:
            checks_expected = max(1.0, duration_min / interval)

    ncr_count = (
        db.query(func.count(models.NonConformityReport.id))
        .filter(models.NonConformityReport.run_id == run.id)
        .scalar()
    ) or 0

    return {
        "shift": shift,
        "machine": machine,
        "duration_min": duration_min,
        "rated_rods_per_min": machine.rated_rods_per_min if machine else None,
        "rods_produced": rods_produced,
        "input_kg": input_kg,
        "waste_kg": waste_kg,
        "scrap_by_reason": scrap_by_reason,
        "rods_tested": summary.get("rods_total"),
        "rods_rejected": summary.get("rods_rejected"),
        "quality_status": summary.get("status"),
        "parameter_pass_rates": pass_rates,
        "manual_checks_count": int(checks_count),
        "manual_checks_expected": checks_expected,
        "ncr_count": int(ncr_count),
    }


def _fingerprint(data: Dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, default=str).encode()
    ).hexdigest()


def upsert_run_facts(db: Session, run: models.ProductionRun) -> Optional[models.OperatorPerformance]:
    """(Re)compute and upsert the fact row for one run. Never raises."""
    try:
        inputs = _gather_inputs(db, run)
        facts = opf.compute_facts(
            duration_min=inputs["duration_min"],
            rated_rods_per_min=inputs["rated_rods_per_min"],
            rods_produced=inputs["rods_produced"],
            input_kg=inputs["input_kg"],
            waste_kg=inputs["waste_kg"],
            scrap_by_reason=inputs["scrap_by_reason"],
            rods_tested=inputs["rods_tested"],
            rods_rejected=inputs["rods_rejected"],
            quality_status=inputs["quality_status"],
            parameter_pass_rates=inputs["parameter_pass_rates"],
            manual_checks_count=inputs["manual_checks_count"],
            manual_checks_expected=inputs["manual_checks_expected"],
            ncr_count=inputs["ncr_count"],
        )
        shift: Optional[models.ShiftSession] = inputs["shift"]
        operator_id = run.operator_id or (shift.operator_id if shift else None)
        machine_id = run.machine_id or (shift.machine_id if shift else None)
        occurred_day = run.started_at.date() if run.started_at is not None else None

        row = (
            db.query(models.OperatorPerformance)
            .filter(models.OperatorPerformance.run_id == run.id)
            .first()
        )
        fingerprint = _fingerprint(
            {**facts, "operator_id": operator_id, "machine_id": machine_id}
        )
        if row is None:
            row = models.OperatorPerformance(run_id=run.id)
            db.add(row)
        elif row.input_fingerprint == fingerprint and not row.is_stale:
            return row

        row.operator_id = operator_id
        row.machine_id = machine_id
        row.po_id = run.po_id
        row.shift_id = run.shift_id
        row.shift_name = shift.shift_name if shift else None
        row.occurred_day = occurred_day
        row.started_at = run.started_at
        row.ended_at = run.ended_at
        for key, value in facts.items():
            setattr(row, key, value)
        row.input_fingerprint = fingerprint
        row.is_stale = False
        if row.input_fingerprint != fingerprint:
            row.version = (row.version or 1) + 1
        row.updated_at = datetime.now(timezone.utc)
        db.flush()
        return row
    except Exception:  # noqa: BLE001
        logger.warning(
            "could not compute operator facts for run %s",
            getattr(run, "id", "?"), exc_info=True,
        )
        return None


def recompute_shift(db: Session, shift_id: int) -> int:
    """Recompute facts for every run of a shift; returns the run count."""
    runs = (
        db.query(models.ProductionRun)
        .filter(models.ProductionRun.shift_id == shift_id)
        .order_by(models.ProductionRun.seq)
        .all()
    )
    for run in runs:
        upsert_run_facts(db, run)
    return len(runs)


def flag_stale(db: Session, machine_id: Optional[int] = None) -> int:
    """Flag fact rows for later recomputation by the worker."""
    query = db.query(models.OperatorPerformance)
    if machine_id is not None:
        query = query.filter(models.OperatorPerformance.machine_id == machine_id)
    rows = query.all()
    for row in rows:
        row.is_stale = True
    db.flush()
    return len(rows)


def recompute_stale(db: Session, limit: int = 200) -> int:
    """Worker entry: recompute rows flagged stale; returns the processed count."""
    rows = (
        db.query(models.OperatorPerformance)
        .filter(models.OperatorPerformance.is_stale.is_(True))
        .limit(limit)
        .all()
    )
    processed = 0
    for row in rows:
        run = db.get(models.ProductionRun, row.run_id)
        if run is None:
            row.is_stale = False
            db.flush()
            continue
        upsert_run_facts(db, run)
        processed += 1
    db.commit()
    return processed


def backfill(db: Session, dry_run: bool = False) -> Dict[str, int]:
    """One-shot backfill over every CLOSED run (additive; used by the script)."""
    runs = (
        db.query(models.ProductionRun)
        .filter(models.ProductionRun.ended_at.isnot(None))
        .order_by(models.ProductionRun.id)
        .all()
    )
    created = updated = 0
    for run in runs:
        existing = (
            db.query(models.OperatorPerformance)
            .filter(models.OperatorPerformance.run_id == run.id)
            .first()
        )
        if dry_run:
            if existing is None:
                created += 1
            else:
                updated += 1
            continue
        row = upsert_run_facts(db, run)
        if row is not None:
            if existing is None:
                created += 1
            else:
                updated += 1
        if (created + updated) % 500 == 0:
            db.commit()
    if not dry_run:
        db.commit()
    return {"runs": len(runs), "created": created, "updated": updated, "dry_run": dry_run}
