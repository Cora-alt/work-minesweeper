"""双轨排雷总编排器：本地黑名单秒判 → 缓存检查 → 轨道一/轨道二执行 → 裁决与防剧透落盘。"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from minesweeper.config import AppSettings
from minesweeper.engine.judge import RuleJudge
from minesweeper.engine.summarizer import NovelDossierSynthesizer
from minesweeper.llm.client import BaseLLMClient, create_llm_client
from minesweeper.models import MEDIA_TYPE_LABELS, AuditReport, WebAuditResult
from minesweeper.report.renderer import render_markdown_report, save_report_markdown
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager, normalize_name
from minesweeper.track1_text.extractor import Track1Auditor, Track1Result
from minesweeper.track1_text.loader import compute_file_sha256, infer_title_and_author
from minesweeper.track2_web.searcher import Track2WebAuditor

StatusCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, str], None]


class MinesweeperOrchestrator:
    def __init__(
        self,
        settings: AppSettings,
        llm: BaseLLMClient | None = None,
    ) -> None:
        self.settings = settings
        self.db = DatabaseManager(settings.db_path, settings.schema_path)
        self.repo = BlacklistRepository(self.db)
        self._llm = llm
        self.judge = RuleJudge(settings.rules, settings.rules_version_hash)

    def _get_llm(self) -> BaseLLMClient:
        if self._llm is None:
            self._llm = create_llm_client(self.settings)
        return self._llm

    def scan(
        self,
        file_path: Path | None = None,
        work_title: str | None = None,
        author_name: str | None = None,
        media_type: str = "mixed",
        aliases: str = "",
        focus_hint: str = "",
        enable_web: bool = True,
        deep_web: bool = True,
        start_chapter: int = 1,
        max_chapters: int | None = None,
        concurrency: int | None = None,
        force: bool = False,
        enable_summary: bool = True,
        save_report: bool = True,
        on_status: StatusCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[AuditReport, str, Path | None]:
        """执行双轨扫描，返回 (AuditReport, markdown_text, saved_md_path)。"""
        t0 = time.perf_counter()

        inferred_title = ""
        inferred_author = ""
        mt = (media_type or ("novel" if file_path is not None else "mixed")).strip().lower()
        if mt not in MEDIA_TYPE_LABELS:
            mt = "mixed"
        scoped_sha: str | None = None
        if file_path is not None:
            inferred_title, inferred_author = infer_title_and_author(file_path)
            base_sha = compute_file_sha256(file_path)
            scoped_sha = f"{base_sha}:{start_chapter}:{max_chapters or 'all'}"

        title = (work_title or inferred_title).strip()
        author = (author_name or inferred_author).strip()
        if not title and file_path is None:
            raise ValueError("必须提供 --file 本地小说文件或 --title 作品名之一。")

        if file_path is None:
            # 纯风评模式缓存键纳入载体、作者与检索参数，避免改载体/补作者后误命中旧缓存
            scoped_sha = (
                f"web:{mt}:{normalize_name(author)}:{normalize_name(aliases)}:"
                f"{normalize_name(focus_hint)}:{'deep' if deep_web else 'std'}"
            )

        # Step 0A: 纯查书/风评模式（无本地文件）优先查本地 SQLite 黑名单秒出（同步兼容别名检索）
        blacklist_rec = self.repo.lookup_work_blacklist(title) if title else None
        if not blacklist_rec and aliases.strip():
            for alias_candidate in aliases.replace("，", ",").replace("/", ",").split(","):
                alias_clean = alias_candidate.strip()
                if len(alias_clean) >= 2:
                    blacklist_rec = self.repo.lookup_work_blacklist(alias_clean)
                    if blacklist_rec:
                        break
        author_db_rec = self.repo.lookup_author(author) if author else None
        if not author_db_rec and blacklist_rec and blacklist_rec["work"].get("author_name"):
            author_db_rec = self.repo.lookup_author(str(blacklist_rec["work"]["author_name"]))

        if file_path is None and blacklist_rec and not force:
            if on_status:
                on_status(f"命中本地 SQLite 黑名单库：《{blacklist_rec['work']['canonical_title']}》，秒出防剧透结果。")
            report = self.judge.judge(
                work_title=str(blacklist_rec["work"]["canonical_title"]),
                author_name=author or str(blacklist_rec["work"].get("author_name") or ""),
                media_type=mt,
                blacklist_record=blacklist_rec,
                author_db_record=author_db_rec,
                scanned_scope_note=f"本地 SQLite 黑名单秒命中（{MEDIA_TYPE_LABELS[mt]} · 未消耗 API Token；如需联网复核请勾选强制深扫）",
            )
            report.usage.elapsed_seconds = time.perf_counter() - t0
            md = render_markdown_report(report)
            if save_report:
                bl_sha = f"blacklist:{mt}:{normalize_name(report.work_title)}"
                self.repo.save_scan_report(report, md, bl_sha)
            saved_path = save_report_markdown(report, md, self.settings.reports_dir) if save_report else None
            return report, md, saved_path

        # Step 0B: 检查同规则版本报告缓存
        if not force and title:
            cached = self.repo.get_cached_report(title, scoped_sha, self.settings.rules_version_hash)
            if cached is not None:
                cached_report, cached_md = cached
                cached_report.from_cache = True
                if on_status:
                    on_status(f"命中本地扫描缓存：《{title}》（规则与检索参数一致）。")
                return cached_report, cached_md, None

        llm = self._get_llm()
        track1_res: Track1Result | None = None
        web_res: WebAuditResult | None = None

        # Step 1: 轨道一（本地正文显微审计）
        if file_path is not None:
            if on_status:
                on_status(f"启动轨道一：本地正文清洗、章节切片与逐块原子取证（{file_path.name}）...")
            t1 = Track1Auditor(self.settings, llm, self.repo)
            track1_res = t1.audit_file(
                file_path=file_path,
                work_title=title,
                author_name=author,
                start_chapter=start_chapter,
                max_chapters=max_chapters,
                concurrency=concurrency,
                resume=not force,
                on_progress=on_progress,
            )

        # Step 2: 轨道二（全网风评检索 & 作者场外核验）
        if enable_web and title:
            if on_status:
                on_status(
                    f"启动轨道二：全网「{MEDIA_TYPE_LABELS[mt]}」风评、跨载体差异与作者场外检索"
                    f"（《{title}》{f' · {author}' if author else ''}）..."
                )
            t2 = Track2WebAuditor(self.settings, llm)
            web_res = t2.audit_work(
                work_title=title,
                author_name=author,
                media_type=mt,
                aliases=aliases,
                focus_hint=focus_hint,
                deep_mode=deep_web,
                on_status=on_status,
            )
            if not author_db_rec and web_res.author_name:
                author_db_rec = self.repo.lookup_author(web_res.author_name)

        # Step 3: 确定性 S/A/B 裁决
        scope_parts: list[str] = [f"载体：{MEDIA_TYPE_LABELS[mt]}"]
        if track1_res:
            scope_parts.append(f"本地文本：{track1_res.scanned_chapters_desc}")
        if web_res:
            scope_parts.append(
                f"全网风评（{'双轮深搜' if deep_web else '标准'}）：执行 {len(web_res.queries_executed)} 组查询，"
                f"汇总去重摘要 {web_res.raw_snippet_count} 条"
            )
        if blacklist_rec:
            scope_parts.append("联动本地黑名单参考")

        report = self.judge.judge(
            work_title=title,
            author_name=author,
            media_type=mt,
            atomic_facts=track1_res.atomic_facts if track1_res else None,
            ledger=track1_res.ledger if track1_res else None,
            watchlist_pairs=track1_res.watchlist_pairs if track1_res else None,
            web_result=web_res,
            blacklist_record=blacklist_rec,
            author_db_record=author_db_rec,
            author_spin_detected=track1_res.author_spin_detected if track1_res else False,
            scanned_scope_note=" ｜ ".join(scope_parts),
        )
        report.track1_executed = track1_res is not None
        report.track2_executed = web_res is not None
        if track1_res:
            report.clean_stats = track1_res.clean_stats

        # Step 3.5: 生成折叠区「结局归宿 & 男女主双侧雷点总结档案」
        if enable_summary and (track1_res is not None or (web_res is not None and web_res.raw_snippet_count > 0)):
            if on_status:
                on_status("正在合成折叠区：全书感情线归宿与男女主双侧雷点档案...")
            try:
                synthesizer = NovelDossierSynthesizer(self.settings, llm)
                report.summary_dossier = synthesizer.synthesize(
                    report=report,
                    ledger=track1_res.ledger if track1_res else None,
                    ending_excerpt=track1_res.ending_excerpt if track1_res else "",
                    is_partial_scan=track1_res.is_partial_scan if track1_res else False,
                    web_result=web_res,
                )
            except Exception as exc:
                if on_status:
                    on_status(f"感情线总评合成跳过（不影响主排雷结果）：{exc}")

        report.usage = llm.usage.model_copy()
        report.usage.elapsed_seconds = time.perf_counter() - t0

        # Step 4: 渲染防剧透报告并写入缓存与本地文件
        md = render_markdown_report(report)
        self.repo.save_scan_report(report, md, scoped_sha)
        saved_path = save_report_markdown(report, md, self.settings.reports_dir) if save_report else None
        return report, md, saved_path
