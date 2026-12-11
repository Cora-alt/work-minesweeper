"""SQLite 本地黑名单、作者前科、报告缓存与跨卷账本断点仓库。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from minesweeper.models import AtomicFact, AuditReport, CharacterLedger
from minesweeper.storage.database import DatabaseManager, normalize_name


class BlacklistRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Works & Blacklist Entries
    # ------------------------------------------------------------------

    def upsert_work(
        self,
        canonical_title: str,
        aliases: list[str] | None = None,
        author_name: str | None = None,
        media_type: str = "unknown",
        notes: str | None = None,
    ) -> int:
        norm = normalize_name(canonical_title)
        aliases_list = list(dict.fromkeys(a.strip() for a in (aliases or []) if a.strip()))
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, aliases_json, author_name FROM works WHERE normalized_title = ?",
                (norm,),
            ).fetchone()
            if row:
                existing_aliases = json.loads(row["aliases_json"] or "[]")
                merged_aliases = list(dict.fromkeys([*existing_aliases, *aliases_list]))
                final_author = author_name or row["author_name"]
                conn.execute(
                    """
                    UPDATE works
                    SET aliases_json = ?, author_name = ?, updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (json.dumps(merged_aliases, ensure_ascii=False), final_author, row["id"]),
                )
                return int(row["id"])

            cur = conn.execute(
                """
                INSERT INTO works (canonical_title, normalized_title, aliases_json, author_name, media_type, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    canonical_title.strip(),
                    norm,
                    json.dumps(aliases_list, ensure_ascii=False),
                    author_name,
                    media_type if media_type in ("novel", "manga", "anime", "mixed", "unknown") else "unknown",
                    notes,
                ),
            )
            return int(cur.lastrowid)

    def add_blacklist_entry(
        self,
        work_id: int,
        severity: str,
        spoiler_free_summary: str,
        hit_rule_ids: list[str] | None = None,
        spoiler_free_tags: list[str] | None = None,
        media_scope: str = "all",
        detailed_evidence: str = "",
        raw_slang_excerpt: str = "",
        verification_status: str = "verified",
        source_type: str = "manual",
        source_ref: str = "",
        import_batch_id: int | None = None,
    ) -> int:
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO blacklist_entries (
                    work_id, severity, media_scope, hit_rule_ids_json,
                    spoiler_free_tags_json, spoiler_free_summary, detailed_evidence,
                    raw_slang_excerpt, verification_status, source_type, source_ref, import_batch_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    severity,
                    media_scope,
                    json.dumps(hit_rule_ids or [], ensure_ascii=False),
                    json.dumps(spoiler_free_tags or [], ensure_ascii=False),
                    spoiler_free_summary,
                    detailed_evidence,
                    raw_slang_excerpt,
                    verification_status,
                    source_type,
                    source_ref,
                    import_batch_id,
                ),
            )
            return int(cur.lastrowid)

    def lookup_work_blacklist(self, query_title: str) -> dict[str, Any] | None:
        """按规范标题或别名查找本地黑名单条目。"""
        norm_query = normalize_name(query_title)
        if not norm_query:
            return None

        with self.db.connect() as conn:
            work_row = conn.execute(
                "SELECT * FROM works WHERE normalized_title = ?",
                (norm_query,),
            ).fetchone()

            if not work_row:
                # 别名与包含匹配回退
                all_works = conn.execute("SELECT * FROM works").fetchall()
                for row in all_works:
                    aliases = json.loads(row["aliases_json"] or "[]")
                    norm_aliases = [normalize_name(a) for a in aliases]
                    if norm_query in norm_aliases:
                        work_row = row
                        break
                    # 较长书名的子串精准命中（至少 3 个有效字符，防短词误匹配）
                    if len(norm_query) >= 3 and (
                        norm_query == row["normalized_title"]
                        or (len(row["normalized_title"]) >= 3 and row["normalized_title"] in norm_query)
                        or any(len(na) >= 3 and na == norm_query for na in norm_aliases)
                    ):
                        work_row = row
                        break

            if not work_row:
                return None

            entries = conn.execute(
                "SELECT * FROM blacklist_entries WHERE work_id = ? ORDER BY id DESC",
                (work_row["id"],),
            ).fetchall()
            if not entries:
                return None

            return {
                "work": dict(work_row),
                "entries": [dict(e) for e in entries],
            }

    # ------------------------------------------------------------------
    # Author Records
    # ------------------------------------------------------------------

    def upsert_author_record(
        self,
        author_name: str,
        risk_level: str,
        incident_summary: str,
        has_out_of_band_backstab: bool = False,
        aliases: list[str] | None = None,
        platforms: list[str] | None = None,
        detailed_evidence: str = "",
        source_refs: list[str] | None = None,
    ) -> int:
        norm = normalize_name(author_name)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM author_records WHERE normalized_name = ?",
                (norm,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE author_records
                    SET risk_level = ?, has_out_of_band_backstab = ?, platforms_json = ?,
                        incident_summary = ?, detailed_evidence = ?, source_refs_json = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        risk_level,
                        1 if has_out_of_band_backstab else 0,
                        json.dumps(platforms or [], ensure_ascii=False),
                        incident_summary,
                        detailed_evidence,
                        json.dumps(source_refs or [], ensure_ascii=False),
                        row["id"],
                    ),
                )
                return int(row["id"])

            cur = conn.execute(
                """
                INSERT INTO author_records (
                    author_name, normalized_name, aliases_json, risk_level,
                    has_out_of_band_backstab, platforms_json, incident_summary,
                    detailed_evidence, source_refs_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    author_name.strip(),
                    norm,
                    json.dumps(aliases or [], ensure_ascii=False),
                    risk_level,
                    1 if has_out_of_band_backstab else 0,
                    json.dumps(platforms or [], ensure_ascii=False),
                    incident_summary,
                    detailed_evidence,
                    json.dumps(source_refs or [], ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def lookup_author(self, author_name: str) -> dict[str, Any] | None:
        norm = normalize_name(author_name)
        if not norm:
            return None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM author_records WHERE normalized_name = ?",
                (norm,),
            ).fetchone()
            return dict(row) if row else None

    # ------------------------------------------------------------------
    # Seed / Tieba JSON Importer
    # ------------------------------------------------------------------

    def import_seed_json(self, json_path: Path) -> dict[str, Any]:
        """导入结构化避雷种子 JSON（如 tieba_p10554325013_seed.json），按文件哈希幂等防重。"""
        raw_bytes = json_path.read_bytes()
        raw_hash = hashlib.sha256(raw_bytes).hexdigest()
        payload = json.loads(raw_bytes.decode("utf-8"))

        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, total_imported, status FROM import_batches WHERE raw_file_sha256 = ?",
                (raw_hash,),
            ).fetchone()
            if existing and existing["status"] == "completed":
                return {
                    "skipped": True,
                    "batch_id": int(existing["id"]),
                    "imported": int(existing["total_imported"]),
                    "message": "该种子文件已导入过，跳过重复入库。",
                }

            cur = conn.execute(
                """
                INSERT INTO import_batches (source_name, source_url, file_path, raw_file_sha256, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (
                    payload.get("source_name", json_path.stem),
                    payload.get("source_url", ""),
                    str(json_path),
                    raw_hash,
                ),
            )
            batch_id = int(cur.lastrowid)

        entries = payload.get("entries", [])
        imported = 0
        try:
            for item in entries:
                work_id = self.upsert_work(
                    canonical_title=item["canonical_title"],
                    aliases=item.get("aliases", []),
                    author_name=item.get("author_name"),
                    media_type=item.get("media_type", "unknown"),
                )
                self.add_blacklist_entry(
                    work_id=work_id,
                    severity=item["severity"],
                    spoiler_free_summary=item["spoiler_free_summary"],
                    hit_rule_ids=item.get("hit_rule_ids", []),
                    spoiler_free_tags=item.get("spoiler_free_tags", []),
                    media_scope=item.get("media_scope", "all"),
                    detailed_evidence=item.get("detailed_evidence", ""),
                    raw_slang_excerpt=item.get("raw_slang_excerpt", ""),
                    verification_status=item.get("verification_status", "verified"),
                    source_type="tieba_import",
                    source_ref=item.get("source_ref", ""),
                    import_batch_id=batch_id,
                )
                imported += 1

            with self.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE import_batches
                    SET total_parsed = ?, total_imported = ?, status = 'completed'
                    WHERE id = ?
                    """,
                    (len(entries), imported, batch_id),
                )
        except Exception as exc:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE import_batches SET status = 'failed', error_message = ? WHERE id = ?",
                    (str(exc), batch_id),
                )
            raise

        return {
            "skipped": False,
            "batch_id": batch_id,
            "parsed": len(entries),
            "imported": imported,
        }

    def list_blacklist_summary(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT w.canonical_title, w.author_name, w.media_type,
                       b.severity, b.media_scope, b.spoiler_free_tags_json,
                       b.spoiler_free_summary, b.source_ref
                FROM blacklist_entries b
                JOIN works w ON w.id = b.work_id
                ORDER BY b.severity ASC, w.canonical_title ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Scan Report Cache
    # ------------------------------------------------------------------

    def get_cached_report(
        self,
        work_title: str,
        content_sha256: str | None,
        rules_version_hash: str,
    ) -> tuple[AuditReport, str] | None:
        norm = normalize_name(work_title)
        with self.db.connect() as conn:
            if content_sha256 is None:
                row = conn.execute(
                    """
                    SELECT report_json, report_markdown FROM scan_reports
                    WHERE work_title = ? AND content_sha256 IS NULL AND rules_version_hash = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (norm, rules_version_hash),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT report_json, report_markdown FROM scan_reports
                    WHERE work_title = ? AND content_sha256 = ? AND rules_version_hash = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (norm, content_sha256, rules_version_hash),
                ).fetchone()
            if not row:
                return None
            return AuditReport.model_validate_json(row["report_json"]), str(row["report_markdown"])

    def save_scan_report(
        self,
        report: AuditReport,
        report_markdown: str,
        content_sha256: str | None,
    ) -> int:
        norm = normalize_name(report.work_title)
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scan_reports (
                    work_title, author_name, content_sha256, rules_version_hash,
                    verdict, hit_s_count, hit_a_count, hit_b_count,
                    track1_executed, track2_executed, report_json, report_markdown
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm,
                    report.author_name,
                    content_sha256,
                    report.rules_version_hash,
                    report.verdict,
                    len(report.s_hits),
                    len(report.a_hits),
                    len(report.b_hits),
                    1 if report.track1_executed else 0,
                    1 if report.track2_executed else 0,
                    report.model_dump_json(),
                    report_markdown,
                ),
            )
            return int(cur.lastrowid)

    def list_scan_reports(self, limit: int = 50) -> list[dict[str, Any]]:
        """列出 SQLite 中保存的结构化历史体检报告摘要（用于可视化复看）。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, work_title, author_name, verdict,
                       hit_s_count, hit_a_count, hit_b_count,
                       track1_executed, track2_executed, created_at
                FROM scan_reports
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_scan_report_by_id(self, report_id: int) -> tuple[AuditReport, str] | None:
        """按 ID 读取完整结构化 AuditReport 与对应 Markdown 文本。"""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT report_json, report_markdown FROM scan_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
            if not row:
                return None
            return AuditReport.model_validate_json(row["report_json"]), str(row["report_markdown"])

    def get_scan_report_meta(self, report_id: int) -> dict[str, Any] | None:
        """按 ID 读取扫描记录的元数据（含 content_sha256 与 rules_version_hash，供换预设重裁复用）。"""
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT id, work_title, author_name, content_sha256, rules_version_hash,
                       track1_executed, track2_executed, created_at
                FROM scan_reports
                WHERE id = ?
                """,
                (report_id,),
            ).fetchone()
            return dict(row) if row else None

    def delete_scan_report(self, report_id: int) -> bool:
        """按 ID 删除指定历史扫描记录。"""
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM scan_reports WHERE id = ?", (report_id,))
            return cur.rowcount > 0

    def list_scan_reports_full(self, limit: int = 200) -> list[tuple[int, str, AuditReport, str]]:
        """批量加载历史结构化报告（按最新优先），供纯爱度排行榜即时计算与去重。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, report_json, report_markdown
                FROM scan_reports
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out: list[tuple[int, str, AuditReport, str]] = []
        for r in rows:
            try:
                rep = AuditReport.model_validate_json(r["report_json"])
            except Exception:
                continue
            out.append((int(r["id"]), str(r["created_at"] or rep.generated_at), rep, str(r["report_markdown"] or "")))
        return out

    # ------------------------------------------------------------------
    # Cross-Volume Ledger Checkpoint (长篇断点续扫)
    # ------------------------------------------------------------------

    def load_ledger_checkpoint(
        self, content_sha256: str
    ) -> tuple[int, CharacterLedger, list[AtomicFact]] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT last_chunk_index, ledger_json, atomic_facts_json FROM character_ledgers WHERE content_sha256 = ?",
                (content_sha256,),
            ).fetchone()
            if not row:
                return None
            ledger = CharacterLedger.model_validate_json(row["ledger_json"])
            raw_facts = json.loads(row["atomic_facts_json"] or "[]")
            facts = [AtomicFact.model_validate(f) for f in raw_facts]
            return int(row["last_chunk_index"]), ledger, facts

    def load_latest_ledger_for_work(
        self,
        work_title: str,
        content_sha256: str | None = None,
    ) -> tuple[CharacterLedger, list[AtomicFact], str] | None:
        """按 content_sha256 或标准化书名查找最近一次已落盘的跨卷账本与原始原子事实，供换预设零成本重裁。"""
        with self.db.connect() as conn:
            row = None
            if content_sha256:
                row = conn.execute(
                    "SELECT content_sha256, ledger_json, atomic_facts_json FROM character_ledgers WHERE content_sha256 = ?",
                    (content_sha256,),
                ).fetchone()
            if row is None and work_title.strip():
                norm_target = normalize_name(work_title)
                candidates = conn.execute(
                    """
                    SELECT work_title, content_sha256, ledger_json, atomic_facts_json
                    FROM character_ledgers
                    ORDER BY updated_at DESC
                    LIMIT 80
                    """
                ).fetchall()
                for cand in candidates:
                    if normalize_name(str(cand["work_title"] or "")) == norm_target:
                        row = cand
                        break
            if row is None:
                return None
            ledger = CharacterLedger.model_validate_json(row["ledger_json"])
            raw_facts = json.loads(row["atomic_facts_json"] or "[]")
            facts = [AtomicFact.model_validate(f) for f in raw_facts]
            return ledger, facts, str(row["content_sha256"] or "")

    def save_ledger_checkpoint(
        self,
        work_title: str,
        content_sha256: str,
        last_chunk_index: int,
        total_chunks: int,
        ledger: CharacterLedger,
        atomic_facts: list[AtomicFact],
    ) -> None:
        facts_json = json.dumps(
            [f.model_dump() for f in atomic_facts],
            ensure_ascii=False,
        )
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO character_ledgers (
                    work_title, content_sha256, last_chunk_index, total_chunks,
                    ledger_json, atomic_facts_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(content_sha256) DO UPDATE SET
                    last_chunk_index = excluded.last_chunk_index,
                    total_chunks = excluded.total_chunks,
                    ledger_json = excluded.ledger_json,
                    atomic_facts_json = excluded.atomic_facts_json,
                    updated_at = datetime('now')
                """,
                (
                    work_title,
                    content_sha256,
                    last_chunk_index,
                    total_chunks,
                    ledger.model_dump_json(),
                    facts_json,
                ),
            )
