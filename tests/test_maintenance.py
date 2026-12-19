"""维护线程：待编译清单、失败分类（服务不可用退避 / 坏文件三次放弃）、向量补漏。"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import maintenance, wiki_compiler  # noqa: E402


def _write(path: str, text: str = "x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chatkb-maint-")
        paths = {
            "RAW_DIR": os.path.join(self.tmp, "raw"),
            "WIKI_DIR": os.path.join(self.tmp, "wiki"),
            "DONE_PATH": os.path.join(self.tmp, "data", "recompile.done"),
            "SKIPPED_PATH": os.path.join(self.tmp, "data", "compile_skipped"),
        }
        self.paths = paths
        self.patches = [mock.patch.object(maintenance, k, v) for k, v in paths.items()]
        self.patches.append(mock.patch.dict(maintenance._state, {
            "pending": None, "last_ok_at": None, "last_error": None, "last_error_at": None,
            "consecutive_failures": 0, "skipped": 0, "vector_missing": None, "vector_error": None,
        }))
        for p in self.patches:
            p.start()
        for name in ["20261001_a.md", "20261002_b.md", "20261003_c.md", "20261004_d.md"]:
            _write(os.path.join(paths["RAW_DIR"], name))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _compile_returns(self, result: dict):
        return mock.patch.object(wiki_compiler, "compile_new", mock.AsyncMock(return_value=result))

    def test_pending_excludes_cited_done_and_skipped(self):
        _write(os.path.join(self.paths["WIKI_DIR"], "concepts", "p.md"), "正文\n\n来源: raw/20261001_a.md\n")
        _write(self.paths["DONE_PATH"], "20261002_b.md\n")
        _write(self.paths["SKIPPED_PATH"], "20261003_c.md\n")
        self.assertEqual(maintenance.pending_raw_files(), ["20261004_d.md"])

    def test_success_marks_done_and_resets_failures(self):
        maintenance._state["consecutive_failures"] = 2
        with self._compile_returns({"success": True, "updates": [{"path": "wiki/x.md"}], "retryable": False}):
            wait = maintenance.compile_one("20261001_a.md", {})
        self.assertEqual(wait, 0)
        self.assertNotIn("20261001_a.md", maintenance.pending_raw_files())
        st = maintenance.status()
        self.assertEqual(st["consecutive_failures"], 0)
        self.assertIsNotNone(st["last_ok_at"])

    def test_unavailable_backs_off_exponentially_without_skipping(self):
        result = {"success": False, "error": "DeepSeek API error 402", "retryable": True, "updates": []}
        attempts: dict = {}
        with self._compile_returns(result):
            waits = [maintenance.compile_one("20261001_a.md", attempts) for _ in range(6)]
        base = maintenance.RETRY_BASE_SECONDS
        self.assertEqual(waits[:3], [base, base * 2, base * 4])
        self.assertEqual(waits[-1], maintenance.RETRY_MAX_SECONDS)
        # 服务不可用不算这条文件的错：不能被放弃
        self.assertIn("20261001_a.md", maintenance.pending_raw_files())
        self.assertIn("402", maintenance.status()["last_error"])

    def test_bad_file_given_up_after_max_attempts(self):
        result = {"success": False, "error": "Invalid compile response", "retryable": False, "updates": []}
        attempts: dict = {}
        with self._compile_returns(result):
            for _ in range(maintenance.MAX_FILE_ATTEMPTS):
                self.assertEqual(maintenance.compile_one("20261001_a.md", attempts), 0)
        self.assertNotIn("20261001_a.md", maintenance.pending_raw_files())
        self.assertEqual(maintenance.status()["skipped"], 1)

    def test_reconcile_vectors_adds_only_missing_entries(self):
        conn = mock.MagicMock()
        conn.execute.return_value.fetchall.return_value = [{"id": "a"}, {"id": "b"}]
        entry_b = {"content": "正文", "summary": "摘要", "tags": ["t"], "category": "daily"}
        with mock.patch("server.database.get_connection", return_value=conn), \
                mock.patch("server.vector_store.indexed_ids", return_value={"a"}), \
                mock.patch("server.knowledge_ops.get_entry_by_id", return_value=entry_b), \
                mock.patch("server.vector_store.add_entry") as add:
            maintenance.reconcile_vectors()
        add.assert_called_once_with("b", "正文", "摘要", ["t"], category="daily")
        # vector_missing 表示补完后仍缺的条数
        self.assertEqual(maintenance.status()["vector_missing"], 0)
        self.assertIsNone(maintenance.status()["vector_error"])

    def test_reconcile_vectors_records_embedding_outage(self):
        conn = mock.MagicMock()
        conn.execute.return_value.fetchall.return_value = [{"id": "a"}]
        with mock.patch("server.database.get_connection", return_value=conn), \
                mock.patch("server.vector_store.indexed_ids", side_effect=ConnectionError("ollama down")):
            maintenance.reconcile_vectors()
        self.assertIn("ollama down", maintenance.status()["vector_error"])


if __name__ == "__main__":
    unittest.main()
