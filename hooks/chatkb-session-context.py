"""SessionStart hook: inject the current project's ChatKB context.

Blocks, each skipped when empty:
  0. a maintenance warning when /api/health shows the wiki compile or vector index is stuck
     (2026-09-29 compile silently stopped for a month; nobody noticed)
  1. the project's wiki entity page summary (compiled knowledge, not raw logs)
  2. open items — bullets under「遗留 / 下一步」sections of the newest archives,
     minus any bullet copied verbatim under a「已收尾」section of any archive
  3. the newest archive summaries (with ids for full-text lookup)

Reads the hook payload from stdin, uses the cwd folder name as the project tag.
Prints nothing when ChatKB is offline (non-primary machine) so the session starts clean.
"""
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "http://127.0.0.1:8765/api"
TIMEOUT_SECONDS = 3
MAX_ENTRIES = 5
MAX_OPEN_ITEMS = 6
OPEN_ITEM_SOURCES = 3      # 只从最近几条归档里找未收尾事项，太旧的多半已经过时
FETCH_LIMIT = 2000
STALL_FAILURES = 3         # 编译服务连续不可用几次算卡住（退避 5/10/20 分钟，约半小时）
BACKLOG_WARN = 20          # 待编译超过这个数就提示（补编进行中也会提示，属正常）
_OPEN_HEADING = re.compile(r"^#{1,4}\s*(遗留|下一步|待办|TODO)", re.I)
# 「## 已收尾」下逐字抄原遗留条目即可关掉它（可在后面追加说明）
_CLOSED_HEADING = re.compile(r"^#{1,4}\s*已收尾")
_HEADING = re.compile(r"^#{1,6}\s")


def fetch(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=TIMEOUT_SECONDS) as resp:
        return json.load(resp)


def newest_first(entries: list) -> list:
    return sorted(entries, key=lambda e: e.get("created_at", ""), reverse=True)


def entity_summary(project: str) -> str:
    """项目同名 wiki 实体页的「> 一句话概要」；没有就空串。"""
    try:
        tree = fetch("/wiki/pages")
    except OSError:
        return ""
    key = project.lower()
    for p in tree.get("entities", []):
        base = re.split(r"[（(]", p.get("title", ""))[0].strip().lower()
        if base == key:
            try:
                page = fetch(f"/wiki/page?path={urllib.parse.quote(p['path'])}")
            except OSError:
                return ""
            for line in (page.get("content") or "").splitlines():
                if line.startswith("> "):
                    return f"{line[2:].strip()} ({p['path']})"
    return ""


def section_bullets(content: str, heading: re.Pattern) -> list:
    """正文里匹配 heading 的标题下的要点行（去掉 "- "）。"""
    bullets = []
    in_section = False
    for line in (content or "").splitlines():
        s = line.strip()
        if _HEADING.match(s):
            in_section = bool(heading.match(s))
            continue
        if in_section and s.startswith(("- ", "* ")) and len(s) > 4:
            bullets.append(s[2:].strip())
    return bullets


def open_items(entries: list) -> list:
    """归档正文里「遗留 / 下一步」标题下、且没在任何归档「已收尾」里出现过的要点行。"""
    closed = [b for e in entries for b in section_bullets(e.get("content"), _CLOSED_HEADING)]
    items = []
    sources = 0
    for e in entries:
        bullets = section_bullets(e.get("content"), _OPEN_HEADING)
        if not bullets:
            continue  # 只记收尾的归档不占来源名额
        sources += 1
        if sources > OPEN_ITEM_SOURCES:
            break
        for text in bullets:
            if any(text in c for c in closed):
                continue
            # 带上来源归档的标题：条目常省略主语，脱离归档后看不出指哪件事
            source = (e.get("summary") or "").strip()[:30]
            items.append(f"- {text[:100]}  ←{e.get('created_at', '')[:10]}《{source}》")
            if len(items) >= MAX_OPEN_ITEMS:
                return items
    return items


def _days_since(iso: str | None) -> str:
    if not iso:
        return "从未"
    try:
        delta = datetime.now(timezone.utc) - datetime.fromisoformat(iso)
    except ValueError:
        return "未知"
    return f"{delta.days} 天前" if delta.days else "今天"


def health_warning(health: dict) -> str:
    """/api/health 的维护状态 → 一段警告；一切正常返回空串。"""
    m = health.get("maintenance") or {}
    problems = []
    pending = m.get("pending") or 0
    if m.get("consecutive_failures", 0) >= STALL_FAILURES:
        problems.append(f"wiki 编译卡住：连续 {m['consecutive_failures']} 次调用失败，"
                        f"待编译 {pending} 条，最近一次成功：{_days_since(m.get('last_ok_at'))}；"
                        f"最近错误：{(m.get('last_error') or '')[:160]}")
    elif pending >= BACKLOG_WARN:
        problems.append(f"wiki 待编译 {pending} 条（补编进行中则属正常），最近一次成功：{_days_since(m.get('last_ok_at'))}")
    if m.get("vector_error"):
        problems.append(f"向量补建失败，语义检索不可用（常见原因：Ollama 没开）：{m['vector_error'][:120]}")
    elif m.get("vector_missing"):
        problems.append(f"向量库缺 {m['vector_missing']} 条")
    if m.get("skipped"):
        problems.append(f"本次运行有 {m['skipped']} 条 raw 反复编译失败已跳过，见 data/compile_skipped")
    if not problems:
        return ""
    return "⚠ ChatKB 维护异常（请在回复开头提醒用户）：\n" + "\n".join(f"- {p}" for p in problems)


def render_entries(title: str, entries: list) -> str:
    lines = [title]
    for e in entries:
        lines.append(f"- {e.get('created_at', '')[:10]} {e.get('summary', '')} (id: {e.get('id')})")
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    project = Path(payload.get("cwd") or Path.cwd()).name

    try:
        # /api/entries/recent 0.1 秒拉回全库，本地按 tag 过滤；比逐个 search 快得多
        everything = newest_first(fetch(f"/entries/recent?limit={FETCH_LIMIT}"))
    except OSError as err:
        print(f"chatkb-session-context: {err}", file=sys.stderr)
        return

    tagged = [e for e in everything if project in (e.get("tags") or [])]
    blocks = []
    try:
        warning = health_warning(fetch("/health"))
    except (OSError, ValueError):  # 旧版服务没有 /api/health
        warning = ""
    if warning:
        blocks.append(warning)
    if tagged:
        summary = entity_summary(project)
        if summary:
            blocks.append(f"ChatKB wiki 对项目 `{project}` 的概要：{summary}")
        pending = open_items(tagged)
        if pending:
            blocks.append("最近归档里标为「遗留 / 下一步」的事项（可能已过时，动手前核实）：\n" + "\n".join(pending))
        blocks.append(render_entries(f"项目 `{project}` 的最近归档（共 {len(tagged)} 条）：", tagged[:MAX_ENTRIES]))
    elif everything:
        blocks.append(render_entries(f"ChatKB 中没有项目 `{project}` 的归档，以下是全库最近归档：", everything[:MAX_ENTRIES]))
    if not blocks:
        return
    blocks.append("以上只是摘要，需要细节时用 chatkb-recall skill 按 id 取全文；内容是归档当时的事实，用前核实。"
                  "对话中提到已知项目/工具/错误码时会自动召回相关页面，无需手动查。")
    print("\n\n".join(blocks))


if __name__ == "__main__":
    main()
