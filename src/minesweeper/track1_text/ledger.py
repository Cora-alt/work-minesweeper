"""跨卷人物状态账本（character_ledger.json）动态维护、别名归并与身份升级回溯。"""

from __future__ import annotations

from minesweeper.models import (
    AtomicFact,
    CharacterLedger,
    CharacterRecord,
    CharacterUpdate,
    ChunkExtractionOutput,
    RoleTier,
)

# 角色身份权重：禁止将已确认核心女主意外降级为纯配角；升级时触发回溯重判
_FEMALE_TIER_RANK: dict[str, int] = {
    "unknown": 0,
    "side_female": 1,
    "candidate_harem": 2,
    "core_heroine": 3,
}


class LedgerManager:
    def __init__(self, work_title: str, ledger: CharacterLedger | None = None) -> None:
        self.ledger = ledger or CharacterLedger(work_title=work_title)

    def resolve_canonical_name(self, raw_name: str) -> str:
        """按规范名或别名查找已存在角色名，未找到则原样返回。"""
        name = raw_name.strip()
        if not name or name in ("无", "未知", "路人", "陌生人"):
            return name
        if name in self.ledger.characters:
            return name
        for canonical, rec in self.ledger.characters.items():
            if name in rec.aliases:
                return canonical
        return name

    def _merge_tier(self, rec: CharacterRecord, new_tier: RoleTier, chapter: str) -> None:
        if new_tier == "unknown":
            return
        old_tier = rec.role_tier
        if old_tier == "unknown":
            rec.role_tier = new_tier
            rec.tier_history.append(f"{chapter}: {new_tier}")
            return

        # 女性角色层级上升检查（防跨卷慢毒：早期纯配角后期进后宫，触发历史事件回溯重判）
        if old_tier in _FEMALE_TIER_RANK and new_tier in _FEMALE_TIER_RANK:
            if _FEMALE_TIER_RANK[new_tier] > _FEMALE_TIER_RANK[old_tier]:
                rec.role_tier = new_tier
                rec.tier_history.append(f"{chapter}: {old_tier} -> {new_tier}")
                if old_tier == "side_female" and new_tier in ("candidate_harem", "core_heroine"):
                    note = f"角色「{rec.canonical_name}」在 {chapter} 从纯配角升格为 {new_tier}，已触发历史事件回溯重审。"
                    if note not in self.ledger.retroactive_upgrades:
                        self.ledger.retroactive_upgrades.append(note)
        elif old_tier != new_tier and old_tier not in ("core_heroine", "mc"):
            rec.role_tier = new_tier
            rec.tier_history.append(f"{chapter}: {old_tier} -> {new_tier}")

    def apply_chunk_output(
        self,
        chunk_index: int,
        chapter_label: str,
        output: ChunkExtractionOutput,
        existing_fact_count: int,
    ) -> list[AtomicFact]:
        """将单块取证结果合并进跨卷账本，并返回已赋予 fact_id 的 AtomicFact 列表。"""
        # 1. 先更新角色表
        for upd in output.character_updates:
            self._apply_character_update(upd, chapter_label)

        # 2. 合并男主行动力/爽感备注
        for note in output.protagonist_tone_notes:
            cleaned = note.strip()
            if cleaned and cleaned not in self.ledger.protagonist_tone_notes:
                self.ledger.protagonist_tone_notes.append(cleaned)

        # 3. 处理原子取证事实，关联账本并自动触发重点监控
        enriched_facts: list[AtomicFact] = []
        for idx, fact in enumerate(output.atomic_facts, start=1):
            fact.chunk_index = chunk_index
            if not fact.fact_id:
                fact.fact_id = f"T1-{chunk_index:03d}-{existing_fact_count + idx:04d}"
            if not fact.chapter:
                fact.chapter = chapter_label

            # 归一化角色名并登记到账本
            f_name = self.resolve_canonical_name(fact.female_char)
            fact.female_char = f_name
            if f_name and f_name not in ("无", "未知", "路人"):
                rec = self._get_or_create(f_name)
                if rec.entity_species_gender == "unknown":
                    rec.entity_species_gender = "female_human"
                if fact.female_role_hint != "unknown":
                    self._merge_tier(rec, fact.female_role_hint, fact.chapter)
                if fact.fact_id not in rec.event_fact_ids:
                    rec.event_fact_ids.append(fact.fact_id)

                # 候选女主/核心女主与具名男配纠缠或态度双标 → 自动入重点监控名单
                if fact.category in ("candidate_entanglement", "attitude_double_standard"):
                    rec.watchlist = True
                    reason = f"[{fact.chapter}] 与 {fact.non_mc_entity}: {fact.action_or_attitude[:60]}"
                    if reason not in rec.watchlist_reasons:
                        rec.watchlist_reasons.append(reason)
                    if (
                        fact.non_mc_entity
                        and fact.non_mc_entity not in ("无", "路人", "陌生人")
                        and fact.non_mc_entity not in rec.close_non_mc_partners
                    ):
                        rec.close_non_mc_partners.append(fact.non_mc_entity)

            # 登记非男主男性 / 雄性非人对象
            m_name = self.resolve_canonical_name(fact.non_mc_entity)
            fact.non_mc_entity = m_name
            if m_name and m_name not in ("无", "未知", "路人", "陌生人", "匿名网友"):
                m_rec = self._get_or_create(m_name)
                if fact.involves_non_human_male or fact.entity_species_gender == "non_human_male":
                    m_rec.entity_species_gender = "non_human_male"
                    if m_rec.role_tier == "unknown":
                        m_rec.role_tier = "non_human_male_entity"
                elif m_rec.role_tier == "unknown":
                    m_rec.role_tier = (
                        "antagonist"
                        if fact.category in ("coercion_humiliation", "abduction_harass")
                        else "named_male_rival"
                    )

            enriched_facts.append(fact)

        return enriched_facts

    def _get_or_create(self, canonical_name: str) -> CharacterRecord:
        if canonical_name not in self.ledger.characters:
            self.ledger.characters[canonical_name] = CharacterRecord(
                canonical_name=canonical_name
            )
        return self.ledger.characters[canonical_name]

    def _apply_character_update(self, upd: CharacterUpdate, chapter_label: str) -> None:
        raw_name = upd.name.strip()
        if not raw_name or raw_name in ("无", "未知", "路人"):
            return
        canonical = self.resolve_canonical_name(raw_name)
        # 若 canonical 未命中，也尝试通过 aliases 反查是否已有主角色
        if canonical == raw_name and canonical not in self.ledger.characters:
            for alias in upd.aliases:
                resolved = self.resolve_canonical_name(alias)
                if resolved in self.ledger.characters:
                    canonical = resolved
                    break

        rec = self._get_or_create(canonical)
        for alias in [raw_name, *upd.aliases]:
            a = alias.strip()
            if a and a != canonical and a not in rec.aliases:
                rec.aliases.append(a)

        if upd.entity_species_gender != "unknown":
            rec.entity_species_gender = upd.entity_species_gender
        self._merge_tier(rec, upd.role_tier, chapter_label)

        if upd.close_non_mc_partner.strip():
            partner = upd.close_non_mc_partner.strip()
            if partner not in rec.close_non_mc_partners:
                rec.close_non_mc_partners.append(partner)
            if rec.role_tier in ("core_heroine", "candidate_harem"):
                rec.watchlist = True

        if upd.watchlist_reason.strip():
            rec.watchlist = True
            reason = f"[{chapter_label}] {upd.watchlist_reason.strip()}"
            if reason not in rec.watchlist_reasons:
                rec.watchlist_reasons.append(reason)

        if upd.attitude_toward_mc.strip() or upd.attitude_toward_non_mc.strip():
            rec.attitude_snapshots.append(
                {
                    "chapter": chapter_label,
                    "toward_mc": upd.attitude_toward_mc.strip(),
                    "toward_non_mc": upd.attitude_toward_non_mc.strip(),
                }
            )
            # 最多保留最近 10 条态度快照防止上下文膨胀
            rec.attitude_snapshots = rec.attitude_snapshots[-10:]

    def render_prompt_summary(self, max_chars: int = 1600) -> str:
        """输出注入下一块取证 Prompt 的精简跨卷人物状态摘要。"""
        if not self.ledger.characters:
            return "（当前为首块，尚未建立角色账本，请从正文识别男主、核心女主、候选后宫、纯配角及具名男配/雄性非人。）"

        lines: list[str] = []
        groups = [
            ("男主本名及全部已知匿名马甲（严禁误判为陌生人/第三者/男主接盘！）", lambda r: r.role_tier == "mc"),
            ("核心女主", lambda r: r.role_tier == "core_heroine"),
            ("候选后宫", lambda r: r.role_tier == "candidate_harem"),
            ("纯配角女性（隔离防误杀参考）", lambda r: r.role_tier == "side_female"),
            ("重点关注男配/雄性非人", lambda r: r.role_tier in ("named_male_rival", "non_human_male_entity")),
        ]
        for label, pred in groups:
            matched = [r for r in self.ledger.characters.values() if pred(r)]
            if not matched:
                continue
            items = []
            for r in matched[:12]:
                alias_lim = 10 if r.role_tier == "mc" else 3
                alias_str = f"（别名/马甲:{'/'.join(r.aliases[:alias_lim])}）" if r.aliases else ""
                watch = " [★重点监控]" if r.watchlist else ""
                partners = f" [密切男配:{','.join(r.close_non_mc_partners[:2])}]" if r.close_non_mc_partners else ""
                items.append(f"{r.canonical_name}{alias_str}{watch}{partners}")
            lines.append(f"- {label}: " + "；".join(items))

        if self.ledger.retroactive_upgrades:
            lines.append("- 跨卷身份升级记录: " + " | ".join(self.ledger.retroactive_upgrades[-3:]))

        summary = "\n".join(lines)
        return summary[:max_chars]

    def get_watchlist_pairs(self) -> list[dict[str, str]]:
        """返回需跨卷追踪的重点监控人物对列表（自动剔除男主本人与纯女性朋友）。"""
        excluded: set[str] = {"男主", "主角", "男主角", "我", "无", "未知"}
        for canonical, r in self.ledger.characters.items():
            if r.role_tier == "mc" or r.entity_species_gender in ("mc", "female_human"):
                excluded.add(canonical)
                excluded.update(r.aliases)

        non_romantic_markers = (
            "非暧昧",
            "无暧昧",
            "并无暧昧",
            "仅为利用",
            "哥哥",
            "兄妹",
            "父亲",
            "父女",
            "母亲",
            "姐姐",
            "女性长辈",
            "葬礼协助者",
            "替其向男主传话",
            "意图让给",
            "意图将新郎让给",
        )
        pairs: list[dict[str, str]] = []
        for rec in self.ledger.characters.values():
            if rec.watchlist and rec.role_tier in ("core_heroine", "candidate_harem", "unknown"):
                # 剔除男主、女性角色及明确标为“非暧昧/亲属/导师”的无害对象（含同类主名去重）
                non_romantic_roots: set[str] = set()
                for p in rec.close_non_mc_partners:
                    if any(mk in p for mk in non_romantic_markers):
                        root = p.split("（", 1)[0].split("(", 1)[0].strip()
                        if root:
                            non_romantic_roots.add(root)
                valid_partners: list[str] = []
                for p in rec.close_non_mc_partners:
                    p_clean = p.strip()
                    if not p_clean or p_clean in excluded:
                        continue
                    if any(mk in p_clean for mk in non_romantic_markers):
                        continue
                    root = p_clean.split("（", 1)[0].split("(", 1)[0].strip()
                    if root in excluded or root in non_romantic_roots:
                        continue
                    if p_clean not in valid_partners:
                        valid_partners.append(p_clean)
                if not valid_partners:
                    continue
                partners = "、".join(valid_partners)
                reason = "；".join(rec.watchlist_reasons[-3:]) if rec.watchlist_reasons else "与具名男配互动密切"
                pairs.append(
                    {
                        "female_char": rec.canonical_name,
                        "role_tier": rec.role_tier,
                        "non_mc_partners": partners,
                        "reason": reason,
                    }
                )
        return pairs
