"""Work Minesweeper 本地桌面化 Web 软件（拖拽扫描 + 历史报告库 + 本地黑名单 + 规则在线编辑）。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import streamlit as st
import yaml

from minesweeper.config import RulesConfig, load_settings
from minesweeper.engine.orchestrator import MinesweeperOrchestrator
from minesweeper.llm.client import create_llm_client
from minesweeper.models import AuditReport
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager
from minesweeper.storage.tieba_importer import TiebaThreadImporter
from minesweeper.track1_text.loader import infer_title_and_author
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


def render_report_ui(report: AuditReport, markdown_text: str) -> None:
    st.subheader(f"《{report.work_title}》体检结论：{report.verdict_badge}")
    meta_bits: list[str] = []
    if report.media_type_label:
        meta_bits.append(f"载体：`{report.media_type_label}`")
    if report.author_name:
        meta_bits.append(f"作者：`{report.author_name}`")
    if report.scanned_scope_note:
        meta_bits.append(report.scanned_scope_note)
    if meta_bits:
        st.caption(" ｜ ".join(meta_bits))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🔴 S 级死刑", report.radar_counts.get("S", 0))
    c2.metric("🟡 A 级微毒", report.radar_counts.get("A", 0))
    c3.metric("🔵 B 级隔离", report.radar_counts.get("B", 0))
    c4.metric("API 耗时", f"{report.usage.elapsed_seconds:.1f}s")

    if report.verdict == "RED":
        st.error(report.spoiler_free_advice)
    elif report.verdict == "YELLOW":
        st.warning(report.spoiler_free_advice)
    else:
        st.success(report.spoiler_free_advice)

    if report.clean_stats and report.clean_stats.empty_or_short_chapters >= 2:
        cs = report.clean_stats
        samples = "、".join(cs.empty_chapter_samples[:5])
        st.warning(
            f"⚠️ 源文件完整度预警：检测到 {cs.empty_or_short_chapters} 个疑似爬虫漏抓的空章/残缺章"
            f"（< 80 字，例如：{samples}），可能遗漏关键雷点，建议核对完整版 TXT。"
        )

    if report.positive_signals:
        st.info("正面/爽点信号：" + " ｜ ".join(f"✅ {s}" for s in report.positive_signals))

    st.markdown("### 🎯 一图流雷点雷达（严格零剧透）")
    if report.radar_tags:
        st.table(
            [
                {
                    "等级": {"S": "🔴 S 级", "A": "🟡 A 级", "B": "🔵 B 级"}.get(
                        str(t["severity"]), str(t["severity"])
                    ),
                    "防剧透标签": t["tag"],
                    "命中次数": t["count"],
                    "来源轨道": t["source"],
                }
                for t in report.radar_tags
            ]
        )
    else:
        st.write("未检出任何雷点标签。")

    st.markdown("### 🌐 跨载体 & 作者前科摘要（防剧透）")
    st.write(f"**作者前科**：{report.author_summary_spoiler_free}")
    if report.media_matrix:
        st.table(
            [
                {"载体": m.media_format, "状态": m.status, "无剧透说明": m.spoiler_free_note}
                for m in report.media_matrix
            ]
        )

    st.markdown("### 🔒 剧透详情区（默认折叠，主动点击才展开）")

    if report.summary_dossier is not None:
        dos = report.summary_dossier
        with st.expander("💍 [点击展开剧透] 全书感情线总结：最终归宿 & 男女主双侧雷点档案", expanded=False):
            st.markdown(f"#### 结局类型：`{dos.ending_type}`")
            st.info(f"**男主最后和谁在一起了**：{dos.final_partner_summary or '暂未明确'}")
            if dos.overall_romance_verdict:
                st.write(f"**全书感情线总评**：{dos.overall_romance_verdict}")

            st.divider()
            st.markdown(f"#### 👤 男主档案：{dos.protagonist.name}")
            st.write(f"**性格与行动力**：{dos.protagonist.personality_and_agency or '-'}")
            mc_c1, mc_c2 = st.columns(2)
            with mc_c1:
                st.markdown("**男主侧雷点**")
                if dos.protagonist.red_flags:
                    for rf in dos.protagonist.red_flags:
                        st.markdown(f"- 🔴 {rf}")
                else:
                    st.caption("未见明显送女/龟男雷点。")
            with mc_c2:
                st.markdown("**男主侧爽点 / 加分项**")
                if dos.protagonist.strengths:
                    for sp in dos.protagonist.strengths:
                        st.markdown(f"- ✅ {sp}")
                else:
                    st.caption("暂无突出爽点记录。")

            st.divider()
            st.markdown("#### 👩 主要女性角色逐人排雷卡片")
            excl_icon = {
                "纯爱排他": "💎 纯爱排他",
                "微毒需观察": "⚠️ 微毒需观察",
                "踩雷重灾区": "💣 踩雷重灾区",
                "信息不足": "❓ 信息不足",
            }
            if dos.heroines:
                cols = st.columns(2)
                for idx_h, h in enumerate(dos.heroines):
                    with cols[idx_h % 2]:
                        with st.container(border=True):
                            st.markdown(
                                f"**{h.name}**（{h.role_position}） · {excl_icon.get(h.exclusivity_rating, h.exclusivity_rating)}"
                            )
                            st.caption(f"最终归宿：{h.ending_relationship or '-'}")
                            if h.red_flags:
                                for rf in h.red_flags:
                                    st.markdown(f"- ⚠️ {rf}")
                            else:
                                st.markdown("- ✅ 未见对非男主越界或背刺雷点")
                            if h.highlights:
                                st.caption("亮点：" + "；".join(h.highlights))
            else:
                st.caption("暂未提取到主要女性角色档案。")

    with st.expander(f"🔴 [点击展开剧透] S 级核爆取证明细（{len(report.s_hits)} 条）", expanded=False):
        if not report.s_hits:
            st.write("无 S 级命中。")
        for i, h in enumerate(report.s_hits, start=1):
            st.markdown(f"**{i}. `{h.rule_id}` · {h.spoiler_free_tag}**（{h.chapter_or_ref}）")
            if h.female_char or h.non_mc_entity:
                st.caption(f"角色：{h.female_char or '-'} × 非男主对象：{h.non_mc_entity or '-'}")
            st.write(h.detail_summary)
            if h.evidence_quote:
                st.info(f"原文摘录：{h.evidence_quote}")
            if h.extra_note:
                st.caption(f"判定补充：{h.extra_note}")
            if h.source_urls:
                st.markdown(" ".join(f"[来源{idx}]({u})" for idx, u in enumerate(h.source_urls[:4], start=1)))

    with st.expander(f"🟡 [点击展开剧透] A 级微毒 / 时代雷预警（{len(report.a_hits)} 条）", expanded=False):
        if not report.a_hits:
            st.write("无 A 级命中。")
        for i, h in enumerate(report.a_hits, start=1):
            st.markdown(f"**{i}. `{h.rule_id}` · {h.spoiler_free_tag}**（{h.chapter_or_ref}）")
            if h.female_char or h.non_mc_entity:
                st.caption(f"角色：{h.female_char or '-'} × 非男主对象：{h.non_mc_entity or '-'}")
            st.write(h.detail_summary)
            if h.evidence_quote:
                st.info(f"原文摘录：{h.evidence_quote}")
            if h.extra_note:
                st.caption(f"判定补充：{h.extra_note}")

    with st.expander(f"🔍 [点击展开剧透] 跨卷重点监控人物对（{len(report.watchlist_pairs)} 组）", expanded=False):
        if report.watchlist_pairs:
            st.table(report.watchlist_pairs)
        else:
            st.write("暂无重点监控人物对。")

    with st.expander(f"🔵 [点击展开] B 级隔离观察 & 存疑传闻（{len(report.b_hits)} 条）", expanded=False):
        if not report.b_hits:
            st.write("无 B 级隔离项。")
        for i, h in enumerate(report.b_hits, start=1):
            st.markdown(f"**{i}. `{h.rule_id}` · {h.spoiler_free_tag}**（{h.chapter_or_ref}）")
            st.write(h.detail_summary)
            if h.extra_note:
                st.caption(h.extra_note)

    if report.web_sources:
        with st.expander(
            f"🔗 [点击展开] 本次全网风评参考社区帖子与原链接（{len(report.web_sources)} 条）",
            expanded=False,
        ):
            for idx_s, src in enumerate(report.web_sources, start=1):
                comm = src.get("community", "网页")
                dim = src.get("dimension", "")
                title_s = src.get("title", src.get("url", ""))
                url_s = src.get("url", "")
                dim_part = f" · {dim}" if dim else ""
                st.markdown(f"{idx_s}. `[{comm}{dim_part}]` [{title_s}]({url_s})")

    st.download_button(
        label="📥 下载完整防剧透 Markdown 体检报告",
        data=markdown_text,
        file_name=f"{report.work_title}_排雷报告.md",
        mime="text/markdown",
    )


st.title("🛡️ 轻小说 / 漫画 / 动漫扫雷助手 · Work Minesweeper")
st.caption(
    f"引擎：`{settings.llm_provider}` (`{settings.model_text}`) ｜ "
    f"联网搜索：`{settings.web_search_backend}` ｜ "
    f"当前规则：`{settings.rules.user_profile.name}` (`v{settings.rules.version}`)"
)

tab_scan, tab_reports, tab_blacklist, tab_rules, tab_settings = st.tabs(
    ["🔍 作品排雷体检", "📂 历史体检报告", "📚 本地黑名单库", "⚙️ 排雷规则预设", "🔑 API 与软件设置"]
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

        if st.button("🚀 开始全网风评排雷", type="primary", use_container_width=True, key="btn_web_scan"):
            if not web_title_input.strip():
                st.error("请至少输入一个作品名称！")
            else:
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

                report, md_text, saved_path = orch.scan(
                    file_path=None,
                    work_title=web_title_input.strip(),
                    author_name=web_author_input.strip() or None,
                    media_type=selected_media,
                    aliases=web_alias_input.strip(),
                    focus_hint=web_focus_input.strip(),
                    enable_web=True,
                    deep_web=web_deep_mode,
                    force=web_force_scan,
                    enable_summary=web_enable_summary,
                    save_report=True,
                    on_status=_on_web_status,
                )
                pbar.progress(1.0, text="全网风评排雷完成！")
                if saved_path:
                    status_box.success(f"防剧透报告已保存：{saved_path.name}")
                render_report_ui(report, md_text)
    else:
        col_l, col_r = st.columns([2, 1])
        samples_dir = settings.project_root / "data" / "samples"
        local_samples = sorted(
            [p for p in samples_dir.glob("*") if p.suffix.lower() in (".txt", ".epub")]
        )

        with col_l:
            uploaded = st.file_uploader(
                "直接拖入小说文件（支持 .txt / .epub，随时拖随时扫）",
                type=["txt", "epub"],
            )
            sample_options = ["（不使用预设样本，直接上传文件）", *[p.name for p in local_samples]]
            selected_sample = st.selectbox("或者直接点选 data/samples/ 中已有的本地小说", sample_options)

            inferred_t, inferred_a = "", ""
            if uploaded is not None:
                inferred_t, inferred_a = infer_title_and_author(Path(uploaded.name))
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
            if selected_sample != sample_options[0] and uploaded is None:
                chosen_local_file = samples_dir / selected_sample

            if uploaded is None and chosen_local_file is None and not title_input.strip():
                st.error("请拖入一本小说、选择已有样本，或切回上方「名称+作者全网风评扫雷」模式！")
            else:
                status_box = st.empty()
                pbar = st.progress(0.0)
                orch = MinesweeperOrchestrator(settings)

                tmp_path: Path | None = None
                try:
                    scan_file = chosen_local_file
                    if uploaded is not None:
                        suffix = Path(uploaded.name).suffix
                        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
                            tf.write(uploaded.getvalue())
                            tmp_path = Path(tf.name)
                        scan_file = tmp_path

                    final_title = title_input.strip() or inferred_t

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
                        author_name=author_input.strip() or None,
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
                        status_box.success(f"防剧透报告已保存：{saved_path.name}")
                    render_report_ui(report, md_text)
                finally:
                    if tmp_path and tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)

with tab_reports:
    st.markdown("### 📂 已生成的防剧透体检报告（默认折叠剧透）")
    report_files = sorted(
        settings.reports_dir.glob("*.md"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not report_files:
        st.info("还没有生成过报告，去「🔍 塞作品排雷」跑第一本吧！")
    else:
        picked_name = st.selectbox("选择要查看的历史报告", [p.name for p in report_files])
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
            render_report_ui(rep, "")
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
    preset_labels = {
        "strict_harem": "🔥 纯爱后宫爽文严苛版（推荐：接受排他后宫、代入男主视角、零擦边豁免）",
        "pure_love_1v1": "💎 纯爱 1v1 洁癖版（严控双向唯一，拒绝后宫与党争）",
        "light_anti_ntr": "🛡️ 轻度避 NTR 版（严打实质绿帽/送女/场外背刺，放宽老番搞笑福利）",
    }
    if presets_map:
        p_keys = list(presets_map.keys())
        chosen_preset = st.selectbox(
            "选择一套排雷口味预设模板",
            p_keys,
            format_func=lambda k: preset_labels.get(k, k),
        )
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
