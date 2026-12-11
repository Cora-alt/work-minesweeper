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


def test_multi_volume_natural_sorting_title_inference_and_merge(tmp_path: Path) -> None:
    """验证多卷分册自然排序（含中文卷号、两位数卷号、番外置后）、系列书名推导与合订本合并切片。"""
    from minesweeper.track1_text.loader import (
        infer_series_title_and_author,
        merge_volume_files_to_txt,
        sort_volume_paths,
    )

    # 1. 阿拉伯数字 + 番外自然排序（防止 1, 10, 2 字典序乱排）
    raw_paths = [
        Path("纯爱恋爱喜剧 第10卷.epub"),
        Path("纯爱恋爱喜剧 番外.epub"),
        Path("纯爱恋爱喜剧 第2卷.epub"),
        Path("纯爱恋爱喜剧 第1卷.epub"),
    ]
    sorted_names = [p.name for p in sort_volume_paths(raw_paths)]
    assert sorted_names == [
        "纯爱恋爱喜剧 第1卷.epub",
        "纯爱恋爱喜剧 第2卷.epub",
        "纯爱恋爱喜剧 第10卷.epub",
        "纯爱恋爱喜剧 番外.epub",
    ]
    series_title, _ = infer_series_title_and_author(raw_paths)
    assert series_title == "纯爱恋爱喜剧"

    # 2. 中文卷号排序
    cn_paths = [Path("物语 第十一卷.epub"), Path("物语 第二卷.epub"), Path("物语 第一卷.epub")]
    assert [p.name for p in sort_volume_paths(cn_paths)] == [
        "物语 第一卷.epub",
        "物语 第二卷.epub",
        "物语 第十一卷.epub",
    ]

    # 3. 真实合并多卷文件为合订本 .txt，并校验章节切分保留清晰卷标分隔
    v2 = tmp_path / "青梅恋爱咨询 02 作者：某老师.txt"
    v1 = tmp_path / "青梅恋爱咨询 01 作者：某老师.txt"
    v1.write_text("第1章 初遇\n这是第一卷第一章正文内容。", encoding="utf-8")
    v2.write_text("第1章 新学期\n这是第二卷第一章正文内容。", encoding="utf-8")

    merged_out = tmp_path / "merged.txt"
    out_path, inferred_t, inferred_a, ordered = merge_volume_files_to_txt([v2, v1], merged_out, sort_volumes=True)
    assert out_path.exists()
    assert inferred_t == "青梅恋爱咨询"
    assert inferred_a == "某老师"
    assert ordered == [v1.name, v2.name]

    merged_txt = out_path.read_text(encoding="utf-8")
    assert merged_txt.index("第一卷第一章正文内容") < merged_txt.index("第二卷第一章正文内容")
    chaps = split_into_chapters(merged_txt)
    assert any(c.title.startswith("第1卷") for c in chaps)
    assert any(c.title.startswith("第2卷") for c in chaps)

