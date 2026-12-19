"""
ChatKB Raw 层 — 原始资料只读归档
所有录入内容在 raw/ 目录留存一份 markdown 镜像，只追加不修改。
"""
import os
import re
import unicodedata
from datetime import datetime, timezone


_RAW_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "raw")


def _ensure_raw_dir():
    os.makedirs(_RAW_DIR, exist_ok=True)


def _slugify(text: str, max_len: int = 40) -> str:
    """将文本转为安全的文件名片段"""
    # 移除 markdown 标记和特殊字符，保留中文。
    # 全角引号也要去：编译器把文件名写进 JSON 的"来源"字段时会把 “ 改写成 "，字符串提前结束
    text = re.sub(r'[#*`\[\](){}|\\/<>:"\'“”‘’]', '', text)
    text = text.strip().replace(" ", "-").replace("\n", "-")
    # 移除连续的短横线
    text = re.sub(r'-+', '-', text)
    text = text.strip('-')
    # 截断
    if len(text) > max_len:
        text = text[:max_len].rstrip('-')
    return text or "untitled"


def archive(content: str, source: str = "unknown", metadata: dict = None) -> str | None:
    """
    将内容归档到 raw/ 目录。

    Args:
        content: 原始内容全文
        source: 来源标识 (user_input / file_upload / web_clip)
        metadata: 额外元数据

    Returns:
        归档文件路径（相对于项目根目录），失败返回 None
    """
    try:
        _ensure_raw_dir()
    except OSError:
        print("[Raw Manager] WARNING: Cannot create raw/ directory, skipping archive")
        return None

    metadata = metadata or {}
    now = datetime.now(timezone.utc)
    timestamp_str = now.strftime("%Y%m%d_%H%M%S")

    # 从内容生成 slug
    first_line = content.split("\n")[0].strip()[:60]
    slug = _slugify(first_line)
    filename = f"{timestamp_str}_{slug}.md"
    filepath = os.path.join(_RAW_DIR, filename)

    # 避免文件名冲突
    counter = 1
    while os.path.exists(filepath):
        filename = f"{timestamp_str}_{slug}_{counter}.md"
        filepath = os.path.join(_RAW_DIR, filename)
        counter += 1

    # 构建 frontmatter
    tags = metadata.get("tags", [])
    tags_str = json_list_to_yaml(tags) if tags else "[]"

    frontmatter_lines = [
        "---",
        f"source: {source}",
        f"timestamp: {now.isoformat()}",
        f"tags: {tags_str}",
    ]
    # 追加额外 metadata
    for key, val in metadata.items():
        if key == "tags":
            continue
        if isinstance(val, str):
            frontmatter_lines.append(f"{key}: \"{val}\"")
        else:
            frontmatter_lines.append(f"{key}: {val}")
    frontmatter_lines.append("---")

    md_content = "\n".join(frontmatter_lines) + "\n\n" + content

    try:
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(md_content)
        rel_path = f"raw/{filename}"
        print(f"[Raw Manager] Archived: {rel_path}")
        return rel_path
    except OSError as e:
        print(f"[Raw Manager] WARNING: Failed to write {filepath}: {e}")
        return None


def archive_file_upload(content: str, filename: str, file_path: str = "") -> str | None:
    """
    为文件上传创建 raw/ 镜像。

    Args:
        content: 文件解析后的文本内容
        filename: 原始文件名
        file_path: 文件存储路径（如有）
    """
    metadata = {
        "original_filename": filename,
    }
    if file_path:
        metadata["file_path"] = file_path

    return archive(
        content=content,
        source="file_upload",
        metadata=metadata,
    )


def json_list_to_yaml(items: list) -> str:
    """简单的列表转 YAML 内联格式"""
    if not items:
        return "[]"
    return "[" + ", ".join(str(i) for i in items) + "]"


def get_raw_files() -> list[dict]:
    """列出 raw/ 目录中所有文件，按时间倒序"""
    _ensure_raw_dir()
    files = []
    for fname in os.listdir(_RAW_DIR):
        if not fname.endswith(".md"):
            continue
        fpath = os.path.join(_RAW_DIR, fname)
        stat = os.stat(fpath)
        files.append({
            "filename": fname,
            "path": f"raw/{fname}",
            "size": stat.st_size,
            "created": datetime.fromtimestamp(stat.st_ctime, tz=timezone.utc).isoformat(),
        })
    files.sort(key=lambda x: x["filename"], reverse=True)
    return files


def get_raw_content(filename: str) -> str | None:
    """读取 raw/ 中指定文件的内容"""
    fpath = os.path.join(_RAW_DIR, filename)
    if not os.path.exists(fpath):
        return None
    with open(fpath, "r", encoding="utf-8") as f:
        return f.read()
