import re
import secrets
from datetime import date, datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyKeyboardMarkup, KeyboardButton

from .database import EDIT_ROLES, INVITE_ROLES, ROLE_LABEL, ROLE_RANK, Database

router = Router()
router.message.filter(F.chat.type == "private")
MOSCOW = ZoneInfo("Europe/Moscow")
ROLE_ALIASES = {"admin": "admin", "curator": "curator", "zga": "zga", "ozga": "ozga"}


class ReportForm(StatesGroup):
    answered = State()
    punishments = State()
    minutes = State()
    proof = State()


class ProfileStatsForm(StatesGroup):
    target_id = State()
    values = State()


def main_keyboard(is_leader: bool) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text="📊 Мой отчёт"), KeyboardButton(text="👤 Профиль")]]
    if is_leader:
        rows.append([KeyboardButton(text="🛡 Админ-меню")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_menu_keyboard(role: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📨 Отчёты на проверке", callback_data="adminhelp:pending"),
            InlineKeyboardButton(text="👥 Список администраторов", callback_data="adminhelp:admins"),
        ],
        [
            InlineKeyboardButton(text="🎟 Создать приглашение", callback_data="adminhelp:invite"),
            InlineKeyboardButton(text="⚖️ Выдать взыскание", callback_data="adminhelp:discipline"),
        ],
    ]
    if role in EDIT_ROLES:
        rows.extend([
            [
                InlineKeyboardButton(text="📊 Изменить профиль", callback_data="profileedit:start"),
                InlineKeyboardButton(text="🧾 Править отчёт", callback_data="adminhelp:setstats"),
            ],
            [
                InlineKeyboardButton(text="📌 Установить взыскания", callback_data="adminhelp:setdiscipline"),
            ],
            [InlineKeyboardButton(text="🪪 Назначить ник и уровень", callback_data="adminhelp:setadmin")],
            [InlineKeyboardButton(text="🚫 Снять администратора", callback_data="adminhelp:kickadmin")],
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def moscow_day() -> str:
    return datetime.now(MOSCOW).date().isoformat()


def is_leader(role: str) -> bool:
    return ROLE_RANK.get(role, 0) > 0


def can_manage(actor_role: str, target_role: str) -> bool:
    return ROLE_RANK.get(actor_role, -1) > ROLE_RANK.get(target_role, 99)


def attach_handlers(database: Database) -> Router:
    async def send_admin_list(message: Message) -> None:
        administrators = await database.list_admins()
        if not administrators:
            await message.answer("Зарегистрированных активных администраторов нет.")
            return

        header = f"Список администраторов · всего {len(administrators)}"
        chunks: list[str] = []
        current_chunk = header
        for index, admin in enumerate(administrators, start=1):
            nickname = admin["nickname"] or "ник не назначен"
            level = (
                str(admin["admin_level"])
                if admin["admin_level"] is not None
                else "не назначен"
            )
            telegram_name = f"@{admin['username']}" if admin["username"] else admin["full_name"]
            line = (
                f"\n{index}. {nickname} · уровень {level}\n"
                f"   {telegram_name} · ID {admin['telegram_id']}"
            )
            if len(current_chunk) + len(line) > 3500:
                chunks.append(current_chunk)
                current_chunk = header
            current_chunk += line
        if current_chunk:
            chunks.append(current_chunk)
        for chunk in chunks:
            await message.answer(chunk)

    async def require_active_reporter(message: Message, state: FSMContext) -> bool:
        if await database.get_user(message.from_user.id) is not None:
            return True
        await state.clear()
        await message.answer("Аккаунт неактивен. Отправка отчётов недоступна.")
        return False

    async def finish_report(
        message: Message, state: FSMContext, proof_file_id: str | None
    ) -> None:
        if not await require_active_reporter(message, state):
            return
        data = await state.get_data()
        saved = await database.save_report(
            message.from_user.id,
            data["game_day"],
            data["answered"],
            data["punishments"],
            data["minutes"],
            proof_file_id,
        )
        await state.clear()
        if not saved:
            await message.answer("Аккаунт неактивен. Отчёт не сохранён.")
            return
        proof_note = " Фото приложено." if proof_file_id else " Фото не приложено."
        await message.answer(
            f"Отчёт за {data['game_day']} отправлен руководству на проверку.\n"
            f"Репорты: {data['answered']}; наказания: {data['punishments']}; "
            f"время: {data['minutes']} мин.{proof_note}"
        )

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        user = await database.get_user(message.from_user.id)
        if user is None:
            await message.answer("Для регистрации запросите у руководства одноразовый код и отправьте: /register 123456")
            return
        leader = is_leader(user["role"])
        await message.answer(
            f"Здравствуйте, {user['full_name']}! Ваша роль: {ROLE_LABEL[user['role']]}.",
            reply_markup=main_keyboard(leader),
        )

    @router.message(Command("register"))
    async def register(message: Message) -> None:
        if message.chat.type != "private":
            await message.answer("Регистрация доступна только в личном чате с ботом.")
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) != 2 or re.fullmatch(r"[0-9]{6}", parts[1]) is None:
            await message.answer("Формат: /register 123456 (ровно шесть цифр).")
            return
        result = await database.register(
            parts[1], message.from_user.id, message.from_user.username,
            message.from_user.full_name,
        )
        if result == "already_registered":
            await message.answer("Ваш аккаунт уже зарегистрирован.")
        elif result == "invalid_code":
            await message.answer("Код недействителен, истёк или уже использован. Запросите новый у руководства.")
        else:
            await message.answer(
                f"Регистрация завершена. Ваша роль: {ROLE_LABEL[result]}.\n"
                "Игровой ник и уровень администратора назначит руководство.",
                reply_markup=main_keyboard(is_leader(result)),
            )

    @router.message(Command("invite"))
    async def invite(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await message.answer("Команда доступна только руководству.")
            return
        parts = (message.text or "").split()
        role = ROLE_ALIASES.get(parts[1].lower()) if len(parts) == 2 else None
        if role not in INVITE_ROLES or not can_manage(actor["role"], role):
            await message.answer("Укажите доступную младшую роль: /invite admin|curator|zga|ozga")
            return
        code = f"{secrets.randbelow(1_000_000):06d}"
        await database.create_invite(code, role, message.from_user.id)
        await message.answer(
            f"Код для роли «{ROLE_LABEL[role]}»: {code}\nДействует 24 часа и может быть использован один раз. Передавайте его только новому администратору."
        )

    @router.message(Command("report"))
    @router.message(F.text == "📊 Мой отчёт")
    async def report_start(message: Message, state: FSMContext) -> None:
        user = await database.get_user(message.from_user.id)
        if user is None:
            await message.answer("Сначала зарегистрируйтесь: /register 123456")
            return
        report = await database.report_for_day(message.from_user.id, moscow_day())
        if report and report["status"] != "rejected":
            await message.answer(f"Отчёт за {moscow_day()} уже отправлен. Статус: {report['status']}.")
            return
        await state.clear()
        await state.set_state(ReportForm.answered)
        await state.update_data(game_day=moscow_day())
        await message.answer(f"Отчёт за {moscow_day()}. Сколько репортов обработано? Введите целое число.")

    @router.message(ReportForm.answered)
    async def report_answered(message: Message, state: FSMContext) -> None:
        if not await require_active_reporter(message, state):
            return
        value = _bounded_integer(message.text, 0, 10000)
        if value is None:
            await message.answer("Введите целое число от 0 до 10000.")
            return
        await state.update_data(answered=value)
        await state.set_state(ReportForm.punishments)
        await message.answer("Сколько наказаний выдали за игровой день?")

    @router.message(ReportForm.punishments)
    async def report_punishments(message: Message, state: FSMContext) -> None:
        if not await require_active_reporter(message, state):
            return
        value = _bounded_integer(message.text, 0, 10000)
        if value is None:
            await message.answer("Введите целое число от 0 до 10000.")
            return
        await state.update_data(punishments=value)
        await state.set_state(ReportForm.minutes)
        await message.answer("Сколько минут отыграли за игровой день? (от 0 до 1440)")

    @router.message(ReportForm.minutes)
    async def report_minutes(message: Message, state: FSMContext) -> None:
        if not await require_active_reporter(message, state):
            return
        value = _bounded_integer(message.text, 0, 1440)
        if value is None:
            await message.answer("Введите целое число от 0 до 1440.")
            return
        await state.update_data(minutes=value)
        await state.set_state(ReportForm.proof)
        await message.answer(
            "Пришлите фото-доказательство отчёта или отправьте /skip, чтобы продолжить без фото."
        )

    @router.message(ReportForm.proof, F.photo)
    async def report_proof(message: Message, state: FSMContext) -> None:
        await finish_report(message, state, message.photo[-1].file_id)

    @router.message(ReportForm.proof, Command("skip"))
    async def report_skip_proof(message: Message, state: FSMContext) -> None:
        await finish_report(message, state, None)

    @router.message(ReportForm.proof, F.text & ~Command("cancel") & ~Command("skip"))
    async def report_proof_invalid(message: Message) -> None:
        await message.answer("Нужно отправить именно фото или /skip.")

    @router.message(Command("profile"))
    @router.message(F.text == "👤 Профиль")
    async def profile(message: Message) -> None:
        user = await database.get_user(message.from_user.id)
        if user is None:
            await message.answer("Сначала зарегистрируйтесь: /register 123456")
            return
        days, answered, punishments, minutes = await database.approved_totals(message.from_user.id)
        warnings, reprimands = await database.discipline_counts(message.from_user.id)
        hours, remaining_minutes = divmod(minutes, 60)
        await message.answer(
            f"{user['full_name']} — {ROLE_LABEL[user['role']]}\n"
            f"Игровой ник: {user['nickname'] or 'не назначен'}\n"
            f"Уровень администратора: {user['admin_level'] if user['admin_level'] is not None else 'не назначен'}\n"
            f"Одобренных отчётов: {days}\nОбработано репортов: {answered}\n"
            f"Выдано наказаний: {punishments}\nОтыгрыш: {hours} ч {remaining_minutes} мин\n"
            f"Действующие взыскания: предупреждений {warnings}, выговоров {reprimands}"
        )

    @router.message(Command("pending"))
    async def pending(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await message.answer("Команда доступна только руководству.")
            return
        reports = await database.pending_reports()
        if not reports:
            await message.answer("Отчётов на проверке нет.")
            return
        await message.answer("Отчёты на проверке:")
        for report in reports:
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Одобрить", callback_data=f"review:approve:{report['id']}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"review:reject:{report['id']}"),
            ]])
            caption = (
                f"#{report['id']} · {report['full_name']} · {report['game_day']}\n"
                f"Репорты: {report['answered_reports']} · наказания: {report['punishments_issued']} · "
                f"время: {report['played_minutes']} мин."
            )
            if report["proof_file_id"]:
                await message.answer_photo(
                    report["proof_file_id"], caption=caption, reply_markup=keyboard
                )
            else:
                await message.answer(caption, reply_markup=keyboard)

    @router.message(Command("adminmenu"))
    @router.message(F.text == "🛡 Админ-меню")
    async def admin_menu(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await message.answer("Админ-меню доступно только руководству.")
            return
        await message.answer(
            "Выберите действие, чтобы увидеть команду и пример её использования:",
            reply_markup=admin_menu_keyboard(actor["role"]),
        )

    @router.callback_query(F.data.startswith("adminhelp:"))
    async def admin_help(callback: CallbackQuery) -> None:
        actor = await database.get_user(callback.from_user.id)
        if (
            actor is None
            or not is_leader(actor["role"])
            or callback.message is None
            or callback.message.chat.type != "private"
        ):
            await callback.answer("Действие доступно только руководству в личном чате.", show_alert=True)
            return
        action = callback.data.split(":", maxsplit=1)[1]
        help_texts = {
            "pending": "Проверка отчётов\nКоманда: /pending\nПоказывает отчёты, ожидающие решения руководства.",
            "admins": "Полный список администраторов\nКоманда: /admins\nСписок виден только руководству.",
            "invite": "Создание приглашения\nФормат: /invite РОЛЬ\nПример: /invite admin\nДоступны только роли ниже вашей.",
            "discipline": "Выдача предупреждения или выговора\nФормат: /discipline TELEGRAM_ID warning|reprimand ПРИЧИНА\nПример: /discipline 123456789 warning Нарушение регламента",
            "setstats": "Корректировка одобренного отчёта\nФормат: /setstats TELEGRAM_ID YYYY-MM-DD РЕПОРТЫ НАКАЗАНИЯ\nПример: /setstats 123456789 2026-10-23 15 4",
            "setdiscipline": "Установка количества действующих взысканий\nФормат: /setdiscipline TELEGRAM_ID warning|reprimand КОЛИЧЕСТВО\nПример: /setdiscipline 123456789 warning 2",
            "setadmin": "Назначение игрового профиля\nФормат: /setadmin TELEGRAM_ID НИКНЕЙМ УРОВЕНЬ\nПример: /setadmin 123456789 Name_Surname 5",
            "kickadmin": "Полное удаление администратора\nФормат: /kickadmin TELEGRAM_ID\nПример: /kickadmin 123456789\nПосле подтверждения отчёты, взыскания и профиль будут удалены. Администратор сможет зарегистрироваться заново по новому коду.",
        }
        if action not in {"pending", "admins", "invite", "discipline"} and actor["role"] not in EDIT_ROLES:
            await callback.answer("Недостаточно прав", show_alert=True)
            return
        if action == "admins":
            await callback.answer()
            await send_admin_list(callback.message)
            return
        text = help_texts.get(action)
        if text is None:
            await callback.answer("Неизвестное действие", show_alert=True)
            return
        await callback.answer()
        await callback.message.answer(text)

    @router.callback_query(F.data == "profileedit:start")
    async def start_profile_edit(callback: CallbackQuery, state: FSMContext) -> None:
        actor = await database.get_user(callback.from_user.id)
        if (
            actor is None
            or actor["role"] not in EDIT_ROLES
            or callback.message is None
            or callback.message.chat.type != "private"
        ):
            await callback.answer("Изменять профиль могут только ГА, ЗГА и ОЗГА.", show_alert=True)
            return
        await state.clear()
        await state.set_state(ProfileStatsForm.target_id)
        await callback.answer()
        await callback.message.answer("Отправьте Telegram ID администратора из списка /admins. Для отмены — /cancel.")

    @router.message(ProfileStatsForm.target_id)
    async def profile_edit_target(message: Message, state: FSMContext) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await state.clear()
            await message.answer("Изменять профиль могут только ГА, ЗГА и ОЗГА.")
            return
        target_id = _bounded_integer(message.text, 1, 9_223_372_036_854_775_807)
        if target_id is None:
            await message.answer("Отправьте Telegram ID в виде целого положительного числа.")
            return
        target = await database.get_user(target_id)
        if target is None or target["role"] != "admin":
            await message.answer("Активный администратор не найден. Возьмите ID из списка /admins.")
            return
        days, answered, punishments, minutes = await database.approved_totals(target_id)
        warnings, reprimands = await database.discipline_counts(target_id)
        hours, remaining_minutes = divmod(minutes, 60)
        await state.update_data(target_id=target_id)
        await state.set_state(ProfileStatsForm.values)
        await message.answer(
            f"Профиль {target['nickname'] or target['full_name']} · ID {target_id}\n"
            f"1. Одобренных отчётов: {days}\n"
            f"2. Обработано репортов: {answered}\n"
            f"3. Выдано наказаний: {punishments}\n"
            f"4. Отыгрыш: {hours} ч {remaining_minutes:02d} мин\n"
            f"5. Действующие взыскания: предупреждений {warnings}, выговоров {reprimands}\n\n"
            "Отправьте все 5 новых значений строками (можно через запятую):\n"
            "1 3\n2 35\n3 10\n4 1.15\n5 0.0\n\n"
            "В пункте 4 укажите часы.минуты, в пункте 5 — предупреждения.выговоры."
        )

    @router.message(ProfileStatsForm.values)
    async def profile_edit_values(message: Message, state: FSMContext) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await state.clear()
            await message.answer("Изменять профиль могут только ГА, ЗГА и ОЗГА.")
            return
        values = _parse_profile_stats(message.text)
        if values is None:
            await message.answer(
                "Не удалось разобрать значения. Отправьте 5 строк в формате:\n"
                "1 3\n2 35\n3 10\n4 1.15\n5 0.0"
            )
            return
        data = await state.get_data()
        try:
            old_values = await database.set_profile_stats(
                message.from_user.id, data["target_id"], *values
            )
        except (PermissionError, ValueError):
            await state.clear()
            await message.answer("Не удалось сохранить профиль: проверьте права и данные администратора.")
            return
        await state.clear()
        await message.answer(
            f"Профиль администратора {data['target_id']} обновлён.\n"
            f"Одобренные отчёты: {old_values[0]} → {values[0]}\n"
            f"Репорты: {old_values[1]} → {values[1]}\n"
            f"Наказания: {old_values[2]} → {values[2]}\n"
            f"Отыгрыш: {old_values[3] // 60} ч {old_values[3] % 60:02d} мин → "
            f"{values[3] // 60} ч {values[3] % 60:02d} мин\n"
            f"Предупреждения: {old_values[4]} → {values[4]}\n"
            f"Выговоры: {old_values[5]} → {values[5]}"
        )

    @router.callback_query(F.data.startswith("review:"))
    async def review(callback: CallbackQuery) -> None:
        actor = await database.get_user(callback.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await callback.answer("Недостаточно прав", show_alert=True)
            return
        _, decision, report_id_text = callback.data.split(":", maxsplit=2)
        if decision not in {"approve", "reject"} or not report_id_text.isdigit():
            await callback.answer("Некорректное действие", show_alert=True)
            return
        status = "approved" if decision == "approve" else "rejected"
        submitter_id = await database.review_report(int(report_id_text), callback.from_user.id, status)
        if submitter_id is None:
            await callback.answer("Этот отчёт уже обработан", show_alert=True)
            return
        label = "одобрен" if status == "approved" else "отклонён; можно подать исправленный отчёт"
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer(f"Отчёт #{report_id_text} {label}.")
        try:
            await callback.bot.send_message(submitter_id, f"Ваш отчёт #{report_id_text} {label}.")
        except Exception:
            pass
        await callback.answer("Готово")

    @router.message(Command("discipline"))
    async def discipline(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await message.answer("Команда доступна только руководству.")
            return
        parts = (message.text or "").split(maxsplit=3)
        if len(parts) != 4 or not parts[1].isdigit() or parts[2] not in {"warning", "reprimand"} or not parts[3].strip():
            await message.answer("Формат: /discipline TELEGRAM_ID warning|reprimand причина")
            return
        target = await database.get_user(int(parts[1]))
        if target is None or target["role"] != "admin" or not can_manage(actor["role"], target["role"]):
            await message.answer("Не найден зарегистрированный администратор, которому вы можете выдать взыскание.")
            return
        await database.add_discipline(int(parts[1]), parts[2], parts[3].strip(), message.from_user.id)
        await message.answer(f"Выдано взыскание: {'Предупреждение' if parts[2] == 'warning' else 'Выговор'}.")
        try:
            await message.bot.send_message(
                int(parts[1]), f"Руководство выдало вам взыскание: {'Предупреждение' if parts[2] == 'warning' else 'Выговор'}. Причина: {parts[3].strip()}"
            )
        except Exception:
            pass

    @router.message(Command("setstats"))
    async def set_stats(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await message.answer("Изменять статистику могут только ГА, ЗГА и ОЗГА.")
            return
        parts = (message.text or "").split()
        if (
            len(parts) != 5
            or re.fullmatch(r"[0-9]+", parts[1]) is None
            or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", parts[2]) is None
        ):
            await message.answer(
                "Формат: /setstats TELEGRAM_ID YYYY-MM-DD РЕПОРТЫ НАКАЗАНИЯ\n"
                "Пример: /setstats 123456789 2026-10-23 15 4"
            )
            return
        try:
            parsed_day = date.fromisoformat(parts[2])
        except ValueError:
            await message.answer("Укажите существующую дату в формате YYYY-MM-DD.")
            return
        if parsed_day.isoformat() != parts[2]:
            await message.answer("Укажите дату в формате YYYY-MM-DD.")
            return
        answered = _bounded_integer(parts[3], 0, 10000)
        punishments = _bounded_integer(parts[4], 0, 10000)
        if answered is None or punishments is None:
            await message.answer("Количество репортов и наказаний должно быть от 0 до 10000.")
            return
        target_id = int(parts[1])
        target = await database.get_user(target_id)
        if target is None or target["role"] != "admin":
            await message.answer("Укажите Telegram ID зарегистрированного администратора.")
            return
        try:
            old_values = await database.set_report_stats(
                message.from_user.id, target_id, parts[2], answered, punishments
            )
        except PermissionError:
            await message.answer("Изменять статистику могут только ГА, ЗГА и ОЗГА.")
            return
        if old_values is None:
            await message.answer("За эту дату нет одобренного отчёта. Ожидающие проверки отчёты менять нельзя.")
            return
        await message.answer(
            f"Статистика администратора {target_id} за {parts[2]} обновлена.\n"
            f"Репорты: {old_values[0]} → {answered}; наказания: {old_values[1]} → {punishments}."
        )

    @router.message(Command("setdiscipline"))
    async def set_discipline(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await message.answer("Изменять количество взысканий могут только ГА, ЗГА и ОЗГА.")
            return
        parts = (message.text or "").split()
        if (
            len(parts) != 4
            or re.fullmatch(r"[0-9]+", parts[1]) is None
            or parts[2] not in {"warning", "reprimand"}
        ):
            await message.answer(
                "Формат: /setdiscipline TELEGRAM_ID warning|reprimand КОЛИЧЕСТВО\n"
                "Пример: /setdiscipline 123456789 warning 2"
            )
            return
        count = _bounded_integer(parts[3], 0, 10000)
        if count is None:
            await message.answer("Количество должно быть от 0 до 10000.")
            return
        target_id = int(parts[1])
        target = await database.get_user(target_id)
        if target is None or target["role"] != "admin":
            await message.answer("Укажите Telegram ID зарегистрированного администратора.")
            return
        try:
            old_count = await database.set_discipline_count(
                message.from_user.id, target_id, parts[2], count
            )
        except PermissionError:
            await message.answer("Изменять количество взысканий могут только ГА, ЗГА и ОЗГА.")
            return
        except ValueError:
            await message.answer("Вид взыскания должен быть warning или reprimand.")
            return
        label = "предупреждений" if parts[2] == "warning" else "выговоров"
        await message.answer(
            f"Количество {label} администратора {target_id} изменено: {old_count} → {count}."
        )

    @router.message(Command("setadmin"))
    async def set_admin_profile(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await message.answer("Игровой ник и уровень могут назначать только ГА, ЗГА и ОЗГА.")
            return
        parts = (message.text or "").split(maxsplit=2)
        if len(parts) != 3 or re.fullmatch(r"[0-9]+", parts[1]) is None:
            await message.answer(
                "Формат: /setadmin TELEGRAM_ID НИКНЕЙМ УРОВЕНЬ\n"
                "Пример: /setadmin 123456789 Name_Surname 5"
            )
            return
        profile_parts = parts[2].rsplit(maxsplit=1)
        if len(profile_parts) != 2:
            await message.answer("Укажите игровой ник и уровень администратора.")
            return
        nickname, level_text = profile_parts[0].strip(), profile_parts[1]
        admin_level = _bounded_integer(level_text, 1, 999999)
        if (
            not nickname
            or len(nickname) > 64
            or any(ord(character) < 32 for character in nickname)
            or admin_level is None
        ):
            await message.answer("Никнейм должен быть длиной до 64 символов, уровень — целым числом от 1 до 999999.")
            return
        target_id = int(parts[1])
        try:
            old_nickname, old_level = await database.set_admin_profile(
                message.from_user.id, target_id, nickname, admin_level
            )
        except PermissionError:
            await message.answer("Игровой ник и уровень могут назначать только ГА, ЗГА и ОЗГА.")
            return
        except ValueError:
            await message.answer("Укажите Telegram ID зарегистрированного администратора.")
            return
        await message.answer(
            f"Профиль администратора {target_id} обновлён.\n"
            f"Никнейм: {old_nickname or 'не назначен'} → {nickname}\n"
            f"Уровень: {old_level if old_level is not None else 'не назначен'} → {admin_level}."
        )

    @router.message(Command("admins"))
    async def admins(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or not is_leader(actor["role"]):
            await message.answer("Полный список администраторов доступен только руководству.")
            return
        await send_admin_list(message)

    @router.message(Command("kickadmin"))
    async def kick_admin(message: Message) -> None:
        actor = await database.get_user(message.from_user.id)
        if actor is None or actor["role"] not in EDIT_ROLES:
            await message.answer("Снимать администраторов могут только ГА, ЗГА и ОЗГА.")
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or re.fullmatch(r"[0-9]+", parts[1]) is None:
            await message.answer("Формат: /kickadmin TELEGRAM_ID\nПример: /kickadmin 123456789")
            return
        target_id = int(parts[1])
        target = await database.get_user(target_id)
        if target is None or target["role"] != "admin":
            await message.answer("Укажите Telegram ID активного администратора из списка /admins.")
            return
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Подтвердить снятие", callback_data=f"kickadmin:confirm:{target_id}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"kickadmin:cancel:{target_id}"),
        ]])
        await message.answer(
            f"Снять администратора {target['nickname'] or target['full_name']} (ID {target_id})?\n"
            "Аккаунт, отчёты, взыскания и связанные данные будут удалены без возможности восстановления. Для повторной регистрации потребуется новый код.",
            reply_markup=keyboard,
        )

    @router.callback_query(F.data.startswith("kickadmin:"))
    async def confirm_kick_admin(callback: CallbackQuery) -> None:
        actor = await database.get_user(callback.from_user.id)
        if (
            actor is None
            or actor["role"] not in EDIT_ROLES
            or callback.message is None
            or callback.message.chat.type != "private"
        ):
            await callback.answer("Снимать администраторов могут только ГА, ЗГА и ОЗГА.", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[1] not in {"confirm", "cancel"} or not parts[2].isdigit():
            await callback.answer("Некорректное действие.", show_alert=True)
            return
        target_id = int(parts[2])
        if parts[1] == "cancel":
            await callback.message.edit_text("Снятие администратора отменено.")
            await callback.answer("Отменено")
            return
        try:
            removed = await database.remove_admin(callback.from_user.id, target_id)
        except (PermissionError, ValueError):
            await callback.answer("Недостаточно прав или администратор уже неактивен.", show_alert=True)
            return
        if not removed:
            await callback.answer("Администратор уже снят или не найден.", show_alert=True)
            return
        await callback.message.edit_text(
            f"Администратор {target_id} полностью удалён. Для повторной регистрации выдайте ему новый код."
        )
        try:
            await callback.bot.send_message(
                target_id,
                "Руководство удалило вашу учётную запись администратора и связанные данные. Для повторной регистрации запросите новый код.",
            )
        except Exception:
            pass
        await callback.answer("Доступ отозван")

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer("Текущий ввод отменён.")

    return router


def _parse_profile_stats(text: str | None) -> tuple[int, int, int, int, int, int] | None:
    if text is None:
        return None
    values: dict[int, str] = {}
    for line in text.replace(",", "\n").splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.fullmatch(r"([1-5])\s+(\S+)", line)
        if match is None:
            return None
        item_number = int(match.group(1))
        if item_number in values:
            return None
        values[item_number] = match.group(2)
    if set(values) != {1, 2, 3, 4, 5}:
        return None

    approved_reports = _bounded_integer(values[1], 0, 1_000_000)
    answered_reports = _bounded_integer(values[2], 0, 1_000_000)
    punishments_issued = _bounded_integer(values[3], 0, 1_000_000)
    time_match = re.fullmatch(r"([0-9]+)\.([0-9]{1,2})", values[4])
    discipline_match = re.fullmatch(r"([0-9]+)\.([0-9]+)", values[5])
    if (
        approved_reports is None
        or answered_reports is None
        or punishments_issued is None
        or time_match is None
        or discipline_match is None
    ):
        return None
    hours = int(time_match.group(1))
    minutes = int(time_match.group(2))
    warnings = int(discipline_match.group(1))
    reprimands = int(discipline_match.group(2))
    total_minutes = hours * 60 + minutes
    if minutes > 59 or total_minutes > 1_000_000 or warnings > 10000 or reprimands > 10000:
        return None
    return (
        approved_reports,
        answered_reports,
        punishments_issued,
        total_minutes,
        warnings,
        reprimands,
    )


def _bounded_integer(text: str | None, minimum: int, maximum: int) -> int | None:
    if text is None or re.fullmatch(r"[0-9]+", text.strip()) is None:
        return None
    value = int(text.strip())
    return value if minimum <= value <= maximum else None