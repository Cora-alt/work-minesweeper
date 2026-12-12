"""确定性 S/A/B 规则裁决引擎：合并黑名单、轨道一原子取证、跨卷账本与轨道二风评。"""

from __future__ import annotations

import json
import re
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
    "favoritism_double_standard": "S10_DOUBLE_STANDARD_FAVORITISM",
    "bait_pairing": "S09_BAIT_BOYFRIEND_OR_END_PAIRING",
    "candidate_entanglement": "A03_CANDIDATE_ENTANGLEMENT",
    "misidentified_chat": "A04_MISIDENTIFIED_LEWD_CHAT",
    "side_char_dark_past": "B01_SIDE_CHAR_DARK_PAST",
    "harass_countered": "B02_REJECTED_OR_COUNTERED_HARASS",
}

# 要挟/冲突中「已发生实质身体越界或女方被迫屈服」关键词（命中则绝不因事后反杀而降级）
_REAL_VIOLATION_OR_SUBMISSION_MARKERS: tuple[str, ...] = (
    "摸胸",
    "揉胸",
    "袭胸",
    "摸臀",
    "摸屁股",
    "勒内裤",
    "强吻",
    "脱衣",
    "脱光",
    "扒衣",
    "露内裤",
    "裸体",
    "全裸",
    "共浴",
    "猥亵了",
    "猥亵得手",
    "揩油",
    "强迫侍奉",
    "侍奉了",
    "被迫屈服",
    "被迫答应",
    "被迫顺从",
    "被迫陪睡",
    "被迫赴约",
    "被迫交往",
    "被迫发生",
    "强奸",
    "轮奸",
    "凌辱得手",
    "侵犯得手",
    "被拍裸照",
    "拍下裸照",
    "撕扯",
    "撕开",
    "扯开",
    "扯破",
    "摸大腿",
    "脱去其睡衣",
)

# 仅表达「口头要求/放狠话/威胁/未遂条件」的紧邻前缀词（同分句内回看最多 12 字，遇到实锤动作词则不视为未遂）
_HYPOTHETICAL_PREFIXES: tuple[str, ...] = (
    "要求",
    "威胁",
    "声称",
    "扬言",
    "宣称",
    "放狠话",
    "企图",
    "试图",
    "意图",
    "计划",
    "命令其",
    "若",
    "如果",
    "否则",
    "想要",
    "打算",
    "逼迫其",
    "胁迫其",
)

_UNEXECUTED_SUFFIXES: tuple[str, ...] = (
    "恐吓",
    "威胁",
    "未遂",
    "阴谋",
    "意图",
)

# 纯口头威胁 / 反派放狠话 / 恐吓未遂信号（无实质身体越界与屈服时，绝不因奇幻反派嘴炮把整本书打成 S 级）
_VERBAL_THREAT_ONLY_MARKERS: tuple[str, ...] = (
    "言语威胁",
    "口头威胁",
    "口头恐吓",
    "言语恐吓",
    "语言威胁",
    "言语羞辱",
    "放狠话",
    "嘴炮",
    "口嗨威胁",
    "口出狂言",
    "叫嚣",
    "声称要",
    "扬言",
    "宣称要",
    "威胁要",
    "恐吓要",
    "轮奸恐吓",
    "威胁轮奸",
    "未实施实际身体",
    "未实施实质",
    "未发生实质",
    "未发生身体",
    "并无实质",
    "没有实际",
    "意图观看",
    "凌辱未遂",
    "猥亵未遂",
    "凌辱阴谋",
    "绑架阴谋",
)

_ACTUAL_EXECUTION_VERBS: tuple[str, ...] = (
    "强行",
    "实际",
    "已经",
    "动手",
    "趁机",
    "当场",
    "被迫",
    "遭到",
    "被其",
)

# 明确表明要挟/骚扰已被女主扇巴掌冷拒或男主当场破局反杀的结局信号
_CLEAN_COUNTER_MARKERS: tuple[str, ...] = (
    "未实际动手",
    "未得逞",
    "并未得逞",
    "没有得逞",
    "一巴掌",
    "甩巴掌",
    "扇巴掌",
    "耳光",
    "叫他滚",
    "让他滚",
    "当场拒绝",
    "明确拒绝",
    "严词拒绝",
    "严词冷拒",
    "果断拒绝",
    "干脆拒绝",
    "当场揭穿",
    "当场破局",
    "当场打脸",
    "当场反杀",
    "零憋屈反杀",
    "删除照片",
    "删掉照片",
    "勾销",
    "彻底化解",
    "无功而返",
    "灰溜溜",
    "内心盘算",
    "潜在",
    "口头威胁未遂",
)


# 男主匿名马甲 / 神秘人描述词（用于在跨卷已确认该女主存在实为男主的匿名/超能力互动时，防把后续回忆误判成 S07 接盘）
_MASKED_ENTITY_MARKERS: tuple[str, ...] = (
    "那个混蛋",
    "超能力",
    "神秘",
    "匿名",
    "网友",
    "管理员",
    "幽灵",
    "威胁者",
    "黑衣人",
    "蒙面",
    "虚拟",
    "透明",
    "未知男",
    "陌生人",
)

# 明确的真实第三方身份词（命中则绝不视作男主匿名马甲！）
_REAL_THIRD_PARTY_MARKERS: tuple[str, ...] = (
    "前男友",
    "前任",
    "男友",
    "男朋友",
    "青梅",
    "学长",
    "学弟",
    "老师",
    "上司",
    "同事",
    "贵族",
    "老板",
    "大叔",
    "父亲",
    "继父",
    "哥哥",
    "同学",
    "黄毛",
    "援交",
    "神待",
    "嫖客",
    "包养",
)

# 匿名/超能力马甲作案手法重叠关键词
_MASKED_MO_KEYWORDS: tuple[str, ...] = (
    "推特",
    "自慰",
    "裸照",
    "视频",
    "超能力",
    "匿名",
    "直播",
    "威胁",
    "强迫",
    "网友",
    "管理员",
    "幽灵",
    "虚拟",
    "跳蛋",
    "飞机杯",
    "假阳具",
    "操控",
    "cosplay",
)


# 公开直播露出 / 福利姬卖肉 / 向公开网友展示私密部位关键词（哪怕 non_mc_entity 填了“无”，观众本身就是大量非男主！）
_PUBLIC_EXHIBITION_AUDIENCE_KW: tuple[str, ...] = (
    "成人直播",
    "色情直播",
    "裸播",
    "直播露出",
    "直播自慰",
    "自慰直播",
    "并直播",
    "直播中脱衣",
    "向观众展示",
    "接受打赏",
    "性表演",
    "福利姬",
    "公开露出",
    "推特自慰视频",
    "上传裸照",
    "上传自慰视频",
)

_PUBLIC_EXHIBITION_ACTION_KW: tuple[str, ...] = (
    "脱衣",
    "脱光",
    "自慰",
    "露出",
    "露内裤",
    "展示内裤",
    "掀裙",
    "展示胸部",
    "展示私处",
    "裸体",
    "手淫",
    "撸动",
    "口交",
    "吞精",
    "颜射",
    "射精",
    "做爱",
    "性交",
    "骑乘",
    "玩弄",
    "肛交",
    "假阳具",
    "跳蛋",
    "性表演",
    "打赏",
    "高潮",
    "裸照",
)

# 线下公众场合 / 当着全班大伙面（含非男主男性围观）场景关键词
_PUBLIC_CROWD_STAGE_KW: tuple[str, ...] = (
    "在全班面前",
    "当着全班",
    "当着大家",
    "当着大伙",
    "暴露在大家面前",
    "全班无视",
    "全班围观",
    "全班同学面前",
    "当着全班同学",
    "上课时",
    "课堂上",
    "班会前",
    "众目睽睽",
    "在众人面前",
    "路人围观",
    "当着外人",
    "当着同学",
    "在教室当众",
    "当众做爱",
    "当众性交",
    "公然做爱",
    "公然性爱",
    "公开做爱",
    "公开性爱",
    "公开手淫",
    "公开口交",
)

_PUBLIC_CROWD_VENUE_KW: tuple[str, ...] = (
    "教室",
    "班会",
    "全班",
    "大家",
    "众人",
    "路人",
    "走廊",
    "电车",
    "街头",
    "舞台",
    "操场",
    "泳池边",
)

_FEMALE_ONLY_SPACE_KW: tuple[str, ...] = (
    "全班女生面前",
    "全班女生",
    "女厕所",
    "女子更衣室",
    "女生更衣室",
)

_PRIVATE_EMPTY_SPACE_KW: tuple[str, ...] = (
    "无人在场",
    "空教室",
    "无人的教室",
    "无人教室",
    "仅限两人",
    "只有两人",
)

_MC_ONLY_PRIVATE_KW: tuple[str, ...] = (
    "发给男主本人",
    "仅男主可见",
    "仅对方可见",
    "视频通话",
    "电话性爱",
    "属于女主×男主",
    "属于与男主本人",
)


_FACIAL_EXPRESSION_LUCHU_RE = re.compile(
    r"露出[^，。；！？\s]{0,12}?(?:表情|笑容|微笑|苦笑|冷笑|狞笑|坏笑|痴笑|笑意|神情|神色|眼神|目光|样子|模样|惊色|喜色|怒色|窘态|破绽|马脚|牙齿|虎牙|酒窝|羡慕|嫉妒|惊讶|惊恐|畏惧|失落|失望|害羞|羞涩|开心|高兴|厌恶|不屑|呆愣|茫然|困惑|尴尬|温柔|得意|慌张|警惕|杀意|敌意)"
)


def _strip_facial_expression_luchu(text: str) -> str:
    """移除“露出呆愣表情 / 露出笑容 / 露出坠入爱河的表情”等面部神情搭配，防止“露出”子串误触发身体裸露/公众露出红线。"""
    return _FACIAL_EXPRESSION_LUCHU_RE.sub("", text)


def _detect_public_exhibition_mode(fact: AtomicFact) -> str:
    """识别女主公众露出红线：返回 'livestream'（公开直播/福利姬）、'crowd'（上课时/当着全班大伙面公开性行为或露出）或 ''。"""
    body_text = _strip_facial_expression_luchu(
        f"{fact.action_or_attitude} {fact.event_outcome} {fact.evidence_quote}".strip()
    )
    if not body_text:
        return ""
    has_lewd_act = any(k in body_text for k in _PUBLIC_EXHIBITION_ACTION_KW)
    if not has_lewd_act:
        return ""

    # 1. 线上公开直播露出 / 福利姬卖肉（绝不因 non_mc_entity='无' 误放行）
    if not (any(pk in body_text for pk in _MC_ONLY_PRIVATE_KW) and "向观众" not in body_text and "打赏" not in body_text):
        if any(k in body_text for k in _PUBLIC_EXHIBITION_AUDIENCE_KW):
            return "livestream"

    # 2. 线下公众场合 / 当着全班或上课时公开做爱、口交、手淫、露出（涉及女主身体/情事暴露给非男主围观者）
    if any(pv in body_text for pv in _PRIVATE_EMPTY_SPACE_KW):
        return ""
    explicit_crowd_kw = tuple(k for k in _PUBLIC_CROWD_STAGE_KW if k not in ("上课时", "课堂上"))
    has_explicit_crowd = any(k in body_text for k in explicit_crowd_kw) or (
        "当众" in body_text and any(v in body_text for v in _PUBLIC_CROWD_VENUE_KW)
    )
    has_in_class_kw = ("上课时" in body_text) or ("课堂上" in body_text)
    if not has_explicit_crowd:
        if not has_in_class_kw:
            return ""
        # 仅命中“课堂上/上课时”时，排除纯女性阵营私教示范（如全女巫课堂）或已明确判定纯属女主×男主放行的片段
        if any(ex in body_text for ex in ("见习女巫", "属正常后宫爽点", "属女主×男主亲密互动，放行", "女巫课堂")):
            return ""
    # 明确仅在全班女生/女厕所/女子更衣室且未提及全班/大家/上课时/男生围观 → 不算非男主男性围观
    in_female_only = any(fo in body_text for fo in _FEMALE_ONLY_SPACE_KW)
    has_mixed_override = any(
        mo in body_text
        for mo in ("全班无视", "暴露在大家面前", "全班同学", "上课时", "课堂上", "班会前", "路人围观", "众目睽睽", "男生")
    )
    if in_female_only and not has_mixed_override:
        return ""
    return "crowd"


def _is_public_exhibition_to_non_mc(fact: AtomicFact) -> bool:
    return bool(_detect_public_exhibition_mode(fact))


# 非男主美人计 / 诱导非男主脱裤 / 嘴唇逼近非男主生殖器 / 假装口交 / 调情式诱惑（即便以反制拍照/套情报为名，一律 S02 严禁降级 B02！）
_NON_MC_HONEYTRAP_EXPLICIT_KW: tuple[str, ...] = (
    "诱导脱裤",
    "诱使脱裤",
    "骗其脱裤",
    "假装口交",
    "假装要口交",
    "假装侍奉",
    "假装手淫",
    "假装卖身",
    "仙人跳",
    "色诱非男主",
)

_NON_MC_FLIRT_SEDUCTION_EXPLICIT_KW: tuple[str, ...] = (
    "美人计",
    "调情式诱惑",
    "调情诱惑",
    "色诱",
    "主动勾引",
    "故意勾引",
    "刻意勾引",
    "投怀送抱",
    "抛媚眼",
    "挑逗勾引",
    "用身体诱惑",
    "以身体诱惑",
    "以美色诱惑",
    "以色相诱惑",
    "卖弄风骚",
    "假装献身",
    "假装配合勾引",
    "故意走光勾引",
    "故意露出勾引",
    "调情诱使",
    "调情挑逗",
    "刻意调情",
    "主动调情",
    "与非男主调情",
    "向非男主调情",
    "言语挑逗非男主",
)

_NON_MC_GENITAL_APPROACH_RE = re.compile(
    r"(嘴唇|唇|脸|手|口|舌).{0,10}(靠近|贴近|凑近|贴上|对着|逼近).{0,6}(肉棒|阴茎|鸡鸡|生殖器|下体|胯间)"
)

_NEGATED_SEDUCTION_RE = re.compile(
    r"(?:并无|毫无|绝无|没有|未有|并非|不是|并未|无任何|不存在|绝非|无)(?:刻意|主动|任何)?(?:勾引|诱惑|调情|挑逗|色诱)(?:意图|动机|行为|之意|心思|意思)?"
)


def _strip_negated_seduction_phrases(text: str) -> str:
    """移除“并无勾引意图 / 并非调情 / 无诱惑动机”等否定短语，防止否定句命中“勾引/调情”子串而误判 S02。"""
    return _NEGATED_SEDUCTION_RE.sub("", text)


def _detect_non_mc_seduction_mode(
    fact: AtomicFact,
    target_is_empty: bool,
    target_is_female: bool = False,
    mc_names: set[str] | None = None,
) -> str:
    """识别女主对非男主男性实施的生殖器逼近/假装口交或调情式诱惑/美人计色诱。返回 'genital_honeytrap' | 'flirt_seduction' | ''。"""
    if target_is_empty or target_is_female or fact.actual_target_is_mc:
        return ""
    full_blob = f"{fact.action_or_attitude} {fact.event_outcome} {fact.evidence_quote}".strip()
    if not full_blob:
        return ""
    # 排除对象实为男主（如反派女企图勾引男主、女主对男主调情）
    mc_targets = {"男主", "主角", *(m for m in (mc_names or set()) if len(m) >= 2)}
    if any(
        f"{verb}{mc}" in full_blob
        for verb in ("诱惑", "勾引", "色诱", "挑逗", "向", "与", "对")
        for mc in mc_targets
        if verb in ("诱惑", "勾引", "色诱", "挑逗") or f"{verb}{mc}调情" in full_blob
    ):
        return ""
    # 1. 生殖器逼近 / 诱脱裤 / 假装口交 / 仙人跳
    if any(k in full_blob for k in _NON_MC_HONEYTRAP_EXPLICIT_KW):
        return "genital_honeytrap"
    if _NON_MC_GENITAL_APPROACH_RE.search(full_blob):
        return "genital_honeytrap"
    if (
        "脱裤" in full_blob
        and any(g in full_blob for g in ("肉棒", "阴茎", "鸡鸡", "生殖器"))
        and any(h in full_blob for h in ("靠近", "撅起嘴", "口交", "看着", "盯着", "拍照"))
    ):
        return "genital_honeytrap"
    # 2. 女主对非男主男性调情式诱惑 / 美人计 / 色诱（先剔除“并无勾引意图/并非调情”等否定表达，排除女主冷拒或反派单方面色诱）
    clean_full_blob = _strip_negated_seduction_phrases(full_blob)
    if any(k in clean_full_blob for k in _NON_MC_FLIRT_SEDUCTION_EXPLICIT_KW):
        if not any(rj in clean_full_blob for rj in ("拒绝色诱", "识破色诱", "未受动摇", "敌方单方面色诱")):
            return "flirt_seduction"
    action_blob = _strip_negated_seduction_phrases(f"{fact.action_or_attitude} {fact.event_outcome}".strip())
    if any(k in action_blob for k in ("调情", "挑逗", "勾引", "诱惑")) and not any(
        rj in action_blob
        for rj in (
            "被对方调戏",
            "单方面调戏",
            "拒绝",
            "冷拒",
            "无视",
            "未受动摇",
            "一巴掌",
            "甩巴掌",
            "扇巴掌",
            "叫他滚",
            "敌方单方面",
        )
    ):
        # 确认是女主主动施展调情/诱惑手段针对非男主（而非仅被搭讪或无心举动）
        if any(
            act_k in action_blob
            for act_k in ("调情", "诱惑", "勾引", "媚眼", "挑逗", "套话", "套取情报", "拖延时间", "美人计", "假装顺从", "故意贴近", "故意靠近")
        ) and not any(passive in action_blob for passive in ("试图调戏", "言语挑逗女主", "被流氓调戏", "被搭讪")):
            return "flirt_seduction"
    return ""


def _has_non_mc_genital_honeytrap(fact: AtomicFact, target_is_empty: bool) -> bool:
    return bool(_detect_non_mc_seduction_mode(fact, target_is_empty))


_WITNESSED_MC_NUDITY_OR_SEX_KW: tuple[str, ...] = (
    "赤裸",
    "裸体",
    "裸露",
    "半裸",
    "全裸",
    "脱衣",
    "脱光",
    "脱裤",
    "衣衫不整",
    "露胸",
    "乳沟",
    "内裤",
    "内衣",
    "文胸",
    "走光",
    "露出",
    "掀裙",
    "撩裙",
    "性行为",
    "性爱",
    "性交",
    "做爱",
    "口交",
    "手淫",
    "自慰",
    "骑乘",
    "插入",
    "射精",
    "私处",
    "下体",
    "摸胸",
    "揉胸",
    "袭胸",
    "舔胸",
    "共浴",
)

_WITNESSED_MC_AFFECTION_KW: tuple[str, ...] = (
    "接吻",
    "亲吻",
    "亲嘴",
    "拥抱",
    "亲脸",
    "吻住",
    "咬住男主",
    "咬住我的下唇",
    "亲密姿态",
    "亲密动作",
)

_BYSTANDER_WALKIN_KW: tuple[str, ...] = (
    "推门撞见",
    "推门进来",
    "推门看到",
    "推门而入",
    "撞见",
    "撞破",
    "目击两人接吻",
    "目击两人亲吻",
    "目击两人拥抱",
    "目击后离开",
    "看到两人接吻",
    "呆愣，随后离开",
    "意外撞见",
)


def _is_clothed_mc_kiss_witnessed(
    fact: AtomicFact,
    target_name: str,
    target_is_empty: bool,
    mc_set: set[str],
) -> bool:
    """识别「女主与男主衣着完整接吻/拥抱（无身体裸露、无性行为）被旁人意外推门撞见」的纯爱场景 → 放行安全。"""
    if target_is_empty or fact.category not in ("intimacy_boundary", "visual_body_boundary"):
        return False
    action_out = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
    full_text = _strip_facial_expression_luchu(f"{action_out} {fact.evidence_quote}".strip())
    if not action_out:
        return False
    # 1. 绝不能存在任何身体裸露、走光、掀裙、摸胸或性行为！
    if any(k in full_text for k in _WITNESSED_MC_NUDITY_OR_SEX_KW):
        return False
    # 2. 必须明确是女主与男主本人接吻/拥抱，且旁观者仅意外推门撞见/目击
    mc_targets = [m for m in mc_set if len(m) >= 2]
    involves_mc_affection = any(
        f"{prep}{mc}" in action_out for prep in ("与", "和", "跟", "同") for mc in mc_targets
    ) or any(m in action_out for m in ("与男主", "和男主", "咬住男主", "被男主抱"))
    if not involves_mc_affection:
        return False
    if not any(k in action_out for k in _WITNESSED_MC_AFFECTION_KW):
        return False
    if not any(w in action_out for w in _BYSTANDER_WALKIN_KW):
        return False
    # 3. 严禁女主与该非男主对象之间存在直接亲吻/触碰/抱搂
    t_clean = _strip_paren_gloss(target_name)
    if t_clean and len(t_clean) >= 2:
        if any(
            pat in action_out
            for pat in (
                f"与{t_clean}接吻",
                f"和{t_clean}接吻",
                f"与{t_clean}亲吻",
                f"和{t_clean}亲吻",
                f"被{t_clean}吻",
                f"被{t_clean}亲",
                f"被{t_clean}抱",
                f"被{t_clean}摸",
                f"亲吻{t_clean}",
                f"抱住{t_clean}",
            )
        ):
            return False
    return True


_HARMLESS_COURTESY_EXPOSURE_OR_TOUCH_KW: tuple[str, ...] = (
    "走光",
    "内裤",
    "胖次",
    "露胸",
    "看胸",
    "乳沟",
    "胸部",
    "乳房",
    "欧派",
    "裸露",
    "裸体",
    "赤裸",
    "半裸",
    "脱衣",
    "脱光",
    "脱裤",
    "掀裙",
    "撩裙",
    "裙底",
    "偷窥",
    "偷拍",
    "揩油",
    "摸胸",
    "揉胸",
    "袭胸",
    "摸臀",
    "摸大腿",
    "衣衫不整",
    "内衣",
    "文胸",
    "私处",
    "下体",
    "肉棒",
    "阴茎",
    "性行为",
    "性爱",
    "性交",
    "做爱",
    "口交",
    "手淫",
    "自慰",
    "骑乘",
    "强吻",
    "接吻",
    "亲吻",
    "拥抱",
    "搂腰",
    "牵手",
    "抚摸",
    "贴靠",
    "共浴",
    "侍奉",
    "留宿",
    "开房",
    "猥亵",
    "凌辱",
    "绑架",
    "电车",
    "泳装",
    "比基尼",
)


def _is_harmless_unintentional_courtesy(fact: AtomicFact) -> bool:
    """识别女主完全无勾引意图、零身体暴露、零肢体接触的纯日常礼貌举动（如帮同学捡笔递回，对方单方面心动）→ 放行不判雷。"""
    if fact.category not in ("visual_body_boundary", "intimacy_boundary", "candidate_entanglement"):
        return False
    if fact.is_no_penetration_borderline:
        return False
    action_out = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
    full_text = f"{action_out} {fact.evidence_quote}".strip()
    if not action_out:
        return False
    has_zero_contact = any(
        nc in action_out
        for nc in (
            "无实质身体接触",
            "无身体接触",
            "无实质肢体接触",
            "无肢体接触",
            "没有身体接触",
            "未发生身体接触",
            "未发生肢体接触",
        )
    )
    if not has_zero_contact:
        return False
    has_unintentional_courtesy = any(
        k in action_out
        for k in (
            "并无勾引意图",
            "无勾引意图",
            "并无诱惑意图",
            "无诱惑意图",
            "无暧昧意图",
            "并非调情",
            "递笔",
            "仅递笔",
            "捡起滚到脚边的笔",
            "捡笔",
            "普通递物",
            "礼貌微笑",
            "日常寒暄",
        )
    )
    if not has_unintentional_courtesy:
        return False
    stripped_full = _strip_negated_sexual_phrases(full_text)
    if any(k in stripped_full for k in _HARMLESS_COURTESY_EXPOSURE_OR_TOUCH_KW):
        return False
    clean_sed = _strip_negated_seduction_phrases(action_out)
    if any(
        flirt in clean_sed
        for flirt in ("主动勾引", "刻意调情", "抛媚眼", "约会", "独处", "暧昧关系", "私聊", "交换联系方式", "美人计", "色诱")
    ):
        return False
    return True


_PASSERBY_APPEARANCE_CHATTER_KW: tuple[str, ...] = (
    "评价外貌",
    "评头论足",
    "窃窃私语",
    "视觉围观",
    "言语意淫",
    "言语调侃",
    "口嗨",
    "打量外貌",
    "视线集中",
    "快看那脸蛋",
    "议论外貌",
    "议论长相",
    "吹口哨",
)

_A01_REAL_EXPOSURE_OR_TOUCH_KW: tuple[str, ...] = (
    "走光",
    "内裤",
    "胖次",
    "看胸",
    "露胸",
    "盯胸",
    "乳沟",
    "胸部",
    "乳房",
    "欧派",
    "裸露",
    "裸体",
    "赤裸",
    "半裸",
    "脱衣",
    "脱光",
    "脱裤",
    "掀裙",
    "撩裙",
    "裙底",
    "偷窥",
    "偷拍",
    "衣衫不整",
    "内衣",
    "文胸",
    "私处",
    "下体",
    "大腿",
    "屁股",
    "臀部",
    "泳装",
    "比基尼",
    "换衣",
    "洗澡",
    "共浴",
    "揩油",
    "袭胸",
    "摸胸",
    "揉胸",
    "摸臀",
    "触碰",
    "抚摸",
    "搂腰",
    "拥抱",
    "强吻",
    "猥亵",
    "舔",
)


def _is_passerby_appearance_chatter(fact: AtomicFact) -> bool:
    """识别路人/旁观者仅围观外貌、口嗨、窃窃私语（零身体走光、零私密部位窥视、零肢体接触）→ 从 A01 降一档至 B 级观察。"""
    if fact.category != "visual_body_boundary" or fact.is_no_penetration_borderline:
        return False
    action_out = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
    full_text = f"{action_out} {fact.evidence_quote}".strip()
    if not action_out:
        return False
    if not any(k in action_out for k in _PASSERBY_APPEARANCE_CHATTER_KW):
        return False
    cleaned = re.sub(
        r"(?:无|未|没有|并未)(?:实质|实际|发生|任何)?(?:肢体接触|身体接触|身体触碰|走光|偷窥|进一步越界|越界)",
        "",
        full_text,
    )
    if any(k in cleaned for k in _A01_REAL_EXPOSURE_OR_TOUCH_KW):
        return False
    return True


_NO_MINE_PLACEHOLDER_PATTERNS: tuple[str, ...] = (
    "本块无此雷点",
    "本块无雷点",
    "无此雷点",
    "无实际雷点",
    "未发现雷点",
    "未检出雷点",
    "未发现此类雷点",
    "未出现此类情节",
    "无此类情节",
    "无相关雷点",
    "无实际误认网友情节",
    "无实际越界情节",
    "本段无雷点",
    "本章无雷点",
    "无雷点情节",
    "无实际事件",
)


def _is_no_mine_placeholder_fact(fact: AtomicFact) -> bool:
    """过滤 LLM 偶尔输出的“无实际误认网友情节，本块无此雷点”等空占位条目，严禁让其误触发任何警报！"""
    act = fact.action_or_attitude.strip()
    out = fact.event_outcome.strip()
    if not act and not out:
        return True
    blob = f"{act} {out}".strip()
    if any(p in blob for p in _NO_MINE_PLACEHOLDER_PATTERNS):
        return True
    if not fact.evidence_quote.strip() and re.fullmatch(
        r"(?:无实际|并无|没有|未出现|未发现|本块无|本段无|无)[^。！？]{0,24}(?:雷点|情节|越界|事件|内容)[。！!]?",
        act,
    ):
        return True
    return False


# 轻小说常见的“女主好看/可爱，同学或路人单方面感慨爱慕”型无害描写（连 B 级都不算，轨道一/二一律直接放行！）
_UNILATERAL_ADMIRATION_KW: tuple[str, ...] = (
    "真可爱",
    "好可爱",
    "真好看",
    "好好看",
    "好漂亮",
    "真漂亮",
    "太美了",
    "好想和她约会",
    "想和她约会",
    "想跟她约会",
    "想和她交往",
    "想跟她交往",
    "公开示好议论",
    "被其他男生议论",
    "被男生议论",
    "同学爱慕",
    "男生爱慕",
    "单方面议论",
    "单方面爱慕",
    "单方面仰慕",
    "单方面暗恋",
    "单方面倾慕",
    "男生叹息",
    "男生的叹息",
    "感叹外貌",
    "赞美外貌",
    "夸赞外貌",
    "夸女主好看",
    "夸她可爱",
    "高岭之花",
    "仰慕者",
    "追求者众多",
)

_UNILATERAL_ADMIRATION_CONTEXT_KW: tuple[str, ...] = (
    "单方面",
    "未见女主回应",
    "女主无回应",
    "无回应",
    "叹息",
    "门外听到",
    "听到男生",
    "旁人议论",
    "同学议论",
    "其他男生议论",
    "议论想约会",
    "仰慕",
    "爱慕",
    "倾慕",
    "暗恋",
    "好想",
    "真可爱",
    "好可爱",
    "真好看",
    "好漂亮",
    "夸赞",
    "赞美",
    "感叹",
)

_ADMIRATION_DISQUALIFIER_KW: tuple[str, ...] = (
    # 下流/色情口嗨（这类保留 B 级观察，不按感慨爱慕静默吞掉）
    "下流",
    "言语意淫",
    "意淫",
    "色眯眯",
    "猥琐",
    "黄腔",
    "吹口哨",
    # 身体走光/接触/实质越界
    "走光",
    "内裤",
    "胖次",
    "露胸",
    "看胸",
    "乳沟",
    "胸部",
    "裸露",
    "裸体",
    "赤裸",
    "脱衣",
    "脱裤",
    "掀裙",
    "偷窥",
    "偷拍",
    "揩油",
    "摸胸",
    "揉胸",
    "摸臀",
    "触碰",
    "抚摸",
    "拥抱",
    "搂腰",
    "牵手",
    "接吻",
    "亲吻",
    "强吻",
    "猥亵",
    "性行为",
    "性爱",
    "性交",
    "做爱",
    "开房",
    "共浴",
    "侍奉",
    "绑架",
    "凌辱",
    "出轨",
    "绿帽",
    "ntr",
    # 女主双向回应 / 实质纠缠 / 实际约会
    "女主回应",
    "欣然答应",
    "答应约会",
    "一起约会",
    "私下约会",
    "单独约会",
    "两人约会",
    "赴约",
    "二人独处",
    "留宿",
    "交换联系方式",
    "私聊暧昧",
    "暧昧互动",
    "互动频繁",
    "长期互动",
    "关系暧昧",
    "接受告白",
    "投怀送抱",
    "主动勾引",
    "刻意调情",
    "美人计",
    "色诱",
    "前男友",
    "白月光",
    "已约会",
    "正在交往",
)


def _is_unilateral_admiration_sigh(text: str) -> bool:
    """判断描述是否仅为「女主好看/可爱，同学或路人单方面感慨爱慕/想约会」（无下流意淫、无走光接触、女主无回应）→ 连 B 级都不算，直接放行！"""
    if not text or not text.strip():
        return False
    if not any(k in text for k in _UNILATERAL_ADMIRATION_KW):
        return False
    if not any(c in text for c in _UNILATERAL_ADMIRATION_CONTEXT_KW):
        return False
    # 剥离否定短语（如“未见女主回应或越界 / 无实质肢体接触 / 无暧昧”）后再检查是否存在真实越界/双向回应
    cleaned = re.sub(
        r"(?:未见|未发生|没有|并无|无|零)(?:女主)?(?:回应或越界|回应|实质|实际|进一步|任何)?(?:越界|接触|肢体接触|身体接触|互动|回应|暧昧|走光|约会)",
        "",
        text,
    ).lower()
    if any(dq in cleaned for dq in _ADMIRATION_DISQUALIFIER_KW):
        return False
    return True


_EMPTY_ENTITY_MARKERS: frozenset[str] = frozenset(
    {"", "无", "未知", "自己", "镜子", "无（男主）", "无(男主)", "none", "null"}
)


def _extract_heroines_from_text(text: str, ledger: CharacterLedger | None) -> str:
    """当 LLM 误把非男主男生名填进 female_char 时，从正文描述和账本中反查实际参与的女主名。"""
    if not text or not ledger:
        return ""
    matched: list[str] = []
    for cname, rec in ledger.characters.items():
        if rec.role_tier not in ("core_heroine", "candidate_harem"):
            continue
        if "、" in cname:
            continue
        candidates = [cname, *rec.aliases]
        if any(len(c.strip()) >= 2 and c.strip() in text for c in candidates):
            if cname not in matched:
                matched.append(cname)
    return "、".join(matched[:4])


# 后宫向预设（allow_mc_harem_intimacy=True）下，仅抱怨「男主不专一/开后宫/走 IF 线无配平」绝不判 S 级
_MC_HAREM_COMPLAINT_MARKERS: tuple[str, ...] = (
    "男主不专一",
    "不够专一",
    "不专一",
    "男主花心",
    "花心",
    "开后宫",
    "后宫向",
    "同时与多名女主",
    "同时与多位女主",
    "与多位女角",
    "多女主",
    "非单一排他",
    "并非单一纯爱",
    "并非'女主感情绝对排他'",
    "并非‘女主感情绝对排他’",
    "一夫多妻",
    "男主渣男",
    "渣男劈腿",
    "多船",
)

_MC_REAL_COLLAPSE_MARKERS: tuple[str, ...] = (
    "送女",
    "龟男",
    "绿帽",
    "戴绿",
    "圣母原谅",
    "窝囊",
    "忍让",
    "吃回头草",
    "回流",
    "舔狗",
    "接盘",
    "幻想自己喜欢的女生与其他男",
)

# 确定为女主且与非男主发生实质性行为的铁锤关键词（无论何种包装一律无条件 S 级！）
_HEROINE_NON_MC_SEX_MARKERS: tuple[str, ...] = (
    "性行为",
    "性爱",
    "性交",
    "做爱",
    "做菜",
    "发生性关系",
    "发生关系",
    "肉体关系",
    "骑乘",
    "内射",
    "射精",
    "口交",
    "吞精",
    "肛交",
    "开房",
    "汽车旅馆",
    "上床",
    "夺走第一次",
    "失身",
    "破处",
    "被轮",
    "强奸",
    "轮奸",
)

_NON_MC_PARTNER_CONTEXT: tuple[str, ...] = (
    "非男主",
    "前男友",
    "男友",
    "男配",
    "男社员",
    "学长",
    "老师",
    "贵族",
    "路人男",
    "黄毛",
    "反派",
    "他人",
    "其他男",
    "别的男",
    "表弟",
    "外人",
    "援交",
    "神待",
)


def _has_heroine_non_mc_sex(text: str, non_mc_entity: str = "") -> bool:
    """判断描述中是否存在『女主与非男主男性发生实质性行为』的铁锤事实。"""
    if not text:
        return False
    has_sex = any(k in text for k in _HEROINE_NON_MC_SEX_MARKERS)
    if not has_sex:
        return False
    ent = (non_mc_entity or "").strip()
    has_non_mc = (
        (bool(ent) and ent not in ("无", "未知", "男主", "主角", "男主本人") and "实为男主" not in ent)
        or any(k in text for k in _NON_MC_PARTNER_CONTEXT)
    )
    return has_non_mc


_TAKEOVER_PAST_CONTEXT_KW: tuple[str, ...] = (
    "过往性关系",
    "前期",
    "早期",
    "过往",
    "曾经",
    "过去",
    "为了巩固",
    "巩固自身",
    "男社员",
    "随便和",
    "随便跟",
    "乱搞",
    "心机设定",
    "洗白",
    "换编辑",
    "换编剧",
    "转纯爱",
    "纯爱",
    "未改",
    "未删改",
    "if线",
    "IF线",
    "非处",
    "援交",
    "神待",
    "混乱情史",
    "接盘",
    "性关系背景",
)


def _is_takeover_or_promiscuous_past(text: str, non_mc_entity: str = "") -> bool:
    """识别『女主前期/过往与非男主男性有实质性关系（含后期换编辑转纯爱/开 IF 线但前期剧情未改）』的接盘/非处红线。"""
    if not text:
        return False
    cleaned = text.replace("绝非男主接盘", "").replace("绝非接盘", "").replace("非接盘", "")
    if _has_heroine_non_mc_sex(cleaned, non_mc_entity) and any(k in cleaned for k in _TAKEOVER_PAST_CONTEXT_KW):
        return True
    if any(k in cleaned for k in ("与非男主男性的过往性关系", "跟男社员做菜", "和男社员做", "非处接盘", "前期非处")):
        return True
    return False


def _is_pure_mc_harem_non_monogamy(text: str, non_mc_entity: str = "") -> bool:
    """判断条目是否仅仅在批评『男主开后宫 / 不专一』（不含女主与非男主越界，也不含男主送女/龟男）。"""
    if not text:
        return False
    if _has_heroine_non_mc_sex(text, non_mc_entity):
        return False
    if any(k in text for k in _MC_REAL_COLLAPSE_MARKERS):
        return False
    if any(k in text for k in ("出轨", "偷情", "绿", "ntr", "夫前", "摸胸", "脱衣", "走光", "配平给", "嫁给")):
        return False
    ent = (non_mc_entity or "").strip()
    if ent and ent not in ("无", "未知", "男主", "主角", "男主本人") and "实为男主" not in ent:
        return False
    return any(k in text for k in _MC_HAREM_COMPLAINT_MARKERS)


# 占有欲排他预设「男主白月光下放 B 级 + 伴随舔狗/龟男必判 S06」精准区分词表
_MC_WHITE_MOONLIGHT_KW: tuple[str, ...] = (
    "男主白月光",
    "男主的白月光",
    "男主有白月光",
    "男主心里有白月光",
    "男主心中白月光",
    "男主心中的白月光",
    "男主暗恋",
    "男主曾暗恋",
    "男主曾经喜欢",
    "男主初恋",
    "男主的初恋",
    "男主前女友",
    "男主的前女友",
    "主角白月光",
    "主角的白月光",
    "主角有白月光",
    "男主念念不忘的女生",
    "男主忘不掉前女友",
    "男主对白月光",
    "男主追求白月光",
    "男主喜欢过其他女生",
    "男主喜欢过的女生",
    "男主曾喜欢过别的女生",
)

_HEROINE_EX_GUARD_KW: tuple[str, ...] = (
    "女主前男友",
    "女主的前男友",
    "女主有前男友",
    "女主白月光",
    "女主的白月光",
    "女主有白月光",
    "女主暗恋",
    "女主喜欢过其他男",
    "女主心有所属",
    "除男主外喜欢",
    "除男主外心有所属",
    "拿男主当代餐",
    "将男主当代餐",
    "把男主当代餐",
    "前男友",
    "第一顺位男配",
    "女方白月光",
)

_NEGATED_SIMP_RE = re.compile(
    r"(?:并无|毫无|绝无|没有|未有|并非|不是|并未|未曾|无任何|未出现|不存在|无|未)(?:男主)?(?:舔狗|跪舔|龟男|窝囊|卑微|伤害|冷落|抛弃|吃回头草|回流)(?:[、与及和或](?:舔狗|跪舔|龟男|窝囊|卑微|伤害|冷落|抛弃|吃回头草|回流))*(?:正宫|现女友|现女主|女主)?(?:行为|倾向|表现|情节)?"
)

_MC_SIMP_OR_TOXIC_MOONLIGHT_KW: tuple[str, ...] = (
    "舔狗",
    "跪舔",
    "龟男",
    "龟缩",
    "窝囊",
    "卑微",
    "提款机",
    "冤大头",
    "呼来喝去",
    "当备胎",
    "沦为备胎",
    "被白月光当备胎",
    "被当成备胎",
    "倒贴白月光",
    "给白月光花钱",
    "唯命是从",
    "百依百顺",
    "讨好白月光",
    "冷落正宫",
    "冷落现女友",
    "冷落女主",
    "伤害正宫",
    "伤害现女友",
    "抛弃忠诚",
    "抛弃好女友",
    "甩了现女友",
    "为了白月光伤害",
    "为了白月光抛弃",
    "为了白月光冷落",
    "为了白月光放弃",
    "回流",
    "吃回头草",
    "圣母原谅",
    "送女",
    "被白月光利用",
    "被白月光耍",
    "被白月光戏弄",
)


def _is_mc_own_white_moonlight(text: str, mc_names: set[str] | None = None) -> bool:
    """判断事实是否描述『男主本人有白月光/初恋/前女友』（严格排除女主前男友/女主白月光，绝不误降女主 S03！）。"""
    if not text:
        return False
    if any(g in text for g in _HEROINE_EX_GUARD_KW):
        return False
    if any(k in text for k in _MC_WHITE_MOONLIGHT_KW):
        return True
    for mc in mc_names or set():
        if len(mc) >= 2 and any(
            pat in text
            for pat in (
                f"{mc}的白月光",
                f"{mc}有白月光",
                f"{mc}心里有白月光",
                f"{mc}曾暗恋",
                f"{mc}暗恋",
                f"{mc}的初恋",
                f"{mc}的前女友",
            )
        ):
            return True
    return False


def _has_mc_simp_or_toxic_moonlight(text: str) -> bool:
    """判断男主白月光是否伴随舔狗、龟男、备胎提款机、伤害冷落正宫或回流吃毒草等影响观感的崩坏行为。"""
    if not text:
        return False
    cleaned = _NEGATED_SIMP_RE.sub("", text)
    return any(k in cleaned for k in _MC_SIMP_OR_TOXIC_MOONLIGHT_KW)


# 纯奇幻/动作战斗伤害或非性意味冲突关键词（无任何性/色情意味时，严禁误判成 S04/S05 凌辱！）
_COMBAT_INJURY_MARKERS: tuple[str, ...] = (
    "鱼叉",
    "贯穿伤",
    "贯穿",
    "斩断",
    "刀剑",
    "长矛",
    "枪伤",
    "濒死",
    "激战",
    "突袭",
    "围杀",
    "殒命",
    "战死",
    "决斗俘获",
    "未碰她分毫",
    "魔力回路",
    "夺取烙印",
    "背刺挚友",
    "非性意味",
    "非性猥亵",
    "非性骚扰",
    "无性意味",
    "对非女主男性的暴力虐待",
    "对欺诈店主的惩罚",
    "暴力胁迫",
    "砸碎",
    "逼迫她继续进食",
    "母亲之死",
)

_NEGATED_SEXUAL_PHRASES: tuple[str, ...] = (
    "非性猥亵",
    "非性骚扰",
    "非性意味",
    "无性意味",
    "非猥亵",
    "无任何性",
    "未涉及性",
    "并非性行为",
)

# 明确具备性/色情/身体敏感部位意味的关键词（用于区分纯战斗打架 vs 色情/百合向羞辱）
_SEXUAL_OR_LEWD_MARKERS: tuple[str, ...] = (
    "性关系",
    "性行为",
    "性爱",
    "性交",
    "做爱",
    "强奸",
    "轮奸",
    "性奴",
    "卖淫",
    "脱衣",
    "扒光",
    "扒衣",
    "裸体",
    "下体",
    "私处",
    "乳房",
    "胸脯",
    "摸胸",
    "揉胸",
    "袭胸",
    "内裤",
    "猥亵",
    "口舌侍奉",
    "舔舐",
    "舔脚",
    "吮吸",
    "舔唇",
    "蜜汁",
    "骑脸",
    "舌环",
    "按摩棒",
    "高潮",
    "精液",
    "上床",
    "强行占有",
    "迷醉之夜",
    "肉体关系",
    "包养",
    "摸大腿",
    "撕扯其裙摆",
    "强吻",
    "诱惑",
)

# 女性身份指示词（用于识别同性女女互动/女反派；若出现伪娘/男娘/男巫则视为男性不降级）
_FEMALE_ENTITY_TEXT_MARKERS: tuple[str, ...] = (
    "（女）",
    "(女)",
    "女巫",
    "魔女",
    "修女",
    "女仆",
    "女王",
    "王女",
    "公主",
    "圣女",
    "女皇",
    "学姐",
    "学妹",
    "妹妹",
    "姐姐",
    "岳母",
    "兔人族女性",
    "龙人族混血女性",
)

_FEMBOY_OR_MALE_OVERRIDE_MARKERS: tuple[str, ...] = (
    "伪娘",
    "男娘",
    "男巫",
    "男的",
    "男生",
    "男同学",
    "男子",
    "其实是男",
    "生理男性",
    "雄性",
    "扶她",
    "长着阳具",
    "肉棒",
    "阴茎",
    "鸡鸡",
)

_NO_RIVAL_DIVORCE_MARKERS: tuple[str, ...] = (
    "废除一夫多妻",
    "放手让其中一人离开",
    "准备与某人的离别",
    "准备离别",
    "决定离婚",
    "和平离婚",
    "提出离婚",
    "同意离婚",
    "放弃婚姻",
)

_REAL_S06_RIVAL_OR_CUCK_MARKERS: tuple[str, ...] = (
    "送女",
    "情敌",
    "男配",
    "让给",
    "给别人",
    "绿帽",
    "戴绿",
    "出轨",
    "偷情",
    "圣母原谅",
    "回流",
    "吃回头草",
    "搭线",
    "轮替",
    "被欺辱",
    "接盘",
    "其他男",
    "别的男",
)

_A02_FALSE_POSITIVE_DISCLAIMERS: tuple[str, ...] = (
    "非对人娇对主傲",
    "不构成对人娇对主傲",
    "不构成男性双标",
    "非双标",
    "属正常纯爱",
    "对男主排他",
    "只允许男主",
    "属反向双标",
    "反向双标",
    "正常爱慕",
    "正面情感",
    "非越界",
    "不构成雷点",
    "对非男主男性极度厌恶",
    "对非男主女性的双标",
    "女性间互动",
    "非男性第三者",
    "岳母",
)

_A02_WARM_TO_NON_MC_MALE_MARKERS: tuple[str, ...] = (
    "撒娇",
    "温柔",
    "顺从",
    "脸红",
    "结巴",
    "倒贴",
    "讨好",
    "笑脸",
    "体贴",
    "亲昵",
    "偏爱",
    "迎合",
    "维护",
    "容忍越界",
    "没有男友的态度",
    "隐瞒交往",
    "隐瞒男友",
    "男闺蜜",
    "当镇定剂",
    "当工具人",
    "对人娇",
    "态度明显双标",
)


def _strip_negated_sexual_phrases(text: str) -> str:
    cleaned = text
    for p in _NEGATED_SEXUAL_PHRASES:
        cleaned = cleaned.replace(p, "")
    return cleaned


def _ledger_marks_non_romantic_relation(
    female_char: str,
    target_name: str,
    ledger: CharacterLedger | None,
    keywords: tuple[str, ...],
) -> bool:
    """检查跨卷账本中该女主与对象是否已被明确标为非暧昧关系（如哥哥/兄妹/父亲/导师，非暧昧）。"""
    if not ledger or not target_name:
        return False
    for cname, rec in ledger.characters.items():
        if not (_same_entity_name(cname, female_char) or _same_entity_name(cname, target_name)):
            continue
        for p in rec.close_non_mc_partners:
            if (_same_entity_name(p, target_name) or _same_entity_name(p, female_char)) and any(
                kw in p for kw in keywords
            ):
                return True
    return False


_UNCOUNTERED_FRUSTRATION_MARKERS: tuple[str, ...] = (
    "未当场反杀",
    "未能反杀",
    "尚未反杀",
    "没有当场反杀",
    "无法反驳",
    "流泪逃回",
    "流泪跑回",
    "哭着逃回",
    "哭着跑回",
    "气得流泪",
    "忍气吞声",
    "未能还击",
    "吃瘪",
)

_IRRELEVANT_HARASS_COUNTERED_MARKERS: tuple[str, ...] = (
    "正常社交",
    "非雷点",
    "非猥亵",
    "非性意味",
    "战场危机",
    "箭雨",
    "真剑决斗",
    "拔剑阻止男主",
    "精灵传统",
    "世界树养分仪式",
    "传统压迫",
    "合谋绑架男主",
    "企图勾引男主",
    "诱惑男主",
    "机器人持重型武器",
    "离婚后",
    "试图挽留",
    "单相思",
    "商业",
    "煽动",
    "运动竞技",
    "竞技对抗",
    "足球PK",
    "排球对决",
    "体育比赛",
)


def _is_non_sexual_combat_or_irrelevant(fact: AtomicFact, ledger: CharacterLedger | None = None) -> bool:
    """过滤纯奇幻战斗重伤（如鱼叉贯穿、魔法决斗战死）、非性原生家庭苛责、女主惩罚暴打男配、无第三者追夫离别等零性意味误报。"""
    text = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
    if not text:
        return False
    # 明确写明“非男主本人送女或龟男行为 / 非送女 / 对背叛妻子的冷处理”的误报 mc_collapse
    if fact.category == "mc_collapse":
        if any(k in text for k in ("非男主本人送女", "非送女", "反派伪造男主留言", "非男主龟男", "冷处理")):
            return True
        # 追夫火葬场中无任何第三者/送女/绿帽介入，男主因婚姻僵局决定放手离别/离婚 → 不算 S06 送女/忍绿死刑！
        if any(k in text for k in _NO_RIVAL_DIVORCE_MARKERS) and not any(
            r in text for r in _REAL_S06_RIVAL_OR_CUCK_MARKERS
        ):
            return True
    # 受害方不是女性（如反派绑架/拷打男配角）
    if fact.female_char.strip() in ("", "无", "未知") and fact.category in (
        "coercion_humiliation",
        "abduction_harass",
    ):
        return True
    if any(k in text for k in ("对非女主男性的暴力虐待", "对男主亲友的胁迫", "对欺诈店主的惩罚")):
        return True
    # 纯战斗伤害 / 非性原生家庭苛责 / 女主命人暴打男配，且完全不含性/敏感部位意味
    if fact.category in ("coercion_humiliation", "abduction_harass", "intimacy_boundary", "visual_body_boundary"):
        cleaned_for_sex = _strip_negated_sexual_phrases(text)
        has_sexual = any(k in cleaned_for_sex for k in _SEXUAL_OR_LEWD_MARKERS)
        if not has_sexual:
            if any(k in text for k in _COMBAT_INJURY_MARKERS):
                return True
            if re.search(r"(命士兵|下令|命人|带人|亲手).{0,12}(绑架|殴打|痛打|教训|关押|砸碎|处决)", text):
                return True
            # 原生家庭父兄餐桌踩脚/责骂苛责（零性意味，且账本明确标为哥哥/兄妹/父亲非暧昧）
            if fact.category == "coercion_humiliation" and (
                _ledger_marks_non_romantic_relation(
                    fact.female_char, fact.non_mc_entity, ledger, ("哥哥", "兄妹", "父亲", "父女", "非暧昧")
                )
                or ("餐桌" in text and "踩" in text and "脚" in text)
            ):
                return True
    return False


def _is_valid_double_standard_tsundere(
    fact: AtomicFact,
    target_name: str,
    target_is_empty: bool,
    target_is_female: bool,
    target_is_mc: bool,
) -> bool:
    """严格判定 A02「对人娇对主傲」：必须是对非男主男性撒娇/温柔/顺从/隐瞒关系，同时对男主冷淡态度差。"""
    combined = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
    if not combined:
        return False
    # 1. 对象为空、为男主或为女性角色（后宫吃醋/王女/闺蜜/岳母）→ 绝不是对人娇对主傲！
    if target_is_empty or target_is_mc or target_is_female:
        return False
    if any(fk in combined for fk in ("兔人族女性", "王女", "同为女性", "对象为女性", "非男性第三者", "女性间互动")):
        return False
    # 2. AI 已明写不构成双标 / 反向纯爱排他 / 正常爱慕男主 → 过滤！
    if any(dp in combined for dp in _A02_FALSE_POSITIVE_DISCLAIMERS):
        return False
    # 3. 对男主撒娇温柔 + 对别人敌意嫉妒（反向纯爱排他）→ 过滤！
    if any(k in combined for k in ("对男主主动撒娇", "对男主撒娇", "对男主态度温柔", "对男主倒贴", "对男主亲近")) and any(
        h in combined for h in ("敌意", "嫉妒", "厌恶", "警惕", "嘲讽")
    ):
        return False
    # 4. 必须存在对非男主男性温和/撒娇/脸红/顺从/倒贴/隐瞒男友的实质双标表现
    return any(wm in combined for wm in _A02_WARM_TO_NON_MC_MALE_MARKERS)


def _is_female_perpetrator_or_partner(
    fact: AtomicFact,
    target_name: str,
    ledger_is_female: bool,
) -> bool:
    """判断交互/施害对象是否同为女性（排除伪娘/男娘/男巫/生理男性/男生；排除'非雄性'误触发）。"""
    check_blob = f"{target_name} {fact.action_or_attitude[:80]} {fact.evidence_quote[:80]}".replace("非雄性", "")
    if any(m in check_blob for m in _FEMBOY_OR_MALE_OVERRIDE_MARKERS):
        return False
    if fact.entity_species_gender == "female_human":
        return True
    if fact.entity_species_gender != "male_human" and ledger_is_female:
        return True
    if target_name and any(fk in target_name for fk in _FEMALE_ENTITY_TEXT_MARKERS):
        return True
    if any(fk in fact.action_or_attitude for fk in ("（女）", "(女)", "对象为女性", "偷窥者为女性", "对方为女性")):
        return True
    return False


def _strip_paren_gloss(name: str) -> str:
    return re.sub(r"[（(].*$", "", (name or "").strip()).strip()


def _same_entity_name(a: str, b: str) -> bool:
    ca, cb = _strip_paren_gloss(a), _strip_paren_gloss(b)
    if not ca or not cb:
        return False
    if ca == cb:
        return True
    if len(ca) >= 2 and len(cb) >= 2 and (ca in cb or cb in ca):
        return True
    return False


def _has_actual_violation_or_submission(text: str) -> bool:
    """判断描述中是否已实际发生实质肢体侵犯/脱衣/被迫屈服（排除'威胁要求脱衣 / 声称要轮奸 / 轮奸恐吓未遂'等嘴炮未遂句）。"""
    if not text:
        return False
    for marker in _REAL_VIOLATION_OR_SUBMISSION_MARKERS:
        start = 0
        while True:
            idx = text.find(marker, start)
            if idx == -1:
                break
            # 截断到当前分句内，避免跨句误判
            raw_prefix = text[max(0, idx - 12) : idx]
            clause_prefix = re.split(r"[。！？；，,]", raw_prefix)[-1]
            suffix_win = text[idx + len(marker) : idx + len(marker) + 5]
            is_unexecuted_suffix = any(us in suffix_win for us in _UNEXECUTED_SUFFIXES)
            # 若紧邻前面有“强行/实际/已经/被迫”等实锤动作词且后缀并非“未遂/恐吓/威胁”，判定为已实际发生
            if any(ev in clause_prefix for ev in _ACTUAL_EXECUTION_VERBS) and not is_unexecuted_suffix:
                return True
            # 若紧邻前面是"威胁/声称/扬言/企图/若..."等嘴炮未遂前缀或后缀是"恐吓/未遂"，跳过这次出现
            if not is_unexecuted_suffix and not any(hp in clause_prefix for hp in _HYPOTHETICAL_PREFIXES):
                return True
            start = idx + len(marker)
    return False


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
        # 00. 过滤 LLM 偶尔输出的空占位声明（如“无实际误认网友情节，本块无此雷点”）→ 直接放行！
        if _is_no_mine_placeholder_fact(fact):
            return None

        mc_set = mc_names if mc_names is not None else self._collect_mc_names(ledger)
        target_name = fact.non_mc_entity.strip()
        target_is_empty = target_name.lower() in _EMPTY_ENTITY_MARKERS
        target_is_mc = (
            fact.entity_species_gender == "mc"
            or (bool(target_name) and (target_name in mc_set or any(mc in target_name for mc in mc_set if len(mc) >= 2)))
        )

        public_exhibition_mode = _detect_public_exhibition_mode(fact)
        is_public_exhibition = bool(public_exhibition_mode)
        combined_text_early = f"{fact.action_or_attitude} {fact.event_outcome}".strip()

        # 0A-0. 代入男主视角·男主白月光精准分流（优先于 0A/0C，绝不漏杀男主舔狗，也不误把男主白月光按女主 S03 判死刑）：
        #   - 若男主因白月光沦为舔狗/龟男/提款机或冷落伤害正宫/吃回头草 → 精准判 S06 男主崩坏！
        #   - 若仅为男主本人过往白月光且无舔狗龟男行为，且当前预设启用 B04 → 下放 B 级观察（女主白月光仍铁打 S03 不变）！
        if fact.category in ("ex_or_substitute", "mc_collapse") and _is_mc_own_white_moonlight(
            combined_text_early, mc_set
        ):
            detail_mc = fact.action_or_attitude.strip()
            if fact.event_outcome.strip() and fact.event_outcome.strip() not in detail_mc:
                detail_mc = f"{detail_mc} 【最终结果】{fact.event_outcome.strip()}"
            if _has_mc_simp_or_toxic_moonlight(combined_text_early):
                rid_mc = "S06_MC_SIMP_OR_GIVE_AWAY"
                sev_mc, _ = self._lookup_rule_meta(rid_mc, "S")
                return RuleHit(
                    rule_id=rid_mc,
                    severity=sev_mc,
                    spoiler_free_tag="男主白月光舔狗 / 龟男崩坏",
                    source_track="track1_text",
                    chapter_or_ref=fact.chapter,
                    media_scope="local_text",
                    female_char=fact.female_char,
                    non_mc_entity=target_name,
                    detail_summary=detail_mc,
                    evidence_quote=fact.evidence_quote,
                    verification_status="verified",
                    extra_note="触发男主崩坏红线：男主因白月光伴随舔狗/龟男倒贴、被当备胎提款机或冷落伤害正宫行为，严重影响观感，严判 S06！",
                )
            if "B04_MC_WHITE_MOONLIGHT" in self.rules_map:
                sev_b4, tag_b4 = self._lookup_rule_meta("B04_MC_WHITE_MOONLIGHT", "B")
                return RuleHit(
                    rule_id="B04_MC_WHITE_MOONLIGHT",
                    severity=sev_b4,
                    spoiler_free_tag=tag_b4,
                    source_track="track1_text",
                    chapter_or_ref=fact.chapter,
                    media_scope="local_text",
                    female_char=fact.female_char,
                    non_mc_entity=target_name,
                    detail_summary=detail_mc,
                    evidence_quote=fact.evidence_quote,
                    verification_status="verified",
                    extra_note="代入男主视角：仅男主本人存在白月光/过往情史且未伴随舔狗、龟男或伤害正宫行为，已按当前预设从 S 级下放至 B 级观察（女主白月光仍铁打 S 级不变）。",
                )

        # 0A. 代入男主视角核心放行：女主与男主本人的私密亲密/擦边/发糖/念旧男主/女配追男主被男主拒绝绝不是雷点或 B02 反杀！
        #     但若属于「上课时/当着全班大伙面公开做爱或露出」或「公开直播露出」，绝不因对象是男主而放行！
        if target_is_mc and not is_public_exhibition and fact.category in (
            "intimacy_boundary",
            "visual_body_boundary",
            "candidate_entanglement",
            "attitude_double_standard",
            "coercion_humiliation",
            "ex_or_substitute",
            "cheating_ntr",
            "harass_countered",
        ):
            return None

        # 0B. 必须存在明确非男主第三者的类别：若 non_mc_entity 为空/"无"且不属于公众露出，属于女主独处或仅涉及女主×男主互动，直接放行！
        if target_is_empty and not is_public_exhibition and fact.category in (
            "intimacy_boundary",
            "visual_body_boundary",
            "candidate_entanglement",
            "harass_countered",
        ):
            return None

        # 0B-2. 女主逆推/女S情趣仅对男主本人展开（non_mc_entity 为空且非公众场合、无非男主男性介入）→ 严禁误判 S10 偏爱非男主或 A05 百合！
        if target_is_empty and not is_public_exhibition:
            if fact.category == "favoritism_double_standard" and (
                "非对非男主越界" in combined_text_early
                or (
                    "男主" in combined_text_early
                    and not any(
                        m in combined_text_early
                        for m in ("前男友", "男配", "贵族", "学长", "黄毛", "其他男", "别的男", "陌生男", "反派", "路人男", "外人")
                    )
                )
            ):
                return None
            if fact.category in ("coercion_humiliation", "abduction_harass") and (
                any(
                    mc_act in combined_text_early
                    for mc_act in (
                        "按住男主",
                        "强迫男主",
                        "要挟男主",
                        "男主被迫",
                        "对男主的强制",
                        "男主被强制",
                        "男主被脱裤",
                        "让男主贴",
                        "供男主观看",
                        "向男主展示",
                    )
                )
                and not any(
                    m in combined_text_early
                    for m in ("非男主男性", "男配", "黄毛", "陌生男", "路人男", "死囚", "混混", "跟踪狂")
                )
            ):
                return None

        # 0C. 女主恋恋不忘/等待/倒追的是男主本人（且未涉及其他男性）→ 放行，不算前任/白月光雷点
        if target_is_empty and fact.category == "ex_or_substitute":
            action = fact.action_or_attitude
            other_male_markers = ("前男友", "前任男友", "第一顺位", "学长", "男二", "黄毛", "代餐", "替代品", "备胎", "其他男", "别的男")
            if not any(m in action for m in other_male_markers):
                return None

        # 0C-2. 女主与男主衣着完整接吻/拥抱（无身体裸露、无性行为）被旁人意外推门撞见 → 纯爱安全，直接放行！
        if not is_public_exhibition and _is_clothed_mc_kiss_witnessed(
            fact, target_name, target_is_empty, mc_set
        ):
            return None

        # 0C-3. 女主完全无勾引意图、零身体暴露、零肢体接触的日常礼貌举动（如帮同学捡笔递回，仅对方单方面心动）→ 放行不判雷！
        if not is_public_exhibition and _is_harmless_unintentional_courtesy(fact):
            return None

        # 0C-4. 轻小说常规感慨/同学爱慕型（其他男生/路人仅感叹女主真可爱/好看/想约会，无下流意淫、无走光接触、女主无回应）→ 连 B 级都不算，直接放行！
        if (
            not is_public_exhibition
            and not fact.is_no_penetration_borderline
            and fact.category in ("visual_body_boundary", "candidate_entanglement", "intimacy_boundary", "harass_countered")
            and _is_unilateral_admiration_sigh(f"{combined_text_early} {fact.evidence_quote}")
        ):
            return None

        target_is_female = (not target_is_empty) and _is_female_perpetrator_or_partner(
            fact, target_name, self._is_female_entity(target_name, ledger)
        )

        # 0D-0. 绝对硬红线：女主对非男主男性实施诱脱裤/逼近生殖器/假装口交，或调情式诱惑/美人计色诱 → 无条件 S02，绝禁进 B02！
        seduction_mode = (
            ""
            if target_is_mc
            else _detect_non_mc_seduction_mode(fact, target_is_empty, target_is_female, mc_set)
        )
        if seduction_mode:
            rid_ht = "S02_NON_MC_INTIMACY"
            sev_ht, _ = self._lookup_rule_meta(rid_ht, "S")
            fc_out = fact.female_char
            if _same_entity_name(fc_out, target_name) or fc_out.strip().lower() in _EMPTY_ENTITY_MARKERS:
                inferred_fc = _extract_heroines_from_text(
                    f"{fact.action_or_attitude} {fact.evidence_quote}", ledger
                )
                if inferred_fc:
                    fc_out = inferred_fc
            detail_ht = fact.action_or_attitude.strip()
            if fact.event_outcome.strip() and fact.event_outcome.strip() not in detail_ht:
                detail_ht = f"{detail_ht} 【最终结果】{fact.event_outcome.strip()}"
            if seduction_mode == "genital_honeytrap":
                ht_tag = "非男主越界 / 诱脱裤·逼近非男主生殖器（美人计/假装口交）"
                ht_note = "触发三档硬红线：女主诱导非男主男性脱裤暴露生殖器并贴近/假装口交，即便以拍照反制或美人计为名亦绝不放行、严禁降级 B02！"
            else:
                ht_tag = "女主对非男主调情式诱惑 / 美人计色诱"
                ht_note = "触发硬红线：女主主动对非男主男性实施调情式诱惑、色诱或美人计（不论是否出于套情报/任务/反制目的），一律顶格判 S 级绝不降级 B02！"
            return RuleHit(
                rule_id=rid_ht,
                severity=sev_ht,
                spoiler_free_tag=ht_tag,
                source_track="track1_text",
                chapter_or_ref=fact.chapter,
                media_scope="local_text",
                female_char=fc_out,
                non_mc_entity=target_name,
                detail_summary=detail_ht,
                evidence_quote=fact.evidence_quote,
                verification_status="verified",
                extra_note=ht_note,
            )

        # 0D-1. 纯战斗伤害/物理武器贯穿（如鱼叉贯穿濒死）、非性原生家庭苛责、女主暴打男配、无第三者离别等零性意味误报 → 放行不判雷！
        if _is_non_sexual_combat_or_irrelevant(fact, ledger):
            return None

        # 0D-1b. 无暧昧导师/长辈纯替女主向男主传话表达思念（非男女配暧昧纠缠）→ 不判 A03！
        if fact.category == "candidate_entanglement" and not target_is_empty:
            ambiguous_kw = ("暧昧", "约会", "拥抱", "牵手", "脸红", "独处", "喜欢对方", "爱慕对方", "情愫", "前男友", "追求", "心动", "亲密接触")
            is_wingman_relay = (
                _ledger_marks_non_romantic_relation(
                    fact.female_char, target_name, ledger, ("导师", "非暧昧", "长辈", "替其向男主传话")
                )
                and any(k in combined_text_early for k in ("转述", "替", "想念", "传话", "辩解", "非暧昧", "正常对话"))
            )
            if is_wingman_relay and not any(ak in combined_text_early for ak in ambiguous_kw):
                return None

        # 0D-1c. 严格清理误塞进 harass_countered 的无关剧情（女女阵营对峙、男主单挑决斗、精灵仪式、战场箭雨、葬礼正常社交等）
        if fact.category == "harass_countered":
            if target_is_female or fact.female_char.strip().lower() in _EMPTY_ENTITY_MARKERS:
                return None
            if any(k in combined_text_early for k in _IRRELEVANT_HARASS_COUNTERED_MARKERS):
                return None

        # 0D-2. 确定性防误报与同性降级：对象同为女性（非伪娘/非男性，且必须存在明确的非男主女性对象，避免 ent='无' 误标女女百合）！
        #   - 纯日常闺蜜/无性意味女女打斗囚禁 → 直接放行；
        #   - 若含明显女女/百合向色情羞辱或旧情（如高跟鞋踩胸舔唇、百合侍奉、女女前任）→ 降级为 A05 同性提示，绝不按非男主男性越界判 S 级！
        if target_is_female and fact.category in (
            "candidate_entanglement",
            "intimacy_boundary",
            "visual_body_boundary",
            "coercion_humiliation",
            "abduction_harass",
            "ex_or_substitute",
            "cheating_ntr",
        ):
            combined_f = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
            has_lewd_yuri = any(k in _strip_negated_sexual_phrases(combined_f) for k in _SEXUAL_OR_LEWD_MARKERS)
            # 口头威胁未实施身体动作，或明确标注女女无害走光放行，或完全无性意味的女女打斗/阴谋/闺蜜互动 → 直接放行
            if (
                not has_lewd_yuri
                or any(k in combined_f for k in ("未实施实际身体", "未碰她分毫", "非性意味", "意外走光", "放行"))
                or (
                    fact.category in ("coercion_humiliation", "abduction_harass")
                    and any(k in combined_f for k in _VERBAL_THREAT_ONLY_MARKERS)
                    and not _has_actual_violation_or_submission(combined_f)
                )
                or fact.category == "candidate_entanglement"
            ):
                return None
            # 含明确百合/女女向色情羞辱或肉体旧情 → 降级为 A 级同性提示（非男性越界，不判 S 级死刑）
            rid_y = "A05_LATE_POLARIZATION_RISK"
            sev_y, _ = self._lookup_rule_meta(rid_y, "A")
            return RuleHit(
                rule_id=rid_y,
                severity=sev_y,
                spoiler_free_tag="女女 / 百合向擦边或羞辱（同性，非男性越界）",
                source_track="track1_text",
                chapter_or_ref=fact.chapter,
                media_scope="local_text",
                female_char=fact.female_char,
                non_mc_entity=f"{target_name}（女）" if target_name and "女" not in target_name else target_name,
                detail_summary=fact.action_or_attitude.strip(),
                evidence_quote=fact.evidence_quote,
                verification_status="verified",
                extra_note="【同性降级说明】施害/互动对象同为女性（并非非男主男性或伪娘），已从 S 级降级为 A 级女女/百合向提示，供读者按自身口味评估。",
            )

        # 0E. 严格校验 A02「对人娇对主傲」：必须是对非男主男性撒娇/温柔/顺从/隐瞒关系，彻底过滤女女吃醋、爱慕男主日记、反向排他！
        if fact.category == "attitude_double_standard":
            if not _is_valid_double_standard_tsundere(
                fact, target_name, target_is_empty, target_is_female, target_is_mc
            ):
                return None

        # 0F. 后宫向预设（allow_mc_harem_intimacy=True）：男主不专一/开后宫/同时与多名女主交往绝不判 S 级！
        if self.rules.user_profile.allow_mc_harem_intimacy and fact.category in ("mc_collapse", "cheating_ntr"):
            if _is_pure_mc_harem_non_monogamy(f"{fact.action_or_attitude} {fact.event_outcome}", target_name):
                return None

        # 1. 查询最终跨卷账本中的角色身份（支持跨卷身份升级回溯！）
        final_tier = fact.female_role_hint
        if ledger and fact.female_char in ledger.characters:
            ledger_tier = ledger.characters[fact.female_char].role_tier
            if ledger_tier != "unknown":
                final_tier = ledger_tier

        extra_notes: list[str] = []
        combined_text = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
        is_verbal_threat_only = any(k in combined_text for k in _VERBAL_THREAT_ONLY_MARKERS)
        has_real_violation = (
            _has_actual_violation_or_submission(combined_text)
            or (fact.is_no_penetration_borderline and not is_verbal_threat_only)
        )
        has_clean_counter = any(k in combined_text for k in _CLEAN_COUNTER_MARKERS)
        is_passerby_chatter = (not is_public_exhibition) and _is_passerby_appearance_chatter(fact)

        # 2. 防误杀规则 A：纯配角暗黑背景（确认未进核心女主/候选后宫）→ 强制隔离 B01
        # 若当前预设在 S02/S09/A01 中明确将 side_female 纳入红线（如占有欲预设抓女配身体暧昧/兄控塞男友/配平），则尊重预设不降级！
        default_rid_for_cat = _CATEGORY_DEFAULT_RULE.get(fact.category, "")
        rule_covers_side_female = (
            default_rid_for_cat in self.rules_map
            and "side_female" in self.rules_map[default_rid_for_cat][1].applies_to
        )
        if (
            fact.category == "side_char_dark_past"
            or (
                final_tier == "side_female"
                and fact.category not in ("mc_collapse", "bait_pairing", "favoritism_double_standard", "harass_countered")
                and not rule_covers_side_female
            )
        ):
            rule_id = "B01_SIDE_CHAR_DARK_PAST"
            sev, tag = self._lookup_rule_meta(rule_id, "B")
            extra_notes.append("已按跨卷账本隔离为纯配角背景，不触发整书 S 级误杀。")
        # 3. 防误杀规则 B：单方面搭讪/要挟反杀、憋屈未反杀口头挑衅、奇幻反派口头恐吓未遂、或路人仅口嗨评价外貌（零走光零接触）→ B02
        elif (
            fact.category == "harass_countered"
            or is_passerby_chatter
            or (
                fact.category in ("coercion_humiliation", "abduction_harass")
                and not has_real_violation
                and (fact.mc_countered_cleanly or has_clean_counter or is_verbal_threat_only)
            )
            or (
                fact.mc_countered_cleanly
                and not has_real_violation
                and fact.category == "visual_body_boundary"
            )
        ):
            rule_id = "B02_REJECTED_OR_COUNTERED_HARASS"
            sev, tag = self._lookup_rule_meta(rule_id, "B")
            is_uncountered_frustration = any(k in combined_text for k in _UNCOUNTERED_FRUSTRATION_MARKERS)
            if is_passerby_chatter:
                tag = "路人口嗨 / 围观外貌（无走光无接触）"
                extra_notes.append(
                    "仅路人/旁观者围观外貌、窃窃私语或口嗨议论，未发生身体走光、私密部位窥视或实质肢体接触，已从 A 级被动走光降一档至 B 级观察（不计雷达风险与纯爱扣分）。"
                )
            elif is_uncountered_frustration:
                tag = "口头羞辱 / 憋屈桥段（无身体越界·未当场反杀）"
                extra_notes.append(
                    "仅言语挑衅/口头羞辱，未发生实质身体越界；但主角/女主未当场反杀打脸，属于剧情憋屈点，不标为「零憋屈反杀」。"
                )
            elif is_verbal_threat_only and not (fact.mc_countered_cleanly or has_clean_counter):
                tag = "反派口头威胁 / 恐吓未遂（无实质身体越界）"
                extra_notes.append(
                    "【奇幻打斗防误杀】仅出现反派口头放狠话/言语恐吓，未证实发生实质身体越界或女方屈服，不判 S 级红线；可点开原段核验后续结局。"
                )
            else:
                extra_notes.append(
                    "女主遭非男主男性搭讪/骚扰/威胁企图，已被当场拦阻冷拒或果断反杀清算（未发生实质身体越界或屈服），零憋屈，不计 S 级。"
                )
        # 4. 精准保护规则 C：误认匿名网友/马甲（若实际对象是男主本人 → 明确标注绝非接盘、仅提示初期非男主不可）
        elif fact.category == "misidentified_chat":
            combined_m = f"{fact.action_or_attitude} {fact.event_outcome}".strip()
            # 过滤被 AI 顺手塞进 A04 但实际并无“身份误认”的已知男主正常情侣互动
            explicit_non_mine = any(
                k in combined_m
                for k in (
                    "非雷点",
                    "放行",
                    "非越界",
                    "无越界",
                    "正常互动",
                    "正常亲密互动",
                    "正常情侣亲密互动",
                    "纯爱正常发糖",
                    "对象并非陌生网友",
                    "并非陌生网友",
                    "非第三者越界",
                    "非女主对非男主越界",
                    "对象明确是男主本人",
                    "属女主×男主",
                    "属对男主本人的",
                    "属男女主之间",
                    "无第三者介入",
                )
            )
            cleaned_m = re.sub(
                r"误以为(?:要|会|是男主|男主|对方是男主|自己要)[^，。；！？]{0,8}",
                "",
                combined_m,
            )
            has_identity_misid = any(
                k in cleaned_m
                for k in (
                    "误以为",
                    "误认",
                    "不知情",
                    "不知对方",
                    "不知道对方",
                    "不知是男主",
                    "不知道是男主",
                    "不知管理员",
                    "并不知管理员",
                    "并不知情",
                    "未察觉",
                    "未意识",
                    "初期不知",
                    "匿名网友",
                    "匿名管理员",
                    "匿名寄送",
                    "匿名对象",
                    "匿名身份",
                    "匿名论坛",
                    "匿名私聊",
                    "匿名私信",
                    "陌生网友",
                    "陌生威胁者",
                    "跨卷男主马甲核验",
                )
            )
            thought_was_mc = any(
                f"误以为对方是{mc}" in combined_m for mc in mc_set if len(mc) >= 2
            )
            if thought_was_mc or not has_identity_misid or (
                explicit_non_mine
                and not any(
                    strong in cleaned_m
                    for strong in (
                        "误以为",
                        "误认",
                        "初期不知",
                        "不知对方",
                        "不知是男主",
                        "不知管理员",
                        "并不知管理员",
                        "并不知情",
                        "未意识",
                        "匿名网友",
                        "匿名管理员",
                        "匿名论坛",
                        "匿名私聊",
                        "匿名私信",
                        "陌生网友",
                        "跨卷男主马甲核验",
                    )
                )
            ):
                return None

            rule_id = "A04_MISIDENTIFIED_LEWD_CHAT"
            sev, tag = self._lookup_rule_meta(rule_id, "A")
            if fact.actual_target_is_mc or any(
                k in combined_m for k in ("实为男主", "实际对象是男主", "实际对象为男主", "实际操控者为男主", "实际寄件人为男主", "实际是男主")
            ):
                tag = "误认匿名对象（实为男主·非接盘，仅初期非男主不可预警）"
                extra_notes.append(
                    "【防误解铁律】该匿名网友/神秘对象的真实身份就是男主本人（绝非第三者、绝非男主接盘！）；"
                    "保留此条仅提示女主当时尚不知对方是男主，属于「最开始不是非男主不可」的心态预警，供洁癖读者自行评估。"
                )
            else:
                extra_notes.append("女方误以为对方是陌生网友仍发送私密内容/口嗨约见（暂未证实为男主本人），请重点警惕。")
        else:
            # 5. 标准规则映射（严格执行四大禁豁免红线；若当前预设未启用 S09/S10 则平滑降级至 A05/A02）
            rule_id = _CATEGORY_DEFAULT_RULE.get(fact.category, "")
            if rule_id not in self.rules_map:
                fallback_map = {
                    "S09_BAIT_BOYFRIEND_OR_END_PAIRING": "A05_LATE_POLARIZATION_RISK",
                    "S10_DOUBLE_STANDARD_FAVORITISM": "A02_DOUBLE_STANDARD_TSUNDERE",
                }
                rule_id = fallback_map.get(rule_id, rule_id)
            if fact.suggested_rule_id in self.rules_map:
                # 仅在 suggested_rule_id 与事实类别同严重度或更高时采信，避免 AI 自行降级洗白
                sug_sev, _ = self.rules_map[fact.suggested_rule_id]
                def_sev, _ = self._lookup_rule_meta(rule_id, "A")
                rank = {"S": 3, "A": 2, "B": 1}
                if not rule_id or rank[sug_sev] >= rank[def_sev]:
                    rule_id = fact.suggested_rule_id
            if not rule_id:
                rule_id = "A01_PEEPING_GROPING_FANSERVICE"
            # 公开直播露出 / 线下当着全班大伙面公开做爱或露出 → 强制升格为 S02 主动/公众露出红线！
            if is_public_exhibition and fact.category in (
                "visual_body_boundary",
                "intimacy_boundary",
                "coercion_humiliation",
                "abduction_harass",
                "favoritism_double_standard",
            ):
                rule_id = "S02_NON_MC_INTIMACY"
            # 确定为女主（非纯路人）且与非男主发生实质性行为 → 无条件顶格 S 级大便，严禁降级为 A 级！
            heroine_non_mc_sex = (
                final_tier != "side_female"
                and not fact.actual_target_is_mc
                and not target_is_empty
                and not target_is_mc
                and _has_heroine_non_mc_sex(combined_text, target_name)
            )
            if heroine_non_mc_sex and self._lookup_rule_meta(rule_id, "A")[0] != "S":
                rule_id = "S02_NON_MC_INTIMACY"
            sev, tag = self._lookup_rule_meta(rule_id, "A")
            if heroine_non_mc_sex and sev == "S":
                extra_notes.append("触发最高铁律：确定为女主且与非男主发生实质性行为，无条件定性为 S 级核爆红线。")
            if is_public_exhibition and rule_id == "S02_NON_MC_INTIMACY":
                if public_exhibition_mode == "crowd":
                    tag = "公众场合露出 / 当众性行为（非男主围观）"
                    extra_notes.append(
                        "触发三档公众露出红线：虽互动对象包含男主，但场景处于上课时/班会前/当着全班或公众围观下进行性行为或露出，涉及女主身体与情事暴露于非男主面前。"
                    )
                else:
                    tag = "公开直播露出 / 自慰卖肉给非男主观众"
                    extra_notes.append("触发三档主动露出红线：面向公开直播间观众/陌生网友脱衣露出、自慰或接受打赏性表演，严禁放行。")

            if fact.involves_non_human_male and not self.rules.user_profile.exemptions.exempt_non_human_males:
                extra_notes.append("触发禁豁免红线：对象为雄性非人/式神/使魔，严禁豁免。")
            if fact.is_no_penetration_borderline and not self.rules.user_profile.exemptions.exempt_no_penetration:
                extra_notes.append("触发禁豁免红线：虽未实质插入但已构成脱衣/共浴/抚摸等越界，严禁豁免。")
            if fact.is_comedy_framed and not self.rules.user_profile.exemptions.exempt_comedy_fanservice:
                extra_notes.append("触发禁豁免红线：虽以搞笑福利包装，仍按实记录严禁洗白。")
            if rule_id == "S04_COERCION_MOLESTATION" and not has_real_violation and not fact.event_outcome.strip():
                extra_notes.append("提示：该条为把柄/口头要挟记录且正文未明示肢体侵犯，请结合原文段落确认女方是否屈服或当场反击。")

        detail_summary = fact.action_or_attitude.strip()
        outcome_txt = fact.event_outcome.strip()
        if outcome_txt and outcome_txt not in detail_summary:
            detail_summary = f"{detail_summary} 【最终结果】{outcome_txt}"

        non_mc_out = fact.non_mc_entity
        if is_public_exhibition and (target_is_empty or target_is_mc):
            non_mc_out = "全班同学 / 公众围观者" if public_exhibition_mode == "crowd" else "直播间观众 / 公开网友"
        if rule_id == "A04_MISIDENTIFIED_LEWD_CHAT" and (
            fact.actual_target_is_mc or "绝非男主接盘" in " ".join(extra_notes)
        ):
            non_mc_out = "无（实为男主匿名马甲）"

        return RuleHit(
            rule_id=rule_id,
            severity=sev,
            spoiler_free_tag=tag,
            source_track="track1_text",
            chapter_or_ref=fact.chapter,
            media_scope="local_text",
            female_char=fact.female_char,
            non_mc_entity=non_mc_out,
            detail_summary=detail_summary,
            evidence_quote=fact.evidence_quote,
            verification_status="verified",
            extra_note=" ".join(extra_notes),
        )

    def _reconcile_mc_masked_identity(
        self,
        facts: list[AtomicFact],
        ledger: CharacterLedger | None,
    ) -> list[AtomicFact]:
        """跨卷男主匿名马甲核验：若某女主在前文已确认与男主的匿名网友/超能力马甲发生过互动，
        后续章节回忆起同一手法的“无名神秘/超能力/匿名混蛋”时，自动纠偏避免被误判为 S07 接盘！"""
        if len(facts) < 2:
            return facts

        # 收集每位女主前文已确认的「实为男主匿名马甲」档案（最早块号 + 作案/互动特征词）
        mc_masked_profiles: dict[str, dict[str, Any]] = {}
        for f in facts:
            blob = f"{f.action_or_attitude} {f.event_outcome}".lower()
            is_confirmed_mc_masked = (
                f.category == "misidentified_chat" and f.actual_target_is_mc
            ) or (
                f.actual_target_is_mc
                and any(k in blob for k in ("匿名", "网友", "推特", "管理员", "幽灵", "透明", "超能力", "直播", "虚拟"))
            ) or any(
                k in blob for k in ("实际对象是男主", "实际对象为男主", "实际操控者为男主", "实为男主")
            )
            if not is_confirmed_mc_masked:
                continue
            fc = _strip_paren_gloss(f.female_char)
            if not fc or fc in ("无", "未知"):
                continue
            prof = mc_masked_profiles.setdefault(fc, {"min_chunk": f.chunk_index, "mo": set()})
            prof["min_chunk"] = min(prof["min_chunk"], f.chunk_index)
            for kw in _MASKED_MO_KEYWORDS:
                if kw in blob:
                    prof["mo"].add(kw)

        if not mc_masked_profiles:
            return facts

        # 收集账本中已登记的男主马甲别名
        mc_aliases_lower: set[str] = set()
        if ledger:
            for cname, rec in ledger.characters.items():
                if rec.role_tier == "mc" or rec.entity_species_gender == "mc":
                    mc_aliases_lower.add(cname.lower())
                    for a in rec.aliases:
                        if len(a.strip()) >= 2:
                            mc_aliases_lower.add(a.strip().lower())

        reconciled: list[AtomicFact] = []
        for f in facts:
            if f.category not in ("promiscuous_past", "intimacy_boundary", "coercion_humiliation"):
                reconciled.append(f)
                continue

            fc = _strip_paren_gloss(f.female_char)
            matched_prof = None
            for p_name, prof in mc_masked_profiles.items():
                if _same_entity_name(fc, p_name):
                    matched_prof = prof
                    break
            if matched_prof is None or f.chunk_index < matched_prof["min_chunk"]:
                reconciled.append(f)
                continue

            ent = f.non_mc_entity.strip()
            ent_l = ent.lower()
            text_l = f"{ent} {f.action_or_attitude} {f.event_outcome}".lower()

            # 只要涉及明确的真实第三方身份（前男友/学长/老师/援交等），绝不纠偏！
            if any(rp in ent for rp in _REAL_THIRD_PARTY_MARKERS):
                reconciled.append(f)
                continue

            is_masked_ent = any(mk in ent_l for mk in _MASKED_ENTITY_MARKERS) or any(
                ma in ent_l for ma in mc_aliases_lower
            )
            mo_overlap = {kw for kw in _MASKED_MO_KEYWORDS if kw in text_l} & matched_prof["mo"]
            if is_masked_ent and (mo_overlap or "超能力" in text_l or "匿名" in text_l or "推特" in text_l):
                # 若跨卷账本里曾误把该男主马甲写进该女主的 close_non_mc_partners，同步清理防止人物图谱画成假情敌
                if ledger:
                    for cname, crec in ledger.characters.items():
                        if _same_entity_name(cname, fc) and crec.close_non_mc_partners:
                            crec.close_non_mc_partners = [
                                p
                                for p in crec.close_non_mc_partners
                                if not (
                                    _same_entity_name(p, ent)
                                    or (any(mk in p.lower() for mk in _MASKED_ENTITY_MARKERS) and not any(rp in p for rp in _REAL_THIRD_PARTY_MARKERS))
                                )
                            ]
                reconciled.append(
                    f.model_copy(
                        update={
                            "category": "misidentified_chat",
                            "suggested_rule_id": "A04_MISIDENTIFIED_LEWD_CHAT",
                            "actual_target_is_mc": True,
                            "non_mc_entity": "无（实为男主匿名马甲）",
                            "event_outcome": (
                                "【跨卷男主马甲核验】结合前文已确认的男主匿名/超能力马甲互动记录，"
                                "此处女主提及的神秘对象实为男主本人（绝非第三者、绝非男主接盘！）；"
                                "已自动撤销接盘误判，仅作 A04 提示女主初期不知对方身份、最开始并非非男主不可。"
                            ),
                        }
                    )
                )
            else:
                reconciled.append(f)
        return reconciled

    def _reconcile_countered_threats(self, facts: list[AtomicFact]) -> list[AtomicFact]:
        """跨条 & 跨块要挟结局核验：若同一对角色在同章或紧邻下一块已被女方冷拒/男主反杀破局，
        且前半段要挟未发生实质身体越界或屈服，自动合并撤销拆条/跨块断章导致的 S04/S05 误报。"""
        if len(facts) < 2:
            return facts

        counter_facts = [
            (idx, f)
            for idx, f in enumerate(facts)
            if (
                f.category == "harass_countered"
                or f.mc_countered_cleanly
                or any(k in f"{f.action_or_attitude} {f.event_outcome}" for k in _CLEAN_COUNTER_MARKERS)
            )
            and f.non_mc_entity.strip().lower() not in _EMPTY_ENTITY_MARKERS
            and not _has_actual_violation_or_submission(f"{f.action_or_attitude} {f.event_outcome}")
            and not _has_non_mc_genital_honeytrap(f, False)
            and not f.is_no_penetration_borderline
        ]
        if not counter_facts:
            return facts

        suppressed_indices: set[int] = set()
        merged_quotes: dict[int, str] = {}
        merged_notes: dict[int, str] = {}

        for idx_x, fx in enumerate(facts):
            if fx.category not in ("coercion_humiliation", "abduction_harass"):
                continue
            if fx.non_mc_entity.strip().lower() in _EMPTY_ENTITY_MARKERS:
                continue
            if _detect_public_exhibition_mode(fx):
                continue
            text_x = f"{fx.action_or_attitude} {fx.event_outcome}".strip()
            # 一旦已发生实质身体越界（摸胸/脱衣/强吻等）或被迫屈服，绝不因事后反杀而撤销！
            is_verbal_x = any(k in text_x for k in _VERBAL_THREAT_ONLY_MARKERS)
            if _has_actual_violation_or_submission(text_x) or (
                fx.is_no_penetration_borderline and not is_verbal_x
            ):
                continue

            for idx_y, fy in counter_facts:
                if idx_y == idx_x:
                    continue
                if not _same_entity_name(fx.female_char, fy.female_char):
                    continue
                if not _same_entity_name(fx.non_mc_entity, fy.non_mc_entity):
                    continue

                same_chapter = bool(fx.chapter.strip() and fx.chapter.strip() == fy.chapter.strip())
                same_or_next_chunk = 0 <= (fy.chunk_index - fx.chunk_index) <= 1
                if not (same_chapter or same_or_next_chunk):
                    continue

                # 确认同一场要挟已被有效化解/反杀：撤销前半段未遂 S04，并把原段与说明合并到反杀条 B02
                suppressed_indices.add(idx_x)
                if fx.evidence_quote.strip() and not fy.evidence_quote.strip():
                    merged_quotes[idx_y] = fx.evidence_quote.strip()
                merged_notes[idx_y] = (
                    "【跨段结局核验】前半段要挟未发生实质身体越界或屈服，已在同章/紧邻后续情节被破局反杀或冷拒，已自动撤销 S04 误报。"
                )
                break

        if not suppressed_indices:
            return facts

        reconciled: list[AtomicFact] = []
        for idx, f in enumerate(facts):
            if idx in suppressed_indices:
                continue
            if idx in merged_quotes or idx in merged_notes:
                updates: dict[str, Any] = {}
                if idx in merged_quotes:
                    updates["evidence_quote"] = merged_quotes[idx]
                if idx in merged_notes and not f.event_outcome.strip():
                    updates["event_outcome"] = merged_notes[idx]
                reconciled.append(f.model_copy(update=updates))
            else:
                reconciled.append(f)
        return reconciled

    def _deduplicate_hits(self, hits: list[RuleHit]) -> list[RuleHit]:
        """去重相邻块 Overlap 与联网同一女角重复归并至 S07 的重复取证。"""
        deduped: list[RuleHit] = []
        seen: set[tuple[str, str, str, str]] = set()
        seen_web_s07_by_char: dict[str, int] = {}
        for h in hits:
            fc = h.female_char.strip()
            if h.source_track == "track2_web" and h.rule_id == "S07_PROMISCUOUS_PAST_TAKEOVER" and fc:
                if fc in seen_web_s07_by_char:
                    existing = deduped[seen_web_s07_by_char[fc]]
                    merged_urls = list(dict.fromkeys([*existing.source_urls, *h.source_urls]))
                    existing.source_urls = merged_urls
                    continue
                seen_web_s07_by_char[fc] = len(deduped)
            key = (
                h.rule_id,
                h.source_track,
                fc,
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
            web_blob = f"{f.spoiler_free_tag} {f.decoded_summary} {f.raw_slang_excerpt}"
            # 0. 轻小说常见感慨/同学爱慕防误杀：仅路人/同学单方面感叹女主好看可爱、想约会（无下流意淫、无走光接触、女主无回应）→ 连 B 级都不算，直接跳过！
            if (
                f.rule_id
                in (
                    "A03_CANDIDATE_ENTANGLEMENT",
                    "A01_PEEPING_GROPING_FANSERVICE",
                    "A05_LATE_POLARIZATION_RISK",
                    "B02_REJECTED_OR_COUNTERED_HARASS",
                    "B03_UNVERIFIED_RUMOR",
                )
                and _is_unilateral_admiration_sigh(web_blob)
            ):
                continue

            # 1. 后宫向预设防误杀：仅批评“男主不专一 / 开后宫 / 多女主非1v1”而不含女主×非男主越界的条目，绝不打 S 级！
            if self.rules.user_profile.allow_mc_harem_intimacy and f.verification_status != "unverified_rumor":
                if f.rule_id in ("S01_NTR_CHEATING", "S06_MC_SIMP_OR_GIVE_AWAY") and _is_pure_mc_harem_non_monogamy(web_blob):
                    continue
                # 仅因走 IF 线而非大团圆后宫（明确未把败犬硬塞给路人男配平）→ 降为 A05 分化提示，不判 S09 配平死刑
                if (
                    f.rule_id == "S09_BAIT_BOYFRIEND_OR_END_PAIRING"
                    and ("IF" in web_blob or "if线" in web_blob.lower())
                    and any(k in web_blob for k in ("未见把败犬硬塞", "未配平", "无配平", "各自收束", "独立结局"))
                    and not _has_heroine_non_mc_sex(web_blob)
                ):
                    rid = "A05_LATE_POLARIZATION_RISK"
                    sev, tag = self._lookup_rule_meta(rid, "A")
                    hits.append(
                        RuleHit(
                            rule_id=rid,
                            severity=sev,
                            spoiler_free_tag=f.spoiler_free_tag or tag,
                            source_track="track2_web",
                            chapter_or_ref=" / ".join(f.source_communities) or f.media_scope,
                            media_scope=f.media_scope,
                            female_char="、".join(c.strip() for c in f.involved_characters[:3] if c.strip()),
                            detail_summary=f.decoded_summary,
                            raw_slang_excerpt=f.raw_slang_excerpt,
                            verification_status=f.verification_status,
                            source_urls=f.source_urls,
                            extra_note="后宫/IF 线结局形态分化（未见女角配平给男配或路人男），按 A05 提示不判 S09 死刑。",
                        )
                    )
                    continue

            # 孤证去谣言保护：unverified_rumor 强制降级 B03，不误杀
            if f.verification_status == "unverified_rumor":
                rid = "B03_UNVERIFIED_RUMOR"
                sev, tag = self._lookup_rule_meta(rid, "B")
                note = "孤证传闻，缺乏多源佐证，已自动隔离至 B 级折叠提示。"
            elif (
                f.rule_id in ("S03_EX_OR_WHITE_MOONLIGHT", "S06_MC_SIMP_OR_GIVE_AWAY", "A05_LATE_POLARIZATION_RISK")
                and _is_mc_own_white_moonlight(web_blob)
            ):
                # 代入男主视角·男主白月光精准分流：伴随舔狗/龟男严判 S06；无舔狗行为且预设启用 B04 则下放 B 级观察
                if _has_mc_simp_or_toxic_moonlight(web_blob):
                    rid = "S06_MC_SIMP_OR_GIVE_AWAY"
                    sev, default_tag = self._lookup_rule_meta(rid, "S")
                    tag = f.spoiler_free_tag if (f.spoiler_free_tag and any(k in f.spoiler_free_tag for k in ("舔狗", "龟男", "崩坏"))) else "男主白月光舔狗 / 龟男崩坏"
                    note = "触发男主崩坏红线：男主因白月光伴随舔狗/龟男倒贴、当提款机或伤害正宫行为，严判 S06！"
                elif "B04_MC_WHITE_MOONLIGHT" in self.rules_map:
                    rid = "B04_MC_WHITE_MOONLIGHT"
                    sev, tag = self._lookup_rule_meta(rid, "B")
                    note = "代入男主视角：仅男主本人有白月光/过往情史且未伴随舔狗龟男行为，按当前预设从 S 级下放至 B 级观察（女主白月光仍铁打 S 级不变）。"
                else:
                    rid = f.rule_id if f.rule_id in self.rules_map else "S03_EX_OR_WHITE_MOONLIGHT"
                    sev, default_tag = self._lookup_rule_meta(rid, f.severity)
                    tag = f.spoiler_free_tag or default_tag
                    note = "近期口碑反转实锤（高权重覆盖早期好评）。" if f.is_recent_reversal else ""
            else:
                rid = f.rule_id if f.rule_id in self.rules_map else (
                    "S08_OUT_OF_BAND_BACKSTAB" if f.severity == "S" else "A05_LATE_POLARIZATION_RISK"
                )
                sev, default_tag = self._lookup_rule_meta(rid, f.severity)
                tag = f.spoiler_free_tag or default_tag
                note = "近期口碑反转实锤（高权重覆盖早期好评）。" if f.is_recent_reversal else ""
                # 2. 铁锤底线：实锤风评明确涉及「女主前期/过往与非男主实质性关系 / 接盘 / 非处」→ 强制标明「接盘」并归入 S07！
                if _is_takeover_or_promiscuous_past(web_blob):
                    is_post_dating_ntr = any(
                        k in web_blob for k in ("婚内出轨", "戴绿帽", "夫前目犯", "背着男主偷情", "背着男主出轨")
                    )
                    if not is_post_dating_ntr and "S07_PROMISCUOUS_PAST_TAKEOVER" in self.rules_map:
                        rid = "S07_PROMISCUOUS_PAST_TAKEOVER"
                    sev, default_tag = self._lookup_rule_meta(rid, "S")
                    if any(v in tag for v in ("多线成人关系", "非单一排他", "非纯爱", "多角关系")):
                        tag = "非处 / 接盘（女主前期与非男主性史未改）"
                    elif "接盘" not in tag:
                        tag = f"{tag}（含接盘 / 非处）"
                    note = (
                        note
                        + " 触发 S07 接盘红线：主要女主前期/过往与非男主存在实质性关系（即便后期换编辑转纯爱或走 IF 线，前期剧情未改仍属接盘雷点）。"
                    ).strip()
                elif sev != "S" and _has_heroine_non_mc_sex(web_blob):
                    rid = "S02_NON_MC_INTIMACY"
                    sev, default_tag = self._lookup_rule_meta(rid, "S")
                    tag = f.spoiler_free_tag or default_tag
                    note = (note + " 触发最高铁律：确定为女主且与非男主发生实质性行为，无条件定性 S 级。").strip()

            hits.append(
                RuleHit(
                    rule_id=rid,
                    severity=sev,
                    spoiler_free_tag=tag,
                    source_track="track2_web",
                    chapter_or_ref=" / ".join(f.source_communities) or f.media_scope,
                    media_scope=f.media_scope,
                    female_char="、".join(c.strip() for c in f.involved_characters[:3] if c.strip()),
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

        # 3. 轨道一正文原子取证（跨卷男主马甲核验 + 跨段要挟反杀核验 + 男主身份/女性闺蜜误报过滤）
        mc_names = self._collect_mc_names(ledger)
        reconciled_facts = self._reconcile_mc_masked_identity(list(atomic_facts or []), ledger)
        reconciled_facts = self._reconcile_countered_threats(reconciled_facts)
        for fact in reconciled_facts:
            hit = self._classify_atomic_fact(fact, ledger, mc_names=mc_names)
            if hit is not None:
                all_hits.append(hit)

        # 4. 轨道二全网风评
        all_hits.extend(self._convert_web_hits(web_result))

        all_hits = self._deduplicate_hits(all_hits)

        s_hits = [h for h in all_hits if h.severity == "S" and h.verification_status != "unverified_rumor"]
        a_hits = [h for h in all_hits if h.severity == "A"]
        b_hits = [h for h in all_hits if h.severity == "B" or (h.severity == "S" and h.verification_status == "unverified_rumor")]

        # 5. 最终定级（过滤非暧昧亲属/导师监控噪音，并将“仅题材压抑/口味提示”与真实走光/微毒分开定级！）
        from minesweeper.report.visuals import (
            derive_precise_verdict_badge,
            filter_effective_watchlist_pairs,
            is_pure_taste_polarization_a05,
            split_b_highlights_and_observed,
        )

        eff_watchlist = filter_effective_watchlist_pairs(watchlist_pairs or [])
        real_a_hits = [h for h in a_hits if not is_pure_taste_polarization_a05(h)]
        taste_a_hits = [h for h in a_hits if is_pure_taste_polarization_a05(h)]
        _b_clean_hits, b_obs_hits = split_b_highlights_and_observed(b_hits)

        web_empty_only = (
            atomic_facts is None
            and blacklist_record is None
            and web_result is not None
            and web_result.raw_snippet_count == 0
        )
        if s_hits:
            verdict: VerdictCode = "RED"
        elif real_a_hits or eff_watchlist or web_empty_only:
            verdict = "YELLOW"
        else:
            verdict = "GREEN"

        badge_cfg = self.rules.verdict_badges.get(verdict)
        if web_empty_only and not a_hits and not s_hits:
            verdict_badge = "🟡 情报不足（联网检出 0 条，暂勿盲冲）"
        elif verdict == "RED":
            verdict_badge = badge_cfg.badge if badge_cfg else "🔴 核爆死刑（踩中核心红线）"
        else:
            # 动态按实际命中类型生成精准徽章，绝不对零走光作品误挂「含走光或微毒」
            temp_rep = AuditReport(
                work_title=work_title,
                verdict=verdict,
                verdict_badge=badge_cfg.badge if badge_cfg else verdict,
                s_hits=s_hits,
                a_hits=a_hits,
                b_hits=b_hits,
                watchlist_pairs=eff_watchlist,
            )
            verdict_badge = derive_precise_verdict_badge(temp_rep)

        # 6. 构造防剧透一图流雷点雷达（严格不含角色名/章节剧透）
        radar_counter: Counter[tuple[str, str, str]] = Counter()
        for h in [*s_hits, *a_hits, *b_obs_hits]:
            radar_counter[(h.severity, h.spoiler_free_tag, h.source_track)] += 1

        sev_order = {"S": 0, "A": 1, "B": 2}
        radar_tags: list[dict[str, str | int]] = [
            {"severity": sev, "tag": tag, "source": src, "count": cnt}
            for (sev, tag, src), cnt in sorted(
                radar_counter.items(), key=lambda kv: (sev_order.get(kv[0][0], 9), -kv[1])
            )
        ]

        standardized_tags = list(dict.fromkeys(h.spoiler_free_tag for h in [*s_hits, *a_hits]))

        # 7. 精简核心安全提示（仅聚焦排雷结果，不画蛇添足铺陈爽点）
        positive_signals: list[str] = []
        if not s_hits and not real_a_hits and not web_empty_only and (atomic_facts is not None or web_result is not None):
            positive_signals.append("未检出 S/A 级核心越界雷点")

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
                f"未检出实锤 S 级核爆，但命中 {len(real_a_hits)} 项 A 级轻度预警"
                + (f"及 {len(eff_watchlist)} 组需跨卷重点追踪的人物关系" if eff_watchlist else "")
                + "；建议按个人耐受度核对下方原文后再决定入坑。"
            )
        elif taste_a_hits:
            advice_parts.append(
                f"当前扫描范围内未触发任何 S 级硬雷或走光/双标/越界微毒，仅含 {len(taste_a_hits)} 条剧情节奏/题材压抑口味提示，纯爱党可放心阅读。"
            )
        else:
            advice_parts.append("当前扫描范围内未触发 S 级与 A 级雷点，整体感情线与观感较为安全，可放心入坑。")
        if b_obs_hits:
            advice_parts.append(f"另有 {len(b_obs_hits)} 项 B 级隔离观察提示（纯配角背景 / 憋屈桥段 / 存疑孤证），不计入主警报。")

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
            watchlist_pairs=eff_watchlist,
            character_ledger=ledger,
            author_detailed_evidence=author_detail,
            author_source_urls=author_urls,
            web_sources=web_result.web_sources if web_result else [],
        )
