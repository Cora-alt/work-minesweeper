"""按章节边界切分与智能打包器（含跨块 Overlap 与区间试扫支持）。"""

from __future__ import annotations

import re

from minesweeper.models import ChapterSegment, TextChunk

# 匹配常见中/日/英章节边界行（限制单行长度 <= 60 避免误匹配正文对白）
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:"
    r"第\s*[零一二三四五六七八九十百千万两〇0-9]+\s*[章话回节卷集幕部](?:[\s：:·\-—].*)?|"
    r"(?:序章|序幕|楔子|引子|终章|尾声|后记|番外|特典|闲话|间章|幕间|断章|外传)(?:[\s0-9零一二三四五六七八九十：:·\-—].*)?|"
    r"(?:Chapter|CHAPTER|Episode|EPISODE|Prologue|Epilogue|Volume)\s*[0-9IVXivx]*(?:[\s：:·\-—].*)?"
    r")$"
)


def split_into_chapters(cleaned_text: str) -> list[ChapterSegment]:
    """将清洗后的正文按章节边界切分为 ChapterSegment 列表。"""
    lines = cleaned_text.split("\n")
    chapters: list[ChapterSegment] = []
    current_title = "正文开头"
    current_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        is_heading = (
            bool(stripped)
            and len(stripped) <= 60
            and not stripped.startswith(("“", "「", "『", '"', "（", "("))
            and bool(_CHAPTER_HEADING_RE.match(stripped))
        )
        if is_heading:
            body = "\n".join(current_lines).strip()
            if body:
                chapters.append(
                    ChapterSegment(
                        index=len(chapters) + 1,
                        title=current_title,
                        text=body,
                        char_count=len(body),
                    )
                )
            current_title = stripped
            current_lines = [stripped]
        else:
            current_lines.append(line)

    tail = "\n".join(current_lines).strip()
    if tail:
        chapters.append(
            ChapterSegment(
                index=len(chapters) + 1,
                title=current_title,
                text=tail,
                char_count=len(tail),
            )
        )

    # 若全文完全没有识别到任何章节标记，按自然段落每 ~25,000 字人工分段
    if not chapters and cleaned_text.strip():
        chapters.append(
            ChapterSegment(
                index=1,
                title="全文",
                text=cleaned_text.strip(),
                char_count=len(cleaned_text.strip()),
            )
        )

    return chapters


def _split_oversized_text(text: str, max_chars: int) -> list[str]:
    """将超过 max_chars 的单章按自然段落边界拆分。"""
    if len(text) <= max_chars:
        return [text]
    paragraphs = text.split("\n")
    parts: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for para in paragraphs:
        p_len = len(para) + 1
        if buf and buf_len + p_len > max_chars:
            parts.append("\n".join(buf))
            buf = [para]
            buf_len = p_len
        elif p_len > max_chars:
            # 极端单段超长，按字数硬切
            if buf:
                parts.append("\n".join(buf))
                buf = []
                buf_len = 0
            for i in range(0, len(para), max_chars):
                parts.append(para[i : i + max_chars])
        else:
            buf.append(para)
            buf_len += p_len
    if buf:
        parts.append("\n".join(buf))
    return parts


def build_chunks(
    chapters: list[ChapterSegment],
    min_chars: int = 22000,
    max_chars: int = 32000,
    overlap_chars: int = 500,
    start_chapter: int = 1,
    max_chapters: int | None = None,
) -> list[TextChunk]:
    """按章节边界打包成 Chunk，并添加跨块 Overlap 防止跨块漏检。"""
    if not chapters:
        return []

    start_idx = max(0, start_chapter - 1)
    selected = chapters[start_idx:]
    if max_chapters is not None and max_chapters > 0:
        selected = selected[:max_chapters]

    raw_blocks: list[tuple[str, str, list[int], str]] = []
    buf_texts: list[str] = []
    buf_indices: list[int] = []
    buf_start_title = ""
    buf_end_title = ""
    buf_len = 0

    def _flush() -> None:
        nonlocal buf_texts, buf_indices, buf_start_title, buf_end_title, buf_len
        if buf_texts:
            raw_blocks.append(
                (buf_start_title, buf_end_title, list(buf_indices), "\n\n".join(buf_texts))
            )
            buf_texts = []
            buf_indices = []
            buf_start_title = ""
            buf_end_title = ""
            buf_len = 0

    for ch in selected:
        if ch.char_count > max_chars:
            _flush()
            sub_parts = _split_oversized_text(ch.text, max_chars)
            for idx_sub, sub in enumerate(sub_parts, start=1):
                sub_title = f"{ch.title} (Part {idx_sub}/{len(sub_parts)})"
                raw_blocks.append((sub_title, sub_title, [ch.index], sub))
            continue

        if buf_texts and buf_len + ch.char_count > max_chars:
            _flush()

        if not buf_texts:
            buf_start_title = ch.title
        buf_end_title = ch.title
        buf_texts.append(ch.text)
        buf_indices.append(ch.index)
        buf_len += ch.char_count + 2

        if buf_len >= min_chars:
            _flush()

    _flush()

    chunks: list[TextChunk] = []
    prev_tail = ""
    for i, (ch_start, ch_end, ch_indices, body) in enumerate(raw_blocks):
        has_overlap = False
        if i > 0 and overlap_chars > 0 and prev_tail:
            chunk_text = f"【上块尾部衔接参考（仅用于上下文连贯，避免遗漏跨块事件）】\n{prev_tail}\n\n【本块正文开始】\n{body}"
            has_overlap = True
        else:
            chunk_text = body

        chunks.append(
            TextChunk(
                chunk_index=i,
                chapter_start=ch_start,
                chapter_end=ch_end,
                chapter_indices=ch_indices,
                text=chunk_text,
                char_count=len(chunk_text),
                has_overlap_prefix=has_overlap,
            )
        )
        prev_tail = body[-overlap_chars:] if overlap_chars > 0 else ""

    return chunks
