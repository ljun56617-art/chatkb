"""
ChatKB Wiki 编译引擎 — 调用大模型（默认 DeepSeek）将 raw 内容编译为 wiki 页面
"""
import json
import os
import re
from datetime import datetime, timezone

from .llm_router import CompileUnavailable, compile_json, compile_text  # compile_text 供 health_check 用

_MAX_UPDATES = 3  # 与 schema 的 maxItems 一致；DeepSeek JSON 模式不强制 schema，代码里再截一次

# 编译结果的结构，作为 tool 的 input_schema 交给 API 强制约束
_UPDATES_SCHEMA = {
    "type": "object",
    "properties": {
        "updates": {
            "type": "array",
            # 一条 raw 最多动 3 页：小模型不设上限会按要点拆成七八个碎片页
            "maxItems": _MAX_UPDATES,
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "wiki/ 下的相对路径，如 wiki/concepts/xxx.md"},
                    "action": {"type": "string", "enum": ["create", "update"]},
                    "content": {"type": "string", "description": "完整的 markdown 页面内容"},
                },
                "required": ["path", "action", "content"],
            },
        }
    },
    "required": ["updates"],
}


_PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
_WIKI_DIR = os.path.join(_PROJECT_ROOT, "wiki")
_PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "prompts")


def _read_file(path: str) -> str:
    """安全读取文件，不存在返回空字符串"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (FileNotFoundError, OSError):
        return ""


def _read_schema() -> str:
    return _read_file(os.path.join(_WIKI_DIR, "SCHEMA.md"))


def _read_index() -> str:
    return _read_file(os.path.join(_WIKI_DIR, "index.md"))


def _read_compile_prompt() -> str:
    return _read_file(os.path.join(_PROMPTS_DIR, "compile.md"))


def _page_meta(path: str) -> tuple[str, str]:
    """取页面的 `# 标题` 与第一行 `> 一句话概要`；缺失时退化为文件名 / 空串。"""
    title, summary = "", ""
    for line in _read_file(path).splitlines():
        s = line.strip()
        # 小模型偶尔把标题写成 ## 甚至 ###，首个任意级别的标题都算标题
        if not title and re.match(r"^#{1,6}\s+\S", s):
            title = s.lstrip("#").strip()
        elif title and not summary and s.startswith("> "):
            summary = s[2:].strip()
        if title and summary:
            break
    if not title:
        title = os.path.splitext(os.path.basename(path))[0]
    return title, summary


def _index_section(dir_name: str) -> list[str]:
    """一个目录下所有页面的索引行，按标题去重（编译器给同一主题起过多个 slug）。"""
    folder = os.path.join(_WIKI_DIR, dir_name)
    if not os.path.isdir(folder):
        return []
    lines, seen = [], set()
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".md"):
            continue
        title, summary = _page_meta(os.path.join(folder, name))
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"- [[{title}]] — {summary}" if summary else f"- [[{title}]]")
    return lines


_SHRINK_RATIO = 0.8  # update 内容短于原页的这个比例就视为缩水，改追加


def _norm_title(title: str) -> str:
    return re.sub(r"[\s_\-]+", "", title).lower()


def _title_of(content: str) -> str:
    for line in content.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def _find_page_by_title(title: str) -> str | None:
    """在 concepts/ entities/ 里找标题相同（忽略大小写/空格/连字符）的页面，返回绝对路径。"""
    if not title:
        return None
    key = _norm_title(title)
    for dir_name in ("concepts", "entities"):
        folder = os.path.join(_WIKI_DIR, dir_name)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".md"):
                continue
            abs_path = os.path.join(folder, name)
            if _norm_title(_page_meta(abs_path)[0]) == key:
                return abs_path
    return None


def _append_to_page(old: str, new: str) -> str:
    """把新版正文（去掉标题与概要行）作为补充段追加到原页末尾，原内容一字不丢。"""
    body = []
    for line in new.splitlines():
        s = line.strip()
        if not body and (s.startswith("# ") or s.startswith("> ") or not s):
            continue
        body.append(line)
    return old.rstrip() + "\n\n## 补充\n\n" + "\n".join(body).strip() + "\n"


def _page_inventory() -> str:
    """标题 → 路径 清单。index 里只有标题，模型不知道文件名，update 时会自己编一个新 slug 造成重复页。"""
    lines = []
    for dir_name in ("concepts", "entities"):
        folder = os.path.join(_WIKI_DIR, dir_name)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.endswith(".md"):
                title, _ = _page_meta(os.path.join(folder, name))
                lines.append(f"- {title} → wiki/{dir_name}/{name}")
    return "\n".join(lines) if lines else "（还没有页面）"


def rebuild_index() -> str:
    """
    从 concepts/ 与 entities/ 的页面文件重建 index.md 并写盘，返回内容。
    索引不再由模型输出：让模型每次重写整份索引既慢（几千 tokens）又会丢条目
    （曾出现 58 页只剩 52 条）。
    """
    concepts = _index_section("concepts")
    entities = _index_section("entities")
    today = datetime.now().strftime("%Y-%m-%d")
    body = ["# ChatKB 知识索引", "", "## 概念", "", *concepts, "", "## 实体", "", *entities, "",
            "---", f"*共 {len(concepts) + len(entities)} 篇文章 | 最后更新: {today}*", ""]
    content = "\n".join(body)
    os.makedirs(_WIKI_DIR, exist_ok=True)
    with open(os.path.join(_WIKI_DIR, "index.md"), "w", encoding="utf-8") as f:
        f.write(content)
    return content


def _extract_json(text: str) -> dict | None:
    """从 Claude 响应中提取 JSON，兼容代码块包裹和额外文本"""
    if not text or not text.strip():
        return None

    # 1) 尝试从 ```json ... ``` 中提取
    m = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1).strip(), strict=False)
        except json.JSONDecodeError:
            pass

    # 2) 尝试直接解析整个文本
    stripped = text.strip()
    try:
        return json.loads(stripped, strict=False)
    except json.JSONDecodeError:
        pass

    # 3) 找最外层的 { ... } 括号对（处理嵌套）
    start = stripped.find("{")
    if start != -1:
        depth = 0
        in_string = False
        escape = False
        for i in range(start, len(stripped)):
            c = stripped[i]
            if escape:
                escape = False
                continue
            if c == '\\':
                escape = True
                continue
            if c == '"' and not escape:
                in_string = not in_string
                continue
            if in_string:
                continue
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stripped[start:i + 1], strict=False)
                    except json.JSONDecodeError:
                        break

    print(f"[Wiki Compiler] WARNING: Failed to parse JSON, response preview: {text[:300]}")
    return None


def _dump_failed_response(raw_file_path: str, response: str) -> str:
    """解析失败的完整响应落盘到 data/compile_failures/，返回相对路径；日志里 200 字预览看不出原因。"""
    dump_dir = os.path.join(_PROJECT_ROOT, "data", "compile_failures")
    os.makedirs(dump_dir, exist_ok=True)
    name = os.path.splitext(os.path.basename(raw_file_path))[0][:60] + ".txt"
    path = os.path.join(dump_dir, name)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(response)
    except OSError:
        return "<dump failed>"
    return os.path.relpath(path, _PROJECT_ROOT).replace("\\", "/")


async def compile_new(raw_file_path: str) -> dict:
    """
    编译单个 raw 文件为 wiki 页面。

    Args:
        raw_file_path: raw 文件的相对路径 (如 "raw/20260408_xxx.md")

    Returns:
        {"success": bool, "updates": [...], "error": str | None, "retryable": bool}
        retryable=True 表示编译服务整体不可用（与这条 raw 无关），调用方应稍后重试同一条
    """
    abs_path = os.path.join(_PROJECT_ROOT, raw_file_path)
    raw_content = _read_file(abs_path)
    if not raw_content:
        return {"success": False, "updates": [], "error": f"Cannot read {raw_file_path}", "retryable": False}

    schema = _read_schema()
    index = _read_index()
    system_prompt = _read_compile_prompt()
    inventory = _page_inventory()

    # 构建编译 prompt
    prompt = f"""## SCHEMA.md

{schema}

## 当前 index.md

{index}

## 现有页面清单（标题 → 路径；update 已有页面时 path 必须从这里取）

{inventory}

## 新的 raw 文件 ({raw_file_path})

{raw_content}

---

请根据 SCHEMA.md 的规则，分析上面的 raw 内容，生成需要创建或更新的 wiki 页面。
输出严格的 JSON 格式。"""

    try:
        result = await compile_json(
            prompt=prompt, system=system_prompt,
            tool_name="submit_wiki_updates", schema=_UPDATES_SCHEMA,
        )
    except CompileUnavailable as e:
        return {"success": False, "updates": [], "error": str(e), "retryable": True}
    except RuntimeError as e:
        return {"success": False, "updates": [], "error": str(e), "retryable": False}
    except Exception as e:
        # 未归类的异常（如 SDK 的网络错误）按服务不可用处理：宁可重试，不把好文件当坏文件跳过
        return {"success": False, "updates": [], "error": f"Compile error: {e!r}", "retryable": True}

    if not isinstance(result, dict) or not isinstance(result.get("updates"), list):
        dump = _dump_failed_response(raw_file_path, json.dumps(result, ensure_ascii=False))
        return {
            "success": False,
            "updates": [],
            "error": f"Invalid compile response (full text in {dump}): {str(result)[:200]}",
            "retryable": False,
        }

    # 应用更新
    applied = apply_updates(result["updates"][:_MAX_UPDATES])

    return {"success": True, "updates": applied, "error": None, "retryable": False}


def apply_updates(updates: list[dict]) -> list[dict]:
    """
    将编译结果写入 wiki/ 目录。

    Args:
        updates: [{"path": "wiki/concepts/xxx.md", "action": "create|update", "content": "..."}]

    Returns:
        实际写入的文件列表
    """
    applied = []

    for item in updates:
        path = item.get("path", "")
        content = item.get("content", "")
        action = item.get("action", "create")

        if not path or not content:
            continue

        # 安全检查：确保路径在 wiki/ 下
        if not path.startswith("wiki/"):
            continue

        # 索引由 rebuild_index() 生成，模型输出的 index.md 一律忽略
        if path.replace("\\", "/").rstrip("/") == "wiki/index.md":
            print("[Wiki Compiler] skip model-written index.md (rebuilt from pages instead)")
            continue

        abs_path = os.path.join(_PROJECT_ROOT, path)

        # 模型常按标题自造 slug（WorkBuddy 半日课程.md / workbuddy-halfday.md ...），
        # 同一标题已有页面时一律改写到已有文件，从根上杜绝重复页
        if not os.path.exists(abs_path):
            existing = _find_page_by_title(_title_of(content))
            if existing:
                abs_path = existing
                path = os.path.relpath(abs_path, _PROJECT_ROOT).replace("\\", "/")
                action = "update"
                print(f"[Wiki Compiler] redirect to existing page by title: {path}")

        if action == "create" and os.path.exists(abs_path):
            action = "update"

        # update 时模型给的往往是一份短版全文，直接覆盖会把原页内容丢掉：
        # 明显缩水就把新内容追加到原页末尾，而不是覆盖
        if action == "update" and os.path.exists(abs_path):
            old = _read_file(abs_path)
            if len(content) < _SHRINK_RATIO * len(old):
                content = _append_to_page(old, content)
                action = "append"

        # 确保目录存在
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)

        try:
            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)
            applied.append({"path": path, "action": action})
            print(f"[Wiki Compiler] {action}: {path}")
        except OSError as e:
            print(f"[Wiki Compiler] WARNING: Failed to write {path}: {e}")

    if applied:
        rebuild_index()
    return applied


async def health_check() -> dict:
    """
    让 Claude 扫描 wiki/，找孤立页面/矛盾/缺失页面。

    Returns:
        {"suggestions": [...], "stats": {...}}
    """
    # 收集 wiki 中所有 .md 文件内容
    wiki_pages = {}
    for root, dirs, files in os.walk(_WIKI_DIR):
        for fname in files:
            if not fname.endswith(".md") or fname == "SCHEMA.md":
                continue
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, _PROJECT_ROOT).replace("\\", "/")
            wiki_pages[rel] = _read_file(fpath)

    if not wiki_pages:
        return {
            "suggestions": ["知识库 wiki 为空，请先录入一些知识让编译器生成页面。"],
            "stats": {"total_pages": 0},
        }

    # 构建健康检查 prompt
    pages_summary = ""
    for path, content in wiki_pages.items():
        # 只取前 800 字，避免 prompt 过长
        preview = content[:800]
        pages_summary += f"\n### {path}\n{preview}\n"

    system = "你是知识库健康检查器。分析 wiki 页面，找出问题和改进建议。直接输出纯 JSON，不要包裹在 markdown 代码块中，不要添加任何解释文字。"
    prompt = f"""## Wiki 页面列表

{pages_summary}

---

请分析这些 wiki 页面，检查以下问题：
1. 孤立页面（没有被任何其他页面链接的）
2. 断裂链接（引用了不存在的 [[页面]]）
3. 内容矛盾（不同页面对同一事实的描述不一致）
4. 缺失页面（被多次引用但不存在的概念）
5. 内容过少的页面（需要补充更多信息）

输出 JSON 格式：
{{
  "suggestions": [
    {{"type": "orphan|broken_link|contradiction|missing|thin", "description": "具体描述", "pages": ["相关页面路径"]}}
  ],
  "stats": {{
    "total_pages": 数量,
    "concepts": 数量,
    "entities": 数量,
    "cross_links": 交叉链接数量
  }}
}}"""

    try:
        response = await compile_text(prompt=prompt, system=system)
        result = _extract_json(response)
        if result:
            return result
    except Exception as e:
        return {
            "suggestions": [{"type": "error", "description": f"健康检查失败: {str(e)}", "pages": []}],
            "stats": {"total_pages": len(wiki_pages)},
        }

    return {
        "suggestions": [{"type": "error", "description": "无法解析健康检查结果", "pages": []}],
        "stats": {"total_pages": len(wiki_pages)},
    }


def get_wiki_stats() -> dict:
    """获取 wiki 基本统计信息（不调用 AI）"""
    stats = {"total_pages": 0, "concepts": 0, "entities": 0, "last_updated": None}

    concepts_dir = os.path.join(_WIKI_DIR, "concepts")
    entities_dir = os.path.join(_WIKI_DIR, "entities")

    if os.path.isdir(concepts_dir):
        stats["concepts"] = len([f for f in os.listdir(concepts_dir) if f.endswith(".md")])
    if os.path.isdir(entities_dir):
        stats["entities"] = len([f for f in os.listdir(entities_dir) if f.endswith(".md")])

    stats["total_pages"] = stats["concepts"] + stats["entities"]

    # 最近更新时间
    latest = 0
    for root, dirs, files in os.walk(_WIKI_DIR):
        for fname in files:
            if fname.endswith(".md") and fname != "SCHEMA.md":
                mtime = os.path.getmtime(os.path.join(root, fname))
                if mtime > latest:
                    latest = mtime

    if latest > 0:
        stats["last_updated"] = datetime.fromtimestamp(latest, tz=timezone.utc).isoformat()

    return stats
