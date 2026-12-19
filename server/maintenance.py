"""
ChatKB 后台维护线程 — wiki 补编 + 向量补漏，失败不丢、恢复后自动补上。

为什么需要它：
- 早先每条归档各开一个线程编译，失败只打一行 SKIP 就丢了。2026-09-29 Ollama 停掉后
  一个月 299 条归档没进 wiki，向量也没建，没有任何地方报警。
- 现在只有这一个线程顺序编译（编译会读写 wiki/index.md，并发会互相覆盖），
  待编译清单每轮从磁盘重新算，进程重启、断网恢复后自然续上。

待编译 = raw/ 下既没被 wiki 页面引用为来源、也不在 data/recompile.done、也不在 data/compile_skipped 的文件。
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from datetime import datetime, timezone

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(_PROJECT_ROOT, "raw")
WIKI_DIR = os.path.join(_PROJECT_ROOT, "wiki")
DONE_PATH = os.path.join(_PROJECT_ROOT, "data", "recompile.done")        # 每行一个编译成功的 raw 文件名
SKIPPED_PATH = os.path.join(_PROJECT_ROOT, "data", "compile_skipped")    # 每行一个反复编译失败、已放弃的 raw 文件名

_SOURCE_RE = re.compile(r"raw/([^\s,*)\]]+\.md)")

RETRY_BASE_SECONDS = 300      # 服务不可用时的首次退避，之后翻倍
RETRY_MAX_SECONDS = 3600
IDLE_SECONDS = 1800           # 没活干时多久醒一次（顺带补向量）
MAX_FILE_ATTEMPTS = 3         # 同一条 raw 因内容原因失败几次后放弃

_wake = threading.Event()
_lock = threading.Lock()
_thread: threading.Thread | None = None
_state: dict = {
    "pending": None,              # None = 还没算过
    "last_ok_at": None,
    "last_error": None,
    "last_error_at": None,
    "consecutive_failures": 0,    # 服务不可用的连续次数，成功一次清零
    "skipped": 0,
    "vector_missing": None,
    "vector_error": None,
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_lines(path: str) -> set[str]:
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def _append_line(path: str, line: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def cited_raw_files() -> set[str]:
    """扫全部 wiki 页面，收集页脚 '来源: raw/xxx.md' 里出现过的文件名。"""
    cited = set()
    for dirpath, _, names in os.walk(WIKI_DIR):
        for name in names:
            if name.endswith(".md"):
                with open(os.path.join(dirpath, name), encoding="utf-8", errors="replace") as f:
                    cited.update(_SOURCE_RE.findall(f.read()))
    return cited


def pending_raw_files() -> list[str]:
    """按文件名（即时间）升序返回待编译的 raw 文件名。"""
    if not os.path.isdir(RAW_DIR):
        return []
    all_raw = sorted(n for n in os.listdir(RAW_DIR) if n.endswith(".md"))
    skip = cited_raw_files() | _read_lines(DONE_PATH) | _read_lines(SKIPPED_PATH)
    return [n for n in all_raw if n not in skip]


def mark_done(name: str):
    """编译器写的"来源"未必是当前文件名（重复归档会引用 _1 副本），只靠引用判断会反复重编，所以成功一条记一条。"""
    _append_line(DONE_PATH, name)


def notify():
    """有新 raw 归档时调用，唤醒维护线程。"""
    _wake.set()


def status() -> dict:
    with _lock:
        return dict(_state)


def _set(**kwargs):
    with _lock:
        _state.update(kwargs)


def _compile_trigger_auto() -> bool:
    from .llm_router import get_llm_config
    return get_llm_config().get("compile_trigger") == "auto"


def compile_one(name: str, attempts: dict[str, int]) -> float:
    """编译一条 raw，更新状态；返回下一轮之前要等待的秒数（0 = 立刻继续）。"""
    from .wiki_compiler import compile_new

    started = time.time()
    try:
        result = asyncio.run(compile_new(f"raw/{name}"))
    except Exception as e:  # compile_new 自己会兜异常，这里防的是事件循环层面的意外
        result = {"success": False, "error": repr(e), "retryable": True, "updates": []}

    if result["success"]:
        mark_done(name)
        attempts.pop(name, None)
        _set(last_ok_at=_now(), consecutive_failures=0)
        print(f"[Maintenance] compiled {name} in {time.time() - started:.0f}s -> {len(result['updates'])} pages")
        return 0

    error = (result.get("error") or "unknown")[:300]
    _set(last_error=f"{name}: {error}", last_error_at=_now())

    if result.get("retryable"):
        failures = status()["consecutive_failures"] + 1
        _set(consecutive_failures=failures)
        wait = min(RETRY_BASE_SECONDS * 2 ** (failures - 1), RETRY_MAX_SECONDS)
        print(f"[Maintenance] compile unavailable ({failures}x), retry in {wait}s: {error}")
        return wait

    attempts[name] = attempts.get(name, 0) + 1
    print(f"[Maintenance] compile failed for {name} ({attempts[name]}/{MAX_FILE_ATTEMPTS}): {error}")
    if attempts[name] >= MAX_FILE_ATTEMPTS:
        _append_line(SKIPPED_PATH, name)
        attempts.pop(name, None)
        with _lock:
            _state["skipped"] += 1
        print(f"[Maintenance] gave up on {name}, listed in data/compile_skipped")
    return 0


def reconcile_vectors():
    """把数据库里有、向量库里没有的条目补进去（Ollama 停机期间入库的条目会漏建）。"""
    from . import knowledge_ops, vector_store
    from .database import get_connection

    try:
        conn = get_connection()
        try:
            db_ids = [r["id"] for r in conn.execute("SELECT id FROM entries").fetchall()]
        finally:
            conn.close()
        indexed = vector_store.indexed_ids()
        missing = [i for i in db_ids if i not in indexed]
        _set(vector_missing=len(missing))
        for entry_id in missing:
            entry = knowledge_ops.get_entry_by_id(entry_id)
            if entry:
                vector_store.add_entry(entry_id, entry["content"], entry.get("summary") or "",
                                       entry.get("tags") or [], category=entry.get("category"))
        if missing:
            print(f"[Maintenance] re-embedded {len(missing)} entries missing from the vector index")
        _set(vector_missing=0, vector_error=None)
    except Exception as e:
        _set(vector_error=f"{e!r}"[:300])
        print(f"[Maintenance] vector reconcile failed: {e!r}")


def _loop():
    attempts: dict[str, int] = {}
    reconcile_vectors()
    while True:
        wait = IDLE_SECONDS
        try:
            pending = pending_raw_files() if _compile_trigger_auto() else []
            _set(pending=len(pending))
            if pending:
                wait = compile_one(pending[0], attempts)
            else:
                reconcile_vectors()
        except Exception as e:  # 维护线程不能死
            print(f"[Maintenance] loop error: {e!r}")
            _set(last_error=f"loop: {e!r}"[:300], last_error_at=_now())
        if wait:
            _wake.wait(wait)
            _wake.clear()


def start():
    """服务启动时调用一次；重复调用无副作用。"""
    global _thread
    if _thread and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="chatkb-maintenance", daemon=True)
    _thread.start()
