"""按 config.yaml 当前的 vector 配置，从 SQLite 全量重建向量索引。

    python reindex_vectors.py

换嵌入模型后必须跑一次；collection 名带模型后缀，旧索引不会被覆盖。
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from server import vector_store  # noqa: E402
from server.database import get_connection  # noqa: E402


def load_entries() -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute("SELECT id, content, summary, category FROM entries").fetchall()
        tags = {}
        for r in conn.execute("SELECT et.entry_id, t.name FROM entry_tags et JOIN tags t ON t.id = et.tag_id"):
            tags.setdefault(r["entry_id"], []).append(r["name"])
        return [{"id": r["id"], "content": r["content"], "summary": r["summary"] or "",
                 "category": r["category"] or "daily", "tags": tags.get(r["id"], [])} for r in rows]
    finally:
        conn.close()


def main():
    entries = load_entries()
    print(f"embedding = {vector_store.describe_embedding()}，条目 {len(entries)}")
    t = time.time()
    vector_store.reindex_all(entries)
    print(f"完成：{vector_store.count()} 条入索引，{time.time() - t:.1f}s")


if __name__ == "__main__":
    main()
