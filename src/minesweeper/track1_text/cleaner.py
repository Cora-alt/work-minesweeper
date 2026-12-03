"""正文爬虫杂质清洗器：去除 HTML 残余、拦截残页、水印广告与防盗重复段。"""

from __future__ import annotations

import html
import re
from collections import deque

from minesweeper.models import CleanStats

# HTML 标签残余（含 <img>, <br/>, <p>, <div ...> 等）
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^<>]{0,300})?/?>")

# 常见爬虫抓取拦截页 / 盗版站广告行
_JUNK_LINE_PATTERNS = [
    re.compile(r"was\s+this\s+page\s+helpful\?\s*(yes\s*no)?", re.IGNORECASE),
    re.compile(r"please\s+enable\s+javascript", re.IGNORECASE),
    re.compile(r"checking\s+your\s+browser\s+before\s+accessing", re.IGNORECASE),
    re.compile(r"^\s*(?:本章未完|点击下一页继续阅读|请记住本书首发域名|手机用户请浏览|天才一秒记住|笔趣阁|铅笔小说|顶点小说|一秒记住|最新章节全文阅读).*$"),
    re.compile(r"^\s*https?://\S+\s*$"),
    re.compile(r"^\s*www\.[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\s*$"),
    re.compile(r"^\s*(?:上一章|下一章|返回目录|加入书签|投推荐票|目录)\s*(?:\|\s*(?:上一章|下一章|返回目录|加入书签|投推荐票|目录)\s*)*$"),
]

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_PARA_NORM_RE = re.compile(r"[\s，。！？、；：\"'“”‘’,.!?;:\-—…（）()《》【】\[\]]+")


def _normalize_para_for_dedup(para: str) -> str:
    return _PARA_NORM_RE.sub("", para).lower()


def clean_novel_text(raw_text: str, detected_encoding: str = "utf-8") -> tuple[str, CleanStats]:
    """清洗爬虫抓取残留杂质与连续防盗重复段落，返回 (cleaned_text, CleanStats)。"""
    stats = CleanStats(
        original_chars=len(raw_text),
        detected_encoding=detected_encoding,
    )

    # 1. 统一换行符、去除零宽字符、HTML 实体反转义
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ZERO_WIDTH_RE.sub("", text)
    text = html.unescape(text)

    # 2. 移除 HTML 标签（如 <img> / <br> / <div ...>）
    text, html_count = _HTML_TAG_RE.subn("", text)
    stats.html_tags_removed = html_count

    # 3. 逐行过滤拦截残页/盗版站广告 + 相邻防盗重复段落去重
    cleaned_lines: list[str] = []
    recent_hashes: deque[str] = deque(maxlen=8)
    blank_streak = 0

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            blank_streak += 1
            if blank_streak <= 1 and cleaned_lines:
                cleaned_lines.append("")
            continue

        # 检查是否命中抓取垃圾行
        if any(pat.search(line) for pat in _JUNK_LINE_PATTERNS):
            stats.junk_lines_removed += 1
            continue

        # 滑动窗口防盗重复长段落过滤（仅对 >= 28 字的正文段生效，防误杀短台词）
        norm = _normalize_para_for_dedup(line)
        if len(norm) >= 28:
            if norm in recent_hashes:
                stats.duplicate_paragraphs_removed += 1
                continue
            recent_hashes.append(norm)

        blank_streak = 0
        cleaned_lines.append(line)

    cleaned_text = "\n".join(cleaned_lines).strip()
    stats.cleaned_chars = len(cleaned_text)
    return cleaned_text, stats
