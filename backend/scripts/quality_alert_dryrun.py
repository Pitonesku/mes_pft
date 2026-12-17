"""Dry run of the proposed quality Telegram alerts over historical data (read-only).

One pass over the data, then several threshold sets are compared, so the
false-alarm rate can be tuned before anything is sent.

Rules (per machine, PRODUCTION samples, triacetin batches excluded):
  FAR     one sample: >= 80 % of rods outside the limits and the median more
          than one tolerance width beyond the nearest limit (wrong rods /
          wrong station / wrong spec). Fires at once.
  DRIFT   rolling window (last 100 rods of the run): |mean - nominal| >
          drift_k x half-tolerance on `consec` consecutive samples.
  SPREAD  same window: sd > spread_k x the usual sd of this machine on this
          product (median sample sd over the period) on `consec` samples.
  GAP     no sample for more than gap_min minutes while the run is open
          (only runs that had samples, i.e. the station was in use).
Warm-up: the first 20 min of a run are ignored by DRIFT/SPREAD.
Cooldown: one message per machine + rule + parameter per 60 min; with
once_per_run, FAR and DRIFT fire once per run and parameter.

Usage (from C:\\MES_System\\backend, MES venv):
  python scripts/quality_alert_dryrun.py [since=2026-09-01] [examples=CONFIG]
"""
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")
from sqlalchemy import text  # noqa: E402

from app import models  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.services.aggregation import load_run_specs  # noqa: E402

PARAMS = ("diameter", "pd", "weight")
WINDOW, WARMUP_MIN, COOLDOWN_MIN = 100, 20, 60
CONFIGS = {
    "A strict-tol": dict(drift_k=0.5, spread_k=None, consec=2, gap_min=45),
    "B baseline": dict(drift_k=0.5, spread_k=1.5, consec=2, gap_min=60),
    "C calm": dict(drift_k=0.75, spread_k=1.8, consec=3, gap_min=90),
    "D calm+": dict(drift_k=1.0, spread_k=2.0, consec=3, gap_min=120),
    "E proposed": dict(drift_k=0.75, spread_k=1.8, consec=3, gap_min=120, once_per_run=True),
}
args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
since = args.get("since", "2026-09-01")

db = SessionLocal()
db.execute(text("SET TRANSACTION READ ONLY"))
runs = (db.query(models.ProductionRun)
        .filter(models.ProductionRun.started_at >= since, models.ProductionRun.machine_id.isnot(None))
        .order_by(models.ProductionRun.started_at).all())

# ---- pass 1: per-sample statistics -------------------------------------------
data = []          # per run: dict(run, machine, start, end, samples=[...])
sample_sds = defaultdict(list)   # (machine, param, lo, hi) -> [sample sd]
run_hours = 0.0
for run in runs:
    end = run.ended_at or datetime.now(timezone.utc)
    run_hours += (end - run.started_at).total_seconds() / 3600
    samples = (db.query(models.QualitySample)
               .filter(models.QualitySample.run_id == run.id,
                       models.QualitySample.is_triacetin.is_(False),
                       models.QualitySample.kind == "PRODUCTION")
               .order_by(models.QualitySample.produced_at).all())
    entry = dict(run=run.id, machine=run.machine_id, start=run.started_at, end=end, mo=run.mo_ref, samples=[])
    data.append(entry)
    if not samples:
        continue
    specs = load_run_specs(db, run)
    for s in samples:
        rows = db.query(models.QualityMeasurement).filter(models.QualityMeasurement.sample_id == s.id).all()
        per = {}
        for p in PARAMS:
            sp = specs.get(p)
            if sp is None or sp.lower is None or sp.upper is None or sp.upper <= sp.lower:
                continue
            vals = [float(getattr(r, p)) for r in rows if getattr(r, p) is not None]
            if len(vals) < 5:
                continue
            nom = sp.nominal if sp.nominal is not None else (sp.lower + sp.upper) / 2
            per[p] = (vals, sp.lower, sp.upper, nom)
            sample_sds[(run.machine_id, p, round(sp.lower, 4), round(sp.upper, 4))].append(statistics.pstdev(vals))
        entry["samples"].append((s.produced_at, per))
db.rollback()
baseline = {k: statistics.median(v) for k, v in sample_sds.items() if len(v) >= 10}


# ---- pass 2: rules -------------------------------------------------------------
def evaluate(cfg):
    alerts, last_sent = [], {}
    for e in data:
        def fire(rule, param, at, detail):
            key = (e["machine"], rule, param)
            if cfg.get("once_per_run") and rule in ("FAR", "DRIFT"):
                key = (e["run"], rule, param)
                if key in last_sent:
                    return
            prev = last_sent.get(key)
            if prev and at - prev < timedelta(minutes=COOLDOWN_MIN):
                return
            last_sent[key] = at
            alerts.append((rule, e["machine"], e["run"], param, at, detail))
        if not e["samples"]:
            continue
        times = [e["start"]] + [t for t, _ in e["samples"]] + [e["end"]]
        for a, b in zip(times, times[1:]):
            if b - a > timedelta(minutes=cfg["gap_min"]):
                fire("GAP", "-", a + timedelta(minutes=cfg["gap_min"]), f"{(b - a).total_seconds() / 60:.0f} min without sample")
        window = defaultdict(list)
        streak = Counter()
        for at, per in e["samples"]:
            warm = at - e["start"] < timedelta(minutes=WARMUP_MIN)
            for p, (vals, lo, hi, nom) in per.items():
                width, half = hi - lo, (hi - lo) / 2
                med = statistics.median(vals)
                out = sum(1 for v in vals if v < lo or v > hi) / len(vals)
                if out >= 0.8 and max(lo - med, med - hi, 0) > width:
                    fire("FAR", p, at, f"median {med:.3f} vs {lo:.3f}-{hi:.3f}, {out:.0%} out")
                window[p].extend(vals)
                win = window[p][-WINDOW:]
                if warm or len(win) < 30:
                    streak[(p, "D")] = streak[(p, "S")] = 0
                    continue
                mean, sd = statistics.fmean(win), statistics.pstdev(win)
                streak[(p, "D")] = streak[(p, "D")] + 1 if abs(mean - nom) > cfg["drift_k"] * half else 0
                base = baseline.get((e["machine"], p, round(lo, 4), round(hi, 4)))
                if cfg["spread_k"] is None:
                    bad_sd = sd > 0 and width / (6 * sd) < 1.0
                else:
                    bad_sd = base is not None and sd > cfg["spread_k"] * base
                streak[(p, "S")] = streak[(p, "S")] + 1 if bad_sd else 0
                if streak[(p, "D")] == cfg["consec"]:
                    fire("DRIFT", p, at, f"mean {mean:.3f} nominal {nom:.3f} (+-{half:.3f})")
                if streak[(p, "S")] == cfg["consec"]:
                    fire("SPREAD", p, at, f"sd {sd:.4f} usual {base if base is None else round(base, 4)}")
    return alerts


measured_hours = sum((e["end"] - e["start"]).total_seconds() / 3600 for e in data if e["samples"])
print(f"since {since}: {len(runs)} runs, {run_hours:.0f} run-hours, {measured_hours:.0f} with measurements")
for name, cfg in CONFIGS.items():
    al = evaluate(cfg)
    dec = [a for a in al if a[4] >= datetime(2026, 12, 1, tzinfo=timezone.utc)]
    print(f"\n[{name}] {cfg}\n  total {len(al)}, per 8 measured hours {len(al) / max(measured_hours / 8, 1):.2f};"
          f" December {len(dec)}")
    print("  by rule:", dict(Counter(a[0] for a in al)), " Dec by rule:", dict(Counter(a[0] for a in dec)))
    if args.get("examples") == name.split()[0]:
        for a in dec:
            print("   ", a[0], "M%s" % a[1], "run", a[2], a[3], a[4].strftime("%m-%d %H:%M"), a[5])
