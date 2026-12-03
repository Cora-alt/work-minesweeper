"""Phase 2：贴吧/论坛排雷长帖（TXT / HTML / PDF）一键清洗、黑话解码并批量入库 SQLite。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

from bs4 import BeautifulSoup
from charset_normalizer import from_bytes
from pydantic import BaseModel, Field

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import normalize_name

ImportProgressCallback = Callable[[int, int, str], None]

_TIEBA_AD_PATTERNS = [
    re.compile(r"豆包工作.*?(?:签到领额度|广告)", re.IGNORECASE),
    re.compile(r"^\s*(?:登录后查看全部评论内容|点击展开，查看完整图片|来自Android客户端|来自iPhone客户端|举报|回复|收起回复)\s*$"),
]


class ParsedWorkBlacklistItem(BaseModel):
    canonical_title: str = Field(description="规范化作品名（去掉书名号《》）")
    aliases: list[str] = Field(default_factory=list, description="别名、简称、日文原名或季数名")
    author_name: str = Field(default="", description="作者名（若帖文提及或你高度确凿知晓，否则留空）")
    media_type: Literal["novel", "manga", "anime", "mixed", "unknown"] = "unknown"
    media_scope: Literal[
        "all", "anime", "manga", "web_novel", "light_novel", "sidestory", "out_of_band"
    ] = "all"
    severity: Literal["S", "A", "B"] = "S"
    hit_rule_ids: list[str] = Field(default_factory=list)
    spoiler_free_tags: list[str] = Field(default_factory=list, description="严格防剧透的雷点标签")
    spoiler_free_summary: str = Field(description="严格不剧透具体反转的一句话定论")
    detailed_evidence: str = Field(description="还原黑话后的折叠区具体雷点说明")
    raw_slang_excerpt: str = Field(default="", description="原始社区黑话摘录")
    verification_status: Literal["verified", "needs_review", "unverified_rumor"] = "verified"
    source_ref: str = Field(default="", description="楼层号或定位备注，如 '6楼'")


class ParsedAuthorRecord(BaseModel):
    author_name: str
    risk_level: Literal["S", "A", "B"] = "S"
    has_out_of_band_backstab: bool = False
    platforms: list[str] = Field(default_factory=list)
    incident_summary: str = Field(description="防剧透作者前科摘要")
    detailed_evidence: str = Field(default="")


class ParsedThreadChunkOutput(BaseModel):
    works: list[ParsedWorkBlacklistItem] = Field(default_factory=list)
    authors: list[ParsedAuthorRecord] = Field(default_factory=list)


def extract_raw_thread_text(file_path: Path) -> str:
    """从用户保存的贴吧/论坛 TXT / MD / HTML / PDF 提取干净纯文本。"""
    if not file_path.exists():
        raise FileNotFoundError(f"找不到避雷帖文件: {file_path}")
    suffix = file_path.suffix.lower()

    if suffix in (".txt", ".md"):
        raw = file_path.read_bytes()
        text = ""
        for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            best = from_bytes(raw).best()
            text = str(best) if best else raw.decode("utf-8", errors="replace")
    elif suffix in (".html", ".htm"):
        raw = file_path.read_bytes()
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "iframe"]):
            tag.decompose()
        text = soup.get_text("\n")
    elif suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n\n".join(pages)
    else:
        raise ValueError(f"暂不支持导入格式 {suffix}（支持 .txt / .md / .html / .htm / .pdf）")

    # 清除贴吧平台广告与杂音行
    cleaned_lines: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if not s:
            continue
        if any(pat.search(s) for pat in _TIEBA_AD_PATTERNS):
            continue
        cleaned_lines.append(s)
    return "\n".join(cleaned_lines)


def split_thread_text(text: str, max_chars: int = 12000) -> list[str]:
    """按行切分长帖文本，防止单次 JSON 输出过长被截断。"""
    if len(text) <= max_chars:
        return [text] if text.strip() else []
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for line in text.split("\n"):
        if buf and buf_len + len(line) + 1 > max_chars:
            chunks.append("\n".join(buf))
            buf = [line]
            buf_len = len(line) + 1
        else:
            buf.append(line)
            buf_len += len(line) + 1
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def _build_importer_system_prompt(settings: AppSettings) -> str:
    rules = settings.rules
    return f"""你是一名专门整理中文动漫/轻小说/漫画排雷帖的「结构化黑名单洗数专家」。

【核心任务】
从杂乱的百度贴吧/NGA/知乎排雷帖正文切片中，提取所有明确提到的避雷作品（`works`）与有场外背刺/惯犯前科的作者（`authors`）。

【必须遵守的提取规范】
1. **自动过滤水帖与广告**：忽略无实际作品名的灌水回复、平台广告（如豆包工作广告）、纯表情楼层。
2. **强制解码贴吧防吞黑话与 Emoji**：
{rules.format_slang_glossary_text()}
3. **严格对应 S / A / B 规则编号**：
{rules.format_rules_summary_for_prompt()}
4. **严格区分防剧透摘要 vs 折叠区证据**：
   - `spoiler_free_summary` 与 `spoiler_free_tags` **严禁泄露具体角色名或剧情反转细节**，只说明雷点类型与严重程度；
   - `detailed_evidence` 完整还原贴文描述的雷点事实与章节/集数；
   - `raw_slang_excerpt` 保留帖文里的原始黑话短句便于溯源。
5. **孤证与仅贴图补楼处理**：
   - 若某条仅是评论区毫无根据的“听说好像有雷”，置 `verification_status="unverified_rumor"`、`severity="B"`；
   - 若某楼层仅写了作品名/“补《某作品》（图）”/“吧友提名”而无正文细节，仍要收录该作品，设 `severity="A"`、`verification_status="needs_review"`，`spoiler_free_summary` 写「贴吧排雷帖提名（原帖仅贴图或文本被吞，建议联网复核）」。
6. **严禁遗漏**：请确保本切片中出现的每一部独立作品（带《》或明确作品名）都完整输出，不要因为条目多就省略！
7. 若本切片没有任何有价值的避雷作品，返回 `{{"works": [], "authors": []}}`。
"""


class TiebaThreadImporter:
    """将贴吧/论坛原始避雷帖（TXT / HTML / PDF）一键洗成结构化 JSON 并幂等写入 SQLite。"""

    def __init__(
        self,
        settings: AppSettings,
        llm: BaseLLMClient,
        repo: BlacklistRepository,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.repo = repo

    def import_thread_file(
        self,
        file_path: Path,
        source_name: str | None = None,
        source_url: str = "",
        save_parsed_json: bool = True,
        on_progress: ImportProgressCallback | None = None,
    ) -> dict[str, Any]:
        raw_bytes = file_path.read_bytes()
        raw_hash = hashlib.sha256(raw_bytes).hexdigest()

        # 幂等去重：检查是否已完整导入过同哈希文件
        with self.repo.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, total_imported, status FROM import_batches WHERE raw_file_sha256 = ?",
                (raw_hash,),
            ).fetchone()
            if existing and existing["status"] == "completed":
                return {
                    "skipped": True,
                    "batch_id": int(existing["id"]),
                    "imported_works": int(existing["total_imported"]),
                    "message": "该避雷帖文件已解析导入过，跳过重复入库。",
                }

        cleaned = extract_raw_thread_text(file_path)
        # 每片 ~2,800 字（约 15~25 条作品），确保单次 JSON 输出绝不超 max_tokens 截断
        chunks = split_thread_text(cleaned, max_chars=2800)
        if not chunks:
            return {"skipped": True, "imported_works": 0, "message": "未从文件中提取到有效文本内容。"}

        sys_prompt = _build_importer_system_prompt(self.settings)
        merged_works: dict[str, ParsedWorkBlacklistItem] = {}
        merged_authors: dict[str, ParsedAuthorRecord] = {}
        chunk_outputs: dict[int, ParsedThreadChunkOutput] = {}

        def _parse_chunk(idx: int, text: str) -> tuple[int, ParsedThreadChunkOutput]:
            out = self.llm.complete_json(
                system_prompt=sys_prompt,
                user_prompt=f"来源：{source_name or file_path.stem}\n切片：{idx}/{len(chunks)}\n\n{text}",
                response_model=ParsedThreadChunkOutput,
                model_override=self.settings.model_text,
                temperature=0.1,
                max_tokens=8192,
            )
            return idx, out

        completed_count = 0
        with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
            futures = {
                pool.submit(_parse_chunk, idx, ctext): idx
                for idx, ctext in enumerate(chunks, start=1)
            }
            for fut in as_completed(futures):
                idx, out = fut.result()
                chunk_outputs[idx] = out
                completed_count += 1
                if on_progress:
                    on_progress(
                        completed_count,
                        len(chunks),
                        f"已完成 {completed_count}/{len(chunks)} 段解码（本段提炼 {len(out.works)} 部）",
                    )

        for idx in range(1, len(chunks) + 1):
            out = chunk_outputs[idx]
            for w in out.works:
                key = normalize_name(w.canonical_title)
                if not key:
                    continue
                if key not in merged_works:
                    merged_works[key] = w
                else:
                    old = merged_works[key]
                    rank = {"S": 3, "A": 2, "B": 1}
                    if rank[w.severity] > rank[old.severity]:
                        old.severity = w.severity
                    if old.verification_status != "verified" and w.verification_status == "verified":
                        old.verification_status = "verified"
                    old.aliases = list(dict.fromkeys([*old.aliases, *w.aliases]))
                    old.hit_rule_ids = list(dict.fromkeys([*old.hit_rule_ids, *w.hit_rule_ids]))
                    old.spoiler_free_tags = list(dict.fromkeys([*old.spoiler_free_tags, *w.spoiler_free_tags]))
                    if len(w.detailed_evidence) > len(old.detailed_evidence):
                        old.detailed_evidence = w.detailed_evidence
                        old.spoiler_free_summary = w.spoiler_free_summary
                    if w.author_name and not old.author_name:
                        old.author_name = w.author_name

            for a in out.authors:
                akey = normalize_name(a.author_name)
                if akey and akey not in merged_authors:
                    merged_authors[akey] = a

        # 写入 SQLite import_batches + works + blacklist_entries + author_records
        with self.repo.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO import_batches (source_name, source_url, file_path, raw_file_sha256, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (source_name or file_path.stem, source_url, str(file_path), raw_hash),
            )
            batch_id = int(cur.lastrowid)

        imported_works = 0
        imported_authors = 0
        try:
            for item in merged_works.values():
                wid = self.repo.upsert_work(
                    canonical_title=item.canonical_title,
                    aliases=item.aliases,
                    author_name=item.author_name or None,
                    media_type=item.media_type,
                )
                self.repo.add_blacklist_entry(
                    work_id=wid,
                    severity=item.severity,
                    spoiler_free_summary=item.spoiler_free_summary,
                    hit_rule_ids=item.hit_rule_ids,
                    spoiler_free_tags=item.spoiler_free_tags,
                    media_scope=item.media_scope,
                    detailed_evidence=item.detailed_evidence,
                    raw_slang_excerpt=item.raw_slang_excerpt,
                    verification_status=item.verification_status,
                    source_type="tieba_import",
                    source_ref=f"{source_name or file_path.stem} {item.source_ref}".strip(),
                    import_batch_id=batch_id,
                )
                imported_works += 1

            for auth in merged_authors.values():
                self.repo.upsert_author_record(
                    author_name=auth.author_name,
                    risk_level=auth.risk_level,
                    incident_summary=auth.incident_summary,
                    has_out_of_band_backstab=auth.has_out_of_band_backstab,
                    platforms=auth.platforms,
                    detailed_evidence=auth.detailed_evidence,
                    source_refs=[source_url] if source_url else [],
                )
                imported_authors += 1

            with self.repo.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE import_batches
                    SET total_parsed = ?, total_imported = ?, status = 'completed'
                    WHERE id = ?
                    """,
                    (len(merged_works), imported_works, batch_id),
                )
        except Exception as exc:
            with self.repo.db.connect() as conn:
                conn.execute(
                    "UPDATE import_batches SET status = 'failed', error_message = ? WHERE id = ?",
                    (str(exc), batch_id),
                )
            raise

        saved_json_path: str | None = None
        if save_parsed_json:
            imports_dir = self.settings.project_root / "data" / "imports"
            imports_dir.mkdir(parents=True, exist_ok=True)
            out_json = imports_dir / f"{file_path.stem}_parsed.json"
            payload = {
                "source_name": source_name or file_path.stem,
                "source_url": source_url,
                "entries": [w.model_dump() for w in merged_works.values()],
                "authors": [a.model_dump() for a in merged_authors.values()],
            }
            out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            saved_json_path = str(out_json)

        return {
            "skipped": False,
            "batch_id": batch_id,
            "chunks": len(chunks),
            "imported_works": imported_works,
            "imported_authors": imported_authors,
            "saved_json": saved_json_path,
        }
