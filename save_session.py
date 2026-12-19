"""
ChatKB 归档入口 —— 供 Claude Code 等外部工具把项目总结写入知识库。

优先走 HTTP API（http://127.0.0.1:8765/api/entries/project-summary）：
  - 完整经过 FTS 索引、向量索引、raw 归档、wiki 自动编译
  - 即"方案一"。要求 service.pyw / desktop.py 至少一个在跑

API 不可达时降级为进程内直接调用 knowledge_ops.create_project_summary：
  - 与 API 同一套逻辑：去重、FTS、raw 归档、向量（嵌入失败时由服务的维护线程补）
  - wiki 编译不在这里做：服务下次启动时维护线程会把新 raw 补编进去

----------------------------------------------------------------------
推荐用法（CLI）
----------------------------------------------------------------------
单行：
    python save_session.py --project chatkb --title "实现自启动" \\
        --tags "feature,autostart" --content "今天做了 X、Y、Z..."

多行（推荐，避免转义问题）：
    python save_session.py --project chatkb --title "实现自启动" --tags "feature" <<'EOF'
    今天主要工作：
      - 拆分 service.pyw 与 desktop.py
      - 写了 安装开机自启.bat
      ...
    EOF

兼容旧格式（位置参数）：
    python save_session.py "摘要" "内容" "tag1,tag2" "项目名" "code"

----------------------------------------------------------------------
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API_URL = "http://127.0.0.1:8765/api/entries/project-summary"


def _post_to_api(payload: dict, timeout: float = 30.0) -> tuple[bool, str]:
    """
    尝试 POST 到 ChatKB 服务。返回 (成功, 响应文本/错误信息)。
    超时要给足：入库要做向量嵌入 + raw 归档，之前 4 秒就超时转直写 SQLite，服务端其实已写成功，
    于是同一份内容存了两次（库里曾有 12 组这样的重复）。
    """
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, ConnectionError, TimeoutError) as e:
        return False, str(e)


def _fallback_direct_db(payload: dict) -> str | None:
    """
    API 不可达时在本进程里走与服务端相同的入库逻辑。返回 entry_id 或 None。
    旧版在这里手写 SQL：不写 raw（wiki 永远编译不到）、不去重、向量写进早已弃用的英文模型 collection。
    """
    root = os.path.dirname(os.path.abspath(__file__))
    db_path = os.path.join(root, "data", "chatkb.db")
    if not os.path.exists(db_path):
        # 没有 E 盘的电脑上不能凭空建一个空库
        print(f"[fallback] database not found at {db_path}", file=sys.stderr)
        return None

    sys.path.insert(0, root)
    from server.knowledge_ops import create_project_summary

    entry = create_project_summary(
        project=payload["project"], content=payload["content"], title=payload.get("title"),
        tags=payload.get("tags"), summary_type=payload.get("summary_type", "session"),
        source=payload.get("source", "claude_code"),
    )
    return entry["id"]


def save(project: str, content: str, title: str | None = None,
         tags: list[str] | None = None, summary_type: str = "session",
         source: str = "claude_code") -> bool:
    payload = {
        "project": project.strip().lstrip("#"),
        "content": content,
        "title": title,
        "tags": [t.strip().lstrip("#") for t in (tags or []) if t and t.strip()],
        "summary_type": summary_type,
        "source": source,
    }

    ok, info = _post_to_api(payload)
    if ok:
        try:
            data = json.loads(info)
            print(f"[ChatKB] OK via API: {data.get('id', '')[:8]} — {data.get('summary', '')}")
        except Exception:
            print(f"[ChatKB] OK via API")
        return True

    print(f"[ChatKB] API unreachable ({info}); falling back to direct DB write...", file=sys.stderr)
    entry_id = _fallback_direct_db(payload)
    if entry_id:
        print(f"[ChatKB] OK via direct DB: {entry_id[:8]} (wiki will compile when the service starts)")
        return True
    print("[ChatKB] FAILED to save", file=sys.stderr)
    return False


def _parse_args():
    p = argparse.ArgumentParser(description="Save a project summary to ChatKB.")
    p.add_argument("--project", help="项目名（变成 tag）")
    p.add_argument("--title", help="标题/摘要；省略则取首行")
    p.add_argument("--tags", default="", help="额外标签，逗号分隔")
    p.add_argument("--content", help="正文；省略则从 stdin 读")
    p.add_argument("--type", dest="summary_type", default="session",
                   choices=["session", "milestone", "decision", "postmortem"],
                   help="总结类型（默认 session）")
    p.add_argument("--source", default="claude_code", help="来源标识")

    # 兼容旧位置参数：summary content tags source category
    p.add_argument("legacy", nargs="*", help=argparse.SUPPRESS)
    return p.parse_args()


def main():
    args = _parse_args()

    # 兼容旧 CLI 形式
    if args.legacy and not args.project:
        legacy = args.legacy
        title = legacy[0] if len(legacy) > 0 else None
        content = legacy[1] if len(legacy) > 1 else None
        tags_str = legacy[2] if len(legacy) > 2 else ""
        project = legacy[3] if len(legacy) > 3 else "uncategorized"
        # legacy[4] 是 category，新接口里固定为 code，忽略
        if not content:
            print("Usage: save_session.py --project <name> [--title T] [--tags a,b] [--content C]")
            sys.exit(2)
        return sys.exit(0 if save(project, content, title, tags_str.split(",") if tags_str else []) else 1)

    if not args.project:
        print("--project is required", file=sys.stderr)
        sys.exit(2)

    content = args.content
    if content is None:
        if sys.stdin.isatty():
            print("--content not given and stdin is empty", file=sys.stderr)
            sys.exit(2)
        content = sys.stdin.read()

    if not content.strip():
        print("Content is empty", file=sys.stderr)
        sys.exit(2)

    tags = [t for t in args.tags.split(",") if t.strip()]
    ok = save(args.project, content, args.title, tags, args.summary_type, args.source)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
