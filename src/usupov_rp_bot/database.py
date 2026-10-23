import hashlib
import hmac
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator

import aiosqlite

ROLE_RANK = {"admin": 0, "curator": 1, "zga": 2, "ozga": 3, "chief": 4}
ROLE_LABEL = {
    "admin": "Администратор",
    "curator": "Куратор",
    "zga": "ЗГА",
    "ozga": "ОЗГА",
    "chief": "Главный администратор",
}
INVITE_ROLES = {"admin", "curator", "zga", "ozga"}
EDIT_ROLES = {"chief", "zga", "ozga"}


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

    async def initialize(self, owner_id: int) -> None:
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
                    nickname TEXT,
                    admin_level INTEGER,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS invites (
                    code_hash TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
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
            await db.execute(
                """INSERT INTO users (telegram_id, full_name, role, created_at)
                   VALUES (?, ?, 'chief', ?)
                   ON CONFLICT(telegram_id) DO UPDATE SET role='chief', is_active=1""",
                (owner_id, "Главный администратор", _now_utc()),
            )
            await db.commit()

    async def get_user(self, telegram_id: int) -> aiosqlite.Row | None:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM users WHERE telegram_id=? AND is_active=1", (telegram_id,)
            ) as cursor:
                return await cursor.fetchone()

    async def create_invite(self, code: str, role: str, creator_id: int) -> None:
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        async with self.connect() as db:
            await db.execute(
                "INSERT INTO invites (code_hash, role, created_by, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (code_hash(code, self.pepper), role, creator_id, _now_utc(), expires_at),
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
                if existing_user[0] == "admin" and existing_user[1] == 0:
                    await self._purge_admin_data(db, telegram_id)
                    await db.execute(
                        "DELETE FROM users WHERE telegram_id=? AND role='admin' AND is_active=0",
                        (telegram_id,),
                    )
                else:
                    await db.rollback()
                    return "already_registered"
            async with db.execute(
                "SELECT role, expires_at, used_at FROM invites WHERE code_hash=?",
                (code_hash(code, self.pepper),),
            ) as cursor:
                invite = await cursor.fetchone()
            now = datetime.now(timezone.utc)
            if invite is None or invite[2] is not None or datetime.fromisoformat(invite[1]) <= now:
                await db.rollback()
                return "invalid_code"
            await db.execute(
                "INSERT INTO users (telegram_id, username, full_name, role, created_at) VALUES (?, ?, ?, ?, ?)",
                (telegram_id, username, full_name, invite[0], _now_utc()),
            )
            await db.execute(
                "UPDATE invites SET used_at=?, used_by=? WHERE code_hash=? AND used_at IS NULL",
                (_now_utc(), telegram_id, code_hash(code, self.pepper)),
            )
            await db.commit()
            return invite[0]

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
                "SELECT 1 FROM users WHERE telegram_id=? AND role='admin' AND is_active=1",
                (user_id,),
            ) as cursor:
                if await cursor.fetchone() is None:
                    await db.rollback()
                    return False
            await db.execute(
                     """INSERT INTO reports (user_id, game_day, answered_reports, punishments_issued,
                         played_minutes, proof_file_id, status, created_at, updated_at)
                         VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                   ON CONFLICT(user_id, game_day) DO UPDATE SET
                   answered_reports=excluded.answered_reports,
                   punishments_issued=excluded.punishments_issued,
                         played_minutes=excluded.played_minutes, proof_file_id=excluded.proof_file_id,
                         status='pending', reviewer_id=NULL,
                   review_note=NULL, updated_at=excluded.updated_at
                   WHERE reports.status='rejected'""",
                     (user_id, game_day, answered, punishments, minutes, proof_file_id, now, now),
            )
            await db.commit()
            return True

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
            "SELECT role FROM users WHERE telegram_id=? AND is_active=1", (actor_id,)
        ) as cursor:
            actor = await cursor.fetchone()
        if actor is None or actor[0] not in EDIT_ROLES:
            raise PermissionError("Только ГА, ЗГА и ОЗГА могут изменять статистику")
        async with db.execute(
            "SELECT role FROM users WHERE telegram_id=? AND is_active=1", (target_id,)
        ) as cursor:
            target = await cursor.fetchone()
        if target is None or target[0] != "admin":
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

    async def list_admins(self) -> list[aiosqlite.Row]:
        async with self.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT telegram_id, username, full_name, nickname, admin_level
                   FROM users WHERE role='admin' AND is_active=1
                   ORDER BY nickname IS NULL, nickname COLLATE NOCASE, full_name COLLATE NOCASE"""
            ) as cursor:
                return await cursor.fetchall()

    async def _purge_admin_data(self, db: aiosqlite.Connection, target_id: int) -> None:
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
                "DELETE FROM users WHERE telegram_id=? AND role='admin' AND is_active=1",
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