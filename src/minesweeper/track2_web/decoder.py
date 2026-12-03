"""社区防吞黑话 & Emoji 预标注与来源社区识别工具。"""

from __future__ import annotations

from urllib.parse import urlparse

from minesweeper.config import RulesConfig


def detect_community_name(url: str) -> str:
    """根据 URL 识别社区来源名称，便于多源交叉核验。"""
    if not url:
        return "未知来源"
    host = urlparse(url).netloc.lower()
    mapping = [
        ("tieba.baidu.com", "百度贴吧"),
        ("nga.cn", "NGA"),
        ("ngabbs.com", "NGA"),
        ("zhihu.com", "知乎"),
        ("bgm.tv", "Bangumi"),
        ("bangumi.tv", "Bangumi"),
        ("chii.in", "Bangumi"),
        ("douban.com", "豆瓣"),
        ("bilibili.com", "B站"),
        ("x.com", "X (Twitter)"),
        ("twitter.com", "X (Twitter)"),
        ("fanbox.cc", "Fanbox"),
        ("pixiv.net", "Pixiv"),
        ("moegirl", "萌娘百科"),
        ("reddit.com", "Reddit"),
        ("myanimelist.net", "MAL"),
        ("ptt.cc", "PTT"),
        ("bahamut.com.tw", "巴哈姆特"),
    ]
    for domain, label in mapping:
        if domain in host:
            return label
    return host or "网页"


def annotate_slang_hints(text: str, rules: RulesConfig) -> list[str]:
    """扫描文本中命中的社区黑话/Emoji，返回解码提示列表。"""
    hits: list[str] = []
    lower = text.lower()
    for entry in rules.slang_glossary:
        matched_terms = [term for term in entry.slang if term.lower() in lower]
        if matched_terms:
            hits.append(f"{'/'.join(matched_terms)} => {entry.meaning}")
    return hits
