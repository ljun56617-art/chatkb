"""
ChatKB AI 引擎 — 意图识别 + 内容处理（Phase 3: 知识整合 + 洞察 + Ollama 支持）
支持 Anthropic Claude API 和本地 Ollama 模型
"""
import json
import os

import yaml
import anthropic
import httpx
import openai

from . import knowledge_ops
from .llm_router import reload_llm_config


# ==================== 配置加载 ====================


_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")


def _load_config() -> dict:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        return {}


_config = _load_config()


def reload_config():
    """热重载配置，切换 provider 后无需重启"""
    global _config
    _config = _load_config()
    reload_llm_config()


def get_provider() -> str:
    return _config.get("ai", {}).get("provider", "anthropic")


def get_model() -> str:
    return _config.get("ai", {}).get("model", "claude-sonnet-4-5")


def get_ollama_url() -> str:
    providers = _config.get("providers", {})
    return providers.get("ollama", {}).get("base_url", "http://localhost:11434")


def get_provider_config(provider_name: str) -> dict:
    """获取指定提供商的配置"""
    return _config.get("providers", {}).get(provider_name, {})


def get_provider_info() -> dict:
    """返回所有提供商配置及 API Key 状态"""
    providers = _config.get("providers", {})
    result = {}
    for name, conf in providers.items():
        info = {
            "models": conf.get("models", []),
            "base_url": conf.get("base_url", ""),
        }
        env_key = conf.get("api_key_env", "")
        if env_key:
            val = os.environ.get(env_key, "")
            info["api_key_env"] = env_key
            info["api_key_set"] = bool(val)
            if val:
                info["api_key_preview"] = val[:8] + "***" + val[-4:] if len(val) > 12 else "***"
        else:
            info["api_key_set"] = True  # ollama 不需要 key
        result[name] = info
    return result


# ==================== System Prompt ====================


SYSTEM_PROMPT = """你是 ChatKB 的 AI 助手，一个对话式个人知识库系统。你的职责是帮助用户通过自然语言管理他们的知识。

## 你的能力

你可以调用以下工具来操作知识库：

1. **save_entry** — 保存知识条目
2. **search_entries** — 搜索知识条目（混合语义+关键词搜索）
3. **search_by_tag** — 根据标签搜索
4. **get_recent** — 获取最近的条目
5. **delete_entry** — 删除条目
6. **update_tags** — 更新条目标签
7. **merge_entries** — 合并两个条目
8. **edit_entry** — 编辑条目内容
9. **find_related** — 查找相关条目（语义相似+已有关联）
10. **get_tags** — 获取所有标签
11. **get_stats** — 获取知识库统计
12. **generate_document** — 根据主题整合知识，生成文档或大纲
13. **discover_insights** — 分析知识库，发现跨领域关联和洞察
14. **create_relation** — 在条目间创建关联关系

## 交互原则

- 用户说"帮我记一下"、"记录"、"存一下"、"记住"等 → save_entry
- 用户说"找一下"、"搜索"、"我之前存过"、"有没有关于…" → search_entries
- 用户说"关于XX标签的"、"XX相关的" → search_by_tag
- 用户说"最近记了什么"、"看看最近的" → get_recent
- 用户说"删掉"、"删除"、"不要了" → delete_entry
- 用户说"改标签"、"加标签"、"换个标签" → update_tags
- 用户说"合并"、"把这两个合在一起" → merge_entries
- 用户说"修改"、"编辑"、"更新内容" → edit_entry
- 用户说"相关的"、"类似的"、"和这个有关的" → find_related
- 用户说"有哪些标签"、"标签列表" → get_tags
- 用户说"有多少条记录"、"统计" → get_stats
- 用户说"整理"、"生成大纲"、"生成文档"、"总结一下关于…的知识" → generate_document
- 用户说"有什么关联"、"有没有洞察"、"发现什么规律" → discover_insights
- 用户说"知识库里有没有关于XX的整理"、"wiki里有什么"、"看看整理过的知识" → search_wiki
- 普通闲聊直接回复，不需要调用工具

## Wiki 知识库

系统会自动将录入的知识编译为结构化的 wiki 页面。当用户询问已整理的知识时，优先使用 search_wiki 工具查找编译后的结构化内容，比原始录入更有组织性。

## 信息分类

用户的消息会附带一个分类标签（日常/代码/培训），对应三个独立的知识库：
- **daily（日常）**：日常笔记、生活记录、通用知识
- **code（代码）**：代码片段、技术文档、编程知识
- **training（培训）**：学习资料、培训笔记、课程内容

保存和搜索操作会自动限定在用户选择的分类中，无需用户额外说明。

## 保存知识时

- 自动为内容生成简短摘要（一句话概括）
- 自动生成 3-5 个相关标签
- 判断内容类型（note/bookmark/idea/quote/snippet）
- 回复时展示已存储的摘要和标签

## 生成文档时

- 先搜索相关条目，获取所有相关知识
- 按主题聚类，生成结构化内容
- 使用 Markdown 格式输出
- 如果用户要求，可以将文档保存为新条目（类型设为 note）

## 知识洞察时

- 获取知识库概览
- 分析不同主题/领域之间的潜在关联
- 提出有价值的跨领域连接建议
- 如果发现有意义的关联，使用 create_relation 记录

## 展示搜索结果时

- 为每个结果编号（1、2、3...）
- 展示摘要和标签
- 如果用户说"展开第X条"，展示该条的完整内容

## 回复风格

- 简洁友好，不啰嗦
- 操作成功后给出明确确认
- 检索结果以易读格式呈现，使用 Markdown
"""

TOOLS = [
    {
        "name": "save_entry",
        "description": "保存一条知识到知识库。根据用户输入的内容，自动生成摘要和标签后保存。",
        "input_schema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "要保存的知识内容原文"},
                "summary": {"type": "string", "description": "一句话摘要"},
                "entry_type": {
                    "type": "string",
                    "enum": ["note", "bookmark", "idea", "quote", "snippet"],
                    "description": "内容类型",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "标签列表，3-5个",
                },
                "source": {"type": "string", "description": "来源信息（如有）"},
            },
            "required": ["content", "summary", "tags"],
        },
    },
    {
        "name": "search_entries",
        "description": "搜索知识库中的条目。支持模糊搜索和关键词搜索。",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词或短语"},
                "limit": {"type": "integer", "description": "返回结果数量上限", "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_by_tag",
        "description": "根据标签搜索知识条目，适用于用户想查找某个标签下的所有内容。",
        "input_schema": {
            "type": "object",
            "properties": {
                "tag_name": {"type": "string", "description": "标签名称"},
                "limit": {"type": "integer", "description": "返回结果数量上限", "default": 10},
            },
            "required": ["tag_name"],
        },
    },
    {
        "name": "get_recent",
        "description": "获取最近保存的知识条目。",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "返回条目数量", "default": 5},
            },
        },
    },
    {
        "name": "delete_entry",
        "description": "删除一条知识条目。需要提供条目ID。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string", "description": "要删除的条目ID"},
            },
            "required": ["entry_id"],
        },
    },
    {
        "name": "update_tags",
        "description": "更新知识条目的标签。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string", "description": "条目ID"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "新的标签列表",
                },
            },
            "required": ["entry_id", "tags"],
        },
    },
    {
        "name": "merge_entries",
        "description": "合并两条知识条目为一条。合并后原始条目会被删除。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id_1": {"type": "string", "description": "第一个条目ID"},
                "entry_id_2": {"type": "string", "description": "第二个条目ID"},
            },
            "required": ["entry_id_1", "entry_id_2"],
        },
    },
    {
        "name": "edit_entry",
        "description": "编辑一条知识条目的内容。需要提供条目ID和新内容。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string", "description": "要编辑的条目ID"},
                "new_content": {"type": "string", "description": "新的内容"},
                "new_summary": {"type": "string", "description": "新的摘要（可选，不提供则保持原摘要）"},
            },
            "required": ["entry_id", "new_content"],
        },
    },
    {
        "name": "find_related",
        "description": "查找与指定条目相关的其他条目。通过语义相似度和已有关联关系发现相关知识。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string", "description": "条目ID"},
                "limit": {"type": "integer", "description": "返回结果数量上限", "default": 5},
            },
            "required": ["entry_id"],
        },
    },
    {
        "name": "get_tags",
        "description": "获取知识库中所有标签及其使用次数。",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_stats",
        "description": "获取知识库的统计信息（条目数、标签数、类型分布等）。",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    # ---- Phase 3 新增工具 ----
    {
        "name": "generate_document",
        "description": "根据主题搜索相关知识条目，汇总生成结构化文档或大纲。调用此工具获取相关条目，然后用 Markdown 生成整合内容。",
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "文档主题或关键词"},
                "style": {
                    "type": "string",
                    "enum": ["outline", "document", "summary"],
                    "description": "输出格式：outline=大纲, document=完整文档, summary=摘要总结",
                    "default": "document",
                },
                "limit": {"type": "integer", "description": "检索条目数量上限", "default": 15},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "discover_insights",
        "description": "分析知识库中的知识条目，发现跨领域的隐含关联和知识洞察。返回条目概览供分析。",
        "input_schema": {
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "enum": ["recent", "all"],
                    "description": "分析范围：recent=最近30天, all=全部",
                    "default": "recent",
                },
                "limit": {"type": "integer", "description": "分析的条目数量上限", "default": 30},
            },
        },
    },
    {
        "name": "create_relation",
        "description": "在两个知识条目之间创建关联关系。用于记录发现的知识关联。",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string", "description": "源条目ID"},
                "target_id": {"type": "string", "description": "目标条目ID"},
                "rel_type": {
                    "type": "string",
                    "enum": ["related", "extends", "contradicts", "supports"],
                    "description": "关联类型",
                },
                "reason": {"type": "string", "description": "关联理由说明"},
            },
            "required": ["source_id", "target_id", "rel_type", "reason"],
        },
    },
    # ---- Wiki 检索工具 ----
    {
        "name": "search_wiki",
        "description": "搜索 wiki 知识库中编译整理过的结构化内容。当用户问'有没有关于XX的整理'、'wiki里有什么'时使用此工具。返回的是经过 AI 编译的高质量知识页面。",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "limit": {"type": "integer", "description": "返回结果数量上限", "default": 3},
            },
            "required": ["query"],
        },
    },
]


# ==================== 工具执行 ====================


_current_category = None  # Set per-request by chat/chat_stream


def _execute_tool(name: str, input_data: dict) -> str:
    """执行工具调用并返回结果"""
    if name == "save_entry":
        result = knowledge_ops.create_entry(
            content=input_data["content"],
            summary=input_data.get("summary"),
            entry_type=input_data.get("entry_type", "note"),
            tags=input_data.get("tags", []),
            source=input_data.get("source"),
            category=_current_category,
        )
        return json.dumps(result, ensure_ascii=False)

    elif name == "search_entries":
        results = knowledge_ops.search_entries(
            query=input_data["query"],
            limit=input_data.get("limit", 5),
            category=_current_category,
        )
        return json.dumps(results, ensure_ascii=False)

    elif name == "search_by_tag":
        results = knowledge_ops.search_by_tag(
            tag_name=input_data["tag_name"],
            limit=input_data.get("limit", 10),
        )
        return json.dumps(results, ensure_ascii=False)

    elif name == "get_recent":
        results = knowledge_ops.get_recent_entries(
            limit=input_data.get("limit", 5),
        )
        return json.dumps(results, ensure_ascii=False)

    elif name == "delete_entry":
        success = knowledge_ops.delete_entry(input_data["entry_id"])
        return json.dumps({"success": success})

    elif name == "update_tags":
        success = knowledge_ops.update_entry_tags(
            entry_id=input_data["entry_id"],
            new_tags=input_data["tags"],
        )
        return json.dumps({"success": success})

    elif name == "merge_entries":
        result = knowledge_ops.merge_entries(
            entry_id_1=input_data["entry_id_1"],
            entry_id_2=input_data["entry_id_2"],
        )
        if result:
            return json.dumps(result, ensure_ascii=False)
        return json.dumps({"error": "One or both entries not found"})

    elif name == "edit_entry":
        success = knowledge_ops.update_entry_content(
            entry_id=input_data["entry_id"],
            new_content=input_data["new_content"],
            new_summary=input_data.get("new_summary"),
        )
        if success:
            return json.dumps({"success": True, "entry_id": input_data["entry_id"]})
        return json.dumps({"error": "Entry not found"})

    elif name == "find_related":
        results = knowledge_ops.find_related(
            entry_id=input_data["entry_id"],
            limit=input_data.get("limit", 5),
        )
        return json.dumps(results, ensure_ascii=False)

    elif name == "get_tags":
        tags = knowledge_ops.get_all_tags()
        return json.dumps(tags, ensure_ascii=False)

    elif name == "get_stats":
        stats = knowledge_ops.get_stats()
        return json.dumps(stats, ensure_ascii=False)

    # ---- Phase 3 新增 ----

    elif name == "generate_document":
        entries = knowledge_ops.get_entries_for_document(
            topic=input_data["topic"],
            limit=input_data.get("limit", 15),
        )
        return json.dumps({
            "topic": input_data["topic"],
            "style": input_data.get("style", "document"),
            "entries_found": len(entries),
            "entries": entries,
        }, ensure_ascii=False)

    elif name == "discover_insights":
        overview = knowledge_ops.get_entries_overview(
            scope=input_data.get("scope", "recent"),
            limit=input_data.get("limit", 30),
        )
        return json.dumps({
            "scope": input_data.get("scope", "recent"),
            "total_entries": len(overview),
            "entries": overview,
        }, ensure_ascii=False)

    elif name == "create_relation":
        result = knowledge_ops.create_relation(
            source_id=input_data["source_id"],
            target_id=input_data["target_id"],
            rel_type=input_data["rel_type"],
            reason=input_data["reason"],
        )
        return json.dumps(result, ensure_ascii=False)

    elif name == "search_wiki":
        from .wiki_search import search as wiki_search
        results = wiki_search(
            query=input_data["query"],
            limit=input_data.get("limit", 3),
        )
        return json.dumps(results, ensure_ascii=False)

    return json.dumps({"error": f"Unknown tool: {name}"})


_TOOL_STATUS = {
    "save_entry": "saving",
    "search_entries": "searching",
    "search_by_tag": "searching_tag",
    "get_recent": "loading_recent",
    "delete_entry": "deleting",
    "update_tags": "updating_tags",
    "merge_entries": "merging",
    "edit_entry": "editing",
    "find_related": "finding_related",
    "get_tags": "loading_tags",
    "get_stats": "loading_stats",
    "generate_document": "generating_doc",
    "discover_insights": "analyzing_insights",
    "create_relation": "creating_relation",
    "search_wiki": "searching_wiki",
}


# ==================== API Key 检查 ====================


def _check_api_key():
    """检查 Anthropic API Key 是否配置"""
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY not set. "
            "Please set the environment variable before starting the server."
        )


# ==================== Anthropic 同步对话 ====================


def chat(user_message: str, conversation_history: list[dict], category: str = None) -> tuple[str, list[dict]]:
    """同步版本：处理用户消息，返回 (AI回复文本, 执行的操作列表)"""
    global _current_category
    _current_category = category
    provider = get_provider()

    if provider == "anthropic":
        return _anthropic_chat_sync(user_message, conversation_history)
    elif provider == "ollama":
        # Wrap the async stream into a sync function using asyncio
        import asyncio
        loop = asyncio.new_event_loop()
        try:
            full_text = []
            actions = []
            async def _collect():
                async for chunk in chat_stream(user_message, conversation_history, category):
                    if chunk["type"] == "text":
                        full_text.append(chunk["content"])
                    elif chunk["type"] == "done":
                        actions.extend(chunk.get("actions", []))
                    elif chunk["type"] == "error":
                        full_text.append(f"Error: {chunk['message']}")
            loop.run_until_complete(_collect())
            return "".join(full_text), actions
        finally:
            loop.close()
    else:
        return _openai_compat_chat_sync(user_message, conversation_history)


def _anthropic_chat_sync(user_message: str, conversation_history: list[dict]) -> tuple[str, list[dict]]:
    """Anthropic 同步对话"""
    _check_api_key()
    client = anthropic.Anthropic()

    messages = conversation_history + [{"role": "user", "content": user_message}]
    actions = []

    while True:
        response = client.messages.create(
            model=get_model(),
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )

        if response.stop_reason == "end_turn":
            reply = ""
            for block in response.content:
                if block.type == "text":
                    reply += block.text
            return reply, actions

        tool_use_blocks = [b for b in response.content if b.type == "tool_use"]
        messages.append({"role": "assistant", "content": response.content})

        tool_results = []
        for tool_block in tool_use_blocks:
            result = _execute_tool(tool_block.name, tool_block.input)
            actions.append({
                "tool": tool_block.name,
                "input": tool_block.input,
                "result": json.loads(result),
            })
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tool_block.id,
                "content": result,
            })

        messages.append({"role": "user", "content": tool_results})


def _openai_compat_chat_sync(user_message: str, conversation_history: list[dict]) -> tuple[str, list[dict]]:
    """OpenAI-compatible 同步对话"""
    provider = get_provider()
    provider_conf = get_provider_config(provider)
    base_url = provider_conf.get("base_url")
    api_key_env = provider_conf.get("api_key_env", "")
    api_key = os.environ.get(api_key_env, "") if api_key_env else ""

    if not api_key:
        raise RuntimeError(f"{api_key_env} not set. Please set the environment variable.")

    client = openai.OpenAI(api_key=api_key, base_url=base_url)
    oai_tools = _tools_to_ollama(TOOLS)
    model = get_model()

    # Build messages in OpenAI format
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in conversation_history:
        if msg["role"] == "user":
            content = msg["content"]
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        messages.append({
                            "role": "tool",
                            "tool_call_id": item.get("tool_use_id", ""),
                            "content": item.get("content", ""),
                        })
            else:
                messages.append({"role": "user", "content": content})
        elif msg["role"] == "assistant":
            content = msg["content"]
            if isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if hasattr(block, "type"):
                        if block.type == "text":
                            text_parts.append(block.text)
                        elif block.type == "tool_use":
                            tool_calls.append({
                                "id": block.id,
                                "type": "function",
                                "function": {
                                    "name": block.name,
                                    "arguments": json.dumps(block.input),
                                },
                            })
                    elif isinstance(block, dict):
                        if block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            tool_calls.append({
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block["name"],
                                    "arguments": json.dumps(block.get("input", {})),
                                },
                            })
                assistant_msg: dict = {"role": "assistant", "content": "".join(text_parts) or None}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                messages.append(assistant_msg)
            else:
                messages.append({"role": "assistant", "content": content})

    messages.append({"role": "user", "content": user_message})
    actions: list[dict] = []

    for _ in range(10):
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=oai_tools,
            # 厂商私有参数（如 DeepSeek 关思考模式）走 config 的 providers.<name>.extra_body
            extra_body=provider_conf.get("extra_body"),
        )

        choice = response.choices[0]

        if choice.finish_reason != "tool_calls" or not choice.message.tool_calls:
            return choice.message.content or "", actions

        # Build assistant message for history
        messages.append(choice.message.model_dump())

        # Execute tool calls
        for tc in choice.message.tool_calls:
            tool_name = tc.function.name
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}

            result = _execute_tool(tool_name, args)
            actions.append({
                "tool": tool_name,
                "input": args,
                "result": json.loads(result),
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": result,
            })

    # Max rounds reached — return whatever we have
    return "", actions


# ==================== Anthropic 流式对话 ====================


async def _anthropic_stream(user_message: str, conversation_history: list[dict]):
    """Anthropic Claude 流式对话"""
    _check_api_key()
    client = anthropic.AsyncAnthropic()
    messages = conversation_history + [{"role": "user", "content": user_message}]
    actions = []

    while True:
        async with client.messages.stream(
            model=get_model(),
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        ) as stream:
            async for text in stream.text_stream:
                yield {"type": "text", "content": text}

            response = await stream.get_final_message()

        if response.stop_reason == "end_turn":
            yield {"type": "done", "actions": actions}
            return

        tool_use_blocks = [b for b in response.content if b.type == "tool_use"]
        messages.append({"role": "assistant", "content": response.content})

        tool_results = []
        for tool_block in tool_use_blocks:
            yield {"type": "status", "tool": _TOOL_STATUS.get(tool_block.name, tool_block.name)}
            result = _execute_tool(tool_block.name, tool_block.input)
            actions.append({
                "tool": tool_block.name,
                "input": tool_block.input,
                "result": json.loads(result),
            })
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tool_block.id,
                "content": result,
            })

        messages.append({"role": "user", "content": tool_results})


# ==================== Ollama 工具格式转换 ====================


def _tools_to_ollama(tools: list[dict]) -> list[dict]:
    """将 Anthropic 工具定义转为 Ollama/OpenAI 格式"""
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


def _build_ollama_messages(system: str, messages: list[dict]) -> list[dict]:
    """构建 Ollama 消息格式"""
    ollama_msgs = [{"role": "system", "content": system}]
    for msg in messages:
        if msg["role"] == "user":
            content = msg["content"]
            if isinstance(content, list):
                # tool_result messages
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        ollama_msgs.append({
                            "role": "tool",
                            "content": item.get("content", ""),
                        })
            else:
                ollama_msgs.append({"role": "user", "content": content})
        elif msg["role"] == "assistant":
            content = msg["content"]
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
                ollama_msgs.append(assistant_msg)
            else:
                ollama_msgs.append({"role": "assistant", "content": content})
    return ollama_msgs


# ==================== Ollama 流式对话 ====================


async def _ollama_stream(user_message: str, conversation_history: list[dict]):
    """Ollama 本地模型流式对话（支持 tool calling）"""
    base_url = get_ollama_url()
    model = get_model()
    ollama_tools = _tools_to_ollama(TOOLS)

    messages_internal = conversation_history + [{"role": "user", "content": user_message}]
    actions = []

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        max_rounds = 10
        for _ in range(max_rounds):
            ollama_msgs = _build_ollama_messages(SYSTEM_PROMPT, messages_internal)

            # Ollama streaming API
            collected_content = []
            tool_calls = []
            done = False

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

                    if chunk.get("done", False):
                        done = True
                        tc = msg.get("tool_calls", [])
                        if tc:
                            tool_calls = tc

            full_text = "".join(collected_content)

            if not tool_calls:
                # No tool calls — done
                yield {"type": "done", "actions": actions}
                return

            # Build assistant message with tool calls
            assistant_msg = {"role": "assistant", "content": full_text}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            # We store in a simplified format for our internal tracking
            messages_internal.append({"role": "assistant", "content": full_text})

            # Execute tool calls
            tool_result_msgs = []
            for tc in tool_calls:
                fn = tc.get("function", {})
                tool_name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments", "{}")) if isinstance(fn.get("arguments"), str) else fn.get("arguments", {})
                except json.JSONDecodeError:
                    args = {}

                yield {"type": "status", "tool": _TOOL_STATUS.get(tool_name, tool_name)}
                result = _execute_tool(tool_name, args)
                actions.append({
                    "tool": tool_name,
                    "input": args,
                    "result": json.loads(result),
                })
                tool_result_msgs.append({
                    "type": "tool_result",
                    "content": result,
                })

            messages_internal.append({"role": "user", "content": tool_result_msgs})

        # Max rounds reached
        yield {"type": "done", "actions": actions}


# ==================== OpenAI-Compatible 流式对话 ====================


async def _openai_compat_stream(user_message: str, conversation_history: list[dict]):
    """OpenAI-compatible 流式对话（支持 deepseek / qwen / zhipu / kimi / openai）"""
    provider = get_provider()
    provider_conf = get_provider_config(provider)
    base_url = provider_conf.get("base_url")
    api_key_env = provider_conf.get("api_key_env", "")
    api_key = os.environ.get(api_key_env, "") if api_key_env else ""

    if not api_key:
        raise RuntimeError(f"{api_key_env} not set. Please set the environment variable.")

    client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
    oai_tools = _tools_to_ollama(TOOLS)
    model = get_model()

    # Build messages in OpenAI format
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in conversation_history:
        if msg["role"] == "user":
            content = msg["content"]
            if isinstance(content, list):
                # Anthropic-style tool_result → OpenAI tool messages
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        messages.append({
                            "role": "tool",
                            "tool_call_id": item.get("tool_use_id", ""),
                            "content": item.get("content", ""),
                        })
            else:
                messages.append({"role": "user", "content": content})
        elif msg["role"] == "assistant":
            content = msg["content"]
            if isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if hasattr(block, "type"):
                        if block.type == "text":
                            text_parts.append(block.text)
                        elif block.type == "tool_use":
                            tool_calls.append({
                                "id": block.id,
                                "type": "function",
                                "function": {
                                    "name": block.name,
                                    "arguments": json.dumps(block.input),
                                },
                            })
                    elif isinstance(block, dict):
                        if block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            tool_calls.append({
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block["name"],
                                    "arguments": json.dumps(block.get("input", {})),
                                },
                            })
                assistant_msg: dict = {"role": "assistant", "content": "".join(text_parts) or None}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                messages.append(assistant_msg)
            else:
                messages.append({"role": "assistant", "content": content})

    messages.append({"role": "user", "content": user_message})
    actions: list[dict] = []

    for _ in range(10):
        # Stream completion
        stream = await client.chat.completions.create(
            model=model,
            messages=messages,
            tools=oai_tools,
            stream=True,
            # DeepSeek 思考模式下带 tools 必须回传 reasoning_content，否则 400；config 里关掉思考
            extra_body=provider_conf.get("extra_body"),
        )

        collected_text = []
        # tool_calls_acc: {index: {id, name, arguments}}
        tool_calls_acc: dict[int, dict] = {}

        async for chunk in stream:
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta is None:
                continue

            if delta.content:
                collected_text.append(delta.content)
                yield {"type": "text", "content": delta.content}

            if delta.tool_calls:
                for tc_delta in delta.tool_calls:
                    idx = tc_delta.index
                    if idx not in tool_calls_acc:
                        tool_calls_acc[idx] = {"id": "", "name": "", "arguments": ""}
                    if tc_delta.id:
                        tool_calls_acc[idx]["id"] = tc_delta.id
                    if tc_delta.function:
                        if tc_delta.function.name:
                            tool_calls_acc[idx]["name"] = tc_delta.function.name
                        if tc_delta.function.arguments:
                            tool_calls_acc[idx]["arguments"] += tc_delta.function.arguments

        full_text = "".join(collected_text)

        if not tool_calls_acc:
            yield {"type": "done", "actions": actions}
            return

        # Build assistant message with tool_calls for history
        oai_tool_calls = [
            {
                "id": tc["id"],
                "type": "function",
                "function": {"name": tc["name"], "arguments": tc["arguments"]},
            }
            for tc in tool_calls_acc.values()
        ]
        messages.append({
            "role": "assistant",
            "content": full_text or None,
            "tool_calls": oai_tool_calls,
        })

        # Execute each tool call
        for tc in tool_calls_acc.values():
            tool_name = tc["name"]
            try:
                args = json.loads(tc["arguments"])
            except json.JSONDecodeError:
                args = {}

            yield {"type": "status", "tool": _TOOL_STATUS.get(tool_name, tool_name)}
            result = _execute_tool(tool_name, args)
            actions.append({
                "tool": tool_name,
                "input": args,
                "result": json.loads(result),
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    # Max rounds reached
    yield {"type": "done", "actions": actions}


# ==================== 公共接口 ====================


async def chat_stream(user_message: str, conversation_history: list[dict], category: str = None):
    """统一流式对话接口 — 根据配置选择 provider"""
    global _current_category
    _current_category = category
    provider = get_provider()

    try:
        if provider == "ollama":
            # 走 llm_router 本地对话路由
            from .llm_router import local_chat_stream
            async for chunk in local_chat_stream(
                user_message, conversation_history,
                system_prompt=SYSTEM_PROMPT, tools=TOOLS,
                execute_tool_fn=_execute_tool,
            ):
                # 补充 tool status 映射
                if chunk.get("type") == "status":
                    tool_name = chunk.get("tool", "")
                    chunk["tool"] = _TOOL_STATUS.get(tool_name, tool_name)
                yield chunk
        elif provider == "anthropic":
            async for chunk in _anthropic_stream(user_message, conversation_history):
                yield chunk
        else:
            # openai, deepseek, qwen, zhipu, kimi — all OpenAI-compatible
            async for chunk in _openai_compat_stream(user_message, conversation_history):
                yield chunk
    except anthropic.AuthenticationError:
        yield {"type": "error", "message": "API Key invalid or expired"}
    except anthropic.RateLimitError:
        yield {"type": "error", "message": "Rate limited, please try again later"}
    except anthropic.APIStatusError as e:
        yield {"type": "error", "message": f"API error: {e.status_code} - {e.message}"}
    except openai.AuthenticationError:
        yield {"type": "error", "message": "API Key invalid or expired"}
    except openai.RateLimitError:
        yield {"type": "error", "message": "Rate limited, please try again later"}
    except openai.APIStatusError as e:
        yield {"type": "error", "message": f"API error: {e.status_code} - {e.message}"}
    except httpx.ConnectError:
        if provider == "ollama":
            yield {"type": "error", "message": f"Cannot connect to Ollama at {get_ollama_url()}. Is Ollama running?"}
        else:
            yield {"type": "error", "message": f"Cannot connect to {provider} API"}
    except Exception as e:
        yield {"type": "error", "message": f"Unexpected error: {str(e)}"}


# ==================== 文件导入辅助 ====================


async def process_import(content: str, filename: str) -> dict:
    """使用 AI 处理导入的文件内容，生成摘要和标签后保存"""
    import asyncio

    truncated = content[:8000]
    prompt = f"请将以下来自文件「{filename}」的内容保存到知识库。为其生成准确的摘要和标签。\n\n{truncated}"

    if get_provider() == "ollama":
        # Ollama: simple approach without tool_choice
        entry = knowledge_ops.create_entry(
            content=content,
            summary=content[:100].replace("\n", " "),
            entry_type="note",
            tags=[],
            source=f"imported:{filename}",
        )
        # Try to enhance with AI
        try:
            async for chunk in _ollama_stream(prompt, []):
                pass  # Let AI process; it should call save_entry
        except Exception:
            pass
        return entry

    # Anthropic: use tool_choice to force save_entry
    def _sync_call():
        _check_api_key()
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=get_model(),
            max_tokens=1024,
            system="你是知识库助手。分析导入的文件内容，调用 save_entry 工具保存它。",
            tools=[TOOLS[0]],  # save_entry only
            tool_choice={"type": "tool", "name": "save_entry"},
            messages=[{"role": "user", "content": prompt}],
        )
        for block in response.content:
            if block.type == "tool_use":
                return block.input
        return None

    try:
        tool_input = await asyncio.to_thread(_sync_call)
    except (RuntimeError, Exception):
        tool_input = None

    if tool_input:
        entry = knowledge_ops.create_entry(
            content=tool_input.get("content", content),
            summary=tool_input.get("summary", content[:100]),
            entry_type=tool_input.get("entry_type", "note"),
            tags=tool_input.get("tags", []),
            source=tool_input.get("source", f"imported:{filename}"),
        )
    else:
        # Fallback: save without AI enhancement
        entry = knowledge_ops.create_entry(
            content=content,
            summary=content[:100].replace("\n", " "),
            entry_type="note",
            tags=[],
            source=f"imported:{filename}",
        )

    return entry
