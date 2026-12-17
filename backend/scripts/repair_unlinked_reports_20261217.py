"""One-off repair (2026-12-17): reports that lost their MO link (bug fixed in d1054b6).

Background: from 2026-11-02 to 2026-12-16 the server dropped the MO number on
report submission, so ~25 reports were never linked to their production run.
The Odoo outbox then waited for "no production report found" and the manager
posted those quantities in Odoo BY HAND. Re-linking alone would make the
dispatcher post them a second time (full-mode MOs complete the MO and consume
stock), so this script:

1. links each report to its main run (longest run of the same MO in the shift);
   reports without MO get it from the run when unambiguous;
2. marks full-mode runs whose quantity the manager already posted as synced
   with that Odoo backorder (no posting);
3. marks short or report-less runs inside the stuck shifts as synced without
   posting (nothing to post: no operator report covers them);
4. writes every change to run_change_log (action REPAIR_LINK / REPAIR_SYNC).

Left alone on purpose: report 655/653 (shift 651, never in Odoo -> owner
decision), 680 (no run with its MO), 718 (pending, the manager will edit it).

Usage (MES venv):  python repair_unlinked_reports_20261217.py [--apply]
"""
import json
import sys
from datetime import datetime

import psycopg2
from dotenv import dotenv_values

APPLY = "--apply" in sys.argv
REASON = "repair 2026-12-17 (MO-loss bug d1054b6)"

# Reports to link (report id -> forced MO when the report has none).
LINK = {585: None, 597: None, 609: None, 614: None, 625: None, 627: None,
        630: "2610/108", 632: None, 633: None, 640: None, 643: None, 644: None,
        649: None, 666: None, 676: None, 677: None, 678: None, 681: "2612/134",
        689: None, 697: None, 705: None, 709: None}
# Main run of the report -> Odoo backorder the manager completed by hand.
MANUAL_ODOO = {649: 813, 666: 836, 676: 843, 681: 862, 689: 860, 705: 879, 709: 866}
# Outbox-blocked shifts: every other pending run without a report is marked synced.
STUCK_SHIFTS = [639, 640, 644, 666, 678, 694, 714]

cfg = dotenv_values(r"C:\MES_System\.env")
conn = psycopg2.connect(host=cfg["DB_HOST"], port=cfg["DB_PORT"], user=cfg["DB_USER"],
                        password=cfg["DB_PASSWORD"], dbname=cfg["DB_NAME"])
cur = conn.cursor()
log = []


def change(run_id, shift_id, action, old, new, why):
    log.append({"run_id": run_id, "action": action, "old": old, "new": new, "why": why})
    cur.execute(
        "insert into run_change_log (run_id, shift_id, user_id, action, old_values, new_values, reason, created_at)"
        " values (%s,%s,null,%s,%s,%s,%s,now())",
        (run_id, shift_id, action, json.dumps(old), json.dumps(new), f"{REASON}: {why}"))


main_run_of = {}
for rep_id, forced_mo in LINK.items():
    cur.execute("select mo_number, shift_id, machine_name, run_id from production_reports where id=%s", (rep_id,))
    mo, shift_id, machine, run_id = cur.fetchone()
    assert run_id is None, (rep_id, "already linked")
    mo = (mo or "").strip() or forced_mo
    cur.execute(
        "select pr.id, pr.report_id, pr.odoo_sync_status, pr.odoo_mo_id from production_runs pr"
        " left join machines m on m.id=pr.machine_id"
        " where pr.shift_id=%s and btrim(pr.mo_ref)=%s and (m.name=%s or pr.machine_id is null)"
        " order by (coalesce(pr.ended_at, pr.started_at) - pr.started_at) desc, pr.seq desc",
        (shift_id, mo, machine))
    runs = cur.fetchall()
    assert runs, (rep_id, "no run for", mo)
    run = runs[0]
    main_run_of[rep_id] = run[0]
    cur.execute("select count(*) from production_reports where run_id=%s", (run[0],))
    others = cur.fetchone()[0]
    print(f"report {rep_id} ({mo}) -> run {run[0]} [{run[2]}], run.report_id={run[1]}")
    if forced_mo:
        cur.execute("update production_reports set mo_number=%s where id=%s", (forced_mo, rep_id))
    cur.execute("update production_reports set run_id=%s where id=%s", (run[0], rep_id))
    new_run_report = run[1]
    if run[1] is None and others == 0 and list(LINK).count(rep_id) == 1:
        # 585 and 597 share run 624: only the first one becomes run.report_id.
        cur.execute("update production_runs set report_id=%s where id=%s and report_id is null", (rep_id, run[0]))
        new_run_report = rep_id
    change(run[0], shift_id, "REPAIR_LINK", {"report_id": run[1]}, {"report_id": new_run_report, "linked_report": rep_id,
           "report_mo_set": forced_mo}, f"report {rep_id} linked to its run")
    if rep_id in MANUAL_ODOO:
        assert run[2] == "pending", (rep_id, run)
        cur.execute("update production_runs set odoo_sync_status='synced', odoo_mo_id=%s where id=%s",
                    (MANUAL_ODOO[rep_id], run[0]))
        change(run[0], shift_id, "REPAIR_SYNC", {"odoo_sync_status": run[2], "odoo_mo_id": run[3]},
               {"odoo_sync_status": "synced", "odoo_mo_id": MANUAL_ODOO[rep_id]},
               f"quantity of report {rep_id} already posted by hand in Odoo MO id {MANUAL_ODOO[rep_id]}; not posted again")
        print(f"   run {run[0]} -> synced, Odoo MO {MANUAL_ODOO[rep_id]} (manual)")

for sid in STUCK_SHIFTS:
    cur.execute("select pr.id, pr.mo_ref, pr.odoo_sync_status, pr.odoo_mo_id, pr.report_id,"
                " (select count(*) from production_reports r where r.run_id=pr.id),"
                " extract(epoch from (pr.ended_at - pr.started_at))/60, coalesce(po.sync_mode,'link_only')"
                " from production_runs pr left join purchase_orders po on po.id=pr.po_id"
                " where pr.shift_id=%s order by pr.seq", (sid,))
    for rid, mo, st, omo, rep, nrep, minutes, mode in cur.fetchall():
        if st != "pending":
            continue
        if rep or nrep:
            print(f"shift {sid}: run {rid} ({mo}, {mode}) has a report -> left for the dispatcher")
            continue
        cur.execute("update production_runs set odoo_sync_status='synced' where id=%s", (rid,))
        change(rid, sid, "REPAIR_SYNC", {"odoo_sync_status": st, "odoo_mo_id": omo},
               {"odoo_sync_status": "synced", "odoo_mo_id": omo},
               f"run without operator report ({minutes:.1f} min, {mo}); nothing to post")
        print(f"shift {sid}: run {rid} ({mo}, {minutes:.1f} min) -> synced, nothing posted")

stamp = datetime.now().strftime("%Y%m%d_%H%M")
if APPLY:
    conn.commit()
    out = rf"C:\Users\Maximusm\Documents\mes_backups\repair_unlinked_reports_{stamp}.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(log, fh, indent=1)
    print(f"APPLIED, {len(log)} changes, log {out}")
else:
    conn.rollback()
    print(f"DRY RUN, {len(log)} changes (rolled back)")
