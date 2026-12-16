"""One-shot backfill of operator_performance fact rows for all CLOSED runs.

Additive and idempotent (upsert per run). Run with --dry-run first to see the
expected row counts; the write path never touches production data outside the
operator_performance table.

Usage (from backend/):
    python -m app.scripts.backfill_operator_performance --dry-run
    python -m app.scripts.backfill_operator_performance
"""

import argparse
import sys

from app.database import SessionLocal
from app.services import analytics_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="Count rows without writing anything.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = analytics_pipeline.backfill(db, dry_run=args.dry_run)
    finally:
        db.close()

    print(
        f"backfill done: runs={result['runs']} "
        f"created={result['created']} updated={result['updated']} "
        f"dry_run={result['dry_run']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
