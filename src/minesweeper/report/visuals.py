"""图形化防剧透体检报表引擎（6 维雷点归类雷达图、角色风评卡片墙、章节分布时间轴、单文件 HTML 与一图流 PNG 分享卡）。"""

from __future__ import annotations

import base64
import html
import io
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from minesweeper.models import (
    AuditReport,
    HeroineDossier,
    ProtagonistDossier,
    RuleHit,
)

# ---------------------------------------------------------------------------
# 1. 六大雷点归类体系（严格零剧透）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MineCategoryDef:
    key: str
    label: str
    short_label: str
    icon: str
    description: str
    rule_ids: tuple[str, ...]
    keywords: tuple[str, ...]


MINE_CATEGORIES: tuple[MineCategoryDef, ...] = (
    MineCategoryDef(
        key="betrayal",
        label="感情背叛 / NTR",
        short_label="感情背叛",
        icon="💔",
        description="出轨、绿帽、夫前目犯、脚踏两条船",
        rule_ids=("S01_NTR_CHEATING",),
        keywords=("ntr", "出轨", "绿帽", "夫前", "偷情", "劈腿", "搞牛", "背叛"),
    ),
    MineCategoryDef(
        key="boundary",
        label="身体越界 / 擦边",
        short_label="身体越界",
        icon="🚫",
        description="按三档量级区分：一档被动走光 < 二档非男主肢体触碰 < 三档主动脱衣/掀裙露出（被搭讪有效拒绝不算此项）",
        rule_ids=(
            "S02_NON_MC_INTIMACY",
            "S04_COERCION_MOLESTATION",
            "S05_ABDUCTION_TRAIN_HARASS",
            "A01_PEEPING_GROPING_FANSERVICE",
        ),
        keywords=("亲密", "越界", "摸胸", "内裤", "揩油", "猥亵", "走光", "凌辱", "绑架", "电车", "擦边", "式神", "脱衣", "掀裙", "露出"),
    ),
    MineCategoryDef(
        key="past_ex",
        label="旧爱 / 情史黑历史",
        short_label="旧爱黑历史",
        icon="🕰️",
        description="前任白月光代餐、除男主外心有所属、非处、援交神待与接盘",
        rule_ids=(
            "S03_EX_OR_WHITE_MOONLIGHT",
            "S07_PROMISCUOUS_PAST_TAKEOVER",
        ),
        keywords=("前任", "前男友", "白月光", "代餐", "替身", "援交", "神待", "情史", "接盘", "非处", "失身"),
    ),
    MineCategoryDef(
        key="mc_agency",
        label="男主观感 / 憋屈度",
        short_label="男主憋屈度",
        icon="🐢",
        description="男主送女、龟男窝囊、圣母原谅、回流吃毒草",
        rule_ids=("S06_MC_SIMP_OR_GIVE_AWAY",),
        keywords=("龟男", "送女", "吃回头草", "圣母", "窝囊", "憋屈", "软弱", "舔狗"),
    ),
    MineCategoryDef(
        key="drama_double",
        label="双标偏爱 / 纠缠党争",
        short_label="双标党争",
        icon="⚖️",
        description="对非男主偏爱、风能进男主不能进、双标傲娇、男配纠缠、党争",
        rule_ids=(
            "S10_DOUBLE_STANDARD_FAVORITISM",
            "A02_DOUBLE_STANDARD_TSUNDERE",
            "A03_CANDIDATE_ENTANGLEMENT",
            "A04_MISIDENTIFIED_LEWD_CHAT",
            "A05_LATE_POLARIZATION_RISK",
        ),
        keywords=("双标", "偏爱", "风能进", "傲娇", "男配", "纠缠", "误认", "网友", "党争", "伪纯爱", "男闺蜜", "风评分化"),
    ),
    MineCategoryDef(
        key="meta_backstab",
        label="配平反转 / 场外背刺",
        short_label="配平反转",
        icon="⚡",
        description="兄控卖点塞男友、结局硬塞配平、后期发病、X/Fanbox 场外背刺",
        rule_ids=(
            "S08_OUT_OF_BAND_BACKSTAB",
            "S09_BAIT_BOYFRIEND_OR_END_PAIRING",
        ),
        keywords=("配平", "兄控", "塞男友", "场外", "背刺", "推特", "fanbox", "续作", "后期发病", "删减", "跨载体", "炎上"),
    ),
)

_RULE_TO_CATEGORY: dict[str, str] = {
    rid: cat.key for cat in MINE_CATEGORIES for rid in cat.rule_ids
}
_CATEGORY_BY_KEY: dict[str, MineCategoryDef] = {c.key: c for c in MINE_CATEGORIES}


def classify_hit_category(hit: RuleHit) -> str:
    """将单条命中规则映射到 6 大直观雷点类别之一。"""
    if hit.rule_id in _RULE_TO_CATEGORY:
        return _RULE_TO_CATEGORY[hit.rule_id]
    text_l = f"{hit.rule_id} {hit.spoiler_free_tag} {hit.detail_summary}".lower()
    for cat in MINE_CATEGORIES:
        if any(kw in text_l for kw in cat.keywords):
            return cat.key
    return "drama_double" if hit.severity == "A" else ("meta_backstab" if hit.severity == "B" else "boundary")


def get_category_def(key: str) -> MineCategoryDef:
    return _CATEGORY_BY_KEY.get(key, MINE_CATEGORIES[0])


def classify_boundary_tier(hit: RuleHit) -> tuple[int, str]:
    """对「身体越界 / 擦边」执行清晰三档量级划分：
    3 = 实质性行为/做爱/骑乘插入/主动脱衣/掀裙露出/共浴侍奉/凌辱（核爆顶格）
    2 = 非男主肢体触碰/身体暧昧/猥亵揩油（高危红线）
    1 = 被动走光/被非男主视觉看见（轻中度预警）
    """
    blob = re.sub(
        r"露出[^，。；！？\s]{0,12}?(?:表情|笑容|微笑|苦笑|冷笑|狞笑|坏笑|痴笑|笑意|神情|神色|眼神|目光|样子|模样|惊色|喜色|怒色|窘态|破绽|马脚|牙齿|虎牙|酒窝|羡慕|嫉妒|惊讶|惊恐|畏惧|失落|失望|害羞|羞涩|开心|高兴|厌恶|不屑|呆愣|茫然|困惑|尴尬|温柔|得意|慌张|警惕|杀意|敌意)",
        "",
        f"{hit.rule_id} {hit.spoiler_free_tag} {hit.detail_summary} {hit.evidence_quote}".lower(),
    )
    tier3_kw = (
        "性行为",
        "性爱",
        "性交",
        "做爱",
        "发生关系",
        "发生性关系",
        "骑乘",
        "插入",
        "射精",
        "内射",
        "口交",
        "吞精",
        "肛交",
        "上床",
        "开房",
        "汽车旅馆",
        "破处",
        "失身",
        "夺走第一次",
        "脱衣",
        "脱光",
        "掀裙",
        "主动露",
        "露出",
        "成人直播",
        "色情直播",
        "裸播",
        "直播自慰",
        "自慰直播",
        "并直播",
        "向观众展示",
        "性表演",
        "福利姬",
        "全裸",
        "裸体",
        "共浴",
        "侍奉",
        "绑架",
        "凌辱",
        "强迫",
        "只差最后一步",
        "强吻",
        "摸私处",
        "摸下体",
    )
    tier2_kw = (
        "摸胸",
        "揉胸",
        "袭胸",
        "摸臀",
        "摸屁股",
        "勒内裤",
        "揩油",
        "触碰",
        "抚摸",
        "拥抱",
        "搂腰",
        "牵手",
        "接吻",
        "留宿",
        "贴靠",
        "身体暧昧",
        "贴胸",
        "猥亵",
    )
    if hit.rule_id == "S05_ABDUCTION_TRAIN_HARASS" or any(k in blob for k in tier3_kw):
        return 3, "💀 三档·实质性行为/主动露出/深度越界"
    if hit.rule_id in ("S02_NON_MC_INTIMACY", "S04_COERCION_MOLESTATION") or any(k in blob for k in tier2_kw):
        return 2, "🔴 二档·非男主肢体触碰/暧昧"
    return 1, "🟡 一档·被动走光/视觉擦边"


@dataclass
class CategoryMetric:
    definition: MineCategoryDef
    s_count: int = 0
    a_count: int = 0
    b_count: int = 0
    risk_score: int = 0  # 0 (安全) ~ 100 (核爆)
    max_boundary_tier: int = 0  # 仅用于 boundary：1=被动走光 2=肢体触碰 3=主动露出/脱衣
    spoiler_free_tags: list[str] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)


@dataclass
class ChapterMinePoint:
    chapter_num: int
    chapter_label: str
    severity: str  # S / A / B
    category_label: str
    spoiler_free_tag: str


@dataclass
class CharacterCardData:
    name: str
    role_position: str
    is_protagonist: bool
    rating_label: str  # 纯爱排他 / 微毒需观察 / 踩雷重灾区 / 信息不足 / 爽文果断 / 观感一般 / 龟男重灾
    rating_tone: str  # safe / warn / danger / neutral
    score: int  # 0~100
    reputation_summary: str
    trait_tags: list[str]
    ending_or_agency: str
    red_flags: list[str]
    highlights: list[str]
    aliases: list[str] = field(default_factory=list)
    linked_s_hits: list[RuleHit] = field(default_factory=list)
    linked_a_hits: list[RuleHit] = field(default_factory=list)
    linked_b_hits: list[RuleHit] = field(default_factory=list)
    radar_axes: list[tuple[str, int]] = field(default_factory=list)
    non_mc_links: list[tuple[str, int, str]] = field(default_factory=list)
    chapter_anchors: list[tuple[int | None, str, str, str]] = field(default_factory=list)
    relation_to_mc: str = ""


@dataclass
class ReportVisualMetrics:
    safety_score: int | None  # 0~100; None 表示联网 0 检出情报不足
    verdict_tone: str  # safe / warn / danger / neutral
    categories: list[CategoryMetric]
    timeline_points: list[ChapterMinePoint]
    timeline_pattern: str
    max_chapter: int


def is_pure_love_highlight_hit(hit: RuleHit) -> bool:
    """判断 B 级条目是否属于非雷点的「搭讪明确冷拒 / 禁触碰 / 果断反杀」（非雷点，排雷视图中静默忽略不展示）。"""
    if hit.severity != "B":
        return False
    if hit.rule_id != "B02_REJECTED_OR_COUNTERED_HARASS":
        return False
    blob = f"{hit.spoiler_free_tag} {hit.detail_summary} {hit.extra_note}".replace("零憋屈", "").replace("不憋屈", "")
    if any(
        neg in blob
        for neg in (
            "憋屈桥段",
            "憋屈点",
            "未当场反杀",
            "尚未反杀",
            "未能反杀",
            "流泪逃回",
            "流泪跑回",
            "口头威胁",
            "恐吓未遂",
            "放狠话",
            "路人口嗨",
            "围观外貌",
        )
    ):
        return False
    return True


def split_b_highlights_and_observed(b_hits: list[RuleHit]) -> tuple[list[RuleHit], list[RuleHit]]:
    """将 report.b_hits 拆分为 (已静默放行的非雷点冷拒/防线列表, 真正需留档的 B 级隔离观察/憋屈/孤证列表)。"""
    highlights: list[RuleHit] = []
    observed: list[RuleHit] = []
    for h in b_hits:
        if is_pure_love_highlight_hit(h):
            highlights.append(h)
        else:
            observed.append(h)
    return highlights, observed


def is_pure_taste_polarization_a05(hit: RuleHit) -> bool:
    """判断 A 级命中是否仅为纯剧情/题材口味提示（如追夫火葬场前期压抑、IF 线无配平、慢热胃疼），不含走光/双标/暧昧/百合越界。"""
    if hit.severity != "A" or hit.rule_id != "A05_LATE_POLARIZATION_RISK":
        return False
    blob = f"{hit.spoiler_free_tag} {hit.detail_summary} {hit.extra_note}"
    if any(k in blob for k in ("女女", "百合", "走光", "偷窥", "揩油", "摸胸", "触碰", "亲吻", "暧昧", "双标", "NTR", "出轨")):
        return False
    return any(
        t in blob
        for t in (
            "追夫火葬场",
            "压抑",
            "题材分化",
            "风评分化",
            "胃疼",
            "慢热",
            "水土不服",
            "无实质越界",
            "结局形态分化",
            "未配平",
            "无配平",
            "未将落选女主配平",
            "非配平死刑",
            "无越界雷",
        )
    )


_NON_ROMANTIC_WATCHLIST_MARKERS: tuple[str, ...] = (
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
    "导师",
    "前辈",
    "女性长辈",
    "葬礼协助者",
    "替其向男主传话",
    "意图让给",
    "意图将新郎让给",
)


def filter_effective_watchlist_pairs(pairs: list[dict[str, str]]) -> list[dict[str, str]]:
    """剔除账本中仅包含非暧昧亲属/导师/无害对象的历史监控名单，避免误扣纯爱分。"""
    effective: list[dict[str, str]] = []
    for pair in pairs or []:
        partners_raw = str(pair.get("non_mc_partners") or "")
        # 仅在括号外部拆分，避免把「吉登（哥哥，非暧昧）」按内部逗号切碎
        tokens = [t.strip() for t in re.split(r"[、,，/](?![^（(]*[）)])", partners_raw) if t.strip()]
        if not tokens:
            continue
        non_rom_roots: set[str] = set()
        for t in tokens:
            if any(mk in t for mk in _NON_ROMANTIC_WATCHLIST_MARKERS):
                root = t.split("（", 1)[0].split("(", 1)[0].strip()
                if root:
                    non_rom_roots.add(root)
        valid: list[str] = []
        for t in tokens:
            if any(mk in t for mk in _NON_ROMANTIC_WATCHLIST_MARKERS):
                continue
            root = t.split("（", 1)[0].split("(", 1)[0].strip()
            if root in non_rom_roots:
                continue
            if t not in valid:
                valid.append(t)
        if valid:
            effective.append({**pair, "non_mc_partners": "、".join(valid)})
    return effective


def derive_precise_verdict_badge(report: AuditReport) -> str:
    """根据实际命中的 S/A 雷点类型生成精准徽章，绝不对零走光作品误挂「含走光或微毒」。"""
    if "情报不足" in (report.verdict_badge or "") and not report.s_hits and not report.a_hits:
        return report.verdict_badge
    if report.s_hits:
        return report.verdict_badge if "🔴" in (report.verdict_badge or "") else "🔴 核爆死刑（踩中核心红线）"
    eff_watch = filter_effective_watchlist_pairs(report.watchlist_pairs)
    if not report.a_hits and not eff_watch:
        return "🟢 放心冲（纯爱零雷点）"
    real_a = [h for h in report.a_hits if not is_pure_taste_polarization_a05(h)]
    taste_a = [h for h in report.a_hits if is_pure_taste_polarization_a05(h)]
    if not real_a and not eff_watch and taste_a:
        return "🟢 纯爱无雷（仅题材压抑/口味提示）"
    # 按实际命中的 A 级细分精准拼装原因，彻底消灭“0 走光却写含走光”
    reasons: list[str] = []
    if any(h.rule_id == "A01_PEEPING_GROPING_FANSERVICE" for h in real_a):
        reasons.append("一档走光")
    if any(h.rule_id == "A02_DOUBLE_STANDARD_TSUNDERE" for h in real_a):
        reasons.append("态度双标")
    if any(h.rule_id == "A03_CANDIDATE_ENTANGLEMENT" for h in real_a) or eff_watch:
        reasons.append("男配纠缠")
    if any(h.rule_id == "A04_MISIDENTIFIED_LEWD_CHAT" for h in real_a):
        reasons.append("匿名误认")
    if any(h.rule_id == "A05_LATE_POLARIZATION_RISK" and any(k in h.spoiler_free_tag for k in ("女女", "百合")) for h in real_a):
        reasons.append("女女/百合向")
    if not reasons and real_a:
        reasons.append("轻度微毒")
    reason_str = " / ".join(reasons[:3])
    if len(real_a) >= 4:
        return f"🟡 谨慎入坑（多处{reason_str}）"
    return f"🟡 轻度预警（含{reason_str}）"


def analyze_report_visuals(report: AuditReport) -> ReportVisualMetrics:
    """确定性计算细粒度纯爱安全分（0~100）、6 大类雷点风险分与章节雷点时间轴。"""
    cat_buckets: dict[str, CategoryMetric] = {
        c.key: CategoryMetric(definition=c) for c in MINE_CATEGORIES
    }
    # B 级观察与非雷点冷拒绝不计入六维风险雷达！
    for hit in [*report.s_hits, *report.a_hits]:
        ck = classify_hit_category(hit)
        bucket = cat_buckets[ck]
        bucket.hits.append(hit)
        if hit.severity == "S":
            bucket.s_count += 1
        elif hit.severity == "A":
            bucket.a_count += 1
        if ck == "boundary":
            tier, _ = classify_boundary_tier(hit)
            bucket.max_boundary_tier = max(bucket.max_boundary_tier, tier)
        tag = hit.spoiler_free_tag.strip()
        if tag and tag not in bucket.spoiler_free_tags:
            bucket.spoiler_free_tags.append(tag)

    categories: list[CategoryMetric] = []
    for c in MINE_CATEGORIES:
        m = cat_buckets[c.key]
        if c.key == "boundary" and (m.s_count > 0 or m.a_count > 0):
            # 身体越界三档差异化计分：一档被动走光(26~52) < 二档肢体触碰(74~88) < 三档主动脱衣露出(92~100)
            if m.max_boundary_tier >= 3:
                m.risk_score = min(100, 92 + min(m.s_count + m.a_count - 1, 4) * 2)
            elif m.max_boundary_tier == 2 or m.s_count > 0:
                m.risk_score = min(88, 74 + min(m.s_count - 1, 4) * 3 + min(m.a_count, 3) * 1)
            else:
                m.risk_score = min(52, 26 + min(m.a_count - 1, 5) * 5)
        elif m.s_count > 0:
            m.risk_score = min(100, 76 + min(m.s_count - 1, 4) * 6 + min(m.a_count, 3) * 2)
        elif m.a_count > 0:
            taste_only = all(is_pure_taste_polarization_a05(h) for h in m.hits)
            if taste_only:
                m.risk_score = min(22, 12 + (m.a_count - 1) * 4)
            else:
                m.risk_score = min(68, 32 + min(m.a_count - 1, 6) * 6)
        else:
            m.risk_score = 0
        categories.append(m)

    # 判定是否为「情报不足」空检
    is_indeterminate = "情报不足" in report.verdict_badge
    s_n = len(report.s_hits)
    a_n = len(report.a_hits)
    eff_watch = filter_effective_watchlist_pairs(report.watchlist_pairs)
    _b_clean, b_obs = split_b_highlights_and_observed(report.b_hits)

    if is_indeterminate and s_n == 0 and a_n == 0:
        safety_score: int | None = None
        verdict_tone = "neutral"
    elif s_n > 0 or report.verdict == "RED":
        # 只要触发 S 级即压入 <=42 红色危险区，并按三档/NTR/接盘核爆 vs 二档越界细化梯度
        has_severe_s = any(
            h.rule_id in ("S01_NTR_CHEATING", "S06_MC_SIMP_OR_GIVE_AWAY", "S07_PROMISCUOUS_PAST_TAKEOVER")
            or (classify_hit_category(h) == "boundary" and classify_boundary_tier(h)[0] >= 3)
            for h in report.s_hits
        )
        base_s = 34 if has_severe_s else 40
        real_a_cnt = sum(1 for h in report.a_hits if not is_pure_taste_polarization_a05(h))
        raw = base_s - max(0, s_n - 1) * 6 - min(real_a_cnt, 8) * 1
        safety_score = max(5, min(42, raw))
        verdict_tone = "danger"
    else:
        # 0 条 S 级：从 98 分起按实际 A 级雷点类型精细扣分，彻底消除断崖跳水与题材误伤！
        penalty = 0
        a01_n = sum(1 for h in report.a_hits if h.rule_id == "A01_PEEPING_GROPING_FANSERVICE")
        a02_n = sum(1 for h in report.a_hits if h.rule_id == "A02_DOUBLE_STANDARD_TSUNDERE")
        a03_n = sum(1 for h in report.a_hits if h.rule_id == "A03_CANDIDATE_ENTANGLEMENT")
        a04_mc_n = sum(
            1
            for h in report.a_hits
            if h.rule_id == "A04_MISIDENTIFIED_LEWD_CHAT"
            and any(k in f"{h.spoiler_free_tag} {h.detail_summary} {h.extra_note}" for k in ("实为男主", "绝非接盘"))
        )
        a04_stranger_n = sum(1 for h in report.a_hits if h.rule_id == "A04_MISIDENTIFIED_LEWD_CHAT") - a04_mc_n
        yuri_n = sum(
            1
            for h in report.a_hits
            if h.rule_id == "A05_LATE_POLARIZATION_RISK" and any(k in h.spoiler_free_tag for k in ("女女", "百合"))
        )
        taste_n = sum(1 for h in report.a_hits if is_pure_taste_polarization_a05(h))
        other_a_n = max(0, a_n - a01_n - a02_n - a03_n - a04_mc_n - a04_stranger_n - yuri_n - taste_n)

        if a01_n:
            penalty += min(26, 10 + (a01_n - 1) * 4)
        if a02_n:
            penalty += min(28, 12 + (a02_n - 1) * 5)
        if a03_n:
            penalty += min(24, 10 + (a03_n - 1) * 4)
        if a04_mc_n:
            penalty += min(14, 6 + (a04_mc_n - 1) * 4)
        if a04_stranger_n:
            penalty += min(28, 14 + (a04_stranger_n - 1) * 5)
        if yuri_n:
            penalty += min(18, 5 + (yuri_n - 1) * 4)
        if taste_n:
            penalty += min(6, 4 + (taste_n - 1) * 2)
        if other_a_n:
            penalty += min(20, 8 + (other_a_n - 1) * 4)
        if eff_watch:
            penalty += min(9, len(eff_watch) * 3)
        frustration_b_n = sum(1 for h in b_obs if "憋屈" in f"{h.spoiler_free_tag} {h.extra_note}")
        if frustration_b_n:
            penalty += min(3, frustration_b_n)
        elif b_obs:
            penalty += 1

        real_a_total = a_n - taste_n
        if real_a_total == 0 and not eff_watch:
            safety_score = max(90, min(98, 98 - penalty))
            verdict_tone = "safe"
        else:
            safety_score = max(48, min(91, 98 - penalty))
            verdict_tone = "warn"

    timeline_points, max_ch, pattern = _extract_chapter_timeline(report)
    return ReportVisualMetrics(
        safety_score=safety_score,
        verdict_tone=verdict_tone,
        categories=categories,
        timeline_points=timeline_points,
        timeline_pattern=pattern,
        max_chapter=max_ch,
    )


_CHAPTER_RE = re.compile(r"(?:第\s*(\d{1,4})\s*[章话回卷集节]|(?:ch|ep|vol)\.?\s*(\d{1,4}))", re.IGNORECASE)


def _extract_chapter_timeline(report: AuditReport) -> tuple[list[ChapterMinePoint], int, str]:
    points: list[ChapterMinePoint] = []
    for hit in [*report.s_hits, *report.a_hits, *report.b_hits]:
        ref = hit.chapter_or_ref.strip()
        if not ref:
            continue
        m = _CHAPTER_RE.search(ref)
        if not m:
            continue
        ch_num = int(m.group(1) or m.group(2))
        if ch_num <= 0:
            continue
        ck = classify_hit_category(hit)
        points.append(
            ChapterMinePoint(
                chapter_num=ch_num,
                chapter_label=ref[:28],
                severity=hit.severity,
                category_label=get_category_def(ck).short_label,
                spoiler_free_tag=hit.spoiler_free_tag,
            )
        )

    if not points:
        return [], 0, ""

    points.sort(key=lambda p: (p.chapter_num, {"S": 0, "A": 1, "B": 2}.get(p.severity, 3)))
    max_ch = max(p.chapter_num for p in points)
    # 尝试从 scanned_scope_note 提取全本总章数（如 "全本共 616 章"）
    m_total = re.search(r"共\s*(\d{1,5})\s*章", report.scanned_scope_note)
    if m_total:
        max_ch = max(max_ch, int(m_total.group(1)))

    # 识别爆雷节奏模式（前期劝退 / 后期慢毒 / 全程高能 / 零星预警）
    sa_points = [p for p in points if p.severity in ("S", "A")]
    if not sa_points:
        pattern = "🛡️ 全程零 S/A 雷点"
    else:
        early = sum(1 for p in sa_points if p.chapter_num <= max(1, max_ch * 0.33))
        mid = sum(1 for p in sa_points if max_ch * 0.33 < p.chapter_num <= max_ch * 0.67)
        late = sum(1 for p in sa_points if p.chapter_num > max_ch * 0.67)
        s_early = sum(1 for p in sa_points if p.severity == "S" and p.chapter_num <= max(1, max_ch * 0.33))
        s_late = sum(1 for p in sa_points if p.severity == "S" and p.chapter_num > max_ch * 0.5)
        if s_early > 0 and late > 0 and early >= 2:
            pattern = "🔥 全程高能雷区（前中后期均有密集踩雷）"
        elif s_early == 0 and s_late > 0:
            pattern = "🐍 典型慢毒预警（前期伪装纯爱，中后期爆发 S 级雷点）"
        elif early > 0 and mid == 0 and late == 0:
            pattern = "⚡ 开局即爆雷（雷点集中于前 1/3 章节，可快速止损）"
        elif late > early + mid:
            pattern = "⚠️ 后期风评急转直下（高危雷点集中于中后段）"
        else:
            pattern = "📍 局部雷点分布（建议展开下方明细核对位置）"

    return points, max_ch, pattern


# ---------------------------------------------------------------------------
# 2. 男女主专属排雷图鉴 & 角色-雷点精准交叉定位引擎（兼容旧历史报告）
# ---------------------------------------------------------------------------

_HEROINE_RADAR_KEYS: tuple[tuple[str, str], ...] = (
    ("betrayal", "感情背叛"),
    ("boundary", "身体越界"),
    ("past_ex", "旧爱黑史"),
    ("drama_double", "双标党争"),
    ("meta_backstab", "场外反转"),
)


def _extract_chapter_num(ref: str) -> int | None:
    if not ref:
        return None
    m = _CHAPTER_RE.search(ref)
    if not m:
        return None
    num = int(m.group(1) or m.group(2))
    return num if num > 0 else None


def _collect_character_aliases(name: str, report: AuditReport) -> list[str]:
    aliases: list[str] = []
    if report.character_ledger and name in report.character_ledger.characters:
        rec = report.character_ledger.characters[name]
        aliases.extend(a.strip() for a in rec.aliases if a.strip() and a.strip() != name)
    return list(dict.fromkeys(aliases))


def _name_tokens(name: str, aliases: list[str]) -> list[str]:
    tokens = [name.strip(), *(a.strip() for a in aliases)]
    return [t for t in dict.fromkeys(tokens) if len(t) >= 2]


def _match_hits_for_heroine(
    name: str,
    aliases: list[str],
    all_hits: list[RuleHit],
) -> tuple[list[RuleHit], list[RuleHit], list[RuleHit]]:
    """精准把全书 S / A / B 雷点绑定到指定女性角色（支持多别名与联网风评正文匹配）。"""
    tokens = _name_tokens(name, aliases)
    s_list: list[RuleHit] = []
    a_list: list[RuleHit] = []
    b_list: list[RuleHit] = []
    if not tokens:
        return s_list, a_list, b_list

    for hit in all_hits:
        # S06 为男主侧龟男/送女雷点，归入男主图鉴，不重复记入女主个人雷点
        if hit.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY":
            continue
        fc = hit.female_char.strip()
        fc_parts = [p.strip() for p in re.split(r"[,，、/／&]+", fc) if p.strip()]
        matched = False
        if fc_parts and any(tok == p or tok in p or (len(p) >= 2 and p in tok) for tok in tokens for p in fc_parts):
            matched = True
        elif hit.source_track in ("track2_web", "blacklist"):
            blob = f"{hit.detail_summary} {hit.extra_note}"
            if any(tok in blob for tok in tokens):
                matched = True

        if not matched:
            continue
        if hit.severity == "S":
            s_list.append(hit)
        elif hit.severity == "A":
            a_list.append(hit)
        else:
            b_list.append(hit)
    return s_list, a_list, b_list


def _match_hits_for_protagonist(
    name: str,
    aliases: list[str],
    all_hits: list[RuleHit],
) -> tuple[list[RuleHit], list[RuleHit], list[RuleHit]]:
    """绑定男主侧专属雷点（S06 龟男/送女/回流及明确涉及男主观感的风评命中）。"""
    tokens = _name_tokens(name, aliases)
    mc_kw = ("龟男", "送女", "窝囊", "圣母", "原谅", "舔狗", "回头草", "接盘", "ntr幻想", "憋屈")
    s_list: list[RuleHit] = []
    a_list: list[RuleHit] = []
    b_list: list[RuleHit] = []

    for hit in all_hits:
        fc = hit.female_char.strip()
        blob = f"{hit.spoiler_free_tag} {hit.detail_summary}".lower()
        is_mc_hit = (
            hit.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY"
            or fc in ("男主", "主角", "男主角", name.strip())
            or (tokens and any(tok == fc for tok in tokens))
            or (
                hit.source_track in ("track2_web", "blacklist")
                and ("男主" in blob or any(tok.lower() in blob for tok in tokens))
                and any(k in blob for k in mc_kw)
            )
        )
        if not is_mc_hit:
            continue
        if hit.severity == "S":
            s_list.append(hit)
        elif hit.severity == "A":
            a_list.append(hit)
        else:
            b_list.append(hit)
    return s_list, a_list, b_list


def _extract_non_mc_links(hits: list[RuleHit], report: AuditReport, char_name: str) -> list[tuple[str, int, str]]:
    """汇总某角色关联的高危非男主男性/人外对象（自动过滤女性闺蜜与同后宫女主）。"""
    rank = {"S": 3, "A": 2, "B": 1}
    counts: dict[str, int] = {}
    max_sev: dict[str, str] = {}
    skip = {"", "无", "未知", "自己", "男主", "男主本人", "无（男主）", "无(男主)"}
    female_markers = ("女性", "闺蜜", "姐妹", "女同学", "女同事", "女生", "（女）", "(女)")

    known_female_names: set[str] = set()
    if report.summary_dossier:
        known_female_names.update(h.name.strip() for h in report.summary_dossier.heroines if h.name.strip())
    if report.character_ledger:
        for cname, rec in report.character_ledger.characters.items():
            if rec.entity_species_gender == "female_human" or rec.role_tier in ("core_heroine", "candidate_harem", "side_female"):
                known_female_names.add(cname.strip())

    def _is_female_entity(ent: str) -> bool:
        if any(mk in ent for mk in female_markers):
            return True
        if ent in known_female_names:
            return True
        return any(fn in ent for fn in known_female_names if len(fn) >= 2)

    for h in hits:
        if is_pure_love_highlight_hit(h):
            continue
        ent = h.non_mc_entity.strip()
        if ent in skip or "实为男主" in ent or "男主匿名" in ent or _is_female_entity(ent):
            continue
        counts[ent] = counts.get(ent, 0) + 1
        prev = max_sev.get(ent, "B")
        if rank.get(h.severity, 0) > rank.get(prev, 0):
            max_sev[ent] = h.severity

    # 补充账本中记录的密切非男主男性对象（排除明确标为“非暧昧/哥哥/父亲/导师”的无雷关系）
    if report.character_ledger and char_name in report.character_ledger.characters:
        for p in report.character_ledger.characters[char_name].close_non_mc_partners:
            p_clean = p.strip()
            if (
                p_clean
                and p_clean not in skip
                and not _is_female_entity(p_clean)
                and not any(mk in p_clean for mk in _NON_ROMANTIC_WATCHLIST_MARKERS)
                and p_clean not in counts
            ):
                counts[p_clean] = 1
                max_sev[p_clean] = "A"

    items = [(ent, cnt, max_sev[ent]) for ent, cnt in counts.items()]
    items.sort(key=lambda x: (-rank.get(x[2], 0), -x[1], x[0]))
    return items[:6]


def _extract_chapter_anchors(hits: list[RuleHit]) -> list[tuple[int | None, str, str, str]]:
    """提取角色专属章节/来源定位锚点列表（仅定位真实雷点与 B 级观察，静默忽略非雷点冷拒/反杀）。"""
    anchors: list[tuple[int | None, str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    rank = {"S": 0, "A": 1, "B": 2}

    for h in sorted(
        hits,
        key=lambda x: (
            rank.get(x.severity, 3),
            _extract_chapter_num(x.chapter_or_ref) or 999999,
        ),
    ):
        if is_pure_love_highlight_hit(h):
            continue
        ref = h.chapter_or_ref.strip()
        if not ref:
            continue
        ch_num = _extract_chapter_num(ref)
        short_ref = f"第{ch_num}章" if ch_num is not None else ref[:14]
        cat_short = get_category_def(classify_hit_category(h)).short_label
        dedup_key = (short_ref, h.severity)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        anchors.append((ch_num, short_ref, h.severity, cat_short))

    anchors.sort(key=lambda a: (rank.get(a[2], 3), a[0] is None, a[0] or 999999))
    return anchors


def _compute_heroine_radar(
    s_hits: list[RuleHit],
    a_hits: list[RuleHit],
    b_hits: list[RuleHit],
    red_flags: list[str],
) -> list[tuple[str, int]]:
    """计算每位女角色的 5 维雷点风险雷达分（0=完全干净, 100=核爆）。"""
    s_by_k: dict[str, int] = {}
    a_by_k: dict[str, int] = {}
    b_by_k: dict[str, int] = {}
    for h in s_hits:
        k = classify_hit_category(h)
        s_by_k[k] = s_by_k.get(k, 0) + 1
    for h in a_hits:
        k = classify_hit_category(h)
        a_by_k[k] = a_by_k.get(k, 0) + 1
    for h in b_hits:
        k = classify_hit_category(h)
        b_by_k[k] = b_by_k.get(k, 0) + 1

    # 对纯网评模式下未直接绑定 RuleHit 但 red_flags 里明确写出的雷点做语义补全（排除 B 级已化解/冷拒）
    rf_blob = " ".join(red_flags).lower()
    axes: list[tuple[str, int]] = []
    for key, label in _HEROINE_RADAR_KEYS:
        sc = s_by_k.get(key, 0)
        ac = a_by_k.get(key, 0)
        if key == "boundary" and (sc > 0 or ac > 0):
            b_hits_only = [h for h in [*s_hits, *a_hits] if classify_hit_category(h) == "boundary"]
            max_t = max((classify_boundary_tier(h)[0] for h in b_hits_only), default=1)
            if max_t >= 3:
                val = min(100, 92 + min(sc + ac - 1, 4) * 2)
            elif max_t == 2 or sc > 0:
                val = min(88, 74 + min(sc - 1, 4) * 3)
            else:
                val = min(52, 26 + min(ac - 1, 5) * 5)
        elif sc > 0:
            val = min(100, 78 + min(sc - 1, 3) * 7 + min(ac, 2) * 2)
        elif ac > 0:
            val = min(68, 34 + min(ac - 1, 5) * 6)
        else:
            val = 0
            cdef = get_category_def(key)
            if rf_blob and any(kw in rf_blob for kw in cdef.keywords):
                val = 62 if key in ("betrayal", "boundary", "past_ex") else 46
        axes.append((label, val))
    return axes


def _compute_protagonist_radar(
    mc: ProtagonistDossier,
    score: int,
    s_hits: list[RuleHit],
    report: AuditReport,
) -> list[tuple[str, int]]:
    """计算男主 5 维爽感观感雷达（越高越果断霸气不憋屈，越低越龟男憋屈）。"""
    text_pos = f"{mc.personality_and_agency} {' '.join(mc.strengths)}".lower()
    text_neg = f"{mc.personality_and_agency} {' '.join(mc.red_flags)}".lower()
    has_s06 = any(h.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY" for h in [*s_hits, *report.s_hits])

    action = 78 if any(k in text_pos for k in ("果断", "主动", "强势", "行动力", "干脆")) else 62
    if any(k in text_neg for k in ("软弱", "被动", "犹豫", "窝囊", "不敢")):
        action = min(action, 34)

    counter = 84 if any(k in text_pos for k in ("清算", "反杀", "打脸", "护短", "保护")) else 64
    if any(k in text_neg for k in ("圣母", "原谅", "隐忍", "无作为")):
        counter = min(counter, 26)

    anti_cuck = 86 if not has_s06 else 22
    if any(k in text_neg for k in ("龟男", "憋屈", "舔狗", "幻想", "忍让")):
        anti_cuck = min(anti_cuck, 25)

    control = 84 if not report.s_hits else max(28, 72 - len(report.s_hits) * 8)
    if any(k in text_neg for k in ("送女", "接盘", "放任", "脚踏两条船")):
        control = min(control, 22)

    stability = max(18, min(96, score))
    if any(k in text_neg for k in ("回头草", "毒草", "渣男", "摇摆")):
        stability = min(stability, 28)

    return [
        ("行动力", action),
        ("护短清算", counter),
        ("抗憋屈度", anti_cuck),
        ("排他掌控", control),
        ("感情稳度", stability),
    ]


def _derive_protagonist_card(mc: ProtagonistDossier, report: AuditReport, all_hits: list[RuleHit]) -> CharacterCardData:
    mc_aliases = _collect_character_aliases(mc.name or "男主", report)
    s_linked, a_linked, b_linked = _match_hits_for_protagonist(mc.name or "男主", mc_aliases, all_hits)
    has_s06 = bool(s_linked) or any(h.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY" for h in report.s_hits)
    rf_n = len(mc.red_flags)
    st_n = len(mc.strengths)

    if mc.reputation_score is not None:
        score = max(0, min(100, int(mc.reputation_score)))
    else:
        if has_s06:
            score = max(12, 35 - rf_n * 6)
        elif rf_n >= 2:
            score = max(25, 58 - rf_n * 10 + min(st_n, 2) * 5)
        elif rf_n == 1:
            score = 64 + min(st_n, 2) * 5
        elif st_n >= 2:
            score = 90
        elif st_n == 1:
            score = 82
        else:
            score = 72

    if score >= 80:
        label, tone = "💪 果断爽感", "safe"
    elif score >= 55:
        label, tone = "⚖️ 观感两极", "warn"
    else:
        label, tone = "🐢 龟男 / 槽点重灾", "danger"

    tags = list(mc.trait_tags[:4])
    if not tags:
        if has_s06:
            tags.append("龟男 / 送女预警")
        if st_n > 0:
            tags.append("行动力在线")
        if rf_n > 0 and not has_s06:
            tags.append("存在操作槽点")
        if not tags:
            tags.append("正常视角男主")

    summary = mc.reputation_summary.strip()
    if not summary:
        if mc.personality_and_agency.strip():
            summary = mc.personality_and_agency.strip()
        elif score >= 80:
            summary = "行动力较强、整体不憋屈，读者观感偏正面。"
        elif score <= 45:
            summary = "存在明显龟男/送女或观感硬伤，男主侧风评较差。"
        else:
            summary = "表现有优有劣，建议结合下方雷点与爽点自行权衡。"

    radar_axes = _compute_protagonist_radar(mc, score, s_linked, report)
    anchors = _extract_chapter_anchors([*s_linked, *a_linked, *b_linked])

    return CharacterCardData(
        name=mc.name or "男主",
        role_position="男主角（代入视角）",
        is_protagonist=True,
        rating_label=label,
        rating_tone=tone,
        score=score,
        reputation_summary=summary,
        trait_tags=tags,
        ending_or_agency=mc.personality_and_agency or "暂无详细性格描述",
        red_flags=mc.red_flags,
        highlights=mc.strengths,
        aliases=mc_aliases,
        linked_s_hits=s_linked,
        linked_a_hits=a_linked,
        linked_b_hits=b_linked,
        radar_axes=radar_axes,
        non_mc_links=[],
        chapter_anchors=anchors,
    )


def _derive_heroine_card(h: HeroineDossier, report: AuditReport, all_hits: list[RuleHit]) -> CharacterCardData:
    aliases = _collect_character_aliases(h.name, report)
    s_linked, a_linked, b_linked = _match_hits_for_heroine(h.name, aliases, all_hits)
    rating = h.exclusivity_rating
    rf_n = len(h.red_flags)
    hl_n = len(h.highlights)

    if h.reputation_score is not None:
        score = max(0, min(100, int(h.reputation_score)))
    else:
        if rating == "纯爱排他":
            score = max(86, min(98, 92 + min(hl_n, 2) * 3 - rf_n * 4))
        elif rating == "微毒需观察":
            score = max(52, min(78, 72 - rf_n * 7 + min(hl_n, 2) * 2))
        elif rating == "踩雷重灾区":
            score = max(8, min(38, 34 - max(rf_n, len(s_linked)) * 6))
        else:
            score = 60

    tone_map = {
        "纯爱排他": ("💎 纯爱排他", "safe"),
        "微毒需观察": ("⚠️ 微毒需观察", "warn"),
        "踩雷重灾区": ("💣 踩雷重灾区", "danger"),
        "信息不足": ("❓ 情报不足", "neutral"),
    }
    label, tone = tone_map.get(rating, ("❓ 情报不足", "neutral"))

    tags = list(h.trait_tags[:4])
    if not tags:
        if rating == "纯爱排他":
            tags = ["对男主排他", "零越界记录"]
        elif rating == "踩雷重灾区":
            tags = ["高危雷区", "排他性崩坏"]
        elif rating == "微毒需观察":
            tags = ["局部微毒", "需结合耐受度"]
        else:
            tags = ["信息待补全"]

    summary = h.reputation_summary.strip()
    if not summary:
        if rating == "纯爱排他":
            summary = f"对男主排他表现干净，未见第三方越界雷点（归宿：{h.ending_relationship or '待定'}）。"
        elif rating == "踩雷重灾区":
            first_rf = h.red_flags[0] if h.red_flags else "命中核心排雷红线"
            summary = f"核心雷点重灾区：{first_rf}"
        elif rating == "微毒需观察":
            first_rf = h.red_flags[0] if h.red_flags else "存在轻度微毒或争议片段"
            summary = f"整体需谨慎观察：{first_rf}"
        else:
            summary = "当前文本或社区风评中关于该角色的排雷证据仍有限。"

    radar_axes = _compute_heroine_radar(s_linked, a_linked, b_linked, h.red_flags)
    non_mc_links = _extract_non_mc_links([*s_linked, *a_linked], report, h.name)
    anchors = _extract_chapter_anchors([*s_linked, *a_linked, *b_linked])

    return CharacterCardData(
        name=h.name,
        role_position=h.role_position or "主要女角色",
        is_protagonist=False,
        rating_label=label,
        rating_tone=tone,
        score=score,
        reputation_summary=summary,
        trait_tags=tags,
        ending_or_agency=h.ending_relationship or "暂未明确",
        red_flags=h.red_flags,
        highlights=h.highlights,
        aliases=aliases,
        linked_s_hits=s_linked,
        linked_a_hits=a_linked,
        linked_b_hits=b_linked,
        radar_axes=radar_axes,
        non_mc_links=non_mc_links,
        chapter_anchors=anchors,
        relation_to_mc=(h.relation_to_mc or "").strip(),
    )


def build_character_cards_data(report: AuditReport) -> tuple[CharacterCardData | None, list[CharacterCardData]]:
    """构建男主 + 主要女主专属排雷图鉴列表（兼容无 summary_dossier 的报告自动从取证明细反推）。"""
    all_hits = [*report.s_hits, *report.a_hits, *report.b_hits]
    mc_card: CharacterCardData | None = None
    heroine_cards: list[CharacterCardData] = []
    known_names: set[str] = set()

    if report.summary_dossier is not None:
        dos = report.summary_dossier
        mc_card = _derive_protagonist_card(dos.protagonist, report, all_hits)
        known_names.add(mc_card.name)
        for h in dos.heroines:
            card = _derive_heroine_card(h, report, all_hits)
            heroine_cards.append(card)
            known_names.add(card.name)
            known_names.update(card.aliases)

    # 兜底自动补录：若某些高危女性角色出现在 S/A 命中明细中却未被 dossier 列出，自动生成图鉴卡防止漏定位！
    skip_chars = {"", "无", "未知", "男主", "主角", "男主角", "路人"}
    extra_chars: dict[str, list[RuleHit]] = {}
    for hit in [*report.s_hits, *report.a_hits]:
        fc = hit.female_char.strip()
        if not fc or fc in skip_chars or fc in known_names:
            continue
        if any(fc in kn or kn in fc for kn in known_names if len(kn) >= 2):
            continue
        extra_chars.setdefault(fc, []).append(hit)

    for cname, chits in list(extra_chars.items())[:4]:
        has_s = any(h.severity == "S" for h in chits)
        synth_h = HeroineDossier(
            name=cname,
            role_position="取证命中女角色",
            exclusivity_rating="踩雷重灾区" if has_s else "微毒需观察",
            red_flags=[h.detail_summary[:60] for h in chits[:3]],
            highlights=[],
            ending_relationship="见折叠区取证明细",
        )
        heroine_cards.append(_derive_heroine_card(synth_h, report, all_hits))

    # 洁净度高的排前面，踩雷重灾区排后面，方便一眼区分谁干净谁雷
    heroine_cards.sort(key=lambda c: (-c.score, -len(c.linked_s_hits), c.name))
    return mc_card, heroine_cards


# ---------------------------------------------------------------------------
# 3. SVG 图形生成器（安全仪表盘、6 维雷达图、章节雷点时间轴）
# ---------------------------------------------------------------------------

_TONE_COLORS = {
    "safe": ("#059669", "#ECFDF5", "#A7F3D0", "#065F46"),
    "warn": ("#D97706", "#FFFBEB", "#FDE68A", "#92400E"),
    "danger": ("#DC2626", "#FEF2F2", "#FECACA", "#991B1B"),
    "neutral": ("#64748B", "#F8FAFC", "#CBD5E1", "#334155"),
}


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


_SVG_BLOCK_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.IGNORECASE | re.DOTALL)
_VIEWBOX_RE = re.compile(r'viewBox\s*=\s*["\']\s*[\d.\-]+\s+[\d.\-]+\s+([\d.]+)\s+([\d.]+)\s*["\']', re.IGNORECASE)
_ATTR_STYLE_RE = re.compile(r'style\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
_ATTR_WIDTH_RE = re.compile(r'\bwidth\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_ATTR_HEIGHT_RE = re.compile(r'\bheight\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)


def embed_svgs_as_data_uri(html_str: str) -> str:
    """将内联 <svg>...</svg> 无损转为 Base64 data:image/svg+xml <img>。

    Streamlit 的 st.html() 前端默认启用 DOMPurify USE_PROFILES:{html:true}，
    会直接剥离内联 <svg> 标签；而 <img src="data:image/svg+xml;base64,...">
    可通过 DOMPurify 白名单并在浏览器中保持 100% 无限清晰矢量渲染。
    """
    if "<svg" not in html_str.lower():
        return html_str

    def _replace_svg(match: re.Match[str]) -> str:
        svg_raw = match.group(0)
        tag_end = svg_raw.find(">")
        if tag_end == -1:
            return svg_raw
        open_tag = svg_raw[: tag_end + 1]
        rest = svg_raw[tag_end + 1 :]

        vb_m = _VIEWBOX_RE.search(open_tag)
        vb_w = vb_m.group(1) if vb_m else None
        vb_h = vb_m.group(2) if vb_m else None

        style_m = _ATTR_STYLE_RE.search(open_tag)
        orig_style = style_m.group(1).strip() if style_m else ""
        width_m = _ATTR_WIDTH_RE.search(open_tag)
        orig_width = width_m.group(1).strip() if width_m else ""

        # 确保独立 SVG 文档带明确的数值宽高与 xmlns，避免浏览器按 300x150 默认尺寸渲染
        svg_open = open_tag
        if "xmlns=" not in svg_open.lower():
            svg_open = svg_open[:-1] + ' xmlns="http://www.w3.org/2000/svg">'
        if vb_w and vb_h:
            if width_m and "%" in orig_width:
                svg_open = _ATTR_WIDTH_RE.sub(f'width="{vb_w}"', svg_open, count=1)
            elif not width_m:
                svg_open = svg_open[:-1] + f' width="{vb_w}">'
            if not _ATTR_HEIGHT_RE.search(svg_open):
                svg_open = svg_open[:-1] + f' height="{vb_h}">'

        clean_svg = svg_open + rest
        b64 = base64.b64encode(clean_svg.encode("utf-8")).decode("ascii")

        # 构造外层 <img> 响应式样式
        style_parts: list[str] = []
        if orig_style:
            style_parts.append(orig_style.rstrip(";"))
        if orig_width:
            if orig_width.endswith("%") or orig_width.endswith("px"):
                style_parts.append(f"width:{orig_width}")
            elif orig_width.isdigit():
                style_parts.append(f"width:{orig_width}px")
        elif vb_w:
            style_parts.append(f"width:100%;max-width:{vb_w}px")
        style_parts.append("height:auto")
        if "display:" not in orig_style:
            style_parts.append("display:block")
        img_style = ";".join(p for p in style_parts if p)
        return f'<img src="data:image/svg+xml;base64,{b64}" alt="chart" style="{img_style}"/>'

    return _SVG_BLOCK_RE.sub(_replace_svg, html_str)


def build_safety_gauge_svg(score: int | None, tone: str) -> str:
    """生成 116×116 环形安全指数 SVG 仪表盘。"""
    accent, bg_soft, _, text_dark = _TONE_COLORS.get(tone, _TONE_COLORS["neutral"])
    r = 44
    circ = 2 * math.pi * r
    if score is None:
        dash_offset = circ * 0.75
        label_main = "?"
        label_sub = "情报不足"
    else:
        pct = max(0.0, min(100.0, float(score))) / 100.0
        dash_offset = circ * (1.0 - pct)
        label_main = str(score)
        label_sub = "安全指数"

    return (
        f'<svg viewBox="0 0 116 116" width="116" height="116" xmlns="http://www.w3.org/2000/svg">'
        f'<circle cx="58" cy="58" r="52" fill="{bg_soft}"/>'
        f'<circle cx="58" cy="58" r="{r}" fill="none" stroke="#E2E8F0" stroke-width="9"/>'
        f'<circle cx="58" cy="58" r="{r}" fill="none" stroke="{accent}" stroke-width="9" '
        f'stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="{dash_offset:.2f}" '
        f'transform="rotate(-90 58 58)"/>'
        f'<text x="58" y="56" text-anchor="middle" font-size="28" font-weight="800" fill="{text_dark}" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{label_main}</text>'
        f'<text x="58" y="76" text-anchor="middle" font-size="11" font-weight="600" fill="#64748B" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{label_sub}</text>'
        f"</svg>"
    )


def build_radar_svg(categories: list[CategoryMetric], tone: str) -> str:
    """生成 6 维雷点风险六边形 SVG 雷达图（严格零剧透）。"""
    accent, _, _, _ = _TONE_COLORS.get(tone, _TONE_COLORS["neutral"])
    if all(c.risk_score == 0 for c in categories):
        accent = "#059669"

    cx, cy = 195.0, 155.0
    max_r = 98.0
    n = len(categories)

    def _pt(idx: int, ratio: float) -> tuple[float, float]:
        ang = -math.pi / 2 + (2 * math.pi * idx / n)
        return cx + max_r * ratio * math.cos(ang), cy + max_r * ratio * math.sin(ang)

    parts: list[str] = [
        '<svg viewBox="0 0 390 310" width="100%" style="max-width:390px;display:block;margin:0 auto;" xmlns="http://www.w3.org/2000/svg">'
    ]

    # 同心六边形网格环
    for ring in (0.25, 0.5, 0.75, 1.0):
        pts = " ".join(f"{_pt(i, ring)[0]:.1f},{_pt(i, ring)[1]:.1f}" for i in range(n))
        fill = "#F8FAFC" if ring == 1.0 else "none"
        stroke = "#CBD5E1" if ring == 1.0 else "#E2E8F0"
        parts.append(f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1"/>')

    # 辐射轴线
    for i in range(n):
        x2, y2 = _pt(i, 1.0)
        parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#E2E8F0" stroke-width="1"/>')

    # 风险多边形（0 分时绘制极小安全中心点，避免雷达图完全空白）
    poly_pts: list[tuple[float, float]] = []
    for i, c in enumerate(categories):
        ratio = max(0.08, c.risk_score / 100.0) if c.risk_score > 0 else 0.05
        poly_pts.append(_pt(i, ratio))
    poly_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in poly_pts)
    parts.append(
        f'<polygon points="{poly_str}" fill="{accent}" fill-opacity="0.22" '
        f'stroke="{accent}" stroke-width="2.4" stroke-linejoin="round"/>'
    )

    # 顶点圆点与轴标签
    for i, c in enumerate(categories):
        vx, vy = poly_pts[i]
        dot_color = "#DC2626" if c.s_count > 0 else ("#D97706" if c.a_count > 0 else ("#3B82F6" if c.b_count > 0 else "#10B981"))
        parts.append(f'<circle cx="{vx:.1f}" cy="{vy:.1f}" r="4.2" fill="{dot_color}" stroke="#FFFFFF" stroke-width="1.5"/>')

        lx, ly = _pt(i, 1.24)
        if i == 0:
            anchor, dy = "middle", -2
        elif i == 3:
            anchor, dy = "middle", 12
        elif i in (1, 2):
            anchor, dy = "start", 4
            lx -= 4
        else:
            anchor, dy = "end", 4
            lx += 4

        short_lbl = _esc(c.definition.short_label)
        badge_txt = f" ({c.risk_score})" if c.risk_score > 0 else ""
        lbl_color = "#991B1B" if c.s_count > 0 else ("#92400E" if c.a_count > 0 else "#334155")
        parts.append(
            f'<text x="{lx:.1f}" y="{ly + dy:.1f}" text-anchor="{anchor}" font-size="12" '
            f'font-weight="700" fill="{lbl_color}" font-family="Microsoft YaHei, PingFang SC, sans-serif">'
            f"{short_lbl}{badge_txt}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


def build_chapter_timeline_svg(metrics: ReportVisualMetrics) -> str:
    """生成章节雷点分布时间轴 SVG（直观分辨开局劝退 vs 后期慢毒）。"""
    if not metrics.timeline_points or metrics.max_chapter <= 0:
        return ""

    w, h = 760.0, 188.0
    pad_l, pad_r, pad_t, pad_b = 42.0, 26.0, 38.0, 36.0
    plot_w = w - pad_l - pad_r
    base_y = h - pad_b
    max_ch = max(1, metrics.max_chapter)

    # 按章节聚合避免点重叠
    by_ch: dict[int, list[ChapterMinePoint]] = {}
    for p in metrics.timeline_points:
        by_ch.setdefault(p.chapter_num, []).append(p)

    z1 = pad_l + plot_w / 3.0
    z2 = pad_l + plot_w * 2.0 / 3.0

    parts: list[str] = [
        f'<svg viewBox="0 0 {int(w)} {int(h)}" width="100%" style="display:block;" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{int(w)}" height="{int(h)}" rx="12" fill="#FFFFFF" stroke="#E2E8F0"/>',
        # 三段背景分区
        f'<rect x="{pad_l:.1f}" y="{pad_t:.1f}" width="{plot_w / 3.0:.1f}" height="{base_y - pad_t:.1f}" fill="#F8FAFC"/>',
        f'<rect x="{z1:.1f}" y="{pad_t:.1f}" width="{plot_w / 3.0:.1f}" height="{base_y - pad_t:.1f}" fill="#F1F5F9"/>',
        f'<rect x="{z2:.1f}" y="{pad_t:.1f}" width="{plot_w / 3.0:.1f}" height="{base_y - pad_t:.1f}" fill="#F8FAFC"/>',
        # 标题与节奏标签
        f'<text x="{pad_l:.1f}" y="23" font-size="12.5" font-weight="700" fill="#0F172A" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">雷点章节分布时间轴（共标注 {len(metrics.timeline_points)} 处章节落点）</text>',
        f'<text x="{w - pad_r:.1f}" y="23" text-anchor="end" font-size="11.5" font-weight="600" fill="#475569" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(metrics.timeline_pattern)}</text>',
        # 分区文字
        f'<text x="{pad_l + plot_w / 6.0:.1f}" y="{pad_t + 15:.1f}" text-anchor="middle" font-size="10.5" fill="#94A3B8" font-family="Microsoft YaHei, sans-serif">前期（1 ~ {int(max_ch/3)}章）</text>',
        f'<text x="{z1 + plot_w / 6.0:.1f}" y="{pad_t + 15:.1f}" text-anchor="middle" font-size="10.5" fill="#94A3B8" font-family="Microsoft YaHei, sans-serif">中期</text>',
        f'<text x="{z2 + plot_w / 6.0:.1f}" y="{pad_t + 15:.1f}" text-anchor="middle" font-size="10.5" fill="#94A3B8" font-family="Microsoft YaHei, sans-serif">后期（至第 {max_ch} 章）</text>',
        # 基准横轴
        f'<line x1="{pad_l:.1f}" y1="{base_y:.1f}" x2="{w - pad_r:.1f}" y2="{base_y:.1f}" stroke="#CBD5E1" stroke-width="1.5"/>',
    ]

    sev_height = {"S": 78.0, "A": 52.0, "B": 28.0}
    sev_color = {"S": "#DC2626", "A": "#D97706", "B": "#3B82F6"}

    for ch, pts in sorted(by_ch.items()):
        x = pad_l + (min(ch, max_ch) / max_ch) * plot_w
        # 以最高危等级决定该章节柱高度与主色
        top_sev = "S" if any(p.severity == "S" for p in pts) else ("A" if any(p.severity == "A" for p in pts) else "B")
        bar_h = sev_height[top_sev] + min(len(pts) - 1, 3) * 5.0
        y_top = max(pad_t + 20.0, base_y - bar_h)
        color = sev_color[top_sev]
        tip = _esc(f"第{ch}章 · " + " / ".join(f"[{p.severity}]{p.spoiler_free_tag}" for p in pts[:3]))
        parts.append(
            f'<g><title>{tip}</title>'
            f'<line x1="{x:.1f}" y1="{base_y:.1f}" x2="{x:.1f}" y2="{y_top:.1f}" stroke="{color}" stroke-width="2.4" stroke-opacity="0.82"/>'
            f'<circle cx="{x:.1f}" cy="{y_top:.1f}" r="{4.8 if top_sev == "S" else 3.8}" fill="{color}" stroke="#FFFFFF" stroke-width="1.2"/>'
            f"</g>"
        )

    # X 轴刻度
    for frac, txt in ((0.0, "第1章"), (0.25, f"第{max(1, int(max_ch*0.25))}章"), (0.5, f"第{max(1, int(max_ch*0.5))}章"), (0.75, f"第{max(1, int(max_ch*0.75))}章"), (1.0, f"第{max_ch}章")):
        tx = pad_l + plot_w * frac
        parts.append(
            f'<text x="{tx:.1f}" y="{h - 14:.1f}" text-anchor="middle" font-size="10.5" fill="#64748B" '
            f'font-family="Microsoft YaHei, sans-serif">{txt}</text>'
        )

    # 图例
    parts.append(
        f'<circle cx="{pad_l + 6:.1f}" cy="{h - 4:.1f}" r="3.5" fill="#DC2626"/>'
        f'<text x="{pad_l + 14:.1f}" y="{h - 1:.1f}" font-size="10" fill="#64748B" font-family="Microsoft YaHei, sans-serif">S 级红线</text>'
        f'<circle cx="{pad_l + 72:.1f}" cy="{h - 4:.1f}" r="3.5" fill="#D97706"/>'
        f'<text x="{pad_l + 80:.1f}" y="{h - 1:.1f}" font-size="10" fill="#64748B" font-family="Microsoft YaHei, sans-serif">A 级微毒</text>'
        f'<circle cx="{pad_l + 138:.1f}" cy="{h - 4:.1f}" r="3.5" fill="#3B82F6"/>'
        f'<text x="{pad_l + 146:.1f}" y="{h - 1:.1f}" font-size="10" fill="#64748B" font-family="Microsoft YaHei, sans-serif">B 级隔离</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def build_character_mini_radar_svg(card: CharacterCardData, size_width: int = 196) -> str:
    """生成角色专属 5 维迷你雷达 SVG（女主展示 5 维雷点风险，男主展示 5 维爽感观感）。"""
    axes = card.radar_axes
    if not axes:
        return ""

    accent, _, _, _ = _TONE_COLORS.get(card.rating_tone, _TONE_COLORS["neutral"])
    if card.is_protagonist:
        poly_color = "#2563EB" if card.score >= 70 else ("#D97706" if card.score >= 48 else "#DC2626")
        subtitle = "男主 5 维爽感雷达"
    else:
        all_zero = all(v == 0 for _, v in axes)
        poly_color = "#059669" if all_zero else accent
        subtitle = "女主 5 维雷点雷达"

    cx, cy = 128.0, 114.0
    max_r = 52.0
    n = len(axes)

    def _pt(idx: int, ratio: float) -> tuple[float, float]:
        ang = -math.pi / 2 + (2 * math.pi * idx / n)
        return cx + max_r * ratio * math.cos(ang), cy + max_r * ratio * math.sin(ang)

    parts: list[str] = [
        f'<svg viewBox="0 0 256 212" width="{size_width}" height="{int(round(size_width * 212 / 256))}" style="display:block;margin:0 auto;flex-shrink:0;" xmlns="http://www.w3.org/2000/svg">',
        f'<text x="128" y="15" text-anchor="middle" font-size="10.5" font-weight="700" fill="#64748B" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{subtitle}</text>',
    ]

    for ring in (0.33, 0.66, 1.0):
        pts = " ".join(f"{_pt(i, ring)[0]:.1f},{_pt(i, ring)[1]:.1f}" for i in range(n))
        fill = "#F8FAFC" if ring == 1.0 else "none"
        stroke = "#CBD5E1" if ring == 1.0 else "#E2E8F0"
        parts.append(f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1"/>')
    for i in range(n):
        x2, y2 = _pt(i, 1.0)
        parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#E2E8F0" stroke-width="1"/>')

    poly_pts: list[tuple[float, float]] = []
    for i, (_lbl, val) in enumerate(axes):
        ratio = max(0.10, val / 100.0) if val > 0 else 0.06
        poly_pts.append(_pt(i, ratio))
    poly_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in poly_pts)
    parts.append(
        f'<polygon points="{poly_str}" fill="{poly_color}" fill-opacity="0.24" '
        f'stroke="{poly_color}" stroke-width="2" stroke-linejoin="round"/>'
    )

    for i, (lbl, val) in enumerate(axes):
        vx, vy = poly_pts[i]
        if card.is_protagonist:
            d_clr = "#059669" if val >= 75 else ("#D97706" if val >= 48 else "#DC2626")
            t_clr = "#334155" if val >= 48 else "#991B1B"
        else:
            d_clr = "#DC2626" if val >= 70 else ("#D97706" if val >= 30 else ("#3B82F6" if val > 0 else "#10B981"))
            t_clr = "#991B1B" if val >= 70 else ("#92400E" if val >= 30 else "#475569")
        parts.append(f'<circle cx="{vx:.1f}" cy="{vy:.1f}" r="3.4" fill="{d_clr}" stroke="#FFFFFF" stroke-width="1.2"/>')

        lx, ly = _pt(i, 1.30)
        if i == 0:
            anchor, dy = "middle", -6
        elif i == 1:
            anchor, dy = "start", 4
            lx -= 4
        elif i == 2:
            anchor, dy = "start", 8
            lx -= 8
        elif i == 3:
            anchor, dy = "end", 8
            lx += 8
        else:
            anchor, dy = "end", 4
            lx += 4
        val_txt = f"{val}" if (card.is_protagonist or val > 0) else ""
        label_full = f"{_esc(lbl)}({val_txt})" if val_txt else _esc(lbl)
        parts.append(
            f'<text x="{lx:.1f}" y="{ly + dy:.1f}" text-anchor="{anchor}" font-size="10.2" font-weight="700" '
            f'fill="{t_clr}" font-family="Microsoft YaHei, PingFang SC, sans-serif">{label_full}</text>'
        )

    if not card.is_protagonist and all(v == 0 for _, v in axes):
        parts.append(
            '<rect x="96" y="103" width="64" height="20" rx="10" fill="#ECFDF5" stroke="#A7F3D0"/>'
            '<text x="128" y="117" text-anchor="middle" font-size="10" font-weight="800" fill="#047857" '
            'font-family="Microsoft YaHei, PingFang SC, sans-serif">零雷点</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def build_character_timeline_svg(card: CharacterCardData, max_chapter: int) -> str:
    """生成单个角色专属的章节雷点定位时间轴 SVG。"""
    pts: list[ChapterMinePoint] = []
    for h in [*card.linked_s_hits, *card.linked_a_hits, *card.linked_b_hits]:
        ch = _extract_chapter_num(h.chapter_or_ref)
        if ch is None:
            continue
        pts.append(
            ChapterMinePoint(
                chapter_num=ch,
                chapter_label=h.chapter_or_ref[:26],
                severity=h.severity,
                category_label=get_category_def(classify_hit_category(h)).short_label,
                spoiler_free_tag=h.spoiler_free_tag,
            )
        )
    if not pts:
        return ""
    effective_max = max(max_chapter, max(p.chapter_num for p in pts))
    temp_metrics = ReportVisualMetrics(
        safety_score=card.score,
        verdict_tone=card.rating_tone,
        categories=[],
        timeline_points=pts,
        timeline_pattern=f"{card.name} 专属定位（S×{len(card.linked_s_hits)} · A×{len(card.linked_a_hits)} · B×{len(card.linked_b_hits)}）",
        max_chapter=effective_max,
    )
    return build_chapter_timeline_svg(temp_metrics)


def _char_monogram(name: str) -> str:
    """提取角色圆章内的 1~2 字精炼标识（兼容中文名与外文名）。"""
    clean = re.sub(r"[\s·・()（）【】\[\]]+", "", (name or "").strip())
    if not clean:
        return "?"
    if len(clean) <= 2:
        return clean
    # 若含中文，优先取后 2 字（通常为名）；若纯字母取前 2 字母大写
    if any("\u4e00" <= ch <= "\u9fff" for ch in clean):
        return clean[-2:]
    return clean[:2].upper()


def _shorten_label(text: str, max_len: int = 7) -> str:
    s = (text or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


def build_character_relation_graph_svg(report: AuditReport) -> str:
    """生成有机星轨圆章 + 贝塞尔曲线 SVG 人物关系图谱（纯本地 Python 矢量计算，不依赖模型画图）。"""
    mc_card, heroine_cards = build_character_cards_data(report)
    if not heroine_cards:
        return ""

    # 优先展示最核心的最多 6 位女角色（核心 S 级重灾女主 + 纯爱高分女主必须全部保留，避免次要配角挤掉真女主）
    if len(heroine_cards) > 6:
        s_heavy = sorted(
            [c for c in heroine_cards if c.linked_s_hits or c.rating_tone == "danger"],
            key=lambda c: (-len(c.linked_s_hits), -len(c.non_mc_links), c.score, c.name),
        )
        pure_core = sorted(
            [c for c in heroine_cards if c not in s_heavy and (c.rating_tone == "safe" or "核心" in c.role_position or "正宫" in c.role_position)],
            key=lambda c: (-c.score, c.name),
        )
        rest = sorted(
            [c for c in heroine_cards if c not in s_heavy and c not in pure_core],
            key=lambda c: (-len(c.linked_a_hits), -len(c.non_mc_links), -c.score, c.name),
        )
        picked_h: list[CharacterCardData] = []
        for group, quota in ((s_heavy, 4), (pure_core, 2), (rest, 6)):
            for c in group[:quota]:
                if c not in picked_h and len(picked_h) < 6:
                    picked_h.append(c)
        for c in [*s_heavy, *pure_core, *rest]:
            if c not in picked_h and len(picked_h) < 6:
                picked_h.append(c)
    else:
        picked_h = list(heroine_cards)

    mc_name = mc_card.name if mc_card else "男主"
    mc_score = mc_card.score if mc_card else 72
    mc_accent = "#2563EB" if mc_score >= 70 else ("#D97706" if mc_score >= 48 else "#DC2626")
    mc_soft = "#EFF6FF" if mc_score >= 70 else ("#FFFBEB" if mc_score >= 48 else "#FEF2F2")

    w, h = 840.0, 512.0
    cx, cy = 420.0, 246.0
    rx_h, ry_h = 190.0, 126.0

    # 为不同女主数量定制最舒展的星轨角度（左右与斜角空间充裕，给外环非男主卫星留足呼吸感）
    k = len(picked_h)
    angle_presets: dict[int, list[float]] = {
        1: [-0.08],
        2: [math.pi - 0.12, 0.12],
        3: [-math.pi * 0.50, math.pi * 0.16, math.pi * 0.84],
        4: [-math.pi * 0.78, -math.pi * 0.22, math.pi * 0.22, math.pi * 0.78],
        5: [-math.pi * 0.50, -math.pi * 0.14, math.pi * 0.24, math.pi * 0.76, math.pi * 1.14],
        6: [-math.pi * 0.78, -math.pi * 0.22, 0.04, math.pi * 0.26, math.pi * 0.74, math.pi - 0.04],
    }
    h_angles = angle_presets.get(k, [-math.pi / 2 + (2 * math.pi * i / k) for i in range(k)])

    # 将无第三方纠缠的女主优先排到靠顶部的槽位，有高危第三方的女主排到左右/斜角充裕槽位
    if k in (3, 5):
        no_rival = [c for c in picked_h if not c.non_mc_links]
        has_rival = [c for c in picked_h if c.non_mc_links]
        # 角度 0 是正上方 -pi/2，尽量放无第三方的女主
        if no_rival:
            picked_h = [no_rival[0], *has_rival, *no_rival[1:]]

    h_nodes: list[dict[str, Any]] = []
    for i, card in enumerate(picked_h):
        ang = h_angles[i]
        hx = cx + rx_h * math.cos(ang)
        hy = cy + ry_h * math.sin(ang)
        rel_txt = card.relation_to_mc or card.role_position or "主要女主"
        rel_txt = re.split(r"[（(/·]", rel_txt.replace("（代入视角）", ""))[0].strip() or "主要女主"
        h_nodes.append(
            {
                "idx": i,
                "card": card,
                "x": hx,
                "y": hy,
                "angle": ang,
                "rel": _shorten_label(rel_txt, 6),
            }
        )

    # 汇总外环非男主高危对象（合并括号别名注释如 "吉见（青梅竹马）" -> "吉见"，最多 6 个去重卫星）
    rival_map: dict[str, dict[str, Any]] = {}
    for hn in h_nodes:
        card: CharacterCardData = hn["card"]
        for ent, cnt, sev in card.non_mc_links:
            clean_ent = re.sub(r"[（(].*$", "", ent).strip() or ent.strip()
            item = rival_map.setdefault(
                clean_ent,
                {"name": clean_ent, "links_by_h": {}, "max_sev": "B", "total_cnt": 0},
            )
            prev_cnt, prev_sev = item["links_by_h"].get(hn["idx"], (0, "B"))
            best_sev = "S" if (sev == "S" or prev_sev == "S") else ("A" if (sev == "A" or prev_sev == "A") else "B")
            item["links_by_h"][hn["idx"]] = (prev_cnt + cnt, best_sev)
            item["total_cnt"] += cnt
            if sev == "S" or (sev == "A" and item["max_sev"] != "S"):
                item["max_sev"] = sev

    for rv in rival_map.values():
        rv["links"] = [(hi, c_n, s_v) for hi, (c_n, s_v) in rv["links_by_h"].items()]

    sev_ord = {"S": 0, "A": 1, "B": 2}
    rivals_sorted = sorted(
        rival_map.values(),
        key=lambda r: (sev_ord.get(r["max_sev"], 3), -r["total_cnt"], r["name"]),
    )[:6]

    # 按关联女主外侧方向放置非男主卫星节点；若接近顶/底边界则优雅向左右斜外侧偏转，避免压到女主
    per_h_count: dict[int, int] = {}
    for rv in rivals_sorted:
        first_hi = rv["links"][0][0]
        per_h_count[first_hi] = per_h_count.get(first_hi, 0) + 1
    per_h_seen: dict[int, int] = {}

    r_nodes: list[dict[str, Any]] = []
    for idx_rv, rv in enumerate(rivals_sorted):
        linked_idxs = [li for li, _, _ in rv["links"]]
        sin_s = sum(math.sin(h_nodes[li]["angle"]) for li in linked_idxs)
        cos_s = sum(math.cos(h_nodes[li]["angle"]) for li in linked_idxs)
        base_ang = math.atan2(sin_s, cos_s)

        primary_hi = linked_idxs[0]
        sib_total = per_h_count.get(primary_hi, 1)
        sib_pos = per_h_seen.get(primary_hi, 0)
        per_h_seen[primary_hi] = sib_pos + 1
        fan_offset = (sib_pos - (sib_total - 1) / 2.0) * 0.48 if sib_total > 1 else 0.0
        ang = base_ang + fan_offset

        anchor_x = sum(h_nodes[li]["x"] for li in linked_idxs) / len(linked_idxs)
        anchor_y = sum(h_nodes[li]["y"] for li in linked_idxs) / len(linked_idxs)
        raw_x = anchor_x + 150.0 * math.cos(ang)
        raw_y = anchor_y + 122.0 * math.sin(ang)

        # 若向正上方/正下方超出画布，改为向左右外侧舒展，确保和女主拉开充裕距离
        if raw_y < 64.0:
            side = 1.0 if (anchor_x >= cx or (abs(anchor_x - cx) < 10 and idx_rv % 2 == 0)) else -1.0
            raw_x = anchor_x + side * 142.0
            raw_y = max(62.0, anchor_y - 36.0)
        elif raw_y > h - 86.0:
            side = 1.0 if (anchor_x >= cx or (abs(anchor_x - cx) < 10 and idx_rv % 2 == 0)) else -1.0
            raw_x = anchor_x + side * 138.0
            raw_y = min(h - 86.0, anchor_y + 38.0)

        rx = max(72.0, min(w - 72.0, raw_x))
        ry = max(58.0, min(h - 84.0, raw_y))
        r_nodes.append(
            {
                "name": rv["name"],
                "links": rv["links"],
                "max_sev": rv["max_sev"],
                "total_cnt": rv["total_cnt"],
                "x": rx,
                "y": ry,
            }
        )

    # 确定性排斥算法（含边界切向滑移）：确保外环卫星互不重叠、绝不压住任何女主或中心男主
    for _ in range(40):
        for i, rn in enumerate(r_nodes):
            fx, fy = 0.0, 0.0
            for j, other in enumerate(r_nodes):
                if i == j:
                    continue
                dx, dy = rn["x"] - other["x"], rn["y"] - other["y"]
                dist = math.hypot(dx, dy) or 1.0
                if dist < 106.0:
                    push = (106.0 - dist) * 0.45
                    fx += (dx / dist) * push
                    fy += (dy / dist) * push
            for hn in h_nodes:
                dx, dy = rn["x"] - hn["x"], rn["y"] - hn["y"]
                dist = math.hypot(dx, dy) or 1.0
                if dist < 118.0:
                    push = (118.0 - dist) * 0.55
                    # 若上下碰壁，转为水平切向滑移脱离女主
                    if (rn["y"] <= 62.0 and dy < 0) or (rn["y"] >= h - 88.0 and dy > 0):
                        side = 1.0 if dx >= 0 else -1.0
                        fx += side * push * 1.25
                    else:
                        fx += (dx / dist) * push
                        fy += (dy / dist) * push
            dx, dy = rn["x"] - cx, rn["y"] - cy
            # 强制外环卫星保持在女主椭圆环外侧，绝不钻入男主与女主之间的内环区域
            ellip_r = math.hypot(dx / (rx_h + 72.0), dy / (ry_h + 62.0)) or 0.01
            if ellip_r < 1.0:
                out_ang = math.atan2(dy, dx) if math.hypot(dx, dy) > 1.0 else -math.pi * 0.85
                push_e = (1.0 - ellip_r) * 95.0
                fx += math.cos(out_ang) * push_e
                fy += math.sin(out_ang) * push_e
            rn["x"] = max(68.0, min(w - 68.0, rn["x"] + fx * 0.48))
            rn["y"] = max(58.0, min(h - 84.0, rn["y"] + fy * 0.48))

    def _curved_arc(
        x1: float,
        y1: float,
        r1: float,
        x2: float,
        y2: float,
        r2: float,
        bend: float,
        label_t: float = 0.50,
    ) -> tuple[str, float, float]:
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy) or 1.0
        ux, uy = dx / dist, dy / dist
        sx, sy = x1 + ux * r1, y1 + uy * r1
        ex, ey = x2 - ux * r2, y2 - uy * r2
        nx, ny = -uy, ux
        mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
        qx, qy = mx + nx * bend, my + ny * bend
        omt = 1.0 - label_t
        bx = omt * omt * sx + 2.0 * omt * label_t * qx + label_t * label_t * ex
        by = omt * omt * sy + 2.0 * omt * label_t * qy + label_t * label_t * ey
        return f"M {sx:.1f},{sy:.1f} Q {qx:.1f},{qy:.1f} {ex:.1f},{ey:.1f}", bx, by

    def _pill_width(text: str, char_px: float = 10.5, pad: float = 14.0) -> float:
        w_est = sum(char_px if ord(ch) > 127 else char_px * 0.62 for ch in text)
        return max(34.0, w_est + pad)

    parts: list[str] = [
        f'<svg viewBox="0 0 {int(w)} {int(h)}" width="100%" style="display:block;max-width:860px;margin:0 auto;" xmlns="http://www.w3.org/2000/svg">',
        "<defs>",
        '<radialGradient id="wm-bg-glow" cx="50%" cy="48%" r="62%">'
        '<stop offset="0%" stop-color="#EEF2FF" stop-opacity="0.72"/>'
        '<stop offset="58%" stop-color="#F8FAFC" stop-opacity="0.92"/>'
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="1"/>'
        "</radialGradient>",
        '<filter id="wm-shadow" x="-25%" y="-25%" width="150%" height="150%">'
        '<feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#0F172A" flood-opacity="0.10"/>'
        "</filter>",
        '<marker id="wm-arr-s" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
        '<path d="M 1 1 L 9 5 L 1 9 z" fill="#DC2626"/></marker>',
        '<marker id="wm-arr-a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
        '<path d="M 1 1 L 9 5 L 1 9 z" fill="#D97706"/></marker>',
        "</defs>",
        # 柔光卡片底板与星轨参考椭圆环
        f'<rect x="2" y="2" width="{int(w)-4}" height="{int(h)-4}" rx="16" fill="url(#wm-bg-glow)" stroke="#E2E8F0" stroke-width="1.2"/>',
        f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx_h:.1f}" ry="{ry_h:.1f}" fill="none" stroke="#CBD5E1" stroke-width="1.1" stroke-dasharray="4,5" opacity="0.72"/>',
        f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx_h + 132:.1f}" ry="{ry_h + 84:.1f}" fill="none" stroke="#FECACA" stroke-width="1" stroke-dasharray="3,6" opacity="0.55"/>',
    ]

    # 1. 绘制男主 <-> 女主柔顺贝塞尔主关系弧线（按上下位置微调关系胶囊落点，彻底避开名牌遮挡）
    for i, hn in enumerate(h_nodes):
        card = hn["card"]
        accent, soft_bg, border_c, text_dark = _TONE_COLORS.get(card.rating_tone, _TONE_COLORS["neutral"])
        if hn["y"] > cy + 20:
            bend = -28.0 if hn["x"] < cx else 28.0
            lbl_t = 0.68
        elif hn["y"] < cy - 60 and abs(hn["x"] - cx) < 40:
            bend = 16.0
            lbl_t = 0.36
        else:
            bend = 20.0 if (i % 2 == 0) else -20.0
            lbl_t = 0.56
        d_path, bx, by = _curved_arc(cx, cy, 40.0, hn["x"], hn["y"], 31.0, bend, label_t=lbl_t)
        stroke_w = "2.5" if card.rating_tone == "safe" else "2.1"
        dash = "" if card.rating_tone == "safe" else ' stroke-dasharray="6,3"'
        parts.append(
            f'<path d="{d_path}" fill="none" stroke="{accent}" stroke-width="{stroke_w}" '
            f'stroke-opacity="0.72"{dash} stroke-linecap="round"/>'
        )
        rel_lbl = hn["rel"]
        if rel_lbl:
            pw = _pill_width(rel_lbl, char_px=9.8, pad=12.0)
            parts.append(
                f'<rect x="{bx - pw/2:.1f}" y="{by - 10:.1f}" width="{pw:.1f}" height="20" rx="10" '
                f'fill="#FFFFFF" stroke="{border_c}" stroke-width="1.1"/>'
                f'<text x="{bx:.1f}" y="{by + 3.5:.1f}" text-anchor="middle" font-size="10" font-weight="700" '
                f'fill="{text_dark}" font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(rel_lbl)}</text>'
            )

    # 2. 绘制女主 -> 外环非男主高危对象的虚线警戒弧
    for idx_r, rn in enumerate(r_nodes):
        for hi, cnt, sev in rn["links"]:
            hn = h_nodes[hi]
            arc_c = "#DC2626" if sev == "S" else "#D97706"
            pill_bg = "#FEF2F2" if sev == "S" else "#FFFBEB"
            pill_bd = "#FCA5A5" if sev == "S" else "#FCD34D"
            marker = "url(#wm-arr-s)" if sev == "S" else "url(#wm-arr-a)"
            bend = 18.0 if (idx_r % 2 == 0) else -18.0
            d_path, bx, by = _curved_arc(hn["x"], hn["y"], 31.0, rn["x"], rn["y"], 26.0, bend)
            parts.append(
                f'<path d="{d_path}" fill="none" stroke="{arc_c}" stroke-width="2" '
                f'stroke-dasharray="5,4" stroke-opacity="0.85" marker-end="{marker}"/>'
            )
            tag = f"{'越界' if sev == 'S' else '纠缠'}×{cnt}"
            pw = _pill_width(tag, char_px=9.2, pad=10.0)
            parts.append(
                f'<rect x="{bx - pw/2:.1f}" y="{by - 9:.1f}" width="{pw:.1f}" height="18" rx="9" '
                f'fill="{pill_bg}" stroke="{pill_bd}" stroke-width="1"/>'
                f'<text x="{bx:.1f}" y="{by + 3.3:.1f}" text-anchor="middle" font-size="9.5" font-weight="800" '
                f'fill="{arc_c}" font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(tag)}</text>'
            )

    # 3. 中心男主圆章
    mc_mono = _char_monogram(mc_name)
    mc_badge_txt = f"{_shorten_label(mc_name, 7)} · {mc_score}分"
    mc_pw = _pill_width(mc_badge_txt, char_px=10.8, pad=18.0)
    parts.append(
        f'<g filter="url(#wm-shadow)">'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="45" fill="{mc_accent}" fill-opacity="0.12"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="36" fill="#FFFFFF" stroke="{mc_accent}" stroke-width="3.2"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="30" fill="{mc_soft}"/>'
        f'<text x="{cx:.1f}" y="{cy - 2:.1f}" text-anchor="middle" font-size="16" font-weight="900" fill="{mc_accent}" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(mc_mono)}</text>'
        f'<text x="{cx:.1f}" y="{cy + 14:.1f}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#475569" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">男主</text>'
        f"</g>"
        f'<rect x="{cx - mc_pw/2:.1f}" y="{cy + 39:.1f}" width="{mc_pw:.1f}" height="22" rx="11" '
        f'fill="#0F172A" fill-opacity="0.90"/>'
        f'<text x="{cx:.1f}" y="{cy + 53.5:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#FFFFFF" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(mc_badge_txt)}</text>'
    )

    # 4. 内环女主圆章
    for hn in h_nodes:
        card = hn["card"]
        accent, soft_bg, border_c, text_dark = _TONE_COLORS.get(card.rating_tone, _TONE_COLORS["neutral"])
        hx, hy = hn["x"], hn["y"]
        mono = _char_monogram(card.name)
        name_lbl = _shorten_label(card.name, 7)
        nw = _pill_width(name_lbl, char_px=10.5, pad=16.0)
        parts.append(
            f'<g filter="url(#wm-shadow)">'
            f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="33" fill="{accent}" fill-opacity="0.13"/>'
            f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="26" fill="#FFFFFF" stroke="{accent}" stroke-width="2.8"/>'
            f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="21" fill="{soft_bg}"/>'
            f'<text x="{hx:.1f}" y="{hy + 5:.1f}" text-anchor="middle" font-size="13.5" font-weight="800" fill="{text_dark}" '
            f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(mono)}</text>'
            # 右上角微型分数角标
            f'<circle cx="{hx + 20:.1f}" cy="{hy - 19:.1f}" r="11.5" fill="{accent}" stroke="#FFFFFF" stroke-width="1.8"/>'
            f'<text x="{hx + 20:.1f}" y="{hy - 15.5:.1f}" text-anchor="middle" font-size="9" font-weight="800" fill="#FFFFFF" '
            f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{card.score}</text>'
            f"</g>"
            # 下方姓名圆角牌
            f'<rect x="{hx - nw/2:.1f}" y="{hy + 29:.1f}" width="{nw:.1f}" height="21" rx="10.5" '
            f'fill="#FFFFFF" stroke="{border_c}" stroke-width="1.2"/>'
            f'<text x="{hx:.1f}" y="{hy + 43:.1f}" text-anchor="middle" font-size="11" font-weight="800" fill="#0F172A" '
            f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(name_lbl)}</text>'
        )

    # 5. 外环非男主高危卫星圆章
    for rn in r_nodes:
        rx, ry = rn["x"], rn["y"]
        is_s = rn["max_sev"] == "S"
        rc = "#DC2626" if is_s else "#D97706"
        rbg = "#FFF1F2" if is_s else "#FFFBEB"
        rbd = "#FECACA" if is_s else "#FDE68A"
        rmono = _char_monogram(rn["name"])
        rlbl = _shorten_label(rn["name"], 7)
        rw = _pill_width(rlbl, char_px=10.0, pad=14.0)
        parts.append(
            f'<g filter="url(#wm-shadow)">'
            f'<circle cx="{rx:.1f}" cy="{ry:.1f}" r="22" fill="{rbg}" stroke="{rc}" stroke-width="2" stroke-dasharray="4,3"/>'
            f'<text x="{rx:.1f}" y="{ry + 4.5:.1f}" text-anchor="middle" font-size="11.5" font-weight="800" fill="{rc}" '
            f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(rmono)}</text>'
            f"</g>"
            f'<rect x="{rx - rw/2:.1f}" y="{ry + 24:.1f}" width="{rw:.1f}" height="19" rx="9.5" '
            f'fill="{rbg}" stroke="{rbd}" stroke-width="1"/>'
            f'<text x="{rx:.1f}" y="{ry + 37:.1f}" text-anchor="middle" font-size="10.2" font-weight="700" fill="{rc}" '
            f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{_esc(rlbl)}</text>'
        )

    # 若没有任何非男主高危卫星，在顶部优雅标注纯爱无第三方
    if not r_nodes:
        parts.append(
            '<rect x="292" y="14" width="236" height="24" rx="12" fill="#ECFDF5" stroke="#A7F3D0"/>'
            '<text x="410" y="30" text-anchor="middle" font-size="11" font-weight="700" fill="#065F46" '
            'font-family="Microsoft YaHei, PingFang SC, sans-serif">✨ 未检出高危第三方非男主纠缠对象</text>'
        )

    # 底部图例条
    parts.append(
        '<g font-family="Microsoft YaHei, PingFang SC, sans-serif" font-size="10.5" fill="#475569">'
        f'<circle cx="152" cy="{h - 16:.1f}" r="5" fill="#2563EB"/><text x="162" y="{h - 12.5:.1f}">中心：男主</text>'
        f'<circle cx="242" cy="{h - 16:.1f}" r="5" fill="#059669"/><text x="252" y="{h - 12.5:.1f}">内环绿：纯爱排他</text>'
        f'<circle cx="368" cy="{h - 16:.1f}" r="5" fill="#D97706"/><text x="378" y="{h - 12.5:.1f}">内环黄：微毒观察</text>'
        f'<circle cx="494" cy="{h - 16:.1f}" r="5" fill="#DC2626"/><text x="504" y="{h - 12.5:.1f}">内环红：踩雷重灾</text>'
        f'<circle cx="620" cy="{h - 16:.1f}" r="5" fill="#FFF1F2" stroke="#DC2626" stroke-width="1.5" stroke-dasharray="2,2"/>'
        f'<text x="630" y="{h - 12.5:.1f}">外环虚线：高危第三方</text>'
        "</g>"
    )

    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 4. 顶层严格零剧透 HTML 仪表盘 + 折叠区角色风评画廊 HTML
# ---------------------------------------------------------------------------

_SHARED_CSS = """
<style>
.wm-wrap { font-family: "Microsoft YaHei", "PingFang SC", -apple-system, BlinkMacSystemFont, sans-serif; color: #0F172A; line-height: 1.5; }
.wm-hero { display: flex; gap: 20px; align-items: center; background: #FFFFFF; border: 1.5px solid #E2E8F0; border-radius: 16px; padding: 18px 22px; box-shadow: 0 2px 10px rgba(15,23,42,0.05); margin-bottom: 14px; flex-wrap: wrap; }
.wm-hero.danger { border-left: 6px solid #DC2626; background: linear-gradient(135deg, #FFFBFB 0%, #FFFFFF 65%); }
.wm-hero.warn { border-left: 6px solid #D97706; background: linear-gradient(135deg, #FFFDF5 0%, #FFFFFF 65%); }
.wm-hero.safe { border-left: 6px solid #059669; background: linear-gradient(135deg, #F4FDF9 0%, #FFFFFF 65%); }
.wm-hero.neutral { border-left: 6px solid #64748B; background: #F8FAFC; }
.wm-hero-body { flex: 1; min-width: 260px; }
.wm-title-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.wm-work-title { font-size: 21px; font-weight: 800; color: #0F172A; margin: 0; }
.wm-badge { display: inline-flex; align-items: center; padding: 4px 12px; border-radius: 999px; font-size: 13px; font-weight: 700; }
.wm-badge.danger { background: #FEE2E2; color: #991B1B; }
.wm-badge.warn { background: #FEF3C7; color: #92400E; }
.wm-badge.safe { background: #D1FAE5; color: #065F46; }
.wm-badge.neutral { background: #E2E8F0; color: #334155; }
.wm-meta { font-size: 12.5px; color: #64748B; margin-bottom: 10px; }
.wm-pills { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.wm-pill { font-size: 12.5px; font-weight: 700; padding: 4px 10px; border-radius: 8px; border: 1px solid transparent; }
.wm-pill.s { background: #FEF2F2; color: #B91C1C; border-color: #FECACA; }
.wm-pill.a { background: #FFFBEB; color: #B45309; border-color: #FDE68A; }
.wm-pill.b { background: #EFF6FF; color: #1D4ED8; border-color: #BFDBFE; }
.wm-pill.pos { background: #ECFDF5; color: #047857; border-color: #A7F3D0; }
.wm-pill.meta { background: #F1F5F9; color: #475569; border-color: #E2E8F0; font-weight: 600; }
.wm-advice { font-size: 13.5px; color: #1E293B; background: rgba(241,245,249,0.75); border-radius: 10px; padding: 10px 13px; }
.wm-grid-2 { display: grid; grid-template-columns: minmax(280px, 390px) 1fr; gap: 16px; margin-bottom: 14px; }
@media (max-width: 820px) { .wm-grid-2 { grid-template-columns: 1fr; } }
.wm-panel { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px; padding: 15px 16px; box-shadow: 0 1px 6px rgba(15,23,42,0.04); }
.wm-panel-title { font-size: 14.5px; font-weight: 800; color: #0F172A; margin: 0 0 10px 0; display: flex; justify-content: space-between; align-items: center; }
.wm-panel-sub { font-size: 11.5px; font-weight: 500; color: #64748B; }
.wm-cat-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
@media (max-width: 640px) { .wm-cat-list { grid-template-columns: 1fr; } }
.wm-cat-card { border: 1px solid #E2E8F0; border-radius: 11px; padding: 10px 12px; background: #F8FAFC; }
.wm-cat-card.s { border-color: #FCA5A5; background: #FFF5F5; }
.wm-cat-card.a { border-color: #FCD34D; background: #FFFDF2; }
.wm-cat-card.b { border-color: #93C5FD; background: #F5F9FF; }
.wm-cat-head { display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; color: #0F172A; margin-bottom: 5px; }
.wm-bar-track { height: 7px; border-radius: 999px; background: #E2E8F0; overflow: hidden; margin-bottom: 6px; }
.wm-bar-fill { height: 100%; border-radius: 999px; }
.wm-cat-tags { font-size: 11.5px; color: #475569; min-height: 17px; }
.wm-media-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(185px, 1fr)); gap: 10px; margin-top: 8px; }
.wm-media-card { border-radius: 11px; padding: 10px 12px; border: 1px solid #E2E8F0; background: #FFFFFF; }
.wm-media-card.SAFE { border-color: #A7F3D0; background: #F0FDF4; }
.wm-media-card.WARN { border-color: #FDE68A; background: #FFFBEB; }
.wm-media-card.KILL { border-color: #FECACA; background: #FEF2F2; }
.wm-media-card.UNKNOWN { border-color: #E2E8F0; background: #F8FAFC; }
.wm-media-name { font-size: 12.5px; font-weight: 800; color: #0F172A; margin-bottom: 3px; }
.wm-media-status { font-size: 11.5px; font-weight: 700; margin-bottom: 4px; }
.wm-media-note { font-size: 11.5px; color: #475569; line-height: 1.4; }
/* 折叠区角色风评样式 */
.wm-ending-box { background: linear-gradient(135deg, #EEF2FF 0%, #F8FAFC 100%); border: 1px solid #C7D2FE; border-radius: 13px; padding: 13px 16px; margin-bottom: 14px; }
.wm-rank-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 13px; }
.wm-rank-name { width: 112px; font-weight: 700; color: #0F172A; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wm-rank-bar { flex: 1; height: 11px; background: #E2E8F0; border-radius: 999px; overflow: hidden; }
.wm-rank-score { min-width: 162px; text-align: right; font-weight: 700; font-size: 12px; white-space: nowrap; }
.wm-char-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 10px; }
@media (max-width: 780px) { .wm-char-grid { grid-template-columns: 1fr; } }
.wm-char-card { background: #FFFFFF; border: 1.5px solid #E2E8F0; border-radius: 13px; padding: 14px 15px; box-shadow: 0 1px 5px rgba(15,23,42,0.04); }
.wm-char-card.safe { border-top: 4px solid #059669; }
.wm-char-card.warn { border-top: 4px solid #D97706; }
.wm-char-card.danger { border-top: 4px solid #DC2626; }
.wm-char-card.neutral { border-top: 4px solid #64748B; }
.wm-char-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 8px; }
.wm-char-name { font-size: 16px; font-weight: 800; color: #0F172A; }
.wm-char-role { font-size: 11.5px; color: #64748B; font-weight: 600; margin-top: 1px; }
.wm-char-quote { font-size: 12.5px; color: #1E293B; background: #F8FAFC; border-left: 3px solid #94A3B8; padding: 7px 10px; border-radius: 0 8px 8px 0; margin: 8px 0; }
.wm-char-list { margin: 5px 0 0 0; padding-left: 16px; font-size: 12.5px; color: #334155; }
.wm-char-list li { margin-bottom: 3px; }
.wm-tag-chip { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; background: #F1F5F9; color: #334155; margin: 0 5px 4px 0; border: 1px solid #E2E8F0; }
.wm-codex-body { display: flex; gap: 12px; align-items: flex-start; flex-wrap: wrap; }
.wm-codex-main { flex: 1; min-width: 220px; }
.wm-anchor-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; margin: 8px 0 6px 0; padding: 7px 9px; background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 9px; }
.wm-anchor-pill { display: inline-flex; align-items: center; font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 6px; }
.wm-anchor-pill.S { background: #FEE2E2; color: #991B1B; }
.wm-anchor-pill.A { background: #FEF3C7; color: #92400E; }
.wm-anchor-pill.B { background: #DBEAFE; color: #1E40AF; }
.wm-anchor-pill.H { background: #D1FAE5; color: #065F46; }
.wm-ent-pill { display: inline-flex; align-items: center; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; margin: 0 5px 4px 0; }
.wm-ent-pill.S { background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; }
.wm-ent-pill.A { background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }
.wm-ent-pill.B { background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; }
.wm-mini-drawer { margin-top: 8px; border: 1px solid #E2E8F0; border-radius: 9px; padding: 6px 10px; background: #F8FAFC; font-size: 12px; }
.wm-mini-drawer summary { cursor: pointer; font-weight: 700; color: #334155; font-size: 12px; }
.wm-mini-hit { margin-top: 6px; padding-top: 6px; border-top: 1px dashed #CBD5E1; color: #1E293B; }
/* 全新清爽一屏概览 + 原地可点开雷点明细卡 + 触发原文段落样式 */
.wm-genre-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; margin-bottom: 9px; }
.wm-genre-pill { font-size: 11.5px; font-weight: 700; padding: 3px 10px; border-radius: 999px; background: #EEF2FF; color: #3730A3; border: 1px solid #C7D2FE; }
.wm-struct-pill { font-size: 11.5px; font-weight: 800; padding: 3px 10px; border-radius: 999px; background: #FDF2F8; color: #9D174D; border: 1px solid #FBCFE8; }
.wm-synopsis-box { background: #F8FAFC; border: 1px solid #E2E8F0; border-left: 4px solid #6366F1; border-radius: 10px; padding: 10px 14px; font-size: 13.5px; color: #1E293B; line-height: 1.65; margin-bottom: 12px; }
.wm-fit-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }
@media (max-width: 760px) { .wm-fit-grid { grid-template-columns: 1fr; } }
.wm-fit-card { border-radius: 11px; padding: 10px 12px; border: 1px solid #E2E8F0; background: #FFFFFF; }
.wm-fit-card.safe { border-color: #A7F3D0; background: #F0FDF4; }
.wm-fit-card.warn { border-color: #FDE68A; background: #FFFBEB; }
.wm-fit-card.danger { border-color: #FECACA; background: #FEF2F2; }
.wm-fit-card.neutral { border-color: #CBD5E1; background: #F8FAFC; }
.wm-fit-head { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }
.wm-fit-role { font-size: 12.5px; font-weight: 800; color: #0F172A; }
.wm-fit-status { font-size: 11.5px; font-weight: 800; }
.wm-fit-desc { font-size: 11.8px; color: #475569; line-height: 1.45; }
.wm-cat-stack { display: flex; flex-direction: column; gap: 9px; }
.wm-cat-acc { border: 1.5px solid #E2E8F0; border-radius: 12px; background: #FFFFFF; overflow: hidden; transition: box-shadow 0.15s ease; }
.wm-cat-acc.s { border-color: #FCA5A5; background: #FFF8F8; }
.wm-cat-acc.a { border-color: #FCD34D; background: #FFFDF5; }
.wm-cat-acc.clean-b { border-color: #A7F3D0; background: #F0FDF4; }
.wm-cat-acc details { margin: 0; padding: 0; border: none; background: transparent; border-radius: 0; }
.wm-cat-acc summary { list-style: none; cursor: pointer; padding: 11px 14px; display: block; user-select: none; }
.wm-cat-acc summary::-webkit-details-marker { display: none; }
.wm-cat-acc summary:hover { background: rgba(15, 23, 42, 0.025); }
.wm-acc-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 6px; }
.wm-acc-title { font-size: 13.8px; font-weight: 800; color: #0F172A; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.wm-acc-hint { font-size: 11.5px; font-weight: 700; color: #2563EB; background: #EFF6FF; padding: 2px 9px; border-radius: 999px; border: 1px solid #BFDBFE; }
.wm-acc-hint.pos { color: #047857; background: #ECFDF5; border-color: #6EE7B7; }
.wm-acc-body { border-top: 1px dashed #E2E8F0; padding: 10px 14px 12px 14px; background: #FFFFFF; display: flex; flex-direction: column; gap: 9px; }
.wm-hit-card { border: 1px solid #E2E8F0; border-radius: 10px; padding: 10px 12px; background: #F8FAFC; }
.wm-hit-card.S { border-left: 4px solid #DC2626; background: #FFFBFB; }
.wm-hit-card.A { border-left: 4px solid #D97706; background: #FFFDF7; }
.wm-hit-card.B { border-left: 4px solid #3B82F6; background: #F8FBFF; }
.wm-hit-card.H { border-left: 4px solid #10B981; background: #F0FDF4; border-color: #A7F3D0; }
.wm-hit-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
.wm-hit-meta { font-size: 12px; color: #475569; margin-bottom: 5px; }
.wm-hit-summary { font-size: 13px; color: #0F172A; line-height: 1.55; margin-bottom: 6px; }
.wm-quote-box { margin-top: 6px; padding: 9px 12px; border-radius: 8px; background: #FFFFFF; border: 1px solid #E2E8F0; border-left: 3.5px solid #94A3B8; font-size: 12.6px; color: #1E293B; line-height: 1.65; white-space: pre-wrap; word-break: break-word; }
.wm-quote-box.S { border-left-color: #DC2626; background: #FFF5F5; border-color: #FECACA; }
.wm-quote-box.A { border-left-color: #D97706; background: #FFFBEB; border-color: #FDE68A; }
.wm-quote-box.H { border-left-color: #10B981; background: #FFFFFF; border-color: #A7F3D0; }
.wm-quote-label { font-size: 11px; font-weight: 800; color: #64748B; margin-bottom: 3px; display: block; }
.wm-tier-pill { display: inline-flex; align-items: center; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; }
.wm-tier-pill.t3 { background: #7F1D1D; color: #FFFFFF; }
.wm-tier-pill.t2 { background: #FEE2E2; color: #991B1B; border: 1px solid #FCA5A5; }
.wm-tier-pill.t1 { background: #FEF3C7; color: #92400E; border: 1px solid #FCD34D; }
.wm-cat-clean { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 9px 13px; border-radius: 10px; border: 1px solid #D1FAE5; background: #F0FDF4; flex-wrap: wrap; }
.wm-tier-legend { margin-top: 10px; padding: 10px 12px; border-radius: 10px; background: #F8FAFC; border: 1px solid #E2E8F0; font-size: 11.5px; color: #475569; line-height: 1.6; }
</style>
"""


def build_top_dashboard_html(report: AuditReport, metrics: ReportVisualMetrics | None = None) -> str:
    """构建顶层严格零剧透的图形化体检仪表盘（绝不含角色名、剧情反转或原文摘录）。"""
    m = metrics or analyze_report_visuals(report)
    gauge_svg = build_safety_gauge_svg(m.safety_score, m.verdict_tone)
    radar_svg = build_radar_svg(m.categories, m.verdict_tone)

    meta_parts: list[str] = []
    if report.media_type_label:
        meta_parts.append(f"载体：{_esc(report.media_type_label)}")
    if report.author_name:
        meta_parts.append(f"作者：{_esc(report.author_name)}")
    if report.scanned_scope_note:
        meta_parts.append(_esc(report.scanned_scope_note))
    if report.usage.elapsed_seconds > 0:
        meta_parts.append(f"耗时 {report.usage.elapsed_seconds:.1f}s")
    meta_line = " ｜ ".join(meta_parts)

    pos_pills = "".join(
        f'<span class="wm-pill pos">✅ {_esc(sig)}</span>' for sig in report.positive_signals
    )

    cat_cards_html: list[str] = []
    for cm in m.categories:
        cdef = cm.definition
        if cm.s_count > 0:
            cls = "s"
            bar_color = "#DC2626"
            stat_txt = f"🔴 S×{cm.s_count}" + (f" · A×{cm.a_count}" if cm.a_count else "")
        elif cm.a_count > 0:
            cls = "a"
            bar_color = "#D97706"
            stat_txt = f"🟡 A×{cm.a_count}" + (f" · B×{cm.b_count}" if cm.b_count else "")
        elif cm.b_count > 0:
            cls = "b"
            bar_color = "#3B82F6"
            stat_txt = f"🔵 B×{cm.b_count}（已隔离）"
        else:
            cls = ""
            bar_color = "#10B981"
            stat_txt = "✅ 无命中"

        tags_line = (
            " · ".join(_esc(t) for t in cm.spoiler_free_tags[:2])
            if cm.spoiler_free_tags
            else _esc(cdef.description)
        )
        cat_cards_html.append(
            f'<div class="wm-cat-card {cls}">'
            f'<div class="wm-cat-head"><span>{cdef.icon} {_esc(cdef.label)}</span>'
            f'<span style="font-size:11.5px;">{stat_txt}</span></div>'
            f'<div class="wm-bar-track"><div class="wm-bar-fill" style="width:{max(4 if cm.risk_score > 0 else 0, cm.risk_score)}%;background:{bar_color};"></div></div>'
            f'<div class="wm-cat-tags">{tags_line}</div>'
            f"</div>"
        )

    # 跨载体状态红绿灯卡片
    media_status_meta = {
        "SAFE": ("✅ 安全", "#047857"),
        "WARN": ("⚠️ 预警 / 差异", "#B45309"),
        "KILL": ("❌ 实锤爆雷", "#B91C1C"),
        "UNKNOWN": ("❓ 未检出 / 无载体", "#64748B"),
    }
    media_cards: list[str] = []
    for mv in report.media_matrix:
        st_lbl, st_clr = media_status_meta.get(mv.status, (mv.status, "#475569"))
        media_cards.append(
            f'<div class="wm-media-card {_esc(mv.status)}">'
            f'<div class="wm-media-name">{_esc(mv.media_format)}</div>'
            f'<div class="wm-media-status" style="color:{st_clr};">{st_lbl}</div>'
            f'<div class="wm-media-note">{_esc(mv.spoiler_free_note or "暂无异常说明")}</div>'
            f"</div>"
        )

    media_section = ""
    if media_cards or report.author_summary_spoiler_free:
        media_section = (
            '<div class="wm-panel">'
            '<div class="wm-panel-title"><span>🌐 跨载体安全矩阵 & 作者前科（零剧透）</span>'
            '<span class="wm-panel-sub">防止动画删减误导 / 画师场外背刺</span></div>'
            f'<div style="font-size:13px;color:#334155;margin-bottom:8px;"><b>作者前科与场外创作：</b>{_esc(report.author_summary_spoiler_free)}</div>'
            + (f'<div class="wm-media-grid">{"".join(media_cards)}</div>' if media_cards else "")
            + "</div>"
        )

    display_badge = derive_precise_verdict_badge(report)
    return (
        _SHARED_CSS
        + '<div class="wm-wrap">'
        + f'<div class="wm-hero {m.verdict_tone}">'
        + f"<div>{gauge_svg}</div>"
        + '<div class="wm-hero-body">'
        + '<div class="wm-title-row">'
        + f'<h2 class="wm-work-title">《{_esc(report.work_title)}》</h2>'
        + f'<span class="wm-badge {m.verdict_tone}">{_esc(display_badge)}</span>'
        + "</div>"
        + (f'<div class="wm-meta">{meta_line}</div>' if meta_line else "")
        + '<div class="wm-pills">'
        + f'<span class="wm-pill s">🔴 S 级死刑：{report.radar_counts.get("S", 0)}</span>'
        + f'<span class="wm-pill a">🟡 A 级微毒：{report.radar_counts.get("A", 0)}</span>'
        + f'<span class="wm-pill b">🔵 B 级隔离：{report.radar_counts.get("B", 0)}</span>'
        + pos_pills
        + "</div>"
        + f'<div class="wm-advice"><b>零剧透入坑建议：</b>{_esc(report.spoiler_free_advice)}</div>'
        + "</div></div>"
        + '<div class="wm-grid-2">'
        + '<div class="wm-panel">'
        + '<div class="wm-panel-title"><span>🕸️ 六维雷点风险雷达</span><span class="wm-panel-sub">0=安全 · 100=核爆</span></div>'
        + radar_svg
        + "</div>"
        + '<div class="wm-panel">'
        + '<div class="wm-panel-title"><span>🧩 雷点分类体检明细</span><span class="wm-panel-sub">已按 6 大核心维度归类</span></div>'
        + f'<div class="wm-cat-list">{"".join(cat_cards_html)}</div>'
        + "</div></div>"
        + media_section
        + "</div>"
    )


def _collect_secret_names(report: AuditReport) -> list[str]:
    """收集用于防剧透脱敏校验的角色名集合（仅在 spoiler_safe=True 时兜底拦截）。"""
    names: set[str] = set()
    skip = {"", "无", "未知", "男主", "主角", "男主角", "女主", "路人", "路人男"}
    if report.summary_dossier:
        mc_n = (report.summary_dossier.protagonist.name or "").strip()
        if len(mc_n) >= 2 and mc_n not in skip:
            names.add(mc_n)
        for h in report.summary_dossier.heroines:
            hn = (h.name or "").strip()
            if len(hn) >= 2 and hn not in skip:
                names.add(hn)
    for hit in [*report.s_hits, *report.a_hits]:
        for raw in (hit.female_char, hit.non_mc_entity):
            rn = (raw or "").strip()
            if len(rn) >= 2 and rn not in skip:
                names.add(rn)
    return sorted(names, key=len, reverse=True)


def _derive_synopsis_and_genres(
    report: AuditReport,
    *,
    spoiler_safe: bool = False,
) -> tuple[str, list[str], str]:
    """提炼「作品在讲什么」简介、题材标签与感情线结构（兼容无新字段的历史旧报告）。"""
    dos = report.summary_dossier
    secret_names = _collect_secret_names(report) if spoiler_safe else []

    def _has_secret(txt: str) -> bool:
        return bool(secret_names and any(n in txt for n in secret_names))

    # 1. 题材标签
    genres: list[str] = []
    if dos and dos.genre_tags:
        genres = [g.strip() for g in dos.genre_tags if g.strip() and (not spoiler_safe or not _has_secret(g))][:5]
    if not genres:
        media_short = {
            "novel": "轻小说 / 网文",
            "manga": "漫画作品",
            "anime": "动漫番剧",
            "game": "Galgame / 视觉小说",
            "mixed": "综合作品",
        }.get(report.media_type or "mixed", "轻小说 / 漫画")
        genres.append(media_short)
        h_cnt = len(dos.heroines) if dos else 0
        if h_cnt >= 3:
            genres.append("多女主群像")
        elif h_cnt == 2:
            genres.append("双女主线")
        elif h_cnt == 1:
            genres.append("单女主主线")
        if report.verdict == "GREEN":
            genres.append("纯爱高洁净")
        elif report.verdict == "YELLOW":
            genres.append("含轻度微毒")
        elif report.verdict == "RED":
            genres.append("高危避雷警告")
        if "全网风评" in (report.scanned_scope_note or ""):
            genres.append("全网风评扫描")
        elif "本地文本" in (report.scanned_scope_note or ""):
            genres.append("正文显微扫描")

    # 2. 感情线结构
    structure = ""
    if dos and dos.romance_structure.strip():
        cand = dos.romance_structure.strip()
        if not spoiler_safe or not _has_secret(cand):
            structure = cand
    if not structure:
        h_cnt = len(dos.heroines) if dos else 0
        et = (dos.ending_type if dos else "") or ""
        if not spoiler_safe and et and "待定" not in et:
            structure = et
        elif h_cnt >= 2:
            structure = f"多女主感情线（已收录 {h_cnt} 位主要女角）"
        elif h_cnt == 1:
            structure = "单女主核心感情线"
        else:
            structure = "待进一步确认感情结构"

    # 3. 作品简介
    synopsis = ""
    if dos and dos.story_synopsis.strip():
        cand = dos.story_synopsis.strip()
        if not spoiler_safe or not _has_secret(cand):
            synopsis = cand
    if not synopsis:
        media_lbl = report.media_type_label or "作品"
        if not spoiler_safe and dos and dos.overall_romance_verdict.strip():
            synopsis = (
                f"一部{media_lbl}（{structure}）。"
                f"整体感情基调：{dos.overall_romance_verdict.strip()}"
            )
        else:
            pos_hint = f"正面特征包括「{'、'.join(report.positive_signals[:2])}」。" if report.positive_signals else ""
            synopsis = (
                f"一部{media_lbl}（{structure}），已完成{report.scanned_scope_note or '核心排雷体检'}。"
                f"{pos_hint}旧版缓存报告暂无 AI 剧情简介，重新扫描可自动补全完整主线梗概。"
            )

    return synopsis, genres[:5], structure


def _derive_audience_fit(
    report: AuditReport,
    metrics: ReportVisualMetrics,
) -> list[tuple[str, str, str, str]]:
    """根据 S/A 雷点结构自动生成三类核心读者的入坑红绿灯建议。"""
    by_k = {c.definition.key: c for c in metrics.categories}
    s_n = len(report.s_hits)
    betrayal = by_k["betrayal"]
    boundary = by_k["boundary"]
    mc_agency = by_k["mc_agency"]
    past_ex = by_k["past_ex"]
    meta_bs = by_k["meta_backstab"]

    if metrics.safety_score is None:
        return [
            ("💎 占有欲 / 纯爱党", "❓ 情报不足", "neutral", "全网有效排雷样本不足，暂勿盲冲，建议上传正文复核。"),
            ("🔥 排他后宫爽文党", "❓ 待核验", "neutral", "暂无足够剧情证据判断感情线走势与后宫洁净度。"),
            ("🛡️ 轻度避雷剧情党", "❓ 情报不足", "neutral", "冷门或新作品，建议点开社区链接或手动抽查。"),
        ]

    # 1. 占有欲 / 洁癖纯爱党
    real_a_hits = [h for h in report.a_hits if not is_pure_taste_polarization_a05(h)]
    taste_a_hits = [h for h in report.a_hits if is_pure_taste_polarization_a05(h)]
    real_a_n = len(real_a_hits)

    if s_n > 0:
        fit_pure = (
            "💎 占有欲 / 纯爱党",
            "🚫 强烈劝退",
            "danger",
            f"触发 {s_n} 项 S 级硬雷，直接绕道避免精神内耗。",
        )
    elif real_a_n > 0:
        fit_pure = (
            "💎 占有欲 / 纯爱党",
            "⚠️ 谨慎试读",
            "warn",
            f"零 S 级死刑，但存在 {real_a_n} 处 A 级擦边/双标或纠缠，建议点开下方原文核对耐受度。",
        )
    elif taste_a_hits:
        fit_pure = (
            "💎 占有欲 / 纯爱党",
            "✅ 纯爱可冲",
            "safe",
            "零 S 级、零走光/双标/越界雷点；仅含剧情压抑或节奏类题材口味提醒，纯爱洁癖党可放心阅读。",
        )
    else:
        fit_pure = (
            "💎 占有欲 / 纯爱党",
            "✅ 可以放心冲",
            "safe",
            "零 S 级、零 A 级越界或双标记录，纯爱排他表现极佳。",
        )

    # 2. 排他后宫 / 爽文党
    if betrayal.s_count > 0 or mc_agency.s_count > 0 or boundary.max_boundary_tier >= 3:
        fit_harem = (
            "🔥 排他后宫爽文党",
            "🚫 劝退 / 憋屈",
            "danger",
            "存在感情背叛、男主龟/送女或三档主动露出越界，爽感严重崩坏。",
        )
    elif s_n > 0:
        reason_bits: list[str] = []
        if boundary.max_boundary_tier == 2:
            reason_bits.append("二档非男主肢体触碰")
        if past_ex.s_count > 0:
            reason_bits.append("前任/非处黑历史")
        if meta_bs.s_count > 0:
            reason_bits.append("配平/场外背刺")
        r_txt = "、".join(reason_bits) or "核心排他硬雷"
        fit_harem = (
            "🔥 排他后宫爽文党",
            "⚠️ 局部高危",
            "warn",
            f"触发{r_txt}，若在意全员排他洁净度建议避雷。",
        )
    elif real_a_n > 0:
        fit_harem = (
            "🔥 排他后宫爽文党",
            "🟡 基本可看",
            "warn",
            "仅含轻度擦边/双标或同性桥段，能接受轻度预警可正常食用。",
        )
    elif taste_a_hits:
        fit_harem = (
            "🔥 排他后宫爽文党",
            "🟡 看口味入坑",
            "safe",
            "感情线排他无雷，但前期剧情可能较压抑慢热（非无脑一路爽），按口味决定。",
        )
    else:
        fit_harem = (
            "🔥 排他后宫爽文党",
            "✅ 爽看推荐",
            "safe",
            "男主不憋屈、女主无非男主越界，整体观感顺畅。",
        )

    # 3. 轻度避雷 / 剧情党
    if betrayal.s_count > 0 or s_n >= 3 or boundary.max_boundary_tier >= 3:
        fit_casual = (
            "🛡️ 轻度避雷剧情党",
            "🚫 高能慎入",
            "danger",
            "核心雷点密集或含 NTR / 深度越界，极易劝退普通读者。",
        )
    elif s_n > 0:
        fit_casual = (
            "🛡️ 轻度避雷剧情党",
            "⚠️ 带预期试看",
            "warn",
            "存在局部硬雷，建议直接点开下方分类卡核对触发原文再决定。",
        )
    else:
        fit_casual = (
            "🛡️ 轻度避雷剧情党",
            "✅ 安心入坑",
            "safe",
            "未见恶性剧毒情节，可放心按题材偏好阅读。",
        )

    return [fit_pure, fit_harem, fit_casual]


def build_hero_overview_html(
    report: AuditReport,
    metrics: ReportVisualMetrics | None = None,
    *,
    spoiler_safe: bool = False,
) -> str:
    """构建全新「一屏定生死」清爽作品总览卡（安全分 + 题材/感情结构 + 作品在讲什么 + 三类读者适配灯 + 核心标签云）。"""
    m = metrics or analyze_report_visuals(report)
    gauge_svg = build_safety_gauge_svg(m.safety_score, m.verdict_tone)
    synopsis, genres, structure = _derive_synopsis_and_genres(report, spoiler_safe=spoiler_safe)
    fits = _derive_audience_fit(report, m)

    meta_parts: list[str] = []
    if report.media_type_label:
        meta_parts.append(f"载体：{_esc(report.media_type_label)}")
    if report.author_name:
        meta_parts.append(f"作者：{_esc(report.author_name)}")
    if report.scanned_scope_note:
        meta_parts.append(_esc(report.scanned_scope_note))
    if report.usage.elapsed_seconds > 0:
        meta_parts.append(f"耗时 {report.usage.elapsed_seconds:.1f}s")
    meta_line = " ｜ ".join(meta_parts)

    genre_pills = "".join(f'<span class="wm-genre-pill">#{_esc(g)}</span>' for g in genres)
    struct_pill = f'<span class="wm-struct-pill">💞 {_esc(structure)}</span>' if structure else ""

    # 收集去重核心雷点/爽点标签云
    s_tags: list[str] = []
    for h in report.s_hits:
        t = h.spoiler_free_tag.strip()
        if t and t not in s_tags:
            s_tags.append(t)
    a_tags: list[str] = []
    for h in report.a_hits:
        t = h.spoiler_free_tag.strip()
        if t and t not in a_tags and t not in s_tags:
            a_tags.append(t)

    _b_clean, b_obs = split_b_highlights_and_observed(report.b_hits)
    real_a_cnt = sum(1 for h in report.a_hits if not is_pure_taste_polarization_a05(h))
    taste_a_cnt = len(report.a_hits) - real_a_cnt
    tag_pills: list[str] = [
        f'<span class="wm-pill s">🔴 S 级死刑：{report.radar_counts.get("S", 0)}</span>',
        f'<span class="wm-pill a">🟡 A 级微毒：{real_a_cnt}</span>',
    ]
    if taste_a_cnt:
        tag_pills.append(f'<span class="wm-pill b">📝 题材口味提示：{taste_a_cnt}</span>')
    if b_obs:
        tag_pills.append(f'<span class="wm-pill b">🔵 B 级观察参考：{len(b_obs)}（不计入雷达）</span>')
    for t in s_tags[:4]:
        tag_pills.append(f'<span class="wm-pill s">💣 {_esc(t)}</span>')
    for t in a_tags[:3]:
        tag_pills.append(f'<span class="wm-pill a">⚠️ {_esc(t)}</span>')

    display_badge = derive_precise_verdict_badge(report)

    fit_cards_html: list[str] = []
    for role_lbl, status_lbl, tone, desc in fits:
        accent, _, _, text_dark = _TONE_COLORS.get(tone, _TONE_COLORS["neutral"])
        fit_cards_html.append(
            f'<div class="wm-fit-card {tone}">'
            f'<div class="wm-fit-head">'
            f'<span class="wm-fit-role">{_esc(role_lbl)}</span>'
            f'<span class="wm-fit-status" style="color:{text_dark};">{_esc(status_lbl)}</span>'
            f"</div>"
            f'<div class="wm-fit-desc">{_esc(desc)}</div>'
            f"</div>"
        )

    return (
        _SHARED_CSS
        + '<div class="wm-wrap">'
        + f'<div class="wm-hero {m.verdict_tone}" style="align-items:flex-start;">'
        + f'<div style="flex-shrink:0;">{gauge_svg}</div>'
        + '<div class="wm-hero-body">'
        + '<div class="wm-title-row">'
        + f'<h2 class="wm-work-title">《{_esc(report.work_title)}》</h2>'
        + f'<span class="wm-badge {m.verdict_tone}">{_esc(display_badge)}</span>'
        + "</div>"
        + (f'<div class="wm-meta">{meta_line}</div>' if meta_line else "")
        + f'<div class="wm-genre-row">{genre_pills}{struct_pill}</div>'
        + f'<div class="wm-synopsis-box"><b>📖 作品在讲什么：</b>{_esc(synopsis)}</div>'
        + f'<div class="wm-fit-grid">{"".join(fit_cards_html)}</div>'
        + f'<div class="wm-pills">{"".join(tag_pills)}</div>'
        + f'<div class="wm-advice"><b>🧭 一句话结论：</b>{_esc(report.spoiler_free_advice)}</div>'
        + "</div></div>"
        + "</div>"
    )


def _render_hit_evidence_card(h: RuleHit, idx: int, *, is_boundary: bool = False) -> str:
    """渲染单条雷点/爽点证据卡片（含三档越界徽章、涉及角色与完整触发原文段落）。"""
    is_hl = is_pure_love_highlight_hit(h)
    css_sev = "H" if is_hl else h.severity
    sev_ico = (
        "💚 纯爱爽点"
        if is_hl
        else ("🔴 S级" if h.severity == "S" else ("🟡 A级" if h.severity == "A" else "🔵 B级观察"))
    )
    tier_html = ""
    if is_boundary and not is_hl:
        tier_num, tier_lbl = classify_boundary_tier(h)
        tier_html = f'<span class="wm-tier-pill t{tier_num}">{_esc(tier_lbl)}</span>'

    char_parts: list[str] = []
    if h.female_char and h.female_char.strip() not in ("", "无", "未知"):
        char_parts.append(f"女角：<b>{_esc(h.female_char)}</b>")
    if h.non_mc_entity and h.non_mc_entity.strip() not in ("", "无", "未知"):
        char_parts.append(f"非男主对象：<b>{_esc(h.non_mc_entity)}</b>")
    if h.media_scope and h.media_scope not in ("all", ""):
        char_parts.append(f"载体范围：{_esc(h.media_scope)}")
    char_line = (
        f'<div class="wm-hit-meta">👤 {" ｜ ".join(char_parts)}</div>'
        if char_parts
        else ""
    )

    quote_block = ""
    if h.evidence_quote and h.evidence_quote.strip():
        q_lbl = (
            "📜 爽点原文实证（严守边界 / 冷拒搭讪 / 果断反杀）"
            if is_hl
            else (
                "📜 相关原文段落（B 级隔离观察记录，供核验）"
                if h.severity == "B"
                else "📜 触发雷点的原文段落（供核验 AI 是否误判）"
            )
        )
        quote_block = (
            f'<div class="wm-quote-box {css_sev}">'
            f'<span class="wm-quote-label">{q_lbl}</span>'
            f"{_esc(h.evidence_quote.strip())}</div>"
        )
    if h.raw_slang_excerpt and h.raw_slang_excerpt.strip():
        quote_block += (
            f'<div class="wm-quote-box" style="margin-top:5px;">'
            f'<span class="wm-quote-label">💬 社区原帖 / 黑话摘录</span>'
            f"{_esc(h.raw_slang_excerpt.strip())}</div>"
        )
    if not quote_block:
        quote_block = (
            '<div style="font-size:11.5px;color:#94A3B8;margin-top:4px;">'
            "（该条来自社区风评/黑名单摘要，未附正文原段）</div>"
        )

    note_prefix = "✨ 爽点说明：" if is_hl else "💡 判定补充："
    note_color = "#047857" if is_hl else "#475569"
    note_html = (
        f'<div style="font-size:11.8px;color:{note_color};margin-top:5px;">{note_prefix}{_esc(h.extra_note)}</div>'
        if h.extra_note
        else ""
    )
    urls_html = ""
    if h.source_urls:
        links = " ".join(
            f'<a href="{_esc(u)}" target="_blank" style="color:#2563EB;font-weight:700;text-decoration:none;margin-right:10px;">🔗 原帖来源 {i}</a>'
            for i, u in enumerate(h.source_urls[:4], start=1)
        )
        urls_html = f'<div style="font-size:11.8px;margin-top:6px;">{links}</div>'

    ch_pill = (
        f'<span class="wm-anchor-pill {css_sev}">📍 {_esc(h.chapter_or_ref)}</span>'
        if h.chapter_or_ref
        else ""
    )

    return (
        f'<div class="wm-hit-card {css_sev}">'
        f'<div class="wm-hit-head">'
        f'<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">'
        f'<span class="wm-anchor-pill {css_sev}">{sev_ico}</span>'
        f'<span style="font-size:13.2px;font-weight:800;color:#0F172A;">{idx}. {_esc(h.spoiler_free_tag)}</span>'
        f"{tier_html}"
        f"</div>"
        f'<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">'
        f"{ch_pill}"
        f'<code style="font-size:11px;color:#64748B;background:#F1F5F9;padding:1px 6px;border-radius:5px;">{_esc(h.rule_id)}</code>'
        f"</div></div>"
        f"{char_line}"
        f'<div class="wm-hit-summary">{_esc(h.detail_summary)}</div>'
        f"{quote_block}{note_html}{urls_html}</div>"
    )


def _map_b_hit_category(hit: RuleHit) -> str:
    """将 B 级隔离/已化解记录映射到最直观的分类卡片，方便就地点开核验（严格不计入雷达风险分）。"""
    if hit.rule_id == "B02_REJECTED_OR_COUNTERED_HARASS":
        return "boundary"
    if hit.rule_id == "B01_SIDE_CHAR_DARK_PAST":
        return "past_ex"
    if hit.rule_id == "B03_UNVERIFIED_RUMOR":
        return "meta_backstab"
    return classify_hit_category(hit)


def build_radar_and_categories_html(
    report: AuditReport,
    metrics: ReportVisualMetrics | None = None,
    *,
    spoiler_safe: bool = False,
    auto_open_top: bool = True,
) -> str:
    """构建「左：六维雷点雷达 + 三档越界标尺 ｜ 右：原地可点开查原文的 6 大类雷点明细卡（含 B 级已化解直达）」。"""
    m = metrics or analyze_report_visuals(report)
    radar_svg = build_radar_svg(m.categories, m.verdict_tone)

    # 仅保留真正需要留档核验的 B 级观察/憋屈/孤证记录；搭讪明确冷拒/禁触碰/果断反杀直接静默放行，不标为雷点也不画蛇添足标爽点
    _b_clean, b_obs_all = split_b_highlights_and_observed(report.b_hits)
    b_by_cat: dict[str, list[RuleHit]] = {}
    for bh in b_obs_all:
        b_by_cat.setdefault(_map_b_hit_category(bh), []).append(bh)

    b02_note = '<div style="margin-top:4px;color:#047857;">✅ 搭讪明确拒绝、禁非男主触碰或当场反杀均不属雷点，已静默放行（0 分），不污染越界雷达。</div>'

    # 风险高的排前面 → 零风险但含可点开 B 级观察记录的排中间 → 完全空白的绿色安全条排下面
    ordered_cats = sorted(
        m.categories,
        key=lambda c: (
            c.risk_score == 0,
            -c.risk_score,
            -c.s_count,
            -c.a_count,
            len(b_by_cat.get(c.definition.key, [])) == 0,
        ),
    )

    cat_blocks: list[str] = []
    first_hit_opened = False
    for cm in ordered_cats:
        cdef = cm.definition
        is_boundary = cdef.key == "boundary"
        cat_obs = b_by_cat.get(cdef.key, [])

        if cm.hits:
            taste_only_cat = cm.s_count == 0 and all(is_pure_taste_polarization_a05(h) for h in cm.hits)
            cls = "s" if cm.s_count > 0 else ("clean-b" if taste_only_cat else "a")
            bar_color = "#DC2626" if cm.s_count > 0 else ("#0284C7" if taste_only_cat else "#D97706")
            counts_bits: list[str] = []
            if cm.s_count:
                counts_bits.append(f"🔴 S×{cm.s_count}")
            if cm.a_count:
                counts_bits.append(f"📝 口味提示×{cm.a_count}" if taste_only_cat else f"🟡 A×{cm.a_count}")
            if cat_obs:
                counts_bits.append(f"🔵 观察×{len(cat_obs)}")
            stat_txt = " · ".join(counts_bits)

            tier_pill = ""
            if is_boundary and cm.max_boundary_tier > 0:
                tier_map = {
                    3: ("t3", "💀 最高三档·实质性行为/主动露出"),
                    2: ("t2", "🔴 最高二档·肢体触碰/暧昧"),
                    1: ("t1", "🟡 最高一档·被动走光"),
                }
                tcls, ttxt = tier_map.get(cm.max_boundary_tier, ("t1", "🟡 一档·被动走光"))
                tier_pill = f'<span class="wm-tier-pill {tcls}">{ttxt}</span>'

            tags_preview = (
                " · ".join(_esc(t) for t in cm.spoiler_free_tags[:3])
                if cm.spoiler_free_tags
                else _esc(cdef.description)
            )

            # 展开后的明细内容
            if spoiler_safe:
                body_inner = (
                    '<div style="font-size:12.5px;color:#475569;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:8px;padding:10px 12px;">'
                    "<b>🙈 当前处于防剧透模式：</b>已隐藏具体角色名、章节剧透与原文段落。"
                    f"<div style='margin-top:5px;'>无剧透雷点标签：{tags_preview}</div>"
                    '<div style="margin-top:5px;color:#2563EB;font-weight:700;">💡 关闭顶部的「防剧透模式」开关，即可直接在此卡片里核对触发雷点的原文段落。</div>'
                    "</div>"
                )
            else:
                sorted_hits = sorted(
                    cm.hits,
                    key=lambda h: (
                        0 if h.severity == "S" else 1,
                        -(classify_boundary_tier(h)[0] if is_boundary else 0),
                    ),
                )
                hit_cards = "".join(
                    _render_hit_evidence_card(h, idx, is_boundary=is_boundary)
                    for idx, h in enumerate(sorted_hits, start=1)
                )
                if cat_obs:
                    b_sub = "".join(
                        _render_hit_evidence_card(bh, idx, is_boundary=False)
                        for idx, bh in enumerate(cat_obs, start=1)
                    )
                    hit_cards += (
                        f'<div style="font-size:12px;font-weight:800;color:#1D4ED8;margin-top:6px;">'
                        f"🔵 同类 B 级隔离观察参考（不计入雷达风险 · 共 {len(cat_obs)} 条）</div>"
                        f"{b_sub}"
                    )
                body_inner = hit_cards

            should_open = auto_open_top and (not spoiler_safe) and (not first_hit_opened)
            if should_open:
                first_hit_opened = True
            details_open_tag = "<details open>" if should_open else "<details>"
            total_n = len(cm.hits) + len(cat_obs)
            hint_txt = f"展开 {total_n} 条原文明细 ▾" if not spoiler_safe else f"查看 {len(cm.hits)} 条标签 ▾"

            cat_blocks.append(
                f'<div class="wm-cat-acc {cls}">'
                f"{details_open_tag}"
                "<summary>"
                f'<div class="wm-acc-top">'
                f'<span class="wm-acc-title">{cdef.icon} {_esc(cdef.label)} '
                f'<span style="font-size:12px;font-weight:800;color:{bar_color};">({cm.risk_score}分)</span>'
                f"{tier_pill}</span>"
                f'<span style="display:inline-flex;align-items:center;gap:7px;flex-wrap:wrap;">'
                f'<span style="font-size:12px;font-weight:800;color:{bar_color};">{stat_txt}</span>'
                f'<span class="wm-acc-hint">{hint_txt}</span>'
                f"</span></div>"
                f'<div class="wm-bar-track" style="margin-bottom:5px;"><div class="wm-bar-fill" style="width:{max(6, cm.risk_score)}%;background:{bar_color};"></div></div>'
                f'<div class="wm-cat-tags">{tags_preview}</div>'
                "</summary>"
                f'<div class="wm-acc-body">{body_inner}</div>'
                "</details></div>"
            )
        elif cat_obs:
            # 零风险但含 B 级观察/憋屈/孤证记录 → 原地可点开查看核验
            b_hint_lbl = f"🔍 点开直达 {len(cat_obs)} 条 B 级观察参考 ▾"
            if spoiler_safe:
                b_tags = " · ".join(
                    dict.fromkeys(_esc(bh.spoiler_free_tag) for bh in cat_obs if bh.spoiler_free_tag)
                )
                b_body = (
                    '<div style="font-size:12.5px;color:#475569;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:8px;padding:10px 12px;">'
                    f"<b>🙈 防剧透模式：</b>共有 {len(cat_obs)} 条 B 级观察参考（0 风险）。标签：{b_tags or 'B 级观察记录'}。"
                    '<div style="margin-top:4px;color:#2563EB;font-weight:700;">💡 关闭顶部「严格防剧透模式」开关即可直接在此查看原文核验。</div>'
                    "</div>"
                )
            else:
                b_body = "".join(
                    _render_hit_evidence_card(bh, idx, is_boundary=False)
                    for idx, bh in enumerate(cat_obs, start=1)
                )
            cat_blocks.append(
                '<div class="wm-cat-acc clean-b">'
                "<details>"
                "<summary>"
                '<div class="wm-acc-top" style="margin-bottom:0;">'
                f'<span class="wm-acc-title" style="color:#065F46;">{cdef.icon} {_esc(cdef.label)} '
                f'<span style="font-weight:500;font-size:11.5px;color:#475569;">{_esc(cdef.description[:34])}</span></span>'
                '<span style="display:inline-flex;align-items:center;gap:7px;flex-wrap:wrap;">'
                f'<span class="wm-acc-hint">{b_hint_lbl}</span>'
                '<span style="font-size:12px;font-weight:800;color:#059669;">✅ 零风险 (0)</span>'
                "</span></div>"
                "</summary>"
                f'<div class="wm-acc-body">{b_body}</div>'
                "</details></div>"
            )
        else:
            cat_blocks.append(
                '<div class="wm-cat-clean">'
                f'<div style="font-size:13px;font-weight:800;color:#065F46;">{cdef.icon} {_esc(cdef.label)} '
                f'<span style="font-weight:500;font-size:11.5px;color:#475569;margin-left:6px;">{_esc(cdef.description[:36])}</span></div>'
                '<div style="display:flex;align-items:center;gap:6px;">'
                '<span style="font-size:12px;font-weight:800;color:#059669;">✅ 零风险 (0)</span></div>'
                "</div>"
            )

    sub_hint = "点开任意卡片（含已化解记录）原地直达原文段落核验" if not spoiler_safe else "防剧透模式 · 仅展示分类无剧透标签"
    return (
        _SHARED_CSS
        + '<div class="wm-wrap">'
        + '<div class="wm-grid-2">'
        + '<div class="wm-panel" style="align-self:start;">'
        + '<div class="wm-panel-title"><span>🕸️ 六维雷点风险雷达</span><span class="wm-panel-sub">本地 Python 矢量绘制 · 0=安全</span></div>'
        + radar_svg
        + '<div class="wm-tier-legend">'
        + '<b>📏 身体越界三档量级标尺：</b><br/>'
        + '<span class="wm-tier-pill t1" style="margin:2px 4px 2px 0;">一档·被动走光 (26~52)</span>'
        + '<span class="wm-tier-pill t2" style="margin:2px 4px 2px 0;">二档·非男主触碰 (74~88)</span>'
        + '<span class="wm-tier-pill t3" style="margin:2px 0;">三档·实质性行为/主动露出 (92~100)</span>'
        + b02_note
        + "</div></div>"
        + '<div class="wm-panel">'
        + f'<div class="wm-panel-title"><span>🧩 雷点分类速查与原文核验</span><span class="wm-panel-sub">{sub_hint}</span></div>'
        + f'<div class="wm-cat-stack">{"".join(cat_blocks)}</div>'
        + "</div></div></div>"
    )


def build_cross_media_and_isolated_html(report: AuditReport) -> str:
    """构建 Tab 3 的跨载体安全矩阵 & 作者前科可视化卡片。"""
    media_status_meta = {
        "SAFE": ("✅ 安全", "#047857"),
        "WARN": ("⚠️ 预警 / 差异", "#B45309"),
        "KILL": ("❌ 实锤爆雷", "#B91C1C"),
        "UNKNOWN": ("❓ 未检出 / 无载体", "#64748B"),
    }
    media_cards: list[str] = []
    for mv in report.media_matrix:
        st_lbl, st_clr = media_status_meta.get(mv.status, (mv.status, "#475569"))
        media_cards.append(
            f'<div class="wm-media-card {_esc(mv.status)}">'
            f'<div class="wm-media-name">{_esc(mv.media_format)}</div>'
            f'<div class="wm-media-status" style="color:{st_clr};">{st_lbl}</div>'
            f'<div class="wm-media-note">{_esc(mv.spoiler_free_note or "暂无异常说明")}</div>'
            f"</div>"
        )
    return (
        _SHARED_CSS
        + '<div class="wm-wrap"><div class="wm-panel">'
        + '<div class="wm-panel-title"><span>🌐 跨载体安全矩阵 & 作者前科</span>'
        + '<span class="wm-panel-sub">防止动画删减误导 / 画师场外背刺</span></div>'
        + f'<div style="font-size:13px;color:#334155;margin-bottom:8px;"><b>作者前科与场外创作：</b>{_esc(report.author_summary_spoiler_free or "暂未检索到明显场外背刺或前科记录。")}</div>'
        + (f'<div class="wm-media-grid">{"".join(media_cards)}</div>' if media_cards else '<div style="font-size:12.5px;color:#64748B;">暂无多载体对照记录。</div>')
        + "</div></div>"
    )


def _render_single_character_card_html(
    c: CharacterCardData,
    full_width: bool = False,
    show_evidence_drawer: bool = True,
) -> str:
    accent, _, _, _ = _TONE_COLORS.get(c.rating_tone, _TONE_COLORS["neutral"])
    tags_html = "".join(f'<span class="wm-tag-chip">{_esc(t)}</span>' for t in c.trait_tags)
    rf_items = (
        "".join(f"<li>🔴 {_esc(rf)}</li>" for rf in c.red_flags)
        if c.red_flags
        else '<li style="color:#059669;">未见明显越界或背刺雷点</li>'
    )
    hl_items = (
        "".join(f"<li>✅ {_esc(hl)}</li>" for hl in c.highlights)
        if c.highlights
        else '<li style="color:#64748B;">暂无额外亮点摘录</li>'
    )
    role_prefix = "👤 " if c.is_protagonist else "👩 "
    sub_label = "性格与行动力" if c.is_protagonist else "最终关系归宿"
    score_label = "男主观感分" if c.is_protagonist else "排他洁净度"
    extra_style = ' style="margin-bottom:14px;"' if full_width else ""
    alias_txt = f"（别名：{' / '.join(c.aliases[:3])}）" if c.aliases else ""

    # 个人命中数胶囊（仅计入真实雷点与 B 级观察；非雷点冷拒/禁触碰直接静默不展示）
    _c_clean, c_obs = split_b_highlights_and_observed(c.linked_b_hits)
    s_n, a_n, obs_n = len(c.linked_s_hits), len(c.linked_a_hits), len(c_obs)
    hit_badges: list[str] = []
    if s_n:
        hit_badges.append(f'<span class="wm-anchor-pill S">S×{s_n}</span>')
    if a_n:
        hit_badges.append(f'<span class="wm-anchor-pill A">A×{a_n}</span>')
    if obs_n:
        hit_badges.append(f'<span class="wm-anchor-pill B">观察×{obs_n}</span>')
    if not hit_badges and not c.is_protagonist:
        hit_badges.append('<span class="wm-pill pos" style="padding:2px 7px;font-size:11px;">✅ 0 雷点</span>')

    # 高危关联非男主对象
    ent_block = ""
    if c.non_mc_links:
        ent_pills = "".join(
            f'<span class="wm-ent-pill {sev}">× {_esc(ent)} ({cnt}次)</span>'
            for ent, cnt, sev in c.non_mc_links
        )
        ent_block = (
            '<div style="margin:6px 0 2px 0;font-size:11.5px;color:#475569;">'
            f'<b>⚡ 关联非男主对象：</b>{ent_pills}</div>'
        )

    # 精准章节雷点/爽点锚点定位条
    anchor_block = ""
    if c.chapter_anchors:
        anchor_pills = "".join(
            f'<span class="wm-anchor-pill {sev}">{"🔴" if sev == "S" else ("🟡" if sev == "A" else ("💚" if sev == "H" else "🔵"))} {_esc(ref)}·{_esc(cat)}</span>'
            for _num, ref, sev, cat in c.chapter_anchors[:10]
        )
        more_txt = (
            f'<span style="font-size:11px;color:#64748B;">等共 {len(c.chapter_anchors)} 处</span>'
            if len(c.chapter_anchors) > 10
            else ""
        )
        all_hl_only = all(sev == "H" for _num, _ref, sev, _cat in c.chapter_anchors)
        anchor_lbl = "💚 爽点定位：" if all_hl_only else "📍 雷点定位："
        anchor_block = (
            f'<div class="wm-anchor-row"><span style="font-size:11.5px;font-weight:800;color:#334155;">{anchor_lbl}</span>'
            f"{anchor_pills}{more_txt}</div>"
        )

    # 单角色专属证据折叠抽屉（仅展示真实雷点与 B 级观察）
    drawer_block = ""
    linked_all = [*c.linked_s_hits, *c.linked_a_hits, *c_obs]
    if show_evidence_drawer and linked_all:
        hit_rows: list[str] = []
        for idx_h, h in enumerate(linked_all[:12], start=1):
            sev_ico = {"S": "🔴", "A": "🟡", "B": "🔵"}.get(h.severity, "•")
            tier_badge = ""
            if classify_hit_category(h) == "boundary" and h.severity in ("S", "A"):
                t_num, t_lbl = classify_boundary_tier(h)
                tier_badge = f' <span class="wm-tier-pill t{t_num}">{_esc(t_lbl)}</span>'
            q_html = (
                f'<div class="wm-quote-box {h.severity}" style="margin-top:4px;padding:6px 9px;font-size:11.8px;">'
                f'<span class="wm-quote-label">📜 触发原文段落</span>{_esc(h.evidence_quote.strip())}</div>'
                if h.evidence_quote and h.evidence_quote.strip()
                else ""
            )
            hit_rows.append(
                f'<div class="wm-mini-hit"><b>{idx_h}. {sev_ico} {_esc(h.spoiler_free_tag)}</b>{tier_badge}'
                f' <span style="color:#64748B;">（{_esc(h.chapter_or_ref)}）</span>'
                f'<div>{_esc(h.detail_summary)}</div>{q_html}</div>'
            )
        drawer_stat_parts = [f"S×{s_n}", f"A×{a_n}"]
        if obs_n:
            drawer_stat_parts.append(f"观察×{obs_n}")
        drawer_block = (
            '<details class="wm-mini-drawer">'
            f"<summary>🔍 展开「{_esc(c.name)}」专属取证明细与原文段落（共 {len(linked_all)} 条 · {' / '.join(drawer_stat_parts)}）</summary>"
            f"{''.join(hit_rows)}</details>"
        )

    mini_radar_svg = build_character_mini_radar_svg(c, size_width=192 if full_width else 176)

    return (
        f'<div class="wm-char-card {c.rating_tone}"{extra_style}>'
        f'<div class="wm-char-head">'
        f'<div><div class="wm-char-name">{role_prefix}{_esc(c.name)}'
        f'<span style="font-size:11.5px;font-weight:500;color:#64748B;">{_esc(alias_txt)}</span></div>'
        f'<div class="wm-char-role">{_esc(c.role_position)}</div></div>'
        f'<div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">'
        f'{"".join(hit_badges)}'
        f'<span class="wm-badge {c.rating_tone}" style="font-size:12px;padding:3px 10px;">{_esc(c.rating_label)}</span>'
        f"</div></div>"
        f'<div class="wm-codex-body">'
        f"{mini_radar_svg}"
        f'<div class="wm-codex-main">'
        f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:7px;">'
        f'<span style="font-size:11.5px;font-weight:700;color:#475569;min-width:64px;">{score_label}</span>'
        f'<div class="wm-bar-track" style="flex:1;margin:0;height:8px;">'
        f'<div class="wm-bar-fill" style="width:{c.score}%;background:{accent};"></div></div>'
        f'<span style="font-size:12px;font-weight:800;color:{accent};min-width:44px;text-align:right;">{c.score}/100</span>'
        f"</div>"
        f'<div style="margin-bottom:4px;">{tags_html}</div>'
        f'<div class="wm-char-quote" style="border-left-color:{accent};"><b>风评评价：</b>{_esc(c.reputation_summary)}</div>'
        f'<div style="font-size:12px;color:#475569;"><b>{sub_label}：</b>{_esc(c.ending_or_agency)}</div>'
        f"{ent_block}"
        f"</div></div>"
        f"{anchor_block}"
        f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;border-top:1px dashed #E2E8F0;padding-top:7px;margin-top:6px;">'
        f'<div><div style="font-size:11.5px;font-weight:700;color:#991B1B;">⚠️ 雷点记录</div><ul class="wm-char-list">{rf_items}</ul></div>'
        f'<div><div style="font-size:11.5px;font-weight:700;color:#065F46;">✨ 爽点 / 亮点</div><ul class="wm-char-list">{hl_items}</ul></div>'
        f"</div>{drawer_block}</div>"
    )


def build_single_character_spotlight_html(card: CharacterCardData, max_chapter: int = 0) -> str:
    """构建单角色精准雷点定位聚焦面板（全宽图鉴卡 + 该角色专属章节时间轴 SVG）。"""
    card_html = _render_single_character_card_html(card, full_width=True, show_evidence_drawer=False)
    timeline_svg = build_character_timeline_svg(card, max_chapter=max_chapter)
    timeline_block = (
        f'<div class="wm-panel" style="margin-top:10px;">{timeline_svg}</div>'
        if timeline_svg
        else ""
    )
    return _SHARED_CSS + f'<div class="wm-wrap">{card_html}{timeline_block}</div>'


def build_character_gallery_html(report: AuditReport) -> str:
    """构建折叠区「感情线结局 + 男女主排雷图鉴（含迷你 5 维雷达、关联对象与精准章节定位）」HTML。"""
    dos = report.summary_dossier
    mc_card, heroine_cards = build_character_cards_data(report)
    if dos is None and mc_card is None and not heroine_cards:
        return ""

    all_cards = ([mc_card] if mc_card else []) + heroine_cards

    safe_cnt = sum(1 for c in heroine_cards if c.rating_tone == "safe")
    warn_cnt = sum(1 for c in heroine_cards if c.rating_tone == "warn")
    danger_cnt = sum(1 for c in heroine_cards if c.rating_tone == "danger")
    roster_pills = (
        '<div class="wm-pills" style="margin-bottom:10px;">'
        f'<span class="wm-pill pos">💎 纯爱排他：{safe_cnt} 人</span>'
        f'<span class="wm-pill a">⚠️ 微毒观察：{warn_cnt} 人</span>'
        f'<span class="wm-pill s">💣 踩雷重灾：{danger_cnt} 人</span>'
        f'<span class="wm-pill meta">📖 已收录图鉴：{len(all_cards)} 人</span>'
        "</div>"
    )

    rank_rows: list[str] = []
    for c in all_cards:
        accent, _, _, _ = _TONE_COLORS.get(c.rating_tone, _TONE_COLORS["neutral"])
        icon = "👤" if c.is_protagonist else "👩"
        s_badge = f" · S×{len(c.linked_s_hits)}" if c.linked_s_hits else ""
        rank_rows.append(
            f'<div class="wm-rank-row">'
            f'<div class="wm-rank-name">{icon} {_esc(c.name)}</div>'
            f'<div class="wm-rank-bar"><div class="wm-bar-fill" style="width:{c.score}%;background:{accent};"></div></div>'
            f'<div class="wm-rank-score" style="color:{accent};">{c.score}分 · {_esc(c.rating_label)}{s_badge}</div>'
            f"</div>"
        )

    ending_block = ""
    if dos is not None:
        ending_block = (
            '<div class="wm-ending-box">'
            f'<div style="font-size:14.5px;font-weight:800;color:#1E1B4B;margin-bottom:5px;">💍 结局类型：<code>{_esc(dos.ending_type)}</code></div>'
            f'<div style="font-size:13.5px;color:#0F172A;margin-bottom:4px;"><b>男主最后和谁在一起了：</b>{_esc(dos.final_partner_summary or "暂未明确")}</div>'
            + (f'<div style="font-size:13px;color:#334155;"><b>感情线总评：</b>{_esc(dos.overall_romance_verdict)}</div>' if dos.overall_romance_verdict else "")
            + "</div>"
        )

    heroine_html = (
        f'<div class="wm-char-grid">{"".join(_render_single_character_card_html(c) for c in heroine_cards)}</div>'
        if heroine_cards
        else '<div style="font-size:13px;color:#64748B;">暂未提取到主要女性角色风评档案。</div>'
    )

    relation_svg = build_character_relation_graph_svg(report)
    relation_block = (
        '<div class="wm-panel" style="margin-bottom:12px;">'
        '<div class="wm-panel-title"><span>🕸️ 主要角色关系星轨图谱</span>'
        '<span class="wm-panel-sub">本地矢量引擎按角色关联与排他度自动绘制（不依赖 AI 画图）</span></div>'
        f"{relation_svg}</div>"
        if relation_svg
        else ""
    )

    return (
        _SHARED_CSS
        + '<div class="wm-wrap">'
        + ending_block
        + relation_block
        + '<div class="wm-panel" style="margin-bottom:12px;">'
        + '<div class="wm-panel-title"><span>📊 全角色洁净度与风评总览</span><span class="wm-panel-sub">分值越高越纯爱排他 / 越爽快不憋屈</span></div>'
        + roster_pills
        + "".join(rank_rows)
        + "</div>"
        + ('<div style="font-size:14.5px;font-weight:800;color:#0F172A;margin:10px 0 6px 0;">👤 男主专属图鉴</div>' + _render_single_character_card_html(mc_card, full_width=True) if mc_card else "")
        + '<div style="font-size:14.5px;font-weight:800;color:#0F172A;margin:10px 0 6px 0;">📖 主要女主专属排雷图鉴（迷你 5 维雷达 + 精准章节定位）</div>'
        + heroine_html
        + "</div>"
    )


def group_hits_by_category(hits: list[RuleHit]) -> list[tuple[MineCategoryDef, list[RuleHit]]]:
    """将 S / A / B 取证明细按 6 大雷点类别分组展示。"""
    buckets: dict[str, list[RuleHit]] = {}
    for h in hits:
        ck = classify_hit_category(h)
        buckets.setdefault(ck, []).append(h)
    ordered: list[tuple[MineCategoryDef, list[RuleHit]]] = []
    for cdef in MINE_CATEGORIES:
        if cdef.key in buckets:
            ordered.append((cdef, buckets[cdef.key]))
    return ordered


# ---------------------------------------------------------------------------
# 5. 单文件可视化 HTML 报告导出（零外链依赖，双击即看）
# ---------------------------------------------------------------------------


def _render_html_hits_section(title: str, hits: list[RuleHit]) -> str:
    if not hits:
        return f"<details><summary>{_esc(title)}（0 条）</summary><p style='color:#64748B;font-size:13px;'>无命中条目。</p></details>"
    grouped = group_hits_by_category(hits)
    body: list[str] = []
    for cdef, items in grouped:
        body.append(
            f"<h4 style='margin:12px 0 6px 0;color:#0F172A;'>{cdef.icon} {_esc(cdef.label)}（{len(items)} 条）</h4>"
        )
        for idx, h in enumerate(items, start=1):
            chars = ""
            if h.female_char or h.non_mc_entity:
                chars = f"<div style='font-size:12px;color:#64748B;'>角色：{_esc(h.female_char or '-')} × 非男主对象：{_esc(h.non_mc_entity or '-')}</div>"
            quote = (
                f"<blockquote style='margin:6px 0;padding:6px 10px;background:#F8FAFC;border-left:3px solid #CBD5E1;font-size:12.5px;color:#334155;'>原文摘录：{_esc(h.evidence_quote)}</blockquote>"
                if h.evidence_quote
                else ""
            )
            urls = (
                "<div>"
                + " ".join(
                    f'<a href="{_esc(u)}" target="_blank" style="font-size:12px;margin-right:8px;">[来源{i}]</a>'
                    for i, u in enumerate(h.source_urls[:4], start=1)
                )
                + "</div>"
                if h.source_urls
                else ""
            )
            body.append(
                "<div style='border:1px solid #E2E8F0;border-radius:10px;padding:10px 12px;margin-bottom:8px;background:#FFFFFF;'>"
                f"<div style='font-weight:700;font-size:13.5px;'>{idx}. <code>{_esc(h.rule_id)}</code> · {_esc(h.spoiler_free_tag)}"
                f" <span style='font-weight:500;color:#64748B;font-size:12px;'>（{_esc(h.chapter_or_ref)}）</span></div>"
                f"{chars}<div style='font-size:13px;margin-top:4px;'>{_esc(h.detail_summary)}</div>{quote}"
                + (f"<div style='font-size:12px;color:#475569;margin-top:4px;'>补充：{_esc(h.extra_note)}</div>" if h.extra_note else "")
                + f"{urls}</div>"
            )
    return f"<details><summary>{_esc(title)}（共 {len(hits)} 条）</summary>{''.join(body)}</details>"


def render_html_report(report: AuditReport) -> str:
    """导出完整单文件可视化 HTML 体检报告（顶层一屏定生死严格零剧透，6 大类卡点开原地看原文段落，星轨关系图谱默认折叠）。"""
    metrics = analyze_report_visuals(report)
    hero_html = build_hero_overview_html(report, metrics, spoiler_safe=True)
    radar_cats_html = build_radar_and_categories_html(
        report,
        metrics,
        spoiler_safe=False,
        auto_open_top=False,
    )
    gallery_html = build_character_gallery_html(report)
    timeline_svg = build_chapter_timeline_svg(metrics)
    cross_media_html = build_cross_media_and_isolated_html(report)

    folded_parts: list[str] = []
    if gallery_html:
        folded_parts.append(
            "<details><summary>💞 [点击展开] 人物关系星轨图谱 & 男女主专属排雷图鉴</summary>"
            f"<div style='margin-top:10px;'>{gallery_html}</div></details>"
        )
    if timeline_svg:
        folded_parts.append(
            "<details><summary>📈 [点击展开] 全书雷点章节分布时间轴</summary>"
            f"<div style='margin-top:10px;'>{timeline_svg}</div></details>"
        )

    folded_parts.append(
        "<details><summary>🌐 [点击展开] 跨载体安全矩阵 & 作者前科</summary>"
        f"<div style='margin-top:10px;'>{cross_media_html}</div></details>"
    )
    _b_clean_exp, b_obs_exp = split_b_highlights_and_observed(report.b_hits)
    if b_obs_exp:
        folded_parts.append(
            _render_html_hits_section(
                "🔵 [点击展开] B 级隔离观察 / 憋屈与孤证参考（不计入雷达风险）",
                b_obs_exp,
            )
        )

    if report.web_sources:
        src_items = "".join(
            f"<li><code>[{_esc(s.get('community', '网页'))}]</code> "
            f'<a href="{_esc(s.get("url", ""))}" target="_blank">{_esc(s.get("title", s.get("url", "")))}</a></li>'
            for s in report.web_sources
        )
        folded_parts.append(
            f"<details><summary>🔗 [点击展开] 本次全网风评检索参考原帖（共 {len(report.web_sources)} 条）</summary>"
            f"<ol style='font-size:13px;line-height:1.7;'>{src_items}</ol></details>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>《{_esc(report.work_title)}》可视化排雷体检报告</title>
<style>
body {{ margin: 0; padding: 24px 16px; background: #F1F5F9; font-family: "Microsoft YaHei", "PingFang SC", sans-serif; color: #0F172A; }}
.page {{ max-width: 1080px; margin: 0 auto; }}
.page > details {{ background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; padding: 12px 16px; margin-bottom: 10px; }}
.page > details > summary {{ cursor: pointer; font-weight: 800; font-size: 14.5px; color: #0F172A; }}
.divider-title {{ font-size: 14.5px; font-weight: 800; color: #334155; margin: 18px 0 10px 0; }}
</style>
</head>
<body>
<div class="page">
{hero_html}
{radar_cats_html}
<div class="divider-title">🗂️ 深度扩展视图（星轨人物图谱 · 章节时间轴 · 跨载体与已化解记录）</div>
{"".join(folded_parts)}
<div style="text-align:center;font-size:12px;color:#94A3B8;margin-top:20px;">
Generated by 轻小说 / 漫画 / 动漫扫雷助手 (Work Minesweeper) · {_esc(report.generated_at)}
</div>
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 6. Pillow 零剧透一图流 PNG 分享卡（可发群/贴吧，严格不剧透）
# ---------------------------------------------------------------------------


def _load_cjk_font(size: int, bold: bool = False) -> Any:
    from PIL import ImageFont

    candidates: list[str] = []
    if os.name == "nt":
        win_fonts = Path(r"C:\Windows\Fonts")
        if bold:
            candidates.extend([str(win_fonts / "msyhbd.ttc"), str(win_fonts / "Dengb.ttf"), str(win_fonts / "simhei.ttf")])
        candidates.extend([str(win_fonts / "msyh.ttc"), str(win_fonts / "Deng.ttf"), str(win_fonts / "simsun.ttc")])
    else:
        candidates.extend(
            [
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ]
        )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text(text: str, font: Any, max_width: int, draw: Any) -> list[str]:
    lines: list[str] = []
    cur = ""
    for ch in text:
        if ch == "\n":
            if cur:
                lines.append(cur)
                cur = ""
            continue
        trial = cur + ch
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines or [""]


def render_spoiler_free_card_png(report: AuditReport, metrics: ReportVisualMetrics | None = None) -> bytes:
    """用 Pillow 生成 960px 宽、2x 抗锯齿超采样的「零剧透一图流排雷体检卡」PNG 字节流。"""
    from PIL import Image, ImageDraw

    m = metrics or analyze_report_visuals(report)
    scale = 2
    W, H = 960, 740
    img = Image.new("RGB", (W * scale, H * scale), "#F1F5F9")
    draw = ImageDraw.Draw(img, "RGBA")

    def S(v: float) -> int:
        return int(round(v * scale))

    accent, soft_bg, border_c, text_dark = _TONE_COLORS.get(m.verdict_tone, _TONE_COLORS["neutral"])

    f_title = _load_cjk_font(S(26), bold=True)
    f_h2 = _load_cjk_font(S(16), bold=True)
    f_body = _load_cjk_font(S(14), bold=False)
    f_body_b = _load_cjk_font(S(14), bold=True)
    f_small = _load_cjk_font(S(12), bold=False)
    f_score = _load_cjk_font(S(30), bold=True)

    # 主外卡背景
    draw.rounded_rectangle([S(20), S(20), S(W - 20), S(H - 20)], radius=S(20), fill="#FFFFFF", outline="#CBD5E1", width=S(1.5))

    # 顶部 Hero 区域
    draw.rounded_rectangle([S(36), S(36), S(W - 36), S(182)], radius=S(16), fill=soft_bg, outline=border_c, width=S(2))
    # 左侧安全分圆环
    gcx, gcy, gr = S(104), S(109), S(46)
    draw.ellipse([gcx - gr, gcy - gr, gcx + gr, gcy + gr], outline="#E2E8F0", width=S(10))
    if m.safety_score is not None:
        sweep = max(12, int(360 * m.safety_score / 100.0))
        draw.arc([gcx - gr, gcy - gr, gcx + gr, gcy + gr], start=-90, end=-90 + sweep, fill=accent, width=S(10))
        score_str = str(m.safety_score)
        sub_str = "安全指数"
    else:
        draw.arc([gcx - gr, gcy - gr, gcx + gr, gcy + gr], start=-90, end=0, fill=accent, width=S(10))
        score_str = "?"
        sub_str = "情报不足"
    draw.text((gcx, gcy - S(10)), score_str, fill=text_dark, font=f_score, anchor="mm")
    draw.text((gcx, gcy + S(18)), sub_str, fill="#64748B", font=f_small, anchor="mm")

    # 标题、定级与统计
    title_str = f"《{report.work_title}》"
    if len(title_str) > 22:
        title_str = title_str[:21] + "…》"
    draw.text((S(172), S(52)), title_str, fill="#0F172A", font=f_title)
    badge_clean = re.sub(r"[🔴🟡🟢]", "", derive_precise_verdict_badge(report)).strip()
    draw.rounded_rectangle([S(172), S(92), S(418), S(124)], radius=S(14), fill=accent)
    draw.text((S(295), S(108)), badge_clean[:18], fill="#FFFFFF", font=f_body_b, anchor="mm")

    _b_clean_png, b_obs_png = split_b_highlights_and_observed(report.b_hits)
    real_a_png = sum(1 for h in report.a_hits if not is_pure_taste_polarization_a05(h))
    counts_txt = (
        f"S级死刑: {report.radar_counts.get('S', 0)}   |   "
        f"A级微毒: {real_a_png}   |   "
        f"B级观察: {len(b_obs_png)}"
    )
    draw.text((S(436), S(100)), counts_txt, fill="#1E293B", font=f_body_b)

    meta_str = f"载体：{report.media_type_label or '全载体综合'}"
    if report.author_name:
        meta_str += f"  ·  作者：{report.author_name}"
    meta_str += f"  ·  规则 v{report.rules_version}"
    draw.text((S(172), S(142)), meta_str[:62], fill="#475569", font=f_small)

    # 中左：六维风险雷达图面板
    draw.rounded_rectangle([S(36), S(200), S(416), S(544)], radius=S(14), fill="#F8FAFC", outline="#E2E8F0", width=S(1.5))
    draw.text((S(54), S(214)), "六维雷点风险雷达（严格零剧透）", fill="#0F172A", font=f_h2)

    rcx, rcy, rmax = S(226), S(388), S(102)
    n = len(m.categories)

    def _rpt(idx: int, ratio: float) -> tuple[int, int]:
        ang = -math.pi / 2 + 2 * math.pi * idx / n
        return int(rcx + rmax * ratio * math.cos(ang)), int(rcy + rmax * ratio * math.sin(ang))

    for ring in (0.25, 0.5, 0.75, 1.0):
        pts = [_rpt(i, ring) for i in range(n)]
        draw.polygon(pts, fill="#FFFFFF" if ring == 1.0 else None, outline="#CBD5E1" if ring == 1.0 else "#E2E8F0")
    for i in range(n):
        draw.line([(rcx, rcy), _rpt(i, 1.0)], fill="#E2E8F0", width=S(1))

    poly = [_rpt(i, max(0.08, c.risk_score / 100.0) if c.risk_score > 0 else 0.05) for i, c in enumerate(m.categories)]
    hex_c = accent.lstrip("#")
    rgba_fill = (int(hex_c[0:2], 16), int(hex_c[2:4], 16), int(hex_c[4:6], 16), 60)
    draw.polygon(poly, fill=rgba_fill, outline=accent)
    for i, c in enumerate(m.categories):
        px, py = poly[i]
        d_clr = "#DC2626" if c.s_count > 0 else ("#D97706" if c.a_count > 0 else ("#3B82F6" if c.b_count > 0 else "#10B981"))
        draw.ellipse([px - S(5), py - S(5), px + S(5), py + S(5)], fill=d_clr, outline="#FFFFFF", width=S(1.5))
        lx, ly = _rpt(i, 1.30)
        lbl = c.definition.short_label + (f"({c.risk_score})" if c.risk_score > 0 else "")
        draw.text((lx, ly), lbl, fill="#334155", font=f_small, anchor="mm")

    # 中右：6 大类风险条
    draw.rounded_rectangle([S(432), S(200), S(W - 36), S(544)], radius=S(14), fill="#FFFFFF", outline="#E2E8F0", width=S(1.5))
    draw.text((S(452), S(214)), "雷点归类体检明细", fill="#0F172A", font=f_h2)

    y_cur = 250
    for c in m.categories:
        bar_c = "#DC2626" if c.s_count > 0 else ("#D97706" if c.a_count > 0 else ("#3B82F6" if c.b_count > 0 else "#10B981"))
        st_txt = (
            f"S:{c.s_count} A:{c.a_count}"
            if (c.s_count or c.a_count)
            else (f"B:{c.b_count} (隔离)" if c.b_count else "安全")
        )
        draw.text((S(452), S(y_cur)), c.definition.label, fill="#0F172A", font=f_body_b)
        draw.text((S(W - 56), S(y_cur)), st_txt, fill=bar_c, font=f_small, anchor="ra")
        bx1, bx2 = S(452), S(W - 56)
        by1, by2 = S(y_cur + 23), S(y_cur + 33)
        draw.rounded_rectangle([bx1, by1, bx2, by2], radius=S(5), fill="#E2E8F0")
        if c.risk_score > 0:
            fw = max(S(10), int((bx2 - bx1) * c.risk_score / 100.0))
            draw.rounded_rectangle([bx1, by1, bx1 + fw, by2], radius=S(5), fill=bar_c)
        y_cur += 47

    # 底部：无剧透建议 + 爽点 + 水印
    draw.rounded_rectangle([S(36), S(560), S(W - 36), S(682)], radius=S(14), fill="#F8FAFC", outline="#E2E8F0", width=S(1.5))
    advice_clean = "入坑建议：" + report.spoiler_free_advice
    wrapped = _wrap_text(advice_clean, f_body, S(W - 108), draw)[:3]
    for idx_l, line in enumerate(wrapped):
        draw.text((S(54), S(574 + idx_l * 24)), line, fill="#1E293B", font=f_body)

    if report.positive_signals:
        pos_str = "爽点 / 正面信号：" + "  ·  ".join(report.positive_signals[:3])
        draw.text((S(54), S(652)), pos_str[:70], fill="#047857", font=f_small)

    draw.text(
        (S(W / 2), S(702)),
        f"严格零剧透一图流排雷体检卡 · 轻小说/漫画/动漫扫雷助手 (Work Minesweeper) · {report.generated_at[:10]}",
        fill="#94A3B8",
        font=f_small,
        anchor="mm",
    )

    out_img = img.resize((W, H), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out_img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 7. 历史作品纯爱度排行榜引擎 & 可视化榜单组件（严格零剧透）
# ---------------------------------------------------------------------------


@dataclass
class LeaderboardEntry:
    report_id: int
    rank: int
    work_title: str
    author_name: str
    media_type: str
    media_type_label: str
    pure_love_score: int | None  # 0~100，越高越纯爱安全；None 表示情报不足
    verdict: str  # GREEN / YELLOW / RED
    verdict_badge: str
    verdict_tone: str  # safe / warn / danger / neutral
    s_count: int
    a_count: int
    b_count: int
    top_risk_label: str  # 零剧透最高雷区（如 💔 感情背叛 / NTR 或 ✨ 全维度安全）
    scanned_at: str
    scan_count_for_work: int = 1
    report: AuditReport | None = None
    markdown_text: str = ""


def build_history_leaderboard(
    rows: list[tuple[int, str, AuditReport, str]],
    *,
    dedup_latest: bool = True,
    sort_by: str = "pure_desc",
    search_query: str = "",
    verdict_filter: str = "ALL",
    media_filter: str = "ALL",
) -> list[LeaderboardEntry]:
    """将 SQLite 历史报告构建为按「纯爱度从高到低」排名的零剧透排行榜。"""
    from minesweeper.storage.database import normalize_name

    # 统计每部作品的历史扫描次数，并按需去重（rows 本身按 id DESC 传入，首条即最新）
    work_counts: dict[str, int] = {}
    for _rid, _ts, rep, _md in rows:
        nk = normalize_name(rep.work_title) or rep.work_title.strip()
        work_counts[nk] = work_counts.get(nk, 0) + 1

    seen_works: set[str] = set()
    entries: list[LeaderboardEntry] = []
    q_l = search_query.strip().lower()

    for rid, ts, rep, md in rows:
        nk = normalize_name(rep.work_title) or rep.work_title.strip()
        if dedup_latest:
            if nk in seen_works:
                continue
            seen_works.add(nk)

        if q_l and q_l not in rep.work_title.lower() and q_l not in (rep.author_name or "").lower():
            continue
        if verdict_filter != "ALL" and rep.verdict != verdict_filter:
            continue
        if media_filter != "ALL" and (rep.media_type or "mixed") != media_filter:
            continue

        metrics = analyze_report_visuals(rep)
        _b_clean_lb, b_obs_lb = split_b_highlights_and_observed(rep.b_hits)
        real_a_lb = [h for h in rep.a_hits if not is_pure_taste_polarization_a05(h)]
        taste_a_lb = [h for h in rep.a_hits if is_pure_taste_polarization_a05(h)]
        top_cat = max(metrics.categories, key=lambda c: (c.risk_score, c.s_count, c.a_count))
        if metrics.safety_score is None:
            top_risk_label = "❓ 情报不足待复核"
        elif top_cat.risk_score == 0:
            top_risk_label = "✨ 全维度零雷点"
        elif not rep.s_hits and not real_a_lb and taste_a_lb:
            top_risk_label = "📝 仅题材压抑/口味提示（零雷点）"
        elif top_cat.s_count == 0 and top_cat.a_count == 0:
            top_risk_label = f"🛡️ 仅 B 级观察（{top_cat.definition.short_label}）"
        else:
            top_risk_label = f"{top_cat.definition.icon} {top_cat.definition.label}"

        precise_badge = derive_precise_verdict_badge(rep)
        effective_verdict = (
            "GREEN"
            if (metrics.verdict_tone == "safe" and not rep.s_hits)
            else rep.verdict
        )
        entries.append(
            LeaderboardEntry(
                report_id=rid,
                rank=0,
                work_title=rep.work_title,
                author_name=rep.author_name or "",
                media_type=rep.media_type or "mixed",
                media_type_label=rep.media_type_label or "全载体综合",
                pure_love_score=metrics.safety_score,
                verdict=effective_verdict,
                verdict_badge=precise_badge,
                verdict_tone=metrics.verdict_tone,
                s_count=len(rep.s_hits),
                a_count=len(real_a_lb),
                b_count=len(b_obs_lb),
                top_risk_label=top_risk_label,
                scanned_at=str(rep.generated_at or ts)[:16],
                scan_count_for_work=work_counts.get(nk, 1),
                report=rep,
                markdown_text=md,
            )
        )

    if sort_by == "pure_asc":
        # 核爆踩雷榜：纯爱度最低、S 级最多排最前；情报不足垫底
        entries.sort(
            key=lambda e: (
                e.pure_love_score is None,
                e.pure_love_score if e.pure_love_score is not None else 999,
                -e.s_count,
                -e.a_count,
                -e.report_id,
            )
        )
    elif sort_by == "recent":
        entries.sort(key=lambda e: -e.report_id)
    else:
        # 默认：纯爱度越高排名越靠前（同分 S 少优先 → A 少优先 → B 少优先；情报不足排末尾）
        entries.sort(
            key=lambda e: (
                e.pure_love_score is None,
                -(e.pure_love_score if e.pure_love_score is not None else -1),
                e.s_count,
                e.a_count,
                e.b_count,
                -e.report_id,
            )
        )

    for idx, entry in enumerate(entries, start=1):
        entry.rank = idx
    return entries


def build_leaderboard_summary_html(entries: list[LeaderboardEntry]) -> str:
    """渲染排行榜顶部统计概览条（已收录数、红黄绿分布、平均纯爱度）。"""
    total = len(entries)
    green_n = sum(1 for e in entries if e.verdict == "GREEN" and e.pure_love_score is not None)
    yellow_n = sum(1 for e in entries if e.verdict == "YELLOW" and e.pure_love_score is not None)
    red_n = sum(1 for e in entries if e.verdict == "RED")
    scored = [e.pure_love_score for e in entries if e.pure_love_score is not None]
    avg_score = round(sum(scored) / len(scored)) if scored else 0

    return (
        _SHARED_CSS
        + '<div class="wm-wrap" style="margin-bottom:10px;">'
        + '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;">'
        + f'<div class="wm-panel" style="padding:11px 14px;text-align:center;"><div style="font-size:11.5px;color:#64748B;font-weight:700;">📚 榜单作品</div><div style="font-size:22px;font-weight:800;color:#0F172A;">{total}</div></div>'
        + f'<div class="wm-panel" style="padding:11px 14px;text-align:center;border-color:#A7F3D0;background:#F0FDF4;"><div style="font-size:11.5px;color:#065F46;font-weight:700;">🟢 放心冲</div><div style="font-size:22px;font-weight:800;color:#059669;">{green_n}</div></div>'
        + f'<div class="wm-panel" style="padding:11px 14px;text-align:center;border-color:#FDE68A;background:#FFFBEB;"><div style="font-size:11.5px;color:#92400E;font-weight:700;">🟡 谨慎入坑</div><div style="font-size:22px;font-weight:800;color:#D97706;">{yellow_n}</div></div>'
        + f'<div class="wm-panel" style="padding:11px 14px;text-align:center;border-color:#FECACA;background:#FEF2F2;"><div style="font-size:11.5px;color:#991B1B;font-weight:700;">🔴 核爆避雷</div><div style="font-size:22px;font-weight:800;color:#DC2626;">{red_n}</div></div>'
        + f'<div class="wm-panel" style="padding:11px 14px;text-align:center;border-color:#C7D2FE;background:#EEF2FF;"><div style="font-size:11.5px;color:#3730A3;font-weight:700;">💘 平均纯爱度</div><div style="font-size:22px;font-weight:800;color:#4338CA;">{avg_score}<span style="font-size:12px;font-weight:600;">/100</span></div></div>'
        + "</div></div>"
    )


def build_leaderboard_row_html(entry: LeaderboardEntry, is_selected: bool = False) -> str:
    """渲染单条排行榜可视化卡片（含排名奖牌、纯爱度进度条、零剧透主雷区与计数）。"""
    accent, soft_bg, border_c, text_dark = _TONE_COLORS.get(entry.verdict_tone, _TONE_COLORS["neutral"])
    medal_map = {1: "🥇", 2: "🥈", 3: "🥉"}
    rank_badge = medal_map.get(entry.rank, f"#{entry.rank}")
    rank_bg = (
        "#FEF3C7" if entry.rank == 1 else ("#F1F5F9" if entry.rank == 2 else ("#FFEDD5" if entry.rank == 3 else "#F8FAFC"))
    )
    rank_color = "#B45309" if entry.rank <= 3 else "#475569"

    score_val = entry.pure_love_score
    score_num = f"{score_val}" if score_val is not None else "?"
    score_bar_w = max(5, score_val) if score_val is not None else 0
    pure_label = (
        "💎 纯爱神作区"
        if (score_val is not None and score_val >= 85)
        else (
            "⚠️ 微毒观望区"
            if (score_val is not None and score_val >= 48)
            else ("💣 核爆高危区" if score_val is not None else "❓ 情报不足")
        )
    )

    sel_style = (
        "border:2px solid #2563EB;box-shadow:0 0 0 3px rgba(37,99,235,0.12);background:#F8FAFF;"
        if is_selected
        else f"border:1.2px solid {border_c};background:#FFFFFF;"
    )
    author_bit = f" · {_esc(entry.author_name)}" if entry.author_name else ""
    ver_bit = f" · 扫过 {entry.scan_count_for_work} 次" if entry.scan_count_for_work > 1 else ""

    return (
        _SHARED_CSS
        + f'<div class="wm-wrap"><div style="display:flex;align-items:center;gap:14px;border-radius:13px;padding:11px 15px;{sel_style}flex-wrap:wrap;">'
        # 排名勋章
        + f'<div style="width:44px;height:44px;border-radius:12px;background:{rank_bg};color:{rank_color};'
        + 'display:flex;align-items:center;justify-content:center;font-size:18px;font-weight:800;flex-shrink:0;border:1px solid #E2E8F0;">'
        + f"{rank_badge}</div>"
        # 作品名、作者、载体与主雷区
        + '<div style="flex:1.6;min-width:210px;">'
        + '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
        + f'<span style="font-size:15.5px;font-weight:800;color:#0F172A;">《{_esc(entry.work_title)}》</span>'
        + f'<span class="wm-badge {entry.verdict_tone}" style="font-size:11px;padding:2px 8px;">{_esc(entry.verdict_badge)}</span>'
        + "</div>"
        + f'<div style="font-size:11.5px;color:#64748B;margin-top:3px;">{_esc(entry.media_type_label)}{author_bit}{ver_bit} ｜ {_esc(entry.scanned_at)}</div>'
        + f'<div style="font-size:11.5px;color:#475569;margin-top:3px;">主雷区：<b>{_esc(entry.top_risk_label)}</b></div>'
        + "</div>"
        # 纯爱度进度条 + 分值
        + '<div style="flex:1.15;min-width:175px;">'
        + '<div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:4px;">'
        + f'<span style="font-size:11.5px;font-weight:700;color:{text_dark};">{pure_label}</span>'
        + f'<span style="font-size:17px;font-weight:900;color:{accent};">{score_num}<span style="font-size:11px;font-weight:600;color:#64748B;">/100</span></span>'
        + "</div>"
        + f'<div class="wm-bar-track" style="height:9px;margin:0;"><div class="wm-bar-fill" style="width:{score_bar_w}%;background:{accent};"></div></div>'
        + '<div style="display:flex;gap:6px;margin-top:5px;">'
        + f'<span class="wm-anchor-pill S">S×{entry.s_count}</span>'
        + f'<span class="wm-anchor-pill A">A×{entry.a_count}</span>'
        + f'<span class="wm-anchor-pill B">B×{entry.b_count}</span>'
        + "</div></div>"
        + "</div></div>"
    )


def _build_mini_score_ring_svg(
    score: int | None,
    tone: str,
    size: int = 56,
    *,
    ring_color_override: str = "",
) -> str:
    """生成排行榜卡片的环形纯爱度评分仪 SVG。"""
    accent, soft_bg, _, text_dark = _TONE_COLORS.get(tone, _TONE_COLORS["neutral"])
    stroke_c = ring_color_override or accent
    r = 21.0
    circ = 2 * math.pi * r
    if score is None:
        dash_off = circ * 0.75
        txt = "?"
    else:
        pct = max(0.0, min(100.0, float(score))) / 100.0
        dash_off = circ * (1.0 - pct)
        txt = str(score)
    font_sz = 17 if size >= 64 else (16 if size >= 48 else 15)
    return (
        f'<svg viewBox="0 0 56 56" width="{size}" height="{size}" style="display:block;flex-shrink:0;" xmlns="http://www.w3.org/2000/svg">'
        f'<circle cx="28" cy="28" r="25" fill="{soft_bg}"/>'
        f'<circle cx="28" cy="28" r="{r:.1f}" fill="none" stroke="#E2E8F0" stroke-width="5.2"/>'
        f'<circle cx="28" cy="28" r="{r:.1f}" fill="none" stroke="{stroke_c}" stroke-width="5.2" '
        f'stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="{dash_off:.2f}" '
        f'transform="rotate(-90 28 28)"/>'
        f'<text x="28" y="33" text-anchor="middle" font-size="{font_sz}" font-weight="900" fill="{text_dark}" '
        f'font-family="Microsoft YaHei, PingFang SC, sans-serif">{txt}</text>'
        "</svg>"
    )


def build_hall_of_fame_header_html(podium_count: int = 3) -> str:
    """渲染纯爱殿堂 TOP 3 顶部暗金星幕荣耀横幅，强化前三名稀缺含金量与殿堂仪式感。"""
    top_label = f"TOP {podium_count}" if podium_count < 3 else "TOP 3"
    return (
        _SHARED_CSS
        + '<div class="wm-wrap" style="margin:6px 0 12px 0;">'
        + '<div style="position:relative;overflow:hidden;border-radius:16px;'
        + 'background:linear-gradient(135deg,#0F172A 0%,#1E1B4B 52%,#3B2206 100%);'
        + 'border:1.5px solid rgba(245,158,11,0.55);'
        + 'box-shadow:0 10px 28px rgba(15,23,42,0.18), inset 0 1px 0 rgba(254,243,199,0.22);'
        + 'padding:14px 20px;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;">'
        + '<div style="display:flex;align-items:center;gap:12px;">'
        + '<div style="width:42px;height:42px;border-radius:12px;'
        + 'background:linear-gradient(145deg,#FDE68A,#F59E0B);color:#78350F;'
        + 'display:flex;align-items:center;justify-content:center;font-size:22px;'
        + 'box-shadow:0 4px 14px rgba(245,158,11,0.45);flex-shrink:0;">🏛️</div>'
        + "<div>"
        + f'<div style="font-size:17px;font-weight:900;letter-spacing:0.6px;color:#FEF3C7;">纯爱殿堂 · {top_label} 荣耀金榜</div>'
        + '<div style="font-size:12px;color:#CBD5E1;margin-top:2px;">历经严苛排雷铁律淬炼仍稳居榜首的高含金量纯爱净土</div>'
        + "</div></div>"
        + '<div style="display:flex;align-items:center;gap:8px;">'
        + '<span style="font-size:11px;font-weight:800;padding:4px 11px;border-radius:999px;'
        + 'background:rgba(245,158,11,0.18);color:#FDE68A;border:1px solid rgba(251,191,36,0.45);">👑 殿堂席位 · 含金量认证</span>'
        + "</div></div></div>"
    )


def build_leaderboard_card_html(
    entry: LeaderboardEntry,
    *,
    is_selected: bool = False,
    podium: bool = False,
    compact: bool = False,
) -> str:
    """渲染排行榜单卡：
    - podium=True：殿堂级 TOP 3 错落荣耀领奖台大卡（金/银/铜专属渐变光晕、王冠绶带与阶梯高度）；
    - compact=True（或 podium=False）：精巧紧凑横向小卡（高度缩小一半以上，一屏轻松扫览多本作品）。
    """
    accent, soft_bg, border_c, text_dark = _TONE_COLORS.get(entry.verdict_tone, _TONE_COLORS["neutral"])
    score_val = entry.pure_love_score
    score_bar_w = max(5, score_val) if score_val is not None else 0
    media_short = {
        "novel": "📖 轻小说",
        "manga": "🖼️ 漫画",
        "anime": "🎬 动漫",
        "game": "🎮 Galgame",
        "mixed": "🌐 综合",
    }.get(entry.media_type, "📖 作品")
    author_bit = f" · {_esc(_shorten_label(entry.author_name, 8))}" if entry.author_name else ""
    short_badge = re.sub(r"[（(][^）)]*[）)]", "", entry.verdict_badge).strip()
    is_clean = entry.s_count == 0 and entry.a_count == 0 and score_val is not None
    risk_bg = "#ECFDF5" if is_clean else ("#FFFBEB" if entry.s_count == 0 else "#FEF2F2")
    risk_fg = "#065F46" if is_clean else ("#92400E" if entry.s_count == 0 else "#991B1B")

    # ------------------------------------------------------------------
    # 1. 殿堂级 TOP 3 荣耀领奖台卡（#1 黄金王座最高最闪耀，#2 白银殿堂，#3 古铜殿堂）
    # ------------------------------------------------------------------
    if podium and entry.rank in (1, 2, 3):
        podium_themes = {
            1: (
                "👑",
                "TOP 1 · 纯爱冠军",
                "✦ 殿堂首席 · 纯爱标杆 ✦",
                "linear-gradient(155deg,#FEF3C7 0%,#FFFBEB 42%,#FFFFFF 100%)",
                "linear-gradient(90deg,#B45309 0%,#F59E0B 50%,#D97706 100%)",
                "#F59E0B",
                "#78350F",
                "0 14px 32px rgba(245,158,11,0.22), inset 0 1px 0 rgba(255,255,255,0.92)",
                0,
                74,
                "16.5px",
            ),
            2: (
                "🥈",
                "TOP 2 · 纯爱亚军",
                "✧ 白银殿堂 · 荣誉亚席 ✧",
                "linear-gradient(155deg,#E0E7FF 0%,#F8FAFC 46%,#FFFFFF 100%)",
                "linear-gradient(90deg,#4338CA 0%,#6366F1 55%,#818CF8 100%)",
                "#6366F1",
                "#312E81",
                "0 10px 24px rgba(99,102,241,0.15), inset 0 1px 0 rgba(255,255,255,0.9)",
                18,
                64,
                "15px",
            ),
            3: (
                "🥉",
                "TOP 3 · 纯爱季军",
                "✧ 曜铜殿堂 · 荣光季席 ✧",
                "linear-gradient(155deg,#FFEDD5 0%,#FFF7ED 46%,#FFFFFF 100%)",
                "linear-gradient(90deg,#9A3412 0%,#EA580C 55%,#FB923C 100%)",
                "#EA580C",
                "#7C2D12",
                "0 10px 22px rgba(234,88,12,0.14), inset 0 1px 0 rgba(255,255,255,0.9)",
                28,
                62,
                "15px",
            ),
        }
        (
            m_ico,
            m_lbl,
            pedestal_txt,
            bg_css,
            ribbon_bg,
            frame_c,
            sub_fg,
            shadow_css,
            top_offset,
            ring_sz,
            title_sz,
        ) = podium_themes[entry.rank]

        sel_css = (
            "border:2.2px solid #2563EB;box-shadow:0 0 0 4px rgba(37,99,235,0.16),0 14px 30px rgba(37,99,235,0.18);"
            if is_selected
            else f"border:1.8px solid {frame_c};box-shadow:{shadow_css};"
        )
        ring_svg = _build_mini_score_ring_svg(
            score_val,
            entry.verdict_tone,
            size=ring_sz,
            ring_color_override=frame_c if entry.rank == 1 and is_clean else "",
        )
        podium_risk_lbl = "✨ 零硬雷纯爱净土" if is_clean else entry.top_risk_label

        return (
            _SHARED_CSS
            + f'<div class="wm-wrap" style="margin-top:{top_offset}px;margin-bottom:6px;">'
            + f'<div style="border-radius:18px;overflow:hidden;background:{bg_css};{sel_css}">'
            # 顶部殿堂荣耀绶带
            + f'<div style="background:{ribbon_bg};color:#FFFFFF;padding:7px 14px;display:flex;justify-content:space-between;align-items:center;gap:6px;">'
            + f'<span style="font-size:12px;font-weight:900;letter-spacing:0.4px;">{m_ico} {m_lbl}</span>'
            + f'<span style="font-size:10.5px;font-weight:700;padding:2px 8px;border-radius:999px;background:rgba(255,255,255,0.2);color:#FFFFFF;">{media_short}</span>'
            + "</div>"
            # 主体内容
            + '<div style="padding:14px 15px 12px 15px;">'
            + '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px;">'
            + '<div style="min-width:0;flex:1;">'
            + f'<div style="font-size:{title_sz};font-weight:900;color:#0F172A;line-height:1.35;min-height:44px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;" title="{_esc(entry.work_title)}">《{_esc(entry.work_title)}》</div>'
            + f'<div style="font-size:11px;color:#64748B;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{_esc(entry.scanned_at[:10])}{author_bit}</div>'
            + "</div>"
            + f'<div style="padding:3px;border-radius:999px;background:rgba(255,255,255,0.85);box-shadow:0 3px 10px rgba(15,23,42,0.08);">{ring_svg}</div>'
            + "</div>"
            # 结论胶囊 + 进度条
            + '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:7px;flex-wrap:wrap;">'
            + f'<span class="wm-badge {entry.verdict_tone}" style="font-size:11px;padding:2px 9px;">{_esc(short_badge)}</span>'
            + (f'<span style="font-size:10.5px;font-weight:700;color:{sub_fg};">扫过 {entry.scan_count_for_work} 次</span>' if entry.scan_count_for_work > 1 else "")
            + "</div>"
            + f'<div class="wm-bar-track" style="height:7px;margin:0 0 8px 0;"><div class="wm-bar-fill" style="width:{score_bar_w}%;background:{accent};"></div></div>'
            + f'<div style="font-size:11.5px;font-weight:700;color:{risk_fg};background:{risk_bg};padding:5px 9px;border-radius:9px;margin-bottom:9px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="{_esc(podium_risk_lbl)}">{_esc(podium_risk_lbl)}</div>'
            + '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">'
            + '<div style="display:flex;gap:5px;flex-wrap:wrap;">'
            + f'<span class="wm-anchor-pill S">S×{entry.s_count}</span>'
            + f'<span class="wm-anchor-pill A">A×{entry.a_count}</span>'
            + f'<span class="wm-anchor-pill B">B×{entry.b_count}</span>'
            + "</div>"
            + f'<span style="font-size:10px;font-weight:800;color:{sub_fg};letter-spacing:0.3px;">{pedestal_txt}</span>'
            + "</div>"
            + "</div></div></div>"
        )

    # ------------------------------------------------------------------
    # 2. 精巧紧凑下榜小卡（缩小体积与留白，一屏可快速扫览更多作品）
    # ------------------------------------------------------------------
    rank_ico = {1: "🥇", 2: "🥈", 3: "🥉"}.get(entry.rank, f"#{entry.rank}")
    ring_svg = _build_mini_score_ring_svg(score_val, entry.verdict_tone, size=42)
    sel_css = (
        "border:1.8px solid #2563EB;box-shadow:0 4px 12px rgba(37,99,235,0.14);background:#F8FAFF;"
        if is_selected
        else f"border:1px solid {border_c};box-shadow:0 1px 4px rgba(15,23,42,0.04);background:#FFFFFF;"
    )
    risk_short = _shorten_label(entry.top_risk_label, 18)

    return (
        _SHARED_CSS
        + '<div class="wm-wrap" style="margin-bottom:4px;">'
        + f'<div style="display:flex;align-items:center;gap:10px;border-radius:12px;{sel_css}border-left:4px solid {accent};padding:8px 11px;">'
        # 左侧名次 + 迷你环形纯爱分仪
        + f'<div style="width:30px;text-align:center;font-size:12px;font-weight:900;color:#475569;flex-shrink:0;">{rank_ico}</div>'
        + f"<div>{ring_svg}</div>"
        # 右侧两行极简信息
        + '<div style="min-width:0;flex:1;">'
        + '<div style="display:flex;align-items:center;gap:6px;margin-bottom:4px;">'
        + f'<span style="font-size:13.5px;font-weight:800;color:#0F172A;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1;min-width:0;" title="{_esc(entry.work_title)}">《{_esc(entry.work_title)}》</span>'
        + f'<span class="wm-badge {entry.verdict_tone}" style="font-size:10px;padding:1px 7px;flex-shrink:0;">{_esc(short_badge)}</span>'
        + "</div>"
        + '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;">'
        + '<div style="display:flex;align-items:center;gap:4px;min-width:0;flex:1;overflow:hidden;">'
        + f'<span style="font-size:10px;font-weight:700;padding:1px 6px;border-radius:999px;background:#F1F5F9;color:#475569;flex-shrink:0;">{media_short}</span>'
        + f'<span class="wm-anchor-pill S" style="font-size:10px;padding:1px 5px;">S×{entry.s_count}</span>'
        + f'<span class="wm-anchor-pill A" style="font-size:10px;padding:1px 5px;">A×{entry.a_count}</span>'
        + f'<span style="font-size:10.5px;font-weight:700;color:{risk_fg};background:{risk_bg};padding:1px 6px;border-radius:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="{_esc(entry.top_risk_label)}">{_esc(risk_short)}</span>'
        + "</div>"
        + f'<span style="font-size:10px;color:#94A3B8;flex-shrink:0;">{_esc(entry.scanned_at[:10])}{author_bit}</span>'
        + "</div>"
        + "</div>"
        + "</div></div>"
    )


def render_leaderboard_html_page(entries: list[LeaderboardEntry]) -> str:
    """导出纯爱度排行榜独立 HTML 预览页（殿堂级 TOP 3 错落领奖台 + 紧凑双列小卡，严格零剧透）。"""
    summary = build_leaderboard_summary_html(entries)
    podium_entries = entries[:3] if len(entries) >= 2 else []
    rest_entries = entries[3:] if podium_entries else entries
    if len(podium_entries) == 3:
        ordered_podium = [podium_entries[1], podium_entries[0], podium_entries[2]]
        podium_grid_cols = "1fr 1.18fr 1fr"
    else:
        ordered_podium = podium_entries
        podium_grid_cols = "repeat(auto-fit,minmax(280px,1fr))"
    podium_html = (
        build_hall_of_fame_header_html(len(podium_entries))
        + f'<div style="display:grid;grid-template-columns:{podium_grid_cols};gap:14px;align-items:end;margin-bottom:18px;">'
        + "".join(build_leaderboard_card_html(e, podium=True) for e in ordered_podium)
        + "</div>"
        if podium_entries
        else ""
    )
    grid_html = (
        '<div style="font-size:13.5px;font-weight:800;color:#475569;margin:10px 0 8px 0;">📋 其余上榜作品（紧凑速览）</div>'
        + '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:9px;">'
        + "".join(build_leaderboard_card_html(e, podium=False, compact=True) for e in rest_entries)
        + "</div>"
        if rest_entries
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>历史作品纯爱度排行榜 · Work Minesweeper</title>
<style>
body {{ margin:0; padding:24px 16px; background:#F1F5F9; font-family:"Microsoft YaHei","PingFang SC",sans-serif; color:#0F172A; }}
.page {{ max-width:1120px; margin:0 auto; }}
</style>
</head>
<body>
<div class="page">
<h2 style="margin:0 0 12px 0;">🏆 历史作品纯爱度排行榜（纯爱度越高排名越靠前 · 严格零剧透）</h2>
{summary}
{podium_html}
{grid_html}
</div>
</body>
</html>
"""

