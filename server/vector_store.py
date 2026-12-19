"""
ChatKB 向量存储层 — ChromaDB 语义检索

- 嵌入函数按 config.yaml 的 vector 段选择：ollama（bge-m3 等多语模型，走 GPU）或 chromadb 默认（MiniLM，英文）
- 单一 collection，分类（daily/code/training）放 metadata 用 where 过滤：
  早先按分类拆 4 个 collection，一次搜索要嵌入 4 次、查 4 次，占了搜索耗时的大头
- collection 名带嵌入模型后缀：维度不同不能混用，旧索引留着可回滚
"""
import os
import re
import chromadb
import httpx
import yaml

_data_root = os.environ.get("CHATKB_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
DATA_DIR = os.path.join(_data_root, "vectors")
COLLECTION_NAME = "knowledge_all"
_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")
DEFAULT_CATEGORY = "daily"

_client = None
_collection = None
_embedding = None          # None = 未初始化；False = 用 chromadb 默认（MiniLM）
_EMBED_BATCH = 16


class OllamaEmbedding:
    """
    chromadb EmbeddingFunction 协议：__call__(input: list[str]) -> list[list[float]]。
    走 Ollama /api/embed（批量接口）。chromadb 默认的 all-MiniLM-L6-v2 是英文模型，
    中文相似度全是噪音且 CPU 上单次 4~11 秒；bge-m3 之类多语模型走 GPU 几百毫秒。
    """

    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434", timeout: float = 120.0):
        self.model = model
        # Windows 上 localhost 先解析到 ::1，Ollama 只听 IPv4，httpx 要等 2.5s 才回退——单次嵌入 0.4s 变 3s
        self.base_url = base_url.rstrip("/").replace("://localhost", "://127.0.0.1")
        self.timeout = timeout

    def __call__(self, input):  # noqa: A002  chromadb 规定的参数名
        texts = list(input)
        out: list[list[float]] = []
        with httpx.Client(timeout=self.timeout) as client:
            for i in range(0, len(texts), _EMBED_BATCH):
                # keep_alive 1h：模型只有几百 MB，常驻省掉每次冷加载
                resp = client.post(f"{self.base_url}/api/embed",
                                   json={"model": self.model, "input": texts[i:i + _EMBED_BATCH],
                                         "keep_alive": "1h"})
                resp.raise_for_status()
                out.extend(resp.json()["embeddings"])
        return out

    def name(self) -> str:  # chromadb 0.6 会在持久化 collection 配置时调用
        return f"ollama:{self.model}"


def _vector_config() -> dict:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            return (yaml.safe_load(f) or {}).get("vector", {}) or {}
    except FileNotFoundError:
        return {}


def _get_embedding():
    """按 config.yaml 的 vector 段选嵌入函数；没配就用 chromadb 默认。"""
    global _embedding
    if _embedding is None:
        cfg = _vector_config()
        if cfg.get("provider") == "ollama":
            _embedding = OllamaEmbedding(
                model=cfg.get("model", "bge-m3"),
                base_url=cfg.get("base_url", "http://localhost:11434"),
            )
        else:
            _embedding = False
    return _embedding


def describe_embedding() -> str:
    ef = _get_embedding()
    return ef.name() if ef else "chromadb-default(all-MiniLM-L6-v2)"


def _collection_name(base: str = COLLECTION_NAME) -> str:
    ef = _get_embedding()
    if not ef:
        return base
    return f"{base}__{re.sub(r'[^A-Za-z0-9_-]', '-', ef.model)}"


def _get_client():
    """获取 ChromaDB 客户端（懒加载单例）"""
    global _client
    if _client is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        # 关掉匿名遥测。注意：日志里 "Failed to send telemetry event ... capture() takes 1
        # positional argument" 是 chromadb 0.6 调 posthog>=6 的签名不兼容，在 disabled 判断之前
        # 就抛了，这个开关消不掉它；无害，要根治得把 posthog 降到 <6 或升级 chromadb
        _client = chromadb.PersistentClient(
            path=DATA_DIR,
            settings=chromadb.Settings(anonymized_telemetry=False),
        )
    return _client


def _get_collection():
    global _collection
    if _collection is None:
        kwargs = {"name": _collection_name(), "metadata": {"hnsw:space": "cosine"}}
        ef = _get_embedding()
        if ef:
            kwargs["embedding_function"] = ef
        _collection = _get_client().get_or_create_collection(**kwargs)
    return _collection


def _document(summary: str, content: str, tags: list[str]) -> str:
    return f"{summary or ''}\n{content}\n{' '.join(tags or [])}"


def _metadata(summary: str, tags: list[str], category: str) -> dict:
    return {"summary": summary or "", "tags": ",".join(tags or []), "category": category or DEFAULT_CATEGORY}


def _where(category: str | None, tag_filter: str | None) -> dict | None:
    conds = []
    if category:
        conds.append({"category": {"$eq": category}})
    if tag_filter:
        conds.append({"tags": {"$contains": tag_filter}})
    if not conds:
        return None
    return conds[0] if len(conds) == 1 else {"$and": conds}


def _rows(results: dict, skip_id: str | None = None) -> list[dict]:
    out = []
    if not results or not results.get("ids") or not results["ids"][0]:
        return out
    for i, entry_id in enumerate(results["ids"][0]):
        if entry_id == skip_id:
            continue
        meta = results["metadatas"][0][i] if results.get("metadatas") else {}
        dist = results["distances"][0][i] if results.get("distances") else 0
        out.append({"id": entry_id, "distance": dist,
                    "summary": meta.get("summary", ""), "tags": meta.get("tags", "")})
    return out


def add_entry(entry_id: str, content: str, summary: str = "", tags: list[str] = None, category: str = None):
    """添加条目到向量索引"""
    _get_collection().upsert(
        ids=[entry_id],
        documents=[_document(summary, content, tags)],
        metadatas=[_metadata(summary, tags, category)],
    )


def remove_entry(entry_id: str, category: str = None):
    """从向量索引中删除条目"""
    try:
        _get_collection().delete(ids=[entry_id])
    except Exception:
        pass


def semantic_search(query: str, limit: int = 10, tag_filter: str = None, category: str = None) -> list[dict]:
    """语义搜索 — 返回 [{id, distance, summary, tags}, ...]；category 为 None 时不限分类"""
    col = _get_collection()
    count = col.count()
    if count == 0:
        return []
    ef = _get_embedding()
    q = {"query_embeddings": [ef([query])[0]]} if ef else {"query_texts": [query]}
    n = min(limit, count)
    try:
        results = col.query(**q, n_results=n, where=_where(category, tag_filter))
    except Exception:
        results = col.query(**q, n_results=n)
    return _rows(results)


def get_similar(entry_id: str, limit: int = 5, category: str = None) -> list[dict]:
    """查找与指定条目相似的条目"""
    col = _get_collection()
    count = col.count()
    if count <= 1:
        return []
    try:
        got = col.get(ids=[entry_id], include=["embeddings"])
        if got["embeddings"] is None or len(got["embeddings"]) == 0:
            return []
        results = col.query(query_embeddings=[got["embeddings"][0]], n_results=min(limit + 1, count),
                            where=_where(category, None))
        return _rows(results, skip_id=entry_id)[:limit]
    except Exception:
        return []


def reindex_all(entries: list[dict]):
    """清空当前 collection 后按批重建"""
    col = _get_collection()
    existing = col.get()["ids"]
    if existing:
        col.delete(ids=existing)
    for i in range(0, len(entries), _EMBED_BATCH):
        batch = entries[i:i + _EMBED_BATCH]
        col.upsert(
            ids=[e["id"] for e in batch],
            documents=[_document(e.get("summary", ""), e.get("content", ""), e.get("tags", [])) for e in batch],
            metadatas=[_metadata(e.get("summary", ""), e.get("tags", []), e.get("category")) for e in batch],
        )


def count() -> int:
    return _get_collection().count()


def indexed_ids() -> set[str]:
    """当前 collection 里所有条目 id（只取 id，不取向量和正文）。"""
    return set(_get_collection().get(include=[])["ids"])
