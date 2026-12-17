"""Plausibility checks for production reports.

Soft warnings, never a block: the operator sees them before sending a report
and may fix the values or confirm them; the manager sees the same list on the
report ("Attention"), including whether the operator confirmed.

Rules and thresholds were calibrated on 486 reports (Jul-Dec 2026): together
they flag ~16 % of reports. Norms (median material use and waste per million
rods) come from the last 180 days of reports and are cached for an hour.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app import models

# --- thresholds ------------------------------------------------------------
COUNTER_GAP_PCT = 6.0          # |counter - rods| / counter
COUNTER_GAP_MEDIAN_FACTOR = 4  # ...and above 4x the machine's usual gap
EFF_MIN, EFF_MAX = 20.0, 100.0
ACETATE_BAND = (0.75, 1.30)    # x product norm (kg per million rods)
PAPER_BAND = (0.50, 2.00)
WASTE_FACTOR, WASTE_PLUS = 4.0, 8.0  # > max(4x norm, norm + 8 kg) per M rods
MIN_RODS = 50_000              # below this, counter/efficiency checks are skipped
# Start-up waste and whole paper bobbins make ratios meaningless on short runs.
MIN_RODS_ACETATE = 300_000
MIN_RODS_PAPER_WASTE = 500_000
WASTE_MIN_KG = 15.0
MIN_SAMPLES = 5                # a norm needs at least this many reports
NORM_DAYS = 180
CACHE_SECONDS = 3600

_cache: Dict[str, Any] = {"at": 0.0, "norms": None}


def _num(v) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def _product_key(machine, diameter, length) -> tuple:
    d = _num(diameter)
    ln = _num(length)
    return (str(machine or ""), round(d, 2) if d is not None else None,
            round(ln) if ln is not None else None)


def compute_norms(db: Session) -> Dict[str, Any]:
    """Medians per machine / product over the last NORM_DAYS of reports."""
    since = (date.today() - timedelta(days=NORM_DAYS)).isoformat()
    R = models.ProductionReport
    rows = (
        db.query(R.machine_name, R.diameter, R.length, R.produced_rods,
                 R.machine_counter, R.waste_kg, R.total_acetate, R.total_paper)
        .filter(R.report_date >= since, R.is_archived.isnot(True),
                R.is_deleted.isnot(True), R.status != "obsolete")
        .all()
    )
    gap, waste = {}, {}
    acetate, paper = {}, {}
    for m, dia, ln, rods, ctr, w, ac, pa in rows:
        rods, ctr = _num(rods) or 0, _num(ctr) or 0
        if ctr > 0 and rods > 0:
            gap.setdefault(m, []).append(abs(ctr - rods) / ctr * 100)
        if rods < MIN_RODS:
            continue
        mio = rods / 1e6
        key = _product_key(m, dia, ln)
        for bucket, k, val in ((waste, m, w), (acetate, key, ac), (paper, key, pa)):
            v = _num(val)
            if v and v > 0:
                bucket.setdefault(k, []).append(v / mio)

    def med(d):
        return {k: statistics.median(v) for k, v in d.items() if len(v) >= MIN_SAMPLES}

    return {"gap": med(gap), "waste": med(waste), "acetate": med(acetate), "paper": med(paper)}


def get_norms(db: Session) -> Dict[str, Any]:
    now = time.time()
    if _cache["norms"] is None or now - _cache["at"] > CACHE_SECONDS:
        _cache["norms"] = compute_norms(db)
        _cache["at"] = now
    return _cache["norms"]


def _materials(values: Dict[str, Any]) -> Dict[str, list]:
    mats = {k: values.get(k) for k in ("acetate_list", "paper_list", "pva_list", "hm_list", "tri_list")
            if isinstance(values.get(k), list)}
    if not mats and values.get("materials_json"):
        try:
            mats = json.loads(values["materials_json"]) or {}
        except (TypeError, ValueError):
            mats = {}
    return mats


def check_values(values: Dict[str, Any], norms: Dict[str, Any]) -> List[Dict[str, str]]:
    """Return [{code, message}] for one report (payload or stored row as dict)."""
    out: List[Dict[str, str]] = []

    def add(code, msg):
        out.append({"code": code, "message": msg})

    machine = values.get("machine_name")
    rods = _num(values.get("produced_rods")) or 0
    ctr = _num(values.get("machine_counter")) or 0
    eff = _num(values.get("machine_efficiency"))
    mo = str(values.get("mo_number") or values.get("po_number") or "").strip()

    if not mo or mo == "Unknown":
        add("no_mo", "No manufacturing order selected.")

    if ctr > 0 and rods >= MIN_RODS:
        gap = (ctr - rods) / ctr * 100
        usual = norms.get("gap", {}).get(machine, 0.0)
        limit = max(COUNTER_GAP_PCT, COUNTER_GAP_MEDIAN_FACTOR * usual)
        if abs(gap) > limit:
            add("counter_gap",
                f"Machine counter {ctr:,.0f} and produced rods {rods:,.0f} differ by "
                f"{gap:+.1f}% (usual on {machine}: about {usual:.1f}%). "
                "Check the counter, boxes and rods per box for a missing or extra digit.")

    if eff is not None and rods >= MIN_RODS and not (EFF_MIN <= eff <= EFF_MAX):
        add("efficiency", f"Efficiency {eff:g}% is outside {EFF_MIN:g}-{EFF_MAX:g}%.")

    if rods >= MIN_RODS:
        mio = rods / 1e6
        key = _product_key(machine, values.get("diameter"), values.get("length"))
        for code, field, label, band, floor in (
                ("acetate", "total_acetate", "Acetate", ACETATE_BAND, MIN_RODS_ACETATE),
                ("paper", "total_paper", "Paper", PAPER_BAND, MIN_RODS_PAPER_WASTE)):
            if rods < floor:
                continue
            norm = norms.get(code, {}).get(key)
            v = _num(values.get(field))
            if norm and v is not None and v > 0:
                per = v / mio
                if not (band[0] * norm <= per <= band[1] * norm):
                    add(f"{code}_norm",
                        f"{label} use {v:g} for {rods:,.0f} rods is {per / norm * 100:.0f}% of the "
                        f"usual for this product on {machine}. Check start/stop readings and rolls.")
        wnorm = norms.get("waste", {}).get(machine)
        w = _num(values.get("waste_kg"))
        if (wnorm and w is not None and rods >= MIN_RODS_PAPER_WASTE and w >= WASTE_MIN_KG
                and w / mio > max(WASTE_FACTOR * wnorm, wnorm + WASTE_PLUS)):
            add("waste", f"Waste {w:g} kg is much higher than usual on {machine} "
                         f"(about {wnorm * mio:.0f} kg for this output).")

    for lst, items in _materials(values).items():
        for it in items or []:
            s, e = _num(it.get("start")), _num(it.get("stop"))
            if s is not None and e is not None and e > s:
                add("material_reading",
                    f"{lst.replace('_list', '').capitalize()} {it.get('type') or ''}: "
                    f"stop {e:g} is greater than start {s:g}.")
    return out


def check_report(db: Session, values: Dict[str, Any]) -> List[Dict[str, str]]:
    return check_values(values, get_norms(db))


def report_to_values(report: "models.ProductionReport") -> Dict[str, Any]:
    return {c.name: getattr(report, c.name) for c in report.__table__.columns}
