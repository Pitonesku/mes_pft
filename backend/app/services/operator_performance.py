"""Operator performance KPI math (pure - no DB / framework imports).

Raw, explainable KPIs per production run (v1: no composite scores):

* efficiency  = rods produced / (duration_min * rated rods/min)  [THEORETICAL]
* waste rate  = waste kg / material input kg
* waste per million rods
* reject rate = rejected rods / tested rods
* quality compliance = mean of the per-parameter pass rates
* manual test adherence = checks recorded / checks expected (from the
  per-machine reminder interval)

Kept pure so the pipeline stays thin and the math is unit-testable, exactly
like ``quality_stats``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

DEFAULT_RATED_RODS_PER_MIN = 4700

# Parameters whose pass rates feed the quality-compliance percentage.
COMPLIANCE_PARAMETERS = ("pd", "diameter", "weight", "hardness", "length")


def _f(value: Optional[Any]) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round(value: Optional[float], digits: int) -> Optional[float]:
    return round(value, digits) if value is not None else None


def effective_rated_speed(rated_rods_per_min: Optional[int]) -> int:
    """Per-machine rated speed with the system default fallback."""
    if rated_rods_per_min and rated_rods_per_min > 0:
        return int(rated_rods_per_min)
    return DEFAULT_RATED_RODS_PER_MIN


def compute_facts(
    *,
    duration_min: Optional[float],
    rated_rods_per_min: Optional[int],
    rods_produced: Optional[int],
    input_kg: Optional[float],
    waste_kg: Optional[float],
    scrap_by_reason: Optional[Dict[str, float]],
    rods_tested: Optional[int],
    rods_rejected: Optional[int],
    quality_status: Optional[str],
    parameter_pass_rates: Optional[Dict[str, Optional[float]]],
    manual_checks_count: Optional[int],
    manual_checks_expected: Optional[float],
    ncr_count: Optional[int],
) -> Dict[str, Any]:
    """Compute the raw KPI facts for one production run."""
    duration = _f(duration_min)
    rated = effective_rated_speed(rated_rods_per_min)
    rods = rods_produced
    rods_expected = int(duration * rated) if duration is not None else None

    efficiency = None
    if rods is not None and rods_expected:
        efficiency = rods / rods_expected * 100.0

    input_k = _f(input_kg)
    waste_k = _f(waste_kg)
    waste_rate = None
    if waste_k is not None and input_k:
        waste_rate = waste_k / input_k * 100.0
    waste_pm = None
    if waste_k is not None and rods:
        waste_pm = waste_k / rods * 1_000_000.0

    tested = rods_tested
    rejected = rods_rejected
    reject_rate = None
    if rejected is not None and tested:
        reject_rate = rejected / tested * 100.0

    rates = parameter_pass_rates or {}
    compliance_vals = [
        v for k, v in rates.items()
        if k in COMPLIANCE_PARAMETERS and v is not None
    ]
    compliance = (
        sum(compliance_vals) / len(compliance_vals) * 100.0
        if compliance_vals else None
    )

    checks = manual_checks_count
    expected = _f(manual_checks_expected)
    adherence = None
    if checks is not None and expected and expected > 0:
        adherence = min(100.0, checks / expected * 100.0)

    return {
        "duration_min": _round(duration, 2),
        "rated_rods_per_min": rated,
        "rods_produced": rods,
        "rods_expected": rods_expected,
        "efficiency_pct": _round(efficiency, 2),
        "input_kg": _round(input_k, 3),
        "waste_kg": _round(waste_k, 3),
        "scrap_by_reason": scrap_by_reason or {},
        "waste_rate_pct": _round(waste_rate, 3),
        "waste_per_million": _round(waste_pm, 2),
        "rods_tested": tested,
        "rods_rejected": rejected,
        "reject_rate_pct": _round(reject_rate, 3),
        "quality_status": quality_status,
        "quality_compliance_pct": _round(compliance, 2),
        "parameter_pass_rates": rates,
        "manual_checks_count": checks,
        "manual_checks_expected": _round(expected, 2),
        "manual_adherence_pct": _round(adherence, 2),
        "ncr_count": ncr_count,
    }


def _worst_status(statuses: List[Optional[str]]) -> Optional[str]:
    order = {"FAIL": 3, "WARN": 2, "PASS": 1}
    best: Optional[str] = None
    best_rank = 0
    for s in statuses:
        rank = order.get((s or "").upper(), 0)
        if rank > best_rank:
            best, best_rank = s, rank
    return best


def aggregate_facts(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Roll a set of run-fact dicts up into a single totals dict.

    Additive facts are summed; rates are re-derived from the sums (never
    averaged) so aggregation stays mathematically honest.
    """
    sums: Dict[str, Optional[float]] = {
        "duration_min": None,
        "rods_produced": None,
        "rods_expected": None,
        "input_kg": None,
        "waste_kg": None,
        "rods_tested": None,
        "rods_rejected": None,
        "manual_checks_count": None,
        "manual_checks_expected": None,
        "ncr_count": None,
    }
    scrap: Dict[str, float] = {}
    statuses: List[Optional[str]] = []
    pass_rates: Dict[str, List[float]] = {}
    for row in rows:
        for key in sums:
            value = _f(row.get(key))
            if value is None:
                continue
            sums[key] = (sums[key] or 0.0) + value
        for reason, kg in (row.get("scrap_by_reason") or {}).items():
            v = _f(kg)
            if v is not None:
                scrap[str(reason)] = scrap.get(str(reason), 0.0) + v
        statuses.append(row.get("quality_status"))
        for param, rate in (row.get("parameter_pass_rates") or {}).items():
            v = _f(rate)
            if v is not None:
                pass_rates.setdefault(str(param), []).append(v)

    rods = int(sums["rods_produced"]) if sums["rods_produced"] is not None else None
    rods_expected = int(sums["rods_expected"]) if sums["rods_expected"] is not None else None
    input_k = sums["input_kg"]
    waste_k = sums["waste_kg"]
    tested = int(sums["rods_tested"]) if sums["rods_tested"] is not None else None
    rejected = int(sums["rods_rejected"]) if sums["rods_rejected"] is not None else None
    checks = int(sums["manual_checks_count"]) if sums["manual_checks_count"] is not None else None
    expected = sums["manual_checks_expected"]

    efficiency = None
    if rods is not None and rods_expected:
        efficiency = rods / rods_expected * 100.0
    waste_rate = None
    if waste_k is not None and input_k:
        waste_rate = waste_k / input_k * 100.0
    waste_pm = None
    if waste_k is not None and rods:
        waste_pm = waste_k / rods * 1_000_000.0
    reject_rate = None
    if rejected is not None and tested:
        reject_rate = rejected / tested * 100.0
    compliance = None
    if pass_rates:
        means = [sum(v) / len(v) for v in pass_rates.values() if v]
        if means:
            compliance = sum(means) / len(means) * 100.0
    adherence = None
    if checks is not None and expected and expected > 0:
        adherence = min(100.0, checks / expected * 100.0)

    return {
        "runs": len(rows),
        "duration_min": _round(sums["duration_min"], 2),
        "rods_produced": rods,
        "rods_expected": rods_expected,
        "efficiency_pct": _round(efficiency, 2),
        "input_kg": _round(input_k, 3),
        "waste_kg": _round(waste_k, 3),
        "scrap_by_reason": scrap,
        "waste_rate_pct": _round(waste_rate, 3),
        "waste_per_million": _round(waste_pm, 2),
        "rods_tested": tested,
        "rods_rejected": rejected,
        "reject_rate_pct": _round(reject_rate, 3),
        "quality_status": _worst_status(statuses),
        "quality_compliance_pct": _round(compliance, 2),
        "parameter_pass_rates": {
            k: round(sum(v) / len(v), 4) for k, v in pass_rates.items() if v
        },
        "manual_checks_count": checks,
        "manual_checks_expected": _round(expected, 2),
        "manual_adherence_pct": _round(adherence, 2),
        "ncr_count": int(sums["ncr_count"] or 0),
    }
