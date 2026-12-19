"""_extract_json：Claude 输出的 JSON 常在字符串里直接带换行/制表符，必须能解。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.wiki_compiler import _extract_json  # noqa: E402


class ExtractJsonTests(unittest.TestCase):
    def test_raw_newline_inside_string(self):
        text = '{"updates": [{"path": "wiki/x.md", "content": "# 标题\n\n正文\t带制表符"}]}'
        result = _extract_json(text)
        self.assertEqual(result["updates"][0]["content"], "# 标题\n\n正文\t带制表符")

    def test_code_fenced_with_raw_newline(self):
        text = '```json\n{"updates": [{"path": "wiki/x.md", "content": "a\nb"}]}\n```'
        self.assertEqual(_extract_json(text)["updates"][0]["content"], "a\nb")

    def test_leading_chatter_then_json(self):
        text = '好的，以下是编译结果：\n{"updates": [{"path": "wiki/x.md", "content": "a\nb"}]}'
        self.assertEqual(_extract_json(text)["updates"][0]["path"], "wiki/x.md")

    def test_garbage_returns_none(self):
        self.assertIsNone(_extract_json("not json at all"))


if __name__ == "__main__":
    unittest.main()
