"""
补编历史 raw 文件：把从未被任何 wiki 页面引用为来源的 raw/*.md 逐个送去编译。

服务运行时维护线程（server/maintenance.py）会自动做同样的事；本脚本只用于服务停着时手动补编，
或用 --dry-run 看待编译清单。**服务在跑时不要执行编译**：两边同时写 wiki/index.md 会互相覆盖。

用法：
    python recompile_backlog.py --dry-run     # 只列出待编译清单
    python recompile_backlog.py               # 顺序编译，进度写 data/recompile.log
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import server.main  # noqa: E402  加载 .env 里的 API key
from server.maintenance import RAW_DIR, mark_done, pending_raw_files  # noqa: E402
from server.wiki_compiler import compile_new  # noqa: E402

LOG_PATH = os.path.join(ROOT, "data", "recompile.log")


def log(msg: str):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="最多编译几条，0 为不限")
    args = parser.parse_args()

    pending = pending_raw_files()
    if args.limit:
        pending = pending[: args.limit]
    print(f"raw 总数 {len(os.listdir(RAW_DIR))}，待编译 {len(pending)}")
    if args.dry_run:
        for n in pending:
            print("  ", n)
        return

    ok = fail = 0
    started = time.time()
    for i, name in enumerate(pending, 1):
        t = time.time()
        try:
            result = asyncio.run(compile_new(f"raw/{name}"))
        except Exception as e:  # 单条崩了不影响后面
            result = {"success": False, "error": repr(e), "updates": []}
        elapsed = time.time() - t
        if result["success"]:
            ok += 1
            mark_done(name)
            log(f"[{i}/{len(pending)}] OK   {elapsed:5.0f}s {name} -> {len(result['updates'])} pages")
        else:
            fail += 1
            log(f"[{i}/{len(pending)}] FAIL {elapsed:5.0f}s {name}: {(result.get('error') or '')[:160]}")
    log(f"DONE ok={ok} fail={fail} total={time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
