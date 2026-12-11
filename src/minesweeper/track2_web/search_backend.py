"""轨道二联网搜索后端抽象：默认零 Key 免费 DDGS，可扩展 Tavily / 博查 / Gemini。"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from minesweeper.config import AppSettings
from minesweeper.models import WebSearchSnippet
from minesweeper.track2_web.decoder import is_low_value_pirate_or_broken_url
from minesweeper.track2_web.queries import SearchQuerySpec

logger = logging.getLogger(__name__)


class BaseSearchBackend(ABC):
    @abstractmethod
    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        """执行单条检索并返回摘要列表。"""

    def search_many(
        self,
        specs: list[SearchQuerySpec],
        max_results_per_query: int = 6,
        max_workers: int = 2,
    ) -> list[WebSearchSnippet]:
        """并发执行多维检索并按 URL 去重。"""
        all_snippets: list[WebSearchSnippet] = []
        seen_urls: set[str] = set()

        with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(specs)))) as pool:
            futures = {
                pool.submit(self.search_one, spec, max_results_per_query): spec for spec in specs
            }
            for fut in as_completed(futures):
                spec = futures[fut]
                try:
                    items = fut.result()
                except Exception as exc:
                    logger.warning("搜索查询失败 [%s]: %s", spec.query, exc)
                    continue
                for item in items:
                    key = item.url.strip() or f"{item.title}:{item.snippet[:40]}"
                    if key in seen_urls:
                        continue
                    seen_urls.add(key)
                    all_snippets.append(item)

        return all_snippets


class DDGSSearchBackend(BaseSearchBackend):
    """基于 ddgs v9 的免费零 API Key 搜索后端：并发聚合 Bing + Baidu（中文社区召回极佳），失败时回退 Yahoo。"""

    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        from ddgs import DDGS

        raw_rows: list[dict[str, str]] = []
        seen_hrefs: set[str] = set()
        # 实测国内/中文网络环境下 bing + baidu 稳定命中贴吧/知乎/NGA/Bangumi；auto/duckduckgo 易超时空返回
        primary_backends = ("bing", "baidu")
        for backend in primary_backends:
            try:
                batch = DDGS(timeout=12).text(
                    spec.query,
                    backend=backend,
                    max_results=max_results,
                )
                for row in batch or []:
                    href = str(row.get("href") or row.get("url") or "").strip()
                    if href and href in seen_hrefs:
                        continue
                    if href:
                        seen_hrefs.add(href)
                    raw_rows.append(row)
            except Exception as exc:
                logger.debug("DDGS backend=%s 查询异常 (%s): %s", backend, spec.query, exc)
                continue

        if not raw_rows:
            for fallback in ("yahoo", "yandex"):
                try:
                    batch = DDGS(timeout=12).text(
                        spec.query,
                        backend=fallback,
                        max_results=max_results,
                    )
                    if batch:
                        raw_rows.extend(batch)
                        break
                except Exception as exc:
                    logger.debug("DDGS fallback=%s 查询异常 (%s): %s", fallback, spec.query, exc)
                    continue

        snippets: list[WebSearchSnippet] = []
        for row in raw_rows:
            title = str(row.get("title") or "").strip()
            url = str(row.get("href") or row.get("url") or "").strip()
            body = str(row.get("body") or row.get("snippet") or "").strip()
            if not (title or body):
                continue
            if is_low_value_pirate_or_broken_url(url, title):
                continue
            snippets.append(
                WebSearchSnippet(
                    query=spec.query,
                    dimension=spec.dimension,
                    title=title,
                    url=url,
                    snippet=body,
                )
            )
        return snippets


class TavilySearchBackend(BaseSearchBackend):
    """可选 Tavily API 搜索后端。"""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        resp = httpx.post(
            "https://api.tavily.com/search",
            json={
                "api_key": self.api_key,
                "query": spec.query,
                "max_results": max_results,
                "search_depth": "advanced",
            },
            timeout=25.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return [
            WebSearchSnippet(
                query=spec.query,
                dimension=spec.dimension,
                title=str(item.get("title") or ""),
                url=str(item.get("url") or ""),
                snippet=str(item.get("content") or ""),
            )
            for item in data.get("results", [])
        ]


class BochaSearchBackend(BaseSearchBackend):
    """可选博查（Bocha）中文搜索 API 后端，对贴吧/知乎/NGA 召回极佳。"""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        resp = httpx.post(
            "https://api.bochaai.com/v1/web-search",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"query": spec.query, "count": max_results, "summary": True},
            timeout=25.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        pages = payload.get("data", {}).get("webPages", {}).get("value", [])
        return [
            WebSearchSnippet(
                query=spec.query,
                dimension=spec.dimension,
                title=str(item.get("name") or ""),
                url=str(item.get("url") or ""),
                snippet=str(item.get("summary") or item.get("snippet") or ""),
            )
            for item in pages
        ]


def create_search_backend(settings: AppSettings) -> BaseSearchBackend:
    if settings.web_search_backend == "tavily" and settings.tavily_api_key:
        return TavilySearchBackend(settings.tavily_api_key)
    if settings.web_search_backend == "bocha" and settings.bocha_api_key:
        return BochaSearchBackend(settings.bocha_api_key)
    return DDGSSearchBackend()
