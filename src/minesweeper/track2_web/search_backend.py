"""轨道二联网搜索后端抽象：默认零 Key 免费 DDGS，可扩展 Tavily / 博查 / Gemini。"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import httpx

from minesweeper.config import AppSettings
from minesweeper.models import WebSearchSnippet
from minesweeper.track2_web.decoder import is_low_value_pirate_or_broken_url
from minesweeper.track2_web.queries import SearchQuerySpec, to_simplified_title

logger = logging.getLogger(__name__)

# 海外免费搜索引擎连通性探测缓存（避免每次查询反复探测，缓存 60 秒）
_OVERSEAS_PROBE_LOCK = threading.Lock()
_OVERSEAS_PROBE_STATE: tuple[float, bool] | None = None
_OVERSEAS_PROBE_TTL_SECONDS = 60.0


def reset_overseas_probe_cache() -> None:
    """重置海外搜索引擎连通性缓存（供测试或用户切换代理后即时生效）。"""
    global _OVERSEAS_PROBE_STATE
    with _OVERSEAS_PROBE_LOCK:
        _OVERSEAS_PROBE_STATE = None


def probe_overseas_search_reachable(timeout_sec: float = 2.2) -> bool:
    """快速探测当前网络（含系统/环境变量代理）能否在 2 秒内连上海外免费搜索引擎。

    无代理的国内直连网络会在 <= 2.2s 内快速返回 False，避免 DDGS 逐个死等 7 个被墙引擎导致界面卡死。
    """
    global _OVERSEAS_PROBE_STATE
    now = time.monotonic()
    with _OVERSEAS_PROBE_LOCK:
        if _OVERSEAS_PROBE_STATE is not None and (now - _OVERSEAS_PROBE_STATE[0]) < _OVERSEAS_PROBE_TTL_SECONDS:
            return _OVERSEAS_PROBE_STATE[1]

    reachable = False
    probe_timeout = httpx.Timeout(timeout_sec, connect=min(1.8, timeout_sec))
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    for probe_url in ("https://html.duckduckgo.com", "https://search.yahoo.com"):
        try:
            with httpx.Client(timeout=probe_timeout, follow_redirects=False, headers=headers) as client:
                resp = client.head(probe_url)
                if resp.status_code < 500 or resp.status_code in (301, 302, 403, 405):
                    reachable = True
                    break
        except Exception as exc:
            logger.debug("海外搜索连通性探测失败 (%s): %s", probe_url, exc)
            continue

    with _OVERSEAS_PROBE_LOCK:
        _OVERSEAS_PROBE_STATE = (time.monotonic(), reachable)
    return reachable


def search_bangumi_public_api(
    work_title: str,
    author_name: str = "",
    media_type: str = "mixed",
    max_results: int = 4,
) -> list[WebSearchSnippet]:
    """调用 Bangumi 官方公开检索 API（api.bgm.tv，国内直连无需代理、无需 Key），补充官方简介、评分与标签。"""
    kw = to_simplified_title(work_title).strip() or work_title.strip()
    if not kw:
        return []
    # Bangumi subject type: 1=书籍(漫画/轻小说), 2=动画, 4=游戏
    type_filter_map = {
        "manga": [1],
        "novel": [1],
        "anime": [2],
        "game": [4],
    }
    payload: dict[str, object] = {"keyword": kw}
    if media_type in type_filter_map:
        payload["filter"] = {"type": type_filter_map[media_type]}
    headers = {
        "User-Agent": "WorkMinesweeper/1.0 (https://github.com/Cora-alt/work-minesweeper)",
        "Accept": "application/json",
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(5.0, connect=2.5), headers=headers) as client:
            resp = client.post(
                "https://api.bgm.tv/v0/search/subjects",
                json=payload,
                params={"limit": max_results},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
    except Exception as exc:
        logger.debug("Bangumi 公开 API 检索跳过 (%s): %s", kw, exc)
        return []

    snippets: list[WebSearchSnippet] = []
    for item in (data.get("data") or [])[:max_results]:
        sid = item.get("id")
        if not sid:
            continue
        name_cn = str(item.get("name_cn") or "").strip()
        name_raw = str(item.get("name") or "").strip()
        display = f"{name_cn} ({name_raw})" if (name_cn and name_raw and name_cn != name_raw) else (name_cn or name_raw)
        rating_obj = item.get("rating") or {}
        score = rating_obj.get("score")
        total_votes = rating_obj.get("total")
        tags = [str(t.get("name") or "") for t in (item.get("tags") or [])[:10] if t.get("name")]
        summary = " ".join(str(item.get("summary") or "").split())[:520]
        parts: list[str] = []
        if score:
            parts.append(f"Bangumi评分：{score}（{total_votes or 0}人评）")
        if tags:
            parts.append("热门标签：" + " / ".join(tags))
        if summary:
            parts.append("官方简介：" + summary)
        if author_name and author_name not in " ".join(parts):
            parts.append(f"查询作者线索：{author_name}")
        snippets.append(
            WebSearchSnippet(
                query=f"{kw} Bangumi官方档案",
                dimension="Bangumi 官方档案与标签（国内直连）",
                title=f"[Bangumi] {display}",
                url=f"https://bgm.tv/subject/{sid}",
                snippet=" ｜ ".join(parts),
            )
        )
    return snippets


class BaseSearchBackend(ABC):
    @abstractmethod
    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        """执行单条检索并返回摘要列表。"""

    def search_many(
        self,
        specs: list[SearchQuerySpec],
        max_results_per_query: int = 6,
        max_workers: int = 2,
        total_timeout: float = 22.0,
    ) -> list[WebSearchSnippet]:
        """并发执行多维检索并按 URL 去重，带硬性总耗时上限防止个别超时线程拖死整轮检索。"""
        if not specs:
            return []
        all_snippets: list[WebSearchSnippet] = []
        seen_urls: set[str] = set()

        pool = ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(specs))))
        try:
            futures = {
                pool.submit(self.search_one, spec, max_results_per_query): spec for spec in specs
            }
            deadline = time.monotonic() + max(3.0, total_timeout)
            pending = set(futures.keys())
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning(
                        "搜索批次达到总耗时上限 %.1fs，提前收敛已回收结果（跳过未完成 %d 条）",
                        total_timeout,
                        len(pending),
                    )
                    break
                done, pending = wait(pending, timeout=min(remaining, 1.5), return_when=FIRST_COMPLETED)
                for fut in done:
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
        finally:
            # wait=False 确保超时线程绝不会阻塞主流程返回！
            pool.shutdown(wait=False, cancel_futures=True)

        return all_snippets


class DDGSSearchBackend(BaseSearchBackend):
    """基于 ddgs v9 的免费零 API Key 搜索后端：内置海外连通性快速熔断，避免国内无代理环境下死等超时。"""

    def __init__(self, per_query_timeout: int = 6, max_consecutive_failures: int = 3) -> None:
        self.per_query_timeout = per_query_timeout
        self.max_consecutive_failures = max_consecutive_failures
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._circuit_open = False
        self.last_overseas_blocked = False

    def reset_circuit(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._circuit_open = False
            self.last_overseas_blocked = False

    def search_many(
        self,
        specs: list[SearchQuerySpec],
        max_results_per_query: int = 6,
        max_workers: int = 2,
        total_timeout: float = 20.0,
    ) -> list[WebSearchSnippet]:
        self.reset_circuit()
        if not probe_overseas_search_reachable():
            with self._lock:
                self._circuit_open = True
                self.last_overseas_blocked = True
            logger.warning("当前无代理直连无法访问海外免费搜索引擎，已快速熔断跳过 DDGS 防止卡死。")
            return []
        return super().search_many(
            specs,
            max_results_per_query=max_results_per_query,
            max_workers=max_workers,
            total_timeout=total_timeout,
        )

    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        with self._lock:
            if self._circuit_open:
                return []

        from ddgs import DDGS

        raw_rows: list[dict[str, str]] = []
        # ddgs v9 中 bing 已 disabled、无 baidu 引擎；单次 backend="auto" 避免 4 倍冗余阻塞
        try:
            batch = DDGS(timeout=self.per_query_timeout).text(
                spec.query,
                backend="auto",
                max_results=max_results,
            )
            if batch:
                raw_rows.extend(batch)
                with self._lock:
                    self._consecutive_failures = 0
            else:
                with self._lock:
                    self._consecutive_failures += 1
                    if self._consecutive_failures >= self.max_consecutive_failures:
                        self._circuit_open = True
                        self.last_overseas_blocked = True
        except Exception as exc:
            logger.debug("DDGS 查询异常 (%s): %s", spec.query, exc)
            with self._lock:
                self._consecutive_failures += 1
                if self._consecutive_failures >= self.max_consecutive_failures:
                    self._circuit_open = True
                    self.last_overseas_blocked = True
            return []

        snippets: list[WebSearchSnippet] = []
        seen_hrefs: set[str] = set()
        for row in raw_rows:
            title = str(row.get("title") or "").strip()
            url = str(row.get("href") or row.get("url") or "").strip()
            body = str(row.get("body") or row.get("snippet") or "").strip()
            if not (title or body):
                continue
            if is_low_value_pirate_or_broken_url(url, title):
                continue
            if url in seen_hrefs:
                continue
            seen_hrefs.add(url)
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
            timeout=httpx.Timeout(12.0, connect=4.0),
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
    """可选博查（Bocha）中文搜索 API 后端，国内直连无需代理且对贴吧/知乎/NGA 召回极佳。"""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
        resp = httpx.post(
            "https://api.bochaai.com/v1/web-search",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"query": spec.query, "count": max_results, "summary": True},
            timeout=httpx.Timeout(12.0, connect=4.0),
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
