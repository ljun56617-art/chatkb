"""启动时每天备份一次 SQLite，只留最近 N 份。"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import database  # noqa: E402


class BackupTests(unittest.TestCase):
    """database 模块在同一进程里只 import 一次，所以这里直接改模块级路径，不靠环境变量。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="chatkb-backup-test-")
        cls._orig = (database.DB_PATH, database.BACKUP_DIR)
        database.DB_PATH = os.path.join(cls._tmp, "chatkb.db")
        database.BACKUP_DIR = os.path.join(cls._tmp, "backups")
        database.init_db()

    @classmethod
    def tearDownClass(cls):
        database.DB_PATH, database.BACKUP_DIR = cls._orig
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(database.BACKUP_DIR, ignore_errors=True)

    def test_creates_dated_backup_that_opens(self):
        path = database.backup_daily()
        self.assertTrue(os.path.exists(path))
        self.assertRegex(os.path.basename(path), r"^chatkb-\d{8}\.db$")
        conn = sqlite3.connect(path)
        tables = conn.execute("SELECT name FROM sqlite_master WHERE name='entries'").fetchall()
        conn.close()  # Windows 上不关连接，setUp 的 rmtree 删不掉文件，会污染下一个用例
        self.assertEqual(len(tables), 1)

    def test_same_day_is_idempotent(self):
        first = database.backup_daily()
        mtime = os.path.getmtime(first)
        second = database.backup_daily()
        self.assertEqual(first, second)
        self.assertEqual(os.path.getmtime(second), mtime)

    def test_keeps_only_latest_n(self):
        os.makedirs(database.BACKUP_DIR, exist_ok=True)
        for day in range(1, 12):
            open(os.path.join(database.BACKUP_DIR, f"chatkb-202601{day:02d}.db"), "w").close()
        database.backup_daily(keep=7)
        names = sorted(os.listdir(database.BACKUP_DIR))
        self.assertEqual(len(names), 7)
        self.assertNotIn("chatkb-20260101.db", names)
        self.assertEqual(names[-1], "chatkb-" + database._today() + ".db")


if __name__ == "__main__":
    unittest.main()
