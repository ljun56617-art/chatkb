"""cloud_compile: 输出上限要够写多页 wiki，被截断时必须报错而不是返回残缺 JSON。"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")

from server import llm_router  # noqa: E402


class _FakeMessages:
    def __init__(self, stop_reason: str, text: str, tool_input: dict | None = None):
        self.stop_reason = stop_reason
        self.text = text
        self.tool_input = tool_input
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.tool_input is not None:
            content = [SimpleNamespace(type="tool_use", name="submit_wiki_updates", input=self.tool_input)]
        else:
            content = [SimpleNamespace(type="text", text=self.text)]
        return SimpleNamespace(stop_reason=self.stop_reason, content=content)


class _FakeAsyncAnthropic:
    instance = None

    def __init__(self, api_key: str):
        self.messages = _FakeAsyncAnthropic.instance
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False


class CloudCompileTests(unittest.TestCase):
    def _run(self, stop_reason: str, text: str = '{"updates": []}'):
        fake = _FakeMessages(stop_reason, text)
        _FakeAsyncAnthropic.instance = fake
        fake_module = SimpleNamespace(AsyncAnthropic=_FakeAsyncAnthropic)
        with mock.patch.dict(sys.modules, {"anthropic": fake_module}):
            result = asyncio.run(llm_router.cloud_compile("prompt"))
        return fake, result

    def test_max_tokens_large_enough_for_multi_page_wiki(self):
        # 测代码默认值，不受本机 config.yaml 影响
        with mock.patch.object(llm_router, "_CONFIG_PATH", os.path.join(os.path.dirname(__file__), "no-such.yaml")):
            defaults = llm_router._load_llm_config()
        with mock.patch.object(llm_router, "get_llm_config", return_value=defaults):
            fake, _ = self._run("end_turn")
        self.assertGreaterEqual(fake.calls[0]["max_tokens"], 16000)

    def test_truncated_response_raises(self):
        fake = _FakeMessages("max_tokens", '{"updates": [{"path": "wiki/x.md", "content": "...')
        _FakeAsyncAnthropic.instance = fake
        fake_module = SimpleNamespace(AsyncAnthropic=_FakeAsyncAnthropic)
        with mock.patch.dict(sys.modules, {"anthropic": fake_module}):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(llm_router.cloud_compile("prompt"))
        self.assertIn("max_tokens", str(ctx.exception))

    def test_json_mode_forces_tool_use_and_returns_parsed_input(self):
        """正文里未转义的引号曾让 30% 的编译解析失败；tool-use 由 API 保证结构合法。"""
        payload = {"updates": [{"path": "wiki/x.md", "action": "create", "content": '加"-E盘版"后缀'}]}
        fake = _FakeMessages("end_turn", "", tool_input=payload)
        _FakeAsyncAnthropic.instance = fake
        fake_module = SimpleNamespace(AsyncAnthropic=_FakeAsyncAnthropic)
        schema = {"type": "object", "properties": {"updates": {"type": "array"}}, "required": ["updates"]}
        with mock.patch.dict(sys.modules, {"anthropic": fake_module}):
            result = asyncio.run(llm_router.cloud_compile_json("p", "s", "submit_wiki_updates", schema))
        self.assertEqual(result, payload)
        call = fake.calls[0]
        self.assertEqual(call["tool_choice"], {"type": "tool", "name": "submit_wiki_updates"})
        self.assertEqual(call["tools"][0]["input_schema"], schema)

    def test_client_closed_inside_event_loop(self):
        """客户端必须在 loop 关闭前释放，否则后台线程留下 'Event loop is closed'。"""
        holder = {}
        orig_init = _FakeAsyncAnthropic.__init__

        def spy_init(self, api_key):
            orig_init(self, api_key)
            holder["client"] = self

        with mock.patch.object(_FakeAsyncAnthropic, "__init__", spy_init):
            self._run("end_turn")
        self.assertTrue(holder["client"].closed)


if __name__ == "__main__":
    unittest.main()
