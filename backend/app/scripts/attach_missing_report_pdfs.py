"""Re-attach the operator Production Report PDF(s) of already-synced runs to their Odoo MO.

Use after attachments failed (2026-12-11..16: the Odoo ir.attachment.create
override broke RPC creates). ONLY attaches files - never posts quantities or
consumption, so it is safe on synced runs. attach_file replaces a file with the
same name on the same MO, so a re-run never stacks duplicates.

Run from the deployed backend folder (uses its .env):
    cd C:\\MES_System\\backend
    ..\\venv\\Scripts\\python.exe <path>\\attach_missing_report_pdfs.py --runs 765,766 [--apply]
Without --apply it only prints what it would attach.
"""
import argparse
import base64
import os
import sys

sys.path.insert(0, os.getcwd())

from app import models  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.pdf_generator import PDFReportGenerator, report_to_dict  # noqa: E402
from app.services.odoo.client import OdooClient, OdooConfig  # noqa: E402
from app.services.odoo.legacy_push import safe_name  # noqa: E402
from app.services.odoo.outbound import AwaitingVerification, _verified_reports  # noqa: E402


def report_pdf(session, report):
    """The Flutter PDF uploaded with the report, else a server-rendered one."""
    uploaded = (
        session.query(models.ReportOutbox)
        .filter(models.ReportOutbox.report_id == report.id,
                models.ReportOutbox.delivery_type == "pdf_gdrive",
                models.ReportOutbox.payload_pdf_base64.isnot(None))
        .order_by(models.ReportOutbox.id.desc()).first()
    )
    if uploaded and uploaded.payload_pdf_base64:
        try:
            return base64.b64decode(uploaded.payload_pdf_base64), uploaded.filename
        except Exception:  # noqa: BLE001
            pass
    return PDFReportGenerator().generate_pdf_bytes(report_to_dict(report)), None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", required=True, help="comma-separated production_runs ids")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    session = SessionLocal()
    client = None
    if args.apply:
        client = OdooClient(OdooConfig.from_env())
        client.connect()
    for run_id in [int(x) for x in args.runs.split(",") if x.strip()]:
        run = session.get(models.ProductionRun, run_id)
        if run is None or not run.odoo_mo_id:
            print(f"run {run_id}: no run / no Odoo MO - skipped")
            continue
        if run.odoo_sync_status != "synced":
            print(f"run {run_id}: not synced ({run.odoo_sync_status}) - skipped, the outbox handles it")
            continue
        try:
            reports = _verified_reports(session, run)
        except AwaitingVerification as wait:
            print(f"run {run_id}: no approved report ({wait}) - skipped")
            continue
        safe = safe_name(run.mo_ref or str(run.odoo_mo_id))
        for report in reports:
            pdf, uploaded_name = report_pdf(session, report)
            name = uploaded_name or f"Production_Report_{safe}_#{report.id}.pdf"
            if not pdf:
                print(f"run {run_id}: report {report.id}: no PDF - skipped")
                continue
            if not args.apply:
                print(f"run {run_id}: would attach {name!r} ({len(pdf)} bytes) to MO {run.odoo_mo_id}")
                continue
            att_id = client.attach_file(name, "mrp.production", int(run.odoo_mo_id), pdf, "application/pdf")
            print(f"run {run_id}: attached {name!r} to MO {run.odoo_mo_id} (attachment {att_id})")
    session.rollback()
    session.close()


if __name__ == "__main__":
    main()
