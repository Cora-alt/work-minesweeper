"""轨道二全网风评、跨载体核验与作者场外背刺审计引擎（支持漫画/动漫/轻小说双轮深搜）。"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from minesweeper.config import AppSettings
from minesweeper.llm.client import BaseLLMClient, GeminiLLMClient
from minesweeper.models import MEDIA_TYPE_LABELS, WebAuditResult, WebSearchSnippet
from minesweeper.track2_web.decoder import (
    annotate_slang_hints,
    community_priority_score,
    detect_community_name,
    is_low_value_pirate_or_broken_url,
)
from minesweeper.track2_web.queries import (
    build_fallback_deep_queries,
    build_web_search_queries,
    to_simplified_title,
)
from minesweeper.track2_web.search_backend import (
    BaseSearchBackend,
    BochaSearchBackend,
    DDGSSearchBackend,
    TavilySearchBackend,
    create_search_backend,
    probe_overseas_search_reachable,
    reset_overseas_probe_cache,
    search_bangumi_public_api,
)

logger = logging.getLogger(__name__)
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
        "   - **不可妥协的绝对 S 级红线**：**凡是确定为女主（核心女主 / 候选后宫）的角色，只要与除男主以外的任何男性发生实质性行为（做爱/做菜/开房/肉体关系/口交/失身/援交，不论过去、前期还是现在，也不论后来是否被男主反牛）→ 一律无条件打 S 级（`S07` / `S02` / `S01`）！**\n"
        "   - **「接盘 / 非处 / 前期黑历史未改」必须独立拆条并标明「接盘」**：若某主要女主/后宫女角前期或过往曾与非男主男性随意或功利发生性行为（例如为了巩固地位与男社员做菜、前期乱搞、援交等），**即便中后期换编辑/换编剧转向纯爱小作文或开放各女主 IF 线，只要前期剧情未删改**，必须单独拆条记为 `S07_PROMISCUOUS_PAST_TAKEOVER`（`severity=\"S\"`），且 `spoiler_free_tag` **必须包含「接盘 / 非处」字样**（如 `女主前期非男主性史 / 接盘（后期转型未改）`）！\n"
        "   - **前期重大恶行/教唆扒衣凌辱绝不可漏**：若前期存在教唆男配/路人当众扒光后宫女主衣物、舞台公开羞辱/凌辱或强迫露出等情节，即便后期洗白转向纯爱，仍必须单独拆条记为 `S04_COERCION_MOLESTATION` / `S05_ABDUCTION_TRAIN_HARASS` / `S02_NON_MC_INTIMACY`（`severity=\"S\"`）！\n"
        "   - **区分「女主白月光」与「男主白月光」**：女主有前任/白月光/除男主外心有所属仍铁打 `S03`；若仅是**男主本人**有白月光且**无舔狗/龟男/伤害正宫行为**，记 `B04_MC_WHITE_MOONLIGHT`（`severity=\"B\"`，并写明“男主白月光，无舔狗行为”）；**但若男主因白月光沦为舔狗/龟男、当备胎提款机或冷落伤害正宫，必须严判 `S06_MC_SIMP_OR_GIVE_AWAY`（`severity=\"S\"`）！**\n"
        "   - 严禁把“男主开后宫”和“女主跟非男主做菜”揉成一条含糊的“多线成人关系”；只针对女主与非男主的越界/性行为/接盘打 S 级。\n\n"
        if rules.user_profile.allow_mc_harem_intimacy
        else "1. **1v1 纯爱洁癖铁律**：当前预设不接受开后宫（`allow_mc_harem_intimacy=false`），同时**凡是确定为女主的角色与非男主发生实质性行为一律无条件打 S 级**；若女主前期非处/与非男主发生过性行为且后期转向纯爱未改，必须独立记 `S07_PROMISCUOUS_PAST_TAKEOVER` 并在标签标明 **「接盘 / 非处」**！\n\n"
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

6. **严禁捏造 URL 与剧情，过滤轻小说常规感慨型误报，并写全作品风评概览**：
   - **轻小说常规感慨/同学爱慕防误报铁律**：若检索摘要中的正文片段或读者评论仅提到其他男生/同学单方面感叹女主好看、可爱、校花或“好想和她约会”（如路人/男生单方面议论爱慕，未见女主回应、无双向暧昧、无走光/肢体接触/下流骚扰），属于轻小说常规魅力衬托，**连 B 级都不算，严禁输出到 `findings`（绝不可误判为 `A03` 男配纠缠或 `A01` 擦边）**！
   - `spoiler_free_web_summary` 请用 **3~5 句完整概括**：作品基本设定与题材基调、前中后期剧情/编辑路线演变（如有换编剧/纯爱转型/前期黑历史未改须如实说明）以及全网主流避雷结论。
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
    """按社区权威度 + 标题/作者相关度对去重摘要排序，过滤盗版纯看图站与失效相对跳转链接。"""
    title_l = work_title.strip().lower()
    simp_title_l = to_simplified_title(work_title).strip().lower()
    author_l = author_name.strip().lower()
    high_signal_words = (
        "避雷",
        "排雷",
        "雷点",
        "ntr",
        "绿",
        "接盘",
        "非处",
        "黑历史",
        "扒衣",
        "换编剧",
        "换编辑",
        "纯爱",
        "炎上",
        "破防",
        "结局",
        "if线",
        "后宫",
        "党争",
        "推特",
        "fanbox",
        "人物介绍",
        "角色",
        "剧情",
    )

    cleaned = [s for s in snippets if not is_low_value_pirate_or_broken_url(s.url, s.title)]
    if not cleaned:
        cleaned = list(snippets)

    def _score(s: WebSearchSnippet) -> tuple[int, int]:
        text_l = f"{s.title} {s.snippet}".lower()
        score = community_priority_score(s.url) * 3
        if (title_l and title_l in text_l) or (simp_title_l and simp_title_l in text_l):
            score += 12
        if author_l and author_l in text_l:
            score += 10
        score += sum(3 for kw in high_signal_words if kw in text_l)
        return (score, len(s.snippet))

    return sorted(cleaned, key=_score, reverse=True)


_DEEP_FETCH_PREFERRED_DOMAINS: tuple[str, ...] = (
    "bgm.tv",
    "bangumi.tv",
    "moegirl.org.cn",
    "baike.baidu.com",
    "bilibili.com",
    "bbs.nga.cn",
    "tieba.baidu.com",
    "zhihu.com",
    "douban.com",
    "pttweb.cc",
    "ptt.cc",
    "game.udn.com",
    "home.gamer.com.tw",
    "forum.gamer.com.tw",
    "zh.wikipedia.org",
)

# 任何网络环境下都绝不发起直连正文深抓的站点（纯 JS 社交墙 / 需登录 / 极易在国内直连时卡死）
# 注：搜索引擎返回的推特/Fanbox 摘要仍照常送入 LLM 核验作者场外背刺，只是绝不对 x.com/twitter.com 发裸 HTTP 抓取！
_DEEP_FETCH_ALWAYS_SKIP_DOMAINS: tuple[str, ...] = (
    "x.com",
    "twitter.com",
    "t.co",
    "fanbox.cc",
    "pixiv.net",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "reddit.com",
)

# 无代理国内直连时容易 TCP 黑洞卡死的海外/台港域名（仅在海外连通时才参与深抓）
_DEEP_FETCH_OVERSEAS_ONLY_DOMAINS: tuple[str, ...] = (
    "ptt.cc",
    "pttweb.cc",
    "dcard.tw",
    "game.udn.com",
    "gamer.com.tw",
    "wikipedia.org",
    "myanimelist.net",
)


def _should_skip_deep_fetch_url(url: str, *, overseas_reachable: bool = True) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return True
    host = urlparse(u).netloc.lower()
    if any(dom in host for dom in _DEEP_FETCH_ALWAYS_SKIP_DOMAINS):
        return True
    if not overseas_reachable and any(dom in host for dom in _DEEP_FETCH_OVERSEAS_ONLY_DOMAINS):
        return True
    return False


_ANTIBOT_BLOCK_MARKERS: tuple[str, ...] = (
    "just a moment",
    "enable javascript and cookies",
    "cf-browser-verification",
    "access denied",
    "安全验证",
    "请完成验证",
    "人机验证",
    "验证码",
    "captcha",
)


def _fetch_one_page_text(url: str, max_chars: int = 1600, *, overseas_reachable: bool = True) -> str:
    """礼貌抓取单个高信噪比公开评论/百科页面正文（自动跳过推特等易卡死站点，遇超时/验证立即放弃）。"""
    u = (url or "").strip()
    if _should_skip_deep_fetch_url(u, overseas_reachable=overseas_reachable):
        return ""
    path_l = urlparse(u).path.lower()
    if path_l.endswith((".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".zip")):
        return ""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,zh-TW;q=0.8",
    }
    cookies = {"over18": "1"} if "ptt.cc" in urlparse(u).netloc.lower() else None
    try:
        page_timeout = httpx.Timeout(4.0, connect=2.0)
        with httpx.Client(timeout=page_timeout, follow_redirects=True, headers=headers, cookies=cookies) as client:
            resp = client.get(u)
            if resp.status_code != 200:
                return ""
            ctype = (resp.headers.get("content-type") or "").lower()
            if "html" not in ctype and "text" not in ctype:
                return ""
            raw_html = resp.text[:350_000]
    except Exception as exc:
        logger.debug("深抓页面跳过 (%s): %s", u, exc)
        return ""

    low_head = raw_html[:6000].lower()
    if any(m in low_head for m in _ANTIBOT_BLOCK_MARKERS):
        return ""

    try:
        soup = BeautifulSoup(raw_html, "lxml")
    except Exception:
        soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = main.get_text("\n", strip=True)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    useful = [ln for ln in lines if len(ln) >= 10]
    joined = "\n".join(useful)
    if len(joined) < 120:
        return ""
    return joined[:max_chars]


def _fetch_deep_page_excerpts(
    ranked_snippets: list[WebSearchSnippet],
    max_pages: int = 5,
    max_chars_per_page: int = 1600,
    *,
    overseas_reachable: bool = True,
    total_timeout: float = 8.5,
) -> list[tuple[WebSearchSnippet, str]]:
    """并发抓取排名前列的高信噪比公开评论/百科/论坛正文，带硬性总超时上限防止个别外网站点拖死。"""
    candidates: list[WebSearchSnippet] = []
    seen_urls: set[str] = set()
    # 第一优先：已知高可读性 ACGN 讨论站与百科（跳过推特/社交墙及无代理不可达海外域）
    for s in ranked_snippets:
        u = s.url.strip()
        if (
            not u
            or u in seen_urls
            or is_low_value_pirate_or_broken_url(u, s.title)
            or _should_skip_deep_fetch_url(u, overseas_reachable=overseas_reachable)
        ):
            continue
        host = urlparse(u).netloc.lower()
        if any(dom in host for dom in _DEEP_FETCH_PREFERRED_DOMAINS):
            seen_urls.add(u)
            candidates.append(s)
        if len(candidates) >= max_pages + 3:
            break
    # 兜底补充其他高分普通公开网页
    if len(candidates) < max_pages:
        for s in ranked_snippets:
            u = s.url.strip()
            if (
                not u
                or u in seen_urls
                or is_low_value_pirate_or_broken_url(u, s.title)
                or _should_skip_deep_fetch_url(u, overseas_reachable=overseas_reachable)
            ):
                continue
            seen_urls.add(u)
            candidates.append(s)
            if len(candidates) >= max_pages + 2:
                break

    if not candidates:
        return []

    fetched: list[tuple[WebSearchSnippet, str]] = []
    pool = ThreadPoolExecutor(max_workers=min(5, len(candidates)))
    try:
        futs = {
            pool.submit(
                _fetch_one_page_text,
                s.url,
                max_chars_per_page,
                overseas_reachable=overseas_reachable,
            ): s
            for s in candidates
        }
        deadline = time.monotonic() + max(2.0, total_timeout)
        pending = set(futs.keys())
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.debug("深抓原帖达到总耗时上限 %.1fs，提前收敛已抓取 %d 篇", total_timeout, len(fetched))
                break
            done, pending = wait(pending, timeout=min(remaining, 1.0), return_when=FIRST_COMPLETED)
            for fut in done:
                s = futs[fut]
                try:
                    body = fut.result()
                except Exception:
                    continue
                if body:
                    fetched.append((s, body))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # 保持原排名顺序，最多取 max_pages 篇
    rank_idx = {s.url: i for i, s in enumerate(candidates)}
    fetched.sort(key=lambda pair: rank_idx.get(pair[0].url, 999))
    return fetched[:max_pages]


def _format_snippets_for_prompt(
    work_title: str,
    author_name: str,
    media_type: str,
    aliases: str,
    focus_hint: str,
    snippets: list[WebSearchSnippet],
    settings: AppSettings,
    max_snippets: int = 42,
    deep_pages: list[tuple[WebSearchSnippet, str]] | None = None,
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
    deep_list = deep_pages or []
    all_text = "\n".join(
        [*(f"{s.title} {s.snippet}" for s in selected), *(body for _s, body in deep_list)]
    )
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

    if deep_list:
        blocks.append("\n【高信噪比原帖/百科/长评正文深抓摘录（重点深挖前期黑历史、恶行、换编辑转折与人物细节）】")
        for idx, (s, body) in enumerate(deep_list, start=1):
            comm = detect_community_name(s.url)
            blocks.append(
                f"[深抓 {idx}] ({comm}) {s.title}\n"
                f"URL: {s.url}\n"
                f"正文摘录:\n{body}\n"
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
        enable_page_fetch: bool | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.search_backend = search_backend or create_search_backend(settings)
        if enable_page_fetch is None:
            self.enable_page_fetch = isinstance(
                self.search_backend, (DDGSSearchBackend, TavilySearchBackend, BochaSearchBackend)
            )
        else:
            self.enable_page_fetch = enable_page_fetch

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
        if isinstance(self.search_backend, DDGSSearchBackend):
            reset_overseas_probe_cache()
        workers = 4 if deep_mode else 2
        if on_status:
            on_status(
                f"轨道二第一轮：并发检索 {len(specs)} 组「{media_label}」风评关键词（《{work_title}》"
                f"{f' · {author_name}' if author_name else ''}）..."
            )
        snippets = self.search_backend.search_many(
            specs,
            max_results_per_query=6,
            max_workers=workers,
            total_timeout=20.0,
        )

        overseas_blocked = isinstance(self.search_backend, DDGSSearchBackend) and self.search_backend.last_overseas_blocked

        # 国内直连兜底与官方资料补全：
        # 若无代理导致 DDGS 海外引擎熔断，立即改走国内直连 Bangumi 公开 API，绝不卡死在推特/Yahoo/DuckDuckGo！
        if overseas_blocked:
            if on_status:
                on_status(
                    "⚠️ 当前无代理直连无法访问海外免费搜索引擎（DuckDuckGo/Yahoo/推特），已自动熔断防卡死；"
                    "正改用国内直连 Bangumi 公开接口补全资料（提示：开启代理或在「🔑 API 与软件设置」切换国内「博查 Bocha」搜索 API 可解锁完整贴吧/NGA 深搜）..."
                )
            if self.enable_page_fetch:
                bgm_items = search_bangumi_public_api(work_title, author_name=author_name, media_type=mt, max_results=4)
                snippets.extend(bgm_items)
        elif self.enable_page_fetch and len(snippets) < 12:
            bgm_items = search_bangumi_public_api(work_title, author_name=author_name, media_type=mt, max_results=3)
            seen_u0 = {s.url.strip() for s in snippets if s.url.strip()}
            for bi in bgm_items:
                if bi.url not in seen_u0:
                    snippets.append(bi)
                    seen_u0.add(bi.url)

        # 双轮深度补搜：仅在海外搜索未熔断且 deep_mode 下首轮高质量社区帖偏少时触发
        if deep_mode and not overseas_blocked:
            clean_first = [s for s in snippets if not is_low_value_pirate_or_broken_url(s.url, s.title)]
            high_comm_count = sum(1 for s in clean_first if community_priority_score(s.url) >= 7)
            if len(clean_first) < 20 or high_comm_count < 8:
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
                            f"轨道二第二轮深挖：首轮高信噪比社区帖 {high_comm_count} 条，"
                            f"自动追加 {len(extra_specs)} 组深挖词（前期黑历史/风格转型/人物长评）..."
                        )
                    more_snippets = self.search_backend.search_many(
                        extra_specs,
                        max_results_per_query=6,
                        max_workers=workers,
                        total_timeout=14.0,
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
        max_prompt_snippets = 45 if deep_mode else 28

        # 第三阶深度抓取：并发读取排名前 5 篇高信噪比公开论坛长评/百科正文（自动跳过推特与无代理不可达站点，硬限 8.5s）
        deep_pages: list[tuple[WebSearchSnippet, str]] = []
        if deep_mode and self.enable_page_fetch and ranked_snippets:
            overseas_ok = (not overseas_blocked) and (
                isinstance(self.search_backend, DDGSSearchBackend) or probe_overseas_search_reachable(timeout_sec=1.5)
            )
            if on_status:
                on_status("轨道二深读：正在并发抓取高信噪比社区长评与百科正文（已自动跳过推特等易卡死外网）...")
            deep_pages = _fetch_deep_page_excerpts(
                ranked_snippets,
                max_pages=5,
                max_chars_per_page=1600,
                overseas_reachable=overseas_ok,
                total_timeout=8.5,
            )

        if on_status:
            on_status(
                f"轨道二黑话解码与交叉核验中（汇总 {len(ranked_snippets)} 条情报 + 深抓 {len(deep_pages)} 篇原帖正文）..."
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
            deep_pages=deep_pages,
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
        # 组装高信噪比上下文摘录供总评档案写出饱满的作品介绍与角色关系
        context_excerpts: list[str] = []
        for s, body in deep_pages:
            comm = detect_community_name(s.url)
            context_excerpts.append(f"[深抓正文 | {comm}] {s.title}\n{body[:1100]}")
        for s in ranked_snippets[:10]:
            comm = detect_community_name(s.url)
            if s.snippet.strip():
                context_excerpts.append(f"[检索摘要 | {comm}] {s.title}：{s.snippet[:260]}")
        result.web_context_excerpts = context_excerpts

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
