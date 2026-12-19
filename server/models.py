"""
ChatKB 数据模型 — Pydantic schemas
"""
from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None
    category: Optional[str] = None  # daily / code / training


class ChatResponse(BaseModel):
    reply: str
    conversation_id: str
    actions: list[dict] = Field(default_factory=list)


class EntryOut(BaseModel):
    id: str
    content: str
    summary: Optional[str] = None
    entry_type: str = "note"
    tags: list[str] = Field(default_factory=list)
    source: Optional[str] = None
    created_at: str
    updated_at: str
