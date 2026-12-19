"""hooks/ 下的两个 Claude Code hook：召回触发词去噪、SessionStart 维护告警。"""
import importlib.util
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

_HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")


def _load(filename: str):
    """hook 文件名带连字符，不能直接 import。"""
    spec = importlib.util.spec_from_file_location(filename.replace("-", "_")[:-3], os.path.join(_HOOKS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recall = _load("chatkb-recall-hook.py")
session = _load("chatkb-session-context.py")

TITLES = [
    {"title": "照片工作台（photo-studio）", "base": "照片工作台", "path": "wiki/entities/photo-studio.md"},
    {"title": "遗留 / 下一步", "base": "遗留 / 下一步", "path": "wiki/concepts/next.md"},
    {"title": "关键决策", "base": "关键决策", "path": "wiki/concepts/decision.md"},
]


class RecallKeywordTests(unittest.TestCase):
    def test_placeholders_and_paths_do_not_trigger(self):
        prompt = ("[Image #1] 看一下这个截图 <pasted_content id=abc>粘贴</pasted_content> "
                  r"文件在 C:\Users\ALIENWARE\docs\a.md 和 ~/.claude/scripts/x.py https://github.com/foo/bar")
        keywords, pages = recall.extract_keywords(prompt, TITLES)
        self.assertEqual(keywords, [])
        self.assertEqual(pages, [])

    def test_template_section_titles_are_not_triggers(self):
        keywords, pages = recall.extract_keywords("把遗留 / 下一步和关键决策整理一下", TITLES)
        self.assertEqual(keywords, [])

    def test_real_titles_and_error_codes_still_trigger(self):
        keywords, pages = recall.extract_keywords("照片工作台导出又报 RolePermNotAllow 1254302", TITLES)
        self.assertEqual(keywords[0], "照片工作台")
        self.assertIn("RolePermNotAllow", keywords)
        self.assertIn("1254302", keywords)
        self.assertEqual([p["path"] for p in pages], ["wiki/entities/photo-studio.md"])

    def test_words_inside_pasted_block_still_count(self):
        # 只去掉标签本身，粘贴的正文是用户给的材料，里面的专有名词仍然有用
        keywords, _ = recall.extract_keywords("<pasted_content id=1>WorkBuddy 沙箱报错</pasted_content> 怎么办", TITLES)
        self.assertEqual(keywords, ["WorkBuddy"])


def _health(**m):
    base = {"pending": 0, "last_ok_at": None, "last_error": None, "consecutive_failures": 0,
            "skipped": 0, "vector_missing": 0, "vector_error": None}
    base.update(m)
    return {"maintenance": base}


class HealthWarningTests(unittest.TestCase):
    def test_healthy_service_prints_nothing(self):
        ok = datetime.now(timezone.utc).isoformat()
        self.assertEqual(session.health_warning(_health(pending=1, last_ok_at=ok)), "")

    def test_stalled_compile_warns_with_error_and_age(self):
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        text = session.health_warning(_health(pending=299, consecutive_failures=5, last_ok_at=old,
                                              last_error="x.md: DeepSeek API error 402 Insufficient Balance"))
        self.assertIn("编译卡住", text)
        self.assertIn("299", text)
        self.assertIn("30 天前", text)
        self.assertIn("402", text)

    def test_large_backlog_warns_even_without_failures(self):
        self.assertIn("待编译 120", session.health_warning(_health(pending=120)))

    def test_vector_outage_warns(self):
        text = session.health_warning(_health(vector_error="ConnectError('refused')"))
        self.assertIn("Ollama", text)

    def test_old_service_without_maintenance_key(self):
        self.assertEqual(session.health_warning({}), "")


if __name__ == "__main__":
    unittest.main()
