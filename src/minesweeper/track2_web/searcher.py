"""轨道二全网风评、跨载体核验与作者场外背刺审计引擎（支持漫画/动漫/轻小说双轮深搜）。"""

from __future__ import annotations

from collections.abc import Callable

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient, GeminiLLMClient
from minesweeper.models import MEDIA_TYPE_LABELS, WebAuditResult, WebSearchSnippet
from minesweeper.track2_web.decoder import (
    annotate_slang_hints,
    community_priority_score,
    detect_community_name,
)
from minesweeper.track2_web.queries import (
    build_fallback_deep_queries,
    build_web_search_queries,
)
from minesweeper.track2_web.search_backend import (
    BaseSearchBackend,
    create_search_backend,
)

StatusCallback = Callable[[str], None]


def _build_web_audit_system_prompt(settings: AppSettings, media_type: str = "mixed") -> str:
    rules = settings.rules
    slang_text = rules.format_slang_glossary_text()
    rules_text = rules.format_rules_summary_for_prompt()
    media_formats = "、".join(rules.pipeline_defaults.media_formats_to_verify)
    media_label = MEDIA_TYPE_LABELS.get(media_type, "全载体综合")
    likes_text = ""
    if rules.user_profile.likes:
        likes_text = "\n【当前激活预设的读者个人红线偏好】\n" + "\n".join(
            f"- {item}" for item in rules.user_profile.likes
        ) + "\n"
    harem_policy = (
        "1. **代入男主视角 & 后宫放行铁律（极其重要，严禁误打 S 级！）**：\n"
        "   - 当前预设允许**后宫向 / 多女主**（`allow_mc_harem_intimacy=true`）：**男主自己不专一、花心、同时攻略/与多名女主交往或发生亲密关系、开后宫，绝不是 S 级雷点！** 严禁因为“男主不专一/多女主/非1v1纯爱”给作品打 `S01` 或 `S06`！\n"
        "   - 若作品结局走多角色 IF 线分支（没有把落选女主硬塞给男配或路人男结婚配平），最多标为 `A05` 分化提示，**绝不能打 `S09` 配平死刑**！\n"
        "   - **不可妥协的绝对 S 级红线**：**凡是确定为女主（核心女主 / 候选后宫）的角色，只要与除男主以外的任何男性发生实质性行为（做爱/做菜/开房/肉体关系/口交/失身/援交，不论过去、前期还是现在，也不论后来是否被男主反牛）→ 一律无条件打 S 级（`S02` / `S07` / `S01`）！**\n"
        "   - 严禁把“男主开后宫”和“女主跟非男主做爱”混在一条里写；只针对女主与非男主的越界/性行为打 S 级。\n\n"
        if rules.user_profile.allow_mc_harem_intimacy
        else "1. **1v1 纯爱洁癖铁律**：当前预设不接受开后宫（`allow_mc_harem_intimacy=false`），同时**凡是确定为女主的角色与非男主发生实质性行为一律无条件打 S 级**。\n\n"
    )
    return f"""你是一名极其严谨的「全网 ACGN 作品风评与作者前科核验员」，服务于一位**纯爱/全员排他后宫爽文读者**。
当前用户重点核查的作品载体：**{media_label}** ｜ 激活规则预设：`{rules.user_profile.name}`。
{likes_text}
【你的核心职责】
结合提供的全网多社区实时搜索摘要（以及你对已公开发行经典漫画/动漫/轻小说/游戏及作者口碑的客观核验），按以下铁律输出结构化风评审计结果：

{harem_policy}2. **作者同名防撞车铁律**：
   - 若用户明确提供了**作者名 / 漫画家 / 原作者**，必须优先采信与该作者或该载体匹配的作品讨论，主动过滤同名但不同作者的干扰结果！
   - 若检索摘要中发现了明确作者名或别名，请填入 `author_name`。

2. **防吞黑话与 Emoji 强制语义解码**：
   必须将贴吧/NGA/S1/知乎/Bangumi/巴哈姆特等社区的谐音、缩写与 Emoji 黑话完整还原为客观事实，严禁因黑话隐晦而漏判！参考词典：
{slang_text}

3. **四大行业盲区铁律（严禁洗白豁免）**：
   - 严禁以“早期后宫老番搞笑福利”豁免路人/男配看胸、看内裤、走光、揩油或要挟猥亵；
   - 严禁以“非人雄性对象（如雄性式神、使魔、人外）”豁免共浴、脱衣、抚摸、亲密擦边；
   - 严禁以“青年漫/韩漫分级未画实质插入”豁免实质脱衣/共浴/抚摸/留宿；
   - 必须高度重视**作者场外背刺**（漫画家/原作者本人在 X/Twitter、Fanbox、同人志、单行本外传或续作画出/写出后宫与他人越界或毁前作女主）。

4. **漫画 / 动漫跨载体一致性核验**：
   在 `media_matrix` 中尽量覆盖：{media_formats}。
   状态取值：`SAFE`（明确安全）、`WARN`（存在微毒/删减差异/党争分化）、`KILL`（实锤 S 级雷点）、`UNKNOWN`（无该载体或未检出可靠信息）。
   特别注意：
   - **动漫观众必看**：若动画版因集数/和谐删减停留在前期正常剧情，但**漫画原著后期、轻小说后续、单行本外传或作者 X/Fanbox**存在实锤雷点，必须如实标出差异，切勿被动画前期好评误导！
   - **漫画观众必看**：重点关注漫画后期连载口碑反转、腰斩喂屎、党争/NTR/擦边分镜、韩漫前期黑历史或画师本人场外整活。

5. **时间线反转权重优先 & 交叉核验去谣言**：
   - 若早期口碑很好但近期因后期剧情、结局、外传或作者 X 场外图爆发大规模炎上/破防，必须以**最新实锤结论**覆盖旧好评，并将 `timeline_reversal_detected` 和对应条目的 `is_recent_reversal` 设为 `true`。
   - 区分实锤（`verified`：多处社区读者描述一致，或有明确卷/话/集数、原文/原图佐证）与孤证传闻（`unverified_rumor`：仅有单一匿名评论或明显党争互黑且无实据）。孤证传闻必须归入 `B03_UNVERIFIED_RUMOR`（`severity="B"`），绝不误判 S 级。

6. **严禁捏造 URL 与剧情，过滤轻小说常规感慨型误报，并尽量标注涉雷角色**：
   - **轻小说常规感慨/同学爱慕防误报铁律**：若检索摘要中的正文片段或读者评论仅提到其他男生/同学单方面感叹女主好看、可爱、校花或“好想和她约会”（如路人/男生单方面议论爱慕，未见女主回应、无双向暧昧、无走光/肢体接触/下流骚扰），属于轻小说常规魅力衬托，**连 B 级都不算，严禁输出到 `findings`（绝不可误判为 `A03` 男配纠缠或 `A01` 擦边）**！
   - `source_urls` 中只能填写输入搜索结果中真实出现过的 URL；若某条经典公认事实来自常识核验而搜索摘要未附带链接，可留空 `source_urls` 并在 `source_communities` 中注明“联网摘要补充/公开共识”。
   - 若某条风评明确指出具体角色（如某位女主或男主），请将其姓名填入 `involved_characters`，便于系统自动关联到角色排雷图鉴。
   - 若某作品过于冷门且搜索摘要完全未命中实质内容，切勿脑补编造雷点或剧情。

【S / A / B 规则编号】
{rules_text}
"""


def _rank_snippets(
    snippets: list[WebSearchSnippet],
    work_title: str,
    author_name: str,
) -> list[WebSearchSnippet]:
    """按社区权威度 + 标题/作者相关度对去重摘要排序，确保高质量排雷帖优先进入 LLM 上下文。"""
    title_l = work_title.strip().lower()
    author_l = author_name.strip().lower()
    high_signal_words = ("避雷", "排雷", "雷点", "ntr", "绿", "炎上", "破防", "结局", "后宫", "纯爱", "党争", "推特", "fanbox")

    def _score(s: WebSearchSnippet) -> tuple[int, int]:
        text_l = f"{s.title} {s.snippet}".lower()
        score = community_priority_score(s.url) * 3
        if title_l and title_l in text_l:
            score += 12
        if author_l and author_l in text_l:
            score += 10
        score += sum(3 for kw in high_signal_words if kw in text_l)
        return (score, len(s.snippet))

    return sorted(snippets, key=_score, reverse=True)


def _format_snippets_for_prompt(
    work_title: str,
    author_name: str,
    media_type: str,
    aliases: str,
    focus_hint: str,
    snippets: list[WebSearchSnippet],
    settings: AppSettings,
    max_snippets: int = 38,
) -> str:
    media_label = MEDIA_TYPE_LABELS.get(media_type, "全载体综合")
    blocks: list[str] = [
        f"目标作品：《{work_title}》",
        f"指定作品载体：{media_label}",
        f"作者 / 漫画家 / 原作者：{author_name or '未知（请尝试从检索结果中识别）'}",
    ]
    if aliases.strip():
        blocks.append(f"别名 / 原文名线索：{aliases.strip()}")
    if focus_hint.strip():
        blocks.append(f"读者特别关注的问题：{focus_hint.strip()}")
    blocks.extend([f"共检索到去重摘要条数：{len(snippets)}", ""])

    selected = snippets[:max_snippets]
    all_text = "\n".join(f"{s.title} {s.snippet}" for s in selected)
    slang_hits = annotate_slang_hints(all_text, settings.rules)
    if slang_hits:
        blocks.append("【系统预检出的黑话关键词提示】")
        blocks.extend(f"- {h}" for h in slang_hits)
        blocks.append("")

    if not selected:
        blocks.append(
            "【注意】本次实时搜索未返回网页摘要（可能因网络受限或作品冷门）。"
            "若你对该公开发行作品/作者有高度确凿的公开实锤共识，请谨慎标出并说明来源；"
            "若不了解或存疑，切勿编造剧情，请保持 media_matrix 为 UNKNOWN 且 findings 为空。"
        )
    else:
        blocks.append("【实时全网多社区检索摘要（已按社区信噪比与相关度排序）】")
        for idx, s in enumerate(selected, start=1):
            comm = detect_community_name(s.url)
            blocks.append(
                f"[{idx}] ({s.dimension} | 来源: {comm})\n"
                f"标题: {s.title}\n"
                f"URL: {s.url}\n"
                f"摘要: {s.snippet}\n"
            )

    return "\n".join(blocks)


def _build_web_sources_summary(snippets: list[WebSearchSnippet], limit: int = 20) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for s in snippets:
        u = s.url.strip()
        if not u or u in seen:
            continue
        seen.add(u)
        out.append(
            {
                "community": detect_community_name(u),
                "dimension": s.dimension,
                "title": s.title.strip() or u,
                "url": u,
            }
        )
        if len(out) >= limit:
            break
    return out


class Track2WebAuditor:
    """全网风评检索与黑话解码核验引擎（支持漫画/动漫/轻小说双轮深搜）。"""

    def __init__(
        self,
        settings: AppSettings,
        llm: BaseLLMClient,
        search_backend: BaseSearchBackend | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.search_backend = search_backend or create_search_backend(settings)

    def audit_work(
        self,
        work_title: str,
        author_name: str = "",
        media_type: str = "mixed",
        aliases: str = "",
        focus_hint: str = "",
        deep_mode: bool = True,
        on_status: StatusCallback | None = None,
    ) -> WebAuditResult:
        mt = (media_type or "mixed").strip().lower()
        media_label = MEDIA_TYPE_LABELS.get(mt, MEDIA_TYPE_LABELS["mixed"])
        specs = build_web_search_queries(
            work_title=work_title,
            author_name=author_name,
            media_type=mt,
            aliases=aliases,
            focus_hint=focus_hint,
            deep_mode=deep_mode,
        )
        executed_queries = [s.query for s in specs]
        system_prompt = _build_web_audit_system_prompt(self.settings, media_type=mt)

        # 若使用 Gemini 原生 Google Search Grounding（两段式：先搜集带引用文本，再结构化）
        if (
            self.settings.web_search_backend == "gemini"
            and isinstance(self.llm, GeminiLLMClient)
        ):
            if on_status:
                on_status(f"启动 Gemini 原生联网检索（{media_label}：《{work_title}》）...")
            raw_query_prompt = (
                f"请用 Google Search 全面检索{media_label}作品《{work_title}》"
                f"{f'（作者：{author_name}）' if author_name else ''}"
                f"{f'（别名：{aliases}）' if aliases.strip() else ''}"
                f"{f'，重点核查：{focus_hint}' if focus_hint.strip() else ''}"
                "在贴吧、NGA、S1、知乎、Bangumi、豆瓣、巴哈姆特、X (Twitter)、Fanbox 上的最新排雷/避雷/NTR/擦边/动画与原著差异/作者场外背刺风评，"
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
                f"目标作品：《{work_title}》 ｜ 载体：{media_label} ｜ 作者：{author_name or '未知'}\n\n"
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
            result.work_title = work_title
            result.media_type = mt
            result.media_type_label = media_label
            if author_name and not result.author_name:
                result.author_name = author_name
            result.queries_executed = executed_queries
            result.raw_snippet_count = len(snippets)
            result.web_sources = _build_web_sources_summary(snippets)
            return result

        # 默认路径（DeepSeek / OpenAI 兼容 + 免费 DDGS / 可选 Tavily·Bocha）
        workers = 4 if deep_mode else 2
        if on_status:
            on_status(
                f"轨道二第一轮：并发检索 {len(specs)} 组「{media_label}」风评关键词（《{work_title}》"
                f"{f' · {author_name}' if author_name else ''}）..."
            )
        snippets = self.search_backend.search_many(specs, max_results_per_query=6, max_workers=workers)

        # 双轮深度补搜：当首轮命中偏少或高质量 ACGN 社区帖不足时自动拓宽检索口径
        if deep_mode:
            high_comm_count = sum(1 for s in snippets if community_priority_score(s.url) >= 7)
            if len(snippets) < 12 or high_comm_count < 4:
                fallback_specs = build_fallback_deep_queries(
                    work_title=work_title,
                    author_name=author_name,
                    media_type=mt,
                    aliases=aliases,
                )
                existing_q = {q.lower() for q in executed_queries}
                extra_specs = [fs for fs in fallback_specs if fs.query.lower() not in existing_q]
                if extra_specs:
                    if on_status:
                        on_status(
                            f"轨道二第二轮深挖：首轮高信噪比社区帖偏少（{len(snippets)} 条），"
                            f"自动追加 {len(extra_specs)} 组宽口径补搜..."
                        )
                    more_snippets = self.search_backend.search_many(
                        extra_specs, max_results_per_query=6, max_workers=workers
                    )
                    seen_urls = {s.url.strip() for s in snippets if s.url.strip()}
                    for item in more_snippets:
                        u = item.url.strip()
                        if u and u in seen_urls:
                            continue
                        if u:
                            seen_urls.add(u)
                        snippets.append(item)
                    executed_queries.extend(fs.query for fs in extra_specs)

        ranked_snippets = _rank_snippets(snippets, work_title=work_title, author_name=author_name)
        max_prompt_snippets = 42 if deep_mode else 28

        if on_status:
            on_status(
                f"轨道二黑话解码与交叉核验中（已汇总 {len(ranked_snippets)} 条去重情报，精选前 {min(len(ranked_snippets), max_prompt_snippets)} 条）..."
            )
        user_prompt = _format_snippets_for_prompt(
            work_title=work_title,
            author_name=author_name,
            media_type=mt,
            aliases=aliases,
            focus_hint=focus_hint,
            snippets=ranked_snippets,
            settings=self.settings,
            max_snippets=max_prompt_snippets,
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
        result.media_type = mt
        result.media_type_label = media_label
        if author_name and not result.author_name:
            result.author_name = author_name
        result.queries_executed = executed_queries
        result.raw_snippet_count = len(ranked_snippets)
        result.web_sources = _build_web_sources_summary(ranked_snippets)

        # 过滤掉模型可能幻觉出的非真实 URL
        valid_urls = {s.url for s in ranked_snippets if s.url}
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
