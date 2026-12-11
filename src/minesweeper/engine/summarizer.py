"""全书感情线归宿 & 男女主双侧雷点总结合成器（严格折叠防剧透）。"""

from __future__ import annotations

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient
from minesweeper.models import (
    AuditReport,
    CharacterLedger,
    NovelSummaryDossier,
    WebAuditResult,
)

_DOSSIER_SYSTEM_PROMPT = """你是一名毒舌但极其客观精准的「轻小说 / 漫画 / 动漫 / Galgame 感情线总评师」，服务于代入**男主视角**的纯爱/全员排他后宫读者。

请根据给出的排雷取证明细、跨卷人物账本、末尾章节摘录与全网社区风评摘要，生成一份清晰直观的「结局归宿 & 男女主双侧雷点总结档案」：

【核心编写铁律】
0. **说清“这部作品在讲什么、前期与后期风格如何演变、主要角色关系如何”**：
   - `story_synopsis`：用 **4~6 句（约 180~320 字）**饱满、清晰的大白话完整介绍作品，涵盖：① 世界观背景、男主身份与开篇引子；② 核心剧情主线与节奏基调，**如实交代前中后期风格/路线演变**（例如前期是黑暗心机/成人社团/胃疼冲突，中后期是否发生换编辑/换编剧、转向纯爱路线或开放 IF 线，且前期争议剧情是否保留未改）；③ 主要女主阵营与人物格局看点（不要剧透最终结局具体反转，但让没看过的人一眼看清全貌与阅读预期）；
   - `genre_tags`：给出 3~6 个准确的题材与风格标签（如 `现代校园`、`成人向`、`韩漫`、`奇幻冒险`、`恋爱喜剧`、`后宫爽文`、`前期黑历史/后期转纯爱`、`暗黑胃疼`）；
   - `romance_structure`：用一句短语概括感情线形态（如 `单女主1v1纯爱`、`多女主排他后宫`、`前期混乱成人向+后期转纯爱单线/IF线`、`多角党争扭曲拉扯`）；
   - 为每位女角色填写简短的 `relation_to_mc`（4~8 字，如 `正宫青梅`、`社团社长`、`同班优等生`、`兄控妹妹`、`前女友`），供本地代码自动绘制人物关系图谱！
1. **明确回答“男主最后和谁在一起了”**：
   - 如果是全本扫描或有可靠联网风评/结局信息（如已完结漫画、动漫或轻小说），必须直白说清最终结局类型（单女主纯爱HE / 全员后宫HE / 开放式 / 党争胃疼 / BE烂尾）以及男主最终和哪位（或哪几位）女性在一起，以及感情线最终有没有烂尾/吃回头草；若是漫画/动画连载中，标为 `"未完结或未扫至结局"` 并交代最新连载进度。
   - **严禁幻觉编造**：如果标注了 `is_partial_scan=true`（例如仅试扫了前 34 章），必须将 `is_partial_scan` 设为 `true`、`ending_type` 设为 `"未完结或未扫至结局"`，并在 `final_partner_summary` 中明确说明“仅扫描至当前进度，尚未到结局，以下为目前感情线主线倾向”；若是纯联网风评模式且某角色缺乏可靠情报，请如实标 `"信息不足"`，绝不编造角色或剧情！
2. **男主视角（MC POV）红线一致 & 角色风评评分体系**：
   - **男主侧总结**：客观交代男主的性格、行动力与槽点——有无亲手送女、龟男窝囊、圣母原谅、接盘前期非处女主、抛弃忠诚好女友回流吃毒草；若男主行动力强、果断清算反派、不憋屈，也要如实写进 `strengths`。
     - 给出 `reputation_score`（0~100：果断护短/爽感足 80~100；普通略有犹豫 55~79；窝囊龟男/送女/接盘/吃毒草 0~45）、`reputation_summary`（1 句凝练的读者风评评价）及 2~4 个 `trait_tags`。
   - **逐位主要女性角色档案（`heroines`）**：
     - 只列入重要女性角色（核心女主、候选后宫、前女友/重要女配，按戏份排序，最多 8 位，跳过纯路人）。
     - **严禁把“女主对男主本人亲密、接吻、同床、撒娇、思念男主”写成雷点！** 读者代入男主视角，只关心该女角色是否与**除男主以外的对象**越界、脚踏两条船、拿男主当代餐、双标（对人娇对主傲）、隐瞒黑历史或背刺男主。
     - **前期非处 / 接盘黑历史未改铁律**：若某主要女主前期或过往与非男主男性发生过随意/功利性行为（如与男社员做菜）或有教唆他人当众扒光其他女主衣物等恶行，即便后期换编辑洗白、转纯爱或开放 IF 线，只要前期剧情未改，必须在她的 `red_flags` 和 `reputation_summary` 中明确标出 **「接盘 / 非处（前期黑历史未改）」** 及具体恶行，绝不可因后期洗白就评成高分纯爱！
     - **严禁把「匿名对象实为男主本人（A04 · 非接盘）」误写成“与陌生人发生关系/男主接盘”！** 若取证明确指出匿名网友/神秘人其实就是男主本人，总结与 `red_flags` 必须如实写明“该匿名对象实为男主本人（绝非第三者/非接盘），仅提示女主初期不知对方是男主、最开始并非非男主不可”。
     - 若某位女主在全书/当前进度中对男主排他、未与其他男性越界，大胆标为 `"纯爱排他"`、给出高风评分（85~100）并在 `red_flags` 写空列表，让读者一眼分辨“作品里哪些女角色干净、哪些是毒雷”！
     - 为每位女角色输出 `reputation_score`（0~100，与 `exclusivity_rating` 一致：纯爱排他 85~100、微毒需观察 50~82、踩雷重灾区 0~45、信息不足填 60）、`reputation_summary`（1~2 句结合正文与社区主流口碑的风评短评）及 2~4 个 `trait_tags`！
3. **直白干练、拒绝官方废话**：`story_synopsis` 写全写透（4~6 句交代设定、主线与前后期路线转折），其余每条雷点/亮点控制在 1 句话内、带关键事实或章节/卷话定位，让读者一眼看清作品全貌、角色风评高下与排雷结论。
"""


class NovelDossierSynthesizer:
    def __init__(self, settings: AppSettings, llm: BaseLLMClient) -> None:
        self.settings = settings
        self.llm = llm

    def synthesize(
        self,
        report: AuditReport,
        ledger: CharacterLedger | None = None,
        ending_excerpt: str = "",
        is_partial_scan: bool = False,
        web_result: WebAuditResult | None = None,
    ) -> NovelSummaryDossier:
        sections: list[str] = [
            f"作品名：《{report.work_title}》",
            f"作者：{report.author_name or '未知'}",
            f"当前扫描范围：{report.scanned_scope_note or '标准扫描'}",
            f"是否为局部试扫（未到结局）：{'是 (is_partial_scan=true)' if is_partial_scan else '否（全本或联网总评）'}",
            f"当前综合定级：{report.verdict_badge}（S={len(report.s_hits)}, A={len(report.a_hits)}, B={len(report.b_hits)}）",
            "",
        ]

        if ledger and ledger.characters:
            sections.append("【跨卷人物账本】")
            for rec in list(ledger.characters.values())[:25]:
                aliases = f"（别名:{'/'.join(rec.aliases[:3])}）" if rec.aliases else ""
                partners = f" | 密切非男主:{','.join(rec.close_non_mc_partners[:3])}" if rec.close_non_mc_partners else ""
                sections.append(
                    f"- {rec.canonical_name}{aliases} [{rec.role_tier} / {rec.entity_species_gender}]{partners}"
                )
            if ledger.protagonist_tone_notes:
                sections.append("【男主行动力/观感摘录】")
                for n in ledger.protagonist_tone_notes[:10]:
                    sections.append(f"- {n}")
            sections.append("")

        if report.s_hits:
            sections.append("【S 级核心雷点取证】")
            for h in report.s_hits[:20]:
                sections.append(
                    f"- [{h.rule_id}] ({h.chapter_or_ref}) 女方:{h.female_char or '-'} × 非男主:{h.non_mc_entity or '-'} => {h.detail_summary}"
                )
            sections.append("")

        if report.a_hits:
            sections.append("【A 级微毒/纠缠预警（精选前 20 条）】")
            for h in report.a_hits[:20]:
                extra = f" ({h.extra_note})" if h.extra_note else ""
                sections.append(
                    f"- [{h.rule_id}] ({h.chapter_or_ref}) 女方:{h.female_char or '-'} × 非男主:{h.non_mc_entity or '-'} => {h.detail_summary}{extra}"
                )
            sections.append("")

        if web_result and (
            web_result.spoiler_free_web_summary
            or web_result.findings
            or web_result.web_context_excerpts
        ):
            sections.append("【轨道二联网风评、剧情介绍与结局情报】")
            if web_result.spoiler_free_web_summary:
                sections.append(web_result.spoiler_free_web_summary)
            for wf in web_result.findings[:12]:
                sections.append(f"- ({wf.media_scope} / {wf.rule_id}) {wf.decoded_summary}")
            if web_result.web_context_excerpts:
                sections.append("\n【高信噪比社区长评与百科介绍摘录（供写全作品介绍、前后期风格演变与角色档案）】")
                budget = 6500
                for ex in web_result.web_context_excerpts[:14]:
                    if budget <= 0:
                        break
                    chunk_txt = ex[: min(len(ex), budget)]
                    sections.append(chunk_txt)
                    budget -= len(chunk_txt)
            sections.append("")

        if ending_excerpt.strip():
            label = "【已扫描范围末尾章节摘录（仅用于确认当前感情线进展）】" if is_partial_scan else "【全书末尾/结局章节原文摘录（用于准确确认男主最后和谁在一起了）】"
            sections.append(label)
            sections.append(ending_excerpt[:6500])

        user_prompt = "\n".join(sections)
        dossier = self.llm.complete_json(
            system_prompt=_DOSSIER_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_model=NovelSummaryDossier,
            model_override=self.settings.model_judge,
            temperature=0.15,
            max_tokens=3072,
        )
        # 强制安全兜底：局部试扫绝不误标完结结局
        if is_partial_scan:
            dossier.is_partial_scan = True
            if dossier.ending_type != "未完结或未扫至结局":
                dossier.ending_type = "未完结或未扫至结局"
        return dossier
