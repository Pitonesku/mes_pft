"""Smoke test: combined filter (base rods) report -> approval -> Odoo write-back.

TEST/DEV ONLY. Runs against the DB and Odoo named in the worktree .env
(never point it at mes_production / prod Odoo). It:
  1. submits an operator report through the real POST /api/reports route with a
     ``base_rod_list`` (whole boxes, several batches),
  2. approves it through POST /api/reports/{id}/verify,
  3. aggregates the consumption exactly like the outbox dispatcher and calls
     ``OdooClient.post_completion`` on the MO, then prints the raw moves.

Usage (from backend/):  python scripts/smoke_test_base_rods.py <MO name> <produced rods>
"""
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"))
if os.getenv("DB_NAME", "") in ("mes_production", ""):
    sys.exit("Refusing to run against the production MES database.")
if ":8069" in os.getenv("ODOO_URL", ""):
    sys.exit("Refusing to run against the production Odoo.")

from fastapi.testclient import TestClient  # noqa: E402

from app import models  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.auth import get_current_user  # noqa: E402
from app.services.odoo.client import OdooClient, OdooConfig  # noqa: E402
from app.services.odoo.consumption import aggregate_consumption  # noqa: E402
from app.services.odoo.outbound import _resolve_consumption_products  # noqa: E402


def main(mo_name: str, rods: int) -> None:
    db = SessionLocal()
    po = db.query(models.PurchaseOrder).filter(models.PurchaseOrder.mo_number == mo_name).order_by(models.PurchaseOrder.id.desc()).first()
    if po is None:
        sys.exit(f"PO {mo_name} not in MES")
    admin = next(u for u in db.query(models.User).all()
                 if u.role and u.role.role_name.lower() in ("admin", "superadmin"))
    app.dependency_overrides[get_current_user] = lambda: admin
    client = TestClient(app)  # no context manager: background workers stay off

    rod_a, rod_b = "7.65*80 310PD 0Cu Base rod", "7.64*84 NWA Filter rod"
    body = {
        "report_date": "2026-12-16", "shift_name": "Day", "machine_name": "TEST",
        "operator_name": "smoke", "po_number": po.po_number, "mo_number": mo_name,
        "boxes_produced": rods // (po.box_type or 4700), "waste_kg": 0.5,
        "produced_rods": rods, "client_report_id": str(uuid.uuid4()),
        "paper_type": po.paper_type, "hm_glue_type": po.hm_glue_type, "pva_glue_type": po.pva_glue_type,
        "paper_list": [{"type": po.paper_type, "batch": "P1", "used": 2}],
        "hm_list": [{"type": po.hm_glue_type, "batch": "H1", "used": 1.5}],
        "pva_list": [{"type": po.pva_glue_type, "batch": "C1", "used": 0.8}],
        "base_rod_list": [
            {"type": rod_a, "batch": "A-101", "boxes": 10, "used": 10},
            {"type": rod_a, "batch": "A-102", "boxes": 4, "used": 4},
            {"type": rod_b, "batch": "B-7", "boxes": 9, "used": 9},
        ],
    }
    r = client.post("/api/reports", json=body)
    print("create:", r.status_code, r.text[:200])
    report_id = r.json()["report_id"]
    r = client.post(f"/api/reports/{report_id}/verify", json={"action": "approve"})
    print("verify:", r.status_code, r.text[:200])

    db.expire_all()
    report = db.get(models.ProductionReport, report_id)
    stored = json.loads(report.materials_json or "{}").get("base_rod_list")
    print("stored base_rod_list:", stored)
    consumption = _resolve_consumption_products(db, aggregate_consumption([report]))
    print("consumption:", json.dumps(consumption, ensure_ascii=False))

    oc = OdooClient(OdooConfig.from_env())
    oc.connect()
    mo_id = oc.resolve_open_mo(int(po.odoo_current_mo_id or po.odoo_mo_id))
    result = oc.post_completion(mo_id, rods, consumption=consumption)
    print("post_completion:", json.dumps(result, ensure_ascii=False, default=str)[:1500])
    moves = oc.search_read("stock.move", [["raw_material_production_id", "=", mo_id]],
                           ["product_id", "product_uom_qty", "quantity", "product_uom", "state"])
    for m in moves:
        print(f"  {m['product_id'][1]:45s} demand={m['product_uom_qty']:<10} done={m['quantity']:<10} {m['product_uom'][1]} {m['state']}")
    db.close()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
