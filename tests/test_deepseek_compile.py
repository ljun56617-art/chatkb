"""deepseek_compile_json：走 DeepSeek chat/completions 的 JSON 模式，截断、空输出、离线都要报 RuntimeError。"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import llm_router  # noqa: E402

SCHEMA = {"type": "object", "properties": {"updates": {"type": "array"}}, "required": ["updates"]}


_RealAsyncClient = httpx.AsyncClient  # 打补丁前先留住原类，否则 factory 会调用到自己


def _client_factory(handler):
    """把 llm_router 里的 httpx.AsyncClient 换成走 MockTransport 的版本。"""
    def factory(**kwargs):
        return _RealAsyncClient(transport=httpx.MockTransport(handler))
    return factory


def _completion(content: str, finish_reason: str = "stop") -> dict:
    return {"choices": [{"finish_reason": finish_reason, "message": {"role": "assistant", "content": content}}]}


class DeepSeekCompileTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(llm_router.get_llm_config())
        self.cfg.update({"compile_backend": "deepseek", "compile_model": "deepseek-flash",
                         "deepseek_base_url": "https://deepseek.test", "deepseek_key_env": "DEEPSEEK_API_KEY",
                         "compile_max_tokens": 8192})
        self.patch_cfg = mock.patch.object(llm_router, "get_llm_config", return_value=self.cfg)
        self.patch_cfg.start()
        self.patch_env = mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"})
        self.patch_env.start()

    def tearDown(self):
        self.patch_env.stop()
        self.patch_cfg.stop()

    def _run(self, handler):
        with mock.patch.object(llm_router.httpx, "AsyncClient", _client_factory(handler)):
            return asyncio.run(llm_router.compile_json("p", "s", "submit_wiki_updates", SCHEMA))

    def test_json_mode_request_and_parsed_content(self):
        seen = {}

        def handler(request: httpx.Request):
            seen["url"] = str(request.url)
            seen["auth"] = request.headers["Authorization"]
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_completion(
                '{"updates": [{"path": "wiki/x.md", "action": "create", "content": "a\\"b"}]}'))

        result = self._run(handler)
        self.assertEqual(result["updates"][0]["content"], 'a"b')
        self.assertEqual(seen["url"], "https://deepseek.test/chat/completions")
        self.assertEqual(seen["auth"], "Bearer sk-test")
        body = seen["body"]
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["max_tokens"], 8192)
        # JSON 模式要求 prompt 里给出结构：schema 必须拼进 system
        self.assertIn('"updates"', body["messages"][0]["content"])

    def test_raw_newline_inside_string_is_accepted(self):
        """线上实例：content 字段里直接出现换行符，严格 json.loads 报 Invalid control character。"""
        def handler(request):
            return httpx.Response(200, json=_completion(
                '{"updates": [{"path": "wiki/x.md", "action": "create", "content": "# 标题\n\n> 概要"}]}'))
        result = self._run(handler)
        self.assertEqual(result["updates"][0]["content"], "# 标题\n\n> 概要")

    def test_truncated_output_raises(self):
        def handler(request):
            return httpx.Response(200, json=_completion('{"updates": [', finish_reason="length"))
        with self.assertRaises(RuntimeError) as ctx:
            self._run(handler)
        self.assertIn("truncated", str(ctx.exception))

    def test_empty_content_raises(self):
        def handler(request):
            return httpx.Response(200, json=_completion(""))
        with self.assertRaises(RuntimeError) as ctx:
            self._run(handler)
        self.assertIn("empty", str(ctx.exception))

    def test_http_error_status_raises_with_body(self):
        def handler(request):
            return httpx.Response(402, json={"error": {"message": "Insufficient Balance"}})
        with self.assertRaises(RuntimeError) as ctx:
            self._run(handler)
        self.assertIn("402", str(ctx.exception))
        self.assertIn("Insufficient Balance", str(ctx.exception))

    def test_network_down_raises_readable_error(self):
        def handler(request):
            raise httpx.ConnectError("refused")
        with self.assertRaises(RuntimeError) as ctx:
            self._run(handler)
        self.assertIn("DeepSeek", str(ctx.exception))

    def test_missing_key_raises_before_request(self):
        def handler(request):
            raise AssertionError("must not send a request without a key")
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaises(RuntimeError) as ctx:
                self._run(handler)
        self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))

    def test_compile_text_uses_plain_mode(self):
        seen = {}

        def handler(request):
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_completion("plain"))

        with mock.patch.object(llm_router.httpx, "AsyncClient", _client_factory(handler)):
            result = asyncio.run(llm_router.compile_text("p", "s"))
        self.assertEqual(result, "plain")
        self.assertNotIn("response_format", seen["body"])

    def test_cloud_backend_untouched(self):
        self.cfg["compile_backend"] = "cloud"
        with mock.patch.object(llm_router, "cloud_compile_json", mock.AsyncMock(return_value={"updates": []})) as m:
            result = asyncio.run(llm_router.compile_json("p", "s", "t", SCHEMA))
        self.assertEqual(result, {"updates": []})
        m.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
