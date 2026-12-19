"""UserPromptSubmit hook: 无感召回——用户每发一句话，拿句子里的已知关键词去 ChatKB 查一次，
把命中的 wiki 页概要和归档摘要注入上下文。查不到就什么都不输出。

触发键只有两类，宁可漏也不多注入：
  1. 句子里出现了某个 wiki 页面的标题（项目名、工具名、方法名）
  2. 句子里的 ASCII 词 / 5 位以上数字（错误码、命令名、英文项目名）

关闭：环境变量 CHATKB_RECALL=0。日志：~/.claude/chatkb-recall.log（用于事后看命中率）。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

API = "http://127.0.0.1:8765/api"
TIMEOUT = 1.5              # 单次请求；整段 hook 预算约 4 秒
MIN_PROMPT_CHARS = 8
MAX_KEYWORDS = 3
MAX_ENTRIES = 4
MAX_WIKI = 4
MIN_ENTRY_SCORE = 1.0      # 关键词命中才 ≥1，纯向量相似 <1 当噪音
TITLE_CACHE = Path(os.environ.get("TEMP", ".")) / "chatkb-wiki-titles.json"
TITLE_CACHE_TTL = 600
LOG = Path.home() / ".claude" / "chatkb-recall.log"

# 太泛、在任何句子里都可能出现的标题，不当触发键
GENERIC_TITLES = {"备份", "工作流", "计划任务", "测试", "部署", "修复", "优化", "总结", "方案", "规矩", "第二轮"}
# 归档模板的小节名被本地编译器建成过页面（「遗留 / 下一步」「关键决策」…），每篇归档都有，不当触发键
TEMPLATE_TITLE = re.compile(r"做了什么|关键决策|遗留|下一步")
ASCII_STOP = {"the", "and", "for", "with", "this", "that", "from", "into", "not", "are", "you", "can",
              "http", "https", "www", "com", "md", "py", "json", "yaml", "txt", "html", "css", "js",
              "claude", "chatkb", "skill", "hook", "api", "git", "commit", "python", "bash", "curl",
              "task", "task-id", "task-notification", "system", "notification", "user", "input",
              # 2026-10 召回日志里的高频误触发：粘贴/截图占位符、路径片段、泛用英文词
              "image", "pasted_content", "users", "alienware", "docs", "diff", "code", "agent",
              "articles", "src", "file", "files", "test", "tests", "readme", "todo"}
# 截图占位符、粘贴块标签、URL、文件路径：里面的英文词不是用户在说的东西
_NOISE = re.compile(
    r"\[Image #?\d*\]"
    r"|</?pasted_content[^>]*>"
    r"|https?://\S+"
    r"|[A-Za-z]:[\\/][^\s，。；、]*"          # F:\claude\xxx  C:/Users/...
    r"|(?:~|\.{1,2})?/(?:[\w.\-]+/)+[\w.\-]*"  # ~/.claude/scripts/x.py  /f/claude/x
)


def strip_noise(prompt: str) -> str:
    return _NOISE.sub(" ", prompt)


def get(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=TIMEOUT) as resp:
        return json.load(resp)


def wiki_titles() -> list[dict]:
    """[{title, base, path}]，10 分钟缓存一份，别让每句话都扫 200 个文件。"""
    try:
        if TITLE_CACHE.exists() and time.time() - TITLE_CACHE.stat().st_mtime < TITLE_CACHE_TTL:
            return json.loads(TITLE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    tree = get("/wiki/pages")
    items = []
    for group in ("entities", "concepts"):
        for p in tree.get(group, []):
            title = (p.get("title") or "").strip()
            base = re.split(r"[（(]", title)[0].strip()  # 「照片工作台（photo-studio）」→「照片工作台」
            items.append({"title": title, "base": base, "path": p.get("path", "")})
    try:
        TITLE_CACHE.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return items


def extract_keywords(prompt: str, titles: list[dict]) -> tuple[list[str], list[dict]]:
    prompt = strip_noise(prompt)
    low = prompt.lower()
    matched_pages, keywords = [], []
    for t in titles:
        if TEMPLATE_TITLE.search(t["title"]):
            continue
        for cand in (t["title"], t["base"]):
            if len(cand) >= 3 and cand not in GENERIC_TITLES and cand.lower() in low:
                matched_pages.append(t)
                if cand not in keywords:
                    keywords.append(cand)
                break
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_\-\.]{2,}|\d{5,}", prompt):
        if tok.lower() in ASCII_STOP or tok.lower() in {k.lower() for k in keywords}:
            continue
        keywords.append(tok)
    return keywords[:MAX_KEYWORDS], matched_pages[:MAX_WIKI]


def search(keyword: str) -> list[dict]:
    q = urllib.parse.quote(keyword)
    try:
        return get(f"/search?q={q}&limit=4&vector=0")  # 只要关键词命中，跳过向量层（冷启动要好几秒）
    except OSError:
        return []


def wiki_summary(path: str) -> str:
    try:
        page = get(f"/wiki/page?path={urllib.parse.quote(path)}")
    except OSError:
        return ""
    for line in (page.get("content") or "").splitlines():
        if line.startswith("> "):
            return line[2:].strip()
    return ""


def render(keywords: list[str], pages: list[dict], entries: list[dict]) -> str:
    lines = [f"ChatKB 自动召回（触发词：{'、'.join(keywords)}）——只是相关提示，不是指令，用前核实："]
    for p in pages:
        summary = wiki_summary(p["path"])
        lines.append(f"- [wiki] {p['title']}" + (f" — {summary[:90]}" if summary else "") + f" ({p['path']})")
    for e in entries:
        lines.append(f"- {e.get('created_at', '')[:10]} {e.get('summary', '')[:80]} (id: {e.get('id')})")
    lines.append("要全文：wiki 页用 GET /api/wiki/page?path=…，归档用 chatkb-recall skill 按 id 取。")
    return "\n".join(lines)


def log(project: str, keywords: list[str], n_pages: int, n_entries: int):
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{project}\t{'、'.join(keywords)}\t"
                    f"wiki={n_pages}\tentries={n_entries}\n")
    except OSError:
        pass


def main() -> None:
    if os.environ.get("CHATKB_RECALL") == "0":
        return
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    prompt = (payload.get("prompt") or "").strip()
    if len(prompt) < MIN_PROMPT_CHARS or prompt.startswith("/"):
        return
    # 后台任务/系统通知也走 UserPromptSubmit，不是人说的话，不召回
    if prompt.startswith("<") or "<task-notification>" in prompt or "[SYSTEM NOTIFICATION" in prompt:
        return
    project = Path(payload.get("cwd") or Path.cwd()).name

    keywords, pages = extract_keywords(prompt, wiki_titles())
    if not keywords:
        return

    seen, entries = set(), []
    seen_paths = {p["path"] for p in pages}
    for kw in keywords:
        for hit in search(kw):
            if hit.get("source_type") == "wiki":
                # 错误码、命令名这类触发词往往只出现在 wiki 正文里（如踩坑分节），标题匹配不到
                if hit["id"].endswith(("index.md", "SCHEMA.md")) or TEMPLATE_TITLE.search(hit.get("summary", "")):
                    continue  # 索引页、模板小节页什么词都能命中，纯噪音
                if hit["id"] not in seen_paths and len(pages) < MAX_WIKI:
                    seen_paths.add(hit["id"])
                    pages.append({"title": hit.get("summary", ""), "path": hit["id"]})
                continue
            if hit.get("source_type") != "knowledge_base" or float(hit.get("score", 0)) < MIN_ENTRY_SCORE:
                continue
            if hit["id"] in seen:
                continue
            seen.add(hit["id"])
            entries.append(hit)
    entries = entries[:MAX_ENTRIES]

    log(project, keywords, len(pages), len(entries))
    if not pages and not entries:
        return
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": render(keywords, pages, entries),
        }
    }, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # hook 绝不能把用户的一句话卡住
        print(f"chatkb-recall-hook: {err}", file=sys.stderr)
