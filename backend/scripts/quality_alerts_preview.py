"""Preview the quality watcher on live data: what would fire now (read-only, sends nothing).

Usage (from the backend folder, MES venv):  python scripts/quality_alerts_preview.py
"""
import sys
from datetime import datetime, timezone

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from sqlalchemy import text  # noqa: E402

from app import models  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.services import quality_alerts as qa  # noqa: E402

db = SessionLocal()
db.execute(text("SET TRANSACTION READ ONLY"))
now = datetime.now(timezone.utc)
print("settings:", qa.get_settings(db))
for run in db.query(models.ProductionRun).filter(models.ProductionRun.ended_at.is_(None),
                                                 models.ProductionRun.machine_id.isnot(None)):
    machine = db.get(models.Machine, run.machine_id)
    specs = qa._run_specs(db, run)
    samples = qa._run_samples(db, run.id)
    base = {p: qa.usual_sd(db, machine.id, p, s, now) for p, s in specs.items()}
    head = qa._head(db, run, machine)
    print(f"\n{head} run {run.id}: {len(samples)} samples, specs {specs}, usual sd {base}")
    active = qa.run_conditions(samples, specs, base, run.started_at, now, bool(samples), 0)
    for (rule, param), d in active.items():
        print("  WOULD FIRE:", qa.format_alert(rule, param, d, head).replace("\n", " | "))
    if not active:
        print("  nothing would fire")
db.rollback()
