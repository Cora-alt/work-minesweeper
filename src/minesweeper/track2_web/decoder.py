"""社区防吞黑话 & Emoji 预标注、来源社区识别与高信噪比排序工具。"""

from __future__ import annotations

from urllib.parse import urlparse

from minesweeper.config import RulesConfig

_COMMUNITY_MAPPING: list[tuple[str, str, int]] = [
    ("tieba.baidu.com", "百度贴吧", 10),
    ("nga.cn", "NGA", 10),
    ("ngabbs.com", "NGA", 10),
    ("saraba1st.com", "S1论坛", 9),
    ("bgm.tv", "Bangumi", 9),
    ("bangumi.tv", "Bangumi", 9),
    ("chii.in", "Bangumi", 9),
    ("zhihu.com", "知乎", 8),
    ("bahamut.com.tw", "巴哈姆特", 8),
    ("gamer.com.tw", "巴哈姆特", 8),
    ("ptt.cc", "PTT", 8),
    ("pttweb.cc", "PTT", 8),
    ("game.udn.com", "UDN游戏角落", 8),
    ("x.com", "X (Twitter)", 8),
    ("twitter.com", "X (Twitter)", 8),
    ("fanbox.cc", "Fanbox", 8),
    ("douban.com", "豆瓣", 7),
    ("bilibili.com", "B站", 7),
    ("dcard.tw", "Dcard", 7),
    ("lightnovel", "轻之国度", 7),
    ("lknovel", "轻之国度", 7),
    ("moegirl", "萌娘百科", 7),
    ("baike.baidu.com", "百度百科", 6),
    ("wikipedia.org", "维基百科", 6),
    ("myanimelist.net", "MAL", 6),
    ("reddit.com", "Reddit", 6),
    ("pixiv.net", "Pixiv", 6),
]

_LOW_VALUE_PIRATE_HOST_KW: tuple[str, ...] = (
    "hentaibook.",
    "hcomic.",
    "wnacg.",
    "nhentai.",
    "jmcomic.",
    "18comic.",
    "manhuagui.",
    "copymanga.",
    "colamanga.",
    "baozimh.",
    "mh1234.",
    "dmzj.",
    "hanman",
    "wuwumh",
    "budingmh",
)

_LOW_VALUE_PIRATE_TITLE_KW: tuple[str, ...] = (
    "污污漫畫",
    "污污漫画",
    "布丁漫画",
    "土豪漫画",
    "免费在线阅读",
    "免費線上看",
    "在线阅读全集",
    "在缐中文A漫",
    "在线中文A漫",
    "yandex: found",
    "無遮擋版免費在線閱讀",
)


def is_low_value_pirate_or_broken_url(url: str, title: str = "") -> bool:
    """识别盗版纯看图站或失效相对跳转链接（/go/v1/...），避免挤占社区排雷帖与百科上下文预算。"""
    u = (url or "").strip()
    if not u or not u.startswith(("http://", "https://")):
        return True
    host = urlparse(u).netloc.lower()
    if any(k in host for k in _LOW_VALUE_PIRATE_HOST_KW):
        return True
    t = (title or "").strip().lower()
    if t and any(k.lower() in t for k in _LOW_VALUE_PIRATE_TITLE_KW):
        return True
    return False


def detect_community_name(url: str) -> str:
    """根据 URL 识别社区来源名称，便于多源交叉核验。"""
    if not url:
        return "未知来源"
    host = urlparse(url).netloc.lower()
    for domain, label, _score in _COMMUNITY_MAPPING:
        if domain in host:
            return label
    return host or "网页"


def community_priority_score(url: str) -> int:
    """为 ACGN 真实讨论社区赋予更高权重，避免内容农场挤占上下文预算。"""
    if not url:
        return 0
    host = urlparse(url).netloc.lower()
    for domain, _label, score in _COMMUNITY_MAPPING:
        if domain in host:
            return score
    return 2


def annotate_slang_hints(text: str, rules: RulesConfig) -> list[str]:
    """扫描文本中命中的社区黑话/Emoji，返回解码提示列表。"""
    hits: list[str] = []
    lower = text.lower()
    for entry in rules.slang_glossary:
        matched_terms = [term for term in entry.slang if term.lower() in lower]
        if matched_terms:
            hits.append(f"{'/'.join(matched_terms)} => {entry.meaning}")
    return hits
