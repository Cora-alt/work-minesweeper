"""轨道一总控：正文清洗切片 → 并发波次原子取证 → 跨卷账本合并与 SQLite 断点续传。"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient
from minesweeper.models import (
    AtomicFact,
    CharacterLedger,
    ChunkExtractionOutput,
    CleanStats,
    TextChunk,
)
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.track1_text.chunker import build_chunks, split_into_chapters
from minesweeper.track1_text.cleaner import clean_novel_text
from minesweeper.track1_text.ledger import LedgerManager
from minesweeper.track1_text.loader import compute_file_sha256, load_book_text
from minesweeper.track1_text.prompts import (
    build_atomic_extraction_system_prompt,
    build_chunk_user_prompt,
)

ProgressCallback = Callable[[int, int, str], None]


class Track1Result:
    def __init__(
        self,
        work_title: str,
        author_name: str,
        content_sha256: str,
        clean_stats: CleanStats,
        total_chapters: int,
        scanned_chapters_desc: str,
        chunks: list[TextChunk],
        atomic_facts: list[AtomicFact],
        ledger: CharacterLedger,
        watchlist_pairs: list[dict[str, str]],
        author_spin_detected: bool,
        ending_excerpt: str = "",
        is_partial_scan: bool = False,
    ) -> None:
        self.work_title = work_title
        self.author_name = author_name
        self.content_sha256 = content_sha256
        self.clean_stats = clean_stats
        self.total_chapters = total_chapters
        self.scanned_chapters_desc = scanned_chapters_desc
        self.chunks = chunks
        self.atomic_facts = atomic_facts
        self.ledger = ledger
        self.watchlist_pairs = watchlist_pairs
        self.author_spin_detected = author_spin_detected
        self.ending_excerpt = ending_excerpt
        self.is_partial_scan = is_partial_scan


class Track1Auditor:
    """波次并发 + 跨卷账本接力 + SQLite 断点续传的本地正文显微审计器。"""

    def __init__(
        self,
        settings: AppSettings,
        llm: BaseLLMClient,
        repo: BlacklistRepository,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.repo = repo

    def audit_file(
        self,
        file_path: Path,
        work_title: str | None = None,
        author_name: str | None = None,
        start_chapter: int = 1,
        max_chapters: int | None = None,
        concurrency: int | None = None,
        resume: bool = True,
        on_progress: ProgressCallback | None = None,
    ) -> Track1Result:
        raw_text, encoding, inferred_title, inferred_author = load_book_text(file_path)
        title = (work_title or inferred_title).strip()
        author = (author_name or inferred_author).strip()
        base_sha = compute_file_sha256(file_path)
        # 区间试扫与全本扫描使用不同的断点 key，避免互相覆盖
        scope_tag = f"{start_chapter}:{max_chapters or 'all'}"
        scoped_sha = f"{base_sha}:{scope_tag}"

        cleaned_text, clean_stats = clean_novel_text(raw_text, detected_encoding=encoding)
        chapters = split_into_chapters(cleaned_text)
        # 检测疑似爬虫漏抓的空章/极短残缺章（正文含标题 < 80 字，排除纯“第X卷”分卷分隔页）
        short_chaps = [
            c.title
            for c in chapters
            if c.char_count < 80 and not any(c.title.strip().endswith(s) for s in ("卷", "部", "篇"))
        ]
        clean_stats.empty_or_short_chapters = len(short_chaps)
        clean_stats.empty_chapter_samples = short_chaps[:8]
        defaults = self.settings.rules.pipeline_defaults
        chunks = build_chunks(
            chapters=chapters,
            min_chars=defaults.chunk_min_chars,
            max_chars=defaults.chunk_max_chars,
            overlap_chars=defaults.chunk_overlap_chars,
            start_chapter=start_chapter,
            max_chapters=max_chapters,
        )

        end_ch_num = (
            min(len(chapters), start_chapter + max_chapters - 1)
            if max_chapters is not None
            else len(chapters)
        )
        scanned_desc = (
            f"第 {start_chapter}~{end_ch_num} 章（共 {len(chapters)} 章，切分 {len(chunks)} 块）"
            if max_chapters is not None and end_ch_num < len(chapters)
            else f"全本共 {len(chapters)} 章（切分 {len(chunks)} 块）"
        )

        # 断点恢复
        ledger_mgr = LedgerManager(work_title=title)
        all_facts: list[AtomicFact] = []
        last_done_index = -1
        if resume:
            ckpt = self.repo.load_ledger_checkpoint(scoped_sha)
            if ckpt is not None:
                last_done_index, saved_ledger, saved_facts = ckpt
                ledger_mgr = LedgerManager(work_title=title, ledger=saved_ledger)
                all_facts = list(saved_facts)

        system_prompt = build_atomic_extraction_system_prompt(self.settings.rules)
        workers = max(1, concurrency or defaults.max_concurrency)
        total_chunks = len(chunks)
        author_spin_detected = False

        remaining = [c for c in chunks if c.chunk_index > last_done_index]
        if on_progress and last_done_index >= 0:
            on_progress(last_done_index + 1, total_chunks, "已从 SQLite 断点恢复")

        # 按波次并发：每波共享上一波更新后的跨卷账本摘要，波内并发提速，波末落盘断点
        for wave_start in range(0, len(remaining), workers):
            wave = remaining[wave_start : wave_start + workers]
            ledger_snapshot = ledger_mgr.render_prompt_summary()
            wave_outputs: dict[int, ChunkExtractionOutput] = {}

            def _extract_one(
                chunk: TextChunk,
                snapshot: str = ledger_snapshot,
            ) -> tuple[int, ChunkExtractionOutput]:
                user_prompt = build_chunk_user_prompt(
                    work_title=title,
                    chunk=chunk,
                    total_chunks=total_chunks,
                    ledger_summary=snapshot,
                )
                out = self.llm.complete_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=ChunkExtractionOutput,
                    model_override=self.settings.model_text,
                    temperature=0.05,
                    max_tokens=4096,
                )
                return chunk.chunk_index, out

            if len(wave) == 1:
                idx, out = _extract_one(wave[0])
                wave_outputs[idx] = out
            else:
                with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                    futures = {pool.submit(_extract_one, c): c for c in wave}
                    for fut in as_completed(futures):
                        idx, out = fut.result()
                        wave_outputs[idx] = out

            # 按章节严格顺序合并账本，确保跨卷身份演变时间线准确
            for chunk in wave:
                out = wave_outputs[chunk.chunk_index]
                if out.detected_author_spin:
                    author_spin_detected = True
                chapter_label = (
                    chunk.chapter_start
                    if chunk.chapter_start == chunk.chapter_end
                    else f"{chunk.chapter_start} ~ {chunk.chapter_end}"
                )
                new_facts = ledger_mgr.apply_chunk_output(
                    chunk_index=chunk.chunk_index,
                    chapter_label=chapter_label,
                    output=out,
                    existing_fact_count=len(all_facts),
                )
                all_facts.extend(new_facts)
                last_done_index = chunk.chunk_index
                if on_progress:
                    on_progress(chunk.chunk_index + 1, total_chunks, chapter_label)

            # 波次结束后保存 SQLite 断点
            self.repo.save_ledger_checkpoint(
                work_title=title,
                content_sha256=scoped_sha,
                last_chunk_index=last_done_index,
                total_chunks=total_chunks,
                ledger=ledger_mgr.ledger,
                atomic_facts=all_facts,
            )

        # 提取末尾正文片段（用于总结“男主最后和谁在一起了”：避开纯特典/后记，优先取正文终章 + 尾声）
        is_partial_scan = max_chapters is not None and end_ch_num < len(chapters)
        scanned_slice = chapters[max(0, start_chapter - 1) : end_ch_num]
        story_chaps = [
            c
            for c in scanned_slice
            if not any(k in c.title for k in ("后记", "特典", "番外", "短篇"))
        ] or scanned_slice
        tail_parts: list[str] = []
        budget = 6500
        for ch in reversed(story_chaps[-3:]):
            piece = ch.text[-budget:] if len(ch.text) > budget else ch.text
            tail_parts.append(f"【{ch.title}】\n{piece}")
            budget -= len(piece)
            if budget <= 0:
                break
        ending_excerpt = "\n\n---\n\n".join(reversed(tail_parts))

        return Track1Result(
            work_title=title,
            author_name=author,
            content_sha256=scoped_sha,
            clean_stats=clean_stats,
            total_chapters=len(chapters),
            scanned_chapters_desc=scanned_desc,
            chunks=chunks,
            atomic_facts=all_facts,
            ledger=ledger_mgr.ledger,
            watchlist_pairs=ledger_mgr.get_watchlist_pairs(),
            author_spin_detected=author_spin_detected,
            ending_excerpt=ending_excerpt,
            is_partial_scan=is_partial_scan,
        )
