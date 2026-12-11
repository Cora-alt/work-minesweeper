"""双轨排雷总编排器：本地黑名单秒判 → 缓存检查 → 轨道一/轨道二执行 → 裁决与防剧透落盘。"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from minesweeper.config import AppSettings, load_settings
from minesweeper.engine.judge import RuleJudge
from minesweeper.engine.summarizer import NovelDossierSynthesizer
from minesweeper.llm.client import BaseLLMClient, create_llm_client
from minesweeper.models import (
    MEDIA_TYPE_LABELS,
    AuditReport,
    AuthorReputationSummary,
    WebAuditResult,
    WebEvidenceItem,
)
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

    def rescan_report_with_preset(
        self,
        report_id: int,
        preset_path: Path,
        *,
        preset_label: str = "",
        full_web_rescan: bool = False,
        save_report: bool = True,
        on_status: StatusCallback | None = None,
    ) -> tuple[AuditReport, str, int]:
        """按新规则预设重扫指定历史报告：
        - full_web_rescan=False（默认）：零成本秒级换预设重裁（复用已落盘的轨道一原子事实/账本与轨道二风评证据，0 Token）；
        - full_web_rescan=True：按新预设重新发起轨道二深度联网检索与总评合成（若本地已有轨道一账本亦自动按新预设重裁合并）。
        返回 (new_report, new_markdown, new_report_id)。
        """
        t0 = time.perf_counter()
        loaded = self.repo.get_scan_report_by_id(report_id)
        if loaded is None:
            raise ValueError(f"找不到 ID={report_id} 的历史报告记录。")
        old_rep, _old_md = loaded
        meta = self.repo.get_scan_report_meta(report_id) or {}
        old_sha = str(meta.get("content_sha256") or "") or None

        new_settings = load_settings(rules_path=preset_path)
        new_judge = RuleJudge(new_settings.rules, new_settings.rules_version_hash)
        preset_tag = preset_label.strip() or new_settings.rules.user_profile.name

        # 1. 查找本地是否已有已落盘的轨道一原子事实与跨卷账本
        ledger_bundle = self.repo.load_latest_ledger_for_work(old_rep.work_title, content_sha256=old_sha)
        saved_ledger = ledger_bundle[0] if ledger_bundle else old_rep.character_ledger
        saved_facts = ledger_bundle[1] if ledger_bundle else None
        effective_sha = (ledger_bundle[2] if ledger_bundle and ledger_bundle[2] else old_sha)

        # 2. 轨道二情报：完整重扫时重新联网深搜；否则零成本从旧报告还原 WebEvidenceItem 交新规则引擎重裁
        web_res: WebAuditResult | None = None
        if full_web_rescan:
            if on_status:
                on_status(f"正在按「{preset_tag}」重新发起全网深度风评检索（《{old_rep.work_title}》）...")
            llm = create_llm_client(new_settings) if self._llm is None else self._llm
            t2 = Track2WebAuditor(new_settings, llm)
            web_res = t2.audit_work(
                work_title=old_rep.work_title,
                author_name=old_rep.author_name,
                media_type=old_rep.media_type or "mixed",
                deep_mode=True,
                on_status=on_status,
            )
        else:
            if on_status:
                on_status(f"正在按「{preset_tag}」执行零成本原地重裁（0 Token）...")
            stored_web_hits = [
                h
                for h in [*old_rep.s_hits, *old_rep.a_hits, *old_rep.b_hits]
                if h.source_track == "track2_web"
            ]
            if stored_web_hits or old_rep.track2_executed or old_rep.web_sources:
                rebuilt_findings = [
                    WebEvidenceItem(
                        rule_id=h.rule_id,
                        severity=h.severity,
                        media_scope=h.media_scope or "all",
                        involved_characters=[c.strip() for c in h.female_char.split("、") if c.strip()],
                        spoiler_free_tag=h.spoiler_free_tag,
                        decoded_summary=h.detail_summary,
                        raw_slang_excerpt=h.raw_slang_excerpt,
                        verification_status=h.verification_status,
                        is_recent_reversal="近期口碑反转" in (h.extra_note or ""),
                        source_urls=list(h.source_urls),
                        source_communities=[p.strip() for p in h.chapter_or_ref.split("/") if p.strip()],
                    )
                    for h in stored_web_hits
                ]
                has_author_backstab = any(
                    h.rule_id == "S08_OUT_OF_BAND_BACKSTAB" and h.source_track == "track2_web"
                    for h in old_rep.s_hits
                )
                web_res = WebAuditResult(
                    work_title=old_rep.work_title,
                    author_name=old_rep.author_name,
                    media_type=old_rep.media_type or "mixed",
                    media_type_label=old_rep.media_type_label,
                    raw_snippet_count=max(len(old_rep.web_sources), len(rebuilt_findings)),
                    web_sources=list(old_rep.web_sources),
                    media_matrix=list(old_rep.media_matrix),
                    author_reputation=AuthorReputationSummary(
                        author_name=old_rep.author_name,
                        risk_level="S" if has_author_backstab else "CLEAN",
                        has_out_of_band_backstab=has_author_backstab,
                        spoiler_free_note=old_rep.author_summary_spoiler_free,
                        detailed_evidence=old_rep.author_detailed_evidence,
                        source_urls=list(old_rep.author_source_urls),
                    ),
                    findings=rebuilt_findings,
                )

        # 3. 本地黑名单 / 作者前科库参考
        blacklist_rec = (
            self.repo.lookup_work_blacklist(old_rep.work_title)
            if old_rep.from_local_blacklist
            else None
        )
        author_db_rec = (
            self.repo.lookup_author(old_rep.author_name) if old_rep.author_name else None
        )

        # 4. 使用新预设执行确定性裁决
        mode_note = (
            f"已按「{preset_tag}」重新联网深扫"
            if full_web_rescan
            else f"已按「{preset_tag}」零成本换预设重裁"
        )
        base_scope = old_rep.scanned_scope_note or f"载体：{old_rep.media_type_label}"
        # 去掉旧的换预设尾缀，避免重复叠加
        base_scope = base_scope.split(" ｜ 已按「")[0].strip()
        new_scope = f"{base_scope} ｜ {mode_note}"

        new_report = new_judge.judge(
            work_title=old_rep.work_title,
            author_name=old_rep.author_name,
            media_type=old_rep.media_type or "mixed",
            atomic_facts=saved_facts,
            ledger=saved_ledger,
            watchlist_pairs=old_rep.watchlist_pairs,
            web_result=web_res,
            blacklist_record=blacklist_rec,
            author_db_record=author_db_rec,
            scanned_scope_note=new_scope,
        )

        # 若旧报告曾扫过本地正文但数据库无原子事实断点（极少见旧记录），回填保留其原正文命中
        if saved_facts is None and old_rep.track1_executed:
            old_t1_s = [h for h in old_rep.s_hits if h.source_track == "track1_text"]
            old_t1_a = [h for h in old_rep.a_hits if h.source_track == "track1_text"]
            old_t1_b = [h for h in old_rep.b_hits if h.source_track == "track1_text"]
            new_report.s_hits = new_judge._deduplicate_hits([*old_t1_s, *new_report.s_hits])
            new_report.a_hits = new_judge._deduplicate_hits([*old_t1_a, *new_report.a_hits])
            new_report.b_hits = new_judge._deduplicate_hits([*old_t1_b, *new_report.b_hits])
            new_report.radar_counts = {
                "S": len(new_report.s_hits),
                "A": len(new_report.a_hits),
                "B": len(new_report.b_hits),
            }
            if new_report.s_hits:
                new_report.verdict = "RED"
            elif new_report.a_hits or new_report.watchlist_pairs:
                new_report.verdict = "YELLOW"
            else:
                new_report.verdict = "GREEN"
            from minesweeper.report.visuals import derive_precise_verdict_badge

            new_report.verdict_badge = derive_precise_verdict_badge(new_report)

        new_report.track1_executed = bool(saved_facts is not None or old_rep.track1_executed)
        new_report.track2_executed = bool(full_web_rescan or old_rep.track2_executed)
        new_report.clean_stats = old_rep.clean_stats

        # 5. 完整联网重扫时顺便按新情报刷新总评档案；零成本重裁直接复用原总评档案
        if full_web_rescan and web_res is not None and web_res.raw_snippet_count > 0:
            if on_status:
                on_status("正在按新预设与最新风评重新合成作品介绍与角色档案...")
            try:
                llm_s = create_llm_client(new_settings) if self._llm is None else self._llm
                synthesizer = NovelDossierSynthesizer(new_settings, llm_s)
                new_report.summary_dossier = synthesizer.synthesize(
                    report=new_report,
                    ledger=saved_ledger,
                    ending_excerpt="",
                    is_partial_scan=False,
                    web_result=web_res,
                )
            except Exception:
                new_report.summary_dossier = old_rep.summary_dossier
        else:
            new_report.summary_dossier = old_rep.summary_dossier

        new_report.usage.elapsed_seconds = time.perf_counter() - t0
        new_md = render_markdown_report(new_report)
        new_id = self.repo.save_scan_report(new_report, new_md, effective_sha)
        if save_report:
            save_report_markdown(new_report, new_md, new_settings.reports_dir)
        return new_report, new_md, new_id
