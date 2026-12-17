# Roadmap & Technical Debt

Future improvements and refactoring backlog for mes_pft.
Keep this file up to date: mark items resolved when the change lands, add new
gaps as they are found. (`.clinerules`: consult this file before starting a task.)

## Environments (reference)

- **Dev**: MES on port 8001, Odoo on 8070 (db `test`), custom addons in `C:\Odoodev`.
- **Prod**: MES in `C:\mes_system` (port 8000), Odoo on 8069 (addons in Program Files).
- Never edit production directly — dev first, then push/copy (see `.clinerules`).

## Future Technical Improvements / Refactoring

### Refactor `po_number` to `mo_number` across Data Layer & APIs
- **Status:** RESOLVED (2026-10-29, migration 0030, released as 2.2.0+53).
  DB columns renamed (`purchase_orders.mo_number`, `production_reports.mo_number`),
  BI views recreated, all code/tests swept to `.mo_number`. Legacy API output keeps
  `po_number` keys + a compat ORM property so old tablet APKs work until they
  auto-update.
- **Context:** The UI and reports have been aligned to "Manufacturing Order" (MO),
  but the internal database columns, Pydantic schemas, and local SQLite models still
  rely on the legacy `po_number` keys for backward compatibility.
- **Action Plan:**
  1. ✅ **API Backward Compatibility:** the API accepts both `mo_number` and
     `po_number` on input and serializes `mo_number` (Pydantic alias +
     `populate_by_name`); the Flutter `PurchaseOrder` reads `mo_number ?? po_number`
     and exposes a `moNumber` getter.
  2. **DB Migration:** (deferred) `ALTER TABLE ... RENAME COLUMN po_number
     TO mo_number` with backward-compatible views/aliases if needed — scheduled for
     the next major version bump together with a full regression pass.
  3. **Local Tablet SQLite:** (deferred) automated schema migration for tablet
     SQLite offline databases on startup.
  4. **Codebase Cleanup:** (deferred) replace legacy `po_number` identifiers with
     `mo_number` throughout backend models, services, and frontend Dart models.
- **Priority:** Low / Non-blocking technical debt. Keep current schema intact until a
  scheduled major version bump.

### Remove `create_all()` + frozen `migrate_db.py` from startup (A3)
- **Status:** ✅ Resolved (2026-10-29, migration 0029).
- `models.Base.metadata.create_all(bind=engine)` removed from import; the lifespan
  no longer calls `migrate_db.migrate_roles_and_users` / `migrate_report_idempotency`.
  Both effects now live in Alembic migration `0029_startup_legacy_migrations.py`
  (raw SQL, idempotent). Deliberate change: the legacy auto-reset of plain-text
  passwords to `1111` was NOT replicated — use `app/scripts/fix_plaintext_passwords.py`
  explicitly instead. `migrate_db.py` stays frozen (invariant 3) but is no longer
  executed. Fresh databases are created with `alembic upgrade head`.

### Move background workers out of the web process (A4)
- **Status:** ✅ Resolved (2026-10-29). The six polling workers (Telegram queue,
  Telegram outbox, GDrive, Odoo dispatcher/reconciler, shift auto-close) moved from
  import-time threads in `main.py` to `app/workers.py`. The web process starts them
  in its lifespan unless `MES_RUN_BACKGROUND_WORKERS=0`; a dedicated process runs
  them alone with `python -m app.workers`. The station watcher and the interactive
  Telegram bot intentionally stay in the web process (async/interactive).
- **Action (ops):** for a multi-worker or split deployment set
  `MES_RUN_BACKGROUND_WORKERS=0` on the web service and run the worker task
  separately. Login throttle remains per-process (single web worker recommended).

### Break up the monoliths (A5)
- **Status:** Main win shipped (2026-10-29); continue incrementally.
- ✅ `main.py` 2700 → ~510 lines: legacy `/api/*` routes extracted to
  `app/legacy_routes.py`; summary builders moved earlier to `services/aggregation.py`.
  Remaining monoliths: `v2_routes.py` (~4.3k lines), `bot_handlers.py`, `pdf_generator.py`.
- **Action:** keep splitting v2_routes by domain (quality, shifts, odoo admin) when
  touching those areas; no big-bang rewrite.

### Translate legacy Russian comments/log strings to English
- **Status:** Open. `main.py` (legacy block), `init_db.py`, and section headers in
  `models.py`/`schemas.py` still contain Russian comments and console messages.
- **Action:** translate comments and log strings (keep user-facing Telegram messages
  as they are).

### Dead code + stray artifacts cleanup
- **Status:** ✅ Done (2026-10-29).
- ✅ `generate_offline_pin()` removed from `main.py` (offline auth uses bearer tokens now).
- ✅ `2026.10.04_prod_log_backup` moved to `backups/` (gitignored).
- ✅ Duplicate runtime dirs consolidated: one canonical `apk_releases` (repo root)
  and one `pdf_archive` (`backend/pdf_archive`); `resolve_universal_path` now
  resolves relative env values against the app dir (no CWD dependence).

### Restrict legacy read endpoints
- **Status:** ✅ Opt-in enforcement shipped (2026-10-29). Set
  `REQUIRE_AUTH_READS=true` (`app/require_auth_reads.py` middleware) to require a
  bearer token / station key on every API request; keep `false` while old tablet
  APKs are still in the field. Flip it once they are retired.

### Enable `ODOO_WEBHOOK_REQUIRE_TIMESTAMP`
- **Status:** ✅ Addon side done (2026-10-29); flip the env flag after deploying the
  upgraded addon to production. `mes_integration` >= 18.0.1.4.0 signs all webhooks
  (`mo-event`, `mo-recall`) as `HMAC(secret, "<timestamp>.<body>")` with an
  `X-Odoo-Timestamp` header; the MES verifier enforces a 300 s max age. Set
  `ODOO_WEBHOOK_REQUIRE_TIMESTAMP=true` (already the `.env.example` default) once
  the production addon is upgraded.

### Auto-measurement alarm (wrong station MO / stale measurements)
- **Status:** ✅ Landed 2026-11-10 (build 57, migration 0032).
- Tablet polls `GET /api/v2/machines/{id}/measurement-heartbeat` every 60 s while a
  shift is open and raises an acknowledge-able alarm for (a) wrong order number on
  the measuring station (`MO_MISMATCH`, ON by default, per-machine opt-out) and
  (b) no automatic measurements for N minutes (`auto_measurement_alarm_minutes`,
  opt-in). Pure rules in `services/measurement_heartbeat.py`; settings ride the
  `manual-test-config` endpoints and the web Settings screen.

### Open items found 2026-11-10 (production report audit)
- ✅ **Fixed 2026-12-16 (`d1054b6`, `7e05b9a`):** the MO is normalised before the
  insert and the `po_number` alias is now read-only. Past reports (~25 since
  2026-11-02) still lack `run_id`; their repair needs approval.
  **Server drops the MO on report submission:** `schemas.ReportBase` carries both
  `po_number: str` and `mo_number: Optional[str] = None`; `ProductionReport(**model_dump())`
  applies `mo_number=None` AFTER the `po_number` alias, wiping the value (report 625,
  2026-11-10: PDF says 2610/108, DB says NULL). The self-heal in
  `link_report_to_run` masks it for single-run shifts; multi-run shifts stay unlinked.
  Fix: one canonical `mo_number` field that accepts `po_number` as an input alias.
- **`GET /api/v2/reports/{id}/quality` resolves shifts only via `legacy_report_key`**,
  which is NULL for every tablet/fixed-window shift since 2026-10-15 → the web
  report detail Quality Summary shows "no data" for all recent reports even when
  rods exist. Fix: resolve via `report.shift_id` → `run_id` → legacy key fallback.
- **Station run-linking gaps:** rods on shifts 596–604, 609, 611, 613 have
  `run_id = NULL` (MO_MISMATCH vs `2610/113`, fixed-window attribution). Needs a
  QC decision + supervised relink (additive only).
- **Ops:** the `MES_Server` scheduled task's uvicorn (venv python) has been hung
  since 2026-11-03; production port 8000 is served by a manually started uvicorn
  (system python). Must be repaired before the next reboot.

### Operator Performance & Analytics module
- **Status:** Phase A (data foundation) + Phase B (web UI) ✅ landed 2026-11-10
  (build 58, migration 0033). Phase C (AI advisory) is **dropped**: the old MES AI
  module (`ai_routes.py`, `ai_service.py`, the web "AI Analysis" screen, the bot's
  `/ai`) was removed on 2026-12-17 (`b9a15e8`). Anomaly alerts go to the planned
  quality Telegram chat instead (below).
- Raw KPIs per run: theoretical efficiency (per-machine rated speed, default
  4700), waste rate/scrap by reason, quality compliance (pass rates), manual
  test adherence, NCR count. No composite scores in v1 (decision).
- `operator_performance` fact table (versioned/fingerprinted, worker-recomputed)
  + `operator_events` event log = the ML/LLM feature source for Phase C.
- Phase C plan (approved): statistical anomaly detection (EWMA/z-score, peer
  baselines) + LLM-written explanations; automated shift handover summaries;
  operator coaching digests. Delivery via Telegram AND the web Analytics panel
  (deep-dive + on-demand `/api/ai/analyze` with operator-scoped context).
  *(Superseded: see above.)*

### Ideas agreed 2026-12-17 (on site / later)
- **Automatic machine counter:** read the rod counter from the machine (station
  agent or PLC) instead of operator-typed start/end counters. Needs an on-site
  look at the machine interfaces. Removes the counter-gap and typo classes of
  report errors.
- **Downtime from the GD machine statistics:** take stop times and reasons from
  the machine's own stats, not from the operator (no extra typing on the tablet).
  First step: look at what the GD stats export actually contains, on site.
- **Maintenance by counter:** maintenance tasks triggered by rods produced (or
  machine hours) per machine, e.g. "knife change every N million rods"; reminder on
  the tablet + Telegram, history per machine. Depends on reliable counters.
- **Quality Telegram chat:** separate from the reports chat; alerts on SD / mean
  drift over a rolling window, no measurements for a long time, wrong MO, and a
  sample far out of tolerance (wrong rods / wrong station). Design with false-alarm
  control proposed 2026-12-17. **Built 2026-12-17** (set "E", migration 0036,
  `services/quality_alerts.py`); first week in shadow mode (superadmin only),
  then `/quality_mode live` in the quality group.
  Dry run on Sep-Dec data (`backend/scripts/quality_alert_dryrun.py`, read-only):
  Cp < 1 against the tolerance is the normal state of M2 (diameter sd ~0.011 on
  +-0.03), so SPREAD must compare with the machine's usual sd per product, not
  with the tolerance. Proposed set "E" (drift 0.75 x half-tolerance on 3 samples,
  sd > 1.8 x usual on 3 samples, FAR and DRIFT once per run, gap > 120 min,
  20-min warm-up): ~2 alerts per 8 measured hours over Sep-Dec, 25 in December
  (GAP 8, FAR 6, SPREAD 7, DRIFT 4). The December FAR/DRIFT were real: MO
  2612/134 has diameter spec 5.62-5.68 while the product is 6.56x120 (likely
  5.65 typed for 6.56); run 770 got samples of the next MO.
- ✅ Done 2026-12-17: batch number scanning with the tablet camera (`6d62aef`),
  quality indexes (migration 0035), plausibility checks on reports (build 65).

### Remaining open items (from the 2026-10-10 review)
- **A7** — ✅ Resolved 2026-10-29: `aggregation.recompute_stale_summaries` +
  `shift_summary_recompute_worker` (7th worker, every 5 min, re-enqueues Odoo).
- **A9** — ✅ Resolved 2026-10-29: naive tablet timestamps are interpreted as
  plant-local (`_naive_as_plant_local`) on shift open/close; tested.
- **Web console gaps:** ✅ Runs & Audit screen landed 2026-10-29 (run timeline,
  QC checks per run, reassign dialog, change/audit log — `#/runs`).
- **MO_MISMATCH relink UI:** ✅ Landed 2026-10-29 — admin
  `GET /v2/quality/unlinked-samples` + "Relink now" card in the web Quality
  Control screen; `/quality/relink` enforces superadmin.
- **Flutter analyzer warnings:** ✅ Cleaned 2026-10-29 — 0 errors / 0 warnings
  on `lib/` (`Table.fromTextArray` → `TableHelper`, dead code, unused vars,
  null-aware fixes). 44 info-level lints remain for a rainy day.

### Resolved (since the review)
- ✅ CORS `*` + credentials → explicit origin allowlist, `allow_credentials=False`.
- ✅ `_require_superadmin` username-string check → role-based `_is_admin`.
- ✅ **S1 shift ownership (2026-10-29):** `close`/`stop` now require the shift's own
  operator or a supervisor/admin (`_require_shift_operator_or_supervisor`, 403
  otherwise); the already-CLOSED idempotent replay stays open to any authenticated
  user so offline retries keep working; resuming an AUTO_CLOSED shift transfers
  ownership to the resuming operator. Tested in `tests/test_shift_ownership_db.py`.
  (Follow-up idea: apply the same guard to `switch-mo` / `change-machine`.)
- ✅ **Odoo MO recall guardrails (2026-10-29, addon 18.0.1.4.0):** `unlink()` blocks
  MOs with `mes_sync_status in (synced, error)`; `action_cancel()` requires the new
  "Cancel / Recall from MES" action (`action_recall_from_mes`, HMAC-signed POST to
  `/api/v2/odoo/mo-recall`, surfaces MES 409 reasons); recalled MOs are never
  re-pushed. Webhooks always carry timestamp signatures. Verified by
  `backend/scripts/smoke_test_mo_recall_guardrails.py` against the dev Odoo (8070).
- ✅ NCR + quarantine ledger (migration 0028) and `mes_quarantine_release` addon
  method with dev smoke test.
- ✅ Dead-man's switch manual-QC reminders (migrations 0026–0027).
- ✅ Dev/prod environment split documented (8001 / 8070 / `C:\Odoodev` /
  `C:\mes_system`).

<!-- Template for future entries:
### <Title>
- **Status:** Backlog (Low / Non-blocking)
- **Context:** ...
- **Action Plan:** 1. ... 2. ... 3. ...
- **Priority:** ...
-->
