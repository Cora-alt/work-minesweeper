"""本地小说读取器：支持 .txt（自动编码检测）与 .epub。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from bs4 import BeautifulSoup
from charset_normalizer import from_bytes


def infer_title_and_author(file_path: Path) -> tuple[str, str]:
    """从文件名智能推测作品名与作者名，例如 '【完结】竹林管理员 作者：_172.txt'。"""
    stem = file_path.stem.strip()
    author = ""
    m = re.search(r"(?:作者|著|by)\s*[:：]\s*(.+)$", stem, re.IGNORECASE)
    if m:
        author = m.group(1).strip()
        stem = stem[: m.start()].strip()
    # 去掉常见状态前缀与尾标点
    stem = re.sub(r"^【\s*(?:完结|全本|精校|未删减|连载中?|番外)\s*】\s*", "", stem)
    stem = stem.strip(" 。._-《》【】")
    return stem or file_path.stem, author


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _load_txt(file_path: Path) -> tuple[str, str]:
    raw = file_path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "utf-16"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    best = from_bytes(raw).best()
    if best is not None:
        return str(best), best.encoding or "unknown"
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _load_epub(file_path: Path) -> tuple[str, str]:
    from ebooklib import ITEM_DOCUMENT, epub

    book = epub.read_epub(str(file_path))
    parts: list[str] = []
    # 按 spine 顺序读取正文
    spine_ids = [item_id for item_id, _ in book.spine]
    seen_ids: set[str] = set()

    def _extract_item(item: object) -> None:
        raw_html = item.get_content()  # type: ignore[attr-defined]
        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(["script", "style", "nav"]):
            tag.decompose()
        text = soup.get_text("\n")
        cleaned = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if cleaned:
            parts.append(cleaned)

    for sid in spine_ids:
        item = book.get_item_with_id(sid)
        if item is not None and item.get_type() == ITEM_DOCUMENT:
            seen_ids.add(sid)
            _extract_item(item)

    for item in book.get_items_of_type(ITEM_DOCUMENT):
        if item.get_id() not in seen_ids:
            _extract_item(item)

    return "\n\n".join(parts), "epub-utf-8"


def load_book_text(file_path: Path) -> tuple[str, str, str, str]:
    """读取本地 .txt / .epub，返回 (raw_text, encoding, inferred_title, inferred_author)。"""
    if not file_path.exists():
        raise FileNotFoundError(f"找不到小说文件: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".txt":
        text, enc = _load_txt(file_path)
    elif suffix == ".epub":
        text, enc = _load_epub(file_path)
    else:
        raise ValueError(f"暂不支持的文件格式: {suffix}（当前支持 .txt / .epub）")

    title, author = infer_title_and_author(file_path)
    return text, enc, title, author
