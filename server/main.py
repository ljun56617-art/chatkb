"""
ChatKB 后端入口 — FastAPI 服务（Phase 3.1: 对话持久化 + 文件导入 + 导出 + 洞察）
"""
import io
import json
import os
import uuid
import asyncio
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, UploadFile, File, Body, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, Response
from pydantic import BaseModel

# 从 .env 加载环境变量（不需要额外依赖）
_env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                os.environ.setdefault(_key.strip(), _val.strip())

from .database import init_db, get_connection, backup_daily
from .models import ChatRequest, ChatResponse
from .ai_engine import chat, chat_stream, process_import, get_provider, get_model, get_provider_info, reload_config
from . import knowledge_ops, maintenance


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    print("[OK] ChatKB database initialized")
    try:
        backup_daily()
    except Exception as e:  # 备份失败不能拦住服务启动
        print(f"[WARN] daily backup failed: {e}")
    maintenance.start()
    yield


app = FastAPI(title="ChatKB", version="0.6.0", lifespan=lifespan)

# 静态文件（前端）
app.mount("/static", StaticFiles(directory="web"), name="static")


@app.get("/")
async def index():
    return FileResponse("web/index.html")


def _check_conv_not_deleted(conn, conv_id: str):
    """校验对话未被软删除，返回 True 表示对话存在且未删除"""
    if not conv_id:
        return True  # 新对话，无需校验
    row = conn.execute(
        "SELECT id FROM conversations WHERE id = ? AND deleted_at IS NULL",
        (conv_id,),
    ).fetchone()
    return row is not None


@app.post("/api/chat", response_model=ChatResponse)
async def api_chat(req: ChatRequest):
    """同步对话接口（兼容）"""
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    conn = get_connection()
    try:
        conv_id = req.conversation_id

        # 校验对话未被软删除
        if conv_id and not _check_conv_not_deleted(conn, conv_id):
            raise HTTPException(status_code=404, detail="Conversation not found or deleted")

        if not conv_id:
            conv_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO conversations (id, started_at) VALUES (?, ?)",
                (conv_id, datetime.now(timezone.utc).isoformat()),
            )

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO messages (conv_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (conv_id, "user", req.message, now),
        )

        history_rows = conn.execute(
            "SELECT role, content FROM messages WHERE conv_id = ? ORDER BY id DESC LIMIT 20",
            (conv_id,),
        ).fetchall()
        history = [{"role": r["role"], "content": r["content"]} for r in reversed(history_rows)]
        if history and history[-1]["role"] == "user":
            history = history[:-1]

        conn.commit()
    finally:
        conn.close()

    try:
        reply, actions = await asyncio.to_thread(chat, req.message, history, req.category)
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO messages (conv_id, role, content, timestamp, actions) VALUES (?, ?, ?, ?, ?)",
            (conv_id, "assistant", reply, datetime.now(timezone.utc).isoformat(),
             json.dumps(actions, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()

    return ChatResponse(reply=reply, conversation_id=conv_id, actions=actions)


@app.post("/api/chat/stream")
async def api_chat_stream(req: ChatRequest):
    """流式对话接口 — 返回 NDJSON 流"""
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    conn = get_connection()
    try:
        conv_id = req.conversation_id

        # 校验对话未被软删除
        if conv_id and not _check_conv_not_deleted(conn, conv_id):
            raise HTTPException(status_code=404, detail="Conversation not found or deleted")

        if not conv_id:
            conv_id = str(uuid.uuid4())
            title = req.message[:50] + ("..." if len(req.message) > 50 else "")
            conn.execute(
                "INSERT INTO conversations (id, started_at, title) VALUES (?, ?, ?)",
                (conv_id, datetime.now(timezone.utc).isoformat(), title),
            )

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO messages (conv_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (conv_id, "user", req.message, now),
        )

        history_rows = conn.execute(
            "SELECT role, content FROM messages WHERE conv_id = ? ORDER BY id DESC LIMIT 20",
            (conv_id,),
        ).fetchall()
        history = [{"role": r["role"], "content": r["content"]} for r in reversed(history_rows)]
        if history and history[-1]["role"] == "user":
            history = history[:-1]

        conn.commit()
    finally:
        conn.close()

    async def generate():
        full_reply = []
        all_actions = []

        # 先发送 conversation_id
        yield json.dumps({"type": "meta", "conversation_id": conv_id}, ensure_ascii=False) + "\n"

        async for chunk in chat_stream(req.message, history, category=req.category):
            if chunk["type"] == "text":
                full_reply.append(chunk["content"])
            elif chunk["type"] == "done":
                all_actions = chunk.get("actions", [])
            yield json.dumps(chunk, ensure_ascii=False) + "\n"

        # 保存完整回复到数据库
        reply_text = "".join(full_reply)
        if reply_text:
            save_conn = get_connection()
            try:
                save_conn.execute(
                    "INSERT INTO messages (conv_id, role, content, timestamp, actions) VALUES (?, ?, ?, ?, ?)",
                    (conv_id, "assistant", reply_text, datetime.now(timezone.utc).isoformat(),
                     json.dumps(all_actions, ensure_ascii=False)),
                )
                save_conn.commit()
            except Exception:
                pass  # 流已结束，无法发送错误给客户端
            finally:
                save_conn.close()

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.get("/api/stats")
async def api_stats():
    """知识库统计"""
    return knowledge_ops.get_stats()


@app.get("/api/health")
async def api_health():
    """后台维护健康状态：wiki 待编译数、最近一次编译成功/失败、向量缺漏。SessionStart hook 据此报警。"""
    from .wiki_compiler import get_wiki_stats
    return {"maintenance": maintenance.status(), "wiki_last_updated": get_wiki_stats()["last_updated"]}


@app.get("/api/entries/recent")
async def api_recent_entries(limit: int = 10):
    """最近条目"""
    return knowledge_ops.get_recent_entries(limit)


@app.get("/api/tags")
async def api_tags():
    """所有标签"""
    return knowledge_ops.get_all_tags()


@app.get("/api/entries/timeline")
async def api_timeline(limit: int = 50):
    """知识时间线"""
    return knowledge_ops.get_timeline(limit)


@app.get("/api/entries/{entry_id}")
async def api_get_entry(entry_id: str):
    """获取单个条目详情"""
    entry = knowledge_ops.get_entry_by_id(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    return entry


@app.get("/api/entries/{entry_id}/related")
async def api_related_entries(entry_id: str, limit: int = 5):
    """获取相关条目"""
    entry = knowledge_ops.get_entry_by_id(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    return knowledge_ops.find_related(entry_id, limit)


# ==================== 对话历史端点 ====================


@app.get("/api/conversations")
async def api_conversations(limit: int = 20):
    """获取最近的对话列表（含标题和预览），排除已删除的"""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT c.id, c.started_at, c.title,
                      (SELECT COUNT(*) FROM messages WHERE conv_id = c.id) AS msg_count,
                      (SELECT content FROM messages WHERE conv_id = c.id AND role = 'user'
                       ORDER BY id ASC LIMIT 1) AS first_msg
               FROM conversations c
               WHERE c.deleted_at IS NULL
               ORDER BY c.started_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()

        results = []
        for r in rows:
            if r["msg_count"] == 0:
                continue
            title = r["title"]
            if not title and r["first_msg"]:
                title = r["first_msg"][:50] + ("..." if len(r["first_msg"]) > 50 else "")
            results.append({
                "id": r["id"],
                "title": title or "新对话",
                "started_at": r["started_at"],
                "msg_count": r["msg_count"],
            })
    finally:
        conn.close()
    return results


@app.get("/api/conversations/{conv_id}/messages")
async def api_conversation_messages(conv_id: str):
    """获取指定对话的所有消息（含消息 ID）"""
    conn = get_connection()
    try:
        conv = conn.execute(
            "SELECT id FROM conversations WHERE id = ? AND deleted_at IS NULL", (conv_id,)
        ).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")

        rows = conn.execute(
            "SELECT id, role, content, timestamp FROM messages WHERE conv_id = ? ORDER BY id ASC",
            (conv_id,),
        ).fetchall()
    finally:
        conn.close()

    return [{"id": r["id"], "role": r["role"], "content": r["content"], "timestamp": r["timestamp"]} for r in rows]


class ConvRenameRequest(BaseModel):
    title: str


@app.patch("/api/conversations/{conv_id}")
async def api_rename_conversation(conv_id: str, req: ConvRenameRequest):
    """重命名对话"""
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title cannot be empty")

    conn = get_connection()
    try:
        cursor = conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ? AND deleted_at IS NULL",
            (title, conv_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Conversation not found")
    finally:
        conn.close()
    return {"ok": True}


@app.delete("/api/conversations/{conv_id}")
async def api_delete_conversation(conv_id: str):
    """软删除对话"""
    conn = get_connection()
    try:
        now = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            "UPDATE conversations SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
            (now, conv_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Conversation not found")
    finally:
        conn.close()
    return {"ok": True}


@app.delete("/api/conversations/{conv_id}/messages/{msg_id}")
async def api_delete_message(conv_id: str, msg_id: int):
    """删除单条消息（仅限未软删除的对话）"""
    conn = get_connection()
    try:
        # 校验对话未被软删除
        if not _check_conv_not_deleted(conn, conv_id):
            raise HTTPException(status_code=404, detail="Conversation not found or deleted")

        cursor = conn.execute(
            "DELETE FROM messages WHERE id = ? AND conv_id = ?",
            (msg_id, conv_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Message not found")
    finally:
        conn.close()
    return {"ok": True}


class QuickSaveRequest(BaseModel):
    content: str
    source: str = "chat"


@app.post("/api/entries/quick-save")
async def api_quick_save(req: QuickSaveRequest):
    """快速保存消息内容到知识库"""
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Content cannot be empty")

    # 简单摘要：取第一行或前80字符
    first_line = content.split("\n")[0].strip()
    summary = first_line[:80] + ("..." if len(first_line) > 80 else "")

    entry = knowledge_ops.create_entry(
        content=content,
        summary=summary,
        entry_type="note",
        source=req.source,
    )
    return entry


class ProjectSummaryRequest(BaseModel):
    project: str                          # 项目名（变成 tag）
    content: str                          # 总结正文（Markdown / 纯文本）
    title: str | None = None              # 可选：摘要 / 标题；不给就取第一行
    tags: list[str] = []                  # 额外标签
    source: str = "claude_code"           # 来源标识，便于回溯
    summary_type: str = "session"         # session / milestone / decision / postmortem


@app.post("/api/entries/project-summary")
async def api_project_summary(req: ProjectSummaryRequest):
    """
    项目总结写入端点（供 Claude Code 等外部工具自动归档使用）

    与 quick-save 的区别：
      - 强制带项目名 tag，便于按项目反查
      - entry_type 标记为 project_summary，可单独过滤
      - 自动加上 [项目总结] 系统标签
      - category 默认 code（项目工作类）
    """
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="Content cannot be empty")
    if not req.project.strip().lstrip("#"):
        raise HTTPException(status_code=400, detail="Project name is required")
    return knowledge_ops.create_project_summary(
        project=req.project, content=req.content, title=req.title,
        tags=req.tags, summary_type=req.summary_type, source=req.source,
    )


def _recover_gbk_query(request: Request, q: str) -> str:
    """
    Windows 上的 Git Bash curl 会把中文参数按 GBK 编码（%b6%e0...），FastAPI 按 UTF-8 解码后
    得到一串 U+FFFD。这里从原始 query_string 取字节重新按 GBK 解一次，解不出来就原样返回。
    """
    if "�" not in q:
        return q
    # encoding=latin-1：让 %xx 解出来的每个字节原样成为一个字符，再 encode 回原始字节
    raw = parse_qs(
        request.scope.get("query_string", b"").decode("latin-1"), encoding="latin-1"
    ).get("q", [""])[0]
    try:
        return raw.encode("latin-1").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return q


@app.get("/api/search")
async def api_search(request: Request, q: str = "", limit: int = 20, category: str = None, vector: int = 1):
    """搜索知识库条目，可按分类过滤；vector=0 只走关键词层（快、确定，供 hook 自动召回用）"""
    q = _recover_gbk_query(request, q).strip()
    if not q:
        return []
    return knowledge_ops.search_entries(q, limit=limit, category=category, use_vector=bool(vector))


# ==================== Phase 3 新增端点 ====================


@app.post("/api/import")
async def api_import(file: UploadFile = File(...)):
    """导入文件到知识库（支持 PDF、Markdown、文本文件）"""
    filename = file.filename or "unknown"
    raw = await file.read()

    if not raw:
        raise HTTPException(status_code=400, detail="File is empty")

    # 解析文件内容
    text = ""
    if filename.lower().endswith(".pdf"):
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(raw)) as pdf:
                pages = []
                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        pages.append(page_text)
                text = "\n\n".join(pages)
        except Exception:
            raise HTTPException(status_code=400, detail="Failed to parse PDF")
    else:
        # Markdown, text, or other text files
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = raw.decode("gbk")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")

    if not text.strip():
        raise HTTPException(status_code=400, detail="No text content found in file")

    # Raw 层归档：为上传文件创建 .md 镜像
    from .raw_manager import archive_file_upload
    try:
        archive_file_upload(content=text, filename=filename)
    except Exception:
        pass  # raw 归档失败不影响主流程

    # 使用 AI 处理并保存
    entry = await process_import(text, filename)
    return entry


@app.get("/api/export/{entry_id}")
async def api_export(entry_id: str):
    """导出条目为 Markdown 文件"""
    entry = knowledge_ops.get_entry_by_id(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    tags_str = " ".join(f"#{t}" for t in entry.get("tags", []))
    md = f"# {entry.get('summary', 'Untitled')}\n\n"
    md += f"> Type: {entry.get('entry_type', 'note')} | Created: {entry.get('created_at', '')}\n"
    if tags_str:
        md += f"> Tags: {tags_str}\n"
    if entry.get("source"):
        md += f"> Source: {entry['source']}\n"
    md += f"\n{entry['content']}\n"

    safe_id = entry_id[:8]
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="chatkb-{safe_id}.md"'},
    )


@app.get("/api/config/provider")
async def api_get_provider():
    """获取当前 AI 提供商配置"""
    return {"provider": get_provider(), "model": get_model()}


@app.get("/api/config/providers")
async def api_get_providers():
    """获取所有提供商配置及 API Key 状态"""
    return {
        "current_provider": get_provider(),
        "current_model": get_model(),
        "providers": get_provider_info(),
    }


@app.get("/api/config/ollama-models")
async def api_ollama_models():
    """从本地 Ollama 获取已安装的模型列表"""
    from .ai_engine import get_ollama_url
    import httpx
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{get_ollama_url()}/api/tags")
            resp.raise_for_status()
            data = resp.json()
            models = [m["name"] for m in data.get("models", [])]
            return {"models": models}
    except Exception:
        return {"models": [], "error": "Cannot connect to Ollama"}


class ApiKeyUpdateRequest(BaseModel):
    provider: str
    api_key: str


@app.put("/api/config/api-key")
async def api_update_api_key(req: ApiKeyUpdateRequest):
    """更新指定提供商的 API Key（写入 .env 文件）"""
    from .ai_engine import get_provider_config
    provider = req.provider.strip()
    api_key = req.api_key.strip()

    conf = get_provider_config(provider)
    env_var = conf.get("api_key_env", "")
    if not env_var:
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' does not use an API key")

    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")

    # 更新 .env 文件
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    lines = []
    found = False
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    key, _, _ = stripped.partition("=")
                    if key.strip() == env_var:
                        lines.append(f"{env_var}={api_key}\n")
                        found = True
                        continue
                lines.append(line)

    if not found:
        lines.append(f"{env_var}={api_key}\n")

    with open(env_path, "w", encoding="utf-8") as f:
        f.writelines(lines)

    # 立即生效到当前进程
    os.environ[env_var] = api_key

    return {"ok": True, "env_var": env_var}


class ConfigUpdateRequest(BaseModel):
    provider: str
    model: str


@app.put("/api/config")
async def api_update_config(req: ConfigUpdateRequest):
    """更新 AI 提供商和模型配置"""
    provider = req.provider.strip()
    model = req.model.strip()

    if not provider or not model:
        raise HTTPException(status_code=400, detail="Provider and model are required")

    # 读取并更新 config.yaml
    config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            import yaml
            config = yaml.safe_load(f) or {}

        # 校验 provider 存在
        providers = config.get("providers", {})
        if provider not in providers:
            raise HTTPException(status_code=400, detail=f"Unknown provider: {provider}")

        config.setdefault("ai", {})
        config["ai"]["provider"] = provider
        config["ai"]["model"] = model

        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

        # 热重载配置
        reload_config()

        return {"ok": True, "provider": provider, "model": model}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update config: {str(e)}")


# ==================== Wiki 端点 ====================


@app.get("/api/wiki/pages")
async def api_wiki_pages():
    """获取 wiki 目录树"""
    from .wiki_search import _load_wiki_pages
    pages = _load_wiki_pages()

    # 按目录分组
    tree = {"concepts": [], "entities": [], "other": []}
    for p in pages:
        path = p["path"]
        item = {"path": path, "title": p["title"]}
        if "/concepts/" in path:
            tree["concepts"].append(item)
        elif "/entities/" in path:
            tree["entities"].append(item)
        elif path not in ("wiki/SCHEMA.md",):
            tree["other"].append(item)

    return tree


@app.get("/api/wiki/page")
async def api_wiki_page(path: str):
    """获取指定 wiki 页面的完整内容"""
    from .wiki_search import get_wiki_page
    page = get_wiki_page(path)
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return page


@app.get("/api/wiki/stats")
async def api_wiki_stats():
    """获取 wiki 统计信息"""
    from .wiki_compiler import get_wiki_stats
    return get_wiki_stats()


@app.post("/api/wiki/health-check")
async def api_wiki_health_check():
    """触发 wiki 健康检查"""
    from .wiki_compiler import health_check
    return await health_check()
