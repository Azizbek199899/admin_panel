import hashlib
import hmac
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator, Iterable

import aiosqlite

ROLE_LABEL = {
    "junior_moderator": "Младший модератор",
    "moderator": "Модератор",
    "senior_moderator": "Старший модератор",
    "admin": "Администратор",
    "senior_admin": "Старший администратор",
    "admin_curator": "Куратор администрации",
    "curator": "Куратор администрации",
    "zga": "ЗГА",
    "ozga": "ОЗГА",
    "ga": "ГА",
    "chief": "ГА",
    "tech_specialist": "Технический специалист",
    "tech_curator": "Куратор тех. специалистов",
    "chief_tech_curator": "Главный куратор тех. специалистов",
    "deputy_chief_tech_specialist": "Заместитель главного технического специалиста",
    "chief_tech_specialist": "Главный технический специалист",
    "zsa": "ЗСА",
    "special_admin": "Специальный администратор",
    "project_team": "Команда проекта",
}
ROLE_RANK = {
    "junior_moderator": 1,
    "moderator": 2,
    "senior_moderator": 3,
    "admin": 4,
    "senior_admin": 5,
    "admin_curator": 6,
    "curator": 6,
    "zga": 7,
    "ozga": 8,
    "ga": 9,
    "chief": 9,
    "tech_specialist": 10,
    "tech_curator": 11,
    "chief_tech_curator": 12,
    "deputy_chief_tech_specialist": 13,
    "chief_tech_specialist": 14,
    "zsa": 15,
    "special_admin": 16,
    "project_team": 17,
}
POSITION_STORAGE_ROLE = {
    "junior_moderator": "admin",
    "moderator": "admin",
    "senior_moderator": "admin",
    "admin": "admin",
    "senior_admin": "admin",
    "admin_curator": "admin",
    "curator": "curator",
    "zga": "zga",
    "ozga": "ozga",
    "ga": "chief",
    "chief": "chief",
    "tech_specialist": "chief",
    "tech_curator": "chief",
    "chief_tech_curator": "chief",
    "deputy_chief_tech_specialist": "chief",
    "chief_tech_specialist": "chief",
    "zsa": "chief",
    "special_admin": "chief",
    "project_team": "chief",
}
ADDITIONAL_POSITIONS = {
    "goss": {
        "goss_monitor": "Следящий за ГОСС",
        "pravо_monitor": "Следящий за ПРА-ВО",
        "fsb_monitor": "Следящий за ФСБ",
        "sv_monitor": "Следящий за СВ",
        "hospital_monitor": "Следящий за БОЛЬНИЦА",
        "gibdd_monitor": "Следящий за ГИБДД",
        "umvd_monitor": "Следящий за УМВД",
        "fsin_monitor": "Следящий за ФСИН",
        "goss_curator": "Куратор ГОСС",
    },
    "opg": {
        "opg_monitor": "Следящий ОПГ",
        "a_opg_monitor": "Следящий за А-ОПГ",
        "b_opg_monitor": "Следящий за Б-ОПГ",
        "l_opg_monitor": "Следящий за Л-ОПГ",
        "opg_curator": "Куратор ОПГ",
    },
}
INVITE_ROLES = set(ROLE_RANK) - {"curator", "chief"}
EDIT_ROLES = {role for role, rank in ROLE_RANK.items() if rank >= 7}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def code_hash(code: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), code.encode(), hashlib.sha256).hexdigest()


class Database:
    def __init__(self, path: str, pepper: str) -> None:
        self.path = path
        self.pepper = pepper

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self.path) as db:
            await db.execute("PRAGMA foreign_keys = ON")
            yield db

    async def initialize(self, owner_ids: int | Iterable[int]) -> None:
        if isinstance(owner_ids, int):
            normalized_owner_ids = (owner_ids,)
        else:
            normalized_owner_ids = tuple(dict.fromkeys(owner_ids))
        if not normalized_owner_ids or any(owner_id <= 0 for owner_id in normalized_owner_ids):
            raise ValueError("Необходимо указать один или несколько положительных Telegram ID владельцев")
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        async with self.connect() as db:
            await db.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS users (
                    telegram_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('admin','curator','zga','ozga','chief')),
                    position TEXT,
                    nickname TEXT,
                    admin_level INTEGER,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS invites (
                    code_hash TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    position TEXT,
                    created_by INTEGER NOT NULL REFERENCES users(telegram_id),
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT,
                    used_by INTEGER REFERENCES users(telegram_id)
                );
                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    game_day TEXT NOT NULL,
                    answered_reports INTEGER NOT NULL,
                    punishments_issued INTEGER NOT NULL,
                    played_minutes INTEGER NOT NULL,
                    proof_file_id TEXT,
                    status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected')),
                    reviewer_id INTEGER REFERENCES users(telegram_id),
                    review_note TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (user_id, game_day)
                );
                CREATE TABLE IF NOT EXISTS discipline (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    kind TEXT NOT NULL CHECK (kind IN ('warning','reprimand')),
                    reason TEXT NOT NULL,
                    issued_by INTEGER NOT NULL REFERENCES users(telegram_id),
                    issued_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS admin_adjustments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    target_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    category TEXT NOT NULL,
                    game_day TEXT,
                    old_value INTEGER NOT NULL,
                    new_value INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admin_profile_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    target_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    old_nickname TEXT,
                    new_nickname TEXT NOT NULL,
                    old_admin_level INTEGER,
                    new_admin_level INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admin_removals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    target_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    reason TEXT NOT NULL,
                    removed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS profile_stat_adjustments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    target_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    category TEXT NOT NULL CHECK (category IN (
                        'approved_reports','answered_reports','punishments_issued','played_minutes'
                    )),
                    old_value INTEGER NOT NULL,
                    new_value INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS additional_position_assignments (
                    position_key TEXT PRIMARY KEY,
                    group_key TEXT NOT NULL CHECK (group_key IN ('goss','opg')),
                    title TEXT NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                    assigned_by INTEGER NOT NULL REFERENCES users(telegram_id),
                    assigned_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS web_credentials (
                    telegram_id INTEGER PRIMARY KEY REFERENCES users(telegram_id) ON DELETE CASCADE,
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_memberships (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT,
                    bot_active INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_administrators (
                    chat_id INTEGER NOT NULL,
                    telegram_id INTEGER NOT NULL,
                    custom_title TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (chat_id, telegram_id)
                );
                CREATE TABLE IF NOT EXISTS moderation_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    actor_id INTEGER NOT NULL,
                    target_id INTEGER,
                    action TEXT NOT NULL,
                    reason TEXT,
                    level_before INTEGER,
                    level_after INTEGER,
                    created_at TEXT NOT NULL
                );
                """
            )
            async with db.execute("PRAGMA table_info(reports)") as cursor:
                report_columns = {row[1] for row in await cursor.fetchall()}
            if "proof_file_id" not in report_columns:
                await db.execute("ALTER TABLE reports ADD COLUMN proof_file_id TEXT")
            async with db.execute("PRAGMA table_info(users)") as cursor:
                user_columns = {row[1] for row in await cursor.fetchall()}
            if "nickname" not in user_columns:
                await db.execute("ALTER TABLE users ADD COLUMN nickname TEXT")
            if "admin_level" not in user_columns:
                await db.execute("ALTER TABLE users ADD COLUMN admin_level INTEGER")
            if "position" not in user_columns:
                await db.execute("ALTER TABLE users ADD COLUMN position TEXT")
            await db.execute(
                """UPDATE users SET position=CASE role
                   WHEN 'admin' THEN 'admin' WHEN 'curator' THEN 'admin_curator'
                   WHEN 'zga' THEN 'zga' WHEN 'ozga' THEN 'ozga' ELSE 'ga' END
                   WHERE position IS NULL"""
            )
            async with db.execute("PRAGMA table_info(invites)") as cursor:
                invite_columns = {row[1] for row in await cursor.fetchall()}
            if "position" not in invite_columns:
                await db.execute("ALTER TABLE invites ADD COLUMN position TEXT")
            await db.execute(
                """UPDATE invites SET position=CASE role
                   WHEN 'admin' THEN 'admin' WHEN 'curator' THEN 'admin_curator'
                   WHEN 'zga' THEN 'zga' WHEN 'ozga' THEN 'ozga' ELSE 'ga' END
                   WHERE position IS NULL"""
            )
            await db.executemany(
                """INSERT INTO users (telegram_id, full_name, role, position, created_at)
                         VALUES (?, ?, 'chief', 'project_team', ?)
                         ON CONFLICT(telegram_id) DO UPDATE SET
                         role='chief', position='project_team', is_active=1""",
                [
                    (owner_id, "Главный администратор", _now_utc())
                    for owner_id in normalized_owner_ids
                ],
            )
            await db.commit()

    async def get_user(self, telegram_id: int) -> aiosqlite.Row | None:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM users WHERE telegram_id=? AND is_active=1", (telegram_id,)
            ) as cursor:
                return await cursor.fetchone()

    async def set_chat_membership(self, chat_id: int, title: str | None, bot_active: bool) -> None:
        async with self.connect() as db:
            await db.execute(
                """INSERT INTO chat_memberships (chat_id, title, bot_active, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(chat_id) DO UPDATE SET
                   title=excluded.title, bot_active=excluded.bot_active, updated_at=excluded.updated_at""",
                (chat_id, title, 1 if bot_active else 0, _now_utc()),
            )
            await db.commit()

    async def find_user_by_username(self, username: str) -> aiosqlite.Row | None:
        normalized = username.lower().lstrip("@")
        if not normalized:
            return None
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM users WHERE lower(username)=? AND is_active=1", (normalized,)
            ) as cursor:
                return await cursor.fetchone()

    async def set_chat_administrator(
        self, chat_id: int, telegram_id: int, custom_title: str | None, is_active: bool
    ) -> None:
        async with self.connect() as db:
            await db.execute(
                """INSERT INTO chat_administrators
                   (chat_id, telegram_id, custom_title, is_active, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(chat_id, telegram_id) DO UPDATE SET
                   custom_title=excluded.custom_title,
                   is_active=excluded.is_active,
                   updated_at=excluded.updated_at""",
                (chat_id, telegram_id, custom_title, 1 if is_active else 0, _now_utc()),
            )
            await db.commit()

    async def is_chat_enabled(self, chat_id: int) -> bool:
        async with self.connect() as db:
            async with db.execute(
                "SELECT 1 FROM chat_memberships WHERE chat_id=? AND bot_active=1",
                (chat_id,),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def is_chat_administrator(self, chat_id: int, telegram_id: int) -> bool:
        async with self.connect() as db:
            async with db.execute(
                """SELECT 1 FROM chat_administrators
                   WHERE chat_id=? AND telegram_id=? AND is_active=1""",
                (chat_id, telegram_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def record_moderation_action(
        self,
        chat_id: int,
        actor_id: int,
        action: str,
        target_id: int | None = None,
        reason: str | None = None,
        level_before: int | None = None,
        level_after: int | None = None,
    ) -> None:
        async with self.connect() as db:
            await db.execute(
                """INSERT INTO moderation_actions
                   (chat_id, actor_id, target_id, action, reason, level_before, level_after, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (chat_id, actor_id, target_id, action, reason, level_before, level_after, _now_utc()),
            )
            await db.commit()

    async def create_web_credential(
        self, telegram_id: int, password_salt: str, password_hash: str
    ) -> bool:
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT position, role FROM users WHERE telegram_id=? AND is_active=1",
                (telegram_id,),
            ) as cursor:
                user = await cursor.fetchone()
            if user is None or ROLE_RANK.get(user[0] or user[1], 0) < 7:
                await db.rollback()
                raise PermissionError("Веб-доступ доступен только руководству")
            cursor = await db.execute(
                """INSERT OR IGNORE INTO web_credentials
                   (telegram_id, password_salt, password_hash, created_at)
                   VALUES (?, ?, ?, ?)""",
                (telegram_id, password_salt, password_hash, _now_utc()),
            )
            await db.commit()
            return cursor.rowcount == 1

    async def get_web_credential(self, telegram_id: int) -> aiosqlite.Row | None:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT c.password_salt, c.password_hash, u.position, u.role
                   FROM web_credentials c JOIN users u ON u.telegram_id=c.telegram_id
                   WHERE c.telegram_id=? AND u.is_active=1""",
                (telegram_id,),
            ) as cursor:
                return await cursor.fetchone()

    async def create_invite(
        self, code: str, role: str, creator_id: int, position: str | None = None
    ) -> None:
        position = position or role
        storage_role = POSITION_STORAGE_ROLE.get(position)
        if storage_role is None:
            raise ValueError("Неизвестная должность")
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        async with self.connect() as db:
            await db.execute(
                "INSERT INTO invites (code_hash, role, position, created_by, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (code_hash(code, self.pepper), storage_role, position, creator_id, _now_utc(), expires_at),
            )
            await db.commit()

    async def register(self, code: str, telegram_id: int, username: str | None, full_name: str) -> str:
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT role, is_active FROM users WHERE telegram_id=?", (telegram_id,)
            ) as cursor:
                existing_user = await cursor.fetchone()
            if existing_user:
                if existing_user[0] in {"admin", "curator"} and existing_user[1] == 0:
                    await self._purge_admin_data(db, telegram_id)
                    await db.execute(
                        "DELETE FROM users WHERE telegram_id=? AND role IN ('admin','curator') AND is_active=0",
                        (telegram_id,),
                    )
                else:
                    await db.rollback()
                    return "already_registered"
            async with db.execute(
                "SELECT role, position, expires_at, used_at FROM invites WHERE code_hash=?",
                (code_hash(code, self.pepper),),
            ) as cursor:
                invite = await cursor.fetchone()
            now = datetime.now(timezone.utc)
            if invite is None or invite[3] is not None or datetime.fromisoformat(invite[2]) <= now:
                await db.rollback()
                return "invalid_code"
            await db.execute(
                "INSERT INTO users (telegram_id, username, full_name, role, position, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (telegram_id, username, full_name, invite[0], invite[1] or invite[0], _now_utc()),
            )
            await db.execute(
                "UPDATE invites SET used_at=?, used_by=? WHERE code_hash=? AND used_at IS NULL",
                (_now_utc(), telegram_id, code_hash(code, self.pepper)),
            )
            await db.commit()
            return invite[1] or invite[0]

    async def save_report(
        self,
        user_id: int,
        game_day: str,
        answered: int,
        punishments: int,
        minutes: int,
        proof_file_id: str | None = None,
    ) -> bool:
        now = _now_utc()
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT 1 FROM users WHERE telegram_id=? AND role IN ('admin','curator') AND is_active=1",
                (user_id,),
            ) as cursor:
                if await cursor.fetchone() is None:
                    await db.rollback()
                    return False
            cursor = await db.execute(
                     """INSERT INTO reports (user_id, game_day, answered_reports, punishments_issued,
                         played_minutes, proof_file_id, status, created_at, updated_at)
                         VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                   ON CONFLICT(user_id, game_day) DO UPDATE SET
                   answered_reports=excluded.answered_reports,
                   punishments_issued=excluded.punishments_issued,
                         played_minutes=excluded.played_minutes, proof_file_id=excluded.proof_file_id,
                         status='pending', reviewer_id=NULL,
                   review_note=NULL, updated_at=excluded.updated_at
                   WHERE reports.status IN ('rejected','pending')""",
                     (user_id, game_day, answered, punishments, minutes, proof_file_id, now, now),
            )
            await db.commit()
            return cursor.rowcount == 1

    async def report_for_day(self, user_id: int, game_day: str) -> aiosqlite.Row | None:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM reports WHERE user_id=? AND game_day=?", (user_id, game_day)
            ) as cursor:
                return await cursor.fetchone()

    async def pending_reports(self, limit: int = 20) -> list[aiosqlite.Row]:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT r.*, u.full_name FROM reports r JOIN users u ON u.telegram_id=r.user_id
                   WHERE r.status='pending' ORDER BY r.created_at LIMIT ?""",
                (limit,),
            ) as cursor:
                return await cursor.fetchall()

    async def review_report(self, report_id: int, reviewer_id: int, status: str) -> int | None:
        async with self.connect() as db:
            cursor = await db.execute(
                "UPDATE reports SET status=?, reviewer_id=?, updated_at=? WHERE id=? AND status='pending'",
                (status, reviewer_id, _now_utc(), report_id),
            )
            await db.commit()
            if cursor.rowcount != 1:
                return None
            async with db.execute("SELECT user_id FROM reports WHERE id=?", (report_id,)) as user_cursor:
                row = await user_cursor.fetchone()
                return row[0] if row else None

    async def approved_totals(self, user_id: int) -> tuple[int, int, int, int]:
        async with self.connect() as db:
            async with db.execute(
                """SELECT COUNT(*), COALESCE(SUM(answered_reports),0),
                   COALESCE(SUM(punishments_issued),0), COALESCE(SUM(played_minutes),0)
                   FROM reports WHERE user_id=? AND status='approved'""",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
            async with db.execute(
                """SELECT category, COALESCE(SUM(new_value - old_value), 0)
                   FROM profile_stat_adjustments WHERE target_id=? GROUP BY category""",
                (user_id,),
            ) as cursor:
                adjustments = {category: delta for category, delta in await cursor.fetchall()}
            return (
                row[0] + adjustments.get("approved_reports", 0),
                row[1] + adjustments.get("answered_reports", 0),
                row[2] + adjustments.get("punishments_issued", 0),
                row[3] + adjustments.get("played_minutes", 0),
            )

    async def discipline_counts(self, user_id: int) -> tuple[int, int]:
        async with self.connect() as db:
            async with db.execute(
                """SELECT COALESCE(SUM(kind='warning'),0), COALESCE(SUM(kind='reprimand'),0)
                   FROM discipline WHERE user_id=? AND active=1""",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return (row[0], row[1])

    async def add_discipline(self, user_id: int, kind: str, reason: str, issuer_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT INTO discipline (user_id, kind, reason, issued_by, issued_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, kind, reason, issuer_id, _now_utc()),
            )
            await db.commit()

    async def _assert_adjustment_access(
        self, db: aiosqlite.Connection, actor_id: int, target_id: int
    ) -> None:
        async with db.execute(
                "SELECT role, position FROM users WHERE telegram_id=? AND is_active=1", (actor_id,)
        ) as cursor:
            actor = await cursor.fetchone()
        if actor is None or ROLE_RANK.get(actor[1] or actor[0], 0) < 7:
            raise PermissionError("Недостаточно прав для изменения статистики")
        async with db.execute(
            "SELECT role FROM users WHERE telegram_id=? AND is_active=1", (target_id,)
        ) as cursor:
            target = await cursor.fetchone()
        if target is None or target[0] not in {"admin", "curator"}:
            raise ValueError("Цель изменения должна быть зарегистрированным администратором")

    async def set_admin_profile(
        self, actor_id: int, target_id: int, nickname: str, admin_level: int
    ) -> tuple[str | None, int | None]:
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._assert_adjustment_access(db, actor_id, target_id)
            async with db.execute(
                "SELECT nickname, admin_level FROM users WHERE telegram_id=?",
                (target_id,),
            ) as cursor:
                previous = await cursor.fetchone()
            old_nickname, old_level = previous[0], previous[1]
            now = _now_utc()
            if old_nickname != nickname or old_level != admin_level:
                await db.execute(
                    """INSERT INTO admin_profile_changes
                       (actor_id, target_id, old_nickname, new_nickname,
                        old_admin_level, new_admin_level, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (actor_id, target_id, old_nickname, nickname, old_level, admin_level, now),
                )
                await db.execute(
                    "UPDATE users SET nickname=?, admin_level=? WHERE telegram_id=?",
                    (nickname, admin_level, target_id),
                )
            await db.commit()
            return old_nickname, old_level

    async def additional_position_assignments(self, group_key: str) -> list[aiosqlite.Row]:
        if group_key not in ADDITIONAL_POSITIONS:
            raise ValueError("Неизвестная группа дополнительных должностей")
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT a.position_key, a.group_key, a.title, a.user_id,
                          u.full_name, u.nickname, u.username
                   FROM additional_position_assignments a
                   JOIN users u ON u.telegram_id=a.user_id
                   WHERE a.group_key=? ORDER BY a.title COLLATE NOCASE""",
                (group_key,),
            ) as cursor:
                return await cursor.fetchall()

    async def assign_additional_position(
        self, actor_id: int, target_id: int, position_key: str
    ) -> bool:
        selected = next(
            (
                (group_key, title)
                for group_key, positions in ADDITIONAL_POSITIONS.items()
                for key, title in positions.items()
                if key == position_key
            ),
            None,
        )
        if selected is None:
            raise ValueError("Неизвестная дополнительная должность")
        group_key, title = selected
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT position FROM users WHERE telegram_id=? AND is_active=1", (actor_id,)
            ) as cursor:
                actor = await cursor.fetchone()
            actor_rank = ROLE_RANK.get(actor[0], 0) if actor else 0
            if actor_rank < 7 or (title in {"Куратор ГОСС", "Куратор ОПГ"} and actor_rank > 9):
                await db.rollback()
                raise PermissionError("Недостаточно прав для назначения этой должности")
            async with db.execute(
                "SELECT role FROM users WHERE telegram_id=? AND is_active=1", (target_id,)
            ) as cursor:
                target = await cursor.fetchone()
            if target is None or target[0] != "admin":
                await db.rollback()
                raise ValueError("Назначить должность можно только активному администратору")
            async with db.execute(
                "SELECT user_id FROM additional_position_assignments WHERE position_key=?",
                (position_key,),
            ) as cursor:
                existing = await cursor.fetchone()
            if existing is not None:
                await db.rollback()
                return existing[0] == target_id
            await db.execute(
                """INSERT INTO additional_position_assignments
                   (position_key, group_key, title, user_id, assigned_by, assigned_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (position_key, group_key, title, target_id, actor_id, _now_utc()),
            )
            await db.commit()
            return True

    async def remove_additional_position(self, actor_id: int, position_key: str) -> bool:
        title = next(
            (
                title
                for positions in ADDITIONAL_POSITIONS.values()
                for key, title in positions.items()
                if key == position_key
            ),
            None,
        )
        if title is None:
            raise ValueError("Неизвестная дополнительная должность")
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT position FROM users WHERE telegram_id=? AND is_active=1", (actor_id,)
            ) as cursor:
                actor = await cursor.fetchone()
            actor_rank = ROLE_RANK.get(actor[0], 0) if actor else 0
            if actor_rank < 7 or (title in {"Куратор ГОСС", "Куратор ОПГ"} and actor_rank > 9):
                await db.rollback()
                raise PermissionError("Недостаточно прав для снятия этой должности")
            cursor = await db.execute(
                "DELETE FROM additional_position_assignments WHERE position_key=?", (position_key,)
            )
            await db.commit()
            return cursor.rowcount == 1

    async def list_admins(self) -> list[aiosqlite.Row]:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT telegram_id, username, full_name, nickname, admin_level, position
                   FROM users WHERE is_active=1
                   AND (role IN ('admin','curator','zga','ozga','chief') OR position IS NOT NULL)
                   ORDER BY CASE WHEN position IS NULL THEN 99 ELSE 0 END,
                            nickname IS NULL, nickname COLLATE NOCASE, full_name COLLATE NOCASE"""
            ) as cursor:
                return await cursor.fetchall()

    async def list_active_chats(self) -> list[aiosqlite.Row]:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT chat_id, title, updated_at
                   FROM chat_memberships
                   WHERE bot_active=1
                   ORDER BY title COLLATE NOCASE, chat_id"""
            ) as cursor:
                return await cursor.fetchall()

    async def _purge_admin_data(self, db: aiosqlite.Connection, target_id: int) -> None:
        await db.execute("DELETE FROM additional_position_assignments WHERE user_id=?", (target_id,))
        await db.execute(
            "UPDATE reports SET reviewer_id=NULL WHERE reviewer_id=? AND user_id<>?",
            (target_id, target_id),
        )
        await db.execute("DELETE FROM reports WHERE user_id=?", (target_id,))
        await db.execute(
            "DELETE FROM discipline WHERE user_id=? OR issued_by=?",
            (target_id, target_id),
        )
        await db.execute(
            "DELETE FROM invites WHERE created_by=? OR used_by=?",
            (target_id, target_id),
        )
        for table in (
            "admin_adjustments",
            "admin_profile_changes",
            "profile_stat_adjustments",
            "admin_removals",
        ):
            await db.execute(
                f"DELETE FROM {table} WHERE actor_id=? OR target_id=?",
                (target_id, target_id),
            )

    async def remove_admin(self, actor_id: int, target_id: int) -> bool:
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._assert_adjustment_access(db, actor_id, target_id)
            await self._purge_admin_data(db, target_id)
            cursor = await db.execute(
                "DELETE FROM users WHERE telegram_id=? AND role IN ('admin','curator') AND is_active=1",
                (target_id,),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                return False
            await db.commit()
            return True

    async def set_report_stats(
        self,
        actor_id: int,
        target_id: int,
        game_day: str,
        answered: int,
        punishments: int,
    ) -> tuple[int, int] | None:
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._assert_adjustment_access(db, actor_id, target_id)
            async with db.execute(
                """SELECT id, status, answered_reports, punishments_issued FROM reports
                   WHERE user_id=? AND game_day=?""",
                (target_id, game_day),
            ) as cursor:
                report = await cursor.fetchone()
            if report is None or report[1] != "approved":
                await db.rollback()
                return None

            old_values = (report[2], report[3])
            new_values = (answered, punishments)
            categories = ("answered_reports", "punishments_issued")
            now = _now_utc()
            for category, old_value, new_value in zip(categories, old_values, new_values):
                if old_value != new_value:
                    await db.execute(
                        """INSERT INTO admin_adjustments
                           (actor_id, target_id, category, game_day, old_value, new_value, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (actor_id, target_id, category, game_day, old_value, new_value, now),
                    )
            await db.execute(
                """UPDATE reports SET answered_reports=?, punishments_issued=?, updated_at=?
                   WHERE id=?""",
                (answered, punishments, now, report[0]),
            )
            await db.commit()
            return old_values

    async def set_discipline_count(
        self, actor_id: int, target_id: int, kind: str, new_count: int
    ) -> int:
        if kind not in {"warning", "reprimand"}:
            raise ValueError("Неизвестный вид взыскания")
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._assert_adjustment_access(db, actor_id, target_id)
            current_count = await self._set_discipline_count_in_transaction(
                db, actor_id, target_id, kind, new_count
            )
            await db.commit()
            return current_count

    async def _set_discipline_count_in_transaction(
        self,
        db: aiosqlite.Connection,
        actor_id: int,
        target_id: int,
        kind: str,
        new_count: int,
    ) -> int:
        async with db.execute(
            "SELECT COUNT(*) FROM discipline WHERE user_id=? AND kind=? AND active=1",
            (target_id, kind),
        ) as cursor:
            current_count = (await cursor.fetchone())[0]
        if current_count == new_count:
            return current_count

        now = _now_utc()
        await db.execute(
            """INSERT INTO admin_adjustments
               (actor_id, target_id, category, old_value, new_value, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (actor_id, target_id, f"{kind}_count", current_count, new_count, now),
        )
        if new_count > current_count:
            await db.executemany(
                """INSERT INTO discipline (user_id, kind, reason, issued_by, issued_at)
                   VALUES (?, ?, ?, ?, ?)""",
                [
                    (target_id, kind, "Корректировка количества руководством", actor_id, now)
                    for _ in range(new_count - current_count)
                ],
            )
        else:
            async with db.execute(
                """SELECT id FROM discipline WHERE user_id=? AND kind=? AND active=1
                   ORDER BY issued_at DESC, id DESC LIMIT ?""",
                (target_id, kind, current_count - new_count),
            ) as cursor:
                rows = await cursor.fetchall()
            for row in rows:
                await db.execute("UPDATE discipline SET active=0 WHERE id=?", (row[0],))
        return current_count

    async def set_profile_stats(
        self,
        actor_id: int,
        target_id: int,
        approved_reports: int,
        answered_reports: int,
        punishments_issued: int,
        played_minutes: int,
        warnings: int,
        reprimands: int,
    ) -> tuple[int, int, int, int, int, int]:
        values = (
            approved_reports,
            answered_reports,
            punishments_issued,
            played_minutes,
            warnings,
            reprimands,
        )
        if any(not isinstance(value, int) or value < 0 for value in values):
            raise ValueError("Значения профиля должны быть неотрицательными целыми числами")

        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._assert_adjustment_access(db, actor_id, target_id)
            async with db.execute(
                """SELECT COUNT(*), COALESCE(SUM(answered_reports),0),
                   COALESCE(SUM(punishments_issued),0), COALESCE(SUM(played_minutes),0)
                   FROM reports WHERE user_id=? AND status='approved'""",
                (target_id,),
            ) as cursor:
                report_totals = await cursor.fetchone()
            async with db.execute(
                """SELECT category, COALESCE(SUM(new_value - old_value), 0)
                   FROM profile_stat_adjustments WHERE target_id=? GROUP BY category""",
                (target_id,),
            ) as cursor:
                deltas = {category: delta for category, delta in await cursor.fetchall()}
            async with db.execute(
                """SELECT COALESCE(SUM(kind='warning'),0), COALESCE(SUM(kind='reprimand'),0)
                   FROM discipline WHERE user_id=? AND active=1""",
                (target_id,),
            ) as cursor:
                discipline_totals = await cursor.fetchone()

            old_values = (
                report_totals[0] + deltas.get("approved_reports", 0),
                report_totals[1] + deltas.get("answered_reports", 0),
                report_totals[2] + deltas.get("punishments_issued", 0),
                report_totals[3] + deltas.get("played_minutes", 0),
                discipline_totals[0],
                discipline_totals[1],
            )
            categories = (
                "approved_reports",
                "answered_reports",
                "punishments_issued",
                "played_minutes",
            )
            now = _now_utc()
            for category, old_value, new_value in zip(categories, old_values, values):
                if old_value != new_value:
                    await db.execute(
                        """INSERT INTO profile_stat_adjustments
                           (actor_id, target_id, category, old_value, new_value, created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (actor_id, target_id, category, old_value, new_value, now),
                    )
            await self._set_discipline_count_in_transaction(
                db, actor_id, target_id, "warning", warnings
            )
            await self._set_discipline_count_in_transaction(
                db, actor_id, target_id, "reprimand", reprimands
            )
            await db.commit()
            return old_values