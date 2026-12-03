"""清洗器、切片器与文件名推断单元测试。"""

from __future__ import annotations

from pathlib import Path

from minesweeper.track1_text.chunker import build_chunks, split_into_chapters
from minesweeper.track1_text.cleaner import clean_novel_text
from minesweeper.track1_text.loader import infer_title_and_author


def test_infer_title_and_author() -> None:
    t1, a1 = infer_title_and_author(Path("我当备胎女友也没关系。 作者：西条阳.txt"))
    assert t1 == "我当备胎女友也没关系"
    assert a1 == "西条阳"

    t2, a2 = infer_title_and_author(Path("【完结】竹林管理员 作者：_172.txt"))
    assert t2 == "竹林管理员"
    assert a2 == "_172"


def test_clean_novel_text_removes_html_junk_and_duplicates() -> None:
    raw = (
        "序章\n"
        '<img src="https://example.com/1.jpg" />这是第一段足够长的正文内容用于验证防盗重复段落过滤是否正常工作不会误伤。\n'
        "Was this page helpful? Yes No\n"
        "这是第一段足够长的正文内容用于验证防盗重复段落过滤是否正常工作不会误伤。\n"
        "点击下一页继续阅读\n"
        "“嗯。”\n"
        "“嗯。”\n"
        "第1话 开始\n"
        "正文第二段&amp;测试<br/>换行。\n"
    )
    cleaned, stats = clean_novel_text(raw, "utf-8")
    assert "<img" not in cleaned
    assert "<br" not in cleaned
    assert "Was this page helpful" not in cleaned
    assert "点击下一页继续阅读" not in cleaned
    assert stats.html_tags_removed == 2
    assert stats.junk_lines_removed == 2
    assert stats.duplicate_paragraphs_removed == 1
    # 短对白不被防盗去重误删
    assert cleaned.count("“嗯。”") == 2
    assert "&测试" in cleaned


def test_split_and_chunk_with_overlap_and_chapter_range() -> None:
    chapters_text = "\n".join(
        [
            f"第{i}章 测试标题{i}\n" + (f"这是第{i}章的正文内容段落。" * 120)
            for i in range(1, 11)
        ]
    )
    chapters = split_into_chapters(chapters_text)
    assert len(chapters) == 10
    assert chapters[0].title == "第1章 测试标题1"

    chunks = build_chunks(
        chapters,
        min_chars=3000,
        max_chars=5000,
        overlap_chars=200,
        start_chapter=1,
        max_chapters=6,
    )
    assert len(chunks) >= 2
    assert chunks[0].has_overlap_prefix is False
    assert chunks[1].has_overlap_prefix is True
    assert all(max(c.chapter_indices) <= 6 for c in chunks)
