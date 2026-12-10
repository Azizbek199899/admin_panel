import tempfile
import unittest
from pathlib import Path

import aiosqlite

from usupov_rp_bot.database import Database
from usupov_rp_bot.config import parse_owner_ids
from usupov_rp_bot.handlers import (
    _parse_profile_stats,
    admin_menu_keyboard,
    invite_roles_keyboard,
)


class DatabaseWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Database(
            str(Path(self.temp_dir.name) / "test.sqlite3"), "test-pepper-value-0123456789"
        )
        await self.database.initialize(7199260612)

    async def asyncTearDown(self) -> None:
        self.temp_dir.cleanup()

    async def test_invite_can_register_only_one_user(self) -> None:
        await self.database.create_invite("012345", "admin", 7199260612)

        first = await self.database.register("012345", 1001, "admin1", "Admin One")
        second = await self.database.register("012345", 1002, "admin2", "Admin Two")

        self.assertEqual(first, "admin")
        self.assertEqual(second, "invalid_code")

    async def test_invite_can_register_new_rank_and_rank_six_can_report(self) -> None:
        await self.database.create_invite(
            "112233", "admin", 7199260612, position="admin_curator"
        )
        registered_position = await self.database.register(
            "112233", 1001, "curator", "Admin Curator"
        )

        self.assertEqual(registered_position, "admin_curator")
        user = await self.database.get_user(1001)
        self.assertEqual(user["role"], "admin")
        self.assertEqual(user["position"], "admin_curator")
        self.assertTrue(await self.database.save_report(1001, "2026-10-23", 2, 1, 60))

    async def test_pending_report_can_be_corrected(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.save_report(1001, "2026-10-23", 12, 3, 180)

        await self.database.save_report(1001, "2026-10-23", 14, 4, 240)
        report = await self.database.report_for_day(1001, "2026-10-23")

        self.assertEqual(
            (report["answered_reports"], report["punishments_issued"], report["played_minutes"]),
            (14, 4, 240),
        )
        await self.database.review_report(report["id"], 7199260612, "approved")
        self.assertFalse(await self.database.save_report(1001, "2026-10-23", 15, 5, 300))

    async def test_additional_position_is_exclusive_and_can_be_reassigned(self) -> None:
        for code, user_id, username in (
            ("123456", 1001, "admin1"),
            ("234567", 1002, "admin2"),
        ):
            await self.database.create_invite(code, "admin", 7199260612)
            await self.database.register(code, user_id, username, username)

        self.assertTrue(
            await self.database.assign_additional_position(7199260612, 1001, "umvd_monitor")
        )
        self.assertFalse(
            await self.database.assign_additional_position(7199260612, 1002, "umvd_monitor")
        )
        assignments = await self.database.additional_position_assignments("goss")
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0]["user_id"], 1001)

        self.assertTrue(await self.database.remove_additional_position(7199260612, "umvd_monitor"))
        self.assertTrue(
            await self.database.assign_additional_position(7199260612, 1002, "umvd_monitor")
        )

    async def test_technical_ranks_cannot_assign_department_curator_positions(self) -> None:
        await self.database.create_invite(
            "123456", "chief", 7199260612, position="tech_specialist"
        )
        await self.database.register("123456", 1001, "tech", "Technical Specialist")
        await self.database.create_invite("234567", "admin", 7199260612)
        await self.database.register("234567", 1002, "admin", "Admin")

        with self.assertRaises(PermissionError):
            await self.database.assign_additional_position(1001, 1002, "goss_curator")

    async def test_web_credentials_are_limited_to_leadership(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin", "Admin")
        await self.database.create_invite(
            "234567", "zga", 7199260612, position="zga"
        )
        await self.database.register("234567", 1002, "zga", "ZGA")

        with self.assertRaises(PermissionError):
            await self.database.create_web_credential(1001, "salt", "hash")

        self.assertTrue(await self.database.create_web_credential(1002, "salt", "hash"))
        self.assertFalse(await self.database.create_web_credential(1002, "other", "other"))
        credential = await self.database.get_web_credential(1002)
        self.assertEqual(credential["password_salt"], "salt")

    async def test_report_counts_only_after_approval_and_can_be_resubmitted(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.save_report(1001, "2026-10-23", 12, 3, 180)

        self.assertEqual(await self.database.approved_totals(1001), (0, 0, 0, 0))
        report = (await self.database.pending_reports())[0]
        await self.database.review_report(report["id"], 7199260612, "rejected")
        await self.database.save_report(1001, "2026-10-23", 15, 2, 240)
        report = (await self.database.pending_reports())[0]
        await self.database.review_report(report["id"], 7199260612, "approved")

        self.assertEqual(await self.database.approved_totals(1001), (1, 15, 2, 240))

    async def test_report_can_store_photo_file_id(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")

        saved = await self.database.save_report(1001, "2026-10-23", 12, 3, 180, "telegram-file-id")

        self.assertTrue(saved)
        report = await self.database.report_for_day(1001, "2026-10-23")
        self.assertEqual(report["proof_file_id"], "telegram-file-id")

    async def test_profile_totals_can_be_adjusted_and_future_reports_still_accumulate(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.save_report(1001, "2026-10-22", 10, 2, 60)
        first_report = (await self.database.pending_reports())[0]
        await self.database.review_report(first_report["id"], 7199260612, "approved")

        await self.database.set_profile_stats(7199260612, 1001, 3, 35, 10, 75, 0, 0)
        self.assertEqual(await self.database.approved_totals(1001), (3, 35, 10, 75))
        self.assertEqual(await self.database.discipline_counts(1001), (0, 0))

        await self.database.save_report(1001, "2026-10-23", 5, 1, 60)
        next_report = (await self.database.pending_reports())[0]
        await self.database.review_report(next_report["id"], 7199260612, "approved")

        self.assertEqual(await self.database.approved_totals(1001), (4, 40, 11, 135))

    async def test_only_specified_leadership_roles_can_edit_approved_report_stats(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.create_invite("234567", "curator", 7199260612)
        await self.database.register("234567", 1002, "curator", "Curator")
        await self.database.save_report(1001, "2026-10-23", 10, 2, 120)
        report = (await self.database.pending_reports())[0]
        await self.database.review_report(report["id"], 7199260612, "approved")

        with self.assertRaises(PermissionError):
            await self.database.set_report_stats(1002, 1001, "2026-10-23", 15, 4)

        old_values = await self.database.set_report_stats(7199260612, 1001, "2026-10-23", 15, 4)
        self.assertEqual(old_values, (10, 2))
        self.assertEqual(await self.database.approved_totals(1001), (1, 15, 4, 120))

    async def test_leadership_can_set_discipline_count_and_adjustment_is_audited(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")

        old_count = await self.database.set_discipline_count(7199260612, 1001, "warning", 2)
        self.assertEqual(old_count, 0)
        self.assertEqual(await self.database.discipline_counts(1001), (2, 0))
        await self.database.set_discipline_count(7199260612, 1001, "warning", 1)
        self.assertEqual(await self.database.discipline_counts(1001), (1, 0))

        async with self.database.connect() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM admin_adjustments WHERE target_id=? AND category='warning_count'",
                (1001,),
            ) as cursor:
                self.assertEqual((await cursor.fetchone())[0], 2)

    async def test_only_designated_roles_can_set_admin_profile(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.create_invite("234567", "curator", 7199260612)
        await self.database.register("234567", 1002, "curator", "Curator")

        with self.assertRaises(PermissionError):
            await self.database.set_admin_profile(1002, 1001, "Name_Surname", 5)

        old_profile = await self.database.set_admin_profile(7199260612, 1001, "Name_Surname", 5)
        self.assertEqual(old_profile, (None, None))
        admins = await self.database.list_admins()
        self.assertEqual(len(admins), 3)
        target = next(admin for admin in admins if admin["telegram_id"] == 1001)
        self.assertEqual((target["nickname"], target["admin_level"]), ("Name_Surname", 5))

    async def test_leadership_can_delete_admin_and_same_id_can_register_again(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.create_invite("234567", "curator", 7199260612)
        await self.database.register("234567", 1002, "curator", "Curator")
        await self.database.save_report(1001, "2026-10-23", 10, 2, 120)
        await self.database.add_discipline(1001, "warning", "Test warning", 7199260612)
        await self.database.set_admin_profile(7199260612, 1001, "Name_Surname", 5)

        with self.assertRaises(PermissionError):
            await self.database.remove_admin(1002, 1001)

        self.assertTrue(await self.database.remove_admin(7199260612, 1001))
        self.assertIsNone(await self.database.get_user(1001))
        self.assertFalse(await self.database.save_report(1001, "2026-10-24", 5, 1, 60))
        self.assertIsNone(await self.database.report_for_day(1001, "2026-10-23"))
        remaining_admins = await self.database.list_admins()
        self.assertEqual(len(remaining_admins), 2)
        self.assertIn(7199260612, {admin["telegram_id"] for admin in remaining_admins})
        self.assertIn(1002, {admin["telegram_id"] for admin in remaining_admins})

        async with self.database.connect() as db:
            for table in (
                "reports",
                "discipline",
                "admin_adjustments",
                "admin_profile_changes",
                "profile_stat_adjustments",
                "admin_removals",
                "invites",
            ):
                async with db.execute(f"SELECT COUNT(*) FROM {table} WHERE " + {
                    "reports": "user_id=?",
                    "discipline": "user_id=? OR issued_by=?",
                    "admin_adjustments": "actor_id=? OR target_id=?",
                    "admin_profile_changes": "actor_id=? OR target_id=?",
                    "profile_stat_adjustments": "actor_id=? OR target_id=?",
                    "admin_removals": "actor_id=? OR target_id=?",
                    "invites": "created_by=? OR used_by=?",
                }[table], (1001, 1001) if table != "reports" else (1001,)) as cursor:
                    self.assertEqual((await cursor.fetchone())[0], 0, table)

        await self.database.create_invite("345678", "admin", 7199260612)
        registration = await self.database.register("345678", 1001, "admin1", "Admin One")
        self.assertEqual(registration, "admin")
        self.assertIsNotNone(await self.database.get_user(1001))
        self.assertEqual(await self.database.approved_totals(1001), (0, 0, 0, 0))
        self.assertEqual(await self.database.discipline_counts(1001), (0, 0))

    async def test_re_registration_cleans_accounts_deactivated_by_previous_version(self) -> None:
        await self.database.create_invite("123456", "admin", 7199260612)
        await self.database.register("123456", 1001, "admin1", "Admin One")
        await self.database.save_report(1001, "2026-10-23", 10, 2, 120)
        await self.database.add_discipline(1001, "warning", "Old warning", 7199260612)
        async with self.database.connect() as db:
            await db.execute("UPDATE users SET is_active=0 WHERE telegram_id=?", (1001,))
            await db.commit()

        await self.database.create_invite("654321", "admin", 7199260612)
        result = await self.database.register("654321", 1001, "admin1", "Admin One")

        self.assertEqual(result, "admin")
        self.assertEqual(await self.database.approved_totals(1001), (0, 0, 0, 0))
        self.assertEqual(await self.database.discipline_counts(1001), (0, 0))

    async def test_chat_administrator_status_and_moderation_action_are_saved(self) -> None:
        await self.database.set_chat_membership(-100123, "Test Chat", True)
        self.assertTrue(await self.database.is_chat_enabled(-100123))
        await self.database.set_chat_administrator(-100123, 1001, "Администратор", True)

        self.assertTrue(await self.database.is_chat_administrator(-100123, 1001))

        await self.database.record_moderation_action(
            -100123, 7199260612, "warn", 1001, "Тестовое предупреждение"
        )
        await self.database.set_chat_administrator(-100123, 1001, None, False)

        self.assertFalse(await self.database.is_chat_administrator(-100123, 1001))
        active_chats = await self.database.list_active_chats()
        self.assertEqual(len(active_chats), 1)
        self.assertEqual(active_chats[0]["chat_id"], -100123)
        async with self.database.connect() as db:
            async with db.execute(
                "SELECT action, target_id, reason FROM moderation_actions WHERE chat_id=?",
                (-100123,),
            ) as cursor:
                row = await cursor.fetchone()
        self.assertEqual(row, ("warn", 1001, "Тестовое предупреждение"))

    async def test_initialize_migrates_existing_users_table(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        async with aiosqlite.connect(legacy_path) as db:
            await db.execute(
                """CREATE TABLE users (
                   telegram_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT NOT NULL,
                   role TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
                   )"""
            )
            await db.execute(
                "INSERT INTO users (telegram_id, full_name, role, created_at) VALUES (1001, 'Legacy Admin', 'admin', '2026-10-23')"
            )
            await db.execute(
                """CREATE TABLE reports (
                   id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, game_day TEXT NOT NULL,
                   answered_reports INTEGER NOT NULL, punishments_issued INTEGER NOT NULL,
                   played_minutes INTEGER NOT NULL, status TEXT NOT NULL, reviewer_id INTEGER,
                   review_note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                   )"""
            )
            await db.execute(
                """INSERT INTO reports
                   (id, user_id, game_day, answered_reports, punishments_issued, played_minutes,
                    status, created_at, updated_at)
                   VALUES (1, 1001, '2026-10-22', 4, 1, 90, 'approved', 'now', 'now')"""
            )
            await db.commit()

        migrated = Database(str(legacy_path), "legacy-pepper-0123456789")
        await migrated.initialize(7199260612)
        admins = await migrated.list_admins()

        self.assertEqual(len(admins), 2)
        legacy_admin = next(admin for admin in admins if admin["telegram_id"] == 1001)
        self.assertEqual(legacy_admin["position"], "admin")
        self.assertIsNone(legacy_admin["nickname"])
        self.assertIsNone(legacy_admin["admin_level"])
        report = await migrated.report_for_day(1001, "2026-10-22")
        self.assertEqual(report["proof_file_id"], None)
        self.assertEqual(report["answered_reports"], 4)


class AdminMenuKeyboardTests(unittest.TestCase):
    def test_project_team_sees_all_seventeen_invite_roles(self) -> None:
        buttons = [
            button
            for row in invite_roles_keyboard("project_team").inline_keyboard
            for button in row
        ]

        self.assertEqual(len(buttons), 17)
        self.assertEqual(buttons[0].text, "1. Младший модератор")
        self.assertEqual(buttons[-1].text, "17. Команда проекта")

    def test_zga_sees_only_roles_below_its_rank(self) -> None:
        buttons = [
            button
            for row in invite_roles_keyboard("zga").inline_keyboard
            for button in row
        ]

        self.assertEqual(len(buttons), 6)
        self.assertTrue(all(button.callback_data != "invitepos:zga" for button in buttons))

    def test_edit_buttons_are_hidden_from_curators(self) -> None:
        curator_buttons = {
            button.callback_data
            for row in admin_menu_keyboard("curator").inline_keyboard
            for button in row
        }
        senior_buttons = {
            button.callback_data
            for row in admin_menu_keyboard("zga").inline_keyboard
            for button in row
        }

        self.assertNotIn("adminhelp:setstats", curator_buttons)
        self.assertNotIn("adminhelp:setdiscipline", curator_buttons)
        self.assertNotIn("adminhelp:setadmin", curator_buttons)
        self.assertNotIn("adminhelp:kickadmin", curator_buttons)
        self.assertIn("adminhelp:setstats", senior_buttons)
        self.assertIn("adminhelp:setdiscipline", senior_buttons)
        self.assertIn("adminhelp:setadmin", senior_buttons)
        self.assertIn("adminhelp:kickadmin", senior_buttons)
        self.assertNotIn("additional:start", curator_buttons)
        self.assertIn("additional:start", senior_buttons)

    def test_profile_editor_button_is_only_shown_to_edit_roles(self) -> None:
        curator_buttons = {
            button.callback_data
            for row in admin_menu_keyboard("curator").inline_keyboard
            for button in row
        }
        chief_buttons = {
            button.callback_data
            for row in admin_menu_keyboard("chief").inline_keyboard
            for button in row
        }
        self.assertNotIn("profileedit:start", curator_buttons)
        self.assertIn("profileedit:start", chief_buttons)


class ProfileStatsParserTests(unittest.TestCase):
    def test_parses_example_hours_and_discipline_counts(self) -> None:
        result = _parse_profile_stats("1 3\n2 35\n3 10\n4 1.15\n5 0.0")
        self.assertEqual(result, (3, 35, 10, 75, 0, 0))

    def test_accepts_comma_separated_items_and_rejects_invalid_minutes(self) -> None:
        self.assertEqual(
            _parse_profile_stats("1 3, 2 35, 3 10, 4 1.15, 5 2.1"),
            (3, 35, 10, 75, 2, 1),
        )
        self.assertIsNone(_parse_profile_stats("1 3\n2 35\n3 10\n4 1.60\n5 0.0"))


class OwnerIdParserTests(unittest.IsolatedAsyncioTestCase):
    def test_parses_single_and_multiple_owner_ids(self) -> None:
        self.assertEqual(parse_owner_ids("7199260612"), (7199260612,))
        self.assertEqual(
            parse_owner_ids("7199260612, 5337008814,8118313102,7199260612"),
            (7199260612, 5337008814, 8118313102),
        )

    def test_rejects_empty_or_non_numeric_ids(self) -> None:
        for value in ("", "7199260612,", "abc,123"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_owner_ids(value)

    async def test_database_initializes_multiple_chief_accounts(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = Database(str(Path(folder) / "owners.sqlite3"), "owners-pepper-0123456789")
            await database.initialize((7199260612, 5337008814, 8118313102))

            for owner_id in (7199260612, 5337008814, 8118313102):
                owner = await database.get_user(owner_id)
                self.assertIsNotNone(owner)
                self.assertEqual(owner["role"], "chief")
                self.assertEqual(owner["position"], "project_team")


if __name__ == "__main__":
    unittest.main()