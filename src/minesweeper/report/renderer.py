"""防剧透体检报告渲染器（Markdown 折叠卡片 + 终端零剧透摘要）。"""

from __future__ import annotations

import re
from pathlib import Path

from minesweeper.models import AuditReport, RuleHit
from minesweeper.report.visuals import (
    derive_precise_verdict_badge,
    is_pure_taste_polarization_a05,
    split_b_highlights_and_observed,
)

_MEDIA_STATUS_ICON = {
    "SAFE": "✅ 安全",
    "WARN": "⚠️ 存在预警/差异",
    "KILL": "❌ 实锤爆雷",
    "UNKNOWN": "❓ 未检出/无该载体",
}

_SOURCE_TRACK_LABEL = {
    "blacklist": "本地黑名单库",
    "track1_text": "轨道一·正文显微审计",
    "track2_web": "轨道二·全网风评核验",
    "author_db": "作者前科库",
}


def _render_hits_block(hits: list[RuleHit]) -> str:
    if not hits:
        return "_无命中条目。_\n"
    lines: list[str] = []
    for i, h in enumerate(hits, start=1):
        track_label = _SOURCE_TRACK_LABEL.get(h.source_track, h.source_track)
        header = f"#### {i}. `{h.rule_id}` · {h.spoiler_free_tag}（{track_label}）"
        lines.append(header)
        meta_parts: list[str] = []
        if h.chapter_or_ref:
            meta_parts.append(f"**位置/来源**：{h.chapter_or_ref}")
        if h.media_scope and h.media_scope != "all":
            meta_parts.append(f"**载体**：{h.media_scope}")
        if h.female_char and h.female_char not in ("无", "未知"):
            meta_parts.append(f"**涉及女性角色**：{h.female_char}")
        if h.non_mc_entity and h.non_mc_entity not in ("无", "未知"):
            meta_parts.append(f"**非男主对象**：{h.non_mc_entity}")
        if meta_parts:
            lines.append("- " + " ｜ ".join(meta_parts))
        if h.detail_summary:
            lines.append(f"- **客观取证摘要**：{h.detail_summary}")
        if h.evidence_quote:
            lines.append(f"> 原文摘录：{h.evidence_quote}")
        if h.raw_slang_excerpt:
            lines.append(f"- **社区黑话原词**：`{h.raw_slang_excerpt}`")
        if h.extra_note:
            lines.append(f"- **判定补充**：{h.extra_note}")
        if h.source_urls:
            urls_md = " ".join(f"[来源{idx}]({u})" for idx, u in enumerate(h.source_urls[:4], start=1))
            lines.append(f"- **溯源链接**：{urls_md}")
        lines.append("")
    return "\n".join(lines)


def render_markdown_report(report: AuditReport) -> str:
    """生成严格遵守防剧透设计的 Markdown 体检报告（所有剧情细节藏于 <details> 折叠区）。"""
    tracks: list[str] = []
    if report.from_local_blacklist:
        tracks.append("本地 SQLite 黑名单")
    if report.track1_executed:
        tracks.append("轨道一（本地正文显微审计）")
    if report.track2_executed:
        tracks.append("轨道二（全网最新风评检索）")
    track_str = " + ".join(tracks) or "缓存命中"

    _b_clean_md, b_obs_md = split_b_highlights_and_observed(report.b_hits)
    real_a_md = sum(1 for h in report.a_hits if not is_pure_taste_polarization_a05(h))
    taste_a_md = len(report.a_hits) - real_a_md
    display_badge = derive_precise_verdict_badge(report)
    lines: list[str] = [
        f"# 作品排雷体检报告：《{report.work_title}》",
        "",
        f"## 最终定级：{display_badge}",
        "",
        "| 项目 | 内容 |",
        "| :--- | :--- |",
        f"| **作品名** | 《{report.work_title}》 |",
        f"| **作品载体** | {report.media_type_label or '全载体综合'} |",
        f"| **作者** | {report.author_name or '未知'} |",
        f"| **审计路径** | {track_str} |",
        f"| **扫描范围** | {report.scanned_scope_note or '标准全量'} |",
        f"| **规则版本** | `v{report.rules_version}` (`{report.rules_version_hash}`) |",
        f"| **生成时间** | {report.generated_at} |",
        "",
        "---",
        "",
        "## 一图流雷点雷达（防剧透摘要）",
        "",
        f"> **命中统计**：🔴 S 级死刑 `{report.radar_counts.get('S', 0)}` 项 ｜ "
        f"🟡 A 级微毒预警 `{real_a_md}` 项"
        + (f" ｜ 📝 题材口味提示 `{taste_a_md}` 项" if taste_a_md else "")
        + f" ｜ 🔵 B 级观察参考 `{len(b_obs_md)}` 项",
        "",
    ]

    if report.radar_tags:
        lines.extend([
            "| 等级 | 防剧透雷点标签 | 命中次数 | 检出轨道 |",
            "| :---: | :--- | :---: | :--- |",
        ])
        icon_map = {"S": "🔴 S 级", "A": "🟡 A 级", "B": "🔵 B 级"}
        for item in report.radar_tags:
            sev = str(item["severity"])
            lines.append(
                f"| {icon_map.get(sev, sev)} | {item['tag']} | {item['count']} | "
                f"{_SOURCE_TRACK_LABEL.get(str(item['source']), str(item['source']))} |"
            )
        lines.append("")
    else:
        lines.append("_未命中任何 S / A / B 级雷点标签。_\n")

    if report.positive_signals:
        lines.append("**正面/爽点信号**：" + " ｜ ".join(f"✅ {s}" for s in report.positive_signals))
        lines.append("")

    lines.extend([
        f"**无剧透综合建议**：{report.spoiler_free_advice}",
        "",
    ])

    if report.clean_stats and report.clean_stats.empty_or_short_chapters >= 2:
        cs = report.clean_stats
        sample_str = "、".join(cs.empty_chapter_samples[:5])
        lines.extend([
            f"> ⚠️ **源文件完整度预警**：检测到 **{cs.empty_or_short_chapters}** 个疑似爬虫漏抓的空章/残缺章（< 80 字，例如：{sample_str}），可能遗漏关键雷点，建议更换完整版 TXT 复扫。",
            "",
        ])

    lines.extend([
        "---",
        "",
        "## 跨载体 & 作者前科摘要（防剧透）",
        "",
        f"- **作者前科与场外创作**：{report.author_summary_spoiler_free}",
        "",
    ])

    if report.media_matrix:
        lines.extend([
            "| 载体 / 维度 | 状态 | 无剧透说明 |",
            "| :--- | :--- | :--- |",
        ])
        for m in report.media_matrix:
            icon = _MEDIA_STATUS_ICON.get(m.status, m.status)
            lines.append(f"| {m.media_format} | {icon} | {m.spoiler_free_note or '-'} |")
        lines.append("")

    # 折叠区（所有角色名、结局归宿、原文摘录、剧情反转、社区实锤均强制折叠）
    lines.extend([
        "---",
        "",
        "## 详细取证与感情线总结（剧透警告：默认折叠，按需展开）",
        "",
    ])

    if report.summary_dossier is not None:
        dos = report.summary_dossier
        excl_icon = {
            "纯爱排他": "💎 纯爱排他",
            "微毒需观察": "⚠️ 微毒需观察",
            "踩雷重灾区": "💣 踩雷重灾区",
            "信息不足": "❓ 信息不足",
        }
        lines.extend([
            "<details>",
            "<summary>💍 [点击展开剧透] 全书感情线总结：最终归宿 & 男女主双侧雷点档案</summary>",
            "",
            f"### 1. 感情线结局归宿（{dos.ending_type}）",
            f"- **男主最后和谁在一起了**：{dos.final_partner_summary or '暂未明确'}",
            f"- **全书感情线总评**：{dos.overall_romance_verdict or '-'}",
            "",
            f"### 2. 男主档案：{dos.protagonist.name}",
            f"- **性格与行动力**：{dos.protagonist.personality_and_agency or '-'}",
            *(
                [f"- **男主风评评分**：`{dos.protagonist.reputation_score}/100`"]
                if dos.protagonist.reputation_score is not None
                else []
            ),
            *(
                [f"- **男主风评评价**：{dos.protagonist.reputation_summary}"]
                if dos.protagonist.reputation_summary
                else []
            ),
            *(
                ["- **风评标签**：" + " / ".join(f"`{t}`" for t in dos.protagonist.trait_tags)]
                if dos.protagonist.trait_tags
                else []
            ),
            "- **男主侧雷点**："
            + ("；".join(dos.protagonist.red_flags) if dos.protagonist.red_flags else "未见明显送女/龟男雷点"),
            "- **男主侧爽点/加分项**："
            + ("；".join(dos.protagonist.strengths) if dos.protagonist.strengths else "暂无突出爽点记录"),
            "",
            "### 3. 主要女性角色逐人风评与排雷档案",
            "",
        ])
        if dos.heroines:
            for h in dos.heroines:
                badge = excl_icon.get(h.exclusivity_rating, h.exclusivity_rating)
                score_bit = f" ｜ 风评 `{h.reputation_score}/100`" if h.reputation_score is not None else ""
                lines.append(f"#### {h.name}（{h.role_position}） — {badge}{score_bit}")
                if h.trait_tags:
                    lines.append("- **角色标签**：" + " / ".join(f"`{t}`" for t in h.trait_tags))
                if h.reputation_summary:
                    lines.append(f"- **角色风评评价**：{h.reputation_summary}")
                lines.append(f"- **最终关系归宿**：{h.ending_relationship or '-'}")
                if h.red_flags:
                    lines.append("- **雷点总结**：")
                    for rf in h.red_flags:
                        lines.append(f"  - ⚠️ {rf}")
                else:
                    lines.append("- **雷点总结**：未见明显对非男主越界或背刺雷点。")
                if h.highlights:
                    lines.append("- **亮点/正面表现**：" + "；".join(h.highlights))
                lines.append("")
        else:
            lines.append("_暂未提取到主要女性角色档案。_\n")
        lines.extend(["</details>", ""])

    lines.extend([
        "<details>",
        f"<summary>🔴 [点击展开剧透] S 级一票否决取证明细（共 {len(report.s_hits)} 条）</summary>",
        "",
        _render_hits_block(report.s_hits),
        "</details>",
        "",
        "<details>",
        f"<summary>🟡 [点击展开剧透] A 级微毒 / 时代雷预警明细（共 {len(report.a_hits)} 条）</summary>",
        "",
        _render_hits_block(report.a_hits),
        "</details>",
        "",
        "<details>",
        f"<summary>🔍 [点击展开剧透] 跨卷人物重点监控名单 & 身份演变追踪（共 {len(report.watchlist_pairs)} 组）</summary>",
        "",
    ])

    if report.watchlist_pairs:
        for idx, pair in enumerate(report.watchlist_pairs, start=1):
            lines.append(
                f"{idx}. **{pair['female_char']}**（{pair['role_tier']}） × **{pair['non_mc_partners']}**：{pair['reason']}"
            )
        lines.append("")
    else:
        lines.append("_暂无重点监控人物对。_\n")

    if report.character_ledger and report.character_ledger.retroactive_upgrades:
        lines.append("**跨卷身份升级回溯记录**：")
        for note in report.character_ledger.retroactive_upgrades:
            lines.append(f"- {note}")
        lines.append("")
    if report.character_ledger and report.character_ledger.protagonist_tone_notes:
        lines.append("**男主行动力/观感摘录**：")
        for note in report.character_ledger.protagonist_tone_notes[:8]:
            lines.append(f"- {note}")
        lines.append("")
    lines.extend(["</details>", ""])

    lines.extend([
        "<details>",
        f"<summary>🔵 [点击展开] B 级隔离观察项 & 憋屈/存疑孤证参考（共 {len(b_obs_md)} 条）</summary>",
        "",
        _render_hits_block(b_obs_md),
        "</details>",
        "",
    ])

    if report.author_detailed_evidence:
        lines.extend([
            "<details>",
            "<summary>🌐 [点击展开剧透] 作者前科与场外背刺详细依据</summary>",
            "",
            report.author_detailed_evidence,
            "",
        ])
        if report.author_source_urls:
            lines.append(
                "溯源链接："
                + " ".join(f"[来源{i}]({u})" for i, u in enumerate(report.author_source_urls[:5], start=1))
            )
            lines.append("")
        lines.extend(["</details>", ""])

    if report.web_sources:
        lines.extend([
            "<details>",
            f"<summary>🔗 [点击展开] 本次全网风评检索参考帖子与原链接（共 {len(report.web_sources)} 条）</summary>",
            "",
        ])
        for idx, src in enumerate(report.web_sources, start=1):
            comm = src.get("community", "网页")
            dim = src.get("dimension", "")
            title_s = src.get("title", src.get("url", ""))
            url_s = src.get("url", "")
            dim_part = f" · {dim}" if dim else ""
            lines.append(f"{idx}. `[{comm}{dim_part}]` [{title_s}]({url_s})")
        lines.extend(["", "</details>", ""])

    # 技术与 Token 消耗折叠统计
    lines.extend([
        "<details>",
        "<summary>⚙️ 扫描技术统计（文本清洗 & API 用量）</summary>",
        "",
    ])
    if report.clean_stats:
        cs = report.clean_stats
        lines.append(
            f"- 文本编码：`{cs.detected_encoding}` ｜ 原始 `{cs.original_chars:,}` 字 → 清洗后 `{cs.cleaned_chars:,}` 字"
        )
        lines.append(
            f"- 杂质清理：移除 HTML 标签 `{cs.html_tags_removed}` 处、垃圾行 `{cs.junk_lines_removed}` 行、防盗重复段 `{cs.duplicate_paragraphs_removed}` 段"
        )
    u = report.usage
    cache_rate = (
        f"{u.cache_hit_tokens / u.prompt_tokens * 100:.1f}%"
        if u.prompt_tokens > 0 and u.cache_hit_tokens > 0
        else "N/A"
    )
    lines.append(
        f"- LLM 调用 `{u.llm_calls}` 次 ｜ 输入 `{u.prompt_tokens:,}` tokens（前缀缓存命中 `{u.cache_hit_tokens:,}`，命中率 `{cache_rate}`）｜ 输出 `{u.completion_tokens:,}` tokens ｜ 耗时 `{u.elapsed_seconds:.1f}s`"
    )
    lines.extend(["", "</details>", ""])

    return "\n".join(lines)


def save_report_markdown(report: AuditReport, markdown: str, reports_dir: Path) -> Path:
    """将防剧透报告保存为安全文件名的 .md 文件。"""
    reports_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|\s]+', "_", report.work_title).strip("_") or "report"
    ts = re.sub(r"[^0-9]", "", report.generated_at)[:14]
    out_path = reports_dir / f"{safe_title}_{ts}.md"
    out_path.write_text(markdown, encoding="utf-8")
    return out_path
