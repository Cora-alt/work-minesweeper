"""全链路强类型 Pydantic 数据模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EntitySpeciesGender = Literal[
    "female_human",
    "male_human",
    "non_human_male",
    "non_human_female",
    "mc",
    "unknown",
]

RoleTier = Literal[
    "core_heroine",
    "candidate_harem",
    "side_female",
    "named_male_rival",
    "non_human_male_entity",
    "antagonist",
    "mc",
    "unknown",
]

FactCategory = Literal[
    "cheating_ntr",
    "intimacy_boundary",
    "ex_or_substitute",
    "coercion_humiliation",
    "abduction_harass",
    "mc_collapse",
    "promiscuous_past",
    "visual_body_boundary",
    "attitude_double_standard",
    "favoritism_double_standard",
    "bait_pairing",
    "candidate_entanglement",
    "misidentified_chat",
    "side_char_dark_past",
    "harass_countered",
]

SeverityCode = Literal["S", "A", "B"]
VerdictCode = Literal["GREEN", "YELLOW", "RED"]
MediaStatusCode = Literal["SAFE", "WARN", "KILL", "UNKNOWN"]
WorkMediaType = Literal["mixed", "manga", "anime", "novel", "game"]

MEDIA_TYPE_LABELS: dict[str, str] = {
    "manga": "漫画（日漫 / 韩漫 / 国漫）",
    "anime": "动漫 / 番剧",
    "novel": "轻小说 / 网文",
    "game": "Galgame / 视觉小说",
    "mixed": "全载体综合",
}


# ---------------------------------------------------------------------------
# Track 1: 清洗、切片与原子取证
# ---------------------------------------------------------------------------


class CleanStats(BaseModel):
    original_chars: int = 0
    cleaned_chars: int = 0
    html_tags_removed: int = 0
    junk_lines_removed: int = 0
    duplicate_paragraphs_removed: int = 0
    empty_or_short_chapters: int = 0
    empty_chapter_samples: list[str] = Field(default_factory=list)
    detected_encoding: str = "utf-8"


class ChapterSegment(BaseModel):
    index: int
    title: str
    text: str
    char_count: int


class TextChunk(BaseModel):
    chunk_index: int
    chapter_start: str
    chapter_end: str
    chapter_indices: list[int] = Field(default_factory=list)
    text: str
    char_count: int
    has_overlap_prefix: bool = False


class AtomicFact(BaseModel):
    fact_id: str = ""
    female_char: str = Field(description="涉及的女性角色姓名（若仅涉及男主崩坏可填男主名或'无'）")
    non_mc_entity: str = Field(description="涉及的非男主对象（男性角色/路人/反派/雄性式神或人外；无则填'无'）")
    entity_species_gender: EntitySpeciesGender = "male_human"
    female_role_hint: RoleTier = "unknown"
    category: FactCategory
    suggested_rule_id: str = Field(
        default="",
        description="建议匹配的 rules.yaml 规则编号，如 S01_NTR_CHEATING / A02_DOUBLE_STANDARD_TSUNDERE",
    )
    action_or_attitude: str = Field(
        description="客观行为或态度双标描述（必须写清起因、经过与最终结果，严禁只写前半段要挟不写结局，禁止洗白或淡化）"
    )
    event_outcome: str = Field(
        default="",
        description="该事件的最终结果（要挟/骚扰/冲突类必填：说明反派是否得逞、女方是否屈服或遭肢体越界，还是被女方扇巴掌冷拒/男主反杀破局；若恰在块尾未出结果填'本块结尾悬念待续'）",
    )
    chapter: str = Field(default="", description="发生的具体章节标题或话数")
    chunk_index: int = 0
    evidence_quote: str = Field(
        default="",
        description="触发雷点的原文完整关键段落或对话摘录（40-220字，保留上下文便于读者核验是否误判）",
    )
    actual_target_is_mc: bool = Field(
        default=False,
        description="仅用于误认陌生网友发私密照/约见场景：对方实际上是否为男主本人",
    )
    mc_countered_cleanly: bool = Field(
        default=False,
        description="是否为女主明确冷拒或男主当场果断反杀清算且零憋屈",
    )
    involves_non_human_male: bool = Field(
        default=False,
        description="非男主对象是否为雄性式神/使魔/人外/兽人等",
    )
    is_no_penetration_borderline: bool = Field(
        default=False,
        description="是否为虽未实质插入但已发生脱衣/共浴/抚摸/留宿等实质擦边",
    )
    is_comedy_framed: bool = Field(
        default=False,
        description="作者是否用搞笑福利/老番桥段包装（仍必须如实记录）",
    )


class CharacterUpdate(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    entity_species_gender: EntitySpeciesGender = "unknown"
    role_tier: RoleTier = "unknown"
    attitude_toward_mc: str = ""
    attitude_toward_non_mc: str = ""
    close_non_mc_partner: str = ""
    watchlist_reason: str = ""


class ChunkExtractionOutput(BaseModel):
    atomic_facts: list[AtomicFact] = Field(default_factory=list)
    character_updates: list[CharacterUpdate] = Field(default_factory=list)
    protagonist_tone_notes: list[str] = Field(
        default_factory=list,
        description="男主行动力、爽感或憋屈表现的客观记录",
    )
    detected_author_spin: bool = Field(
        default=False,
        description="本块是否出现作者后记或心理独白试图洗白出轨/偷情/送女",
    )


class CharacterRecord(BaseModel):
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    entity_species_gender: EntitySpeciesGender = "unknown"
    role_tier: RoleTier = "unknown"
    tier_history: list[str] = Field(default_factory=list)
    watchlist: bool = False
    watchlist_reasons: list[str] = Field(default_factory=list)
    close_non_mc_partners: list[str] = Field(default_factory=list)
    attitude_snapshots: list[dict[str, str]] = Field(default_factory=list)
    event_fact_ids: list[str] = Field(default_factory=list)


class CharacterLedger(BaseModel):
    work_title: str
    characters: dict[str, CharacterRecord] = Field(default_factory=dict)
    retroactive_upgrades: list[str] = Field(default_factory=list)
    protagonist_tone_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Track 2: 全网风评检索 & 黑话解码
# ---------------------------------------------------------------------------


class WebSearchSnippet(BaseModel):
    query: str
    dimension: str
    title: str
    url: str
    snippet: str


class MediaFormatVerdict(BaseModel):
    media_format: str
    status: MediaStatusCode = "UNKNOWN"
    spoiler_free_note: str = ""


class WebEvidenceItem(BaseModel):
    rule_id: str
    severity: SeverityCode
    media_scope: str = "all"
    involved_characters: list[str] = Field(
        default_factory=list,
        description="该条风评明确涉及的角色姓名（如核心女主或男主名，便于挂入角色排雷图鉴）",
    )
    spoiler_free_tag: str
    decoded_summary: str = Field(description="还原黑话后的客观事实摘要")
    raw_slang_excerpt: str = Field(default="", description="原始社区黑话片段")
    verification_status: Literal["verified", "needs_review", "unverified_rumor"] = "verified"
    is_recent_reversal: bool = Field(
        default=False,
        description="是否为后期连载/外传/作者场外引发的近期口碑反转",
    )
    source_urls: list[str] = Field(default_factory=list)
    source_communities: list[str] = Field(default_factory=list)


class AuthorReputationSummary(BaseModel):
    author_name: str = ""
    risk_level: Literal["S", "A", "B", "CLEAN", "UNKNOWN"] = "UNKNOWN"
    has_out_of_band_backstab: bool = False
    platforms: list[str] = Field(default_factory=list)
    spoiler_free_note: str = ""
    detailed_evidence: str = ""
    source_urls: list[str] = Field(default_factory=list)


class WebAuditResult(BaseModel):
    work_title: str
    author_name: str = ""
    media_type: str = "mixed"
    media_type_label: str = ""
    queries_executed: list[str] = Field(default_factory=list)
    raw_snippet_count: int = 0
    web_sources: list[dict[str, str]] = Field(default_factory=list)
    media_matrix: list[MediaFormatVerdict] = Field(default_factory=list)
    author_reputation: AuthorReputationSummary = Field(default_factory=AuthorReputationSummary)
    findings: list[WebEvidenceItem] = Field(default_factory=list)
    timeline_reversal_detected: bool = False
    spoiler_free_web_summary: str = ""
    web_context_excerpts: list[str] = Field(
        default_factory=list,
        description="精选高信噪比社区长评与正文抓取摘录（供总评档案生成更完整的作品介绍与角色档案）",
    )


# ---------------------------------------------------------------------------
# 最终裁决与防剧透体检报告
# ---------------------------------------------------------------------------


class RuleHit(BaseModel):
    rule_id: str
    severity: SeverityCode
    spoiler_free_tag: str
    source_track: Literal["blacklist", "track1_text", "track2_web", "author_db"]
    chapter_or_ref: str = ""
    media_scope: str = "all"
    female_char: str = ""
    non_mc_entity: str = ""
    detail_summary: str = ""
    evidence_quote: str = ""
    raw_slang_excerpt: str = ""
    verification_status: Literal["verified", "needs_review", "unverified_rumor"] = "verified"
    source_urls: list[str] = Field(default_factory=list)
    extra_note: str = ""


class UsageStats(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    llm_calls: int = 0
    elapsed_seconds: float = 0.0

    def add(
        self,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cache_hit_tokens: int = 0,
        cache_miss_tokens: int = 0,
    ) -> None:
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.cache_hit_tokens += cache_hit_tokens
        self.cache_miss_tokens += cache_miss_tokens
        self.llm_calls += 1


# ---------------------------------------------------------------------------
# 结局归宿 & 男女主双侧雷点总结档案（严格折叠防剧透）
# ---------------------------------------------------------------------------


class ProtagonistDossier(BaseModel):
    name: str = Field(default="男主", description="男主角姓名")
    personality_and_agency: str = Field(
        default="", description="男主性格、行动力与观感总结（果断爽快 vs 龟男窝囊 vs 渣男摇摆）"
    )
    reputation_score: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="男主观感与行动力风评评分（0=极端龟男送女, 50=平庸摇摆, 85~100=果断强势不憋屈）",
    )
    reputation_summary: str = Field(
        default="",
        description="一句话男主风评评价（综合正文表现与社区读者口碑，如'行动力拉满的爽文男主'或'社区公认龟男重灾区'）",
    )
    trait_tags: list[str] = Field(
        default_factory=list,
        description="2~4 个简短男主风评标签，如 ['果断清算', '护短不憋屈'] 或 ['龟男隐忍', '优柔寡断']",
    )
    red_flags: list[str] = Field(
        default_factory=list, description="男主侧雷点清单（如送女、龟男隐忍、吃回头草、圣母原谅等）"
    )
    strengths: list[str] = Field(
        default_factory=list, description="男主侧爽点/加分项（如行动力强、果断清算反派等）"
    )


class HeroineDossier(BaseModel):
    name: str = Field(description="主要女性角色姓名")
    role_position: str = Field(default="核心女主", description="定位：核心女主 / 候选后宫 / 前女友 / 败犬等")
    exclusivity_rating: Literal["纯爱排他", "微毒需观察", "踩雷重灾区", "信息不足"] = "信息不足"
    reputation_score: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="角色排他洁净度与读者风评评分（85~100=纯爱排他清流, 50~84=微毒可观察, 0~49=踩雷重灾区）",
    )
    reputation_summary: str = Field(
        default="",
        description="一句话角色风评评价（综合正文表现与社区口碑，如'全书唯一纯爱清流，双向奔赴'或'脚踏两条船，贴吧差评重灾区'）",
    )
    trait_tags: list[str] = Field(
        default_factory=list,
        description="2~4 个简短角色风评标签，如 ['双向唯一', '直球倒追'] 或 ['双标傲娇', '界限模糊']",
    )
    red_flags: list[str] = Field(
        default_factory=list, description="该女角色的专属雷点总结（仅聚焦与非男主的越界、双标、隐瞒、背刺等）"
    )
    highlights: list[str] = Field(
        default_factory=list, description="该女角色的正面特点或对男主态度亮点"
    )
    ending_relationship: str = Field(
        default="", description="最终与男主的关系归宿（如：最终正宫/后宫成员/分手退场/截至当前进度暧昧中）"
    )
    relation_to_mc: str = Field(
        default="",
        description="与男主的简短关系标签（4-10字，用于人物关系图连线，如：青梅竹马、同班女主、兄控妹妹、前女友、备胎同盟）",
    )


class NovelSummaryDossier(BaseModel):
    story_synopsis: str = Field(
        default="",
        description="2-3句简明剧情简介（说清这部作品的背景设定、主线在讲什么与整体基调，尽量不剧透结局反转）",
    )
    genre_tags: list[str] = Field(
        default_factory=list,
        description="3-5个作品题材与风格标签（如 ['现代校园', '恋爱喜剧', '后宫爽文', '奇幻异能']）",
    )
    romance_structure: str = Field(
        default="",
        description="一句话概括感情线形态（如：单女主1v1纯爱 / 全员排他后宫 / 多角党争胃疼 / 伪纯爱扭曲拉扯）",
    )
    is_partial_scan: bool = Field(
        default=False, description="是否仅为局部章节试扫（若是，严禁编造未扫描结局）"
    )
    ending_type: Literal[
        "单女主纯爱HE",
        "全员后宫HE",
        "开放式/多线结局",
        "党争/胃疼/争议结局",
        "BE/分手/烂尾",
        "未完结或未扫至结局",
        "未知",
    ] = "未知"
    final_partner_summary: str = Field(
        default="", description="男主最后和谁在一起了？明确说明最终官配/后宫归宿（局部试扫则说明当前倾向并标注未扫至结局）"
    )
    overall_romance_verdict: str = Field(
        default="", description="面向纯爱/后宫爽文读者的全书感情线与排雷总评（2-4句话）"
    )
    protagonist: ProtagonistDossier = Field(default_factory=ProtagonistDossier)
    heroines: list[HeroineDossier] = Field(default_factory=list)


class AuditReport(BaseModel):
    work_title: str
    author_name: str = ""
    media_type: str = "mixed"
    media_type_label: str = ""
    generated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    rules_version: str = "1.1.0"
    rules_version_hash: str = ""
    verdict: VerdictCode = "GREEN"
    verdict_badge: str = "🟢 放心冲"

    # 顶层防剧透信息（绝不包含剧透性角色名与反转细节）
    radar_counts: dict[str, int] = Field(default_factory=dict)  # {"S": n, "A": n, "B": n}
    radar_tags: list[dict[str, str | int]] = Field(default_factory=list)
    standardized_tags: list[str] = Field(default_factory=list)
    positive_signals: list[str] = Field(default_factory=list)
    media_matrix: list[MediaFormatVerdict] = Field(default_factory=list)
    author_summary_spoiler_free: str = ""
    spoiler_free_advice: str = ""

    # 执行元信息
    from_local_blacklist: bool = False
    from_cache: bool = False
    track1_executed: bool = False
    track2_executed: bool = False
    scanned_scope_note: str = ""
    clean_stats: CleanStats | None = None
    usage: UsageStats = Field(default_factory=UsageStats)

    # 折叠区剧透证据（用户主动展开才看）
    s_hits: list[RuleHit] = Field(default_factory=list)
    a_hits: list[RuleHit] = Field(default_factory=list)
    b_hits: list[RuleHit] = Field(default_factory=list)
    watchlist_pairs: list[dict[str, str]] = Field(default_factory=list)
    character_ledger: CharacterLedger | None = None
    summary_dossier: NovelSummaryDossier | None = None
    author_detailed_evidence: str = ""
    author_source_urls: list[str] = Field(default_factory=list)
    web_sources: list[dict[str, str]] = Field(default_factory=list)
