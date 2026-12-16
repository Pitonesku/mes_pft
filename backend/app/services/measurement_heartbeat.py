"""Auto-measurement heartbeat evaluation (pure - no DB / framework imports).

Decides whether the operator should be alerted about automatic (station)
measurements for a machine's open order:

* ``stale``    - no station measurement AT ALL for longer than the configured
                 interval (opt-in per machine, auto_measurement_alarm_minutes);
* ``mismatch`` - station measurements ARE arriving but carry an MO number that
                 matches no run of the open shift (link_status MO_MISMATCH) -
                 the classic "wrong order number typed on the measuring
                 station" failure. On by default, per-machine opt-out.

Kept pure so the HTTP endpoint stays thin and the rules are unit-testable,
exactly like ``quality_stats``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

STATUS_NO_SHIFT = "no_shift"
STATUS_OK = "ok"
STATUS_STALE = "stale"
STATUS_MISMATCH = "mismatch"

# J-orders (J101, J103 NWA test ...) are non-production test MOs: while one is
# running, a station still carrying the production MO is expected and harmless,
# so the wrong-MO alert is suppressed for them.
_TEST_MO_PREFIX = "j"


def is_test_mo(mo_ref: Optional[str]) -> bool:
    """True when the MO reference looks like a non-production test order."""
    return (mo_ref or "").strip().lower().startswith(_TEST_MO_PREFIX)


def _positive_int(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    return value if value > 0 else None


def evaluate_heartbeat(
    *,
    now: datetime,
    open_mo: Optional[str],
    last_measurement_at: Optional[datetime],
    mismatch_count_recent: int,
    staleness_minutes: Optional[int],
    mismatch_enabled: bool,
    run_started_at: Optional[datetime],
) -> str:
    """Return the alarm status for the tablet's auto-measurement monitor.

    ``last_measurement_at`` is the newest station measurement timestamp on the
    machine (any link status); ``mismatch_count_recent`` is how many recent
    samples arrived with MO_MISMATCH while the run is open.
    """
    if not open_mo:
        return STATUS_NO_SHIFT

    staleness = _positive_int(staleness_minutes)

    # Grace period: a freshly started run cannot be stale yet (station files
    # can lag a few minutes behind the shift start).
    if staleness and run_started_at is not None:
        if now - run_started_at < timedelta(minutes=staleness):
            staleness = None

    # The wrong-MO signal is the most actionable - surface it first. It only
    # fires when measurements ARE arriving, so it cannot be a network issue.
    if mismatch_enabled and mismatch_count_recent > 0 and not is_test_mo(open_mo):
        return STATUS_MISMATCH

    if staleness and (
        last_measurement_at is None
        or now - last_measurement_at >= timedelta(minutes=staleness)
    ):
        return STATUS_STALE

    return STATUS_OK
