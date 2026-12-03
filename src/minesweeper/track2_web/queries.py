"""轨道二多维度并发检索词构造器（作品雷点、跨载体差异、社区风评与作者场外前科）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SearchQuerySpec:
    dimension: str
    query: str


def build_web_search_queries(work_title: str, author_name: str = "") -> list[SearchQuerySpec]:
    """构造 2~3 词高召回中文/社区检索矩阵（适配 Bing / Baidu 默认全词 AND 匹配特性）。"""
    title = work_title.strip()
    author = author_name.strip()

    queries: list[SearchQuerySpec] = [
        SearchQuerySpec(
            dimension="排雷与避雷评价",
            query=f"{title} 避雷",
        ),
        SearchQuerySpec(
            dimension="雷点与毒点核验",
            query=f"{title} 雷点",
        ),
        SearchQuerySpec(
            dimension="NTR与擦边争议（贴吧/社区）",
            query=f"{title} NTR",
        ),
        SearchQuerySpec(
            dimension="贴吧排雷与胃疼讨论",
            query=f"{title} 贴吧 雷",
        ),
        SearchQuerySpec(
            dimension="跨载体与后期炎上/结局核验",
            query=f"{title} 漫画 结局",
        ),
        SearchQuerySpec(
            dimension="作者场外创作（推特/Fanbox）",
            query=f"{title} 作者 推特",
        ),
    ]

    if author:
        queries.append(
            SearchQuerySpec(
                dimension="作者前科与场外背刺",
                query=f"{author} NTR",
            )
        )
        queries.append(
            SearchQuerySpec(
                dimension="作者历史风评",
                query=f"{author} 避雷",
            )
        )

    return queries
