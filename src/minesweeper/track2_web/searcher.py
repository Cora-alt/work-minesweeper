"""轨道二全网风评、跨载体核验与作者场外背刺审计引擎。"""

from __future__ import annotations

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient, GeminiLLMClient
from minesweeper.models import WebAuditResult, WebSearchSnippet
from minesweeper.track2_web.decoder import annotate_slang_hints, detect_community_name
from minesweeper.track2_web.queries import build_web_search_queries
from minesweeper.track2_web.search_backend import (
    BaseSearchBackend,
    create_search_backend,
)


def _build_web_audit_system_prompt(settings: AppSettings) -> str:
    rules = settings.rules
    slang_text = rules.format_slang_glossary_text()
    rules_text = rules.format_rules_summary_for_prompt()
    media_formats = "、".join(rules.pipeline_defaults.media_formats_to_verify)
    return f"""你是一名极其严谨的「全网作品风评与作者前科核验员」，服务于一位**纯爱/全员排他后宫爽文读者**。

【你的核心职责】
结合提供的全网搜索摘要（以及你对已公开发行经典动漫/轻小说/漫画/游戏及作者口碑的客观核验），按以下铁律输出结构化风评审计结果：

1. **防吞黑话与 Emoji 强制语义解码**：
   必须将贴吧/NGA/知乎等社区的谐音、缩写与 Emoji 黑话完整还原为客观事实，严禁因黑话隐晦而漏判！参考词典：
{slang_text}

2. **四大行业盲区铁律（严禁洗白豁免）**：
   - 严禁以“早期后宫老番搞笑福利”豁免路人/男配看胸、看内裤、走光、揩油或要挟猥亵；
   - 严禁以“非人雄性对象（如雄性式神、使魔、人外）”豁免共浴、脱衣、抚摸、亲密擦边；
   - 严禁以“青年漫分级未画实质插入”豁免实质脱衣/共浴/抚摸/留宿；
   - 必须高度重视**作者场外背刺**（作者本人在 X/Twitter、Fanbox、同人志、单行本外传或续作画出/写出后宫与他人越界或毁前作女主）。

3. **跨载体一致性核验**：
   在 `media_matrix` 中尽量覆盖：{media_formats}。
   状态取值：`SAFE`（明确安全）、`WARN`（存在微毒/删减差异/党争分化）、`KILL`（实锤 S 级雷点）、`UNKNOWN`（无该载体或未检出可靠信息）。
   特别注意：若动画版删减/停留在前期正常剧情，但漫画原著/轻小说后期/游戏原版/外传/作者 X 存在实锤雷点，必须如实标出差异，切勿被动画前期好评误导！

4. **时间线反转权重优先 & 交叉核验去谣言**：
   - 若早期口碑很好但近期（如近 1~2 年）因后期剧情、结局、外传或作者 X 场外图爆发大规模炎上/破防，必须以**最新实锤结论**覆盖旧好评，并将 `timeline_reversal_detected` 和对应条目的 `is_recent_reversal` 设为 `true`。
   - 区分实锤（`verified`：多处社区读者描述一致，或有明确卷/话/集数、原文/原图佐证）与孤证传闻（`unverified_rumor`：仅有单一匿名评论或明显党争互黑且无实据）。孤证传闻必须归入 `B03_UNVERIFIED_RUMOR`（`severity="B"`），绝不误判 S 级。

5. **严禁捏造 URL**：
   `source_urls` 中只能填写输入搜索结果中真实出现过的 URL；若某条经典公认事实来自常识核验而搜索摘要未附带链接，可留空 `source_urls` 并在 `source_communities` 中注明“联网摘要补充/公开共识”。

【S / A / B 规则编号】
{rules_text}
"""


def _format_snippets_for_prompt(
    work_title: str,
    author_name: str,
    snippets: list[WebSearchSnippet],
    settings: AppSettings,
) -> str:
    blocks: list[str] = [
        f"目标作品：《{work_title}》",
        f"作者（如已知）：{author_name or '未知（请尝试从检索结果中识别）'}",
        f"共检索到去重摘要条数：{len(snippets)}",
        "",
    ]

    all_text = "\n".join(f"{s.title} {s.snippet}" for s in snippets)
    slang_hits = annotate_slang_hints(all_text, settings.rules)
    if slang_hits:
        blocks.append("【系统预检出的黑话关键词提示】")
        blocks.extend(f"- {h}" for h in slang_hits)
        blocks.append("")

    if not snippets:
        blocks.append(
            "【注意】本次实时搜索未返回网页摘要（可能因网络受限或作品冷门）。"
            "若你对该公开发行作品/作者有高度确凿的公开实锤共识，请谨慎标出并说明来源；"
            "若不了解或存疑，切勿编造剧情，请保持 media_matrix 为 UNKNOWN 且 findings 为空。"
        )
    else:
        blocks.append("【实时全网检索摘要】")
        for idx, s in enumerate(snippets[:28], start=1):
            comm = detect_community_name(s.url)
            blocks.append(
                f"[{idx}] ({s.dimension} | 来源: {comm})\n"
                f"标题: {s.title}\n"
                f"URL: {s.url}\n"
                f"摘要: {s.snippet}\n"
            )

    return "\n".join(blocks)


class Track2WebAuditor:
    """全网风评检索与黑话解码核验引擎。"""

    def __init__(
        self,
        settings: AppSettings,
        llm: BaseLLMClient,
        search_backend: BaseSearchBackend | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.search_backend = search_backend or create_search_backend(settings)

    def audit_work(self, work_title: str, author_name: str = "") -> WebAuditResult:
        specs = build_web_search_queries(work_title=work_title, author_name=author_name)
        system_prompt = _build_web_audit_system_prompt(self.settings)

        # 若使用 Gemini 原生 Google Search Grounding（两段式：先搜集带引用文本，再结构化）
        if (
            self.settings.web_search_backend == "gemini"
            and isinstance(self.llm, GeminiLLMClient)
        ):
            raw_query_prompt = (
                f"请用 Google Search 全面检索作品《{work_title}》"
                f"{f'（作者：{author_name}）' if author_name else ''}"
                "在贴吧、NGA、知乎、Bangumi、豆瓣、X (Twitter)、Fanbox 上的最新排雷/避雷/NTR/擦边/跨载体差异与作者场外背刺风评，"
                "如实列出各载体与近期口碑反转事实及原文黑话。"
            )
            grounded_text, citations = self.llm.search_grounded_text(
                system_prompt=system_prompt,
                user_prompt=raw_query_prompt,
            )
            snippets = [
                WebSearchSnippet(
                    query="gemini_google_search",
                    dimension="Gemini 联网搜索",
                    title=c.get("title", ""),
                    url=c.get("url", ""),
                    snippet=grounded_text[:3000] if i == 0 else "(见上方综合摘要)",
                )
                for i, c in enumerate(citations)
            ]
            user_prompt = (
                f"目标作品：《{work_title}》 作者：{author_name or '未知'}\n\n"
                f"【Gemini Google Search 原始汇总】\n{grounded_text}\n\n"
                "【真实引用链接列表】\n"
                + "\n".join(f"- {c.get('title','')}: {c.get('url','')}" for c in citations)
            )
            result = self.llm.complete_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=WebAuditResult,
                model_override=self.settings.model_web,
                temperature=0.1,
                max_tokens=4096,
            )
            result.queries_executed = [s.query for s in specs]
            result.raw_snippet_count = len(snippets)
            return result

        # 默认路径（DeepSeek + 免费 DDGS / 可选 Tavily·Bocha）
        snippets = self.search_backend.search_many(specs, max_results_per_query=6, max_workers=2)
        user_prompt = _format_snippets_for_prompt(
            work_title=work_title,
            author_name=author_name,
            snippets=snippets,
            settings=self.settings,
        )
        result = self.llm.complete_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=WebAuditResult,
            model_override=self.settings.model_web,
            temperature=0.1,
            max_tokens=4096,
        )
        result.work_title = work_title
        if author_name and not result.author_name:
            result.author_name = author_name
        result.queries_executed = [s.query for s in specs]
        result.raw_snippet_count = len(snippets)

        # 过滤掉模型可能幻觉出的非真实 URL
        valid_urls = {s.url for s in snippets if s.url}
        for finding in result.findings:
            finding.source_urls = [u for u in finding.source_urls if u in valid_urls]
            if finding.source_urls and not finding.source_communities:
                finding.source_communities = list(
                    dict.fromkeys(detect_community_name(u) for u in finding.source_urls)
                )
        result.author_reputation.source_urls = [
            u for u in result.author_reputation.source_urls if u in valid_urls
        ]
        return result
