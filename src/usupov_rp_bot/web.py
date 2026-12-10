import asyncio
import hmac
import logging
import os
import secrets
from pathlib import Path
from typing import Any

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .config import parse_owner_ids
from .database import (
    ADDITIONAL_POSITIONS,
    INVITE_ROLES,
    POSITION_STORAGE_ROLE,
    ROLE_LABEL,
    ROLE_RANK,
    Database,
)
from .handlers import can_manage, is_admin_target, is_leader

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
SECTIONS = {"overview", "reports", "admins", "invites", "positions"}


def create_app(database: Database, panel_password: str, session_secret: str) -> FastAPI:
    app = FastAPI(title="USUPOV Admin", docs_url=None, redoc_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie="usupov_panel_session",
        max_age=8 * 60 * 60,
        same_site="lax",
        https_only=False,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    templates = Jinja2Templates(directory=TEMPLATE_DIR)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def csrf_token(request: Request) -> str:
        token = request.session.get("csrf_token")
        if not token:
            token = secrets.token_urlsafe(24)
            request.session["csrf_token"] = token
        return token

    def csrf_valid(request: Request, form: Any) -> bool:
        expected = request.session.get("csrf_token", "")
        supplied = str(form.get("csrf_token", ""))
        return bool(expected) and hmac.compare_digest(expected, supplied)

    async def current_actor(request: Request):
        telegram_id = request.session.get("telegram_id")
        if not isinstance(telegram_id, int):
            return None
        actor = await database.get_user(telegram_id)
        if actor is None or not is_leader(actor["position"] or actor["role"]):
            request.session.clear()
            return None
        return actor

    def flash(request: Request, message: str, kind: str = "success") -> None:
        request.session["flash"] = {"message": message, "kind": kind}

    def redirect(section: str = "overview") -> RedirectResponse:
        return RedirectResponse(f"/?section={section}", status_code=303)

    def form_int(form: Any, key: str, minimum: int = 0, maximum: int = 1_000_000) -> int | None:
        try:
            value = int(str(form.get(key, "")).strip())
        except (TypeError, ValueError):
            return None
        return value if minimum <= value <= maximum else None

    async def target_admin(target_id: int):
        target = await database.get_user(target_id)
        if target is None or not is_admin_target(target):
            return None
        return target

    def actor_can_manage(actor, target) -> bool:
        return can_manage(
            actor["position"] or actor["role"], target["position"] or target["role"]
        )

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if await current_actor(request):
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "csrf_token": csrf_token(request),
                "error": request.query_params.get("error") == "1",
            },
        )

    @app.post("/login")
    async def login(request: Request):
        form = await request.form()
        if not csrf_valid(request, form):
            return RedirectResponse("/login?error=1", status_code=303)
        raw_id = str(form.get("telegram_id", "")).strip()
        try:
            telegram_id = int(raw_id)
        except ValueError:
            telegram_id = 0
        actor = await database.get_user(telegram_id) if telegram_id > 0 else None
        password_ok = hmac.compare_digest(
            panel_password, str(form.get("password", ""))
        )
        if (
            actor is None
            or not is_leader(actor["position"] or actor["role"])
            or not password_ok
        ):
            request.session.clear()
            csrf_token(request)
            return RedirectResponse("/login?error=1", status_code=303)
        request.session.clear()
        request.session["telegram_id"] = telegram_id
        csrf_token(request)
        return RedirectResponse("/", status_code=303)

    @app.post("/logout")
    async def logout(request: Request):
        form = await request.form()
        if not csrf_valid(request, form):
            return RedirectResponse("/login", status_code=303)
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request, section: str = "overview"):
        actor = await current_actor(request)
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        if section not in SECTIONS:
            section = "overview"

        pending_reports = await database.pending_reports(limit=100)
        admin_rows = await database.list_admins()
        admins = []
        for row in admin_rows:
            admin = dict(row)
            totals = await database.approved_totals(admin["telegram_id"])
            discipline = await database.discipline_counts(admin["telegram_id"])
            admin.update(
                approved_reports=totals[0],
                answered_reports=totals[1],
                punishments_issued=totals[2],
                played_minutes=totals[3],
                warnings=discipline[0],
                reprimands=discipline[1],
                position_label=ROLE_LABEL.get(admin["position"] or "admin", "Администратор"),
            )
            admins.append(admin)

        assignments = {
            group: await database.additional_position_assignments(group)
            for group in ADDITIONAL_POSITIONS
        }
        occupied = sum(len(rows) for rows in assignments.values())
        flash_message = request.session.pop("flash", None)
        return templates.TemplateResponse(
            "panel.html",
            {
                "request": request,
                "actor": actor,
                "actor_position": actor["position"] or actor["role"],
                "actor_label": ROLE_LABEL.get(actor["position"] or actor["role"], "Руководство"),
                "csrf_token": csrf_token(request),
                "section": section,
                "sections": SECTIONS,
                "pending_reports": pending_reports,
                "admins": admins,
                "assignments": assignments,
                "position_groups": ADDITIONAL_POSITIONS,
                "invite_roles": sorted(INVITE_ROLES, key=ROLE_RANK.__getitem__),
                "role_labels": ROLE_LABEL,
                "role_ranks": ROLE_RANK,
                "can_manage": can_manage,
                "is_admin_target": is_admin_target,
                "flash": flash_message,
                "pending_count": len(pending_reports),
                "admin_count": len(admins),
                "occupied_count": occupied,
            },
        )

    @app.post("/reports/{report_id}/review")
    async def review_report(request: Request, report_id: int):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу и повторите действие.", "error")
            return redirect("reports")
        status = str(form.get("status", ""))
        if status not in {"approved", "rejected"}:
            flash(request, "Неизвестное решение по отчёту.", "error")
            return redirect("reports")
        submitter_id = await database.review_report(report_id, actor["telegram_id"], status)
        if submitter_id is None:
            flash(request, "Отчёт уже обработан или не найден.", "error")
        else:
            flash(request, "Отчёт принят." if status == "approved" else "Отчёт отклонён.")
        return redirect("reports")

    @app.post("/invites")
    async def create_invite(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        position = str(form.get("position", ""))
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif position not in INVITE_ROLES or not can_manage(
            actor["position"] or actor["role"], position
        ):
            flash(request, "Нет прав для приглашения на эту должность.", "error")
        else:
            code = f"{secrets.randbelow(1_000_000):06d}"
            await database.create_invite(
                code,
                POSITION_STORAGE_ROLE[position],
                actor["telegram_id"],
                position=position,
            )
            flash(f"Код для «{ROLE_LABEL[position]}»: {code}")
        return redirect("invites")

    @app.post("/positions/assign")
    async def assign_position(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
            return redirect("positions")
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        position_key = str(form.get("position_key", ""))
        try:
            if target_id is None:
                raise ValueError("Выберите администратора.")
            assigned = await database.assign_additional_position(
                actor["telegram_id"], target_id, position_key
            )
            flash("Должность назначена." if assigned else "Должность уже занята.", "success" if assigned else "error")
        except (PermissionError, ValueError) as error:
            flash(str(error), "error")
        return redirect("positions")

    @app.post("/positions/{position_key}/remove")
    async def remove_position(request: Request, position_key: str):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
            return redirect("positions")
        try:
            removed = await database.remove_additional_position(actor["telegram_id"], position_key)
            flash("Должность освобождена." if removed else "Должность уже свободна.")
        except (PermissionError, ValueError) as error:
            flash(str(error), "error")
        return redirect("positions")

    @app.post("/admins/profile")
    async def update_admin_profile(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        nickname = str(form.get("nickname", "")).strip()
        level = form_int(form, "admin_level", 1, 999_999)
        target = await target_admin(target_id) if target_id else None
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash(request, "Администратор не найден или недостаточно прав.", "error")
        elif not nickname or len(nickname) > 64 or level is None:
            flash(request, "Укажите игровой ник до 64 символов и корректный уровень.", "error")
        else:
            try:
                await database.set_admin_profile(actor["telegram_id"], target_id, nickname, level)
                flash("Профиль администратора обновлён.")
            except (PermissionError, ValueError) as error:
                flash(str(error), "error")
        return redirect("admins")

    @app.post("/admins/discipline")
    async def issue_discipline(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        target = await target_admin(target_id) if target_id else None
        kind = str(form.get("kind", ""))
        reason = str(form.get("reason", "")).strip()
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash(request, "Администратор не найден или недостаточно прав.", "error")
        elif kind not in {"warning", "reprimand"} or not reason:
            flash(request, "Выберите вид взыскания и укажите причину.", "error")
        else:
            await database.add_discipline(target_id, kind, reason, actor["telegram_id"])
            flash("Взыскание добавлено.")
        return redirect("admins")

    @app.post("/admins/stats")
    async def update_admin_stats(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        target = await target_admin(target_id) if target_id else None
        values = [form_int(form, field) for field in (
            "approved_reports", "answered_reports", "punishments_issued",
            "played_minutes", "warnings", "reprimands",
        )]
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash(request, "Администратор не найден или недостаточно прав.", "error")
        elif any(value is None for value in values):
            flash(request, "Все показатели должны быть целыми числами от 0 до 1 000 000.", "error")
        else:
            try:
                await database.set_profile_stats(actor["telegram_id"], target_id, *values)
                flash("Показатели профиля обновлены.")
            except (PermissionError, ValueError) as error:
                flash(str(error), "error")
        return redirect("admins")

    @app.post("/admins/report-stats")
    async def update_report_stats(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        target = await target_admin(target_id) if target_id else None
        game_day = str(form.get("game_day", ""))
        answered = form_int(form, "answered_reports")
        punishments = form_int(form, "punishments_issued")
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash(request, "Администратор не найден или недостаточно прав.", "error")
        elif answered is None or punishments is None:
            flash(request, "Репорты и наказания должны быть целыми числами от 0 до 1 000 000.", "error")
        else:
            try:
                old_values = await database.set_report_stats(
                    actor["telegram_id"], target_id, game_day, answered, punishments
                )
                flash("Одобренный отчёт обновлён." if old_values else "Одобренный отчёт за эту дату не найден.", "success" if old_values else "error")
            except (PermissionError, ValueError) as error:
                flash(str(error), "error")
        return redirect("admins")

    @app.post("/admins/discipline-count")
    async def update_discipline_count(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        target = await target_admin(target_id) if target_id else None
        kind = str(form.get("kind", ""))
        count = form_int(form, "count")
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash(request, "Администратор не найден или недостаточно прав.", "error")
        elif kind not in {"warning", "reprimand"} or count is None:
            flash(request, "Укажите вид взыскания и целое количество от 0 до 1 000 000.", "error")
        else:
            try:
                await database.set_discipline_count(actor["telegram_id"], target_id, kind, count)
                flash("Количество взысканий обновлено.")
            except (PermissionError, ValueError) as error:
                flash(str(error), "error")
        return redirect("admins")

    @app.post("/admins/remove")
    async def remove_admin(request: Request):
        actor = await current_actor(request)
        form = await request.form()
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        target_id = form_int(form, "target_id", 1, 9_223_372_036_854_775_807)
        target = await target_admin(target_id) if target_id else None
        if not csrf_valid(request, form):
            flash(request, "Форма устарела. Обновите страницу.", "error")
        elif str(form.get("confirm", "")) != "yes":
            flash("Подтвердите снятие администратора.", "error")
        elif target is None or not actor_can_manage(actor, target):
            flash("Администратор не найден или недостаточно прав.", "error")
        else:
            try:
                removed = await database.remove_admin(actor["telegram_id"], target_id)
                flash("Аккаунт администратора удалён." if removed else "Аккаунт уже удалён.", "success" if removed else "error")
            except (PermissionError, ValueError) as error:
                flash(str(error), "error")
        return redirect("admins")

    return app


def load_web_config() -> tuple[Database, tuple[int, ...], str, str]:
    load_dotenv(PROJECT_ROOT / ".env")
    owners_raw = os.getenv("OWNER_TELEGRAM_IDS", os.getenv("OWNER_TELEGRAM_ID", "")).strip()
    if not owners_raw:
        raise ValueError("Укажите OWNER_TELEGRAM_IDS в .env")
    owner_ids = parse_owner_ids(owners_raw)
    pepper = os.getenv("INVITE_PEPPER", "").strip()
    if len(pepper) < 32:
        raise ValueError("INVITE_PEPPER в .env должен содержать не менее 32 символов")
    database_path = os.getenv("DATABASE_PATH", "data/usupov.sqlite3")
    if not Path(database_path).is_absolute():
        database_path = str(PROJECT_ROOT / database_path)
    password = os.getenv("WEB_PANEL_PASSWORD", "").strip()
    if not password:
        password = secrets.token_urlsafe(18)
        print(f"Локальный пароль панели на этот запуск: {password}")
    session_secret = os.getenv("WEB_SESSION_SECRET", "").strip() or secrets.token_urlsafe(48)
    return Database(database_path, pepper), owner_ids, password, session_secret


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    database, owner_ids, password, session_secret = load_web_config()
    asyncio.run(database.initialize(owner_ids))
    app = create_app(database, password, session_secret)
    port = int(os.getenv("WEB_PORT", "8000"))
    print(f"Локальная админ-панель: http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()