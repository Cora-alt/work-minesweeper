"""SQLite 数据库初始化与标题归一化工具。"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_PUNCT_RE = re.compile(r"[\s《》〈〉「」『』【】\[\]()（）·・.,。，!！?？:：;；\-_~～'\"“”‘’]+")


def normalize_name(text: str) -> str:
    """将作品名或作者名归一化，便于别名与黑名单去重检索。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text).strip().lower()
    # 去掉常见文件名附带的【完结】/作者：后缀
    s = re.sub(r"【\s*(完结|全本|精校|番外|未删减)\s*】", "", s)
    s = re.sub(r"作者\s*[:：].*$", "", s)
    s = _PUNCT_RE.sub("", s)
    return s


class DatabaseManager:
    """SQLite 连接与 DDL 初始化管理器。"""

    def __init__(self, db_path: Path, schema_path: Path) -> None:
        self.db_path = db_path
        self.schema_path = schema_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def initialize(self) -> None:
        ddl = self.schema_path.read_text(encoding="utf-8")
        with self.connect() as conn:
            conn.executescript(ddl)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
