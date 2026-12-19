"""index.md 由页面文件重建：不丢条目、同名去重、模型写的 index.md 被忽略。"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import wiki_compiler  # noqa: E402


def _write(path: str, text: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class RebuildIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chatkb-wiki-")
        self.orig = (wiki_compiler._PROJECT_ROOT, wiki_compiler._WIKI_DIR)
        wiki_compiler._PROJECT_ROOT = self.tmp
        wiki_compiler._WIKI_DIR = os.path.join(self.tmp, "wiki")
        w = wiki_compiler._WIKI_DIR
        _write(f"{w}/concepts/a.md", "# 概念甲\n\n> 甲的一句话\n\n正文")
        _write(f"{w}/concepts/b.md", "# 概念乙\n\n正文没有概要行")
        _write(f"{w}/entities/x.md", "# 实体X\n\n> X 的一句话\n")
        _write(f"{w}/entities/x2.md", "# 实体X\n\n> 重复标题的另一份\n")
        _write(f"{w}/index.md", "# ChatKB 知识索引\n\n## 概念\n\n- [[旧的孤儿条目]] — 早就没有对应页面\n")

    def tearDown(self):
        wiki_compiler._PROJECT_ROOT, wiki_compiler._WIKI_DIR = self.orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_h2_title_is_still_a_title(self):
        _write(f"{wiki_compiler._WIKI_DIR}/concepts/h2.md", "## 二级标题页\n\n> 概要\n")
        self.assertIn("- [[二级标题页]] — 概要", wiki_compiler.rebuild_index())

    def test_rebuild_lists_every_page_once(self):
        content = wiki_compiler.rebuild_index()
        self.assertIn("- [[概念甲]] — 甲的一句话", content)
        self.assertIn("- [[概念乙]]", content)
        self.assertEqual(content.count("[[实体X]]"), 1)
        self.assertNotIn("旧的孤儿条目", content)
        self.assertIn("*共 3 篇文章", content)
        self.assertEqual(open(os.path.join(wiki_compiler._WIKI_DIR, "index.md"), encoding="utf-8").read(), content)

    def test_create_with_existing_title_redirects_to_existing_file(self):
        """模型按标题自造 slug 时不能再生成重复页。"""
        applied = wiki_compiler.apply_updates([
            {"path": "wiki/entities/实体-X.md", "action": "create",
             "content": "# 实体 X\n\n> 新概要\n\n## 核心要点\n\n- 新增要点一\n- 新增要点二\n- 新增要点三\n- 新增要点四\n"},
        ])
        self.assertEqual(applied[0]["path"], "wiki/entities/x.md")
        self.assertFalse(os.path.exists(os.path.join(wiki_compiler._WIKI_DIR, "entities", "实体-X.md")))

    def test_shrinking_update_appends_instead_of_overwriting(self):
        w = wiki_compiler._WIKI_DIR
        long_page = "# 概念甲\n\n> 甲的一句话\n\n## 详细内容\n\n" + "原有的重要内容。" * 40 + "\n"
        _write(f"{w}/concepts/a.md", long_page)
        applied = wiki_compiler.apply_updates([
            {"path": "wiki/concepts/a.md", "action": "update", "content": "# 概念甲\n\n> 短版概要\n\n- 新增一条要点\n"},
        ])
        self.assertEqual(applied[0]["action"], "append")
        result = open(f"{w}/concepts/a.md", encoding="utf-8").read()
        self.assertIn("原有的重要内容。" * 40, result)
        self.assertIn("## 补充\n\n- 新增一条要点", result)
        self.assertEqual(result.count("# 概念甲"), 1)

    def test_fuller_update_overwrites(self):
        w = wiki_compiler._WIKI_DIR
        applied = wiki_compiler.apply_updates([
            {"path": "wiki/concepts/a.md", "action": "update", "content": "# 概念甲\n\n> 更完整的概要\n\n" + "更全的内容。" * 20},
        ])
        self.assertEqual(applied[0]["action"], "update")
        self.assertNotIn("甲的一句话", open(f"{w}/concepts/a.md", encoding="utf-8").read())

    def test_apply_updates_ignores_model_index_and_rebuilds(self):
        applied = wiki_compiler.apply_updates([
            {"path": "wiki/index.md", "action": "update", "content": "# 被模型改坏的索引\n"},
            {"path": "wiki/concepts/c.md", "action": "create", "content": "# 概念丙\n\n> 丙的一句话\n"},
        ])
        self.assertEqual([a["path"] for a in applied], ["wiki/concepts/c.md"])
        index = open(os.path.join(wiki_compiler._WIKI_DIR, "index.md"), encoding="utf-8").read()
        self.assertNotIn("被模型改坏", index)
        self.assertIn("[[概念丙]] — 丙的一句话", index)
        self.assertIn("[[概念甲]]", index)


if __name__ == "__main__":
    unittest.main()
