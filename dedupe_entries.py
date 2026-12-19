"""
清理库里内容完全相同的归档：同一 content_hash 的一组只留最早那条，其余从 entries / entry_tags /
relations / entries_fts / 向量索引里删掉。raw/ 目录是只追加的原始镜像，不动。

    python dedupe_entries.py --dry-run   # 只列出重复组
    python dedupe_entries.py             # 执行
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from server import vector_store  # noqa: E402
from server.database import get_connection, init_db  # noqa: E402


def duplicate_groups(conn) -> list[list[dict]]:
    rows = conn.execute(
        "SELECT id, summary, created_at, content_hash FROM entries "
        "WHERE content_hash IN (SELECT content_hash FROM entries GROUP BY content_hash HAVING COUNT(*) > 1) "
        "ORDER BY content_hash, created_at"
    ).fetchall()
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["content_hash"], []).append(dict(r))
    return list(groups.values())


def delete_entry(conn, entry_id: str):
    conn.execute("DELETE FROM entry_tags WHERE entry_id = ?", (entry_id,))
    conn.execute("DELETE FROM relations WHERE source_id = ? OR target_id = ?", (entry_id, entry_id))
    conn.execute("DELETE FROM entries_fts WHERE entry_id = ?", (entry_id,))
    conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
    vector_store.remove_entry(entry_id)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    init_db()  # 确保 content_hash 列存在并已回填
    conn = get_connection()
    try:
        groups = duplicate_groups(conn)
        print(f"重复组 {len(groups)}，多余条目 {sum(len(g) - 1 for g in groups)}")
        removed = 0
        for g in groups:
            keep, extras = g[0], g[1:]
            print(f"  保留 {keep['created_at'][:16]} {keep['id'][:8]}  {keep['summary'][:50]}")
            for e in extras:
                print(f"    删除 {e['created_at'][:16]} {e['id'][:8]}")
                if not args.dry_run:
                    delete_entry(conn, e["id"])
                    removed += 1
        if not args.dry_run:
            conn.commit()
            print(f"已删除 {removed} 条，剩余 {conn.execute('SELECT COUNT(*) FROM entries').fetchone()[0]} 条")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
