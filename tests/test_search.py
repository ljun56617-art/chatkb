"""FTS 检索：中文子串要能命中，结果带分数且按分数降序。"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import database, knowledge_ops  # noqa: E402


class SearchTests(unittest.TestCase):
    """必须改 database.DB_PATH 而不是环境变量：同进程里 database 只 import 一次，
    环境变量在别的测试模块先 import 后就不再生效，会直接写进生产库。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="chatkb-test-")
        cls._orig_db = database.DB_PATH
        database.DB_PATH = os.path.join(cls._tmp, "chatkb.db")
        database.init_db()
        # 向量库 / raw 归档 / wiki 编译都与本测试无关，全部屏蔽
        cls._patches = [
            mock.patch.object(knowledge_ops.vector_store, "add_entry"),
            mock.patch.object(knowledge_ops.vector_store, "semantic_search", return_value=[]),
            mock.patch.object(knowledge_ops, "archive", return_value=None),
        ]
        for p in cls._patches:
            p.start()
        knowledge_ops.create_entry("财务工作台今天上线了排期模块，飞书多维表格同步正常", summary="排期模块上线", tags=["finance"])
        knowledge_ops.create_entry("照片工作台哈苏 3FR 解码必须走完整路径", summary="哈苏解码", tags=["photo"])
        knowledge_ops.create_entry("English only entry about docker compose", summary="docker", tags=["ops"])

    @classmethod
    def tearDownClass(cls):
        for p in cls._patches:
            p.stop()
        database.DB_PATH = cls._orig_db
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_chinese_substring_hits_via_fts(self):
        results = knowledge_ops.search_entries("多维表格")
        self.assertEqual([r["summary"] for r in results if r["source_type"] == "knowledge_base"], ["排期模块上线"])

    def test_results_carry_score_sorted_desc(self):
        results = [r for r in knowledge_ops.search_entries("工作台") if r["source_type"] == "knowledge_base"]
        self.assertEqual(len(results), 2)
        scores = [r["score"] for r in results]
        self.assertTrue(all(isinstance(s, float) for s in scores))
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_query_with_quotes_does_not_crash(self):
        results = knowledge_ops.search_entries('哈苏 "3FR"')
        self.assertTrue(any(r["summary"] == "哈苏解码" for r in results))

    def test_short_query_falls_back_to_like(self):
        results = knowledge_ops.search_entries("哈苏")
        self.assertTrue(any(r["summary"] == "哈苏解码" for r in results))

    def test_vector_noise_does_not_block_like_fallback(self):
        """向量层几乎总会返回噪音；两字查询 FTS 用不上时仍要走 LIKE 兜底并排在噪音前面。"""
        noise = [{"id": self._entry_id("docker"), "distance": 0.6}]
        with mock.patch.object(knowledge_ops.vector_store, "semantic_search", return_value=noise):
            results = [r for r in knowledge_ops.search_entries("哈苏") if r["source_type"] == "knowledge_base"]
        self.assertEqual(results[0]["summary"], "哈苏解码")

    def test_keyword_hit_outranks_vector_only_hit(self):
        noise = [{"id": self._entry_id("docker"), "distance": 0.2}]  # 相似度 0.8，很高
        with mock.patch.object(knowledge_ops.vector_store, "semantic_search", return_value=noise):
            results = [r for r in knowledge_ops.search_entries("多维表格") if r["source_type"] == "knowledge_base"]
        self.assertEqual(results[0]["summary"], "排期模块上线")

    def test_same_content_is_not_stored_twice(self):
        first = knowledge_ops.create_entry("同一份总结  \n第二行", summary="A", tags=["p"])
        again = knowledge_ops.create_entry("同一份总结\n第二行  ", summary="B（换了标题也算重复）", tags=["p", "q"])
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again.get("duplicate_of"), first["id"])
        conn = database.get_connection()
        try:
            n = conn.execute("SELECT COUNT(*) FROM entries WHERE content_hash = ?",
                             (database.content_hash("同一份总结\n第二行"),)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 1)

    def test_use_vector_false_skips_semantic_layer(self):
        with mock.patch.object(knowledge_ops.vector_store, "semantic_search") as sem:
            results = [r for r in knowledge_ops.search_entries("多维表格", use_vector=False) if r["source_type"] == "knowledge_base"]
        sem.assert_not_called()
        self.assertEqual(results[0]["summary"], "排期模块上线")

    def test_api_vector_param(self):
        from fastapi.testclient import TestClient
        from server.main import app
        with mock.patch.object(knowledge_ops.vector_store, "semantic_search") as sem:
            resp = TestClient(app).get("/api/search?q=%E5%A4%9A%E7%BB%B4%E8%A1%A8%E6%A0%BC&vector=0")
        self.assertEqual(resp.status_code, 200)
        sem.assert_not_called()

    def test_wiki_results_deduped_by_title(self):
        pages = [
            {"path": "wiki/entities/a.md", "title": "WorkBuddy 半日课程", "content": "workbuddy 课程 A"},
            {"path": "wiki/entities/b.md", "title": "WorkBuddy 半日课程", "content": "workbuddy 课程 B"},
            {"path": "wiki/entities/c.md", "title": "别的页", "content": "workbuddy 提了一嘴"},
        ]
        from server import wiki_search
        with mock.patch.object(wiki_search, "_load_wiki_pages", return_value=pages):
            titles = [r["title"] for r in wiki_search.search("workbuddy", limit=5)]
        self.assertEqual(titles.count("WorkBuddy 半日课程"), 1)
        self.assertIn("别的页", titles)

    def test_api_recovers_gbk_encoded_query(self):
        """Git Bash 的 curl --data-urlencode 在 Windows 上按 GBK 编码中文。"""
        from fastapi.testclient import TestClient
        from server.main import app
        gbk = "".join(f"%{b:02x}" for b in "多维表格".encode("gbk"))
        with mock.patch.object(knowledge_ops.vector_store, "semantic_search", return_value=[]):
            resp = TestClient(app).get(f"/api/search?q={gbk}&limit=5")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r["summary"] for r in resp.json() if r["source_type"] == "knowledge_base"], ["排期模块上线"])

    @staticmethod
    def _entry_id(summary: str) -> str:
        conn = database.get_connection()
        try:
            return conn.execute("SELECT id FROM entries WHERE summary = ?", (summary,)).fetchone()["id"]
        finally:
            conn.close()

    def test_existing_unicode61_table_is_migrated_to_trigram(self):
        conn = database.get_connection()
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='entries_fts'").fetchone()[0]
        conn.close()
        self.assertIn("trigram", sql)


if __name__ == "__main__":
    unittest.main()
