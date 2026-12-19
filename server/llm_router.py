"""
ChatKB LLM 路由层
- local_chat_stream(): Ollama 本地对话（仅当 ai.provider=ollama 时使用）
- compile_json() / compile_text(): wiki 编译，按 llm.compile_backend 走 DeepSeek（默认）或 Claude
  本地 8B 编译模型 2026-10 停用：电脑压力大，Ollama 一停编译就静默失败了一个月
"""
import json
import os
from typing import AsyncGenerator

import httpx
import yaml


_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")


def _load_llm_config() -> dict:
    """加载 llm 路由配置"""
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
    except FileNotFoundError:
        config = {}

    llm = config.get("llm", {})
    providers = config.get("providers", {})

    # 从 llm 段读取，fallback 到 providers 段的默认值
    ollama_conf = providers.get("ollama", {})
    deepseek_conf = providers.get("deepseek", {})
    return {
        "local_model": llm.get("local_model", "gemma4:latest"),
        # localhost 在 Windows 上先走 ::1 再回退 IPv4，httpx 每次白等 2.5s；统一改 127.0.0.1
        "local_base_url": llm.get("local_base_url", ollama_conf.get("base_url", "http://127.0.0.1:11434"))
                             .replace("://localhost", "://127.0.0.1"),
        "cloud_model": llm.get("cloud_model", "claude-sonnet-4-6"),
        "compile_trigger": llm.get("compile_trigger", "auto"),
        # 一次编译要输出多篇完整 wiki 页面，4096 会把 JSON 截断
        "compile_max_tokens": int(llm.get("compile_max_tokens", 16384)),
        # 编译后端：deepseek = DeepSeek JSON 模式；cloud = Claude tool-use
        "compile_backend": llm.get("compile_backend", "deepseek"),
        "compile_model": llm.get("compile_model", "deepseek-flash"),
        "deepseek_base_url": deepseek_conf.get("base_url", "https://api.deepseek.com").rstrip("/"),
        "deepseek_key_env": deepseek_conf.get("api_key_env", "DEEPSEEK_API_KEY"),
    }


_llm_config = _load_llm_config()


def reload_llm_config():
    """热重载 LLM 路由配置"""
    global _llm_config
    _llm_config = _load_llm_config()


def get_llm_config() -> dict:
    return _llm_config


# ==================== local_chat: Ollama 本地对话 ====================


def _build_ollama_messages(system: str, history: list[dict], user_message: str) -> list[dict]:
    """构建 Ollama 消息格式"""
    msgs = [{"role": "system", "content": system}]

    for msg in history:
        role = msg["role"]
        content = msg["content"]

        if role == "user":
            if isinstance(content, list):
                # tool_result 消息
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        msgs.append({"role": "tool", "content": item.get("content", "")})
            else:
                msgs.append({"role": "user", "content": content})
        elif role == "assistant":
            if isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if hasattr(block, "type"):
                        if block.type == "text":
                            text_parts.append(block.text)
                        elif block.type == "tool_use":
                            tool_calls.append({
                                "function": {
                                    "name": block.name,
                                    "arguments": json.dumps(block.input),
                                }
                            })
                    elif isinstance(block, dict):
                        if block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            tool_calls.append({
                                "function": {
                                    "name": block["name"],
                                    "arguments": json.dumps(block.get("input", {})),
                                }
                            })
                assistant_msg = {"role": "assistant", "content": "".join(text_parts)}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                msgs.append(assistant_msg)
            else:
                msgs.append({"role": "assistant", "content": content})

    msgs.append({"role": "user", "content": user_message})
    return msgs


def _tools_to_openai_format(tools: list[dict]) -> list[dict]:
    """将 Anthropic 工具定义转为 OpenAI/Ollama 格式"""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in tools
    ]


async def local_chat_stream(
    user_message: str,
    conversation_history: list[dict],
    system_prompt: str,
    tools: list[dict],
    execute_tool_fn,
) -> AsyncGenerator[dict, None]:
    """
    本地 Ollama 流式对话，支持 tool calling。

    Args:
        user_message: 用户消息
        conversation_history: 对话历史
        system_prompt: 系统提示词
        tools: Anthropic 格式的工具定义
        execute_tool_fn: 工具执行函数 (name, input_data) -> str
    """
    config = get_llm_config()
    base_url = config["local_base_url"]
    model = config["local_model"]
    ollama_tools = _tools_to_openai_format(tools)

    print(f"[LLM Router] local_chat → Ollama {model} @ {base_url}")

    # Maintain ollama-native messages across tool-calling rounds so that
    # assistant tool_calls and tool results stay attached to the conversation.
    ollama_msgs = _build_ollama_messages(system_prompt, conversation_history, user_message)
    actions = []

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        for _ in range(10):
            collected_content = []
            tool_calls = []

            async with client.stream(
                "POST",
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "messages": ollama_msgs,
                    "tools": ollama_tools,
                    "stream": True,
                },
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    msg = chunk.get("message", {})
                    text = msg.get("content", "")
                    if text:
                        collected_content.append(text)
                        yield {"type": "text", "content": text}

                    # Capture tool_calls whenever they appear (Ollama may emit
                    # them on a non-`done` chunk during streaming).
                    tc = msg.get("tool_calls")
                    if tc:
                        tool_calls = tc

            if not tool_calls:
                yield {"type": "done", "actions": actions}
                return

            # Record the assistant turn (with tool_calls) so the next round can
            # see what was called and respond to the tool results.
            assistant_msg = {"role": "assistant", "content": "".join(collected_content)}
            assistant_msg["tool_calls"] = tool_calls
            ollama_msgs.append(assistant_msg)

            for tc in tool_calls:
                fn = tc.get("function", {})
                tool_name = fn.get("name", "")
                try:
                    raw_args = fn.get("arguments", {})
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    args = {}

                yield {"type": "status", "tool": tool_name}
                result = execute_tool_fn(tool_name, args)
                try:
                    parsed_result = json.loads(result)
                except (json.JSONDecodeError, TypeError):
                    parsed_result = result
                actions.append({
                    "tool": tool_name,
                    "input": args,
                    "result": parsed_result,
                })
                ollama_msgs.append({"role": "tool", "content": result})

    yield {"type": "done", "actions": actions}


# ==================== cloud_compile: Claude API 编译 ====================


async def _cloud_messages(prompt: str, system: str, **extra):
    """调一次 Claude messages API，处理 key/上限/截断，返回原始 response。"""
    import anthropic

    config = get_llm_config()
    model = config["cloud_model"]

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY not set. Cloud compile requires Anthropic API key."
        )

    max_tokens = config["compile_max_tokens"]
    print(f"[LLM Router] cloud_compile → Claude {model} (max_tokens={max_tokens})")

    # async with：在当前 event loop 内关闭 httpx 连接。
    # 编译跑在临时线程的临时 loop 里，不显式关闭会在 loop 关闭后报 "Event loop is closed"。
    async with anthropic.AsyncAnthropic(api_key=api_key) as client:
        response = await client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system or "你是知识库编译器。只输出 JSON，不闲聊。",
            messages=[{"role": "user", "content": prompt}],
            **extra,
        )

    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            f"compile output truncated at max_tokens={max_tokens}; "
            "raise llm.compile_max_tokens in config.yaml"
        )
    return response


async def cloud_compile(prompt: str, system: str = "") -> str:
    """调用 Claude API 执行知识编译任务，返回文本响应。"""
    response = await _cloud_messages(prompt, system)
    return "".join(block.text for block in response.content if block.type == "text")


async def cloud_compile_json(prompt: str, system: str, tool_name: str, schema: dict) -> dict:
    """
    结构化输出：把期望的 JSON 结构声明成一个 tool，强制 Claude 用 tool_use 回答。
    API 保证 input 是合法 JSON，不会再出现正文里引号没转义把字符串截断的问题。
    """
    response = await _cloud_messages(
        prompt,
        system,
        tools=[{"name": tool_name, "description": "提交编译结果", "input_schema": schema}],
        tool_choice={"type": "tool", "name": tool_name},
    )
    for block in response.content:
        if block.type == "tool_use" and block.name == tool_name:
            return block.input
    raise RuntimeError(f"no tool_use block named {tool_name} in response (stop_reason={response.stop_reason})")


# ==================== deepseek_compile: DeepSeek 编译 ====================


class CompileUnavailable(RuntimeError):
    """编译服务整体不可用（断网、缺 key、余额不足、限流、5xx）：换哪条 raw 都会失败，编译队列应退避重试，
    而不是把当前这条记为坏文件跳过。"""


_UNAVAILABLE_STATUS = {401, 402, 403, 429}


async def _deepseek_chat(prompt: str, system: str, json_mode: bool) -> str:
    """调一次 DeepSeek chat/completions（OpenAI 兼容），返回 message.content。"""
    config = get_llm_config()
    key_env = config["deepseek_key_env"]
    api_key = os.environ.get(key_env, "")
    if not api_key:
        raise CompileUnavailable(f"{key_env} not set. DeepSeek compile requires an API key in .env")

    model = config["compile_model"]
    max_tokens = config["compile_max_tokens"]
    print(f"[LLM Router] compile → DeepSeek {model} (max_tokens={max_tokens}, json={json_mode})")

    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        # 思考模式默认开启：编译是整理不是推理，关掉省一大半耗时和 token
        "thinking": {"type": "disabled"},
        "messages": [
            {"role": "system", "content": system or "你是知识库编译器。只输出 JSON，不闲聊。"},
            {"role": "user", "content": prompt},
        ],
    }
    if json_mode:
        # JSON 模式保证输出是合法 JSON；官方要求 prompt 里出现 "json" 字样并给出结构示例
        body["response_format"] = {"type": "json_object"}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
            resp = await client.post(
                f"{config['deepseek_base_url']}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
    except httpx.HTTPError as e:
        raise CompileUnavailable(f"DeepSeek API 连接失败: {e!r}") from e
    if resp.status_code != 200:
        msg = f"DeepSeek API error {resp.status_code}: {resp.text[:300]}"
        if resp.status_code in _UNAVAILABLE_STATUS or resp.status_code >= 500:
            raise CompileUnavailable(msg)
        raise RuntimeError(msg)

    choice = resp.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError(
            f"compile output truncated at max_tokens={max_tokens}; raise llm.compile_max_tokens in config.yaml"
        )
    content = (choice.get("message") or {}).get("content") or ""
    if not content.strip():
        # 官方文档注明 JSON 模式偶发返回空 content
        raise RuntimeError("DeepSeek returned empty content")
    return content


def _schema_hint(schema: dict) -> str:
    return "\n\n## 输出 JSON 的结构（JSON Schema）\n\n" + json.dumps(schema, ensure_ascii=False, indent=2)


async def deepseek_compile_json(prompt: str, system: str, schema: dict) -> dict:
    """DeepSeek JSON 模式：schema 拼进 system 当结构说明，返回解析后的对象。"""
    content = await _deepseek_chat(prompt, (system or "") + _schema_hint(schema), json_mode=True)
    try:
        # strict=False：DeepSeek 偶尔在字符串里直接输出换行而不是 \n，严格模式会报 Invalid control character
        return json.loads(content, strict=False)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"DeepSeek JSON parse failed: {e}; preview: {content[:200]}") from e


async def compile_json(prompt: str, system: str, tool_name: str, schema: dict) -> dict:
    """按 config 的 compile_backend 分发：deepseek（默认）或 cloud（Claude tool-use）。"""
    if get_llm_config()["compile_backend"] == "cloud":
        return await cloud_compile_json(prompt, system, tool_name, schema)
    return await deepseek_compile_json(prompt, system, schema)


async def compile_text(prompt: str, system: str = "") -> str:
    """非结构化编译调用（health_check 用），后端选择同 compile_json。"""
    if get_llm_config()["compile_backend"] == "cloud":
        return await cloud_compile(prompt, system)
    return await _deepseek_chat(prompt, system, json_mode=False)
