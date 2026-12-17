"""Quality watcher: Telegram alerts for the quality chat.

Rules (thresholds calibrated on Sep-Dec 2026 data with
``scripts/quality_alert_dryrun.py``, set "E": ~2 alerts per 8 measured hours):

* FAR      the latest sample: >= 80 % of rods outside the limits and the median
           more than one tolerance width beyond the nearest limit -> wrong rods,
           wrong station or wrong spec. Once per run and parameter.
* DRIFT    rolling window of the last 100 rods: |mean - nominal| > 0.75 x
           half-tolerance on 3 consecutive samples. Once per run and parameter.
* SPREAD   same window: SD > 1.8 x the usual SD of this machine on this product
           (median sample SD over 180 days) on 3 consecutive samples. Cp against
           the tolerance is NOT used: Cp < 1 is the normal state of M2.
* GAP      run open, the station is in use, no sample for more than 120 min.
* MISMATCH the station sends samples under an order that matches no run of the
           open shift (link_status MO_MISMATCH, same signal as the tablet alarm).

The first 20 min of a run are ignored by DRIFT/SPREAD (warm-up). SPREAD, GAP
and MISMATCH re-fire at most once per 60 min per machine. When a condition
clears, a short "back to normal" message follows.

Settings live in ``system_settings['quality_alerts']``:
``{"enabled": bool, "mode": "shadow"|"live", "chat_id": int}``. Shadow sends
to the superadmin's private chat (INIT_ADMIN_TG_ID) only; live sends to the
quality group set with the bot command /quality_here. Default: disabled.
"""

from __future__ import annotations

import os
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app import models
from app.services import measurement_heartbeat
from app.services.aggregation import load_run_specs

SETTING_KEY = "quality_alerts"
PARAMS = ("diameter", "pd", "weight")
PARAM_LABEL = {"diameter": "Diameter", "pd": "PD", "weight": "Weight"}
PARAM_UNIT = {"diameter": "mm", "pd": "mm WG", "weight": "g"}
ONCE_PER_RUN = ("FAR", "DRIFT")
MAX_SEND_ATTEMPTS = 5


@dataclass(frozen=True)
class AlertConfig:
    drift_k: float = 0.75
    spread_k: float = 1.8
    consec: int = 3
    gap_min: int = 120
    warmup_min: int = 20
    cooldown_min: int = 60
    window: int = 100
    far_share: float = 0.8
    mismatch_window_min: int = 30
    baseline_days: int = 180
    baseline_min_samples: int = 10


# --------------------------------------------------------------------------- #
# Pure rules
# --------------------------------------------------------------------------- #
Spec = Tuple[float, float, float]                  # lower, upper, nominal
Sample = Tuple[datetime, Dict[str, List[float]]]   # produced_at, param -> rod values


def far_detail(vals: Sequence[float], lo: float, hi: float, far_share: float) -> Optional[dict]:
    """FAR when most rods are out and the median sits a full tolerance beyond a limit."""
    if len(vals) < 5:
        return None
    width = hi - lo
    med = statistics.median(vals)
    out = sum(1 for v in vals if v < lo or v > hi) / len(vals)
    if out >= far_share and max(lo - med, med - hi, 0) > width:
        return {"median": med, "lower": lo, "upper": hi, "out_share": out, "n": len(vals)}
    return None


def run_conditions(
    samples: Sequence[Sample],
    specs: Dict[str, Spec],
    usual_sd: Dict[str, Optional[float]],
    run_started_at: datetime,
    now: datetime,
    station_in_use: bool,
    mismatch_recent: int,
    cfg: AlertConfig = AlertConfig(),
) -> Dict[Tuple[str, str], dict]:
    """Return the conditions active NOW for one open run: {(rule, param): details}."""
    active: Dict[Tuple[str, str], dict] = {}
    window: Dict[str, List[float]] = {}
    streak = {}
    last: Dict[str, dict] = {}
    for at, per in samples:
        warm = at - run_started_at < timedelta(minutes=cfg.warmup_min)
        for p, vals in per.items():
            if p not in specs or len(vals) < 5:
                continue
            lo, hi, nom = specs[p]
            half = (hi - lo) / 2
            last[p] = {"far": far_detail(vals, lo, hi, cfg.far_share)}
            win = (window.setdefault(p, []) + list(vals))[-cfg.window:]
            window[p] = win
            if warm or len(win) < 30:
                streak[(p, "D")] = streak[(p, "S")] = 0
                continue
            mean, sd = statistics.fmean(win), statistics.pstdev(win)
            base = usual_sd.get(p)
            drift = abs(mean - nom) > cfg.drift_k * half
            spread = base is not None and base > 0 and sd > cfg.spread_k * base
            streak[(p, "D")] = streak.get((p, "D"), 0) + 1 if drift else 0
            streak[(p, "S")] = streak.get((p, "S"), 0) + 1 if spread else 0
            last[p].update({
                "drift": {"mean": mean, "nominal": nom, "lower": lo, "upper": hi, "n": len(win)},
                "spread": {"sd": sd, "usual": base, "lower": lo, "upper": hi, "n": len(win)},
            })
    for p, info in last.items():
        if info.get("far"):
            active[("FAR", p)] = info["far"]
        if streak.get((p, "D"), 0) >= cfg.consec:
            active[("DRIFT", p)] = dict(info["drift"], samples=streak[(p, "D")])
        if streak.get((p, "S"), 0) >= cfg.consec:
            active[("SPREAD", p)] = dict(info["spread"], samples=streak[(p, "S")])
    if station_in_use:
        last_at = samples[-1][0] if samples else run_started_at
        idle = now - last_at
        if idle > timedelta(minutes=cfg.gap_min):
            active[("GAP", "-")] = {"minutes": int(idle.total_seconds() // 60),
                                    "last_sample_at": last_at.isoformat() if samples else None}
    if mismatch_recent > 0:
        active[("MISMATCH", "-")] = {"samples": mismatch_recent}
    return active


def _fmt(p: str, v: Optional[float]) -> str:
    if v is None:
        return "?"
    return f"{v:.0f}" if p == "pd" else f"{v:.3f}"


def _local(ts: Optional[str]) -> str:
    if not ts:
        return "-"
    return datetime.fromisoformat(ts).astimezone().strftime("%H:%M")


def format_alert(rule: str, param: str, d: dict, head: str) -> str:
    label, unit = PARAM_LABEL.get(param, param), PARAM_UNIT.get(param, "")
    if rule == "FAR":
        return (f"🚨 {head}\n{label} far out of spec: median {_fmt(param, d['median'])} {unit} "
                f"(spec {_fmt(param, d['lower'])}-{_fmt(param, d['upper'])}), "
                f"{d['out_share']:.0%} of {d['n']} rods out.\n"
                "Wrong rods, wrong station or wrong spec? Check the order on the station and the spec.")
    if rule == "DRIFT":
        return (f"⚠️ {head}\n{label} drifting: mean of the last {d['n']} rods {_fmt(param, d['mean'])} {unit}, "
                f"nominal {_fmt(param, d['nominal'])} (spec {_fmt(param, d['lower'])}-{_fmt(param, d['upper'])}), "
                f"{d['samples']} samples in a row.")
    if rule == "SPREAD":
        ratio = d["sd"] / d["usual"] if d.get("usual") else 0
        return (f"⚠️ {head}\n{label} spread too high: SD {d['sd']:.4f} over the last {d['n']} rods, "
                f"usually {d['usual']:.4f} for this product ({ratio:.1f}x), {d['samples']} samples in a row.")
    if rule == "GAP":
        return (f"⏱ {head}\nNo automatic measurements for {d['minutes']} min "
                f"(last sample {_local(d.get('last_sample_at'))}). Machine stopped or station not measuring?")
    if rule == "MISMATCH":
        return (f"❗ {head}\nThe station is sending measurements under another order "
                f"({d['samples']} sample(s) in the last 30 min). Check the order number on the station.")
    return f"{head}\n{rule} {param}"


def format_resolved(rule: str, param: str, head: str) -> str:
    what = {"GAP": "Measurements resumed", "MISMATCH": "Station order matches again"}.get(
        rule, f"{PARAM_LABEL.get(param, param)} back to normal")
    return f"✅ {head}\n{what}."


# --------------------------------------------------------------------------- #
# Settings and delivery
# --------------------------------------------------------------------------- #
def get_settings(db: Session) -> dict:
    row = db.get(models.SystemSetting, SETTING_KEY)
    value = dict(row.value or {}) if row is not None else {}
    value.setdefault("enabled", False)
    value.setdefault("mode", "shadow")
    value.setdefault("chat_id", None)
    return value


def save_settings(db: Session, **changes) -> dict:
    row = db.get(models.SystemSetting, SETTING_KEY)
    value = get_settings(db)
    value.update(changes)
    if row is None:
        db.add(models.SystemSetting(key=SETTING_KEY, value=value))
    else:
        row.value = value
    db.commit()
    return value


def target_chats(settings: dict) -> List[str]:
    if settings.get("mode") == "live":
        return [str(settings["chat_id"])] if settings.get("chat_id") else []
    owner = os.getenv("INIT_ADMIN_TG_ID", "").strip()
    return [owner] if owner else []


def telegram_sender(chat_id: str, message: str) -> None:
    import requests
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    res = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": chat_id, "text": message}, timeout=10)
    if res.status_code != 200:
        raise RuntimeError(f"Telegram {res.status_code}: {res.text[:200]}")


def _send(chats: List[str], message: str, sender: Callable[[str, str], None]) -> Optional[str]:
    if not chats:
        return "no target chat (set the quality group with /quality_here)"
    errors = []
    for chat in chats:
        try:
            sender(chat, message)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    return "; ".join(errors) or None


# --------------------------------------------------------------------------- #
# Database side
# --------------------------------------------------------------------------- #
_spec_cache: Dict[int, Dict[str, Spec]] = {}
_baseline_cache: Dict[tuple, Tuple[Optional[float], datetime]] = {}


def _run_specs(db: Session, run: models.ProductionRun) -> Dict[str, Spec]:
    if run.id in _spec_cache and run.ended_at is not None:
        return _spec_cache[run.id]
    out: Dict[str, Spec] = {}
    for p, sp in load_run_specs(db, run).items():
        if p in PARAMS and sp.lower is not None and sp.upper is not None and sp.upper > sp.lower:
            nom = sp.nominal if sp.nominal is not None else (sp.lower + sp.upper) / 2
            out[p] = (float(sp.lower), float(sp.upper), float(nom))
    _spec_cache[run.id] = out
    return out


def usual_sd(db: Session, machine_id: int, param: str, spec: Spec, now: datetime,
             cfg: AlertConfig = AlertConfig()) -> Optional[float]:
    """Median per-sample SD of this machine on runs with the same limits (cached 6 h)."""
    key = (machine_id, param, round(spec[0], 4), round(spec[1], 4))
    hit = _baseline_cache.get(key)
    if hit and now - hit[1] < timedelta(hours=6):
        return hit[0]
    runs = (db.query(models.ProductionRun)
            .filter(models.ProductionRun.machine_id == machine_id,
                    models.ProductionRun.started_at >= now - timedelta(days=cfg.baseline_days))
            .all())
    ids = [r.id for r in runs
           if (s := _run_specs(db, r).get(param)) and (round(s[0], 4), round(s[1], 4)) == key[2:]]
    value = None
    if ids:
        sds = [row[0] for row in db.execute(text(
            f"select stddev_pop(m.{param}) from quality_measurements m "
            "join quality_samples s on s.id = m.sample_id "
            "where m.run_id = any(:ids) and s.is_triacetin is false and s.kind = 'PRODUCTION' "
            f"and m.{param} is not null group by m.sample_id having count(*) >= 5"),
            {"ids": ids}) if row[0] is not None]
        if len(sds) >= cfg.baseline_min_samples:
            value = float(statistics.median(sds))
    _baseline_cache[key] = (value, now)
    return value


def _run_samples(db: Session, run_id: int) -> List[Sample]:
    samples = (db.query(models.QualitySample)
               .filter(models.QualitySample.run_id == run_id,
                       models.QualitySample.is_triacetin.is_(False),
                       models.QualitySample.kind == "PRODUCTION")
               .order_by(models.QualitySample.produced_at).all())
    if not samples:
        return []
    by_sample: Dict[int, Dict[str, List[float]]] = {s.id: {} for s in samples}
    rows = (db.query(models.QualityMeasurement)
            .filter(models.QualityMeasurement.sample_id.in_(list(by_sample))).all())
    for r in rows:
        for p in PARAMS:
            v = getattr(r, p)
            if v is not None:
                by_sample[r.sample_id].setdefault(p, []).append(float(v))
    return [(s.produced_at, by_sample[s.id]) for s in samples]


def _head(db: Session, run: models.ProductionRun, machine: models.Machine) -> str:
    brand = (db.query(models.QualitySample.brand)
             .filter(models.QualitySample.run_id == run.id, models.QualitySample.brand.isnot(None))
             .order_by(models.QualitySample.produced_at.desc()).limit(1).scalar())
    mo = (run.mo_ref or "?").strip()
    return f"{machine.name} · {mo}" + (f" ({brand})" if brand else "")


def tick(db: Session, now: Optional[datetime] = None, sender: Callable[[str, str], None] = telegram_sender,
         cfg: AlertConfig = AlertConfig()) -> dict:
    """One watcher pass: evaluate open runs, fire/resolve alerts, deliver. Returns counters."""
    now = now or datetime.now(timezone.utc)
    settings = get_settings(db)
    stats = {"fired": 0, "resolved": 0, "sent": 0, "errors": 0}
    if not settings.get("enabled"):
        return stats
    chats = target_chats(settings)
    prefix = "[test] " if settings.get("mode") != "live" else ""

    open_runs = (db.query(models.ProductionRun)
                 .filter(models.ProductionRun.ended_at.is_(None), models.ProductionRun.machine_id.isnot(None))
                 .all())
    open_ids = {r.id for r in open_runs}

    # Alerts of runs that closed: resolve silently.
    for a in db.query(models.QualityAlert).filter(models.QualityAlert.resolved_at.is_(None)).all():
        if a.run_id not in open_ids:
            a.resolved_at = now

    for run in open_runs:
        machine = db.get(models.Machine, run.machine_id)
        if machine is None:
            continue
        specs = _run_specs(db, run)
        samples = _run_samples(db, run.id)
        base = {p: usual_sd(db, machine.id, p, s, now, cfg) for p, s in specs.items()}
        station_in_use = bool(samples) or bool(
            db.query(func.count(models.QualitySample.id))
            .filter(models.QualitySample.machine_id == machine.id,
                    models.QualitySample.produced_at >= now - timedelta(hours=24)).scalar())
        mismatch = 0
        if machine.auto_measurement_mismatch_enabled and not measurement_heartbeat.is_test_mo(run.mo_ref):
            mismatch = (db.query(func.count(models.QualitySample.id))
                        .filter(models.QualitySample.machine_id == machine.id,
                                models.QualitySample.link_status == "MO_MISMATCH",
                                models.QualitySample.produced_at >= now - timedelta(minutes=cfg.mismatch_window_min))
                        .scalar()) or 0
        active = run_conditions(samples, specs, base, run.started_at, now, station_in_use, int(mismatch), cfg)
        head = _head(db, run, machine)

        open_alerts = {(a.rule, a.parameter): a for a in db.query(models.QualityAlert).filter(
            models.QualityAlert.run_id == run.id, models.QualityAlert.resolved_at.is_(None))}
        for key, alert in open_alerts.items():
            if key not in active:
                alert.resolved_at = now
                stats["resolved"] += 1
                if alert.sent_at is not None:
                    _send(chats, prefix + format_resolved(alert.rule, alert.parameter, head), sender)

        for (rule, param), details in active.items():
            if (rule, param) in open_alerts:
                continue
            q = db.query(models.QualityAlert).filter(models.QualityAlert.rule == rule,
                                                     models.QualityAlert.parameter == param)
            if rule in ONCE_PER_RUN:
                if q.filter(models.QualityAlert.run_id == run.id).first() is not None:
                    continue
            elif q.filter(models.QualityAlert.machine_id == machine.id,
                          models.QualityAlert.fired_at > now - timedelta(minutes=cfg.cooldown_min)).first():
                continue
            db.add(models.QualityAlert(
                machine_id=machine.id, run_id=run.id, rule=rule, parameter=param, fired_at=now,
                message=format_alert(rule, param, details, head), details=details,
                mode=settings.get("mode") or "shadow", send_attempts=0))
            stats["fired"] += 1
    db.flush()

    for a in (db.query(models.QualityAlert)
              .filter(models.QualityAlert.sent_at.is_(None), models.QualityAlert.resolved_at.is_(None),
                      models.QualityAlert.send_attempts < MAX_SEND_ATTEMPTS)
              .order_by(models.QualityAlert.id)):
        a.send_attempts += 1
        error = _send(chats, prefix + a.message, sender)
        if error:
            a.last_error = error
            stats["errors"] += 1
        else:
            a.sent_at, a.last_error = now, None
            stats["sent"] += 1
    db.commit()
    return stats
