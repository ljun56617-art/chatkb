"""
wiki 页面规整（纯程序，不过模型）：
  1. 首个标题不是 H1（模型写成 ## 标题）→ 升为 # 标题
  2. 没有「> 一句话概要」→ 用「核心要点」第一条或第一段正文补一行（截 80 字）
  3. CRLF → LF

    python wiki_fix_pages.py --dry-run
    python wiki_fix_pages.py
"""
from __future__ import annotations

import argparse
import glob
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def derive_summary(lines: list[str]) -> str:
    """概要来源优先级：核心要点第一条 > 第一行普通正文。"""
    in_points = False
    for line in lines:
        s = line.strip()
        if _HEADING.match(s):
            in_points = "核心要点" in s
            continue
        if in_points and s.startswith(("- ", "* ", "1. ")):
            return s.lstrip("-*1. ").strip()[:80]
    for line in lines:
        s = line.strip()
        if s and not _HEADING.match(s) and not s.startswith(("> ", "---", "*来源", "*最后更新", "```", "|")):
            return s.lstrip("-* ").strip()[:80]
    return ""


def fix(text: str) -> tuple[str, list[str]]:
    changes = []
    if "\r\n" in text:
        text = text.replace("\r\n", "\n")
        changes.append("crlf")
    lines = text.split("\n")

    # 1) 首个标题升 H1
    for i, line in enumerate(lines):
        m = _HEADING.match(line.strip())
        if m:
            if len(m.group(1)) > 1:
                lines[i] = f"# {m.group(2)}"
                changes.append(f"h{len(m.group(1))}→h1")
            title_idx = i
            break
    else:
        return "\n".join(lines), changes  # 没有任何标题，不动

    # 2) 补概要
    after = [l.strip() for l in lines[title_idx + 1:title_idx + 4]]
    if not any(l.startswith("> ") for l in after):
        summary = derive_summary(lines[title_idx + 1:])
        if summary:
            lines[title_idx + 1:title_idx + 1] = ["", f"> {summary}"]
            changes.append("summary")

    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out, changes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    stats: dict[str, int] = {}
    touched = 0
    for p in sorted(glob.glob("wiki/concepts/*.md") + glob.glob("wiki/entities/*.md")):
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
        new, changes = fix(text)
        if not changes:
            continue
        touched += 1
        for c in changes:
            stats[c] = stats.get(c, 0) + 1
        if args.dry_run:
            print(f"  {p}: {', '.join(changes)}")
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(new)
    print(f"{'将改动' if args.dry_run else '已改动'} {touched} 页：{stats}")


if __name__ == "__main__":
    main()
