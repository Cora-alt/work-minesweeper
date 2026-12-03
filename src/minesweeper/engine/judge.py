"""确定性 S/A/B 规则裁决引擎：合并黑名单、轨道一原子取证、跨卷账本与轨道二风评。"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from minesweeper.config import RulesConfig
from minesweeper.models import (
    MEDIA_TYPE_LABELS,
    AtomicFact,
    AuditReport,
    CharacterLedger,
    MediaFormatVerdict,
    RuleHit,
    SeverityCode,
    VerdictCode,
    WebAuditResult,
)

# FactCategory -> 默认规则 ID 映射
_CATEGORY_DEFAULT_RULE: dict[str, str] = {
    "cheating_ntr": "S01_NTR_CHEATING",
    "intimacy_boundary": "S02_NON_MC_INTIMACY",
    "ex_or_substitute": "S03_EX_OR_WHITE_MOONLIGHT",
    "coercion_humiliation": "S04_COERCION_MOLESTATION",
    "abduction_harass": "S05_ABDUCTION_TRAIN_HARASS",
    "mc_collapse": "S06_MC_SIMP_OR_GIVE_AWAY",
    "promiscuous_past": "S07_PROMISCUOUS_PAST_TAKEOVER",
    "visual_body_boundary": "A01_PEEPING_GROPING_FANSERVICE",
    "attitude_double_standard": "A02_DOUBLE_STANDARD_TSUNDERE",
    "candidate_entanglement": "A03_CANDIDATE_ENTANGLEMENT",
    "misidentified_chat": "A04_MISIDENTIFIED_LEWD_CHAT",
    "side_char_dark_past": "B01_SIDE_CHAR_DARK_PAST",
    "harass_countered": "B02_REJECTED_OR_COUNTERED_HARASS",
}


class RuleJudge:
    def __init__(self, rules: RulesConfig, rules_version_hash: str) -> None:
        self.rules = rules
        self.rules_version_hash = rules_version_hash
        self.rules_map = rules.all_rules_map()

    def _lookup_rule_meta(self, rule_id: str, fallback_severity: SeverityCode = "A") -> tuple[SeverityCode, str]:
        if rule_id in self.rules_map:
            sev, item = self.rules_map[rule_id]
            return sev, item.spoiler_free_tag
        return fallback_severity, rule_id

    def _collect_mc_names(self, ledger: CharacterLedger | None) -> set[str]:
        """从跨卷账本中提取男主本名、全部别名及常见简称，防止误把男主本人互动当成非男主越界。"""
        names: set[str] = {"男主", "主角", "男主角", "本人", "我", "男主本人"}
        if not ledger:
            return names
        for canonical, rec in ledger.characters.items():
            if rec.role_tier == "mc" or rec.entity_species_gender == "mc":
                c = canonical.strip()
                if c:
                    names.add(c)
                    # 日轻/中文姓名常见姓氏简称（如 桐岛司郎 -> 桐岛 / 司郎）
                    if len(c) == 4:
                        names.add(c[:2])
                        names.add(c[2:])
                for alias in rec.aliases:
                    a = alias.strip()
                    if a:
                        names.add(a)
        return names

    def _is_female_entity(self, name: str, ledger: CharacterLedger | None) -> bool:
        if not ledger or not name:
            return False
        rec = ledger.characters.get(name.strip())
        if rec and rec.entity_species_gender == "female_human":
            return True
        return False

    def _classify_atomic_fact(
        self,
        fact: AtomicFact,
        ledger: CharacterLedger | None,
        mc_names: set[str] | None = None,
    ) -> RuleHit | None:
        """结合跨卷账本与防误杀/代入男主视角放行规则，对单条轨道一原子事实做确定性定级；纯误报返回 None。"""
        mc_set = mc_names if mc_names is not None else self._collect_mc_names(ledger)
        target_name = fact.non_mc_entity.strip()
        target_is_empty = target_name in ("", "无", "未知", "自己", "镜子", "无（男主）", "无(男主)")
        target_is_mc = (
            fact.entity_species_gender == "mc"
            or (bool(target_name) and (target_name in mc_set or any(mc in target_name for mc in mc_set if len(mc) >= 2)))
        )

        # 0A. 代入男主视角核心放行：女主与男主本人的亲密/擦边/发糖/念旧男主/男主开后宫绝不是雷点！
        if target_is_mc and fact.category in (
            "intimacy_boundary",
            "visual_body_boundary",
            "candidate_entanglement",
            "attitude_double_standard",
            "coercion_humiliation",
            "ex_or_substitute",
            "cheating_ntr",
        ):
            return None

        # 0B. 必须存在明确非男主第三者的类别：若 non_mc_entity 为空/"无"，属于女主独处或仅涉及男主，直接放行！
        if target_is_empty and fact.category in (
            "intimacy_boundary",
            "visual_body_boundary",
            "candidate_entanglement",
        ):
            return None

        # 0C. 女主恋恋不忘/等待/倒追的是男主本人（且未涉及其他男性）→ 放行，不算前任/白月光雷点
        if target_is_empty and fact.category == "ex_or_substitute":
            action = fact.action_or_attitude
            other_male_markers = ("前男友", "前任男友", "第一顺位", "学长", "男二", "黄毛", "代餐", "替代品", "备胎", "其他男", "别的男")
            if not any(m in action for m in other_male_markers):
                return None

        # 0D. 确定性防误报：纯女性朋友/后宫姐妹之间的互动不是“与具名男配/非男主男性越界”
        if fact.category in ("candidate_entanglement", "intimacy_boundary") and (
            fact.entity_species_gender == "female_human"
            or self._is_female_entity(target_name, ledger)
        ):
            return None

        # 0E. 确定性防误报：“对男主娇、对其他男性排斥拒绝”是纯爱正向排他，绝不是“对人娇对主傲”
        if fact.category == "attitude_double_standard" and any(
            k in fact.action_or_attitude for k in ("非对人娇对主傲", "属正常纯爱", "对男主排他", "只允许男主")
        ):
            return None

        # 1. 查询最终跨卷账本中的角色身份（支持跨卷身份升级回溯！）
        final_tier = fact.female_role_hint
        if ledger and fact.female_char in ledger.characters:
            ledger_tier = ledger.characters[fact.female_char].role_tier
            if ledger_tier != "unknown":
                final_tier = ledger_tier

        extra_notes: list[str] = []

        # 2. 防误杀规则 A：纯配角暗黑背景（确认未进核心女主/候选后宫）→ 强制隔离 B01
        if (
            fact.category == "side_char_dark_past"
            or (
                final_tier == "side_female"
                and fact.category not in ("mc_collapse",)
            )
        ):
            rule_id = "B01_SIDE_CHAR_DARK_PAST"
            sev, tag = self._lookup_rule_meta(rule_id, "B")
            extra_notes.append("已按跨卷账本隔离为纯配角背景，不触发整书 S 级误杀。")
        # 3. 防误杀规则 B：单方面搭讪/骚扰/反派暗算未实际动手即被冷拒或男主当场破局反杀零憋屈 → B02
        elif fact.category == "harass_countered" or (
            fact.category == "coercion_humiliation"
            and (
                fact.mc_countered_cleanly
                or (
                    any(k in fact.action_or_attitude for k in ("未实际动手", "未得逞", "当场揭穿", "当场破局", "内心盘算", "潜在"))
                    and not any(p in fact.action_or_attitude for p in ("摸胸", "摸臀", "摸屁股", "勒内裤", "强吻", "脱衣", "扒衣", "露内裤", "猥亵了", "揩油"))
                )
            )
        ) or (
            fact.mc_countered_cleanly
            and fact.category in ("visual_body_boundary", "abduction_harass")
        ):
            rule_id = "B02_REJECTED_OR_COUNTERED_HARASS"
            sev, tag = self._lookup_rule_meta(rule_id, "B")
            extra_notes.append("女主明确冷拒或主角当场破局反杀清算（反派未实际动手得逞），零憋屈。")
        # 4. 精准保护规则 C：误认陌生网友发私密照/口嗨约见（对象实为男主）→ A04（不误升 S 级）
        elif fact.category == "misidentified_chat":
            rule_id = "A04_MISIDENTIFIED_LEWD_CHAT"
            sev, tag = self._lookup_rule_meta(rule_id, "A")
            if fact.actual_target_is_mc:
                extra_notes.append("【关键说明】该匿名/网友对象的实际身份就是男主本人，未涉及第三者，按 A 级提示保留给读者决断。")
            else:
                extra_notes.append("女方误以为对方是陌生网友仍发送私密内容/口嗨约见，请重点警惕。")
        else:
            # 5. 标准规则映射（严格执行四大禁豁免红线）
            rule_id = _CATEGORY_DEFAULT_RULE.get(fact.category, "")
            if fact.suggested_rule_id in self.rules_map:
                # 仅在 suggested_rule_id 与事实类别同严重度或更高时采信，避免 AI 自行降级洗白
                sug_sev, _ = self.rules_map[fact.suggested_rule_id]
                def_sev, _ = self._lookup_rule_meta(rule_id, "A")
                rank = {"S": 3, "A": 2, "B": 1}
                if not rule_id or rank[sug_sev] >= rank[def_sev]:
                    rule_id = fact.suggested_rule_id
            if not rule_id:
                rule_id = "A01_PEEPING_GROPING_FANSERVICE"
            sev, tag = self._lookup_rule_meta(rule_id, "A")

            if fact.involves_non_human_male and not self.rules.user_profile.exemptions.exempt_non_human_males:
                extra_notes.append("触发禁豁免红线：对象为雄性非人/式神/使魔，严禁豁免。")
            if fact.is_no_penetration_borderline and not self.rules.user_profile.exemptions.exempt_no_penetration:
                extra_notes.append("触发禁豁免红线：虽未实质插入但已构成脱衣/共浴/抚摸等越界，严禁豁免。")
            if fact.is_comedy_framed and not self.rules.user_profile.exemptions.exempt_comedy_fanservice:
                extra_notes.append("触发禁豁免红线：虽以搞笑福利包装，仍按实记录严禁洗白。")

        return RuleHit(
            rule_id=rule_id,
            severity=sev,
            spoiler_free_tag=tag,
            source_track="track1_text",
            chapter_or_ref=fact.chapter,
            media_scope="local_text",
            female_char=fact.female_char,
            non_mc_entity=fact.non_mc_entity,
            detail_summary=fact.action_or_attitude,
            evidence_quote=fact.evidence_quote,
            verification_status="verified",
            extra_note=" ".join(extra_notes),
        )

    def _deduplicate_hits(self, hits: list[RuleHit]) -> list[RuleHit]:
        """去重相邻块 Overlap 导致的重复取证。"""
        deduped: list[RuleHit] = []
        seen: set[tuple[str, str, str, str]] = set()
        for h in hits:
            key = (
                h.rule_id,
                h.source_track,
                h.female_char.strip(),
                (h.evidence_quote[:24] or h.detail_summary[:24]).strip(),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(h)
        return deduped

    def _convert_blacklist_hits(self, blacklist_record: dict[str, Any] | None) -> list[RuleHit]:
        if not blacklist_record:
            return []
        hits: list[RuleHit] = []
        for entry in blacklist_record.get("entries", []):
            sev_raw = str(entry.get("severity", "A")).upper()
            if sev_raw == "SAFE":
                continue
            sev: SeverityCode = sev_raw if sev_raw in ("S", "A", "B") else "A"  # type: ignore[assignment]
            rule_ids = json.loads(entry.get("hit_rule_ids_json") or "[]")
            tags = json.loads(entry.get("spoiler_free_tags_json") or "[]")
            if not rule_ids:
                rule_ids = ["S01_NTR_CHEATING" if sev == "S" else "A05_LATE_POLARIZATION_RISK"]
            for idx, rid in enumerate(rule_ids):
                r_sev, default_tag = self._lookup_rule_meta(rid, sev)
                # 以黑名单条目的最高等级与规则等级取较严者
                rank = {"S": 3, "A": 2, "B": 1}
                final_sev: SeverityCode = sev if rank[sev] >= rank[r_sev] else r_sev
                tag = tags[idx] if idx < len(tags) else default_tag
                hits.append(
                    RuleHit(
                        rule_id=rid,
                        severity=final_sev,
                        spoiler_free_tag=tag,
                        source_track="blacklist",
                        chapter_or_ref=str(entry.get("source_ref") or "本地黑名单库"),
                        media_scope=str(entry.get("media_scope") or "all"),
                        detail_summary=str(entry.get("detailed_evidence") or entry.get("spoiler_free_summary") or ""),
                        raw_slang_excerpt=str(entry.get("raw_slang_excerpt") or ""),
                        verification_status=entry.get("verification_status", "verified"),
                        extra_note="命中本地 SQLite 避雷种子/黑名单库。",
                    )
                )
        return hits

    def _convert_web_hits(self, web_result: WebAuditResult | None) -> list[RuleHit]:
        if not web_result:
            return []
        hits: list[RuleHit] = []
        for f in web_result.findings:
            # 孤证去谣言保护：unverified_rumor 强制降级 B03，不误杀
            if f.verification_status == "unverified_rumor":
                rid = "B03_UNVERIFIED_RUMOR"
                sev, tag = self._lookup_rule_meta(rid, "B")
                note = "孤证传闻，缺乏多源佐证，已自动隔离至 B 级折叠提示。"
            else:
                rid = f.rule_id if f.rule_id in self.rules_map else (
                    "S08_OUT_OF_BAND_BACKSTAB" if f.severity == "S" else "A05_LATE_POLARIZATION_RISK"
                )
                sev, default_tag = self._lookup_rule_meta(rid, f.severity)
                tag = f.spoiler_free_tag or default_tag
                note = "近期口碑反转实锤（高权重覆盖早期好评）。" if f.is_recent_reversal else ""

            hits.append(
                RuleHit(
                    rule_id=rid,
                    severity=sev,
                    spoiler_free_tag=tag,
                    source_track="track2_web",
                    chapter_or_ref=" / ".join(f.source_communities) or f.media_scope,
                    media_scope=f.media_scope,
                    detail_summary=f.decoded_summary,
                    raw_slang_excerpt=f.raw_slang_excerpt,
                    verification_status=f.verification_status,
                    source_urls=f.source_urls,
                    extra_note=note,
                )
            )

        # 作者场外背刺专项升级
        auth = web_result.author_reputation
        if auth.has_out_of_band_backstab or auth.risk_level == "S":
            already_has_s08 = any(h.rule_id == "S08_OUT_OF_BAND_BACKSTAB" for h in hits)
            if not already_has_s08:
                sev, tag = self._lookup_rule_meta("S08_OUT_OF_BAND_BACKSTAB", "S")
                hits.append(
                    RuleHit(
                        rule_id="S08_OUT_OF_BAND_BACKSTAB",
                        severity=sev,
                        spoiler_free_tag=tag,
                        source_track="track2_web",
                        chapter_or_ref=" / ".join(auth.platforms) or "作者场外",
                        media_scope="out_of_band",
                        detail_summary=auth.detailed_evidence or auth.spoiler_free_note,
                        source_urls=auth.source_urls,
                        extra_note="作者存在场外创作越界或后期发病实锤。",
                    )
                )
        return hits

    def judge(
        self,
        work_title: str,
        author_name: str = "",
        media_type: str = "mixed",
        atomic_facts: list[AtomicFact] | None = None,
        ledger: CharacterLedger | None = None,
        watchlist_pairs: list[dict[str, str]] | None = None,
        web_result: WebAuditResult | None = None,
        blacklist_record: dict[str, Any] | None = None,
        author_db_record: dict[str, Any] | None = None,
        author_spin_detected: bool = False,
        scanned_scope_note: str = "",
    ) -> AuditReport:
        all_hits: list[RuleHit] = []

        # 1. 本地黑名单命中
        all_hits.extend(self._convert_blacklist_hits(blacklist_record))

        # 2. 本地作者前科库命中
        if author_db_record and author_db_record.get("risk_level") in ("S", "A"):
            r_lvl = str(author_db_record["risk_level"])
            rid = "S08_OUT_OF_BAND_BACKSTAB" if r_lvl == "S" else "A05_LATE_POLARIZATION_RISK"
            sev, tag = self._lookup_rule_meta(rid, r_lvl)  # type: ignore[arg-type]
            all_hits.append(
                RuleHit(
                    rule_id=rid,
                    severity=sev,
                    spoiler_free_tag=tag,
                    source_track="author_db",
                    chapter_or_ref="本地作者前科黑名单",
                    media_scope="out_of_band",
                    detail_summary=str(
                        author_db_record.get("detailed_evidence")
                        or author_db_record.get("incident_summary")
                        or ""
                    ),
                )
            )

        # 3. 轨道一正文原子取证（带男主身份/女性闺蜜误报过滤）
        mc_names = self._collect_mc_names(ledger)
        for fact in atomic_facts or []:
            hit = self._classify_atomic_fact(fact, ledger, mc_names=mc_names)
            if hit is not None:
                all_hits.append(hit)

        # 4. 轨道二全网风评
        all_hits.extend(self._convert_web_hits(web_result))

        all_hits = self._deduplicate_hits(all_hits)

        s_hits = [h for h in all_hits if h.severity == "S" and h.verification_status != "unverified_rumor"]
        a_hits = [h for h in all_hits if h.severity == "A"]
        b_hits = [h for h in all_hits if h.severity == "B" or (h.severity == "S" and h.verification_status == "unverified_rumor")]

        # 5. 最终定级（防空检误判：若仅跑联网轨道且 0 条摘要、无本地黑名单命中，不给 GREEN 背书）
        web_empty_only = (
            atomic_facts is None
            and blacklist_record is None
            and web_result is not None
            and web_result.raw_snippet_count == 0
        )
        if s_hits:
            verdict: VerdictCode = "RED"
        elif a_hits or (watchlist_pairs and len(watchlist_pairs) > 0) or web_empty_only:
            verdict = "YELLOW"
        else:
            verdict = "GREEN"

        badge_cfg = self.rules.verdict_badges.get(verdict)
        verdict_badge = (
            "🟡 情报不足（联网检出 0 条，暂勿盲冲）"
            if web_empty_only and not a_hits and not s_hits
            else (badge_cfg.badge if badge_cfg else verdict)
        )

        # 6. 构造防剧透一图流雷点雷达（严格不含角色名/章节剧透）
        radar_counter: Counter[tuple[str, str, str]] = Counter()
        for h in [*s_hits, *a_hits, *b_hits]:
            radar_counter[(h.severity, h.spoiler_free_tag, h.source_track)] += 1

        sev_order = {"S": 0, "A": 1, "B": 2}
        radar_tags: list[dict[str, str | int]] = [
            {"severity": sev, "tag": tag, "source": src, "count": cnt}
            for (sev, tag, src), cnt in sorted(
                radar_counter.items(), key=lambda kv: (sev_order.get(kv[0][0], 9), -kv[1])
            )
        ]

        standardized_tags = list(dict.fromkeys(h.spoiler_free_tag for h in [*s_hits, *a_hits]))

        # 7. 提炼无剧透爽点/正面信号（若命中 S06 龟男/送女，严禁误标“男主强势不憋屈”）
        positive_signals: list[str] = []
        has_mc_collapse = any(h.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY" for h in s_hits)
        if ledger and ledger.protagonist_tone_notes and not has_mc_collapse:
            positive_notes = [
                n
                for n in ledger.protagonist_tone_notes
                if not any(neg in n for neg in ("不果断", "不够果断", "憋屈", "窝囊", "软弱", "龟男", "圣母", "送女"))
            ]
            joined_notes = " ".join(positive_notes)
            if any(k in joined_notes for k in ("果断", "强势", "干脆", "行动力强", "行动力极强", "毫不手软")):
                positive_signals.append("男主行动力强 / 不憋屈")
            if any(k in joined_notes for k in ("清算", "反杀", "严惩", "收拾", "打脸")):
                positive_signals.append("反派/骚扰者已被果断清算")
        if not s_hits and not a_hits and not web_empty_only and (atomic_facts is not None or web_result is not None):
            positive_signals.append("未检出 S/A 级核心红线雷点")

        # 8. 跨载体一致性矩阵
        media_matrix: list[MediaFormatVerdict] = []
        if web_result and web_result.media_matrix:
            media_matrix = web_result.media_matrix
        elif blacklist_record:
            for e in blacklist_record.get("entries", []):
                media_matrix.append(
                    MediaFormatVerdict(
                        media_format=str(e.get("media_scope") or "all"),
                        status="KILL" if e.get("severity") == "S" else "WARN",
                        spoiler_free_note=str(e.get("spoiler_free_summary") or ""),
                    )
                )

        # 9. 作者前科防剧透摘要
        author_summary_sf = "暂未检出该作者场外背刺或惯犯实锤记录。"
        author_detail = ""
        author_urls: list[str] = []
        if web_result and web_result.author_reputation.risk_level in ("S", "A", "B"):
            ar = web_result.author_reputation
            author_summary_sf = ar.spoiler_free_note or f"作者风险等级 {ar.risk_level}（含场外/后期争议）。"
            author_detail = ar.detailed_evidence
            author_urls = ar.source_urls
        elif author_db_record:
            author_summary_sf = str(author_db_record.get("incident_summary") or author_summary_sf)
            author_detail = str(author_db_record.get("detailed_evidence") or "")

        # 10. 防剧透综合建议
        advice_parts: list[str] = []
        if verdict == "RED":
            advice_parts.append(
                f"命中 {len(s_hits)} 项 S 级核心红线（{', '.join(dict.fromkeys(h.spoiler_free_tag for h in s_hits[:4]))}），强烈建议直接避雷快跑。"
            )
            if author_spin_detected:
                advice_parts.append("【防洗脑预警】正文中检测到作者后记或心理独白试图美化/洗白越界事实，本报告已按客观行为穿透裁决。")
        elif web_empty_only and not a_hits:
            advice_parts.append("本次全网检索未获取到有效摘要（可能受网络波动、译名差异或作品冷门影响），系统拒绝盲目给出绿色安全背书；建议补充作者名/日文别名重试，或在设置中切换博查/Tavily/Gemini 搜索后端。")
        elif verdict == "YELLOW":
            advice_parts.append(
                f"未检出实锤 S 级核爆，但命中 {len(a_hits)} 项 A 级微毒/时代雷预警"
                + (f"及 {len(watchlist_pairs or [])} 组需跨卷重点追踪的人物关系" if watchlist_pairs else "")
                + "；建议按个人耐受度谨慎入坑，如需确认具体细节可手动展开下方折叠区。"
            )
        else:
            advice_parts.append("当前扫描范围内未触发 S 级与 A 级雷点，整体感情线与观感较为安全，可放心入坑。")
        if b_hits:
            advice_parts.append(f"另有 {len(b_hits)} 项 B 级隔离观察提示（纯配角背景 / 已被反杀 / 存疑孤证），不计入主警报。")

        resolved_author = (
            author_name
            or (web_result.author_name if web_result else "")
            or (str(blacklist_record["work"].get("author_name") or "") if blacklist_record else "")
        )

        resolved_media = (
            media_type
            if media_type in MEDIA_TYPE_LABELS
            else (web_result.media_type if web_result and web_result.media_type in MEDIA_TYPE_LABELS else "mixed")
        )
        return AuditReport(
            work_title=work_title,
            author_name=resolved_author,
            media_type=resolved_media,
            media_type_label=MEDIA_TYPE_LABELS[resolved_media],
            rules_version=self.rules.version,
            rules_version_hash=self.rules_version_hash,
            verdict=verdict,
            verdict_badge=verdict_badge,
            radar_counts={"S": len(s_hits), "A": len(a_hits), "B": len(b_hits)},
            radar_tags=radar_tags,
            standardized_tags=standardized_tags,
            positive_signals=positive_signals,
            media_matrix=media_matrix,
            author_summary_spoiler_free=author_summary_sf,
            spoiler_free_advice=" ".join(advice_parts),
            from_local_blacklist=bool(blacklist_record),
            scanned_scope_note=scanned_scope_note,
            s_hits=s_hits,
            a_hits=a_hits,
            b_hits=b_hits,
            watchlist_pairs=watchlist_pairs or [],
            character_ledger=ledger,
            author_detailed_evidence=author_detail,
            author_source_urls=author_urls,
            web_sources=web_result.web_sources if web_result else [],
        )
