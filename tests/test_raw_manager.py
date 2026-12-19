"""raw 文件名不能带任何引号：编译器把它写进 JSON 字符串时会把全角引号改成 ASCII 引号。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.raw_manager import _slugify  # noqa: E402


class SlugifyTests(unittest.TestCase):
    def test_strips_fullwidth_and_ascii_quotes(self):
        slug = _slugify('互联网时代的“全能型”执行者 \'x\' "y"')
        for ch in '“”‘’"\'':
            self.assertNotIn(ch, slug)
        self.assertIn("全能型", slug)

    def test_keeps_cjk_brackets_and_truncates(self):
        slug = _slugify("文件「1-全媒体运营师（流量运营）」" * 5, max_len=40)
        self.assertLessEqual(len(slug), 40)
        self.assertIn("「", slug)


if __name__ == "__main__":
    unittest.main()
