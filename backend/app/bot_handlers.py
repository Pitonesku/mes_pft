"""
Telegram Bot Handlers — aiogram 3.x Router with FSM-based flows.
===============================================================
- /start command with role-based inline keyboard
- Admin flow: Settings → User Management → Add / Edit / Delete user / User List
- User flow: browse active orders, view stats, generate PDFs
- User flow: browse recent reports, view Digital/PDF options
"""

import json
import os
from datetime import datetime, timedelta

from aiogram import Router, F, Bot
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    FSInputFile,
)
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

import importlib
if __package__:
    models = importlib.import_module(f"{__package__}.models")
    database_mod = importlib.import_module(f"{__package__}.database")

    report_quality = importlib.import_module(f"{__package__}.services.report_quality")
else:
    import models
    from database import SessionLocal
    from pdf_generator import PDFReportGenerator

    from services import report_quality

# Resolve SessionLocal via database module when running as package
if __package__:
    SessionLocal = database_mod.SessionLocal
    PDFReportGenerator = importlib.import_module(f"{__package__}.pdf_generator").PDFReportGenerator
else:
    from database import SessionLocal
    from pdf_generator import PDFReportGenerator


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------
router = Router()


# ---------------------------------------------------------------------------
# FSM — Admin Add-User Flow (TG ID → Role → Confirm)
# ---------------------------------------------------------------------------
class AddUserState(StatesGroup):
    waiting_for_tg_id = State()
    waiting_for_role = State()
    confirm = State()


# ---------------------------------------------------------------------------
# FSM — Admin Delete-User Flow
# ---------------------------------------------------------------------------
class DelUserState(StatesGroup):
    confirm = State()


# ---------------------------------------------------------------------------
# FSM — Admin Edit-User Flow
# ---------------------------------------------------------------------------
class EditUserState(StatesGroup):
    waiting_for_field = State()
    waiting_for_role = State()
    confirm_delete = State()


# ---------------------------------------------------------------------------
# FSM — AI Chat Mode (direct conversation, no /ai prefix needed)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_superadmin(user: models.User, kwargs: dict) -> bool:
    """Check if this TG user is the INIT_ADMIN_TG_ID superadmin."""
    init_tg = os.getenv("INIT_ADMIN_TG_ID", "").strip()
    if init_tg and str(user.telegram_id) == init_tg:
        return True
    return False


def _can_manage_users(kwargs: dict) -> bool:
    """Check if this TG user has admin access (can manage users)."""
    return (kwargs.get("user_role") or "user") == "admin"


def _is_reminder_recipient(db_user: dict) -> bool:
    if not (db_user or {}).get("id"):
        return False
    from app.services import manager_digest as md
    db = SessionLocal()
    try:
        return md.is_recipient(db, db_user["id"])
    except Exception:  # noqa: BLE001 - the menu must open even if the DB hiccups
        return False
    finally:
        db.close()


def build_main_keyboard(db_user: dict, kwargs: dict) -> InlineKeyboardMarkup:
    """Build the main menu keyboard, role-aware."""
    buttons = [
        [InlineKeyboardButton(text="📦 Orders", callback_data="orders")],
        [InlineKeyboardButton(text="📊 Reports", callback_data="reports")],
    ]
    if _is_reminder_recipient(db_user) or _can_manage_users(kwargs):
        buttons.append([InlineKeyboardButton(text="🏭 Floor now", callback_data="floor_now")])
    if _is_reminder_recipient(db_user):
        buttons.append([InlineKeyboardButton(text="📋 My to-do", callback_data="my_todo")])
    if _can_manage_users(kwargs):
        buttons.append(
            [InlineKeyboardButton(text="⚙️ Settings", callback_data="settings")]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------------------------------------------------------------------------
# Helper: generate PDF and send as document
# ---------------------------------------------------------------------------
async def generate_and_send_pdf(
    report_data: dict,
    chat_id: int,
    bot: Bot,
) -> None:
    """Generate a PDF from report_data, save locally, and send via Telegram."""
    try:
        generator = PDFReportGenerator()
        result = generator.generate_pdf(report_data)

        if not result.get("success"):
            await bot.send_message(
                chat_id=chat_id,
                text=f"PDF generation error: {result.get('error', 'Unknown error')}",
            )
            return

        pdf_path = result["path"]
        if not os.path.isfile(pdf_path):
            await bot.send_message(
                chat_id=chat_id,
                text="PDF file was not created on server.",
            )
            return

        document = FSInputFile(pdf_path)
        await bot.send_document(
            chat_id=chat_id,
            document=document,
            caption=f"Report: {result.get('filename', 'report.pdf')}",
        )
    except Exception as e:
        await bot.send_message(
            chat_id=chat_id,
            text=f"Error sending PDF: {str(e)}",
        )


# ---------------------------------------------------------------------------
# Helper: build the Telegram-format digital report text
# ---------------------------------------------------------------------------
def build_digital_report_text(report: models.ProductionReport, po: models.PurchaseOrder = None, db=None) -> str:
    """Build the same formatted text sent during report submission."""
    shift_display = (
        f"{report.shift_name} ({report.shift_time_range})"
        if report.shift_time_range
        else datetime.now().strftime("%H:%M:%S")
    )

    if report.parent_report_id or report.edited_by:
        text = (
            f"Edited report from {report.report_date}/{report.shift_name}/{report.operator_name}/{report.machine_name}\n"
            f"Edited by: {report.edited_by or report.operator_name}\n"
            f"Date: {report.report_date}\n"
            f"Time: {shift_display}\n"
            f"Operator: {report.operator_name}\n"
            f"Machine #: {report.machine_name}\n\n"
        )
    else:
        text = (
            f"Production report submitted\n"
            f"Date: {report.report_date}\n"
            f"Time: {shift_display}\n"
            f"Operator: {report.operator_name}\n"
            f"Machine #: {report.machine_name}\n\n"
        )

    # Build diff_percent display
    raw_diff_pct_str = str(report.diff_percent or "0").replace('%', '').strip()
    try:
        diff_pct_val = float(raw_diff_pct_str)
    except ValueError:
        diff_pct_val = 0.0

    if diff_pct_val < 0 and abs(diff_pct_val) > 0.5:
        diff_marker = "🔴"
    elif abs(diff_pct_val) > 2.0:
        diff_marker = "🟠⚠"
    elif abs(diff_pct_val) > 1.0:
        diff_marker = "⚠️"
    else:
        diff_marker = ""

    cu_val = getattr(report, 'cu', 0) or 0

    text += (
        f"PO #: {report.mo_number}\n"
        f"Lot #: {report.lot_number or ''}\n"
        f"Box type: {report.box_type}\n"
        f"Diameter (mm): {report.diameter}\n"
        f"Length (mm): {report.length}\n"
        f"PD (mmWg): {report.pd}\n"
        f"CU (Porosity): {cu_val}\n"
        f"Weight (mg): {report.weight}\n\n"

        f"Box produced: {report.boxes_produced}\n"
        f"Produced rods: {report.produced_rods}\n"
        f"Machine counter: {report.machine_counter}\n"
        f"Difference: {report.difference}\n"
        f"Diff,%: {raw_diff_pct_str} {diff_marker}\n"
        f"Waste (kg): {report.waste_kg}\n"
        f"Machine efficiency %: {report.machine_efficiency}\n"
    )

    if db is not None:
        quality_section = report_quality.quality_section_text(db, report)
        if quality_section:
            text += "\n" + quality_section + "\n"

    text += f"Remarks: {report.remarks or 'No comments.'}"

    # Total materials used
    if report.total_acetate or report.total_paper or report.total_pva or report.total_hm or report.total_triacetin:
        text += "\n\nTotal used:\n"
        text += f"Acetate: {report.total_acetate} kg | "
        text += f"Paper: {report.total_paper} Bob | "
        text += f"PVA Glue: {report.total_pva} kg | "
        text += f"Hot Melt Glue: {report.total_hm} kg | "
        text += f"Triacetin: {report.total_triacetin} kg"

    # Add PO totals if available
    if po:
        remaining = po.target_qty - po.produced_qty
        text += (
            f"\n\nTotal PO Produced: {po.produced_qty}\n"
            f"Remaining to produce: {remaining}"
        )

    return text


# ===========================================================================
# /start COMMAND
# ===========================================================================
@router.message(Command("start"))
async def cmd_start(message: Message, **kwargs):
    """Entry point — show role-aware main menu."""
    db_user = kwargs.get("db_user") or {}
    user_role = kwargs.get("user_role") or "user"

    greeting = (
        f"Welcome, {db_user.get('username', 'operator')}!\n\n"
        "Select action:"
    )
    keyboard = build_main_keyboard(db_user, kwargs)
    await message.answer(greeting, reply_markup=keyboard)
    if _is_reminder_recipient(db_user):
        await _send_digest(message, db_user["id"])


# ===========================================================================
# MANAGER REMINDER (services/manager_digest)
# ===========================================================================
class TaskReplyState(StatesGroup):
    waiting_for_answer = State()


def _markup(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


async def _send_digest(target: Message, user_id: int, title: str = "📋 Open items") -> None:
    from app.services import manager_digest as md
    db = SessionLocal()
    try:
        items, fixed = md.check_for(db, user_id)
        text, rows = md.render(items, fixed, title=title), md.keyboard(items)
    finally:
        db.close()
    await target.answer(text, reply_markup=_markup(rows))


def _admin_chat_id() -> str:
    return os.getenv("INIT_ADMIN_TG_ID", "").strip()


@router.callback_query(F.data == "mgr_recheck")
async def cb_mgr_recheck(callback: CallbackQuery, **kwargs):
    db_user = kwargs.get("db_user") or {}
    await callback.answer("Checking…")
    await _send_digest(callback.message, db_user.get("id"), title="📋 Still open")


@router.callback_query(F.data.startswith("mgr_reply_"))
async def cb_mgr_reply(callback: CallbackQuery, state: FSMContext, **kwargs):
    task_id = int(callback.data.rsplit("_", 1)[1])
    await state.set_state(TaskReplyState.waiting_for_answer)
    await state.update_data(task_id=task_id)
    await callback.answer()
    await callback.message.answer(f"Write your answer to task #{task_id} in one message:")


@router.message(TaskReplyState.waiting_for_answer)
async def msg_task_answer(message: Message, state: FSMContext, **kwargs):
    from app.services import manager_digest as md
    data = await state.get_data()
    await state.clear()
    db_user = kwargs.get("db_user") or {}
    db = SessionLocal()
    try:
        task = md.answer_task(db, int(data.get("task_id") or 0), db_user.get("id"), message.text or "")
        task_text = task.text if task else None
    finally:
        db.close()
    if task is None:
        await message.answer("This task is not open for you anymore.")
        return
    await message.answer(f"✅ Thank you, your answer to task #{task.id} was sent to Maximus.")
    admin = _admin_chat_id()
    if admin:
        await message.bot.send_message(
            admin,
            f"✍️ {db_user.get('username')} answered task #{task.id}:\n\n"
            f"Task: {task_text}\n\nAnswer: {message.text}",
            reply_markup=_markup([[("✅ Close", f"mgr_close_{task.id}"), ("↩️ Reopen", f"mgr_reopen_{task.id}")]]))


@router.callback_query(F.data.startswith("mgr_close_") | F.data.startswith("mgr_reopen_"))
async def cb_mgr_close(callback: CallbackQuery, **kwargs):
    if not _can_manage_users(kwargs):
        await callback.answer("Admins only.", show_alert=True)
        return
    from app.services import manager_digest as md
    reopen = callback.data.startswith("mgr_reopen_")
    task_id = int(callback.data.rsplit("_", 1)[1])
    db = SessionLocal()
    try:
        task = md.close_task(db, task_id, reopen=reopen)
        assignee = db.get(models.User, task.assignee_id) if task else None
        chat = str(assignee.telegram_id) if assignee and assignee.telegram_id else None
    finally:
        db.close()
    if task is None:
        await callback.answer("Task not found.", show_alert=True)
        return
    await callback.answer("Reopened" if reopen else "Closed")
    await callback.message.answer(f"Task #{task_id} {'reopened' if reopen else 'closed'}.")
    if chat:
        note = (f"↩️ Maximus reopened task #{task_id}: please check it again and reply."
                if reopen else f"✅ Task #{task_id} was closed by Maximus. Thank you.")
        rows = [[(f"✍️ Reply to task #{task_id}", f"mgr_reply_{task_id}")]] if reopen else None
        await callback.bot.send_message(chat, note, reply_markup=_markup(rows) if rows else None)


@router.message(Command("notify_add"))
async def cmd_notify_add(message: Message, **kwargs):
    """/notify_add <telegram id or username> - add a recipient of the morning reminder."""
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Usage: /notify_add <telegram id or MES username>")
        return
    db = SessionLocal()
    try:
        user = md.find_user(db, parts[1])
        if user is None or not user.telegram_id:
            await message.answer("User not found, or the user has no Telegram ID in MES.")
            return
        rec = md.get_settings(db)["recipients"]
        if user.id not in rec:
            rec.append(user.id)
        settings = md.save_settings(db, recipients=rec)
        name = user.username
    finally:
        db.close()
    await message.answer(f"✅ {name} gets the morning reminder at {settings['hour']}:00 (and on /start).")


@router.message(Command("notify_remove"))
async def cmd_notify_remove(message: Message, **kwargs):
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    parts = (message.text or "").split()
    db = SessionLocal()
    try:
        user = md.find_user(db, parts[1]) if len(parts) > 1 else None
        if user is None:
            await message.answer("Usage: /notify_remove <telegram id or MES username>")
            return
        md.save_settings(db, recipients=[u for u in md.get_settings(db)["recipients"] if u != user.id])
        name = user.username
    finally:
        db.close()
    await message.answer(f"Removed {name} from the morning reminder.")


@router.message(Command("notify_list"))
async def cmd_notify_list(message: Message, **kwargs):
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    db = SessionLocal()
    try:
        s = md.get_settings(db)
        names = [db.get(models.User, u).username for u in s["recipients"] if db.get(models.User, u)]
        open_tasks = db.query(models.ManagerTask).filter(models.ManagerTask.status != "closed").all()
        tasks = [f"#{t.id} [{t.status}] {db.get(models.User, t.assignee_id).username}: {t.text[:80]}"
                 for t in open_tasks]
    finally:
        db.close()
    await message.answer(
        f"Morning reminder at {s['hour']}:00 to: {', '.join(names) or 'nobody'}\n"
        f"Copy to you: {'yes' if s.get('cc_admin') else 'no'}\n\nOpen tasks:\n" + ("\n".join(tasks) or "none")
        + "\n\nEasier: /start → ⚙️ Settings → ⏰ Manager reminder / 📝 Tasks.")


@router.message(Command("task"))
async def cmd_task(message: Message, **kwargs):
    """/task <username or telegram id> <text> - give a manager a task (answered in the bot)."""
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Usage: /task <MES username or telegram id> <text of the task>")
        return
    db = SessionLocal()
    try:
        user = md.find_user(db, parts[1])
        user_id = user.id if user else None
    finally:
        db.close()
    if user_id is None:
        await message.answer("User not found.")
        return
    await _create_task(message, kwargs, user_id, parts[2])


@router.message(Command("digest"))
async def cmd_digest(message: Message, **kwargs):
    """Admin preview: every open item (all managers' tasks included)."""
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    db = SessionLocal()
    try:
        text = md.render(md.collect(db), title="📋 All open items")
    finally:
        db.close()
    await message.answer(text)


@router.message(Command("digest_hour"))
async def cmd_digest_hour(message: Message, **kwargs):
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import manager_digest as md
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit() or not 0 <= int(parts[1]) <= 23:
        await message.answer("Usage: /digest_hour <0-23>")
        return
    db = SessionLocal()
    try:
        md.save_settings(db, hour=int(parts[1]))
    finally:
        db.close()
    await message.answer(f"Morning reminder time set to {int(parts[1])}:00.")


# ===========================================================================
# QUALITY CHAT (services/quality_alerts) - admin only
# ===========================================================================
_QUALITY_MODES = {
    "off": "off",
    "shadow": "test mode: alerts go only to the superadmin's private chat",
    "live": "live: alerts go to the quality group",
}


def _quality_status_text(settings: dict) -> str:
    mode = settings.get("mode") if settings.get("enabled") else "off"
    group = settings.get("chat_id") or "not set (send /quality_here in the group)"
    return (f"Quality alerts: {_QUALITY_MODES.get(mode, mode)}.\n"
            f"Quality group: {group}\n"
            "Change it with buttons: /start → ⚙️ Settings → 🔔 Quality alerts.")


@router.message(Command("quality_here"))
async def cmd_quality_here(message: Message, **kwargs):
    """Make the chat this command is sent in the quality group."""
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import quality_alerts
    db = SessionLocal()
    try:
        settings = quality_alerts.save_settings(db, chat_id=message.chat.id)
    finally:
        db.close()
    await message.answer("✅ Quality alerts will be posted in this chat once the mode is live.\n\n"
                         + _quality_status_text(settings))


@router.message(Command("quality_mode"))
async def cmd_quality_mode(message: Message, **kwargs):
    """/quality_mode off|shadow|live"""
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import quality_alerts
    parts = (message.text or "").split()
    mode = parts[1].lower() if len(parts) > 1 else ""
    if mode not in _QUALITY_MODES:
        await message.answer("Usage: /quality_mode off|shadow|live")
        return
    db = SessionLocal()
    try:
        current = quality_alerts.get_settings(db)
        if mode == "live" and not current.get("chat_id"):
            await message.answer("Set the quality group first: add me to the group and send /quality_here there.")
            return
        if mode == "off":
            settings = quality_alerts.save_settings(db, enabled=False)
        else:
            settings = quality_alerts.save_settings(db, enabled=True, mode=mode)
    finally:
        db.close()
    await message.answer(_quality_status_text(settings))


@router.message(Command("quality_status"))
async def cmd_quality_status(message: Message, **kwargs):
    if not _can_manage_users(kwargs):
        await message.answer("🚫 Admins only.")
        return
    from app.services import quality_alerts
    db = SessionLocal()
    try:
        settings = quality_alerts.get_settings(db)
        since = datetime.utcnow() - timedelta(days=7)
        recent = (db.query(models.QualityAlert)
                  .filter(models.QualityAlert.fired_at >= since)
                  .order_by(models.QualityAlert.fired_at.desc()).limit(10).all())
    finally:
        db.close()
    lines = [_quality_status_text(settings), "", f"Last 7 days: {len(recent)} alert(s) (latest 10):"]
    for a in recent:
        lines.append(f"- {a.fired_at.astimezone().strftime('%m-%d %H:%M')} {a.rule} {a.parameter}"
                     + (" (resolved)" if a.resolved_at else ""))
    await message.answer("\n".join(lines))


# ===========================================================================
# BUTTON MENUS (services/bot_menus): quality alerts, manager reminder, tasks
# ===========================================================================
class NewTaskState(StatesGroup):
    waiting_for_text = State()


async def _show(callback: CallbackQuery, builder, note: str = "") -> None:
    """Redraw the current menu message from a bot_menus builder."""
    db = SessionLocal()
    try:
        text, rows = builder(db)
    finally:
        db.close()
    try:
        await callback.message.edit_text(text, reply_markup=_markup(rows))
    except Exception:  # noqa: BLE001 - "message is not modified" when nothing changed
        pass
    await callback.answer(note)


async def _admin_only(callback: CallbackQuery, kwargs: dict) -> bool:
    if _can_manage_users(kwargs):
        return True
    await callback.answer("Admins only.", show_alert=True)
    return False


@router.callback_query(F.data == "floor_now")
async def cb_floor_now(callback: CallbackQuery, **kwargs):
    """Open shifts, operators, MOs and quality on every machine (managers / admins)."""
    db_user = kwargs.get("db_user") or {}
    await callback.answer()
    if not (_is_reminder_recipient(db_user) or _can_manage_users(kwargs)):
        await callback.message.answer("Not available for your role.")
        return
    from app.services import floor_now as fn
    db = SessionLocal()
    try:
        text = fn.telegram_text(db)
    finally:
        db.close()
    await callback.message.answer(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔄 Refresh", callback_data="floor_now")],
                         [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")]]))


@router.callback_query(F.data == "my_todo")
async def cb_my_todo(callback: CallbackQuery, **kwargs):
    db_user = kwargs.get("db_user") or {}
    await callback.answer()
    await _send_digest(callback.message, db_user.get("id"))


@router.callback_query(F.data == "qa_menu")
async def cb_qa_menu(callback: CallbackQuery, **kwargs):
    if await _admin_only(callback, kwargs):
        from app.services import bot_menus
        await _show(callback, bot_menus.quality_menu)


@router.callback_query(F.data.startswith("qa_mode_"))
async def cb_qa_mode(callback: CallbackQuery, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    from app.services import bot_menus
    db = SessionLocal()
    try:
        error = bot_menus.set_quality_mode(db, callback.data[len("qa_mode_"):])
    finally:
        db.close()
    if error:
        await callback.answer(error, show_alert=True)
        return
    await _show(callback, bot_menus.quality_menu, "Saved")


@router.callback_query(F.data == "qa_recent")
async def cb_qa_recent(callback: CallbackQuery, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    from app.services import bot_menus
    db = SessionLocal()
    try:
        text = bot_menus.recent_alerts_text(db)
    finally:
        db.close()
    await callback.answer()
    await callback.message.answer(text, reply_markup=_markup([[("🔙 Quality alerts", "qa_menu_new")]]))


@router.callback_query(F.data.endswith("_menu_new"))
async def cb_menu_new(callback: CallbackQuery, **kwargs):
    """'Back' from a separate message: open the menu as a new message."""
    if not await _admin_only(callback, kwargs):
        return
    from app.services import bot_menus
    builder = {"qa": bot_menus.quality_menu, "mr": bot_menus.reminder_menu,
               "tk": bot_menus.tasks_menu}.get(callback.data.split("_", 1)[0])
    if builder is None:
        await callback.answer()
        return
    db = SessionLocal()
    try:
        text, rows = builder(db)
    finally:
        db.close()
    await callback.answer()
    await callback.message.answer(text, reply_markup=_markup(rows))


@router.callback_query(F.data == "mr_menu")
async def cb_mr_menu(callback: CallbackQuery, **kwargs):
    if await _admin_only(callback, kwargs):
        from app.services import bot_menus
        await _show(callback, bot_menus.reminder_menu)


@router.callback_query(F.data.startswith("mr_tog_") | F.data.startswith("mr_hour_") | (F.data == "mr_cc"))
async def cb_mr_change(callback: CallbackQuery, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    from app.services import bot_menus
    from app.services import manager_digest as md
    data = callback.data
    db = SessionLocal()
    try:
        if data.startswith("mr_tog_"):
            bot_menus.toggle_recipient(db, int(data.rsplit("_", 1)[1]))
        elif data.startswith("mr_hour_"):
            md.save_settings(db, hour=int(data.rsplit("_", 1)[1]))
        else:
            md.save_settings(db, cc_admin=not md.get_settings(db).get("cc_admin"))
    finally:
        db.close()
    await _show(callback, bot_menus.reminder_menu, "Saved")


@router.callback_query(F.data == "mr_preview")
async def cb_mr_preview(callback: CallbackQuery, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    from app.services import manager_digest as md
    db = SessionLocal()
    try:
        text = md.render(md.collect(db), title="📋 All open items")
    finally:
        db.close()
    await callback.answer()
    await callback.message.answer(text, reply_markup=_markup([[("🔙 Manager reminder", "mr_menu_new")]]))


@router.callback_query(F.data == "mr_send")
async def cb_mr_send(callback: CallbackQuery, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    import asyncio
    from app.services import manager_digest as md

    def _run():
        db = SessionLocal()
        try:
            return md.daily(db, force=True)
        finally:
            db.close()

    await callback.answer("Sending…")
    try:
        sent = await asyncio.to_thread(_run)
        note = f"📨 Reminder sent now to {sent} person(s) (people with nothing open get nothing)."
    except Exception as exc:  # noqa: BLE001
        note = f"Sending failed: {exc}"
    await callback.message.answer(note, reply_markup=_markup([[("🔙 Manager reminder", "mr_menu_new")]]))


@router.callback_query(F.data == "tk_menu")
async def cb_tk_menu(callback: CallbackQuery, state: FSMContext, **kwargs):
    if await _admin_only(callback, kwargs):
        await state.clear()
        from app.services import bot_menus
        await _show(callback, bot_menus.tasks_menu)


@router.callback_query(F.data == "tk_new")
async def cb_tk_new(callback: CallbackQuery, **kwargs):
    if await _admin_only(callback, kwargs):
        from app.services import bot_menus
        await _show(callback, bot_menus.task_user_menu)


@router.callback_query(F.data.startswith("tk_for_"))
async def cb_tk_for(callback: CallbackQuery, state: FSMContext, **kwargs):
    if not await _admin_only(callback, kwargs):
        return
    user_id = int(callback.data.rsplit("_", 1)[1])
    db = SessionLocal()
    try:
        user = db.get(models.User, user_id)
        name = user.username if user else None
    finally:
        db.close()
    if name is None:
        await callback.answer("User not found.", show_alert=True)
        return
    await state.set_state(NewTaskState.waiting_for_text)
    await state.update_data(assignee_id=user_id)
    await callback.answer()
    await callback.message.edit_text(f"Write the task for {name} in one message:",
                                     reply_markup=_markup([[("Cancel", "tk_menu")]]))


@router.message(NewTaskState.waiting_for_text)
async def msg_new_task(message: Message, state: FSMContext, **kwargs):
    data = await state.get_data()
    await state.clear()
    if not _can_manage_users(kwargs):
        return
    db = SessionLocal()
    try:
        user = db.get(models.User, int(data.get("assignee_id") or 0))
    finally:
        db.close()
    if user is None or not (message.text or "").strip() or message.text.startswith("/"):
        await message.answer("Task not created.", reply_markup=_markup([[("🔙 Tasks", "tk_menu_new")]]))
        return
    await _create_task(message, kwargs, user.id, message.text)


async def _create_task(message: Message, kwargs: dict, assignee_id: int, text: str) -> None:
    """Create a task, tell the admin, and send it to the assignee with a Reply button."""
    from app.services import manager_digest as md
    db_user = kwargs.get("db_user") or {}
    db = SessionLocal()
    try:
        user = db.get(models.User, assignee_id)
        task = md.add_task(db, user, text, db_user.get("id"))
        chat = str(user.telegram_id) if user.telegram_id else None
        task_id, name = task.id, user.username
    finally:
        db.close()
    await message.answer(f"✅ Task #{task_id} created for {name}.",
                         reply_markup=_markup([[("🔙 Tasks", "tk_menu_new")]]))
    if chat:
        try:
            await message.bot.send_message(
                chat, f"📝 New task from Maximus (#{task_id}):\n\n{text.strip()}",
                reply_markup=_markup([[(f"✍️ Reply to task #{task_id}", f"mgr_reply_{task_id}")]]))
        except Exception as exc:  # noqa: BLE001 - user has not pressed Start yet
            await message.answer(f"(Not delivered now: {exc}. It will show on their /start and in the morning reminder.)")


# ===========================================================================
# MAIN MENU CALLBACKS
# ===========================================================================

# --- Back to main menu ---
@router.callback_query(F.data == "main_menu")
async def cb_main_menu(callback: CallbackQuery, **kwargs):
    db_user = kwargs.get("db_user") or {}
    greeting = (
        f"Welcome, {db_user.get('username', 'operator')}!\n\n"
        "Select action:"
    )
    await callback.message.edit_text(greeting, reply_markup=build_main_keyboard(db_user, kwargs))
    await callback.answer()


# ===========================================================================
# ADMIN FLOW — "⚙️ Settings"
# ===========================================================================

@router.callback_query(F.data == "settings")
async def cb_settings(callback: CallbackQuery, **kwargs):
    """Admin settings menu."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    from app.services import bot_menus
    text, rows = bot_menus.settings_menu()
    await callback.message.edit_text(text, reply_markup=_markup(rows))
    await callback.answer()


# --- User Management submenu ---
@router.callback_query(F.data == "user_mgmt")
async def cb_user_mgmt(callback: CallbackQuery, **kwargs):
    """User management: Add / Edit / Delete user / User List."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    await callback.message.edit_text(
        "👥 *User Management*\nSelect action:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📋 User List", callback_data="user_list")],
                [InlineKeyboardButton(text="➕ Add User", callback_data="add_user")],
                [InlineKeyboardButton(text="🔙 Back", callback_data="settings")],
            ]
        ),
    )
    await callback.answer()


# ===========================================================================
# USER LIST — View all bot users
# ===========================================================================

@router.callback_query(F.data == "user_list")
async def cb_user_list(callback: CallbackQuery, **kwargs):
    """Show list of all Telegram bot users."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    db = SessionLocal()
    try:
        users = (
            db.query(models.User)
            .filter(models.User.telegram_id.isnot(None))
            .order_by(models.User.id.asc())
            .all()
        )

        if not users:
            await callback.message.edit_text(
                "👥 *User List*\n\nNo bot users found.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            await callback.answer()
            return

        text_lines = ["👥 *Bot Users:*\n"]
        buttons = []
        for u in users:
            tg_id = u.telegram_id
            init_tg = os.getenv("INIT_ADMIN_TG_ID", "").strip()
            is_super = bool(init_tg and str(tg_id) == init_tg)
            role_label = "🔧 Admin" if u.tg_role == "admin" else "👤 User"
            lock = " 🔒" if is_super else ""

            text_lines.append(
                f"• *{u.username}*{lock} | TG: `{tg_id}` | {role_label}"
            )
            buttons.append(
                [InlineKeyboardButton(
                    text=f"{u.username} ({u.tg_role})",
                    callback_data=f"edituser_{u.id}"
                )]
            )

        buttons.append(
            [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
        )

        await callback.message.edit_text(
            "\n".join(text_lines),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    finally:
        db.close()
    await callback.answer()


# ===========================================================================
# EDIT USER FLOW — change role, toggle AI, delete
# ===========================================================================

@router.callback_query(F.data.startswith("edituser_"))
async def cb_edit_user(callback: CallbackQuery, **kwargs):
    """Show edit user screen with current settings."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    try:
        user_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid user ID")
        return

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(
            models.User.id == user_id,
            models.User.telegram_id.isnot(None),
        ).first()

        if not user:
            await callback.answer("User not found")
            return

        is_super = _is_superadmin(user, kwargs)
        role_label = "🔧 Admin" if user.tg_role == "admin" else "👤 User"
        lock_text = " 🔒 Superadmin (cannot be edited)" if is_super else ""

        text = (
            f"✏️ *Edit User*\n\n"
            f"Username: `{user.username}`\n"
            f"Telegram ID: `{user.telegram_id}`\n"
            f"Role: *{role_label}*\n"
            f"{lock_text}\n\n"
            "Select action:"
        )

        kb = []
        if not is_super:
            kb.append([InlineKeyboardButton(
                text="🔀 Toggle Role (Admin ↔ User)",
                callback_data=f"togglerole_{user.id}"
            )])
            kb.append([InlineKeyboardButton(
                text="🗑 Delete User",
                callback_data=f"deluser_{user.id}"
            )])
        kb.append([InlineKeyboardButton(text="🔙 User List", callback_data="user_list")])

        await callback.message.edit_text(
            text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb),
        )
    finally:
        db.close()
    await callback.answer()


# --- Toggle Role ---
@router.callback_query(F.data.startswith("togglerole_"))
async def cb_toggle_role(callback: CallbackQuery, **kwargs):
    """Toggle a user's tg_role between admin and user."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    try:
        user_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid user ID")
        return

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(
            models.User.id == user_id,
            models.User.telegram_id.isnot(None),
        ).first()

        if not user:
            await callback.answer("User not found")
            return

        if _is_superadmin(user, kwargs):
            await callback.answer("Cannot edit superadmin.", show_alert=True)
            return

        # Guard: cannot demote the last admin
        if user.tg_role == "admin":
            admin_count = (
                db.query(models.User)
                .filter(models.User.tg_role == "admin", models.User.telegram_id.isnot(None))
                .count()
            )
            if admin_count <= 1:
                await callback.answer(
                    "Cannot demote last admin. Promote another user first.",
                    show_alert=True,
                )
                return

        new_role = "user" if user.tg_role == "admin" else "admin"
        user.tg_role = new_role
        db.commit()

        await callback.answer(f"Role changed to {'Admin' if new_role == 'admin' else 'User'}.")
        # Refresh the edit view
        await cb_edit_user(callback, **kwargs)
    finally:
        db.close()


# ===========================================================================
# ADMIN FLOW — "➕ Add User"
# ===========================================================================

@router.callback_query(F.data == "add_user")
async def cb_add_user_start(callback: CallbackQuery, state: FSMContext, **kwargs):
    """Admin tapped 'Add User' — ask for Telegram ID."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    await callback.message.edit_text(
        "🔑 Enter Telegram ID of the new user (digits only):\n\n"
        "Example: 123456789",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")]
            ]
        ),
    )
    await state.set_state(AddUserState.waiting_for_tg_id)
    await callback.answer()


@router.message(AddUserState.waiting_for_tg_id)
async def fsm_tg_id_received(message: Message, state: FSMContext):
    """Validate the typed Telegram ID (digits only)."""
    raw = message.text.strip() if message.text else ""

    if not raw.isdigit():
        await message.answer(
            "Telegram ID must contain only digits. Try again:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")]
                ]
            ),
        )
        return

    tg_id = int(raw)
    await state.update_data(new_tg_id=tg_id)

    # Ask for role
    await message.answer(
        f"Telegram ID: `{tg_id}`\n\nSelect role for the new user:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="👤 User", callback_data="role_user")],
                [InlineKeyboardButton(text="🔧 Admin", callback_data="role_admin")],
                [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")],
            ]
        ),
    )
    await state.set_state(AddUserState.waiting_for_role)


@router.callback_query(AddUserState.waiting_for_role, F.data.in_({"role_user", "role_admin"}))
async def fsm_role_selected(callback: CallbackQuery, state: FSMContext):
    """Role selected — show confirmation."""
    role_value = "user" if callback.data == "role_user" else "admin"
    await state.update_data(new_role=role_value)

    data = await state.get_data()
    tg_id = data.get("new_tg_id")
    role_label = "Admin" if role_value == "admin" else "User"
    await callback.message.edit_text(
        "*Confirm new user*\n\n"
        f"Telegram ID: `{tg_id}`\n"
        f"Role: *{role_label}*\n\n"
        "Confirm creation?",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ Confirm", callback_data="confirm_add")],
                [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")],
            ]
        ),
    )
    await state.set_state(AddUserState.confirm)
    await callback.answer()


@router.callback_query(AddUserState.confirm, F.data == "confirm_add")
async def fsm_confirm_add(callback: CallbackQuery, state: FSMContext):
    """Final confirmation — save to database."""
    fsm_data = await state.get_data()
    tg_id = fsm_data.get("new_tg_id")
    role_value = fsm_data.get("new_role", "user")

    db = SessionLocal()
    try:
        # Check for duplicate
        existing = db.query(models.User).filter(
            models.User.telegram_id == tg_id
        ).first()
        if existing:
            await callback.message.edit_text(
                f"User with Telegram ID `{tg_id}` already exists.\n"
                f"Username: {existing.username}, role: {existing.tg_role or 'user'}",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            await state.clear()
            await callback.answer()
            return

        # Create a system-generated username for the bot user
        username = f"tg_{tg_id}"
        counter = 1
        while db.query(models.User).filter(models.User.username == username).first():
            username = f"tg_{tg_id}_{counter}"
            counter += 1

        new_user = models.User(
            username=username,
            email="",
            password_hash="",  # Bot users don't have passwords
            telegram_id=tg_id,
            tg_role=role_value,
            can_use_ai=False,
            is_inactive=False,
        )
        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        role_label = "Admin" if role_value == "admin" else "User"
        await callback.message.edit_text(
            f"*User created successfully!*\n\n"
            f"Telegram ID: `{tg_id}`\n"
            f"System name: `{username}`\n"
            f"Role: *{role_label}*\n"
            f"The user can start using the bot by sending /start",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                ]
            ),
        )
    except Exception as e:
        db.rollback()
        await callback.message.edit_text(
            f"Error creating user: {str(e)}",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                ]
            ),
        )
    finally:
        db.close()

    await state.clear()
    await callback.answer()


# ===========================================================================
# ADMIN FLOW — "🗑 Delete User"
# ===========================================================================

@router.callback_query(F.data == "del_user")
async def cb_del_user_start(callback: CallbackQuery, state: FSMContext, **kwargs):
    """Admin tapped 'Delete User' — show list of bot users to choose from."""
    if not _can_manage_users(kwargs):
        await callback.answer("Access denied.", show_alert=True)
        return

    db = SessionLocal()
    try:
        users = (
            db.query(models.User)
            .filter(models.User.telegram_id.isnot(None))
            .order_by(models.User.id.asc())
            .all()
        )

        if not users:
            await callback.message.edit_text(
                "🗑 No bot users found.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            await callback.answer()
            return

        buttons = []
        for u in users:
            role_label = u.tg_role or "user"
            label = f"{u.username} [{role_label}] — TG: {u.telegram_id}"
            buttons.append(
                [InlineKeyboardButton(text=label, callback_data=f"deluser_{u.id}")]
            )
        buttons.append(
            [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")]
        )

        await callback.message.edit_text(
            "🗑 *Select user to delete:*",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    finally:
        db.close()
    await callback.answer()


@router.callback_query(F.data.startswith("deluser_"))
async def cb_deluser_selected(callback: CallbackQuery, state: FSMContext, **kwargs):
    """User tapped a user to delete — show confirmation."""
    try:
        user_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid user ID")
        return

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(
            models.User.id == user_id
        ).first()

        if not user:
            await callback.message.edit_text(
                "User not found.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            await callback.answer()
            return

        # Guard: cannot delete superadmin
        if _is_superadmin(user, kwargs):
            await callback.answer("Cannot delete superadmin.", show_alert=True)
            await callback.message.edit_text(
                "⚠️ This user is the initial admin configured in .env and cannot be deleted.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            return

        # Guard: cannot delete the last remaining admin
        if user.tg_role == "admin":
            admin_count = (
                db.query(models.User)
                .filter(models.User.tg_role == "admin", models.User.telegram_id.isnot(None))
                .count()
            )
            if admin_count <= 1:
                await callback.answer("Cannot delete last admin.", show_alert=True)
                return

        tg_id = user.telegram_id
        role_label = user.tg_role or "user"

        await state.update_data(del_tg_id=tg_id, del_username=user.username, del_role=role_label)

        await callback.message.edit_text(
            f"*Confirm deletion*\n\n"
            f"Telegram ID: `{tg_id}`\n"
            f"Username: *{user.username}*\n"
            f"Role: *{role_label}*\n\n"
            f"Are you sure you want to delete this user?",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="✅ Confirm Delete", callback_data="confirm_delete_user")],
                    [InlineKeyboardButton(text="Cancel", callback_data="user_mgmt")],
                ]
            ),
        )
        await state.set_state(DelUserState.confirm)
    finally:
        db.close()
    await callback.answer()


@router.callback_query(DelUserState.confirm, F.data == "confirm_delete_user")
async def fsm_confirm_delete_user(callback: CallbackQuery, state: FSMContext):
    """Delete the user from database."""
    fsm_data = await state.get_data()
    tg_id = fsm_data.get("del_tg_id")
    username = fsm_data.get("del_username", "unknown")

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(
            models.User.telegram_id == tg_id
        ).first()

        if not user:
            await callback.message.edit_text(
                f"User with Telegram ID `{tg_id}` no longer exists.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                    ]
                ),
            )
            await state.clear()
            await callback.answer()
            return

        db.delete(user)
        db.commit()

        await callback.message.edit_text(
            f"*User deleted successfully!*\n\n"
            f"Username: `{username}`\n"
            f"Telegram ID: `{tg_id}`\n\n"
            f"This user will no longer have access to the bot.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                ]
            ),
        )
    except Exception as e:
        db.rollback()
        await callback.message.edit_text(
            f"Error deleting user: {str(e)}",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 User Management", callback_data="user_mgmt")]
                ]
            ),
        )
    finally:
        db.close()

    await state.clear()
    await callback.answer()


# ===========================================================================
# USER FLOW — "📦 Orders"
# ===========================================================================

@router.callback_query(F.data == "orders")
async def cb_orders_list(callback: CallbackQuery):
    """Redirect to paginated orders (active only, page 0)."""
    await cb_orders_paginated(callback, offset=0, filter_mode="active")
    await callback.answer()


# --- Paginated orders with active/all filter ---
async def cb_orders_paginated(callback: CallbackQuery, offset: int = 0, filter_mode: str = "active"):
    """Show orders with pagination (10 per page) and active/all filter."""
    page_size = 10

    db = SessionLocal()
    try:
        query = db.query(models.PurchaseOrder)
        if filter_mode == "active":
            query = query.filter(models.PurchaseOrder.is_archived == False)

        total = query.count()
        total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        orders = (
            query.order_by(models.PurchaseOrder.created_at.desc())
            .offset(offset)
            .limit(page_size)
            .all()
        )

        header = "*Active Orders:*" if filter_mode == "active" else "*All Orders:*"
        header += f"\nPage {offset // page_size + 1}/{total_pages}"

        if not orders:
            await callback.message.edit_text(
                f"📦 {header}\nNo orders found.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")]
                    ]
                ),
            )
            return

        buttons = []
        for po in orders:
            dia = f"{(po.diameter or 0):.2f}"
            length = int(po.length or 0)
            pd_val = int(po.pd or 0)
            cu_val = int(po.cu or 0)
            pcs_per_1000 = (po.target_qty or 0) / 1000

            if po.target_qty and po.target_qty % 1000 == 0:
                qty_label = f"{int(pcs_per_1000)}k pcs"
            else:
                qty_label = f"{pcs_per_1000:.1f}k pcs"

            label = (
                f"{po.mo_number} — {dia}*{length} PD {pd_val} CU {cu_val} — {qty_label}"
            )
            buttons.append(
                [InlineKeyboardButton(text=label, callback_data=f"order_{po.id}")]
            )

        # Filter toggle row
        toggle_row = []
        if filter_mode == "active":
            toggle_row.append(
                InlineKeyboardButton(text="📋 Show All", callback_data="orders_p0_all")
            )
        else:
            toggle_row.append(
                InlineKeyboardButton(text="🟢 Active Only", callback_data="orders_p0_active")
            )
        buttons.append(toggle_row)

        # Pagination row
        pag_row = []
        if offset > 0:
            prev_offset = max(0, offset - page_size)
            pag_row.append(
                InlineKeyboardButton(
                    text="⬅ Prev 10", callback_data=f"orders_p{prev_offset}_{filter_mode}"
                )
            )
        if offset + page_size < total:
            next_offset = offset + page_size
            pag_row.append(
                InlineKeyboardButton(
                    text="Next 10 ➡", callback_data=f"orders_p{next_offset}_{filter_mode}"
                )
            )
        if pag_row:
            buttons.append(pag_row)

        buttons.append(
            [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")]
        )

        await callback.message.edit_text(
            header + "\nSelect an order to view:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    finally:
        db.close()


# Handler for paginated orders callbacks
@router.callback_query(F.data.startswith("orders_p"))
async def handle_orders_paginated(callback: CallbackQuery):
    """Parse orders_p{offset}_{filter} callback."""
    try:
        parts = callback.data.replace("orders_p", "").split("_", 1)
        offset = int(parts[0])
        filter_mode = parts[1] if len(parts) > 1 else "active"
    except (ValueError, IndexError):
        offset = 0
        filter_mode = "active"

    await cb_orders_paginated(callback, offset=offset, filter_mode=filter_mode)
    await callback.answer()


# --- Single order detail ---
@router.callback_query(F.data.startswith("order_"))
async def cb_order_detail(callback: CallbackQuery):
    """Show order detail card with options."""
    try:
        po_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid order ID")
        return

    db = SessionLocal()
    try:
        po = db.query(models.PurchaseOrder).filter(
            models.PurchaseOrder.id == po_id
        ).first()

        if not po:
            await callback.answer("Order not found")
            return

        report_count = (
            db.query(models.ProductionReport)
            .filter(models.ProductionReport.mo_number == po.mo_number)
            .count()
        )

        dia = f"{(po.diameter or 0):.2f}"
        length = int(po.length or 0)
        pd_val = int(po.pd or 0)
        cu_val = int(po.cu or 0)

        detail_text = (
            f"📦 *Order {po.mo_number}*\n\n"
            f"Specification: {dia}×{length} PD {pd_val} CU {cu_val}\n\n"
            f"Target qty: {po.target_qty} pcs\n"
            f"Produced: {po.produced_qty} pcs\n"
            f"Diameter: {dia} mm\n"
            f"Length: {length} mm\n"
            f"PD: {pd_val} mmWg\n"
            f"CU: {cu_val}\n"
            f"Weight: {po.weight} mg\n"
            f"Box type: {po.box_type}\n"
            f"Reports: {report_count}\n"
            f"{'🔒 Archived' if po.is_archived else '🟢 Active'}"
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📊 Statistics", callback_data=f"stats_{po.id}")],
                [InlineKeyboardButton(text="📄 Reports", callback_data=f"reports_{po.id}")],
                [InlineKeyboardButton(text="⬅ Back to Orders", callback_data="orders")],
            ]
        )

        await callback.message.edit_text(
            detail_text,
            parse_mode="Markdown",
            reply_markup=keyboard,
        )
    finally:
        db.close()
    await callback.answer()


# ===========================================================================
# STATISTICS — simplified digital format
# ===========================================================================

_stats_cache = {}


@router.callback_query(F.data.startswith("stats_"))
async def cb_po_stats(callback: CallbackQuery):
    """Show simplified statistics for a purchase order (digital format)."""
    try:
        po_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid order ID")
        return

    db = SessionLocal()
    try:
        po = db.query(models.PurchaseOrder).filter(
            models.PurchaseOrder.id == po_id
        ).first()
        if not po:
            await callback.answer("Order not found")
            return

        reports = (
            db.query(models.ProductionReport)
            .filter(models.ProductionReport.mo_number == po.mo_number)
            .order_by(models.ProductionReport.id.asc())
            .all()
        )

        total_rods = 0
        total_machine_counter = 0
        total_waste = 0.0

        total_acetate = 0.0
        total_paper = 0.0
        total_pva = 0.0
        total_hm = 0.0
        total_tri = 0.0

        for r in reports:
            total_rods += r.produced_rods or 0
            total_machine_counter += r.machine_counter or 0
            total_waste += r.waste_kg or 0.0
            total_acetate += r.total_acetate or 0.0
            total_paper += r.total_paper or 0.0
            total_pva += r.total_pva or 0.0
            total_hm += r.total_hm or 0.0
            total_tri += r.total_triacetin or 0.0

        diff_pcs = total_machine_counter - total_rods
        diff_pct_summary = (diff_pcs / total_machine_counter * 100) if total_machine_counter > 0 else 0.0
        remaining = po.target_qty - total_rods

        if diff_pct_summary < 0 and abs(diff_pct_summary) > 0.5:
            diff_marker = "🔴"
        elif abs(diff_pct_summary) > 2.0:
            diff_marker = "🟠⚠"
        elif abs(diff_pct_summary) > 1.0:
            diff_marker = "⚠️"
        else:
            diff_marker = ""

        dia = f"{(po.diameter or 0):.2f}"
        length = int(po.length or 0)
        pd_val = int(po.pd or 0)
        cu_val = int(po.cu or 0)

        stats_text = (
            f"*Statistic {po.mo_number}*\n"
            f"Specification: {dia}×{length} PD {pd_val} CU {cu_val}\n\n"
            f"Target rods: {po.target_qty}\n"
            f"Rods produced: {total_rods}\n"
            f"Machine counter: {total_machine_counter}\n"
            f"Difference: {diff_pcs} ({diff_pct_summary:.1f}%) {diff_marker}\n"
            f"*Remains to be produced: {remaining}*\n"
            f"Scrap: {total_waste:.2f} kg"
        )

        mats_used = (
            total_acetate > 0 or total_paper > 0 or total_pva > 0
            or total_hm > 0 or total_tri > 0
        )
        if mats_used:
            stats_text += (
                f"\n\n*Material Consumption Details:*\n"
                f"• Acetate: {total_acetate:.2f} kg\n"
                f"• Paper: {total_paper:.2f} Bob\n"
                f"• PVA Glue: {total_pva:.2f} kg\n"
                f"• Hot Melt Glue: {total_hm:.2f} kg\n"
                f"• Triacetin: {total_tri:.2f} kg"
            )

        _stats_cache[po_id] = {
            "po": po,
            "reports": reports,
            "timestamp": datetime.now(),
        }

        await callback.message.edit_text(
            stats_text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="📄 Download PDF (Audit)", callback_data=f"auditpdf_{po.id}")],
                    [InlineKeyboardButton(text="⬅ Back to Order", callback_data=f"order_{po.id}")],
                    [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")],
                ]
            ),
        )
    finally:
        db.close()
    await callback.answer()


# --- Audit PDF for a PO ---
@router.callback_query(F.data.startswith("auditpdf_"))
async def cb_audit_pdf(callback: CallbackQuery, bot: Bot):
    """Generate and send audit PDF for a purchase order."""
    try:
        po_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid order ID")
        return

    cached = _stats_cache.get(po_id)
    if not cached or (datetime.now() - cached["timestamp"]).total_seconds() > 300:
        await callback.answer("Data expired. Please open statistics again.", show_alert=True)
        return

    po = cached["po"]
    reports = cached["reports"]

    await callback.answer("Generating PDF audit...")

    try:
        generator = PDFReportGenerator()
        result = generator.generate_audit_pdf(po, reports)

        if not result.get("success"):
            await callback.message.answer(
                f"PDF generation error: {result.get('error', 'Unknown error')}",
            )
            return

        pdf_path = result["path"]
        if not os.path.isfile(pdf_path):
            await callback.message.answer("PDF file was not created on server.")
            return

        document = FSInputFile(pdf_path)
        await bot.send_document(
            chat_id=callback.message.chat.id,
            document=document,
            caption=f"Audit: {po.mo_number}",
        )

        db_user = {}
        await callback.message.answer(
            "PDF sent. Select action:",
            reply_markup=build_main_keyboard(db_user, {}),
        )
    except Exception as e:
        await callback.message.answer(f"Error generating PDF: {str(e)}")

    await callback.answer()


# --- Reports list for a specific PO ---
@router.callback_query(F.data.startswith("reports_"))
async def cb_po_reports(callback: CallbackQuery):
    """List reports for a specific purchase order — tap for Digital/PDF options."""
    try:
        po_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid order ID")
        return

    db = SessionLocal()
    try:
        po = db.query(models.PurchaseOrder).filter(
            models.PurchaseOrder.id == po_id
        ).first()
        if not po:
            await callback.answer("Order not found")
            return

        reports = (
            db.query(models.ProductionReport)
            .filter(models.ProductionReport.mo_number == po.mo_number)
            .order_by(models.ProductionReport.id.desc())
            .limit(15)
            .all()
        )

        if not reports:
            await callback.message.edit_text(
                f"No reports for order {po.mo_number}.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="⬅ Back to Order", callback_data=f"order_{po.id}")]
                    ]
                ),
            )
            await callback.answer()
            return

        buttons = []
        for r in reports:
            label = (
                f"{r.report_date} | {r.machine_name} | {r.shift_name} | "
                f"{r.produced_rods} pcs"
            )
            buttons.append(
                [InlineKeyboardButton(text=label, callback_data=f"reportopt_{r.id}")]
            )
        buttons.append(
            [InlineKeyboardButton(text="⬅ Back to Order", callback_data=f"order_{po.id}")]
        )

        await callback.message.edit_text(
            f"*Reports for order {po.mo_number}:*\n"
            "Tap a report to choose format (Digital / PDF):",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    finally:
        db.close()
    await callback.answer()


# ===========================================================================
# USER FLOW — "📊 Reports"
# ===========================================================================

@router.callback_query(F.data == "reports")
async def cb_reports_list(callback: CallbackQuery):
    """Redirect to paginated reports (today, page 0)."""
    await cb_reports_paginated(callback, offset=0, filter_mode="today")
    await callback.answer()


async def cb_reports_paginated(callback: CallbackQuery, offset: int = 0, filter_mode: str = "today"):
    """Show reports with pagination (10 per page) and date filter."""
    page_size = 10
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow_start = today_start + timedelta(days=1)
    yesterday_start = today_start - timedelta(days=1)

    db = SessionLocal()
    try:
        query = db.query(models.ProductionReport)

        if filter_mode == "today":
            query = query.filter(models.ProductionReport.sync_at >= today_start)
            header = "*Today's Reports:*"
        elif filter_mode == "yesterday":
            query = query.filter(
                models.ProductionReport.sync_at >= yesterday_start,
                models.ProductionReport.sync_at < today_start,
            )
            header = "*Yesterday's Reports:*"
        else:
            header = "*All Reports:*"

        total = query.count()
        total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        reports = (
            query.order_by(models.ProductionReport.id.desc())
            .offset(offset)
            .limit(page_size)
            .all()
        )

        header += f"\nPage {offset // page_size + 1}/{total_pages}"

        if not reports:
            await callback.message.edit_text(
                f"📊 {header}\nNo reports found.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")]
                    ]
                ),
            )
            return

        buttons = []
        for r in reports:
            label = f"{r.report_date} | {r.machine_name} | {r.shift_name}"
            buttons.append(
                [InlineKeyboardButton(text=label, callback_data=f"reportopt_{r.id}")]
            )

        toggle_row = []
        if filter_mode == "today":
            toggle_row.append(InlineKeyboardButton(text="📅 Yesterday", callback_data="rptlist_p0_yesterday"))
            toggle_row.append(InlineKeyboardButton(text="📊 All Reports", callback_data="rptlist_p0_all"))
        elif filter_mode == "yesterday":
            toggle_row.append(InlineKeyboardButton(text="📅 Today", callback_data="rptlist_p0_today"))
            toggle_row.append(InlineKeyboardButton(text="📊 All Reports", callback_data="rptlist_p0_all"))
        else:
            toggle_row.append(InlineKeyboardButton(text="📅 Today", callback_data="rptlist_p0_today"))
            toggle_row.append(InlineKeyboardButton(text="📅 Yesterday", callback_data="rptlist_p0_yesterday"))
        buttons.append(toggle_row)

        pag_row = []
        if offset > 0:
            prev_offset = max(0, offset - page_size)
            pag_row.append(
                InlineKeyboardButton(text="⬅ Prev 10", callback_data=f"rptlist_p{prev_offset}_{filter_mode}")
            )
        if offset + page_size < total:
            next_offset = offset + page_size
            pag_row.append(
                InlineKeyboardButton(text="Next 10 ➡", callback_data=f"rptlist_p{next_offset}_{filter_mode}")
            )
        if pag_row:
            buttons.append(pag_row)

        buttons.append(
            [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")]
        )

        await callback.message.edit_text(
            header + "\nTap a report to choose format (Digital / PDF):",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    finally:
        db.close()


@router.callback_query(F.data.startswith("rptlist_p"))
async def handle_reports_paginated(callback: CallbackQuery):
    """Parse rptlist_p{offset}_{filter} callback."""
    try:
        tail = callback.data.replace("rptlist_p", "")
        if "_" in tail:
            parts = tail.split("_", 1)
            offset = int(parts[0])
            filter_mode = parts[1]
        else:
            offset = int(tail)
            filter_mode = "today"
    except (ValueError, IndexError):
        offset = 0
        filter_mode = "today"

    await cb_reports_paginated(callback, offset=offset, filter_mode=filter_mode)
    await callback.answer()


# ===========================================================================
# REPORT OPTIONS — Digital / PDF choice
# ===========================================================================

@router.callback_query(F.data.startswith("reportopt_"))
async def cb_report_options(callback: CallbackQuery):
    """Show Digital / PDF choice for a report."""
    try:
        report_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid report ID")
        return

    await callback.message.edit_text(
        "*Select report format:*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📝 Digital (text)", callback_data=f"digital_{report_id}")],
                [InlineKeyboardButton(text="📄 PDF", callback_data=f"genpdf_{report_id}")],
                [InlineKeyboardButton(text="🔙 Main Menu", callback_data="main_menu")],
            ]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("digital_"))
async def cb_digital_report(callback: CallbackQuery):
    """Send the report as text in the same format as the submission message."""
    try:
        report_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid report ID")
        return

    await callback.answer("Loading report...")

    db = SessionLocal()
    try:
        report = db.query(models.ProductionReport).filter(
            models.ProductionReport.id == report_id
        ).first()

        if not report:
            await callback.message.answer("Report not found in database.")
            return

        po = db.query(models.PurchaseOrder).filter(
            models.PurchaseOrder.mo_number == report.mo_number
        ).first()

        text = build_digital_report_text(report, po, db)

        await callback.message.answer(text, parse_mode=None)
        await callback.message.answer(
            "Select action:",
            reply_markup=build_main_keyboard({}, {}),
        )
    finally:
        db.close()
    await callback.answer()


# ===========================================================================
# PDF GENERATION
# ===========================================================================

@router.callback_query(F.data.startswith("genpdf_"))
async def cb_generate_pdf(callback: CallbackQuery, bot: Bot):
    """Generate PDF for a specific report and send it to the user."""
    try:
        report_id = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid report ID")
        return

    await callback.answer("Generating PDF...")

    db = SessionLocal()
    try:
        report = db.query(models.ProductionReport).filter(
            models.ProductionReport.id == report_id
        ).first()

        if not report:
            await callback.message.answer("Report not found in database.")
            return

        report_data = {
            "report_date": report.report_date or "",
            "shift_name": report.shift_name or "",
            "machine_name": report.machine_name or "",
            "operator_name": report.operator_name or "",
            "po_number": report.mo_number or "",
            "lot_number": report.lot_number or "",
            "shift_time_range": report.shift_time_range or "",
            "box_type": report.box_type or 0,
            "diameter": report.diameter or 0,
            "length": report.length or 0,
            "pd": report.pd or 0,
            "cu": getattr(report, 'cu', 0) or 0,
            "weight": report.weight or 0,
            "boxes_produced": report.boxes_produced or 0,
            "produced_rods": report.produced_rods or 0,
            "machine_counter": report.machine_counter or 0,
            "difference": report.difference or 0,
            "diff_percent": report.diff_percent or "0%",
            "waste_kg": report.waste_kg or 0,
            "machine_efficiency": report.machine_efficiency or 0,
            "total_acetate": report.total_acetate or 0,
            "total_paper": report.total_paper or 0,
            "total_pva": report.total_pva or 0,
            "total_hm": report.total_hm or 0,
            "total_triacetin": report.total_triacetin or 0,
            "remarks": report.remarks or "",
        }

        try:
            if report.materials_json:
                parsed = json.loads(report.materials_json)
                report_data["acetate_list"] = parsed.get("acetate_list", [])
                report_data["paper_list"] = parsed.get("paper_list", [])
                report_data["pva_list"] = parsed.get("pva_list", [])
                report_data["hm_list"] = parsed.get("hm_list", [])
                report_data["tri_list"] = parsed.get("tri_list", [])
                report_data["base_rod_list"] = parsed.get("base_rod_list", [])
            else:
                report_data["acetate_list"] = []
                report_data["paper_list"] = []
                report_data["pva_list"] = []
                report_data["hm_list"] = []
                report_data["tri_list"] = []
        except Exception:
            report_data["acetate_list"] = []
            report_data["paper_list"] = []
            report_data["pva_list"] = []
            report_data["hm_list"] = []
            report_data["tri_list"] = []

        await generate_and_send_pdf(report_data, callback.message.chat.id, bot)

        await callback.message.answer(
            "PDF sent. Select action:",
            reply_markup=build_main_keyboard({}, {}),
        )

    except Exception as e:
        await callback.message.answer(f"Error generating PDF: {str(e)}")
    finally:
        db.close()
