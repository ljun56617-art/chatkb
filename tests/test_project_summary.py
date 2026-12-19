"""项目总结入库：API 与 save_session 直写降级共用 create_project_summary，产出一致且去重。"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import database, knowledge_ops  # noqa: E402
import save_session  # noqa: E402


class ProjectSummaryTests(unittest.TestCase):
    """改 database.DB_PATH 而不是环境变量，原因见 test_search.py。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chatkb-summary-")
        self.orig_db = database.DB_PATH
        database.DB_PATH = os.path.join(self.tmp, "chatkb.db")
        database.init_db()
        self.archive = mock.patch.object(knowledge_ops, "archive", return_value="raw/x.md")
        self.vector = mock.patch.object(knowledge_ops.vector_store, "add_entry")
        self.notify = mock.patch.object(knowledge_ops.maintenance, "notify")
        self.archive_mock = self.archive.start()
        self.vector.start()
        self.notify_mock = self.notify.start()

    def tearDown(self):
        self.notify.stop()
        self.vector.stop()
        self.archive.stop()
        database.DB_PATH = self.orig_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tags_summary_and_type(self):
        entry = knowledge_ops.create_project_summary(
            project="#chatkb", content="## 做了什么\n- 换 DeepSeek\n", title="换编译模型",
            tags=["llm", " ", "#chatkb"], summary_type="decision")
        self.assertEqual(entry["summary"], "换编译模型")
        self.assertEqual(entry["entry_type"], "project_summary")
        self.assertEqual(entry["category"], "code")
        self.assertEqual(set(entry["tags"]), {"项目总结", "chatkb", "decision", "llm"})
        # raw 归档写了、维护线程被唤醒：wiki 编译不会漏
        self.archive_mock.assert_called_once()
        self.notify_mock.assert_called_once()

    def test_summary_falls_back_to_first_line(self):
        entry = knowledge_ops.create_project_summary(project="p", content="# 标题行\n正文")
        self.assertEqual(entry["summary"], "标题行")

    def test_same_content_twice_is_deduplicated(self):
        first = knowledge_ops.create_project_summary(project="p", content="同一份内容")
        second = knowledge_ops.create_project_summary(project="p", content="同一份内容")
        self.assertEqual(second.get("duplicate_of"), first["id"])

    def test_save_session_fallback_uses_shared_logic(self):
        payload = {"project": "p", "content": "离线写入", "title": "t", "tags": ["a"],
                   "summary_type": "session", "source": "claude_code"}
        with mock.patch.object(save_session.os.path, "exists", return_value=True), \
                mock.patch.object(knowledge_ops, "create_project_summary", return_value={"id": "abc"}) as m:
            self.assertEqual(save_session._fallback_direct_db(payload), "abc")
        m.assert_called_once_with(project="p", content="离线写入", title="t", tags=["a"],
                                  summary_type="session", source="claude_code")

    def test_save_session_fallback_refuses_missing_db(self):
        with mock.patch.object(save_session.os.path, "exists", return_value=False):
            self.assertIsNone(save_session._fallback_direct_db({"project": "p", "content": "x"}))


if __name__ == "__main__":
    unittest.main()
