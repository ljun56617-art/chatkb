"""
wiki 页面质量体检（只读，不调模型）。

    python wiki_quality_report.py            # 全部页面
    python wiki_quality_report.py --since "2026-09-24 12:10"   # 只看该时刻之后新建的页面

输出：数量与长度分布、疑似泛化短标题、被追加过的页、缺概要/缺来源、近似重复标题、最短的页。
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
WIKI = os.path.join(ROOT, "wiki")

GENERIC_WORDS = {"备份", "工作流", "计划任务", "session", "风格测试", "自动退出", "总结", "方案", "测试", "修复", "优化"}


def pages(since: float | None):
    out = []
    for d in ("concepts", "entities"):
        folder = os.path.join(WIKI, d)
        for n in sorted(os.listdir(folder)):
            if not n.endswith(".md"):
                continue
            p = os.path.join(folder, n)
            if since and os.path.getctime(p) < since:
                continue
            text = open(p, encoding="utf-8", errors="replace").read()
            title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), n)
            summary = next((l[2:].strip() for l in text.splitlines() if l.startswith("> ")), "")
            out.append({
                "path": f"wiki/{d}/{n}", "title": title, "summary": summary, "chars": len(text),
                "appends": text.count("## 补充"), "has_source": "来源" in text,
                "links": len(re.findall(r"\[\[[^\]]+\]\]", text)),
            })
    return out


def norm(t: str) -> str:
    return re.sub(r"[\s_\-（）()【】\[\]:：]+", "", t).lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="只看此时刻后新建的页，如 '2026-09-24 12:10'")
    ap.add_argument("--top", type=int, default=8)
    args = ap.parse_args()
    since = datetime.strptime(args.since, "%Y-%m-%d %H:%M").timestamp() if args.since else None

    ps = pages(since)
    if not ps:
        print("没有页面"); return
    sizes = [p["chars"] for p in ps]
    print(f"页面数 {len(ps)}  概念 {sum(p['path'].startswith('wiki/concepts') for p in ps)}  实体 {sum(p['path'].startswith('wiki/entities') for p in ps)}")
    print(f"字数 中位 {statistics.median(sizes):.0f}  最短 {min(sizes)}  最长 {max(sizes)}  <400 字 {sum(s < 400 for s in sizes)} 页")
    print(f"被追加过的页 {sum(p['appends'] > 0 for p in ps)}（追加段共 {sum(p['appends'] for p in ps)}）  缺概要 {sum(not p['summary'] for p in ps)}  缺来源 {sum(not p['has_source'] for p in ps)}  无交叉链接 {sum(p['links'] == 0 for p in ps)}")

    short_titles = [p for p in ps if len(p["title"]) <= 3 or p["title"] in GENERIC_WORDS]
    print(f"\n疑似泛化/过短标题 {len(short_titles)}：")
    for p in short_titles:
        print(f"  {p['title']:<12} {p['chars']:>5} 字  {p['path']}")

    groups: dict[str, list] = {}
    for p in ps:
        groups.setdefault(norm(p["title"]), []).append(p["path"])
    dups = {k: v for k, v in groups.items() if len(v) > 1}
    print(f"\n标题归一后重复 {len(dups)} 组：")
    for k, v in dups.items():
        print("  ", " | ".join(v))

    # 前缀相同的近似重复（如 seedance-xxx 三连）
    prefix: dict[str, list] = {}
    for p in ps:
        key = norm(p["title"])[:4]
        if len(key) >= 4:
            prefix.setdefault(key, []).append(p["title"])
    near = {k: v for k, v in prefix.items() if len(v) >= 3}
    print(f"\n前 4 字相同的标题簇（可能该合并）{len(near)} 组：")
    for k, v in list(near.items())[: args.top]:
        print("  ", " | ".join(v))

    print(f"\n最短的 {args.top} 页：")
    for p in sorted(ps, key=lambda x: x["chars"])[: args.top]:
        print(f"  {p['chars']:>5} 字  {p['title']}  — {p['summary'][:50]}")


if __name__ == "__main__":
    main()
