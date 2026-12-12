"""漫画 / 动漫 / 轻小说「名称+作者全网风评扫雷」模式单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from minesweeper.config import load_settings
from minesweeper.engine.orchestrator import MinesweeperOrchestrator
from minesweeper.llm.client import BaseLLMClient
from minesweeper.models import (
    AuthorReputationSummary,
    MediaFormatVerdict,
    NovelSummaryDossier,
    ProtagonistDossier,
    WebAuditResult,
    WebEvidenceItem,
    WebSearchSnippet,
)
from minesweeper.track2_web.decoder import community_priority_score, detect_community_name
from minesweeper.track2_web.queries import (
    build_fallback_deep_queries,
    build_web_search_queries,
)
from minesweeper.track2_web.search_backend import BaseSearchBackend
from minesweeper.track2_web.searcher import Track2WebAuditor, _rank_snippets

T = TypeVar("T", bound=BaseModel)


def test_manga_and_anime_query_matrices_include_author_disambiguation() -> None:
    manga_qs = build_web_search_queries(
        work_title="怪怪守护神",
        author_name="滨田义一",
        media_type="manga",
        aliases="つぐもも, 继百",
        focus_hint="后期画师场外",
        deep_mode=True,
    )
    manga_text = [q.query for q in manga_qs]
    assert "怪怪守护神 漫画 避雷" in manga_text
    assert "怪怪守护神 漫画 NTR" in manga_text
    assert "怪怪守护神 滨田义一 漫画" in manga_text
    assert "怪怪守护神 滨田义一 避雷" in manga_text
    assert "滨田义一 推特 Fanbox" in manga_text
    assert "つぐもも 避雷" in manga_text
    assert "怪怪守护神 后期画师场外" in manga_text

    anime_qs = build_web_search_queries(
        work_title="租借女友",
        author_name="宫岛礼吏",
        media_type="anime",
        deep_mode=True,
    )
    anime_text = [q.query for q in anime_qs]
    assert "租借女友 动漫 避雷" in anime_text
    assert "租借女友 动画 原作 区别" in anime_text
    assert "租借女友 宫岛礼吏 动画" in anime_text
    assert "租借女友 Bangumi 雷" in anime_text

    fallback_qs = build_fallback_deep_queries("冷门佳作", author_name="某作者", media_type="manga")
    assert any("漫画 评价" in q.query for q in fallback_qs)
    assert any("冷门佳作 某作者 评价" in q.query for q in fallback_qs)


def test_community_priority_ranking_puts_acgn_forums_first() -> None:
    assert detect_community_name("https://bbs.saraba1st.com/2b/thread-1.html") == "S1论坛"
    assert community_priority_score("https://tieba.baidu.com/p/123") > community_priority_score(
        "https://random-seo-farm.example.com/post"
    )

    snippets = [
        WebSearchSnippet(
            query="q",
            dimension="d",
            title="杂谈聚合",
            url="https://random-seo-farm.example.com/1",
            snippet="随便聊聊",
        ),
        WebSearchSnippet(
            query="q",
            dimension="d",
            title="【排雷】某漫画 某作者 后期 NTR 避雷",
            url="https://tieba.baidu.com/p/999999",
            snippet="实锤后期破防避雷贴吧讨论",
        ),
    ]
    ranked = _rank_snippets(snippets, work_title="某漫画", author_name="某作者")
    assert ranked[0].url == "https://tieba.baidu.com/p/999999"


class _FakeSearchBackend(BaseSearchBackend):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def search_one(self, spec: Any, max_results: int = 6) -> list[WebSearchSnippet]:
        self.calls.append(spec.query)
        # 首轮故意只返回 2 条，验证双轮深搜自动触发二轮补搜
        if "二轮补搜" in spec.dimension:
            return [
                WebSearchSnippet(
                    query=spec.query,
                    dimension=spec.dimension,
                    title="Bangumi 评价：后期漫画炎上",
                    url="https://bgm.tv/subject/12345",
                    snippet="动画前期挺甜但漫画后期被喷烂尾",
                )
            ]
        return [
            WebSearchSnippet(
                query=spec.query,
                dimension=spec.dimension,
                title="贴吧排雷帖",
                url="https://tieba.baidu.com/p/88888",
                snippet="测试漫画 贴吧实锤避雷",
            )
        ]


class _FakeLLMClient(BaseLLMClient):
    def __init__(self, settings: Any) -> None:
        super().__init__(settings)
        self.calls = 0

    def test_connection(self) -> str:
        return "OK"

    def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
    ) -> str:
        return "OK"

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model_override: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ) -> T:
        self.calls += 1
        if response_model is WebAuditResult:
            return WebAuditResult(
                work_title="测试漫画作品",
                author_name="测试漫画家",
                media_matrix=[
                    MediaFormatVerdict(
                        media_format="动画版",
                        status="SAFE",
                        spoiler_free_note="动画仅做到前期，暂未涉及后期雷区。",
                    ),
                    MediaFormatVerdict(
                        media_format="漫画版",
                        status="KILL",
                        spoiler_free_note="漫画后期触发核心避雷红线。",
                    ),
                ],
                author_reputation=AuthorReputationSummary(
                    author_name="测试漫画家",
                    risk_level="CLEAN",
                    spoiler_free_note="暂未发现场外背刺。",
                ),
                findings=[
                    WebEvidenceItem(
                        rule_id="S01_NTR_CHEATING",
                        severity="S",
                        media_scope="manga",
                        spoiler_free_tag="NTR / 出轨 / 夫前目犯",
                        decoded_summary="漫画后期爆发核心女主出轨越界剧情。",
                        verification_status="verified",
                        source_urls=["https://tieba.baidu.com/p/88888", "https://fake-hallucinated.example/404"],
                    )
                ],
            )  # type: ignore[return-value]
        return NovelSummaryDossier(
            is_partial_scan=False,
            ending_type="BE/分手/烂尾",
            final_partner_summary="漫画后期感情线崩坏。",
            overall_romance_verdict="贴吧与 Bangumi 均反馈后期踩雷。",
            protagonist=ProtagonistDossier(name="男主测试"),
            heroines=[],
        )  # type: ignore[return-value]


def test_track2_deep_second_pass_and_source_filtering() -> None:
    settings = load_settings()
    backend = _FakeSearchBackend()
    llm = _FakeLLMClient(settings)
    auditor = Track2WebAuditor(settings, llm, search_backend=backend)

    res = auditor.audit_work(
        work_title="测试漫画作品",
        author_name="测试漫画家",
        media_type="manga",
        deep_mode=True,
    )
    # 确认触发了第二轮宽口径补搜
    assert any("评价" in q for q in backend.calls)
    # 确认幻觉 URL 被过滤，仅保留真实检索到的 URL
    assert res.findings[0].source_urls == ["https://tieba.baidu.com/p/88888"]
    # 确认保留了参考来源列表
    urls = {s["url"] for s in res.web_sources}
    assert "https://tieba.baidu.com/p/88888" in urls
    assert "https://bgm.tv/subject/12345" in urls


def test_orchestrator_pure_web_mode_cache_isolation_by_media_and_author(tmp_path: Path) -> None:
    base = load_settings()
    settings = base.model_copy(
        update={
            "db_path": tmp_path / "test_web.db",
            "reports_dir": tmp_path / "reports",
        }
    )
    llm = _FakeLLMClient(settings)
    orch = MinesweeperOrchestrator(settings, llm=llm)

    # 替换 Track2 默认搜索后端避免测试依赖公网
    import minesweeper.engine.orchestrator as orch_mod

    orig_cls = orch_mod.Track2WebAuditor

    class _PatchedAuditor(orig_cls):  # type: ignore[valid-type, misc]
        def __init__(self, s: Any, c: Any) -> None:
            super().__init__(s, c, search_backend=_FakeSearchBackend())

    orch_mod.Track2WebAuditor = _PatchedAuditor  # type: ignore[misc]
    try:
        r1, md1, _ = orch.scan(
            work_title="测试漫画作品",
            author_name="测试漫画家",
            media_type="manga",
            enable_web=True,
            deep_web=True,
            save_report=False,
        )
        assert r1.verdict == "RED"
        assert r1.media_type == "manga"
        assert "漫画（日漫 / 韩漫 / 国漫）" in md1
        assert "本次全网风评检索参考帖子与原链接" in md1
        assert not r1.from_cache
        calls_after_first = llm.calls

        # 同作品 + 同作者 + 同载体 → 命中缓存，不消耗新 LLM 调用
        r2, _, _ = orch.scan(
            work_title="测试漫画作品",
            author_name="测试漫画家",
            media_type="manga",
            enable_web=True,
            deep_web=True,
            save_report=False,
        )
        assert r2.from_cache is True
        assert llm.calls == calls_after_first

        # 切换载体 manga -> anime → 缓存隔离，重新联网审计！
        r3, _, _ = orch.scan(
            work_title="测试漫画作品",
            author_name="测试漫画家",
            media_type="anime",
            enable_web=True,
            deep_web=True,
            save_report=False,
        )
        assert r3.from_cache is False
        assert r3.media_type == "anime"
        assert llm.calls > calls_after_first
    finally:
        orch_mod.Track2WebAuditor = orig_cls  # type: ignore[misc]


def test_trad_simp_expansion_pirate_filter_and_takeover_s07_tagging() -> None:
    """验证繁简双写自动补全、盗版/失效跳转过滤、以及女主前期非男主性史自动归入 S07 并标明「接盘」。"""
    from minesweeper.engine.judge import RuleJudge
    from minesweeper.track2_web.decoder import is_low_value_pirate_or_broken_url
    from minesweeper.track2_web.queries import to_simplified_title, to_traditional_title

    # 1. 繁简自动互转与检索矩阵补全
    assert to_simplified_title("社團學姊") == "社团学姐"
    assert to_traditional_title("社团学姐") == "社團學姊"
    qs = build_web_search_queries(work_title="社團學姊", media_type="manga", deep_mode=True)
    q_texts = [q.query for q in qs]
    assert any("社团学姐" in q and "避雷" in q for q in q_texts)
    assert any("社团学姐" in q and "接盘" in q for q in q_texts)
    assert any("社团学姐" in q and "简介" in q for q in q_texts)

    # 2. 失效相对路径与盗版看图站过滤
    assert is_low_value_pirate_or_broken_url("/go/v1/Ab4jF3lo", "社團學姊") is True
    assert is_low_value_pirate_or_broken_url("https://hcomic.postions.app/qrq-1", "社團學姊") is True
    assert is_low_value_pirate_or_broken_url("https://example.com/1", "社團學姊 - 污污漫畫") is True
    assert is_low_value_pirate_or_broken_url("https://www.pttweb.cc/bbs/AC_In/M.123", "Re: 韓漫 社團學姊") is False
    assert detect_community_name("https://www.pttweb.cc/bbs/AC_In/M.123") == "PTT"
    assert detect_community_name("https://game.udn.com/game/story/122089/12345") == "UDN游戏角落"

    # 3. 女主前期为了巩固地位跟男社员做菜（即便后期换编辑转纯爱/开 IF 线但前期未改）→ 强制归入 S07 并标明「接盘」；
    #    同时纯 IF 线无配平在后宫预设下降为 A05！
    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    web_res = WebAuditResult(
        work_title="社團學姊",
        raw_snippet_count=15,
        findings=[
            WebEvidenceItem(
                rule_id="S01_NTR_CHEATING",
                severity="S",
                spoiler_free_tag="多线成人关系，非单一排他",
                decoded_summary="PTT 摘要明确提到社长‘为了巩固自身在社团的地位而跟男社员做菜’（前期设定未改），属于女角与非男主男性的过往性关系背景。",
                raw_slang_excerpt="社长会为了巩固自身在社团的地位而跟男社员做菜",
                media_scope="漫画正篇",
                source_communities=["PTT"],
                involved_characters=["社长"],
                verification_status="verified",
            ),
            WebEvidenceItem(
                rule_id="S09_BAIT_BOYFRIEND_OR_END_PAIRING",
                severity="S",
                spoiler_free_tag="结局非全员后宫，走 IF 线",
                decoded_summary="215 话完结后正篇为教授线，其余女角以 IF 线各自收束，未见把败犬硬塞给路人男配平的实锤。",
                media_scope="漫画结局",
                source_communities=["NGA"],
                verification_status="verified",
            ),
        ],
    )
    rep = judge.judge(work_title="社團學姊", media_type="manga", web_result=web_res)
    assert rep.verdict == "RED"
    assert len(rep.s_hits) == 1
    assert rep.s_hits[0].rule_id == "S07_PROMISCUOUS_PAST_TAKEOVER"
    assert "接盘" in rep.s_hits[0].spoiler_free_tag
    assert len(rep.a_hits) == 1
    assert rep.a_hits[0].rule_id == "A05_LATE_POLARIZATION_RISK"


def test_no_proxy_anti_hang_skip_twitter_circuit_breaker_and_hard_deadline(monkeypatch: Any) -> None:
    """验证无代理防卡死三重保护：
    1) 深抓永远跳过 x.com / twitter.com / fanbox.cc 等社交墙域名，无代理时自动跳过 PTT/维基等海外站、保留国内站；
    2) 海外连通性探测失败时，DDGSSearchBackend 毫秒级熔断不逐条死等；
    3) 个别搜索线程卡死时，search_many 严格按 total_timeout 硬超时收敛绝不拖死主流程。
    """
    import time

    import minesweeper.track2_web.search_backend as sb_mod
    from minesweeper.track2_web.queries import SearchQuerySpec
    from minesweeper.track2_web.search_backend import DDGSSearchBackend
    from minesweeper.track2_web.searcher import _should_skip_deep_fetch_url

    # 1. 推特 / Fanbox / Pixiv 任何情况下都不参与裸 HTTP 正文深抓
    assert _should_skip_deep_fetch_url("https://x.com/some_author/status/123", overseas_reachable=True) is True
    assert _should_skip_deep_fetch_url("https://twitter.com/some_author", overseas_reachable=True) is True
    assert _should_skip_deep_fetch_url("https://author.fanbox.cc/posts/99", overseas_reachable=True) is True
    # 无代理时自动跳过台港/海外站点，但保留国内直连站（Bangumi/贴吧/NGA/萌娘百科）
    assert _should_skip_deep_fetch_url("https://www.ptt.cc/bbs/AC_In/M.123.html", overseas_reachable=False) is True
    assert _should_skip_deep_fetch_url("https://zh.wikipedia.org/wiki/Test", overseas_reachable=False) is True
    assert _should_skip_deep_fetch_url("https://www.pttweb.cc/bbs/AC_In/M.123", overseas_reachable=True) is False
    assert _should_skip_deep_fetch_url("https://bgm.tv/subject/12345", overseas_reachable=False) is False
    assert _should_skip_deep_fetch_url("https://tieba.baidu.com/p/12345", overseas_reachable=False) is False

    # 2. 模拟无代理探测失败：DDGSSearchBackend 立即熔断返回空列表，耗时 < 0.2s
    monkeypatch.setattr(sb_mod, "probe_overseas_search_reachable", lambda timeout_sec=2.2: False)
    ddgs_backend = DDGSSearchBackend()
    specs = [SearchQuerySpec(f"dim{i}", f"作品{i} 避雷") for i in range(12)]
    t0 = time.perf_counter()
    res = ddgs_backend.search_many(specs, max_workers=4, total_timeout=10.0)
    assert res == []
    assert ddgs_backend.last_overseas_blocked is True
    assert (time.perf_counter() - t0) < 0.5

    # 3. 模拟某条搜索线程卡死（睡 15 秒）+ 一条正常返回：硬性 total_timeout=3.0 必须在 ~3.5s 内返回正常结果且不卡死！
    class _HalfHangingBackend(BaseSearchBackend):
        def search_one(self, spec: SearchQuerySpec, max_results: int = 6) -> list[WebSearchSnippet]:
            if "hang" in spec.query:
                time.sleep(5.5)
                return []
            return [
                WebSearchSnippet(
                    query=spec.query,
                    dimension=spec.dimension,
                    title="快速返回帖",
                    url="https://bgm.tv/subject/999",
                    snippet="正常返回不卡死",
                )
            ]

    t1 = time.perf_counter()
    items = _HalfHangingBackend().search_many(
        [SearchQuerySpec("fast", "fast query"), SearchQuerySpec("slow", "hang forever")],
        max_workers=2,
        total_timeout=3.0,
    )
    elapsed = time.perf_counter() - t1
    assert len(items) == 1
    assert items[0].url == "https://bgm.tv/subject/999"
    assert elapsed < 5.0


