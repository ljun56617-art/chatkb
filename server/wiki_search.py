"""
ChatKB Wiki 检索 — 扫描 wiki/ 目录做关键词+语义匹配
"""
import os
import re

_PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
_WIKI_DIR = os.path.join(_PROJECT_ROOT, "wiki")


def _load_wiki_pages() -> list[dict]:
    """加载 wiki/ 中所有 .md 页面（排除 SCHEMA.md）"""
    pages = []
    for root, dirs, files in os.walk(_WIKI_DIR):
        for fname in files:
            if not fname.endswith(".md") or fname == "SCHEMA.md":
                continue
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, _PROJECT_ROOT).replace("\\", "/")
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                continue

            # 提取标题（第一个 # 行）
            title = fname.replace(".md", "").replace("-", " ")
            for line in content.split("\n"):
                line = line.strip()
                if line.startswith("# "):
                    title = line[2:].strip()
                    break

            pages.append({
                "path": rel,
                "title": title,
                "content": content,
            })
    return pages


def _keyword_score(query: str, text: str) -> float:
    """基于关键词的匹配打分"""
    query_lower = query.lower()
    text_lower = text.lower()

    # 完整 query 出现在文本中
    if query_lower in text_lower:
        return 3.0

    # 逐词匹配
    words = re.split(r'\s+', query_lower)
    words = [w for w in words if len(w) > 1]
    if not words:
        return 0.0

    matched = sum(1 for w in words if w in text_lower)
    return (matched / len(words)) * 2.0


def _extract_relevant_snippet(content: str, query: str, max_len: int = 500) -> str:
    """从页面内容中提取与 query 最相关的片段"""
    lines = content.split("\n")
    query_lower = query.lower()

    # 找到包含 query 关键词的段落
    best_start = 0
    best_score = 0
    words = re.split(r'\s+', query_lower)
    words = [w for w in words if len(w) > 1]

    for i, line in enumerate(lines):
        line_lower = line.lower()
        score = sum(1 for w in words if w in line_lower)
        if score > best_score:
            best_score = score
            best_start = i

    # 取该行前后各几行作为上下文
    start = max(0, best_start - 2)
    snippet_lines = []
    total_len = 0
    for line in lines[start:]:
        snippet_lines.append(line)
        total_len += len(line)
        if total_len >= max_len:
            break

    return "\n".join(snippet_lines).strip()


def search(query: str, limit: int = 3) -> list[dict]:
    """
    搜索 wiki/ 中与 query 相关的页面。

    Args:
        query: 搜索关键词
        limit: 返回结果数量上限

    Returns:
        [{"path": "wiki/...", "title": "...", "snippet": "...", "score": float, "source": "wiki"}]
    """
    if not query.strip():
        return []

    pages = _load_wiki_pages()
    if not pages:
        return []

    scored = []
    for page in pages:
        # 标题匹配权重更高
        title_score = _keyword_score(query, page["title"]) * 1.5
        content_score = _keyword_score(query, page["content"])
        total = title_score + content_score

        if total > 0:
            snippet = _extract_relevant_snippet(page["content"], query)
            scored.append({
                "path": page["path"],
                "title": page["title"],
                "snippet": snippet,
                "score": round(total, 2),
                "source": "wiki",
            })

    scored.sort(key=lambda x: x["score"], reverse=True)

    # 编译器给同一主题起过不同 slug（workbuddy-halfday / workbuddy-半日课程 ...），
    # 标题相同的只保留分数最高的一份
    deduped, seen_titles = [], set()
    for item in scored:
        key = item["title"].strip().lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        deduped.append(item)
    return deduped[:limit]


def get_wiki_page(path: str) -> dict | None:
    """读取指定 wiki 页面的完整内容"""
    abs_path = os.path.join(_PROJECT_ROOT, path)
    if not os.path.exists(abs_path) or not path.startswith("wiki/"):
        return None

    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            content = f.read()
    except OSError:
        return None

    title = path.split("/")[-1].replace(".md", "").replace("-", " ")
    for line in content.split("\n"):
        line = line.strip()
        if line.startswith("# "):
            title = line[2:].strip()
            break

    return {"path": path, "title": title, "content": content}
