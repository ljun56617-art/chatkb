"""
ChatKB 数据库层 — SQLite 初始化与连接管理
"""
import hashlib
import sqlite3
import os
from datetime import date

_data_dir = os.environ.get("CHATKB_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
DB_PATH = os.path.join(_data_dir, "chatkb.db")
BACKUP_DIR = os.path.join(_data_dir, "backups")
_BACKUP_PREFIX = "chatkb-"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _today() -> str:
    return date.today().strftime("%Y%m%d")


def backup_daily(keep: int = 7) -> str:
    """
    用 SQLite 在线备份 API 复制一份完整库到 backups/chatkb-YYYYMMDD.db（WAL 内容一并落盘）。
    当天已有备份则跳过；只保留最近 keep 份。返回当天备份路径。
    """
    os.makedirs(BACKUP_DIR, exist_ok=True)
    target = os.path.join(BACKUP_DIR, f"{_BACKUP_PREFIX}{_today()}.db")

    if not os.path.exists(target):
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        print(f"[DB] daily backup written: {target}")

    backups = sorted(
        n for n in os.listdir(BACKUP_DIR)
        if n.startswith(_BACKUP_PREFIX) and n.endswith(".db")
    )
    for stale in backups[:-keep] if keep > 0 else []:
        os.remove(os.path.join(BACKUP_DIR, stale))
    return target


_FTS_CREATE_SQL = """
    CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
        entry_id UNINDEXED,
        content,
        summary,
        tags_text,
        tokenize='trigram'
    )
"""


def _ensure_fts_trigram(cursor: sqlite3.Cursor):
    """建 FTS 表；若旧表用的是 unicode61 分词器，则重建并从 entries 回填。"""
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='entries_fts'"
    ).fetchone()
    if row is not None and "trigram" in row[0]:
        return
    if row is not None:
        cursor.execute("DROP TABLE entries_fts")
    cursor.execute(_FTS_CREATE_SQL)
    cursor.execute("""
        INSERT INTO entries_fts (entry_id, content, summary, tags_text)
        SELECT e.id, e.content, COALESCE(e.summary, ''),
               COALESCE((SELECT group_concat(t.name, ' ')
                         FROM entry_tags et JOIN tags t ON t.id = et.tag_id
                         WHERE et.entry_id = e.id), '')
        FROM entries e
    """)
    print(f"[DB] entries_fts rebuilt with trigram tokenizer ({cursor.rowcount} rows)")


def init_db():
    """创建所有数据表"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_connection()
    cursor = conn.cursor()

    cursor.executescript("""
        -- 知识条目表
        CREATE TABLE IF NOT EXISTS entries (
            id          TEXT PRIMARY KEY,
            content     TEXT NOT NULL,
            summary     TEXT,
            entry_type  TEXT DEFAULT 'note',
            metadata    TEXT,
            source      TEXT,
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );

        -- 标签表
        CREATE TABLE IF NOT EXISTS tags (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT UNIQUE NOT NULL,
            category    TEXT,
            created_at  TEXT NOT NULL
        );

        -- 条目-标签关联表
        CREATE TABLE IF NOT EXISTS entry_tags (
            entry_id    TEXT REFERENCES entries(id) ON DELETE CASCADE,
            tag_id      INTEGER REFERENCES tags(id) ON DELETE CASCADE,
            confidence  REAL DEFAULT 1.0,
            PRIMARY KEY (entry_id, tag_id)
        );

        -- 关联表
        CREATE TABLE IF NOT EXISTS relations (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id   TEXT REFERENCES entries(id) ON DELETE CASCADE,
            target_id   TEXT REFERENCES entries(id) ON DELETE CASCADE,
            rel_type    TEXT,
            reason      TEXT,
            created_at  TEXT NOT NULL
        );

        -- 对话表
        CREATE TABLE IF NOT EXISTS conversations (
            id          TEXT PRIMARY KEY,
            started_at  TEXT NOT NULL,
            title       TEXT
        );

        -- 消息表
        CREATE TABLE IF NOT EXISTS messages (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            conv_id     TEXT REFERENCES conversations(id) ON DELETE CASCADE,
            role        TEXT NOT NULL,
            content     TEXT NOT NULL,
            timestamp   TEXT NOT NULL,
            actions     TEXT
        );
    """)

    # FTS5 全文检索虚拟表。
    # trigram 分词：unicode61 不切中文，整段中文当一个词，子串查询命中全靠运气；
    # trigram 按任意三个字符建索引，中文子串可命中，查询需 ≥3 字符（更短的走 LIKE 兜底）。
    _ensure_fts_trigram(cursor)

    # 迁移：conversations 表增加 deleted_at 列（软删除）
    try:
        cursor.execute("ALTER TABLE conversations ADD COLUMN deleted_at TEXT")
    except sqlite3.OperationalError:
        pass  # 列已存在

    # 迁移：entries 表增加 category 列（信息分类）
    try:
        cursor.execute("ALTER TABLE entries ADD COLUMN category TEXT DEFAULT 'daily'")
    except sqlite3.OperationalError:
        pass  # 列已存在

    # 迁移：entries 表增加 content_hash 列（入库去重：同一份总结被存两次的情况反复出现）
    try:
        cursor.execute("ALTER TABLE entries ADD COLUMN content_hash TEXT")
    except sqlite3.OperationalError:
        pass  # 列已存在
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_entries_content_hash ON entries(content_hash)")
    _backfill_content_hash(cursor)

    conn.commit()
    conn.close()


def content_hash(content: str) -> str:
    """内容去掉首尾与行尾空白后的 sha256，作为"同一份内容"的判据。"""
    normalized = "\n".join(line.rstrip() for line in (content or "").strip().splitlines())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _backfill_content_hash(cursor: sqlite3.Cursor):
    rows = cursor.execute("SELECT id, content FROM entries WHERE content_hash IS NULL").fetchall()
    for row in rows:
        cursor.execute("UPDATE entries SET content_hash = ? WHERE id = ?", (content_hash(row[1]), row[0]))
    if rows:
        print(f"[DB] content_hash backfilled for {len(rows)} entries")
