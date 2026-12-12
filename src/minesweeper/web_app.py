"""Work Minesweeper 本地桌面化 Web 软件（拖拽扫描 + 历史报告库 + 本地黑名单 + 规则在线编辑）。"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import streamlit as st
import yaml

from minesweeper.config import RulesConfig, load_settings
from minesweeper.engine.orchestrator import MinesweeperOrchestrator
from minesweeper.llm.client import create_llm_client
from minesweeper.models import AuditReport
from minesweeper.report.renderer import render_markdown_report
from minesweeper.report.visuals import (
    analyze_report_visuals,
    build_chapter_timeline_svg,
    build_character_cards_data,
    build_character_gallery_html,
    build_cross_media_and_isolated_html,
    build_hall_of_fame_header_html,
    build_hero_overview_html,
    build_history_leaderboard,
    build_leaderboard_card_html,
    build_leaderboard_summary_html,
    build_radar_and_categories_html,
    build_single_character_spotlight_html,
    classify_boundary_tier,
    classify_hit_category,
    embed_svgs_as_data_uri,
    filter_effective_watchlist_pairs,
    group_hits_by_category,
    render_html_report,
    render_leaderboard_html_page,
    render_spoiler_free_card_png,
    split_b_highlights_and_observed,
)
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager
from minesweeper.storage.tieba_importer import TiebaThreadImporter
from minesweeper.track1_text.loader import (
    infer_series_title_and_author,
    infer_title_and_author,
    merge_volume_files_to_txt,
    sort_volume_paths,
)
from minesweeper.user_settings import (
    UserAppConfig,
    list_rule_presets,
    load_user_app_config,
    save_user_app_config,
)

st.set_page_config(
    page_title="轻小说 / 漫画 / 动漫扫雷助手",
    page_icon="🛡️",
    layout="wide",
)

# 隐藏 Streamlit 默认右上角 Deploy 云部署提示按钮，保持纯本地原生软件观感
st.markdown(
    "<style>.stAppDeployButton, [data-testid='stAppDeployButton'] { display: none !important; }</style>",
    unsafe_allow_html=True,
)

settings = load_settings()
db = DatabaseManager(settings.db_path, settings.schema_path)
repo = BlacklistRepository(db)

# 统一精简的预设模板展示名称（规则明细请点下方预览展开，保持界面与开源仓库观感清爽）
_PRESET_DISPLAY_LABELS: dict[str, str] = {
    "possessive_exclusive": "👑 占有欲绝对排他版",
    "strict_harem": "🔥 纯爱后宫严苛版",
    "pure_love_1v1": "💎 纯爱 1v1 洁癖版",
    "light_anti_ntr": "🛡️ 轻度避 NTR 版",
}


def _st_html(html_content: str) -> None:
    """安全渲染含 SVG 矢量图的 HTML（转为 Base64 data:image/svg+xml，避免被 Streamlit DOMPurify 过滤）。"""
    st.html(embed_svgs_as_data_uri(html_content))


def _render_grouped_hits(hits: list[object], empty_text: str) -> None:
    if not hits:
        st.write(empty_text)
        return
    for cdef, items in group_hits_by_category(hits):  # type: ignore[arg-type]
        st.markdown(f"#### {cdef.icon} {cdef.label}（{len(items)} 条）")
        for i, h in enumerate(items, start=1):
            tier_txt = ""
            if classify_hit_category(h) == "boundary" and h.severity in ("S", "A"):
                _, t_lbl = classify_boundary_tier(h)
                tier_txt = f" ｜ `{t_lbl}`"
            st.markdown(f"**{i}. `{h.rule_id}` · {h.spoiler_free_tag}**{tier_txt}（{h.chapter_or_ref}）")
            if h.female_char or h.non_mc_entity:
                st.caption(f"角色：{h.female_char or '-'} × 非男主对象：{h.non_mc_entity or '-'}")
            st.write(h.detail_summary)
            if h.evidence_quote:
                st.info(f"📜 触发原文段落：\n\n{h.evidence_quote}")
            if h.raw_slang_excerpt:
                st.caption(f"💬 社区原帖/黑话摘录：{h.raw_slang_excerpt}")
            if h.extra_note:
                st.caption(f"判定补充：{h.extra_note}")
            if h.source_urls:
                st.markdown(" ".join(f"[来源{idx}]({u})" for idx, u in enumerate(h.source_urls[:4], start=1)))


def render_report_ui(report: AuditReport, markdown_text: str, key_prefix: str = "main") -> None:
    metrics = analyze_report_visuals(report)

    # 顶部直球排雷 / 防剧透自由切换开关（默认直球排雷，点开分类卡即可直接核验原文段落）
    bar_l, bar_r = st.columns([3, 1.4])
    with bar_l:
        st.caption(
            "💡 所有雷达图与星轨人物关系图谱均由本地 Python 矢量引擎实时渲染，不依赖 AI 画图；"
            "点击右侧任意雷点卡片即可原地展开触发原文段落，快速核验 AI 是否误判。"
        )
    with bar_r:
        spoiler_safe = st.toggle(
            "🙈 严格防剧透模式",
            value=False,
            help="开启后将隐藏角色姓名、人物关系图谱与触发原文段落；关闭时可直接原地展开核验。",
            key=f"{key_prefix}_spoiler_safe_{report.work_title}_{report.generated_at}",
        )

    # 1. 第一屏「一屏定生死」清爽作品总览卡（安全分 + 题材/感情线结构 + 作品简介 + 三类读者适配灯 + 核心标签云）
    _st_html(build_hero_overview_html(report, metrics, spoiler_safe=spoiler_safe))

    if report.clean_stats and report.clean_stats.empty_or_short_chapters >= 2:
        cs = report.clean_stats
        samples = "、".join(cs.empty_chapter_samples[:5])
        st.warning(
            f"⚠️ 源文件完整度预警：检测到 {cs.empty_or_short_chapters} 个疑似爬虫漏抓的空章/残缺章"
            f"（< 80 字，例如：{samples}），可能遗漏关键雷点，建议核对完整版 TXT。"
        )

    # 2. 清爽 3 个横向主标签页（取代原本底部 7~8 条冗长折叠条）
    mc_card, heroine_cards = build_character_cards_data(report)
    all_codex_cards = ([mc_card] if mc_card else []) + heroine_cards
    b_cnt = len(report.b_hits)

    rtab_radar, rtab_chars, rtab_extra = st.tabs(
        [
            f"🕸️ 雷点雷达 & 分类速查（S×{len(report.s_hits)} · A×{len(report.a_hits)}）",
            f"💞 人物关系图谱 & 男女主图鉴（{len(all_codex_cards)}人）",
            f"🔗 跨载体 / 已化解记录({b_cnt}) & 导出",
        ]
    )

    with rtab_radar:
        # 左侧 6 维雷达 + 三档越界标尺，右侧原地可点开查原文的 6 大类雷点卡片（含 B 级直达）
        _st_html(
            build_radar_and_categories_html(
                report,
                metrics,
                spoiler_safe=spoiler_safe,
                auto_open_top=not spoiler_safe,
            )
        )
        if metrics.timeline_points:
            if spoiler_safe:
                st.info(f"📈 全书爆雷节奏：{metrics.timeline_pattern}（防剧透模式下已隐藏详细章节时间轴）")
            else:
                st.markdown("##### 📈 全书雷点章节分布时间轴")
                _st_html(build_chapter_timeline_svg(metrics))

    with rtab_chars:
        if spoiler_safe:
            st.info(
                "🙈 当前已开启「严格防剧透模式」，已自动隐藏人物关系星轨图谱、角色姓名与结局归宿。"
                "如需查看人物关系图谱与男女主排雷图鉴，请关闭右上角防剧透开关。"
            )
        elif report.summary_dossier is not None or all_codex_cards:
            # 顶部内嵌有机星轨圆章 + 贝塞尔曲线人物关系图谱 + 全角色洁净度总览 + 男女主迷你 5 维雷达图鉴
            _st_html(build_character_gallery_html(report))

            if all_codex_cards:
                st.divider()
                st.markdown("#### 🎯 单角色精准雷点定位器（聚焦追查专属时间轴与触发原文）")
                card_labels = [
                    (
                        f"{'👤' if c.is_protagonist else '👩'} {c.name}（{c.rating_label} · {c.score}分"
                        + (f" · S×{len(c.linked_s_hits)}" if c.linked_s_hits else "")
                        + (f" · A×{len(c.linked_a_hits)}" if c.linked_a_hits else "")
                        + "）"
                    )
                    for c in all_codex_cards
                ]
                picked_idx = st.selectbox(
                    "选择要定位的角色",
                    list(range(len(all_codex_cards))),
                    format_func=lambda idx: card_labels[idx],
                    key=f"{key_prefix}_codex_pick_{report.work_title}_{report.generated_at}",
                )
                picked_card = all_codex_cards[int(picked_idx)]
                _st_html(build_single_character_spotlight_html(picked_card, max_chapter=metrics.max_chapter))
                _picked_clean, picked_obs = split_b_highlights_and_observed(picked_card.linked_b_hits)
                char_mine_hits = [*picked_card.linked_s_hits, *picked_card.linked_a_hits, *picked_obs]
                if char_mine_hits:
                    st.markdown(f"##### 🔎 「{picked_card.name}」关联雷点 / 观察取证明细（共 {len(char_mine_hits)} 条）")
                    _render_grouped_hits(char_mine_hits, "该角色暂无直接关联取证。")
                else:
                    st.success(f"「{picked_card.name}」在当前已扫描范围内未直接命中 S / A / B 级雷点条目。")
        else:
            st.info("本次扫描暂未提取到结构化角色档案（纯简短黑名单或冷门空检）。")

    with rtab_extra:
        # 跨载体安全矩阵 & 作者前科
        _st_html(build_cross_media_and_isolated_html(report))

        # 导出按钮栏
        st.markdown("#### 📦 一键导出报告（零剧透分享卡 / 独立交互 HTML / Markdown）")
        final_md = markdown_text or render_markdown_report(report)
        html_export = render_html_report(report)
        png_bytes = render_spoiler_free_card_png(report, metrics)

        dl1, dl2, dl3 = st.columns(3)
        with dl1:
            st.download_button(
                label="🖼️ 下载零剧透一图流分享卡 (.png)",
                data=png_bytes,
                file_name=f"{report.work_title}_零剧透排雷卡.png",
                mime="image/png",
                use_container_width=True,
                key=f"{key_prefix}_dl_png_{report.work_title}_{report.generated_at}",
            )
        with dl2:
            st.download_button(
                label="🌐 下载可视化体检报告 (.html)",
                data=html_export,
                file_name=f"{report.work_title}_可视化排雷报告.html",
                mime="text/html",
                use_container_width=True,
                key=f"{key_prefix}_dl_html_{report.work_title}_{report.generated_at}",
            )
        with dl3:
            st.download_button(
                label="📥 下载 Markdown 报告 (.md)",
                data=final_md,
                file_name=f"{report.work_title}_排雷报告.md",
                mime="text/markdown",
                use_container_width=True,
                key=f"{key_prefix}_dl_md_{report.work_title}_{report.generated_at}",
            )

        st.divider()
        _b_clean, b_observed = split_b_highlights_and_observed(report.b_hits)
        eff_watch = filter_effective_watchlist_pairs(report.watchlist_pairs)
        c_iso, c_watch = st.columns([1.2, 1])
        with c_iso:
            st.markdown(f"#### 🔵 B 级隔离观察 / 憋屈与孤证参考（{len(b_observed)} 条 · 不计入雷点雷达）")
            if b_observed:
                if spoiler_safe:
                    st.info(f"共有 {len(b_observed)} 条隔离观察/憋屈或孤证参考（不计入六维雷点雷达）；关闭防剧透模式可查看明细。")
                else:
                    _render_grouped_hits(b_observed, "无 B 级隔离观察项。")
            else:
                st.caption("无 B 级隔离观察项。")

        with c_watch:
            st.markdown(f"#### 🔍 跨卷重点监控人物对（{len(eff_watch)} 组）")
            if eff_watch:
                if spoiler_safe:
                    st.info(f"共记录 {len(eff_watch)} 组跨卷监控人物对（防剧透模式下隐藏姓名）。")
                else:
                    st.table(eff_watch)
            else:
                st.caption("暂无重点监控人物对。")

        if report.web_sources:
            st.divider()
            st.markdown(f"#### 🔗 本次全网风评参考社区帖子与原链接（{len(report.web_sources)} 条）")
            for idx_s, src in enumerate(report.web_sources, start=1):
                comm = src.get("community", "网页")
                dim = src.get("dimension", "")
                title_s = src.get("title", src.get("url", ""))
                url_s = src.get("url", "")
                dim_part = f" · {dim}" if dim else ""
                st.markdown(f"{idx_s}. `[{comm}{dim_part}]` [{title_s}]({url_s})")


st.title("🛡️ 轻小说 / 漫画 / 动漫扫雷助手 · Work Minesweeper")
st.caption(
    f"引擎：`{settings.llm_provider}` (`{settings.model_text}`) ｜ "
    f"联网搜索：`{settings.web_search_backend}` ｜ "
    f"当前规则：`{settings.rules.user_profile.name}` (`v{settings.rules.version}`)"
)

tab_scan, tab_reports, tab_blacklist, tab_rules, tab_settings = st.tabs(
    ["🔍 作品排雷体检", "🏆 历史纯爱排行榜", "📚 本地黑名单库", "⚙️ 排雷规则预设", "🔑 API 与软件设置"]
)

with tab_scan:
    scan_mode = st.radio(
        "选择排雷模式",
        [
            "🌐 漫画 / 动漫 / 轻小说 · 名称+作者全网风评扫雷（无需文本）",
            "📄 小说全文显微扫雷（上传 TXT / EPUB + 联动风评）",
        ],
        horizontal=True,
        key="main_scan_mode",
    )
    is_web_only_mode = scan_mode.startswith("🌐")

    if is_web_only_mode:
        col_wl, col_wr = st.columns([2, 1])
        media_keys = ["manga", "anime", "novel", "game", "mixed"]
        media_display = {
            "manga": "🖼️ 漫画（日漫 / 韩漫 / 国漫）",
            "anime": "🎬 动漫 / 番剧 / 剧场版",
            "novel": "📖 轻小说 / 网文",
            "game": "🎮 Galgame / 视觉小说",
            "mixed": "🌐 全载体综合（不限类型）",
        }
        with col_wl:
            selected_media = st.selectbox(
                "作品载体类型（自动按载体定制贴吧 / NGA / Bangumi / 知乎检索词）",
                media_keys,
                format_func=lambda k: media_display[k],
                key="web_media_type",
            )
            c_name, c_author = st.columns([3, 2])
            with c_name:
                web_title_input = st.text_input(
                    "作品名称 *",
                    placeholder="例如：怪怪守护神、租借女友、辉夜大小姐想让我告白",
                    key="web_work_title",
                )
            with c_author:
                web_author_input = st.text_input(
                    "作者 / 漫画家 / 原作者（推荐填写）",
                    placeholder="防同名撞车 + 联动 X / Fanbox 场外前科",
                    key="web_work_author",
                )
            c_alias, c_focus = st.columns(2)
            with c_alias:
                web_alias_input = st.text_input(
                    "别名 / 原文名（选填，逗号分隔）",
                    placeholder="例如：つぐもも、常用简称，冷门译名很有用",
                    key="web_work_aliases",
                )
            with c_focus:
                web_focus_input = st.text_input(
                    "特别关注的雷点或问题（选填）",
                    placeholder="例如：动画删减与漫画区别、后期有没有喂屎",
                    key="web_work_focus",
                )
        with col_wr:
            web_deep_mode = st.checkbox(
                "启用双轮深度风评检索（推荐：高召回 + 稀疏自动补搜）",
                value=True,
                key="web_deep_mode",
            )
            web_enable_summary = st.checkbox(
                "生成折叠区「结局归宿 & 男女主双侧雷点总结」",
                value=True,
                key="web_enable_summary",
            )
            web_force_scan = st.checkbox(
                "跳过本地黑名单秒判/缓存，强制实时联网复核",
                value=False,
                key="web_force_scan",
            )
            st.info(
                "💡 专为**漫画 / 动漫 / 轻小说**打造：只需输入作品名和作者，"
                "自动并发扫描贴吧、NGA、Bangumi、知乎、豆瓣、巴哈姆特与作者推特/Fanbox，"
                "解码防吞黑话并交叉核验跨载体差异。"
            )

        def _run_web_audit(params: dict[str, object], *, force_deep: bool = False) -> None:
            status_box = st.empty()
            pbar = st.progress(0.15, text="正在准备全网风评检索...")
            orch = MinesweeperOrchestrator(settings)

            def _on_web_status(msg: str) -> None:
                status_box.info(msg)
                if "第一轮" in msg:
                    pbar.progress(0.35, text=msg)
                elif "第二轮" in msg:
                    pbar.progress(0.58, text=msg)
                elif "黑话解码" in msg:
                    pbar.progress(0.75, text=msg)
                elif "合成折叠区" in msg:
                    pbar.progress(0.90, text=msg)

            rep, md_txt, saved_p = orch.scan(
                file_path=None,
                work_title=str(params["title"]),
                author_name=str(params["author"]) or None,
                media_type=str(params["media_type"]),
                aliases=str(params["aliases"]),
                focus_hint=str(params["focus"]),
                enable_web=True,
                deep_web=True if force_deep else bool(params["deep_mode"]),
                force=True if force_deep else bool(params["force"]),
                enable_summary=True if force_deep else bool(params["enable_summary"]),
                save_report=True,
                on_status=_on_web_status,
            )
            pbar.progress(1.0, text="全网风评排雷完成！")
            if saved_p:
                status_box.success(f"排雷报告已保存并同步入纯爱排行榜：{saved_p.name}")
            st.session_state["last_web_scan"] = {
                "report": rep,
                "md_text": md_txt,
                "params": params,
            }

        if st.button("🚀 开始全网风评排雷", type="primary", use_container_width=True, key="btn_web_scan"):
            if not web_title_input.strip():
                st.error("请至少输入一个作品名称！")
            else:
                _run_web_audit(
                    {
                        "title": web_title_input.strip(),
                        "author": web_author_input.strip(),
                        "media_type": selected_media,
                        "aliases": web_alias_input.strip(),
                        "focus": web_focus_input.strip(),
                        "deep_mode": web_deep_mode,
                        "enable_summary": web_enable_summary,
                        "force": web_force_scan,
                    },
                    force_deep=False,
                )

        last_web = st.session_state.get("last_web_scan")
        if last_web is not None:
            lw_rep: AuditReport = last_web["report"]
            lw_md: str = last_web["md_text"]
            lw_params: dict[str, object] = last_web["params"]
            is_blacklist_only = (
                not lw_rep.track2_executed
                and "本地 SQLite 黑名单" in (lw_rep.scanned_scope_note or "")
            )
            if is_blacklist_only:
                bl_c1, bl_c2 = st.columns([2.6, 1.4], vertical_alignment="center")
                with bl_c1:
                    st.warning(
                        f"⚡ **本地黑名单快查秒命中《{lw_rep.work_title}》**（仅展示了本地简短入库摘要，暂缺全网多源争议、角色排雷图鉴与星轨人物关系图；已自动入榜）。"
                    )
                with bl_c2:
                    if st.button(
                        "🌐 继续深度联网获取（补全风评与图谱）",
                        type="primary",
                        use_container_width=True,
                        key=f"btn_upgrade_deep_{lw_rep.work_title}_{lw_rep.generated_at}",
                    ):
                        _run_web_audit(lw_params, force_deep=True)
                        st.rerun()
            render_report_ui(lw_rep, lw_md, key_prefix="web_scan")
    else:
        col_l, col_r = st.columns([2, 1])
        samples_dir = settings.project_root / "data" / "samples"
        local_samples = sorted(
            [p for p in samples_dir.glob("*") if p.suffix.lower() in (".txt", ".epub")]
        )

        with col_l:
            uploaded_files = st.file_uploader(
                "直接拖入单本或多卷分册小说（支持一次多选多个 .epub / .txt 自动按卷合并扫描）",
                type=["txt", "epub"],
                accept_multiple_files=True,
                key="novel_multi_uploader",
            )
            uploaded_list = list(uploaded_files or [])
            auto_sort_volumes = True
            if len(uploaded_list) >= 2:
                auto_sort_volumes = st.checkbox(
                    f"按文件名智能自然卷序合并（已选 {len(uploaded_list)} 卷：第1卷 → 第2卷 → 第10卷）",
                    value=True,
                    key="novel_auto_sort_volumes",
                )
                preview_paths = [Path(f.name) for f in uploaded_list]
                ordered_preview = sort_volume_paths(preview_paths) if auto_sort_volumes else preview_paths
                vol_lines = " → ".join(f"**{i}.** `{p.name}`" for i, p in enumerate(ordered_preview[:8], start=1))
                if len(ordered_preview) > 8:
                    vol_lines += f" … 等共 **{len(ordered_preview)}** 卷"
                st.info(f"📚 多卷合订本模式已激活：{vol_lines}")

            sample_options = ["（不使用预设样本，直接上传文件）", *[p.name for p in local_samples]]
            selected_sample = st.selectbox("或者直接点选 data/samples/ 中已有的本地小说", sample_options)

            inferred_t, inferred_a = "", ""
            if len(uploaded_list) == 1:
                inferred_t, inferred_a = infer_title_and_author(Path(uploaded_list[0].name))
            elif len(uploaded_list) >= 2:
                inferred_t, inferred_a = infer_series_title_and_author([Path(f.name) for f in uploaded_list])
            elif selected_sample != sample_options[0]:
                inferred_t, inferred_a = infer_title_and_author(samples_dir / selected_sample)

            title_input = st.text_input(
                "作品名（传文件时可留空自动识别）",
                value=inferred_t,
            )
            author_input = st.text_input(
                "作者名（可选，便于联动作者前科与 X / Fanbox 场外检索）",
                value=inferred_a,
            )

        with col_r:
            enable_web = st.checkbox("启用轨道二：联动全网风评 & 场外检索", value=True)
            enable_summary = st.checkbox("生成折叠区「结局归宿 & 男女主双侧雷点总结」", value=True)
            force_scan = st.checkbox("忽略缓存/黑名单秒判，强制重新深扫", value=False)
            max_ch = st.number_input(
                "只试扫前 N 章（0 = 全本深扫，支持断点续传）",
                min_value=0,
                max_value=5000,
                value=0,
                step=10,
            )
            concurrency = st.slider("轨道一并发波次", min_value=1, max_value=6, value=4)

        if st.button("🚀 开始全文 + 风评双轨排雷", type="primary", use_container_width=True, key="btn_text_scan"):
            chosen_local_file: Path | None = None
            if selected_sample != sample_options[0] and not uploaded_list:
                chosen_local_file = samples_dir / selected_sample

            if not uploaded_list and chosen_local_file is None and not title_input.strip():
                st.error("请拖入一本/多卷小说、选择已有样本，或切回上方「名称+作者全网风评扫雷」模式！")
            else:
                status_box = st.empty()
                pbar = st.progress(0.0)
                orch = MinesweeperOrchestrator(settings)

                tmp_dir: Path | None = None
                try:
                    scan_file = chosen_local_file
                    if len(uploaded_list) == 1:
                        u_file = uploaded_list[0]
                        tmp_dir = Path(tempfile.mkdtemp(prefix="minesweeper_vol_"))
                        single_path = tmp_dir / Path(u_file.name).name
                        single_path.write_bytes(u_file.getvalue())
                        scan_file = single_path
                    elif len(uploaded_list) >= 2:
                        tmp_dir = Path(tempfile.mkdtemp(prefix="minesweeper_vols_"))
                        saved_vols: list[Path] = []
                        for idx_v, u_file in enumerate(uploaded_list, start=1):
                            safe_name = Path(u_file.name).name or f"vol_{idx_v}.epub"
                            dest = tmp_dir / safe_name
                            if dest.exists():
                                dest = tmp_dir / f"{dest.stem}_{idx_v}{dest.suffix}"
                            dest.write_bytes(u_file.getvalue())
                            saved_vols.append(dest)
                        status_box.info(f"📚 正在按卷序解包并合并 {len(saved_vols)} 个分卷文件...")
                        merged_txt = tmp_dir / "merged_volumes.txt"
                        scan_file, merged_title, merged_author, ordered_names = merge_volume_files_to_txt(
                            saved_vols,
                            merged_txt,
                            sort_volumes=auto_sort_volumes,
                        )
                        if not inferred_t:
                            inferred_t = merged_title
                        if not author_input.strip() and merged_author:
                            inferred_a = merged_author
                        status_box.info(
                            f"✅ 已合并 {len(ordered_names)} 卷（{' → '.join(ordered_names[:4])}"
                            + (f" 等共 {len(ordered_names)} 卷" if len(ordered_names) > 4 else "")
                            + "），开始统一跨卷排雷..."
                        )

                    final_title = title_input.strip() or inferred_t
                    final_author = author_input.strip() or inferred_a

                    def _on_status(msg: str) -> None:
                        status_box.info(msg)

                    def _on_progress(done: int, total: int, label: str) -> None:
                        if total > 0:
                            pbar.progress(
                                min(1.0, done / total),
                                text=f"轨道一审计中 ({done}/{total})：{label}",
                            )

                    report, md_text, saved_path = orch.scan(
                        file_path=scan_file,
                        work_title=final_title or None,
                        author_name=final_author or None,
                        media_type="novel",
                        enable_web=enable_web,
                        deep_web=False,
                        max_chapters=int(max_ch) if max_ch > 0 else None,
                        concurrency=concurrency,
                        force=force_scan,
                        enable_summary=enable_summary,
                        save_report=True,
                        on_status=_on_status,
                        on_progress=_on_progress,
                    )
                    pbar.progress(1.0, text="排雷完成！")
                    if saved_path:
                        status_box.success(f"防剧透报告已保存并同步入纯爱排行榜：{saved_path.name}")
                    st.session_state["last_file_scan"] = {"report": report, "md_text": md_text}
                finally:
                    if tmp_dir and tmp_dir.exists():
                        shutil.rmtree(tmp_dir, ignore_errors=True)

        last_file = st.session_state.get("last_file_scan")
        if last_file is not None:
            render_report_ui(last_file["report"], last_file["md_text"], key_prefix="text_scan")

with tab_reports:
    st.markdown("### 🏆 历史体检纯爱度排行榜（纯爱度越高排名越靠前 · 点击作品直达详情）")
    hist_view = st.radio(
        "视图切换",
        ["🏆 纯爱度排行榜（交互式榜单 + 详情直达）", "📝 原始 Markdown 报告文件（data/reports/）"],
        horizontal=True,
        key="history_view_mode",
    )
    if hist_view.startswith("🏆"):
        all_db_rows = repo.list_scan_reports_full(limit=200)
        if not all_db_rows:
            st.info("数据库里还没有保存过扫描记录，去「🔍 作品排雷体检」跑第一本吧！")
        else:
            # 筛选与排序工具栏
            fc1, fc2, fc3, fc4 = st.columns([2.2, 1.3, 1.3, 1.4])
            with fc1:
                lb_query = st.text_input(
                    "🔎 搜书名 / 作者",
                    placeholder="输入关键词快速定位历史作品...",
                    key="lb_search_q",
                )
            with fc2:
                lb_verdict = st.selectbox(
                    "定级筛选",
                    ["ALL", "GREEN", "YELLOW", "RED"],
                    format_func=lambda k: {
                        "ALL": "全部定级",
                        "GREEN": "🟢 放心冲",
                        "YELLOW": "🟡 谨慎入坑",
                        "RED": "🔴 核爆避雷",
                    }[k],
                    key="lb_verdict_filter",
                )
            with fc3:
                lb_media = st.selectbox(
                    "载体筛选",
                    ["ALL", "novel", "manga", "anime", "game", "mixed"],
                    format_func=lambda k: {
                        "ALL": "全部载体",
                        "novel": "📖 轻小说/网文",
                        "manga": "🖼️ 漫画",
                        "anime": "🎬 动漫",
                        "game": "🎮 Galgame",
                        "mixed": "🌐 综合",
                    }[k],
                    key="lb_media_filter",
                )
            with fc4:
                lb_sort = st.selectbox(
                    "排序方式",
                    ["pure_desc", "pure_asc", "recent"],
                    format_func=lambda k: {
                        "pure_desc": "🏆 纯爱度最高优先",
                        "pure_asc": "💣 核爆踩雷倒序",
                        "recent": "🕒 最近扫描优先",
                    }[k],
                    key="lb_sort_mode",
                )

            opt_c1, opt_c2 = st.columns([2.5, 1.5])
            with opt_c1:
                lb_dedup = st.checkbox(
                    "同名作品只保留最新一版（推荐，保持榜单整洁）",
                    value=True,
                    key="lb_dedup_latest",
                )

            lb_entries = build_history_leaderboard(
                all_db_rows,
                dedup_latest=lb_dedup,
                sort_by=lb_sort,
                search_query=lb_query,
                verdict_filter=lb_verdict,
                media_filter=lb_media,
            )

            with opt_c2:
                if lb_entries:
                    st.download_button(
                        "📥 导出纯爱度排行榜 (.html)",
                        data=render_leaderboard_html_page(lb_entries),
                        file_name="作品排雷纯爱度排行榜.html",
                        mime="text/html",
                        use_container_width=True,
                        key="lb_export_html",
                    )

            if not lb_entries:
                st.warning("当前筛选条件下没有匹配的历史作品，试试清空关键词或放宽筛选。")
            else:
                _st_html(build_leaderboard_summary_html(lb_entries))
                selected_rid = st.session_state.get("selected_history_report_id")
                rescan_rid = st.session_state.get("rescan_history_report_id")

                # 如果选中的记录已不在当前榜单中，重置选中态
                valid_ids = {e.report_id for e in lb_entries}
                if selected_rid not in valid_ids:
                    selected_rid = None
                    st.session_state["selected_history_report_id"] = None
                if rescan_rid not in valid_ids:
                    rescan_rid = None
                    st.session_state["rescan_history_report_id"] = None

                # 预设展示名称（与「排雷规则预设」页完全统一，简洁清爽）
                preset_map = list_rule_presets()
                preferred_order = ["possessive_exclusive", "strict_harem", "pure_love_1v1", "light_anti_ntr"]
                preset_keys = [k for k in preferred_order if k in preset_map] + [
                    k for k in preset_map.keys() if k not in preferred_order
                ]

                def _render_preset_rescan_panel(target_entry: object, key_tag: str) -> None:
                    te = target_entry  # type: ignore[assignment]
                    if not preset_keys:
                        st.warning("未找到可用规则预设目录（config/presets/）。")
                        return
                    has_ledger = repo.load_latest_ledger_for_work(te.work_title) is not None
                    with st.container(border=True):
                        rp_hdr1, rp_hdr2 = st.columns([4.5, 0.9])
                        with rp_hdr1:
                            st.markdown(f"#### 🔄 换预设重扫：《{te.work_title}》")
                            if has_ledger:
                                st.caption(
                                    "✅ 检测到本地已缓存本作完整正文取证账本：**「零成本秒级重裁」无需消耗任何 API Token，0.2 秒即可按新预设重新定级并入榜！**"
                                )
                            else:
                                st.caption(
                                    "💡 本作为联网风评/黑名单记录：可直接「⚡ 零成本换预设重裁（0 Token）」，或「🌐 换预设重新联网深搜」刷新全网最新情报与简介。"
                                )
                        with rp_hdr2:
                            if st.button("✖️ 关闭", use_container_width=True, key=f"rp_close_{key_tag}_{te.report_id}"):
                                st.session_state["rescan_history_report_id"] = None
                                st.rerun()

                        sel_p_col, btn_fast_col, btn_web_col = st.columns([2.2, 1.5, 1.5], vertical_alignment="bottom")
                        with sel_p_col:
                            chosen_preset_key = st.selectbox(
                                "选择目标排雷预设",
                                preset_keys,
                                format_func=lambda k: _PRESET_DISPLAY_LABELS.get(k, f"⚙️ {k}"),
                                key=f"rp_sel_{key_tag}_{te.report_id}",
                            )
                        chosen_preset_path = preset_map[chosen_preset_key]
                        chosen_preset_lbl = _PRESET_DISPLAY_LABELS.get(chosen_preset_key, chosen_preset_key)

                        with btn_fast_col:
                            if st.button(
                                "⚡ 零成本换预设重裁 (0 Token)",
                                type="primary",
                                use_container_width=True,
                                key=f"rp_fast_{key_tag}_{te.report_id}",
                            ):
                                orch = MinesweeperOrchestrator(settings)
                                with st.spinner(f"正在按「{chosen_preset_lbl}」原地重裁《{te.work_title}》..."):
                                    _nrep, _nmd, new_id = orch.rescan_report_with_preset(
                                        report_id=te.report_id,
                                        preset_path=chosen_preset_path,
                                        preset_label=chosen_preset_lbl,
                                        full_web_rescan=False,
                                        save_report=True,
                                    )
                                st.session_state["selected_history_report_id"] = new_id
                                st.session_state["rescan_history_report_id"] = None
                                st.session_state["lb_rescan_toast"] = (
                                    f"✅ 已按「{chosen_preset_lbl}」零成本重裁《{te.work_title}》并刷新榜单！"
                                )
                                st.rerun()

                        with btn_web_col:
                            if st.button(
                                "🌐 换预设重新联网深搜",
                                use_container_width=True,
                                key=f"rp_web_{key_tag}_{te.report_id}",
                            ):
                                orch = MinesweeperOrchestrator(settings)
                                status_ph = st.empty()
                                with st.spinner(f"正在按「{chosen_preset_lbl}」重新深度联网扫描《{te.work_title}》..."):
                                    _nrep, _nmd, new_id = orch.rescan_report_with_preset(
                                        report_id=te.report_id,
                                        preset_path=chosen_preset_path,
                                        preset_label=chosen_preset_lbl,
                                        full_web_rescan=True,
                                        save_report=True,
                                        on_status=lambda m: status_ph.info(m),
                                    )
                                st.session_state["selected_history_report_id"] = new_id
                                st.session_state["rescan_history_report_id"] = None
                                st.session_state["lb_rescan_toast"] = (
                                    f"✅ 已按「{chosen_preset_lbl}」重新联网深搜《{te.work_title}》并刷新榜单！"
                                )
                                st.rerun()

                toast_msg = st.session_state.pop("lb_rescan_toast", None)
                if toast_msg:
                    st.success(toast_msg)

                # 若用户点击了某张卡片上的「🔄 换预设」，置顶弹出换预设重扫工作台
                if rescan_rid is not None and rescan_rid != selected_rid:
                    rescan_target = next(e for e in lb_entries if e.report_id == rescan_rid)
                    _render_preset_rescan_panel(rescan_target, key_tag="top")

                # 若已点击展开某部作品，置顶展示「返回榜单 / 换预设重扫 / 深度联网补全」按钮与完整可视化详情
                if selected_rid is not None:
                    picked_entry = next(e for e in lb_entries if e.report_id == selected_rid)
                    picked_rep = picked_entry.report
                    is_hist_bl_only = bool(
                        picked_rep is not None
                        and not picked_rep.track1_executed
                        and not picked_rep.track2_executed
                        and "本地 SQLite 黑名单" in (picked_rep.scanned_scope_note or "")
                    )
                    if is_hist_bl_only and picked_rep is not None:
                        hdr_c1, hdr_c_re, hdr_c2, hdr_c3 = st.columns([2.4, 1.1, 1.3, 0.8])
                    else:
                        hdr_c1, hdr_c_re, hdr_c3 = st.columns([3.3, 1.2, 0.9])
                        hdr_c2 = None
                    with hdr_c1:
                        st.info(
                            f"正在查看第 **#{picked_entry.rank}** 名：《{picked_entry.work_title}》"
                            f"（纯爱度：{picked_entry.pure_love_score if picked_entry.pure_love_score is not None else '情报不足'}/100）"
                        )
                    with hdr_c_re:
                        is_re_open = rescan_rid == picked_entry.report_id
                        if st.button(
                            "🔽 收起换预设" if is_re_open else "🔄 换预设重扫",
                            use_container_width=True,
                            key=f"lb_detail_rescan_btn_{picked_entry.report_id}",
                        ):
                            st.session_state["rescan_history_report_id"] = None if is_re_open else picked_entry.report_id
                            st.rerun()
                    if hdr_c2 is not None and picked_rep is not None:
                        with hdr_c2:
                            if st.button(
                                "🌐 深度联网补全风评",
                                type="primary",
                                use_container_width=True,
                                key=f"lb_deep_{picked_entry.report_id}",
                            ):
                                with st.spinner(f"正在深度联网补全《{picked_rep.work_title}》全网风评与人物关系图谱..."):
                                    orch = MinesweeperOrchestrator(settings)
                                    orch.scan(
                                        file_path=None,
                                        work_title=picked_rep.work_title,
                                        author_name=picked_rep.author_name or None,
                                        media_type=picked_rep.media_type or "mixed",
                                        enable_web=True,
                                        deep_web=True,
                                        force=True,
                                        enable_summary=True,
                                        save_report=True,
                                    )
                                newest = repo.list_scan_reports(limit=1)
                                if newest:
                                    st.session_state["selected_history_report_id"] = int(newest[0]["id"])
                                st.rerun()
                    with hdr_c3:
                        if st.button("⬆️ 收起详情", use_container_width=True, key="lb_close_detail"):
                            st.session_state["selected_history_report_id"] = None
                            st.rerun()
                    if rescan_rid == picked_entry.report_id:
                        _render_preset_rescan_panel(picked_entry, key_tag="detail")
                    if picked_rep is not None:
                        render_report_ui(
                            picked_rep,
                            picked_entry.markdown_text,
                            key_prefix=f"hist_{picked_entry.report_id}",
                        )
                    st.divider()

                def _render_card_cell(entry_item: object, *, is_podium: bool = False) -> None:
                    e = entry_item  # type: ignore[assignment]
                    is_cur = e.report_id == selected_rid
                    is_re = e.report_id == rescan_rid
                    _st_html(
                        build_leaderboard_card_html(
                            e,
                            is_selected=is_cur or is_re,
                            podium=is_podium,
                            compact=not is_podium,
                        )
                    )
                    b1, b2, b3 = st.columns([2.2, 1.5, 0.7])
                    with b1:
                        if st.button(
                            "✅ 已展开" if is_cur else "🔍 详情",
                            type="primary" if is_cur else "secondary",
                            use_container_width=True,
                            key=f"lb_view_{e.report_id}",
                        ):
                            st.session_state["selected_history_report_id"] = None if is_cur else e.report_id
                            st.rerun()
                    with b2:
                        if st.button(
                            "🔄 重扫" if not is_podium else "🔄 换预设",
                            type="primary" if is_re else "secondary",
                            help="切换排雷预设，支持零成本秒级重裁或重新联网深搜",
                            use_container_width=True,
                            key=f"lb_rescan_{e.report_id}",
                        ):
                            st.session_state["rescan_history_report_id"] = None if is_re else e.report_id
                            st.rerun()
                    with b3:
                        if st.button(
                            "🗑️",
                            help="删除这条历史扫描记录",
                            use_container_width=True,
                            key=f"lb_del_{e.report_id}",
                        ):
                            repo.delete_scan_report(e.report_id)
                            if st.session_state.get("selected_history_report_id") == e.report_id:
                                st.session_state["selected_history_report_id"] = None
                            if st.session_state.get("rescan_history_report_id") == e.report_id:
                                st.session_state["rescan_history_report_id"] = None
                            st.rerun()

                show_podium = lb_sort == "pure_desc" and len(lb_entries) >= 2 and not lb_query.strip()
                podium_items = lb_entries[:3] if show_podium else []
                grid_items = lb_entries[3:] if show_podium else lb_entries

                if podium_items:
                    _st_html(build_hall_of_fame_header_html(len(podium_items)))
                    if len(podium_items) == 3:
                        # 经典错落殿堂领奖台：左 #2 白银殿堂 · 中 #1 黄金王座（最宽最高）· 右 #3 曜铜殿堂
                        pod_order = [podium_items[1], podium_items[0], podium_items[2]]
                        pod_cols = st.columns([1.0, 1.18, 1.0])
                    else:
                        pod_order = podium_items
                        pod_cols = st.columns([1.15, 1.0])
                    for col_p, p_entry in zip(pod_cols, pod_order, strict=False):
                        with col_p:
                            _render_card_cell(p_entry, is_podium=True)

                if grid_items:
                    if podium_items:
                        st.markdown("##### 📋 其余上榜作品（紧凑速览 · 点击「🔍 详情」直达图谱，或点「🔄 重扫」换预设重裁）")
                    else:
                        st.caption("👇 点击「🔍 详情」直达雷达与星轨图谱，或点「🔄 重扫」切换规则预设原地重裁。")
                    for row_start in range(0, len(grid_items), 2):
                        chunk_items = grid_items[row_start : row_start + 2]
                        grid_cols = st.columns(2)
                        for col_g, g_entry in zip(grid_cols, chunk_items, strict=False):
                            with col_g:
                                _render_card_cell(g_entry, is_podium=False)
    else:
        report_files = sorted(
            settings.reports_dir.glob("*.md"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not report_files:
            st.info("还没有生成过 Markdown 文件，去「🔍 作品排雷体检」跑第一本吧！")
        else:
            picked_name = st.selectbox("选择要查看的历史 Markdown 文件", [p.name for p in report_files])
            picked_path = settings.reports_dir / picked_name
            md_content = picked_path.read_text(encoding="utf-8")
            col_dl, col_del = st.columns([3, 1])
            with col_dl:
                st.download_button(
                    "📥 下载此 Markdown 报告",
                    data=md_content,
                    file_name=picked_name,
                    mime="text/markdown",
                )
            with col_del:
                if st.button("🗑️ 删除此报告"):
                    picked_path.unlink(missing_ok=True)
                    st.rerun()
            st.markdown(md_content, unsafe_allow_html=True)

with tab_blacklist:
    st.markdown("### 🔎 零 Token 秒查本地黑名单")
    q_title = st.text_input("输入作品名或别名快速检索")
    if q_title.strip():
        hit = repo.lookup_work_blacklist(q_title.strip())
        if hit:
            orch_tmp = MinesweeperOrchestrator(settings)
            rep = orch_tmp.judge.judge(
                work_title=str(hit["work"]["canonical_title"]),
                author_name=str(hit["work"].get("author_name") or ""),
                blacklist_record=hit,
                scanned_scope_note="本地 SQLite 黑名单秒查",
            )
            render_report_ui(rep, "", key_prefix="blacklist_lookup")
        else:
            st.info(f"本地黑名单暂未收录《{q_title.strip()}》，可切到「🔍 塞作品排雷」进行全网排雷。")

    st.divider()
    st.markdown("#### 🧹 Phase 2：拖入贴吧 / NGA / 知乎排雷长帖（支持一次多选 TXT / HTML / PDF）批量洗入黑名单")
    col_t1, col_t2 = st.columns([2, 1])
    with col_t1:
        thread_uploads = st.file_uploader(
            "上传网页保存的排雷帖（支持一次多选 p1.html ~ pN.html / .txt / .md / .pdf）",
            type=["txt", "md", "html", "htm", "pdf"],
            accept_multiple_files=True,
            key="tieba_thread_uploader",
        )
    with col_t2:
        thread_source_name = st.text_input("来源备注（如：青梅竹马动漫吧排雷帖）", key="thread_src_name")
        thread_source_url = st.text_input("原帖链接（可选）", key="thread_src_url")

    if thread_uploads and st.button("⚡ AI 解码黑话并批量入库 SQLite", type="primary"):
        t_pbar = st.progress(0.0)
        llm_imp = create_llm_client(settings)
        importer = TiebaThreadImporter(settings, llm_imp, repo)
        summary_results: list[dict[str, object]] = []
        total_files = len(thread_uploads)
        for f_idx, up_file in enumerate(thread_uploads, start=1):
            tmp_thread: Path | None = None
            try:
                suffix = Path(up_file.name).suffix
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
                    tf.write(up_file.getvalue())
                    tmp_thread = Path(tf.name)

                def _on_imp_prog(
                    done: int,
                    total: int,
                    msg: str,
                    fi: int = f_idx,
                    tf_cnt: int = total_files,
                    fname: str = up_file.name,
                ) -> None:
                    frac = ((fi - 1) + (done / max(1, total))) / tf_cnt
                    t_pbar.progress(min(1.0, frac), text=f"[{fi}/{tf_cnt}] {fname}: {msg}")

                res_imp = importer.import_thread_file(
                    file_path=tmp_thread,
                    source_name=thread_source_name.strip() or Path(up_file.name).stem,
                    source_url=thread_source_url.strip(),
                    on_progress=_on_imp_prog,
                )
                summary_results.append({"file": up_file.name, **res_imp})
            finally:
                if tmp_thread and tmp_thread.exists():
                    tmp_thread.unlink(missing_ok=True)
        t_pbar.progress(1.0, text="全部文件洗数与入库完成！")
        total_works = sum(int(r.get("imported_works", 0)) for r in summary_results)
        st.success(f"共处理 {total_files} 个文件，累计入库 {total_works} 部避雷作品！")
        st.json(summary_results)
        st.rerun()

    st.divider()
    col_imp, col_add = st.columns(2)
    with col_imp:
        st.markdown("#### 📥 一键导入贴吧避雷种子 JSON")
        seed_dir = settings.project_root / "data" / "imports"
        seed_files = sorted(seed_dir.glob("*.json"))
        if seed_files:
            chosen = st.selectbox("选择 data/imports 中的种子 JSON", [p.name for p in seed_files])
            if st.button("导入到 SQLite 黑名单"):
                res = repo.import_seed_json(seed_dir / chosen)
                st.success(f"导入结果：{res}")
                st.rerun()
        else:
            st.info("把结构化避雷 JSON 放进 data/imports/ 即可一键导入。")

    with col_add:
        st.markdown("#### ➕ 手动拉黑一部避雷作品")
        with st.form("manual_add_blacklist"):
            m_title = st.text_input("作品名 *")
            m_author = st.text_input("作者名（可选）")
            m_sev = st.selectbox("严重等级", ["S", "A", "B"])
            m_tags = st.text_input("防剧透标签（逗号分隔，如：真搞牛/实锤NTR,男主龟男）")
            m_summary = st.text_input("防剧透一句话定论 *")
            m_detail = st.text_area("折叠区详细证据（可选）", height=80)
            if st.form_submit_button("写入本地黑名单"):
                if not m_title.strip() or not m_summary.strip():
                    st.error("作品名和防剧透一句话定论必填！")
                else:
                    wid = repo.upsert_work(m_title.strip(), author_name=m_author.strip() or None)
                    tags_list = [t.strip() for t in m_tags.replace("，", ",").split(",") if t.strip()]
                    repo.add_blacklist_entry(
                        work_id=wid,
                        severity=m_sev,
                        spoiler_free_summary=m_summary.strip(),
                        spoiler_free_tags=tags_list,
                        detailed_evidence=m_detail.strip(),
                        source_type="manual",
                        source_ref="手动录入",
                    )
                    st.success(f"已将《{m_title.strip()}》写入本地黑名单！")
                    st.rerun()

    rows = repo.list_blacklist_summary()
    st.markdown(f"### 📋 当前已收录作品（共 {len(rows)} 条，零剧透总表）")
    if rows:
        st.dataframe(
            [
                {
                    "等级": r["severity"],
                    "作品名": r["canonical_title"],
                    "作者": r["author_name"] or "-",
                    "防剧透标签": " / ".join(json.loads(r["spoiler_free_tags_json"] or "[]")),
                    "无剧透定论": r["spoiler_free_summary"],
                    "来源": r["source_ref"] or "-",
                }
                for r in rows
            ],
            use_container_width=True,
        )

with tab_rules:
    st.markdown("### ⚙️ 个人口味预设模板一键切换")
    presets_map = list_rule_presets()
    if presets_map:
        preferred_order = ["possessive_exclusive", "strict_harem", "pure_love_1v1", "light_anti_ntr"]
        p_keys = [k for k in preferred_order if k in presets_map] + [
            k for k in presets_map.keys() if k not in preferred_order
        ]
        chosen_preset = st.selectbox(
            "选择一套排雷口味预设模板",
            p_keys,
            format_func=lambda k: _PRESET_DISPLAY_LABELS.get(k, k),
        )
        # 直观展示选中预设的核心红线摘要，无需啃 YAML 就能一眼看懂
        try:
            preview_cfg = RulesConfig.model_validate(
                yaml.safe_load(presets_map[chosen_preset].read_text(encoding="utf-8"))
            )
            with st.expander(
                f"👀 预览该预设的判雷标准（S级 {len(preview_cfg.severity_rules.S_CRITICAL_KILL.rules)} 条 · "
                f"A级 {len(preview_cfg.severity_rules.A_MICRO_TOXIN_WARN.rules)} 条 · "
                f"B级 {len(preview_cfg.severity_rules.B_ISOLATED_NOTE.rules)} 条）",
                expanded=True,
            ):
                if preview_cfg.user_profile.likes:
                    st.markdown("**核心口味原则：**")
                    for lk in preview_cfg.user_profile.likes:
                        st.markdown(f"- {lk}")
                c_rs, c_ra, c_rb = st.columns([1.2, 1.0, 1.0])
                with c_rs:
                    st.markdown("**🔴 S 级一票否决红线**")
                    for r in preview_cfg.severity_rules.S_CRITICAL_KILL.rules:
                        st.markdown(f"- `{r.id}` **{r.spoiler_free_tag}**")
                with c_ra:
                    st.markdown("**🟡 A 级微毒 / 福利预警**")
                    for r in preview_cfg.severity_rules.A_MICRO_TOXIN_WARN.rules:
                        st.markdown(f"- `{r.id}` **{r.spoiler_free_tag}**")
                with c_rb:
                    st.markdown("**🔵 B 级隔离观察**")
                    for r in preview_cfg.severity_rules.B_ISOLATED_NOTE.rules:
                        st.markdown(f"- `{r.id}` **{r.spoiler_free_tag}**")
        except Exception:
            pass

        col_p1, col_p2 = st.columns([1, 1])
        with col_p1:
            if st.button("✨ 应用此预设模板到当前规则库", type="primary"):
                preset_text = presets_map[chosen_preset].read_text(encoding="utf-8")
                settings.rules_path.write_text(preset_text, encoding="utf-8")
                st.success(f"已切换到预设 `{chosen_preset}`！")
                st.rerun()
        with col_p2:
            st.download_button(
                "📤 导出当前 rules.yaml 分享给朋友",
                data=settings.rules_path.read_text(encoding="utf-8"),
                file_name="my_minesweeper_rules.yaml",
                mime="text/yaml",
            )

    st.divider()
    st.markdown("### 📝 在线微调当前排雷规则（`config/rules.yaml`）")
    st.caption("修改保存后，规则版本哈希会自动更新，后续扫描按新规则重新生效。")
    raw_yaml = settings.rules_path.read_text(encoding="utf-8")
    edited_yaml = st.text_area("rules.yaml 内容", value=raw_yaml, height=480)
    if st.button("💾 校验并保存规则库"):
        try:
            parsed = yaml.safe_load(edited_yaml)
            RulesConfig.model_validate(parsed)
            settings.rules_path.write_text(edited_yaml, encoding="utf-8")
            st.success("校验通过并已保存 `config/rules.yaml`！")
            st.rerun()
        except Exception as exc:
            st.error(f"YAML 语法或字段校验失败，未保存：{exc}")

with tab_settings:
    st.markdown("### 🔑 API 与模型设置（纯本地保存，绝不上传任何第三方服务器）")
    st.caption(f"当前本地数据目录：`{settings.project_root}` ｜ SQLite 库：`{settings.db_path.name}`")
    existing_ucfg = load_user_app_config()

    provider_choices = ["deepseek", "openai_compatible", "gemini"]
    provider_names = {
        "deepseek": "DeepSeek 官方 API（性价比首选，自动前缀缓存）",
        "openai_compatible": "任意 OpenAI 兼容接口（硅基流动 / 通义千问 / Kimi / 中转站 / 本地 Ollama）",
        "gemini": "Google Gemini API（支持原生 Google Search Grounding）",
    }
    cur_prov = existing_ucfg.llm_provider if existing_ucfg else settings.llm_provider
    if cur_prov not in provider_choices:
        cur_prov = "deepseek"

    sel_prov = st.selectbox(
        "选择大模型服务商",
        provider_choices,
        index=provider_choices.index(cur_prov),
        format_func=lambda k: provider_names[k],
    )

    default_base = (
        existing_ucfg.base_url
        if existing_ucfg and existing_ucfg.base_url
        else (settings.deepseek_base_url if sel_prov != "gemini" else "")
    )
    default_key = (
        existing_ucfg.api_key
        if existing_ucfg and existing_ucfg.api_key
        else (settings.gemini_api_key if sel_prov == "gemini" else settings.deepseek_api_key) or ""
    )

    col_a1, col_a2 = st.columns(2)
    with col_a1:
        in_api_key = st.text_input(
            "API Key（本地加密掩码显示，仅存于本机）",
            value=default_key,
            type="password",
        )
        in_base_url = st.text_input(
            "API Base URL（DeepSeek 默认 https://api.deepseek.com；Gemini 可留空）",
            value=default_base,
        )
    with col_a2:
        in_model_text = st.text_input(
            "轨道一正文审计模型",
            value=existing_ucfg.model_text if existing_ucfg else settings.model_text,
        )
        in_model_judge = st.text_input(
            "轨道二解码 & 感情线总结模型",
            value=existing_ucfg.model_judge if existing_ucfg else settings.model_judge,
        )

    st.divider()
    st.markdown("#### 🌐 轨道二联网检索后端")
    sb_choices = ["ddgs", "tavily", "bocha", "gemini"]
    sb_names = {
        "ddgs": "免费零 Key 聚合搜索（Bing + Baidu，推荐开箱即用）",
        "bocha": "博查 Bocha 中文搜索 API（中文社区召回更强，需填 Key）",
        "tavily": "Tavily AI 搜索 API（需填 Key）",
        "gemini": "Gemini 原生 Google Search Grounding（需选 Gemini 服务商）",
    }
    cur_sb = existing_ucfg.web_search_backend if existing_ucfg else settings.web_search_backend
    sel_sb = st.selectbox(
        "联网检索后端",
        sb_choices,
        index=sb_choices.index(cur_sb) if cur_sb in sb_choices else 0,
        format_func=lambda k: sb_names[k],
    )
    in_bocha = st.text_input(
        "Bocha API Key（可选）",
        value=(existing_ucfg.bocha_api_key if existing_ucfg else settings.bocha_api_key) or "",
        type="password",
    )
    in_tavily = st.text_input(
        "Tavily API Key（可选）",
        value=(existing_ucfg.tavily_api_key if existing_ucfg else settings.tavily_api_key) or "",
        type="password",
    )

    col_btn1, col_btn2 = st.columns(2)
    with col_btn1:
        if st.button("💾 保存本地设置", type="primary", use_container_width=True):
            new_cfg = UserAppConfig(
                llm_provider=sel_prov,  # type: ignore[arg-type]
                api_key=in_api_key.strip(),
                base_url=in_base_url.strip() or "https://api.deepseek.com",
                model_text=in_model_text.strip() or "deepseek-chat",
                model_web=in_model_judge.strip() or "deepseek-chat",
                model_judge=in_model_judge.strip() or "deepseek-chat",
                web_search_backend=sel_sb,  # type: ignore[arg-type]
                bocha_api_key=in_bocha.strip(),
                tavily_api_key=in_tavily.strip(),
            )
            saved_p = save_user_app_config(new_cfg)
            st.success(f"设置已保存至 `{saved_p}`！")
            st.rerun()
    with col_btn2:
        if st.button("🔌 测试 API 连通性", use_container_width=True):
            try:
                tmp_settings = settings.model_copy(
                    update={
                        "llm_provider": sel_prov,
                        "deepseek_api_key": in_api_key.strip() if sel_prov != "gemini" else settings.deepseek_api_key,
                        "deepseek_base_url": in_base_url.strip() or "https://api.deepseek.com",
                        "gemini_api_key": in_api_key.strip() if sel_prov == "gemini" else settings.gemini_api_key,
                        "model_text": in_model_text.strip() or "deepseek-chat",
                    }
                )
                client = create_llm_client(tmp_settings)
                pong = client.test_connection()
                st.success(f"连接成功！模型返回：{pong}")
            except Exception as exc:
                st.error(f"连接失败：{exc}")
