"""
=============================================================================
🧪 ALL-IN-ONE LIFE OS : Comprehensive Regression & Integration Test Suite
=============================================================================
엑셀 수식, 파이썬 코어(오프라인 다국어 NLP), SQLite 3-Way 양방향 동기화, 봇 웹훅/텔레그램,
Tkinter 플로팅 UI, 그리고 빌드된 실행 파일(.exe) 실제 구동까지 전방위 회귀 검증.

모든 테스트는 격리된 임시 디렉토리에서 실행되므로 사용자의 실제 life_os.db 및
Life_OS_Successful_Habits.xlsx 데이터를 손상시키지 않습니다.
=============================================================================
"""

import os
import re
import sys
import json
import time
import shutil
import socket
import sqlite3
import tempfile
import datetime
import subprocess
import contextlib
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import openpyxl
import requests
import tkinter as tk

if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

# Keep the whole suite away from the real "run at sign-in" entry. The settings dialog saves through
# WindowsAutostartManager; with the real HKCU ...\Run key it replaced an existing Life OS entry with
# "<python.exe> <this test script>". Every read and write below goes to a throwaway key instead, and the exe
# started by the E2E tests inherits the same two variables.
if sys.platform.startswith("win"):
    import atexit

    _SANDBOX_REG_ROOT = rf"Software\LifeOS_Sandbox_Suite_{os.getpid()}"
    os.environ["LIFE_OS_AUTOSTART_REG_KEY"] = _SANDBOX_REG_ROOT + r"\Run"
    os.environ["LIFE_OS_APPROVED_REG_KEY"] = _SANDBOX_REG_ROOT + r"\StartupApproved"

    def _remove_sandbox_registry():
        import winreg
        for sub in (os.environ["LIFE_OS_AUTOSTART_REG_KEY"], os.environ["LIFE_OS_APPROVED_REG_KEY"], _SANDBOX_REG_ROOT):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass

    atexit.register(_remove_sandbox_registry)

from generate_excel import build_life_os_workbook
from ai_secretary import HABITS_CATALOG, LocalHabitNLP, LifeOSSecretary
from database import DatabaseManager, resolve_base_dir
from assistant_engine import AssistantEngine, PERSONAS, WindowsAutostartManager, HABIT_ALLOWED_HOURS, is_habit_suitable_for_hour
from bot_bridge import BotBridgeServer
from telegram_bot import TelegramBotRunner
from discord_bot import DiscordBotRunner, _MinimalWebSocketClient
from floating_widget import FloatingAssistantWidget
from tray_manager import SystemTrayManager, create_tray_icon_image
from app_icon import get_app_icon_paths
from ui_theme import THEME, get_lucide_dir, render_lucide_icon
from i18n import detect_system_language, get_app_name, resolve_language, SHEET_TITLES, tr, format_date_nav_labels, format_date_banner
from i18n_habits import get_habits_catalog
from i18n_personas import get_personas
from build_exe import generate_version_info_file, verify_clean_exe_bundle


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def fake_today(day: datetime.date):
    """Let datetime.date.today() return the given day. Yields the class; set .now to move the clock."""
    real = datetime.date

    class Meta(type(real)):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real)

    class FakeDate(real, metaclass=Meta):
        now = day

        @classmethod
        def today(cls):
            return cls.fromisoformat(cls.now.isoformat())

    with patch.object(datetime, "date", FakeDate):
        yield FakeDate


class TestExcelRegression(unittest.TestCase):
    """1. 엑셀 워크북 구조 및 100개 수식 무결성 회귀 테스트"""

    def test_generated_workbook_structure_and_formulas(self):
        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / "Life_OS_Successful_Habits.xlsx"
            build_life_os_workbook(str(xlsx), lang="ko")
            self.assertTrue(xlsx.is_file())

            wb = openpyxl.load_workbook(xlsx, data_only=False)
            try:
                expected_sheets = ["📊 대시보드", "🏆 성공인 습관DB", "📅 일일트래커", "📈 주간회고", "🤖 AI비서 연동로그"]
                self.assertEqual(wb.sheetnames, expected_sheets)

                ws_db = wb["🏆 성공인 습관DB"]
                db_ids = [ws_db.cell(r, 2).value for r in range(5, 40)]
                self.assertEqual(db_ids, list(range(1, 36)))

                ws_track = wb["📅 일일트래커"]
                self.assertEqual(ws_track.cell(40, 2).value, "📊 일일 총 달성률 (35개 기준)")

                formula_count = 0
                for sname in wb.sheetnames:
                    ws = wb[sname]
                    for row in ws.iter_rows(values_only=True):
                        for val in row:
                            if isinstance(val, str):
                                for err in ("#DIV/0!", "#REF!", "#NAME?", "#VALUE!", "#N/A", "#NUM!"):
                                    self.assertNotIn(err, val, f"Formula error literal {err} found in {sname}")
                                if val.startswith("="):
                                    formula_count += 1
                                    if "AVERAGE(" in val or "/7" in val or "/35" in val:
                                        self.assertIn("IFERROR", val, f"Unsafe division/average without IFERROR: {val}")
                self.assertGreaterEqual(formula_count, 90)
            finally:
                wb.close()

    def test_live_excel_file_integrity(self):
        live_xlsx = PROJECT_ROOT / "Life_OS_Successful_Habits.xlsx"
        if not live_xlsx.is_file():
            self.skipTest("Personal Life_OS_Successful_Habits.xlsx not yet generated")
        wb = openpyxl.load_workbook(live_xlsx, data_only=False)
        try:
            self.assertEqual(wb.sheetnames, ["📊 대시보드", "🏆 성공인 습관DB", "📅 일일트래커", "📈 주간회고", "🤖 AI비서 연동로그"])
            self.assertIn("IFERROR", str(wb["📊 대시보드"]["F28"].value))
        finally:
            wb.close()


class TestLocalNLPRegression(unittest.TestCase):
    """2. 100% 오프라인 다국어 로컬 NLP 35대 키워드, 자연어 문장 입력, 오체크 방지 회귀 테스트"""

    def test_all_35_habits_every_keyword_matches(self):
        nlp = LocalHabitNLP(lang="ko")
        for habit in get_habits_catalog("ko"):
            hid = habit["id"]
            for kw in habit["keywords"]:
                matched, msg = nlp.analyze_checkin(f"오늘 {kw} 실천 완료했습니다", lang="ko")
                self.assertIn(hid, matched, f"Habit {hid} failed to match keyword '{kw}'")
                self.assertTrue(bool(msg.strip()))

    def test_unrelated_text_never_triggers_false_positives(self):
        nlp = LocalHabitNLP(lang="ko")
        for noise in ("dk", "asdfqwer", "ㅋㅋㅋ", "테스트", "오늘 날씨 좋네", "", "   "):
            matched, coaching = nlp.analyze_checkin(noise, lang="ko")
            self.assertEqual(matched, [], f"Noise '{noise}' falsely matched {matched}")
            self.assertIn("찾지 못했습니다", coaching)

    def test_multi_habit_and_spacing_insensitivity(self):
        nlp = LocalHabitNLP()
        matched, _ = nlp.analyze_checkin("가장 중요한 일 정하고 찬물 샤워 후 Zone 2 달리기!")
        self.assertTrue({1, 7, 10}.issubset(set(matched)), f"Matched: {matched}")

    def test_realistic_conversational_inputs_across_4_languages(self):
        cases = [
            ("ko", "아침에 일어나자마자 햇빛 15분 쬐고 찬물 샤워했어", {6, 7}),
            ("ko", "달리기 유산소 30분 뛰고 잠들기 전 스마트폰 멀리둠", {8, 10}),
            ("en", "Read for 1 hour and wrote 5 things in my gratitude journal", {15, 17}),
            ("en", "Did zone 2 cardio workout and put my phone away before bed", {8, 10}),
            ("en", "Applied the 2-minute rule and meditated for 20 minutes", {12, 31}),
            ("ja", "1時間読書して寝る前に感謝日記を5つ書いた", {15, 17}),
            ("ja", "Zone 2の有酸素運動をして寝る前はスマホを見なかった", {8, 10}),
            ("zh", "早上晒了15分钟太阳还洗了冷水澡", {6, 7}),
            ("zh", "做完2分钟法则然后冥想20分钟", {12, 31}),
        ]
        for lang, text, expected_ids in cases:
            nlp = LocalHabitNLP(lang=lang)
            matched, msg = nlp.analyze_checkin(text, lang=lang)
            self.assertTrue(
                expected_ids.issubset(set(matched)),
                f"[{lang}] '{text}' expected {expected_ids}, got {matched}",
            )
            self.assertTrue(bool(msg.strip()))


class TestSQLiteAndBidirectionalSync(unittest.TestCase):
    """3. SQLite 스키마, 다중 날짜, 엑셀↔SQLite 3-Way 양방향 동기화, 이식성 테스트"""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.db_path = self.tmp / "life_os.db"
        self.xlsx_path = self.tmp / "Life_OS_Successful_Habits.xlsx"
        self.db = DatabaseManager(db_path=self.db_path)
        self.db.set_setting("excel_path", str(self.xlsx_path))
        self.engine = AssistantEngine(self.db)

    def tearDown(self):
        self._td.cleanup()

    def test_schema_and_35_habits_seeded(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertTrue({"habits", "daily_checks", "daily_logs", "app_settings"}.issubset(tables))
        self.assertEqual(len(self.db.get_habits()), 35)

    def test_cli_secretary_writes_sqlite_and_excel(self):
        env = os.environ.copy()
        env["LIFE_OS_DATA_DIR"] = str(self.tmp)
        res = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "ai_secretary.py"), "--checkin", "찬물샤워와 90분 딥워크 완료!"],
            env=env, capture_output=True, text=True, encoding="utf-8"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        today_str = datetime.date.today().isoformat()
        chk = self.db.get_checks_for_date(today_str)
        self.assertEqual(chk.get(2, {}).get("status"), 1)
        self.assertEqual(chk.get(7, {}).get("status"), 1)
        self.assertTrue(self.xlsx_path.is_file())

    def test_multi_temporal_date_traversal(self):
        today = datetime.date.today()
        yesterday = (today - datetime.timedelta(days=1)).isoformat()
        future = (today + datetime.timedelta(days=4)).isoformat()

        self.db.toggle_check(yesterday, 1, status=1, memo="retro")
        self.db.save_log_for_date(future, summary_text="D+4 plan")

        self.assertEqual(self.db.get_checks_for_date(yesterday)[1]["status"], 1)
        self.assertEqual(self.db.get_log_for_date(future)["summary_text"], "D+4 plan")

    def test_three_way_bidirectional_sync_and_lock_resilience(self):
        today = datetime.date.today()
        today_str = today.isoformat()
        col_idx = 4 + today.weekday()

        # Baseline creation + App -> Excel
        self.db.toggle_check(today_str, 5, status=1)
        ok, _ = self.db.sync_to_excel(excel_path=str(self.xlsx_path))
        self.assertTrue(ok)
        self.assertTrue(self.xlsx_path.is_file())

        # Excel manual check (No.12 = '✓') & uncheck (No.5 = '')
        time.sleep(0.12)
        wb = openpyxl.load_workbook(self.xlsx_path)
        ws = wb["📅 일일트래커"]
        ws.cell(row=12 + 4, column=col_idx, value="✓")
        ws.cell(row=5 + 4, column=col_idx, value="")
        wb.save(self.xlsx_path)
        wb.close()

        # Simulate concurrent App toggle (No.14 = 1) before explicit Excel pull
        self.db.toggle_check(today_str, 14, status=1)
        ok2, _ = self.db.sync_to_excel(excel_path=str(self.xlsx_path))
        self.assertTrue(ok2)

        checks = self.db.get_checks_for_date(today_str)
        self.assertEqual(checks.get(5, {}).get("status", 0), 0)
        self.assertEqual(checks.get(12, {}).get("status", 0), 1)
        self.assertEqual(checks.get(14, {}).get("status", 0), 1)

        # Simulate locked Excel PermissionError
        with patch("openpyxl.Workbook.save", side_effect=PermissionError("locked")):
            ok_lock, msg_lock = self.db.sync_to_excel(excel_path=str(self.xlsx_path))
            self.assertFalse(ok_lock)
            self.assertIn("열려 있습니다", msg_lock)

    def _done(self) -> set:
        """{(date, habit id)} of all checks stored in SQLite."""
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            return set(conn.execute("SELECT check_date, habit_id FROM daily_checks WHERE status = 1").fetchall())

    def _save_in_excel(self, cells: dict, day: datetime.date = None, clear: bool = False):
        """What the user does in Excel: change tracker cells {(weekday, habit id): value} and save, on the given day."""
        time.sleep(0.12)
        wb = openpyxl.load_workbook(self.xlsx_path)
        ws = DatabaseManager._find_sheet(wb, "tracker")
        if clear:
            for row in ws.iter_rows(min_row=5, max_row=39, min_col=4, max_col=10):
                for cell in row:
                    cell.value = None
        for (weekday, hid), val in cells.items():
            ws.cell(row=hid + 4, column=4 + weekday).value = val
        wb.save(self.xlsx_path)
        wb.close()
        if day:
            noon = datetime.datetime(day.year, day.month, day.day, 12).timestamp()
            os.utime(self.xlsx_path, (noon, noon))

    def test_replaced_workbook_never_removes_checks(self):
        week_start, _ = self.db._get_week_dates()
        mon, tue = week_start.isoformat(), (week_start + datetime.timedelta(days=1)).isoformat()
        self.db.toggle_check(mon, 7, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])

        time.sleep(0.12)
        self.xlsx_path.unlink()  # the next sync builds a blank workbook in its place
        self.db.toggle_check(tue, 15, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])
        self.assertEqual(self._done(), {(mon, 7), (tue, 15)})

        time.sleep(0.12)
        self.xlsx_path = self.tmp / "other.xlsx"  # another workbook, with a tick of its own
        build_life_os_workbook(str(self.xlsx_path), lang="en")
        self._save_in_excel({(0, 3): 1})
        self.db.set_setting("excel_path", str(self.xlsx_path))
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        self.assertEqual(self._done(), {(mon, 7), (tue, 15), (mon, 3)})

        # From here on it is the known workbook: a tick removed in Excel is removed again.
        self._save_in_excel({(0, 3): None})
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        self.assertEqual(self._done(), {(mon, 7), (tue, 15)})

    def test_app_checks_survive_repeated_excel_saves(self):
        today = datetime.date.today()
        day, wd = today.isoformat(), today.weekday()
        self.db.toggle_check(day, 1, status=1)
        self.db.toggle_check(day, 2, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])

        # Excel keeps the file open, so the app cannot write its two changes into it.
        self.db.toggle_check(day, 7, status=1)
        self.db.toggle_check(day, 2, status=0)
        with patch("openpyxl.Workbook.save", side_effect=PermissionError("locked")):
            self.assertFalse(self.db.sync_to_excel()[0])
        for hid in (3, 4):
            self._save_in_excel({(wd, hid): 1})
            self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        self.assertEqual(self._done(), {(day, 1), (day, 7), (day, 3), (day, 4)})

        # A tick the user really removes in Excel still goes.
        self._save_in_excel({(wd, 1): None})
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        self.assertTrue(self.db.sync_to_excel()[0])
        self.assertEqual(self._done(), {(day, 7), (day, 3), (day, 4)})

    def _future_days(self) -> list:
        """22 days from a Monday two weeks ahead: a file time set to one of them is newer than the app's own saves."""
        today = datetime.date.today()
        mon = today + datetime.timedelta(days=14 - today.weekday())
        return [mon + datetime.timedelta(days=i) for i in range(22)]

    def test_last_weeks_sheet_is_not_imported_as_this_week(self):
        days = self._future_days()
        iso = [d.isoformat() for d in days]
        with fake_today(days[3]) as clock:
            for hid in (7, 8, 9):
                self.db.toggle_check(iso[3], hid, status=1)
            self.assertTrue(self.db.sync_to_excel()[0])

            # The app's own weekly review on Sunday is no edit by the user.
            clock.now = days[6]
            self.assertTrue(self.db.write_weekly_review_to_excel("review")[0])
            self.assertEqual(self.db.check_and_pull_excel_if_modified(), (False, 0))

            # Edited on Sunday, first seen on Monday: both edits belong to the old week.
            self._save_in_excel({(6, 3): 1, (3, 9): None}, day=days[6])
            clock.now = days[7]
            self.assertTrue(self.db.sync_to_excel()[0])
            expected = {(iso[3], 7), (iso[3], 8), (iso[6], 3)}
            self.assertEqual(self._done(), expected)

            # The sheet names its week. An edit made two days into the week after it still is of the named week,
            # a removed tick and a tick on a weekday that has come again included.
            self.db.toggle_check(iso[7], 9, status=1)
            self.assertTrue(self.db.sync_to_excel()[0])
            clock.now = days[16]
            self._save_in_excel({(1, 4): 1, (4, 5): 1, (0, 9): None}, day=days[16])
            self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 3))
            expected |= {(iso[8], 4), (iso[11], 5)}
            self.assertEqual(self._done(), expected)
            self.assertTrue(self.db.sheet_is_of_a_past_week())
            self.assertTrue(self.db.sync_to_excel()[0])
            self.assertFalse(self.db.sheet_is_of_a_past_week())

    def test_sheet_shows_its_week_and_leaves_user_text_alone(self):
        def label():
            wb = openpyxl.load_workbook(self.xlsx_path)
            try:
                return DatabaseManager._find_sheet(wb, "tracker")["B3"].value
            finally:
                wb.close()

        days = self._future_days()
        with fake_today(days[0]) as clock:
            for lang in ("ko", "en", "ja", "zh"):
                self.db.set_setting("language", lang)
                self.assertTrue(self.db.sync_to_excel()[0])
                self.assertEqual(label(), tr("db_track_week", lang, start=days[0].isoformat(), end=days[6].isoformat()))
            clock.now = days[7]
            self.assertTrue(self.db.sync_to_excel()[0])
            self.assertIn(f"{days[7]} ~ {days[13]}", label())
            wb = openpyxl.load_workbook(self.xlsx_path)
            DatabaseManager._find_sheet(wb, "tracker")["B3"].value = "my own note"
            wb.save(self.xlsx_path)
            wb.close()
            self.assertTrue(self.db.sync_to_excel()[0])
            self.assertEqual(label(), "my own note")

    def test_old_copy_of_the_workbook_never_removes_checks(self):
        day, wd = datetime.date.today().isoformat(), datetime.date.today().weekday()
        old = self.tmp / "old_copy.xlsx"
        for hid in (1, 2):
            self.db.toggle_check(day, hid, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])
        shutil.copy2(self.xlsx_path, old)
        time.sleep(0.12)
        self.db.toggle_check(day, 3, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])

        # Put back and saved with two edits: only these two count, although check 3 is not in the copy.
        shutil.copy2(old, self.xlsx_path)
        self._save_in_excel({(wd, 4): 1, (wd, 1): None})
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 2))
        self.assertEqual(self._done(), {(day, 2), (day, 3), (day, 4)})

        # Put back without an edit, after a tick made in Excel that the app has read but not written yet.
        self.assertTrue(self.db.sync_to_excel()[0])
        shutil.copy2(self.xlsx_path, old)
        self._save_in_excel({(wd, 5): 1})
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        shutil.copy2(old, self.xlsx_path)
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 0))
        self._save_in_excel({(wd, 6): 1})
        self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 1))
        self.assertEqual(self._done(), {(day, h) for h in (2, 3, 4, 5, 6)})

    def test_workbook_restores_checks_a_database_lacks(self):
        days = self._future_days()
        iso = [d.isoformat() for d in days]
        with fake_today(days[2]) as clock:
            self.db.toggle_check(iso[1], 7, status=1)
            self.assertTrue(self.db.sync_to_excel()[0])
            backup = self.tmp / "backup.db"
            with contextlib.closing(sqlite3.connect(self.db_path)) as src, contextlib.closing(sqlite3.connect(backup)) as dst:
                src.backup(dst)
            time.sleep(0.12)
            self.db.toggle_check(iso[2], 8, status=1)
            self.assertTrue(self.db.sync_to_excel()[0])

            clock.now = days[7]  # a new week, and an older or an empty database next to the workbook
            for name in ("backup.db", "new.db"):
                self.db_path = self.tmp / name
                db = DatabaseManager(db_path=self.db_path)
                db.set_setting("excel_path", str(self.xlsx_path))
                copy = self.xlsx_path.read_bytes()
                AssistantEngine(db)
                self.assertTrue(db.sync_to_excel()[0])
                self.assertEqual(self._done(), {(iso[1], 7), (iso[2], 8)}, name)
                self.xlsx_path.write_bytes(copy)

    def test_workbook_of_an_older_version_without_a_stamp(self):
        def as_older_version_left_it():
            wb = openpyxl.load_workbook(self.xlsx_path)
            del wb.custom_doc_props["LifeOSSync"]
            wb.save(self.xlsx_path)
            wb.close()
            baseline = self.db._load_baseline()
            baseline = {k: baseline[k] for k in ("week_start", "matrix")}
            baseline["excel_mtime"] = self.xlsx_path.stat().st_mtime
            self.db.set_setting("sync_baseline", json.dumps(baseline))

        days = self._future_days()
        iso = [d.isoformat() for d in days]
        with fake_today(days[0]) as clock:
            for hid in (7, 8, 9):
                self.db.toggle_check(iso[0], hid, status=1)
            self.assertTrue(self.db.sync_to_excel()[0])
            as_older_version_left_it()
            # Tuesday's new tick is of the new week, Friday's can only be of the old one, and nothing is removed.
            clock.now = days[9]
            self._save_in_excel({(1, 4): 1, (4, 5): 1, (0, 9): None}, day=days[9])
            self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 2))
            expected = {(iso[0], 7), (iso[0], 8), (iso[0], 9), (iso[8], 4), (iso[4], 5)}
            self.assertEqual(self._done(), expected)

            self.assertTrue(self.db.sync_to_excel()[0])
            as_older_version_left_it()
            # Emptied by the user for the new week: everything in the sheet is of the new week.
            clock.now = days[15]
            self._save_in_excel({(0, 7): 1, (1, 6): 1}, day=days[15], clear=True)
            self.assertEqual(self.db.check_and_pull_excel_if_modified(), (True, 2))
            expected |= {(iso[14], 7), (iso[15], 6)}
            self.assertEqual(self._done(), expected)

    def test_cross_platform_base_dir_and_autostart(self):
        dist_dir = self.tmp / "repo" / "dist"
        repo_dir = self.tmp / "repo"
        dist_dir.mkdir(parents=True)
        (repo_dir / "main_app.py").write_text("# dummy", encoding="utf-8")

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIFE_OS_DATA_DIR", None)
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", str(dist_dir / "LifeOS_Assistant_v2.exe")):
                self.assertEqual(resolve_base_dir(), repo_dir)

        orig_p = sys.platform
        try:
            sys.platform = "linux"
            self.assertFalse(WindowsAutostartManager.is_autostart_enabled())
            ok_a, _ = WindowsAutostartManager.set_autostart(True)
            self.assertFalse(ok_a)
        finally:
            sys.platform = orig_p

    def test_windows_autostart_quoting_and_self_heal_sandbox(self):
        """Windows Run 레지스트리의 공백/한글 경로 따옴표 래핑 및 StartupApproved/자가복구 검증."""
        spaced_exe = r"C:\Users\demo\Music\내가 제작\LifeOS_Assistant_v2.exe"
        formatted = WindowsAutostartManager.format_autostart_command(spaced_exe)
        self.assertEqual(formatted, f'"{spaced_exe}"')

        if not sys.platform.startswith("win"):
            return

        # 1. Windows CommandLineToArgvW 파싱 차이 검증 (따옴표 누락 vs 적용)
        import ctypes
        shell32 = ctypes.windll.shell32
        shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
        shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
        argc_bad = ctypes.c_int()
        argv_bad = shell32.CommandLineToArgvW(spaced_exe, ctypes.byref(argc_bad))
        self.assertEqual(argc_bad.value, 2)
        ctypes.windll.kernel32.LocalFree(argv_bad)

        argc_ok = ctypes.c_int()
        argv_ok = shell32.CommandLineToArgvW(formatted, ctypes.byref(argc_ok))
        self.assertEqual(argc_ok.value, 1)
        self.assertEqual(argv_ok[0], spaced_exe)
        ctypes.windll.kernel32.LocalFree(argv_ok)

        # 2. 실제 winreg 격리 샌드박스 서브키에서 등록/해제/TaskManager비활성/레거시 무따옴표 자가복구 검증
        import winreg
        sandbox_run = rf"Software\LifeOS_Sandbox_Test_{os.getpid()}\Run"
        sandbox_app = rf"Software\LifeOS_Sandbox_Test_{os.getpid()}\StartupApproved"
        sandbox_root = rf"Software\LifeOS_Sandbox_Test_{os.getpid()}"
        sandbox_db = DatabaseManager(db_path=self.tmp / "autostart_sandbox.db")
        sandbox_db.set_setting("language", "ko")

        try:
            # legacy unquoted entry + db="false" -> frozen self-heal repairs quotes & StartupApproved
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sandbox_run, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, "LifeOS_습관비서", 0, winreg.REG_SZ, spaced_exe)

            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", spaced_exe):
                ok_sync, _ = WindowsAutostartManager.sync_autostart_if_enabled(
                    sandbox_db,
                    lang="ko",
                    reg_key_override=sandbox_run,
                    approved_key_override=sandbox_app,
                )
            self.assertTrue(ok_sync)
            reg_name, reg_val = WindowsAutostartManager.get_registered_autostart(reg_key_override=sandbox_run)
            self.assertEqual(reg_name, "LifeOS_습관비서")
            self.assertEqual(reg_val, f'"{spaced_exe}"')
            self.assertTrue(WindowsAutostartManager.is_autostart_enabled(sandbox_run, sandbox_app))
            self.assertEqual(sandbox_db.get_setting("autostart_enabled"), "true")

            # Task Manager StartupApproved Disabled (0x03...) -> respected, not clobbered
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sandbox_app, 0, winreg.KEY_SET_VALUE) as ak:
                winreg.SetValueEx(ak, "LifeOS_습관비서", 0, winreg.REG_BINARY, b"\x03" + b"\x00" * 11)
            self.assertFalse(WindowsAutostartManager.is_autostart_enabled(sandbox_run, sandbox_app))
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", spaced_exe):
                ok_dis, reason = WindowsAutostartManager.sync_autostart_if_enabled(
                    sandbox_db, lang="ko", reg_key_override=sandbox_run, approved_key_override=sandbox_app
                )
            self.assertFalse(ok_dis)
            self.assertEqual(reason, "disabled-by-windows")

            # Disable inside app cleans both keys
            ok_off, _ = WindowsAutostartManager.set_autostart(
                False, lang="ko", reg_key_override=sandbox_run, approved_key_override=sandbox_app
            )
            self.assertTrue(ok_off)
            self.assertIsNone(WindowsAutostartManager.get_registered_autostart(reg_key_override=sandbox_run)[0])
        finally:
            for sub in (sandbox_run, sandbox_app, sandbox_root):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass


def cells_of(path, sheet, coordinates):
    """(value, data_type) of the given (row, column) cells of one sheet of a saved workbook."""
    book = openpyxl.load_workbook(path)
    try:
        ws = book[sheet]
        return {(r, c): (ws.cell(row=r, column=c).value, ws.cell(row=r, column=c).data_type) for r, c in coordinates}
    finally:
        book.close()


class TestBotConnectionsRegression(unittest.TestCase):
    """4. HTTP 웹훅 브릿지 & 텔레그램 봇 핸들러 (+ 실서버 연결) 테스트"""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.db = DatabaseManager(db_path=self.tmp / "life_os.db")
        self.db.set_setting("language", "ko")
        self.xlsx = self.tmp / "Life_OS_Successful_Habits.xlsx"
        self.db.set_setting("excel_path", str(self.xlsx))
        self.engine = AssistantEngine(self.db)

    def tearDown(self):
        self._td.cleanup()

    def test_bot_bridge_full_http_suite(self):
        events = []
        bridge = BotBridgeServer(self.db, self.engine, host="127.0.0.1", port=0, on_checkin=lambda r: events.append(r))
        ok, _ = bridge.start()
        self.assertTrue(ok)
        base = f"http://127.0.0.1:{bridge.port}"
        auth = {"Authorization": f"Bearer {bridge.token}"}
        try:
            self.assertEqual(requests.get(f"{base}/", timeout=5).status_code, 200)
            self.assertEqual(requests.get(f"{base}/stats", headers=auth, timeout=5).status_code, 200)
            self.assertEqual(requests.get(f"{base}/habits", headers=auth, timeout=5).json()["count"], 35)
            self.assertEqual(requests.get(f"{base}/unknown", headers=auth, timeout=5).status_code, 404)
            self.assertEqual(requests.options(f"{base}/checkin", timeout=5).status_code, 501)

            # Malformed JSON -> 400
            r_bad = requests.post(f"{base}/checkin", data="{not-json", headers={"Content-Type": "application/json", **auth}, timeout=5)
            self.assertEqual(r_bad.status_code, 400)

            # Empty message -> 400
            self.assertEqual(requests.post(f"{base}/checkin", json={"message": ""}, headers=auth, timeout=5).status_code, 400)

            # Valid check-in with day_offset=-1
            y_str = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
            r_ok = requests.post(
                f"{base}/checkin",
                json={"message": "어제 90분 딥워크 완료", "channel": "Discord Regression", "day_offset": -1},
                headers=auth,
                timeout=5
            )
            self.assertEqual(r_ok.status_code, 200)
            self.assertEqual(r_ok.json()["data"]["date"], y_str)
            self.assertIn(2, r_ok.json()["data"]["matched_ids"])
            self.assertEqual(len(events), 1)
            self.assertEqual(self.db.get_checks_for_date(y_str)[2]["status"], 1)

            # Nudge & Review
            self.assertIn("question", requests.post(f"{base}/nudge", json={}, headers=auth, timeout=5).json()["nudge"])
            self.assertTrue(requests.post(f"{base}/review", json={}, headers=auth, timeout=5).json()["excel_synced"])
        finally:
            bridge.stop()

    def test_bot_bridge_refuses_requests_without_the_token(self):
        events = []
        bridge = BotBridgeServer(self.db, self.engine, host="127.0.0.1", port=0, on_checkin=lambda r: events.append(r))
        ok, _ = bridge.start()
        self.assertTrue(ok)
        base = f"http://127.0.0.1:{bridge.port}"
        auth = {"Authorization": f"Bearer {bridge.token}"}
        checkin = {"message": "90분 딥워크 완료"}

        def raw(request_head: bytes, body: bytes = b"", gap: float = 0.0) -> bytes:
            """One request over a plain socket; the body can follow the headers after a pause, as phones send it."""
            with socket.create_connection(("127.0.0.1", bridge.port), timeout=10) as s:
                s.sendall(request_head)
                if body:
                    time.sleep(gap)
                    s.sendall(body)
                chunks = []
                while True:
                    part = s.recv(65536)
                    if not part:
                        break
                    chunks.append(part)
                return b"".join(chunks)

        try:
            self.assertGreaterEqual(len(bridge.token), 24)
            self.assertEqual(requests.get(f"{base}/health", timeout=5).status_code, 200)
            self.assertNotIn("access-control-allow-origin", {k.lower() for k in requests.get(f"{base}/health", timeout=5).headers})
            for path in ("/stats", "/habits", "/review", "/unknown"):
                self.assertEqual(requests.get(base + path, timeout=5).status_code, 401, path)
            self.assertEqual(requests.get(f"{base}/stats", headers={"Authorization": "Bearer wrong"}, timeout=5).status_code, 401)
            self.assertEqual(requests.get(f"{base}/stats", headers={"Authorization": bridge.token}, timeout=5).status_code, 401)
            self.assertEqual(requests.get(f"{base}/stats", params={"token": bridge.token}, timeout=5).status_code, 401)
            for path in ("/checkin", "/nudge", "/review"):
                self.assertEqual(requests.post(base + path, json=checkin, timeout=5).status_code, 401, path)

            # Body sent after the headers: the answer must still be the 401 text, not a reset connection.
            body = json.dumps(checkin).encode("utf-8")
            head = (f"POST /checkin HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n").encode("ascii")
            for _ in range(5):
                self.assertTrue(raw(head, body, gap=0.05).startswith(b"HTTP/1.0 401"))
            # A body that is announced but never sent does not hold the reply back for long.
            started = time.perf_counter()
            self.assertTrue(raw(head).startswith(b"HTTP/1.0 401"))
            self.assertLess(time.perf_counter() - started, 5)

            self.assertEqual(events, [])
            today = datetime.date.today().isoformat()
            self.assertEqual([k for k, v in self.db.get_checks_for_date(today).items() if v.get("status") == 1], [])

            # Announced size over the limit is refused before anything is read.
            big = (f"POST /checkin HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {bridge.token}\r\n"
                   f"Content-Length: {70 * 1024}\r\n\r\n").encode("ascii")
            self.assertTrue(raw(big).startswith(b"HTTP/1.0 413"))

            # A message that looks like a formula is stored in the workbook as text.
            formula = '=HYPERLINK("http://example.invalid","x") 90분 딥워크 완료'
            r = requests.post(f"{base}/checkin", json={"message": formula, "channel": "=cmd|x"}, headers=auth, timeout=10)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(events), 1)
            wb = openpyxl.load_workbook(self.xlsx)
            try:
                hits = [c for ws in wb for row in ws.iter_rows() for c in row
                        if isinstance(c.value, str) and ("example.invalid" in c.value or c.value.startswith("=cmd"))]
            finally:
                wb.close()
            self.assertGreaterEqual(len(hits), 2, "the message and the channel should both be in the log sheet")
            self.assertEqual([c.coordinate for c in hits if c.data_type == "f"], [])
        finally:
            bridge.stop()

    def test_bot_bridge_bad_bodies_preflight_and_idle_connections(self):
        import bot_bridge
        old_timeout = bot_bridge.REQUEST_TIMEOUT_SECONDS
        bot_bridge.REQUEST_TIMEOUT_SECONDS = 1  # read when the server is started
        events = []
        bridge = BotBridgeServer(self.db, self.engine, host="127.0.0.1", port=0, on_checkin=lambda r: events.append(r))
        try:
            ok, _ = bridge.start()
            self.assertTrue(ok)
            base = f"http://127.0.0.1:{bridge.port}"
            auth = {"Authorization": f"Bearer {bridge.token}", "Content-Type": "application/json"}

            # JSON that is not an object used to end the connection without an answer.
            for path in ("/checkin", "/nudge", "/review"):
                for body in (b"[]", b"null", b"5", b'"text"', b"{not json"):
                    r = requests.post(base + path, data=body, headers=auth, timeout=5)
                    self.assertEqual(r.status_code, 400, (path, body))
                    self.assertEqual(r.json().get("status"), "error")
            self.assertEqual(events, [])
            # The server still answers afterwards.
            self.assertEqual(requests.post(f"{base}/nudge", json={}, headers=auth, timeout=5).status_code, 200)

            # A browser preflight is refused (501) and gets no CORS header, with or without the token.
            for headers in ({}, auth, {"Origin": "http://example.invalid", "Access-Control-Request-Method": "POST"}):
                r = requests.options(f"{base}/checkin", headers=headers, timeout=5)
                self.assertEqual(r.status_code, 501)
                self.assertEqual([k for k in r.headers if k.lower().startswith("access-control-")], [])

            # A connection that sends nothing is closed by the server instead of holding a thread.
            with socket.create_connection(("127.0.0.1", bridge.port), timeout=10) as s:
                started = time.perf_counter()
                self.assertEqual(s.recv(1024), b"")
                self.assertLess(time.perf_counter() - started, 6)
            # So is one that announces a body and never sends it (with a valid token, so the body is waited for).
            head = (f"POST /checkin HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {bridge.token}\r\n"
                    f"Content-Length: 20\r\n\r\n").encode("ascii")
            with socket.create_connection(("127.0.0.1", bridge.port), timeout=10) as s:
                s.sendall(head)
                started = time.perf_counter()
                self.assertEqual(s.recv(1024), b"")
                self.assertLess(time.perf_counter() - started, 6)
            self.assertEqual(requests.get(f"{base}/health", timeout=5).status_code, 200)
        finally:
            bridge.stop()
            bot_bridge.REQUEST_TIMEOUT_SECONDS = old_timeout

    def test_log_rows_stored_as_formulas_by_v2_0_0_become_text(self):
        self.assertTrue(self.db.sync_to_excel()[0])
        backup = self.xlsx.with_name(self.xlsx.stem + ".before-formula-fix" + self.xlsx.suffix)
        self.assertFalse(backup.exists(), "no copy is made while there is nothing to fix")

        # What v2.0.0 left behind: channel and message written as they came, so "=..." is a live formula.
        wb = openpyxl.load_workbook(self.xlsx)
        try:
            ws_log = self.db._find_sheet(wb, "log")
            log_title = ws_log.title
            first = max(ws_log.max_row + 1, 5)
            ws_log.cell(row=first, column=2, value="2026-11-12 09:00")
            ws_log.cell(row=first, column=3, value="=cmd|x")
            ws_log.cell(row=first, column=4, value='=HYPERLINK("http://example.invalid","x")')
            ws_log.cell(row=first + 1, column=2, value="2026-11-12 09:05")
            ws_log.cell(row=first + 1, column=3, value="Telegram")
            ws_log.cell(row=first + 1, column=4, value="plain message")
            ws_log.cell(row=first, column=9, value="=1+1")      # outside the two text columns: left alone
            ws_log.cell(row=3, column=4, value="=2+2")          # above the data rows: left alone
            self.assertEqual(ws_log.cell(row=first, column=4).data_type, "f")
            wb.save(self.xlsx)
        finally:
            wb.close()

        ok, _ = self.db.sync_to_excel()
        self.assertTrue(ok)

        def cells(path):
            book = openpyxl.load_workbook(path)
            try:
                ws = book[log_title]
                return {(r, c): (ws.cell(row=r, column=c).value, ws.cell(row=r, column=c).data_type)
                        for r in (3, first, first + 1) for c in (3, 4, 9)}
            finally:
                book.close()

        after = cells(self.xlsx)
        self.assertEqual(after[(first, 3)], ("=cmd|x", "s"))
        self.assertEqual(after[(first, 4)], ('=HYPERLINK("http://example.invalid","x")', "s"))
        self.assertEqual(after[(first + 1, 4)], ("plain message", "s"))
        self.assertEqual(after[(first, 9)], ("=1+1", "f"))
        self.assertEqual(after[(3, 4)], ("=2+2", "f"))

        # The copy made before the change still has the formulas.
        self.assertTrue(backup.exists())
        self.assertEqual(cells(backup)[(first, 4)][1], "f")
        kept = backup.read_bytes()
        # A formula that turns up later is fixed too, and the first copy is not replaced by a newer one.
        wb = openpyxl.load_workbook(self.xlsx)
        try:
            wb[log_title].cell(row=first + 2, column=4, value="=3+3")
            wb.save(self.xlsx)
        finally:
            wb.close()
        self.assertTrue(self.db.sync_to_excel()[0])
        self.assertEqual(cells_of(self.xlsx, log_title, [(first + 2, 4)])[(first + 2, 4)], ("=3+3", "s"))
        self.assertEqual(backup.read_bytes(), kept)
        self.assertEqual(cells(self.xlsx)[(first, 4)][1], "s")

    def test_formula_fix_leaves_other_sheets_alone_and_needs_its_backup(self):
        self.assertTrue(self.db.sync_to_excel()[0])
        backup = self.xlsx.with_name(self.xlsx.stem + ".before-formula-fix" + self.xlsx.suffix)

        # 1. No copy can be made: the formulas stay, and the sync still succeeds.
        wb = openpyxl.load_workbook(self.xlsx)
        try:
            ws_log = self.db._find_sheet(wb, "log")
            log_title = ws_log.title
            row = max(ws_log.max_row + 1, 5)
            ws_log.cell(row=row, column=4, value="=4+4")
            wb.save(self.xlsx)
        finally:
            wb.close()
        with patch("database.shutil.copy2", side_effect=PermissionError("no copy")):
            self.assertTrue(self.db.sync_to_excel()[0])
        self.assertEqual(cells_of(self.xlsx, log_title, [(row, 4)])[(row, 4)], ("=4+4", "f"))
        self.assertFalse(backup.exists())
        self.assertEqual([p.name for p in self.xlsx.parent.glob("*.tmp")], [])

        # 2. The log sheet is not found by name, so the fifth sheet is someone else's: its formulas stay.
        wb = openpyxl.load_workbook(self.xlsx)
        try:
            wb[log_title].title = "old log"
            mine = wb.create_sheet("My budget", 4)
            mine.cell(row=5, column=3, value="=B5*2")
            mine.cell(row=7, column=4, value="=C7+1")
            wb.save(self.xlsx)
        finally:
            wb.close()
        self.assertTrue(self.db.sync_to_excel()[0])
        self.assertEqual(cells_of(self.xlsx, "My budget", [(5, 3), (7, 4)]),
                         {(5, 3): ("=B5*2", "f"), (7, 4): ("=C7+1", "f")})
        self.assertEqual(cells_of(self.xlsx, "old log", [(row, 4)])[(row, 4)], ("=4+4", "f"))
        self.assertFalse(backup.exists())

    def test_telegram_bot_answers_only_the_saved_chat(self):
        tg = TelegramBotRunner("123:ABC", self.db, self.engine)
        today = datetime.date.today().isoformat()
        done = lambda: sum(1 for v in self.db.get_checks_for_date(today).values() if v.get("status") == 1)  # noqa: E731
        with patch.dict(os.environ, {"TELEGRAM_CHAT_ID": ""}):
            # No chat ID saved yet: a private chat is told its ID and nothing is recorded.
            hint = tg.handle_update_message(1111, "감사일기 작성")
            self.assertIn("1111", hint)
            self.assertEqual(done(), 0)
            # A group is not told its ID: saving it would let every member write records.
            for kind in ("group", "supergroup", "channel", ""):
                self.assertEqual(tg.handle_update_message(-1001234, "감사일기 작성", kind), "", kind)
            self.assertEqual(done(), 0)

            self.db.set_setting("telegram_chat_id", "1111")
            self.assertEqual(tg.handle_update_message(2222, "감사일기 작성"), "")
            self.assertEqual(tg.handle_update_message(-1001234, "감사일기 작성", "group"), "")
            self.assertEqual(done(), 0)
            self.assertIn("감사일기", tg.handle_update_message(1111, "감사일기 작성"))
            self.assertEqual(done(), 1)

    def test_telegram_bot_commands_and_edge_cases(self):
        tg = TelegramBotRunner("123:ABC", self.db, self.engine)
        self.assertIn("/status", tg.handle_text_message("/start"))
        self.assertIn("오늘의 현황", tg.handle_text_message("/status"))
        self.assertIn("넛지", tg.handle_text_message("/nudge"))
        self.assertIn("주간 회고", tg.handle_text_message("/review"))
        self.assertIn("적어주세요", tg.handle_text_message("/어제"))
        self.assertIn("적어주세요", tg.handle_text_message("/yesterday   "))

        y_reply = tg.handle_text_message("/어제 감사일기 작성")
        y_str = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.assertEqual(self.db.get_checks_for_date(y_str)[15]["status"], 1)
        self.assertIn("감사일기", y_reply)

        bogus_reply = tg.handle_text_message("dk")
        self.assertIn("매칭된 습관 키워드가 없습니다", bogus_reply)

    def test_telegram_checkin_counts_for_the_day_it_was_sent(self):
        self.db.set_setting("telegram_chat_id", "1111")
        self.db.set_setting("auto_sync_excel", "false")
        today = datetime.date.today()
        day = lambda back: (today - datetime.timedelta(days=back)).isoformat()  # noqa: E731
        late = datetime.datetime.combine(today - datetime.timedelta(days=1), datetime.time(22, 0)).timestamp()
        ahead = time.time() + 2 * 86400  # this PC's clock is behind
        sent = [("감사일기 작성", late), ("/어제 찬물샤워", late), ("90분 딥워크 완료", time.time()),
                ("명상 완료", ahead), ("독서 완료", None)]
        updates = []
        for n, (text, when) in enumerate(sent):
            message = {"chat": {"id": 1111, "type": "private"}, "text": text}
            if when is not None:
                message["date"] = int(when)
            updates.append({"update_id": n, "message": message})

        tg = TelegramBotRunner("123:ABC", self.db, self.engine)
        replies = []

        def fake_call(method, params=None, timeout=30):
            if method == "sendMessage":
                replies.append(params["text"])
                return {"ok": True}
            tg._running = False
            return {"ok": True, "result": updates}

        tg._running = True
        with patch.object(tg, "_call", fake_call), patch.object(TelegramBotRunner, "verify_token", return_value=(True, "x")):
            tg._poll_loop()
        self.assertEqual(len(replies), len(sent), tg.last_error)
        self.assertIn(day(1), replies[0])
        done = {b: {h for h, v in self.db.get_checks_for_date(day(b)).items() if v["status"] == 1} for b in (-2, 0, 1, 2)}
        self.assertEqual(done[1], {15})
        self.assertEqual(done[2], {7})
        self.assertIn(2, done[0])
        self.assertGreaterEqual(len(done[0]), 3)
        self.assertEqual(done[-2], set())

    def test_live_configured_telegram_connection_readonly(self):
        root_db = PROJECT_ROOT / "life_os.db"
        tok = ""
        if root_db.is_file():
            with contextlib.closing(sqlite3.connect(f"file:{root_db}?mode=ro", uri=True)) as conn:
                row = conn.execute("SELECT value FROM app_settings WHERE key = 'telegram_token'").fetchone()
                tok = row[0] if row and row[0] else ""
        tok = tok or os.getenv("TELEGRAM_BOT_TOKEN", "")
        if not tok:
            self.skipTest("No Telegram token configured in root DB")
        ok, info = TelegramBotRunner.verify_token(tok)
        self.assertTrue(ok, f"Live Telegram getMe failed: {info}")

    def test_discord_bot_commands_routing_and_rfc6455_websocket(self):
        import base64, hashlib, struct, threading

        self.assertEqual(DiscordBotRunner.normalize_token("Bot abc.def"), "abc.def")
        ok_empty, _ = DiscordBotRunner.verify_token("", lang="ko")
        self.assertFalse(ok_empty)

        mock_me = MagicMock()
        mock_me.status_code = 200
        mock_me.content = b'{"id":"1"}'
        mock_me.json.return_value = {"id": "777", "username": "LifeOSDiscordBot"}
        with patch("discord_bot.requests.get", return_value=mock_me):
            ok_dc, info_dc = DiscordBotRunner.verify_token("dc-token", lang="ko")
            self.assertTrue(ok_dc)
            self.assertIn("LifeOSDiscordBot", info_dc)

        events = []
        dc = DiscordBotRunner("Bot test.tok", self.db, self.engine, on_checkin=lambda r: events.append(r), allowed_user_id="42")
        dc.bot_user_id = "999000"

        # Ignore own/bot messages
        self.assertIsNone(dc.handle_message_event({"author": {"id": "1", "bot": True}, "channel_id": "10", "content": "90분 딥워크"}))

        # Direct message accepts natural check-in directly
        ch, rep = dc.handle_message_event({"author": {"id": "42"}, "channel_id": "dm1", "content": "90분 딥워크 완료!"})
        self.assertEqual(ch, "dm1")
        self.assertIn("딥워크", rep)
        self.assertEqual(self.db.get_checks_for_date(datetime.date.today().isoformat()).get(2, {}).get("status"), 1)
        self.assertEqual(len(events), 1)

        # Guild channel ignores ambient chatter unless @mentioned or '!' command or dedicated channel_id
        self.assertIsNone(dc.handle_message_event({
            "guild_id": "g1", "channel_id": "c1", "author": {"id": "42"}, "content": "오늘 점심 뭐먹지"
        }))
        ch_m, rep_m = dc.handle_message_event({
            "guild_id": "g1", "channel_id": "c1", "author": {"id": "42"}, "content": "<@!999000> !status"
        })
        self.assertEqual(ch_m, "c1")
        self.assertIn("오늘의 현황", rep_m)

        ch_y, rep_y = dc.handle_message_event({
            "guild_id": "g1", "channel_id": "c1", "author": {"id": "42"}, "content": "!어제   "
        })
        self.assertEqual(ch_y, "c1")
        self.assertIn("적어주세요", rep_y)

        # Dedicated channel_id accepts natural messages directly without @mention
        dc.allowed_channel_id = "dedicated-ch"
        ch_d, _ = dc.handle_message_event({
            "guild_id": "g1", "channel_id": "dedicated-ch", "author": {"id": "42"}, "content": "찬물샤워 완료"
        })
        self.assertEqual(ch_d, "dedicated-ch")
        self.assertEqual(self.db.get_checks_for_date(datetime.date.today().isoformat()).get(7, {}).get("status"), 1)

        # Real loopback TCP RFC 6455 WebSocket handshake + PING/PONG + HELLO/IDENTIFY + MESSAGE_CREATE test
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        ws_port = srv.getsockname()[1]
        server_seen = {}

        def _send_srv_frame(conn, opcode, payload_bytes):
            ln = len(payload_bytes)
            hdr = bytearray([0x80 | opcode])
            if ln < 126:
                hdr.append(ln)
            elif ln <= 65535:
                hdr.append(126)
                hdr.extend(struct.pack("!H", ln))
            conn.sendall(bytes(hdr) + payload_bytes)

        def _recv_cli_frame(conn):
            def _ex(n):
                b = bytearray()
                while len(b) < n:
                    c = conn.recv(n - len(b))
                    if not c:
                        raise EOFError()
                    b.extend(c)
                return bytes(b)
            b1, b2 = _ex(2)
            op = b1 & 0x0F
            masked = bool(b2 & 0x80)
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", _ex(2))[0]
            mask = _ex(4) if masked else b"\x00\x00\x00\x00"
            pl = _ex(ln)
            if masked:
                pl = bytes(v ^ mask[i & 3] for i, v in enumerate(pl))
            return op, pl

        def _ws_server_worker():
            conn, _ = srv.accept()
            conn.settimeout(5.0)
            try:
                raw_req = conn.recv(4096).decode("latin-1")
                key_line = [ln for ln in raw_req.splitlines() if ln.lower().startswith("sec-websocket-key:")][0]
                cli_key = key_line.split(":", 1)[1].strip()
                acc = base64.b64encode(hashlib.sha1((cli_key + _MinimalWebSocketClient.WS_MAGIC.decode()).encode()).digest()).decode()
                conn.sendall((
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {acc}\r\n\r\n"
                ).encode("latin-1"))

                # Send HELLO immediately after 101
                _send_srv_frame(conn, 0x1, json.dumps({"op": 10, "d": {"heartbeat_interval": 30000}}).encode())
                # Expect HB + IDENTIFY from client
                frames = []
                for _ in range(2):
                    frames.append(_recv_cli_frame(conn))
                server_seen["ident"] = [json.loads(pl.decode()) for op, pl in frames if op == 0x1]

                # Send PING and verify client echoes PONG
                _send_srv_frame(conn, 0x9, b"ping-check")
                pong_op, pong_pl = _recv_cli_frame(conn)
                server_seen["pong"] = (pong_op, pong_pl)

                # Send READY + DM MESSAGE_CREATE
                _send_srv_frame(conn, 0x1, json.dumps({"op": 0, "s": 1, "t": "READY", "d": {"user": {"id": "888", "username": "LoopBot"}}}).encode())
                _send_srv_frame(conn, 0x1, json.dumps({
                    "op": 0, "s": 2, "t": "MESSAGE_CREATE",
                    "d": {"author": {"id": "42"}, "channel_id": "dm-ws", "content": "감사일기 작성 완료"}
                }).encode())
                time.sleep(0.25)
                _send_srv_frame(conn, 0x8, struct.pack("!H", 1000))
            finally:
                conn.close()
                srv.close()

        t_srv = threading.Thread(target=_ws_server_worker, daemon=True)
        t_srv.start()

        sent_replies = []
        dc_ws = DiscordBotRunner("dc-tok", self.db, self.engine, allowed_user_id="42")
        dc_ws._running = True
        with patch.object(dc_ws, "_get_gateway_url", return_value=f"ws://127.0.0.1:{ws_port}/?v=10&encoding=json"), \
             patch.object(dc_ws, "_send_reply", side_effect=lambda cid, txt: sent_replies.append((cid, txt))):
            dc_ws._connect_and_listen()
        t_srv.join(timeout=3)

        self.assertEqual(server_seen.get("pong"), (0xA, b"ping-check"))
        ident_ops = {p["op"]: p for p in server_seen.get("ident", [])}
        self.assertIn(2, ident_ops)
        self.assertEqual(ident_ops[2]["d"]["intents"], DiscordBotRunner.INTENTS_FULL)
        self.assertTrue(len(sent_replies) == 1 and sent_replies[0][0] == "dm-ws")
        self.assertEqual(self.db.get_checks_for_date(datetime.date.today().isoformat()).get(15, {}).get("status"), 1)


class TestFloatingWidgetUIRegression(unittest.TestCase):
    """5. 플로팅 위젯 레이아웃, 고급 모드, 팝업 창 회귀 테스트"""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.db = DatabaseManager(db_path=self.tmp / "life_os.db")
        self.xlsx = self.tmp / "Life_OS_Successful_Habits.xlsx"
        self.db.set_setting("excel_path", str(self.xlsx))
        self.db.set_setting("sound_enabled", "false")
        self.db.set_setting("toast_enabled", "false")
        self.engine = AssistantEngine(self.db)
        self.root = tk.Tk()
        self.widget = FloatingAssistantWidget(self.root, self.db, self.engine)
        self.root.update()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        self._td.cleanup()

    def test_widget_modes_popups_and_input_visibility(self):
        # Navigate dates
        self.widget.navigate_date(-1)
        self.widget.go_to_today()
        self.root.update()

        # Long coaching message never pushes entry_checkin offscreen
        self.widget.lbl_nudge_text.config(text="긴 코칭 메시지 테스트 " * 15)
        self.widget._adjust_window_height()
        self.root.update()
        rel_bottom = self.widget.entry_checkin.winfo_rooty() - self.root.winfo_rooty() + self.widget.entry_checkin.winfo_height()
        self.assertLessEqual(rel_bottom, self.root.winfo_height())

        # Bogus natural check-in does not mark any habits
        before_cnt = len(self.db.get_checks_for_date(datetime.date.today().isoformat()))
        self.widget.entry_checkin.delete(0, tk.END)
        self.widget.entry_checkin.insert(0, "dk")
        self.widget.submit_natural_checkin()
        self.root.update()
        after_cnt = len(self.db.get_checks_for_date(datetime.date.today().isoformat()))
        self.assertEqual(before_cnt, after_cnt)

        # Custom count=8 & shuffle & all_scroll 35 mode
        self.db.set_setting("quick_habit_limit", "8")
        self.widget.shuffle_quick_habits()
        self.root.update()
        self.assertEqual(len(self.widget.custom_habit_ids), 8)

        self.db.set_setting("quick_view_mode", "all_scroll")
        self.widget._populate_quick_habits()
        self.root.update()
        self.assertIsNotNone(self.widget._quick_canvas)

        # Duplicate window protection on 35-list, keyword help, bot settings
        self.widget.open_full_checklist_window()
        win1 = self.widget._full_checklist_win
        self.widget.open_full_checklist_window()
        self.assertIs(win1, self.widget._full_checklist_win)
        win1.destroy()

        self.widget.open_keyword_help_dialog()
        self.assertTrue(self.widget._keyword_help_win.winfo_exists())
        self.widget._keyword_help_win.destroy()

        # Unified Growth Graph icon + Modern Minimal Theme & Lucide Stock checks
        ico_p, png_p = get_app_icon_paths()
        self.assertTrue(ico_p.is_file() and png_p.is_file())
        tray_img = create_tray_icon_image()
        self.assertEqual(tray_img.size, (64, 64))
        self.assertTrue(hasattr(self.widget, "_app_icon_photo"))
        self.assertEqual(THEME["bg"], "#09090B")
        self.assertEqual(self.widget.cget_bg() if hasattr(self.widget, "cget_bg") else self.widget.c_bg, "#09090B")
        lucide_svgs = list(get_lucide_dir().glob("*.svg"))
        self.assertGreaterEqual(len(lucide_svgs), 25)
        self.assertTrue((get_lucide_dir() / "LICENSE").is_file())
        rendered_ico = render_lucide_icon("trending-up", size=24, color=THEME["green"])
        self.assertEqual(rendered_ico.size, (24, 24))

        self.widget.open_bot_settings_dialog()
        bot_win = self.widget._bot_settings_win
        self.assertTrue(bot_win.winfo_exists())
        self.root.update()
        cards = bot_win._bot_cards
        self.assertEqual(set(cards.keys()), {"telegram", "discord", "webhook"})
        for card in cards.values():
            self.assertEqual(card.cget("highlightbackground"), THEME["border"])
        self.assertLess(cards["telegram"].winfo_y(), cards["discord"].winfo_y())
        self.assertLess(cards["discord"].winfo_y(), cards["webhook"].winfo_y())
        bot_win.destroy()

        # Opacity horizontal slider live preview, cancel revert, and persist
        set_win = self.widget.open_settings_dialog()
        self.root.update()
        self.assertEqual(str(set_win._scale_opacity.cget("orient")), "horizontal")
        set_win._scale_opacity.set(55)
        self.root.update()
        self.assertEqual(set_win._lbl_opacity_val.cget("text"), "55%")
        self.assertAlmostEqual(float(self.root.attributes("-alpha")), 0.55, places=2)
        set_win._cancel_settings()
        self.root.update()
        self.assertAlmostEqual(float(self.root.attributes("-alpha")), 0.94, places=2)

        set_win2 = self.widget.open_settings_dialog()
        self.root.update()
        set_win2._scale_opacity.set(72)
        self.root.update()
        with patch("floating_widget.messagebox.showinfo"):
            set_win2._save_settings()
        self.root.update()
        self.assertEqual(float(self.db.get_setting("opacity")), 0.72)
        self.assertAlmostEqual(float(self.root.attributes("-alpha")), 0.72, places=2)

    def test_relative_date_buttons_and_time_aware_nudge(self):
        # 1) Relative date button labels adapt accurately when navigating away from today
        self.assertEqual(format_date_nav_labels(0, "ko"), ("◀ 어제", "오늘", "내일 ▶"))
        self.assertEqual(format_date_nav_labels(-1, "ko"), ("◀ 전날", "오늘", "다음날 ▶"))
        self.assertEqual(format_date_nav_labels(2, "ko"), ("◀ 전날", "오늘", "다음날 ▶"))
        self.assertEqual(format_date_nav_labels(0, "ja"), ("◀ 昨日", "今日", "明日 ▶"))
        self.assertEqual(format_date_nav_labels(-3, "ja"), ("◀ 前日", "今日", "翌日 ▶"))
        self.assertEqual(format_date_nav_labels(0, "zh"), ("◀ 昨天", "今天", "明天 ▶"))
        self.assertEqual(format_date_nav_labels(1, "zh"), ("◀ 前一天", "今天", "后一天 ▶"))

        self.assertEqual(self.widget.btn_prev.cget("text"), "◀ 어제")
        self.assertEqual(self.widget.btn_next.cget("text"), "내일 ▶")

        self.widget.navigate_date(-1)
        self.root.update()
        self.assertEqual(self.widget.btn_prev.cget("text"), "◀ 전날")
        self.assertEqual(self.widget.btn_next.cget("text"), "다음날 ▶")

        self.widget.navigate_date(-2)
        self.root.update()
        self.assertEqual(self.widget.btn_prev.cget("text"), "◀ 전날")
        self.assertEqual(self.widget.btn_next.cget("text"), "다음날 ▶")

        self.widget.go_to_today()
        self.root.update()
        self.assertEqual(self.widget.btn_prev.cget("text"), "◀ 어제")
        self.assertEqual(self.widget.btn_next.cget("text"), "내일 ▶")

        self.widget.navigate_date(1)
        self.root.update()
        self.assertEqual(self.widget.btn_prev.cget("text"), "◀ 전날")
        self.assertEqual(self.widget.btn_next.cget("text"), "다음날 ▶")

        self.widget.go_to_today()
        self.root.update()

        # 2) Time-of-day suitability rules prevent dawn/morning/evening mismatches
        today_str = datetime.date.today().isoformat()
        for hr in (0, 2, 3):
            picked_ids = {self.engine.get_smart_nudge(today_str, now_hour=hr)["habit_id"] for _ in range(50)}
            # Dawn 00..03 never nudges morning, cold-shower, dawn-wake, or evening/bedtime habits
            self.assertTrue(picked_ids.isdisjoint({5, 6, 7, 8, 9, 15, 16, 33, 34}), f"Unexpected IDs at {hr}: {picked_ids}")

        picked_4am = {self.engine.get_smart_nudge(today_str, now_hour=4)["habit_id"] for _ in range(60)}
        self.assertTrue(picked_4am.isdisjoint({5, 6, 7, 8, 9, 15, 33, 34}), f"Unexpected evening/day IDs at 4am: {picked_4am}")

        picked_9am = {self.engine.get_smart_nudge(today_str, now_hour=9)["habit_id"] for _ in range(60)}
        self.assertTrue(picked_9am.isdisjoint({8, 9, 15, 34}), f"Unexpected evening/bed IDs at 9am: {picked_9am}")

        picked_2pm = {self.engine.get_smart_nudge(today_str, now_hour=14)["habit_id"] for _ in range(60)}
        self.assertTrue(picked_2pm.isdisjoint({5, 6, 8, 9, 15, 16, 33, 34}), f"Unexpected time-locked IDs at 2pm: {picked_2pm}")
        self.assertGreaterEqual(len(picked_2pm), 8, "Should maintain random variety across timeless habits")

        picked_9pm = {self.engine.get_smart_nudge(today_str, now_hour=21)["habit_id"] for _ in range(60)}
        self.assertTrue(picked_9pm.isdisjoint({5, 6, 16}), f"Unexpected dawn/morning IDs at 9pm: {picked_9pm}")

        # 3) If ONLY out-of-window habits remain uncompleted (e.g. only bedtime at 3 AM), report window_done safely
        for hid in range(1, 36):
            if hid not in {8, 9, 15, 34}:
                self.db.toggle_check(today_str, hid, status=1)
        res_dawn_only_bed = self.engine.get_smart_nudge(today_str, now_hour=3)
        self.assertIsNone(res_dawn_only_bed["habit_id"])
        self.assertTrue(res_dawn_only_bed["all_done"])
        self.assertTrue(res_dawn_only_bed.get("window_done"))
        self.assertTrue(all(is_habit_suitable_for_hour(hid, 21) for hid in (8, 9, 15)))
        self.assertFalse(any(is_habit_suitable_for_hour(hid, 3) for hid in (8, 9, 15, 34)))


    def test_widget_left_on_today_follows_midnight(self):
        self.db.set_setting("auto_sync_excel", "false")
        day1 = datetime.date.today()
        day2, day3 = (day1 + datetime.timedelta(days=i) for i in (1, 2))
        with fake_today(day1) as clock:
            clock.now = day2
            self.widget._poll_remote_sync()
            self.assertEqual(self.widget.current_date, day2)
            self.assertEqual(self.widget.lbl_date.cget("text"), format_date_banner(day2, 0, self.db.get_language()))
            self.widget.toggle_habit(5)
            self.assertEqual(self.db.get_checks_for_date(day1.isoformat()), {})
            self.assertEqual(self.db.get_checks_for_date(day2.isoformat())[5]["status"], 1)

            clock.now = day3
            self.widget.show_window()
            self.assertEqual(self.widget.current_date, day3)

            clock.now = day3 + datetime.timedelta(days=1)
            with patch.object(self.engine, "get_smart_nudge", wraps=self.engine.get_smart_nudge) as nudge:
                self.widget._on_periodic_nudge_timer()
            self.assertEqual(nudge.call_args.args[0], clock.now.isoformat())

            # A day the user went to stays; only its label changes.
            self.widget.navigate_date(-1)
            clock.now = day3 + datetime.timedelta(days=2)
            self.widget._poll_remote_sync()
            self.assertEqual(self.widget.current_date, day3)
            self.assertEqual(self.widget.lbl_date.cget("text"), format_date_banner(day3, -2, self.db.get_language()))

    def test_running_widget_puts_the_new_week_into_the_sheet(self):
        today = datetime.date.today()
        self.db.toggle_check(today.isoformat(), 7, status=1)
        self.assertTrue(self.db.sync_to_excel()[0])
        self.assertFalse(self.db.sheet_is_of_a_past_week())
        monday = today + datetime.timedelta(days=7 - today.weekday())
        with fake_today(monday):
            with patch("openpyxl.Workbook.save", side_effect=PermissionError("locked")) as save:
                self.widget._poll_remote_sync()
                self.widget._poll_remote_sync()  # not again at once
            self.assertEqual(save.call_count, 1)
            self.assertTrue(self.db.sheet_is_of_a_past_week())
            self.widget._next_week_sheet_try = 0.0
            self.widget._poll_remote_sync()
            self.assertFalse(self.db.sheet_is_of_a_past_week())
        wb = openpyxl.load_workbook(self.xlsx)
        ws = DatabaseManager._find_sheet(wb, "tracker")
        self.assertIn(monday.isoformat(), ws["B3"].value)
        self.assertNotEqual(ws.cell(row=11, column=4 + today.weekday()).value, 1)
        wb.close()
        self.assertEqual(self.db.get_checks_for_date(today.isoformat())[7]["status"], 1)

    def test_checklist_window_writes_to_the_day_it_shows(self):
        self.db.set_setting("auto_sync_excel", "false")
        today = datetime.date.today().isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.db.toggle_check(yesterday, 6, status=1)
        self.widget.open_full_checklist_window()
        win = self.widget._full_checklist_win
        self.widget.btn_prev.invoke()
        self.root.update()

        def walk(w):
            yield w
            for c in w.winfo_children():
                yield from walk(c)

        titles = [w for w in walk(win) if w.winfo_class() == "Label"]
        for hid in (5, 6):
            title = next(w for w in titles if str(w.cget("text")).startswith(f"No.{hid} "))
            button = next(w for w in title.master.master.winfo_children() if w.winfo_class() == "Button")
            button.invoke()
            self.assertIn(tr("chk_done", self.db.get_language()), button.cget("text"))
        done = lambda d: {h for h, v in self.db.get_checks_for_date(d).items() if v["status"] == 1}  # noqa: E731
        self.assertEqual(done(today), {5, 6})
        self.assertEqual(done(yesterday), {6})
        header = tr("full_header", self.db.get_language(), date=today, done=2)
        self.assertIn(header, [w.cget("text") for w in titles])
        win.destroy()


class TestBuiltExecutableLive(unittest.TestCase):
    """6. 빌드된 dist/LifeOS_Assistant_v2.exe 실전 프로세스 기동 및 HTTP/DB/엑셀 E2E 테스트"""

    def test_compiled_exe_live_startup_and_checkin(self):
        exe_path = PROJECT_ROOT / "dist" / "LifeOS_Assistant_v2.exe"
        self.assertTrue(exe_path.is_file(), f"Executable missing: {exe_path}")

        port = find_free_port()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "life_os.db"
            db = DatabaseManager(db_path=db_path)
            db.set_setting("webhook_enabled", "true")
            db.set_setting("webhook_host", "127.0.0.1")
            db.set_setting("webhook_port", str(port))
            db.set_setting("webhook_token", "regression-token")
            auth = {"Authorization": "Bearer regression-token"}
            db.set_setting("sound_enabled", "false")
            db.set_setting("toast_enabled", "false")
            db.set_setting("telegram_enabled", "false")

            env = os.environ.copy()
            env["LIFE_OS_DATA_DIR"] = str(tmp)

            proc = subprocess.Popen([str(exe_path)], env=env)
            try:
                stats_ok = False
                for _ in range(30):
                    if proc.poll() is not None:
                        self.fail(f"Built exe exited unexpectedly with code {proc.returncode}")
                    try:
                        r = requests.get(f"http://127.0.0.1:{port}/stats", headers=auth, timeout=1)
                        if r.status_code == 200:
                            stats_ok = True
                            break
                    except Exception:
                        time.sleep(0.5)

                self.assertTrue(stats_ok, "Built exe built-in webhook did not become ready within 15s")

                # Execute real POST /checkin against the running .exe
                r_post = requests.post(
                    f"http://127.0.0.1:{port}/checkin",
                    json={"message": "아침 햇빛 15분 보고 90분 딥워크 완료!", "channel": "EXE Probe"},
                    headers=auth,
                    timeout=8
                )
                self.assertEqual(r_post.status_code, 200)
                data = r_post.json()["data"]
                self.assertTrue({2, 6}.issubset(set(data["matched_ids"])))
                self.assertTrue(data["excel_synced"])

                # Verify exe created and updated isolated Excel & SQLite inside tmp
                xlsx_out = tmp / "Life_OS_Successful_Habits.xlsx"
                self.assertTrue(xlsx_out.is_file())
                today_str = datetime.date.today().isoformat()
                col_idx = 4 + datetime.date.today().weekday()
                wb = openpyxl.load_workbook(xlsx_out, read_only=True)
                try:
                    ws = wb["📅 일일트래커"]
                    self.assertEqual(ws.cell(row=2 + 4, column=col_idx).value, 1)
                    self.assertEqual(ws.cell(row=6 + 4, column=col_idx).value, 1)
                finally:
                    wb.close()

                verify_db = DatabaseManager(db_path=db_path)
                chk = verify_db.get_checks_for_date(today_str)
                self.assertEqual(chk[2]["status"], 1)
                self.assertEqual(chk[6]["status"], 1)
            finally:
                if sys.platform.startswith("win"):
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                else:
                    proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                    proc.wait(timeout=3)
                time.sleep(0.3)

    def test_privacy_gitignore_and_no_secrets_in_repo_or_exe(self):
        gitignore_txt = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        for req_entry in ("life_os.db", "*.xlsx", ".env", "!.env.example", "*.spec", "build/", "dist/"):
            self.assertIn(req_entry, gitignore_txt, f"Missing .gitignore rule: {req_entry}")

        secret_patterns = {
            "private_lan_ip": re.compile(r"\b192\.168\.\d+\.\d+\b"),
            "tg_token": re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{25,}\b"),
            "openai_key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
            "xai_key": re.compile(r"\bxai-[A-Za-z0-9_-]{20,}\b"),
            "gemini_key": re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
            "discord_snowflake": re.compile(r"\b\d{17,20}\b"),
        }
        for p in PROJECT_ROOT.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in (".py", ".md", ".txt", ".example"):
                continue
            # .venv / venv: third-party packages installed for a local build are not this repository's files
            if any(part in p.parts for part in (".git", "__pycache__", "build", "dist", ".venv", "venv")):
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            for label, pat in secret_patterns.items():
                self.assertIsNone(pat.search(txt), f"Unexpected {label} leak in {p.name}")

        exe_path = PROJECT_ROOT / "dist" / "LifeOS_Assistant_v2.exe"
        if exe_path.is_file():
            self.assertEqual(verify_clean_exe_bundle(exe_path), [])


def _read_pe_version_strings(exe_path: Path) -> dict:
    """Read ProductName & FileDescription from Windows PE Version Resource via version.dll."""
    if not sys.platform.startswith("win"):
        return {}
    import ctypes
    from ctypes import wintypes

    version_dll = ctypes.WinDLL("version")
    path_str = str(exe_path)
    handle = wintypes.DWORD(0)
    size = version_dll.GetFileVersionInfoSizeW(path_str, ctypes.byref(handle))
    if not size:
        return {}
    buf = ctypes.create_string_buffer(size)
    if not version_dll.GetFileVersionInfoW(path_str, 0, size, buf):
        return {}

    trans_ptr = ctypes.c_void_p()
    trans_len = wintypes.UINT(0)
    if not version_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(trans_ptr), ctypes.byref(trans_len)):
        return {}
    if trans_len.value < 4:
        return {}
    arr = ctypes.cast(trans_ptr, ctypes.POINTER(wintypes.WORD))
    lang_hex = f"{arr[0]:04X}{arr[1]:04X}"

    out = {}
    for field in ("ProductName", "FileDescription", "OriginalFilename"):
        val_ptr = ctypes.c_void_p()
        val_len = wintypes.UINT(0)
        sub_block = f"\\StringFileInfo\\{lang_hex}\\{field}"
        if version_dll.VerQueryValueW(buf, sub_block, ctypes.byref(val_ptr), ctypes.byref(val_len)) and val_ptr.value:
            out[field] = ctypes.wstring_at(val_ptr.value)
    return out


class TestMultilingualAndLocaleSandbox(unittest.TestCase):
    """7. 4개 국어(ko/en/ja/zh) 다국어, 시스템 언어 샌드박스 시뮬레이션 및 빌드 앱 이름 회귀 테스트"""

    def test_os_locale_detection_and_fallbacks(self):
        env_cases = [
            ({"LANG": "ko_KR.UTF-8"}, "ko", "Life OS 습관 비서"),
            ({"LANG": "en_US.UTF-8"}, "en", "Life OS Habit Assistant"),
            ({"LC_ALL": "ja_JP.UTF-8"}, "ja", "Life OS 習慣アシスタント"),
            ({"LANG": "zh_CN.UTF-8"}, "zh", "Life OS 习惯助手"),
            ({"LANGUAGE": "zh_TW:en_US"}, "zh", "Life OS 习惯助手"),
            ({"LANG": "fr_FR.UTF-8"}, "en", "Life OS Habit Assistant"),
        ]
        for env_patch, expected_lang, expected_app in env_cases:
            clean_base = {k: "" for k in ("LIFE_OS_LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")}
            clean_base.update(env_patch)
            with patch.dict(os.environ, clean_base, clear=False):
                det = detect_system_language()
                self.assertEqual(det, expected_lang)
                self.assertEqual(get_app_name(det), expected_app)
                self.assertEqual(resolve_language("auto"), expected_lang)
                self.assertEqual(resolve_language("ja"), "ja")

        if sys.platform.startswith("win"):
            clean_env = {k: "" for k in ("LIFE_OS_LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")}
            with patch.dict(os.environ, clean_env, clear=False):
                for lcid, expected in ((0x0412, "ko"), (0x0409, "en"), (0x0411, "ja"), (0x0804, "zh"), (0x040C, "en")):
                    with patch("i18n.ctypes.windll.kernel32.GetUserDefaultUILanguage", return_value=lcid):
                        self.assertEqual(detect_system_language(), expected)

    def test_all_4_languages_35_habits_and_false_positive_guard(self):
        noise_inputs = [
            "dk", "asdf", "", "   ",
            "hello world how are you",
            "why did it rain today?",
            "오늘 점심 뭐 먹지",
            "いい天気ですね",
            "今天天气真好",
        ]
        for lang in ("ko", "en", "ja", "zh"):
            cat = get_habits_catalog(lang)
            self.assertEqual([h["id"] for h in cat], list(range(1, 36)))
            nlp = LocalHabitNLP(lang=lang)
            for h in cat:
                for kw in h["keywords"]:
                    matched, msg = nlp.analyze_checkin(f"Practiced {kw}", lang=lang)
                    self.assertIn(h["id"], matched, f"[{lang}] Habit {h['id']} missed keyword '{kw}'")
                    self.assertTrue(bool(msg.strip()))

            for noise in noise_inputs:
                if lang == "ko" and "why" in noise:
                    continue
                matched, _ = nlp.analyze_checkin(noise, lang=lang)
                self.assertEqual(matched, [], f"[{lang}] Noise '{noise}' falsely matched {matched}")

        # Cross-language check-in support while UI language differs
        en_ids, _ = LocalHabitNLP(lang="en").analyze_checkin("찬물샤워와 90분 딥워크 완료", lang="en")
        self.assertTrue({2, 7}.issubset(set(en_ids)))
        ko_ids, _ = LocalHabitNLP(lang="ko").analyze_checkin("15m morning sunlight and cold shower", lang="ko")
        self.assertTrue({6, 7}.issubset(set(ko_ids)))

    def test_excel_multilingual_generation_and_cross_language_sync(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for lang in ("ko", "en", "ja", "zh"):
                xlsx = tmp / f"Life_OS_{lang}.xlsx"
                build_life_os_workbook(str(xlsx), lang=lang)
                wb = openpyxl.load_workbook(xlsx, data_only=False)
                try:
                    expected_tabs = [
                        SHEET_TITLES[lang]["dashboard"],
                        SHEET_TITLES[lang]["db"],
                        SHEET_TITLES[lang]["tracker"],
                        SHEET_TITLES[lang]["review"],
                        SHEET_TITLES[lang]["log"],
                    ]
                    self.assertEqual(wb.sheetnames, expected_tabs)
                    formula_cnt = 0
                    for sname in wb.sheetnames:
                        for row in wb[sname].iter_rows(values_only=True):
                            for val in row:
                                if isinstance(val, str):
                                    for err in ("#DIV/0!", "#REF!", "#NAME?", "#VALUE!", "#N/A", "#NUM!"):
                                        self.assertNotIn(err, val)
                                    if val.startswith("="):
                                        formula_cnt += 1
                    self.assertGreaterEqual(formula_cnt, 90)
                    # Brand-new starter workbooks must have ZERO pre-checked cells or phantom sample logs
                    ws_tr = wb[SHEET_TITLES[lang]["tracker"]]
                    for r in range(5, 40):
                        for c in range(4, 11):
                            self.assertIn(ws_tr.cell(r, c).value, (None, ""), f"[{lang}] Unexpected pre-check at R{r}C{c}")
                    ws_lg = wb[SHEET_TITLES[lang]["log"]]
                    self.assertLessEqual(ws_lg.max_row, 4)
                finally:
                    wb.close()

            # Cross-language bidirectional sync: English UI <-> Japanese Excel workbook
            ja_xlsx = tmp / "Life_OS_ja.xlsx"
            db = DatabaseManager(db_path=tmp / "cross.db")
            db.set_setting("language", "en")
            db.set_setting("excel_path", str(ja_xlsx))
            today = datetime.date.today()
            today_str = today.isoformat()
            col_idx = 4 + today.weekday()

            db.toggle_check(today_str, 6, status=1)
            ok, msg = db.sync_to_excel()
            self.assertTrue(ok, msg)
            self.assertIn("Bidirectional Excel sync complete", msg)
            self.assertEqual(db.get_checks_for_date((today - datetime.timedelta(days=1)).isoformat()), {})
            self.assertEqual(db.get_checks_for_date((today - datetime.timedelta(days=2)).isoformat()), {})

            time.sleep(0.12)
            wb = openpyxl.load_workbook(ja_xlsx)
            ws_tr = wb[SHEET_TITLES["ja"]["tracker"]]
            ws_tr.cell(row=15 + 4, column=col_idx, value="✓")
            wb.save(ja_xlsx)
            wb.close()

            ok2, _ = db.sync_to_excel()
            self.assertTrue(ok2)
            checks = db.get_checks_for_date(today_str)
            self.assertEqual(checks.get(6, {}).get("status"), 1)
            self.assertEqual(checks.get(15, {}).get("status"), 1)

    def test_sandbox_cli_telegram_bridge_under_simulated_locales(self):
        # Test CLI subprocess in simulated English & Japanese OS environments inside sandbox
        for env_lang, exp_lang, checkin_txt, expected_hid in (
            ("en_US.UTF-8", "en", "cold shower and deep work 90 min done", 7),
            ("ja_JP.UTF-8", "ja", "朝日15分と冷水シャワー完了", 6),
            ("zh_CN.UTF-8", "zh", "晒太阳15分钟 洗冷水澡完成", 6),
        ):
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                env = os.environ.copy()
                env["LIFE_OS_DATA_DIR"] = str(tmp)
                env["LANG"] = env_lang
                env["LC_ALL"] = env_lang
                res = subprocess.run(
                    [sys.executable, str(PROJECT_ROOT / "ai_secretary.py"), "--checkin", checkin_txt],
                    env=env, capture_output=True, text=True, encoding="utf-8"
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                today_str = datetime.date.today().isoformat()
                db = DatabaseManager(db_path=tmp / "life_os.db")
                self.assertEqual(db.get_checks_for_date(today_str).get(expected_hid, {}).get("status"), 1)
                xlsx = tmp / "Life_OS_Successful_Habits.xlsx"
                self.assertTrue(xlsx.is_file())
                wb = openpyxl.load_workbook(xlsx, read_only=True)
                try:
                    self.assertEqual(wb.sheetnames[0], SHEET_TITLES[exp_lang]["dashboard"])
                finally:
                    wb.close()

        # Test TelegramBotRunner & BotBridgeServer in English / Japanese / Chinese settings
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db = DatabaseManager(db_path=tmp / "bot_i18n.db")
            engine = AssistantEngine(db)
            tg = TelegramBotRunner("123:ABC", db, engine)

            db.set_setting("language", "en")
            engine.refresh_language()
            self.assertIn("Welcome to Life OS Habit Assistant", tg.handle_text_message("/start"))
            self.assertIn("Please include", tg.handle_text_message("/yesterday"))
            self.assertIn("Deep Work Block", tg.handle_text_message("90 min deep work done"))

            db.set_setting("language", "ja")
            engine.refresh_language()
            self.assertIn("ようこそ！Life OS 習慣アシスタント", tg.handle_text_message("/start"))
            self.assertIn("昨日の日付", tg.handle_text_message("/昨日"))
            y_str = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
            tg.handle_text_message("/昨日 感謝日記完了")
            self.assertEqual(db.get_checks_for_date(y_str).get(15, {}).get("status"), 1)

            bridge = BotBridgeServer(db, engine, host="127.0.0.1", port=0)
            ok, _ = bridge.start()
            self.assertTrue(ok)
            try:
                base = f"http://127.0.0.1:{bridge.port}"
                auth = {"Authorization": f"Bearer {bridge.token}"}
                st = requests.get(f"{base}/stats", headers=auth, timeout=5).json()
                self.assertEqual(st["language"], "ja")
                hb = requests.get(f"{base}/habits", headers=auth, timeout=5).json()
                self.assertEqual(hb["language"], "ja")
                self.assertEqual(hb["count"], 35)
            finally:
                bridge.stop()

    def test_widget_live_language_switch_and_tray(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db = DatabaseManager(db_path=tmp / "ui_i18n.db")
            db.set_setting("language", "en")
            db.set_setting("sound_enabled", "false")
            db.set_setting("toast_enabled", "false")
            db.set_setting("excel_path", str(tmp / "Life_OS_Successful_Habits.xlsx"))
            engine = AssistantEngine(db)

            tray_updates = []
            tray = SystemTrayManager(lang_getter=db.get_language)
            tray.update_language("en")  # Safe no-op before icon.run

            root = tk.Tk()
            widget = FloatingAssistantWidget(
                root, db, engine,
                on_language_changed=lambda nl: (tray_updates.append(nl), tray.update_language(nl))
            )
            try:
                root.update()
                self.assertEqual(root.title(), "Life OS Habit Assistant")
                self.assertEqual(widget.btn_done.cget("text"), tr("btn_done", "en"))

                # Settings dialog includes language dropdown
                set_win = widget.open_settings_dialog()
                self.assertIn("auto", [c for c, _ in set_win._lang_options])
                set_win.destroy()

                # Bot settings warning in English
                widget.open_bot_settings_dialog()
                self.assertTrue(widget._bot_settings_win.winfo_exists())
                widget._bot_settings_win.destroy()

                # Hot-switch live to Japanese
                db.set_setting("language", "ja")
                widget.apply_language_change()
                root.update()
                self.assertEqual(root.title(), "Life OS 習慣アシスタント")
                self.assertEqual(widget.btn_done.cget("text"), tr("btn_done", "ja"))
                self.assertIn("ja", tray_updates)

                # Hot-switch live to Chinese
                db.set_setting("language", "zh")
                widget.apply_language_change()
                root.update()
                self.assertEqual(root.title(), "Life OS 习惯助手")
                self.assertEqual(widget.btn_done.cget("text"), tr("btn_done", "zh"))
            finally:
                root.destroy()

    def test_build_exe_localized_version_metadata_and_sandbox_exe_locales(self):
        # 1. Verify PE VSVersionInfo file generator produces valid metadata for all 4 languages
        with tempfile.TemporaryDirectory() as td:
            from PyInstaller.utils.win32 import versioninfo
            for lang in ("ko", "en", "ja", "zh"):
                vfile = generate_version_info_file(Path(td) / f"ver_{lang}.txt", lang)
                txt = vfile.read_text(encoding="utf-8")
                self.assertIn(get_app_name(lang), txt)
                if sys.platform.startswith("win"):
                    parsed = eval(txt, {
                        "VSVersionInfo": versioninfo.VSVersionInfo,
                        "FixedFileInfo": versioninfo.FixedFileInfo,
                        "StringFileInfo": versioninfo.StringFileInfo,
                        "StringTable": versioninfo.StringTable,
                        "StringStruct": versioninfo.StringStruct,
                        "VarFileInfo": versioninfo.VarFileInfo,
                        "VarStruct": versioninfo.VarStruct,
                    })
                    self.assertIsNotNone(parsed)

        exe_path = PROJECT_ROOT / "dist" / "LifeOS_Assistant_v2.exe"
        self.assertTrue(exe_path.is_file(), f"Executable missing: {exe_path}")

        # 2. Verify compiled EXE PE ProductName matches host build system language
        if sys.platform.startswith("win"):
            clean_env = {k: "" for k in ("LIFE_OS_LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")}
            with patch.dict(os.environ, clean_env, clear=False):
                host_lang = detect_system_language()
            pe_meta = _read_pe_version_strings(exe_path)
            self.assertEqual(pe_meta.get("ProductName"), get_app_name(host_lang))
            self.assertEqual(pe_meta.get("OriginalFilename"), "LifeOS_Assistant_v2.exe")

        # 3. Boot compiled .exe inside sandbox under simulated English & Japanese system locales
        for env_lang, exp_lang, exp_persona, checkin_msg, exp_hid in (
            ("en_US.UTF-8", "en", "Dr. Andrew Huberman", "15m morning sunlight and cold shower", 6),
            ("ja_JP.UTF-8", "ja", "アンドリュー・フーバーマン博士", "朝日15分と冷水シャワー完了", 7),
        ):
            port = find_free_port()
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                db = DatabaseManager(db_path=tmp / "life_os.db")
                db.set_setting("language", "auto")
                db.set_setting("webhook_enabled", "true")
                db.set_setting("webhook_host", "127.0.0.1")
                db.set_setting("webhook_port", str(port))
                db.set_setting("webhook_token", "regression-token")
                auth = {"Authorization": "Bearer regression-token"}
                db.set_setting("sound_enabled", "false")
                db.set_setting("toast_enabled", "false")
                db.set_setting("telegram_enabled", "false")

                env = os.environ.copy()
                env["LIFE_OS_DATA_DIR"] = str(tmp)
                env["LANG"] = env_lang
                env["LC_ALL"] = env_lang

                proc = subprocess.Popen([str(exe_path)], env=env)
                try:
                    ready = False
                    for _ in range(30):
                        if proc.poll() is not None:
                            self.fail(f"EXE exited early ({env_lang}) code={proc.returncode}")
                        try:
                            r = requests.get(f"http://127.0.0.1:{port}/stats", headers=auth, timeout=1)
                            if r.status_code == 200:
                                ready = True
                                self.assertEqual(r.json().get("language"), exp_lang)
                                self.assertEqual(r.json().get("persona"), exp_persona)
                                break
                        except Exception:
                            time.sleep(0.5)
                    self.assertTrue(ready, f"EXE webhook timeout in {env_lang}")

                    r_post = requests.post(
                        f"http://127.0.0.1:{port}/checkin",
                        json={"message": checkin_msg, "channel": f"Sandbox-{exp_lang}"},
                        headers=auth,
                        timeout=8,
                    )
                    self.assertEqual(r_post.status_code, 200)
                    self.assertIn(exp_hid, r_post.json()["data"]["matched_ids"])

                    xlsx_out = tmp / "Life_OS_Successful_Habits.xlsx"
                    self.assertTrue(xlsx_out.is_file())
                    wb = openpyxl.load_workbook(xlsx_out, read_only=True)
                    try:
                        self.assertEqual(wb.sheetnames[0], SHEET_TITLES[exp_lang]["dashboard"])
                        self.assertEqual(wb.sheetnames[2], SHEET_TITLES[exp_lang]["tracker"])
                    finally:
                        wb.close()
                finally:
                    if sys.platform.startswith("win"):
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
                        proc.wait(timeout=3)
                    time.sleep(0.3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
