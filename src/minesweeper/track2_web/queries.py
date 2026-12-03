"""轨道二多维度并发检索词构造器（按漫画/动漫/轻小说/Galgame 载体定制 + 作者防撞车 + 二轮补搜）。"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchQuerySpec:
    dimension: str
    query: str


def _parse_aliases(aliases: str) -> list[str]:
    if not aliases.strip():
        return []
    parts = re.split(r"[,，/／|｜\n]+", aliases)
    return [p.strip() for p in parts if len(p.strip()) >= 2][:2]


def _dedup_specs(specs: list[SearchQuerySpec]) -> list[SearchQuerySpec]:
    seen: set[str] = set()
    out: list[SearchQuerySpec] = []
    for spec in specs:
        key = " ".join(spec.query.lower().split())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(spec)
    return out


def build_web_search_queries(
    work_title: str,
    author_name: str = "",
    media_type: str = "mixed",
    aliases: str = "",
    focus_hint: str = "",
    deep_mode: bool = True,
) -> list[SearchQuerySpec]:
    """构造按作品载体定制的 2~4 词高召回中文社区检索矩阵（适配 Bing / Baidu 默认全词 AND 匹配）。"""
    title = work_title.strip()
    author = author_name.strip()
    mt = (media_type or "mixed").strip().lower()
    alias_list = _parse_aliases(aliases)
    focus = focus_hint.strip()

    queries: list[SearchQuerySpec] = []

    if mt == "manga":
        queries.extend(
            [
                SearchQuerySpec("漫画排雷与避雷评价", f"{title} 漫画 避雷"),
                SearchQuerySpec("漫画雷点与毒点核验", f"{title} 漫画 雷点"),
                SearchQuerySpec("漫画 NTR / 绿帽 / 擦边争议", f"{title} 漫画 NTR"),
                SearchQuerySpec("贴吧排雷与防吞黑话讨论", f"{title} 漫画 贴吧 雷"),
                SearchQuerySpec("漫画后期结局 / 炎上 / 党争", f"{title} 漫画 结局"),
                SearchQuerySpec("全网口碑与胃疼预警", f"{title} 避雷"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("漫画跨载体与动画差异", f"{title} 漫画 党争 评价"),
                    SearchQuerySpec("漫画家场外创作（推特/Fanbox/同人志）", f"{title} 作者 推特"),
                ]
            )
    elif mt == "anime":
        queries.extend(
            [
                SearchQuerySpec("动漫排雷与避雷评价", f"{title} 动漫 避雷"),
                SearchQuerySpec("动画雷点与胃疼讨论", f"{title} 动画 雷点"),
                SearchQuerySpec("动画删减与原著跨载体差异", f"{title} 动画 原作 区别"),
                SearchQuerySpec("NTR / 党争 / 贴吧排雷", f"{title} NTR 贴吧"),
                SearchQuerySpec("Bangumi / 知乎 / 结局炎上核验", f"{title} 结局 评价"),
                SearchQuerySpec("原著漫画/小说后期排雷", f"{title} 原作 避雷"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("Bangumi / NGA 番剧风评", f"{title} Bangumi 雷"),
                    SearchQuerySpec("原作者场外动态（推特/Fanbox）", f"{title} 作者 推特"),
                ]
            )
    elif mt == "novel":
        queries.extend(
            [
                SearchQuerySpec("轻小说排雷与避雷评价", f"{title} 避雷"),
                SearchQuerySpec("轻小说雷点与毒点核验", f"{title} 雷点"),
                SearchQuerySpec("NTR 与擦边争议（贴吧/社区）", f"{title} NTR"),
                SearchQuerySpec("贴吧排雷与胃疼讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("结局归宿与后期口碑核验", f"{title} 结局 评价"),
                SearchQuerySpec("跨载体差异（Web/文库/漫画）", f"{title} 漫画 结局"),
            ]
        )
        if deep_mode:
            queries.append(SearchQuerySpec("作者场外创作（推特/Fanbox）", f"{title} 作者 推特"))
    elif mt == "game":
        queries.extend(
            [
                SearchQuerySpec("Galgame / 游戏避雷评价", f"{title} 避雷"),
                SearchQuerySpec("游戏雷点与 NTR 核验", f"{title} NTR"),
                SearchQuerySpec("贴吧 / Bangumi 排雷讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("线路结局与感情线评价", f"{title} 结局 线路"),
                SearchQuerySpec("毒点与剧情槽点核验", f"{title} 雷点"),
            ]
        )
        if deep_mode:
            queries.append(SearchQuerySpec("剧作/画师场外口碑", f"{title} 作者 推特"))
    else:
        queries.extend(
            [
                SearchQuerySpec("排雷与避雷评价", f"{title} 避雷"),
                SearchQuerySpec("雷点与毒点核验", f"{title} 雷点"),
                SearchQuerySpec("NTR与擦边争议（贴吧/社区）", f"{title} NTR"),
                SearchQuerySpec("贴吧排雷与胃疼讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("跨载体与后期炎上/结局核验", f"{title} 漫画 结局"),
                SearchQuerySpec("作者场外创作（推特/Fanbox）", f"{title} 作者 推特"),
            ]
        )

    # 作者名组合词：防止同名作品撞车 + 联动深挖作者前科/场外背刺
    if author:
        media_kw = {"manga": "漫画", "anime": "动画", "novel": "小说", "game": "游戏"}.get(mt, "")
        if media_kw:
            queries.append(
                SearchQuerySpec("作品+作者精准定位（防撞车）", f"{title} {author} {media_kw}")
            )
        queries.append(
            SearchQuerySpec("作品+作者口碑精准核验", f"{title} {author} 避雷")
        )
        queries.append(
            SearchQuerySpec("作者前科与场外背刺", f"{author} NTR")
        )
        queries.append(
            SearchQuerySpec("作者历史风评", f"{author} 避雷")
        )
        if deep_mode and mt in ("manga", "anime", "mixed"):
            queries.append(
                SearchQuerySpec("作者 X / Fanbox 场外动态", f"{author} 推特 Fanbox")
            )

    # 别名 / 原文名补充检索（适合冷门日漫/韩漫译名不统一场景）
    for alias in alias_list:
        queries.append(SearchQuerySpec(f"别名排雷检索（{alias}）", f"{alias} 避雷"))
        if deep_mode:
            queries.append(SearchQuerySpec(f"别名 NTR / 争议核验（{alias}）", f"{alias} NTR"))

    # 用户特别关注的线索词
    if focus:
        queries.append(SearchQuerySpec("自定义关注线索定向核验", f"{title} {focus}"))

    return _dedup_specs(queries)


def build_fallback_deep_queries(
    work_title: str,
    author_name: str = "",
    media_type: str = "mixed",
    aliases: str = "",
) -> list[SearchQuerySpec]:
    """当第一轮召回偏稀疏或缺乏高信噪比社区讨论时，自动触发第二轮宽口径补搜。"""
    title = work_title.strip()
    author = author_name.strip()
    mt = (media_type or "mixed").strip().lower()
    alias_list = _parse_aliases(aliases)

    specs: list[SearchQuerySpec] = [
        SearchQuerySpec("二轮补搜：全网口碑与吐槽", f"{title} 评价 吐槽"),
        SearchQuerySpec("二轮补搜：剧情争议与感情线", f"{title} 剧情 女主"),
        SearchQuerySpec("二轮补搜：贴吧/NGA/知乎讨论", f"{title} NGA 知乎"),
    ]
    if mt == "manga":
        specs.append(SearchQuerySpec("二轮补搜：漫画剧情与完结风评", f"{title} 漫画 评价"))
    elif mt == "anime":
        specs.append(SearchQuerySpec("二轮补搜：动漫口碑与观后感", f"{title} 动漫 评价"))
    if author:
        specs.append(SearchQuerySpec("二轮补搜：作品+作者剧情口碑", f"{title} {author} 评价"))
    for alias in alias_list[:1]:
        specs.append(SearchQuerySpec(f"二轮补搜：别名口碑（{alias}）", f"{alias} 评价"))
    return _dedup_specs(specs)
