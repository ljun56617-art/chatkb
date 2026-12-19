"""
ChatKB 知识操作层 — CRUD + 混合检索 + 知识整合（Phase 3）
"""
import uuid
import json
from datetime import datetime, timezone

from .database import get_connection, content_hash
from . import maintenance, vector_store
from .raw_manager import archive


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fetch_entry_tags(conn, entry_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT t.name FROM tags t JOIN entry_tags et ON t.id = et.tag_id WHERE et.entry_id = ?",
        (entry_id,),
    ).fetchall()
    return [r["name"] for r in rows]


def _ensure_tags(conn, tag_names: list[str], now: str) -> list[tuple[str, int]]:
    result = []
    for tag_name in tag_names:
        tag_name = tag_name.strip().lstrip("#")
        if not tag_name:
            continue
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag_name,)).fetchone()
        if row:
            tag_id = row["id"]
        else:
            cursor = conn.execute(
                "INSERT INTO tags (name, created_at) VALUES (?, ?)", (tag_name, now)
            )
            tag_id = cursor.lastrowid
        result.append((tag_name, tag_id))
    return result


def create_entry(
    content: str,
    summary: str | None = None,
    entry_type: str = "note",
    tags: list[str] | None = None,
    metadata: dict | None = None,
    source: str | None = None,
    category: str | None = None,
) -> dict:
    """创建知识条目 + FTS索引 + 向量索引。同一份内容已存在时不再新建，返回已有条目并标 duplicate_of。"""
    entry_id = str(uuid.uuid4())
    now = _now()
    cat = category or "daily"
    digest = content_hash(content)
    conn = get_connection()

    try:
        existing = conn.execute(
            "SELECT id, content, summary, entry_type, category, created_at FROM entries "
            "WHERE content_hash = ? ORDER BY created_at LIMIT 1",
            (digest,),
        ).fetchone()
        if existing:
            print(f"[KB] duplicate content, reuse entry {existing['id'][:8]}")
            return {
                "id": existing["id"], "content": existing["content"], "summary": existing["summary"],
                "entry_type": existing["entry_type"], "tags": _fetch_entry_tags(conn, existing["id"]),
                "category": existing["category"], "created_at": existing["created_at"],
                "duplicate_of": existing["id"],
            }

        conn.execute(
            "INSERT INTO entries (id, content, summary, entry_type, metadata, source, created_at, updated_at, "
            "category, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry_id, content, summary, entry_type,
             json.dumps(metadata or {}, ensure_ascii=False), source, now, now, cat, digest),
        )

        tag_names = []
        if tags:
            for name, tag_id in _ensure_tags(conn, tags, now):
                conn.execute(
                    "INSERT OR IGNORE INTO entry_tags (entry_id, tag_id) VALUES (?, ?)",
                    (entry_id, tag_id),
                )
                tag_names.append(name)

        # FTS5
        tags_text = " ".join(tag_names)
        conn.execute(
            "INSERT INTO entries_fts (entry_id, content, summary, tags_text) VALUES (?, ?, ?, ?)",
            (entry_id, content, summary or "", tags_text),
        )

        conn.commit()
    finally:
        conn.close()

    # 向量索引（独立于数据库连接）；失败不影响入库，维护线程会按数据库补建
    try:
        vector_store.add_entry(entry_id, content, summary or "", tag_names, category=cat)
    except Exception as e:
        print(f"[KB] vector index failed for {entry_id[:8]}, maintenance will retry: {e!r}")

    # Raw 层归档（只追加不修改，失败不影响主流程）
    raw_path = None
    try:
        raw_path = archive(
            content=content,
            source=source or "user_input",
            metadata={
                "entry_id": entry_id,
                "summary": summary or "",
                "tags": tag_names,
                "entry_type": entry_type,
                "category": cat,
            },
        )
    except Exception:
        pass  # raw 归档失败不影响核心功能

    # 唤醒维护线程编译新 raw（后台顺序执行，失败自动重试）
    if raw_path:
        maintenance.notify()

    return {
        "id": entry_id,
        "content": content,
        "summary": summary,
        "entry_type": entry_type,
        "tags": tag_names,
        "category": cat,
        "created_at": now,
    }


def create_project_summary(project: str, content: str, title: str | None = None, tags: list[str] | None = None,
                           summary_type: str = "session", source: str = "claude_code") -> dict:
    """
    写入一条项目总结（Claude Code 归档）。API 端点和 save_session.py 的直写降级共用，
    保证两条路径产出完全一样的条目（标签、去重、raw 归档、向量）。
    """
    content = content.strip()
    project = project.strip().lstrip("#")

    # 摘要：给了 title 用 title，否则取首行 / 前 80 字
    if title:
        summary = title.strip()[:200]
    else:
        first_line = content.split("\n", 1)[0].strip().lstrip("#").strip()
        summary = first_line[:80] + ("..." if len(first_line) > 80 else "")

    # 系统 tag + 项目 tag + 类型 tag + 用户额外 tag
    tag_set = {"项目总结", project, summary_type}
    for t in tags or []:
        if t and t.strip():
            tag_set.add(t.strip().lstrip("#"))

    return create_entry(
        content=content,
        summary=summary,
        entry_type="project_summary",
        tags=list(tag_set),
        source=source,
        category="code",
        metadata={"project": project, "summary_type": summary_type},
    )


def _build_fts_query(query: str) -> str | None:
    """
    把用户输入变成安全的 FTS5 MATCH 表达式：按空白切词，每个词加引号当短语（引号/括号/AND
    等不再被当作语法），词之间 AND。trigram 分词器对不足 3 字符的词永远不命中，直接丢弃；
    没有可用的词就返回 None，交给 LIKE 兜底。
    """
    terms = []
    for raw in query.split():
        term = raw.strip('"\'')
        if len(term) >= 3:
            terms.append('"' + term.replace('"', '""') + '"')
    return " AND ".join(terms) if terms else None


def search_entries(query: str, limit: int = 10, category: str = None, use_vector: bool = True) -> list[dict]:
    """
    混合搜索：向量语义 + FTS5 关键词，合并去重排序。category 为 None 时搜索所有分类。
    use_vector=False 跳过向量层：只要关键词命中（score ≥ 1）的场景（如 hook 自动召回）用它，
    省掉向量模型冷启动的几秒，结果也更确定。
    """
    query = query.strip()
    if not query:
        return []

    seen_ids = {}

    # 1) 向量语义搜索
    if use_vector:
        try:
            vec_results = vector_store.semantic_search(query, limit=limit, category=category)
            for i, vr in enumerate(vec_results):
                score = 1.0 - vr["distance"]  # cosine similarity
                seen_ids[vr["id"]] = score * 1.2  # 语义搜索加权
        except Exception:
            pass

    conn = get_connection()
    try:
        # 2) FTS5 关键词搜索
        fts_query = _build_fts_query(query)
        try:
            if not fts_query:
                fts_rows = []
            elif category:
                fts_rows = conn.execute(
                    "SELECT f.entry_id as id "
                    "FROM entries_fts f JOIN entries e ON f.entry_id = e.id "
                    "WHERE entries_fts MATCH ? AND e.category = ? "
                    "ORDER BY rank LIMIT ?",
                    (fts_query, category, limit),
                ).fetchall()
            else:
                fts_rows = conn.execute(
                    "SELECT f.entry_id as id "
                    "FROM entries_fts f "
                    "WHERE entries_fts MATCH ? "
                    "ORDER BY rank LIMIT ?",
                    (fts_query, limit),
                ).fetchall()
            # 关键词命中的分数基线 1.0，确保永远排在只靠向量相似度（本地小模型对中文
            # 很弱，0.2~0.5 基本是噪音）捞出来的条目前面
            for i, row in enumerate(fts_rows):
                eid = row["id"]
                bonus = 1.0 + (limit - i) / limit
                seen_ids[eid] = seen_ids.get(eid, 0) + bonus
        except Exception:
            fts_rows = []

        # 3) LIKE 兜底：FTS 没命中（词太短、或没有可用的词）就按子串扫。
        #    判据是 FTS 结果而不是 seen_ids——向量层几乎总会塞进一些噪音，不能拿它当"已命中"
        if not fts_rows:
            if category:
                like_rows = conn.execute(
                    "SELECT id FROM entries WHERE (content LIKE ? OR summary LIKE ?) AND category = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (f"%{query}%", f"%{query}%", category, limit),
                ).fetchall()
            else:
                like_rows = conn.execute(
                    "SELECT id FROM entries WHERE content LIKE ? OR summary LIKE ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (f"%{query}%", f"%{query}%", limit),
                ).fetchall()
            for i, row in enumerate(like_rows):
                seen_ids[row["id"]] = seen_ids.get(row["id"], 0) + 1.0 + (limit - i) / limit

        # 按综合分数排序
        sorted_ids = sorted(seen_ids.keys(), key=lambda x: seen_ids[x], reverse=True)[:limit]

        results = []
        for eid in sorted_ids:
            row = conn.execute(
                "SELECT id, content, summary, entry_type, source, created_at, updated_at, category "
                "FROM entries WHERE id = ?",
                (eid,),
            ).fetchone()
            if row:
                entry = dict(row)
                entry["tags"] = _fetch_entry_tags(conn, eid)
                entry["source_type"] = "knowledge_base"
                entry["score"] = round(float(seen_ids[eid]), 4)
                results.append(entry)
    finally:
        conn.close()

    # 4) Wiki 检索层：补充 wiki 编译后的结构化内容
    try:
        from .wiki_search import search as wiki_search
        wiki_results = wiki_search(query, limit=3)
        for wr in wiki_results:
            results.append({
                "id": wr["path"],
                "content": wr["snippet"],
                "summary": wr["title"],
                "entry_type": "wiki",
                "source": wr["path"],
                "source_type": "wiki",
                "tags": [],
                "score": wr["score"],
            })
    except Exception:
        pass

    return results


def search_by_tag(tag_name: str, limit: int = 20) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT e.id, e.content, e.summary, e.entry_type, e.source, e.created_at, e.updated_at "
            "FROM entries e JOIN entry_tags et ON e.id = et.entry_id "
            "JOIN tags t ON et.tag_id = t.id WHERE t.name = ? "
            "ORDER BY e.created_at DESC LIMIT ?",
            (tag_name.strip().lstrip("#"), limit),
        ).fetchall()
        results = []
        for row in rows:
            entry = dict(row)
            entry["tags"] = _fetch_entry_tags(conn, entry["id"])
            results.append(entry)
    finally:
        conn.close()
    return results


def get_recent_entries(limit: int = 10) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, content, summary, entry_type, source, created_at, updated_at "
            "FROM entries ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            entry = dict(row)
            entry["tags"] = _fetch_entry_tags(conn, entry["id"])
            results.append(entry)
    finally:
        conn.close()
    return results


def get_entry_by_id(entry_id: str) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, content, summary, entry_type, metadata, source, created_at, updated_at, category "
            "FROM entries WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if not row:
            return None
        entry = dict(row)
        entry["tags"] = _fetch_entry_tags(conn, entry_id)
    finally:
        conn.close()
    return entry


def update_entry_content(entry_id: str, new_content: str, new_summary: str = None) -> bool:
    """更新条目内容（同步 FTS + 向量索引）"""
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, summary, category FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if not row:
            return False

        now = _now()
        summary = new_summary or row["summary"]
        conn.execute(
            "UPDATE entries SET content = ?, summary = ?, updated_at = ? WHERE id = ?",
            (new_content, summary, now, entry_id),
        )

        # FTS 更新
        conn.execute(
            "UPDATE entries_fts SET content = ?, summary = ? WHERE entry_id = ?",
            (new_content, summary or "", entry_id),
        )

        conn.commit()

        # 向量重索引
        tags = _fetch_entry_tags(conn, entry_id)
        category = row["category"]
    finally:
        conn.close()

    try:
        vector_store.add_entry(entry_id, new_content, summary or "", tags, category=category)
    except Exception:
        pass
    return True


def delete_entry(entry_id: str) -> bool:
    conn = get_connection()
    category = None
    try:
        row = conn.execute("SELECT category FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if row:
            category = row["category"]
        conn.execute("DELETE FROM entries_fts WHERE entry_id = ?", (entry_id,))
        cursor = conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        conn.commit()
        deleted = cursor.rowcount > 0
    finally:
        conn.close()
    if deleted:
        try:
            vector_store.remove_entry(entry_id, category=category)
        except Exception:
            pass
    return deleted


def merge_entries(entry_id_1: str, entry_id_2: str) -> dict | None:
    e1 = get_entry_by_id(entry_id_1)
    e2 = get_entry_by_id(entry_id_2)
    if not e1 or not e2:
        return None

    merged_content = f"{e1['content']}\n\n---\n\n{e2['content']}"
    s1 = e1.get("summary") or ""
    s2 = e2.get("summary") or ""
    merged_summary = f"{s1}; {s2}".strip("; ")
    merged_tags = list(set(e1.get("tags", []) + e2.get("tags", [])))

    result = create_entry(
        content=merged_content,
        summary=merged_summary,
        entry_type=e1.get("entry_type", "note"),
        tags=merged_tags,
    )

    now = _now()
    conn = get_connection()
    try:
        for old_id in (entry_id_1, entry_id_2):
            conn.execute(
                "INSERT INTO relations (source_id, target_id, rel_type, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (result["id"], old_id, "merged_from", "User requested merge", now),
            )
        conn.commit()
    finally:
        conn.close()

    delete_entry(entry_id_1)
    delete_entry(entry_id_2)
    return result


def update_entry_tags(entry_id: str, new_tags: list[str]) -> bool:
    conn = get_connection()
    try:
        row = conn.execute("SELECT id FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if not row:
            return False

        now = _now()
        conn.execute("DELETE FROM entry_tags WHERE entry_id = ?", (entry_id,))

        tag_names = []
        for name, tag_id in _ensure_tags(conn, new_tags, now):
            conn.execute(
                "INSERT OR IGNORE INTO entry_tags (entry_id, tag_id) VALUES (?, ?)",
                (entry_id, tag_id),
            )
            tag_names.append(name)

        tags_text = " ".join(tag_names)
        conn.execute("UPDATE entries_fts SET tags_text = ? WHERE entry_id = ?", (tags_text, entry_id))
        conn.execute("UPDATE entries SET updated_at = ? WHERE id = ?", (now, entry_id))
        conn.commit()
    finally:
        conn.close()

    # 向量索引更新标签
    entry = get_entry_by_id(entry_id)
    if entry:
        try:
            vector_store.add_entry(entry_id, entry["content"], entry.get("summary", ""), tag_names, category=entry.get("category"))
        except Exception:
            pass
    return True


def find_related(entry_id: str, limit: int = 5) -> list[dict]:
    """查找相关条目（向量相似 + 已存关联）"""
    conn = get_connection()
    try:
        # 1) 数据库中已有的关联
        db_relations = conn.execute(
            "SELECT r.target_id as id, r.rel_type, r.reason "
            "FROM relations r WHERE r.source_id = ? "
            "UNION "
            "SELECT r.source_id as id, r.rel_type, r.reason "
            "FROM relations r WHERE r.target_id = ?",
            (entry_id, entry_id),
        ).fetchall()
    finally:
        conn.close()

    related = {}
    for row in db_relations:
        entry = get_entry_by_id(row["id"])
        if entry:
            related[row["id"]] = {
                **entry,
                "relation": row["rel_type"],
                "reason": row["reason"],
            }

    # 2) 向量相似推荐
    try:
        entry_data = get_entry_by_id(entry_id)
        cat = entry_data.get("category") if entry_data else None
        similar = vector_store.get_similar(entry_id, limit=limit, category=cat)
        for s in similar:
            if s["id"] not in related:
                entry = get_entry_by_id(s["id"])
                if entry:
                    related[s["id"]] = {
                        **entry,
                        "relation": "similar",
                        "reason": f"Semantic similarity: {1-s['distance']:.0%}",
                    }
    except Exception:
        pass

    return list(related.values())[:limit]


def get_all_tags() -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT t.name, t.category, COUNT(et.entry_id) as count "
            "FROM tags t LEFT JOIN entry_tags et ON t.id = et.tag_id "
            "GROUP BY t.id ORDER BY count DESC"
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def get_stats() -> dict:
    conn = get_connection()
    try:
        entry_count = conn.execute("SELECT COUNT(*) as c FROM entries").fetchone()["c"]
        tag_count = conn.execute(
            "SELECT COUNT(DISTINCT t.id) as c FROM tags t JOIN entry_tags et ON t.id = et.tag_id"
        ).fetchone()["c"]
        type_rows = conn.execute(
            "SELECT entry_type, COUNT(*) as c FROM entries GROUP BY entry_type"
        ).fetchall()
        by_type = {r["entry_type"]: r["c"] for r in type_rows}

        # 最近活跃度
        recent_count = conn.execute(
            "SELECT COUNT(*) as c FROM entries WHERE created_at > datetime('now', '-7 days')"
        ).fetchone()["c"]
    finally:
        conn.close()

    return {
        "entries": entry_count,
        "tags": tag_count,
        "by_type": by_type,
        "recent_7d": recent_count,
    }


def get_timeline(limit: int = 50) -> list[dict]:
    """按时间线获取条目（用于知识浏览器）"""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, summary, entry_type, created_at FROM entries "
            "ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            entry = dict(row)
            entry["tags"] = _fetch_entry_tags(conn, entry["id"])
            results.append(entry)
    finally:
        conn.close()
    return results


# ==================== Phase 3 新增 ====================


def get_entries_for_document(topic: str, limit: int = 20) -> list[dict]:
    """获取用于生成文档的完整条目（含内容），按相关性排序"""
    results = search_entries(topic, limit=limit)
    # search_entries already returns full content
    return results


def get_entries_overview(scope: str = "recent", limit: int = 30) -> list[dict]:
    """获取条目概览（摘要+标签），用于知识洞察分析"""
    conn = get_connection()
    try:
        if scope == "all":
            rows = conn.execute(
                "SELECT id, summary, entry_type, created_at FROM entries "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, summary, entry_type, created_at FROM entries "
                "WHERE created_at > datetime('now', '-30 days') "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

        results = []
        for row in rows:
            entry = dict(row)
            entry["tags"] = _fetch_entry_tags(conn, entry["id"])
            results.append(entry)
    finally:
        conn.close()
    return results


def create_relation(source_id: str, target_id: str, rel_type: str, reason: str) -> dict:
    """创建两个条目之间的关联关系"""
    conn = get_connection()
    try:
        # 检查两个条目是否存在
        s = conn.execute("SELECT id FROM entries WHERE id = ?", (source_id,)).fetchone()
        t = conn.execute("SELECT id FROM entries WHERE id = ?", (target_id,)).fetchone()
        if not s or not t:
            return {"error": "One or both entries not found"}

        # 检查是否已存在
        existing = conn.execute(
            "SELECT id FROM relations WHERE "
            "(source_id = ? AND target_id = ?) OR (source_id = ? AND target_id = ?)",
            (source_id, target_id, target_id, source_id),
        ).fetchone()
        if existing:
            return {"success": True, "message": "Relation already exists"}

        now = _now()
        conn.execute(
            "INSERT INTO relations (source_id, target_id, rel_type, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (source_id, target_id, rel_type, reason, now),
        )
        conn.commit()
    finally:
        conn.close()
    return {"success": True, "source_id": source_id, "target_id": target_id, "rel_type": rel_type}
