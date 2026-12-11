"""图形化体检报表、6 维雷点归类、角色风评画廊、章节时间轴与零剧透 PNG 分享卡单元测试。"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from minesweeper.config import load_settings
from minesweeper.models import (
    AuditReport,
    HeroineDossier,
    MediaFormatVerdict,
    NovelSummaryDossier,
    ProtagonistDossier,
    RuleHit,
)
from minesweeper.report.visuals import (
    analyze_report_visuals,
    build_chapter_timeline_svg,
    build_character_cards_data,
    build_character_gallery_html,
    build_character_mini_radar_svg,
    build_character_relation_graph_svg,
    build_character_timeline_svg,
    build_hero_overview_html,
    build_history_leaderboard,
    build_radar_and_categories_html,
    build_single_character_spotlight_html,
    build_top_dashboard_html,
    classify_boundary_tier,
    embed_svgs_as_data_uri,
    group_hits_by_category,
    render_html_report,
    render_leaderboard_html_page,
    render_spoiler_free_card_png,
)
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager


def _sample_report() -> AuditReport:
    return AuditReport(
        work_title="图形化测试样本",
        author_name="样本作者",
        media_type="novel",
        media_type_label="轻小说 / 网文",
        verdict="RED",
        verdict_badge="🔴 核爆死刑（快跑）",
        radar_counts={"S": 2, "A": 2, "B": 1},
        positive_signals=["男主行动力强 / 不憋屈"],
        spoiler_free_advice="命中 2 项 S 级核心红线，建议直接避雷快跑。",
        author_summary_spoiler_free="作者暂未见场外背刺。",
        scanned_scope_note="本地文本：全本共 120 章",
        media_matrix=[
            MediaFormatVerdict(
                media_format="动画版",
                status="SAFE",
                spoiler_free_note="动画仅做到前期。",
            ),
            MediaFormatVerdict(
                media_format="轻小说",
                status="KILL",
                spoiler_free_note="后期触发核心红线。",
            ),
        ],
        s_hits=[
            RuleHit(
                rule_id="S01_NTR_CHEATING",
                severity="S",
                spoiler_free_tag="NTR / 出轨 / 夫前目犯",
                source_track="track1_text",
                chapter_or_ref="第95章 暴雨之夜",
                female_char="秘密女主甲",
                non_mc_entity="神秘黄毛乙",
                detail_summary="秘密女主甲隐瞒男主与神秘黄毛乙私下约会出轨。",
                evidence_quote="绝对不能泄露到顶层的秘密原文台词。",
            ),
            RuleHit(
                rule_id="S06_MC_SIMP_OR_GIVE_AWAY",
                severity="S",
                spoiler_free_tag="男主送女/龟男/回流吃毒草",
                source_track="track1_text",
                chapter_or_ref="第108章 原谅",
                female_char="秘密女主甲",
                non_mc_entity="无",
                detail_summary="男主撞破出轨后选择圣母原谅。",
            ),
        ],
        a_hits=[
            RuleHit(
                rule_id="A02_DOUBLE_STANDARD_TSUNDERE",
                severity="A",
                spoiler_free_tag="双标傲娇（对人娇对主傲）",
                source_track="track1_text",
                chapter_or_ref="第12章 社团活动",
                female_char="秘密女主甲",
                non_mc_entity="学长丙",
                detail_summary="对男主冷嘲热讽，对学长丙笑脸相迎。",
            ),
            RuleHit(
                rule_id="A01_PEEPING_GROPING_FANSERVICE",
                severity="A",
                spoiler_free_tag="路人看胸看内裤/揩油走光",
                source_track="track1_text",
                chapter_or_ref="第40章 海边合宿",
                female_char="纯爱女主丁",
                non_mc_entity="路人男",
                detail_summary="海边被路人盯看走光。",
            ),
        ],
        b_hits=[
            RuleHit(
                rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
                severity="B",
                spoiler_free_tag="单方面搭讪已冷拒/反杀",
                source_track="track1_text",
                chapter_or_ref="第5章 车站",
                female_char="纯爱女主丁",
                non_mc_entity="搭讪路人",
                detail_summary="当场冷脸拒绝。",
            )
        ],
        summary_dossier=NovelSummaryDossier(
            is_partial_scan=False,
            ending_type="党争/胃疼/争议结局",
            final_partner_summary="男主放弃纯爱女主丁，回流选择秘密女主甲。",
            overall_romance_verdict="典型前期钓鱼后期喂屎。",
            protagonist=ProtagonistDossier(
                name="男主小陈",
                personality_and_agency="后期圣母软弱",
                red_flags=["撞破出轨后圣母原谅"],
                strengths=["前期还算干脆"],
            ),
            heroines=[
                HeroineDossier(
                    name="秘密女主甲",
                    role_position="核心女主",
                    exclusivity_rating="踩雷重灾区",
                    red_flags=["与黄毛乙偷情", "对人娇对主傲"],
                    highlights=[],
                    ending_relationship="男主吃回头草与其在一起",
                ),
                HeroineDossier(
                    name="纯爱女主丁",
                    role_position="核心女主",
                    exclusivity_rating="纯爱排他",
                    reputation_score=96,
                    reputation_summary="全书唯一纯爱清流，双向奔赴零越界。",
                    trait_tags=["纯爱战神", "双向唯一"],
                    red_flags=[],
                    highlights=["全程坚定站在男主这边"],
                    ending_relationship="败犬退场",
                ),
            ],
        ),
    )


def test_visual_metrics_six_categories_and_slow_poison_timeline() -> None:
    report = _sample_report()
    metrics = analyze_report_visuals(report)

    assert metrics.safety_score is not None
    assert metrics.safety_score <= 42
    assert metrics.verdict_tone == "danger"
    assert len(metrics.categories) == 6

    by_key = {c.definition.key: c for c in metrics.categories}
    assert by_key["betrayal"].s_count == 1
    assert by_key["mc_agency"].s_count == 1
    assert by_key["drama_double"].a_count == 1
    assert by_key["boundary"].a_count == 1
    # B02（被搭讪有效冷拒）严格不计入身体越界雷达分类
    assert by_key["boundary"].b_count == 0
    assert by_key["past_ex"].risk_score == 0

    # S 级集中在第 95/108 章（>50%），应识别为典型慢毒
    assert len(metrics.timeline_points) == 5
    assert "慢毒" in metrics.timeline_pattern
    svg = build_chapter_timeline_svg(metrics)
    assert "<svg" in svg
    assert "雷点章节分布时间轴" in svg

    grouped_s = group_hits_by_category(report.s_hits)
    assert len(grouped_s) == 2


def test_top_dashboard_strictly_zero_spoilers_and_html_export_folds_spoilers() -> None:
    report = _sample_report()
    top_html = build_top_dashboard_html(report)
    assert "<svg" in top_html
    assert "六维雷点风险雷达" in top_html
    assert "雷点分类体检明细" in top_html

    # 严格零剧透断言：顶层仪表盘绝不泄露任何角色名、台词或结局！
    for secret in ("秘密女主甲", "神秘黄毛乙", "纯爱女主丁", "男主小陈", "秘密原文台词", "败犬退场"):
        assert secret not in top_html, f"顶层可视化仪表盘泄露了剧透信息: {secret}"

    # 完整 HTML 导出：第一个 <details> 之前严格零剧透，折叠区内完整展示角色风评卡
    full_html = render_html_report(report)
    top_part, folded_part = full_html.split("<details>", 1)
    for secret in ("秘密女主甲", "神秘黄毛乙", "纯爱女主丁", "男主小陈"):
        assert secret not in top_part
    assert "秘密女主甲" in folded_part
    assert "纯爱女主丁" in folded_part
    assert "全书唯一纯爱清流" in folded_part


def test_character_reputation_gallery_backwards_compatible_and_sorted() -> None:
    report = _sample_report()
    mc_card, heroines = build_character_cards_data(report)
    assert mc_card is not None
    assert mc_card.score <= 45  # 命中 S06 自动压低男主评分（旧数据无显式分数也能推导）
    assert len(heroines) == 2
    # 纯爱女主丁 (96分) 排在 秘密女主甲 (踩雷重灾区) 前面
    assert heroines[0].name == "纯爱女主丁"
    assert heroines[0].score == 96
    assert heroines[1].name == "秘密女主甲"
    assert heroines[1].score <= 40

    gallery = build_character_gallery_html(report)
    assert "全角色洁净度与风评总览" in gallery
    assert "纯爱战神" in gallery
    assert "全书唯一纯爱清流" in gallery


def test_pillow_spoiler_free_png_card_renders_valid_image() -> None:
    report = _sample_report()
    png_bytes = render_spoiler_free_card_png(report)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    im = Image.open(io.BytesIO(png_bytes))
    assert im.size == (960, 740)


def test_indeterminate_web_empty_safety_score_is_none() -> None:
    report = AuditReport(
        work_title="冷门测试",
        verdict="YELLOW",
        verdict_badge="🟡 情报不足（联网检出 0 条，暂勿盲冲）",
        radar_counts={"S": 0, "A": 0, "B": 0},
    )
    metrics = analyze_report_visuals(report)
    assert metrics.safety_score is None
    assert metrics.verdict_tone == "neutral"
    top_html = build_top_dashboard_html(report, metrics)
    assert "情报不足" in top_html


def test_history_db_list_and_load_structured_report(tmp_path: Path) -> None:
    settings = load_settings()
    db = DatabaseManager(tmp_path / "hist.db", settings.schema_path)
    repo = BlacklistRepository(db)
    rep = _sample_report()
    rid = repo.save_scan_report(rep, "# md", "fake_sha")

    rows = repo.list_scan_reports(limit=10)
    assert len(rows) == 1
    assert rows[0]["id"] == rid
    loaded = repo.get_scan_report_by_id(rid)
    assert loaded is not None
    loaded_rep, loaded_md = loaded
    assert loaded_rep.work_title == "图形化测试样本"
    assert loaded_md == "# md"


def test_character_codex_pinpoints_chapters_entities_and_mini_radars() -> None:
    report = _sample_report()
    mc_card, heroines = build_character_cards_data(report)
    assert mc_card is not None
    # 男主 5 维爽感雷达 & 命中 S06 第108章
    assert len(mc_card.radar_axes) == 5
    assert len(mc_card.linked_s_hits) == 1
    assert any(ref == "第108章" for _, ref, _, _ in mc_card.chapter_anchors)
    mc_radar_svg = build_character_mini_radar_svg(mc_card)
    assert "男主 5 维爽感雷达" in mc_radar_svg

    # 秘密女主甲：精准绑定 S01(第95章) + A02(第12章) + 非男主对象(神秘黄毛乙 / 学长丙)
    bad_girl = next(h for h in heroines if h.name == "秘密女主甲")
    assert len(bad_girl.linked_s_hits) == 1
    assert len(bad_girl.linked_a_hits) == 1
    assert any(ent == "神秘黄毛乙" and sev == "S" for ent, _, sev in bad_girl.non_mc_links)
    assert any(ref == "第95章" and sev == "S" for _, ref, sev, _ in bad_girl.chapter_anchors)
    assert any(ref == "第12章" and sev == "A" for _, ref, sev, _ in bad_girl.chapter_anchors)

    # 5 维雷点雷达：感情背叛与双标党争必须拉高，旧爱黑史为 0
    axis_map = dict(bad_girl.radar_axes)
    assert axis_map["感情背叛"] >= 75
    assert axis_map["双标党争"] >= 30
    assert axis_map["旧爱黑史"] == 0

    girl_radar_svg = build_character_mini_radar_svg(bad_girl)
    assert "女主 5 维雷点雷达" in girl_radar_svg

    char_tl_svg = build_character_timeline_svg(bad_girl, max_chapter=120)
    assert "<svg" in char_tl_svg
    assert "秘密女主甲 专属定位" in char_tl_svg

    spotlight = build_single_character_spotlight_html(bad_girl, max_chapter=120)
    assert "雷点定位" in spotlight
    assert "神秘黄毛乙" in spotlight
    assert "第95章" in spotlight


def test_character_codex_fallback_without_summary_dossier() -> None:
    report = _sample_report()
    report.summary_dossier = None
    mc_card, heroines = build_character_cards_data(report)
    assert mc_card is None
    names = {h.name for h in heroines}
    assert "秘密女主甲" in names
    assert "纯爱女主丁" in names
    gallery = build_character_gallery_html(report)
    assert "主要女主专属排雷图鉴" in gallery
    assert "秘密女主甲" in gallery


def test_history_pure_love_leaderboard_ranking_dedup_and_zero_spoiler(tmp_path: Path) -> None:
    settings = load_settings()
    db = DatabaseManager(tmp_path / "lb.db", settings.schema_path)
    repo = BlacklistRepository(db)

    rep_green = AuditReport(
        work_title="纯爱神作A",
        author_name="纯爱老师",
        media_type="novel",
        media_type_label="轻小说 / 网文",
        verdict="GREEN",
        verdict_badge="🟢 放心冲",
        radar_counts={"S": 0, "A": 0, "B": 0},
    )
    rep_yellow = AuditReport(
        work_title="微毒作品B",
        author_name="微毒作者",
        media_type="manga",
        media_type_label="漫画（日漫 / 韩漫 / 国漫）",
        verdict="YELLOW",
        verdict_badge="🟡 谨慎入坑（含微毒）",
        radar_counts={"S": 0, "A": 2, "B": 0},
        a_hits=[
            RuleHit(rule_id="A02_DOUBLE_STANDARD_TSUNDERE", severity="A", spoiler_free_tag="双标傲娇", source_track="track2_web"),
            RuleHit(rule_id="A01_PEEPING_GROPING_FANSERVICE", severity="A", spoiler_free_tag="路人看胸", source_track="track2_web"),
        ],
    )
    rep_red = _sample_report()
    rep_unknown = AuditReport(
        work_title="冷门情报不足C",
        verdict="YELLOW",
        verdict_badge="🟡 情报不足（联网检出 0 条，暂勿盲冲）",
        radar_counts={"S": 0, "A": 0, "B": 0},
    )

    # 先存一版旧的纯爱神作A，再存新版，测试同名自动去重保留最新
    id_old = repo.save_scan_report(rep_green, "# old", "sha_old")
    id_new = repo.save_scan_report(rep_green, "# new", "sha_new")
    repo.save_scan_report(rep_red, "# red", "sha_red")
    repo.save_scan_report(rep_yellow, "# yellow", "sha_y")
    repo.save_scan_report(rep_unknown, "# unk", "sha_u")

    rows = repo.list_scan_reports_full(limit=50)
    lb = build_history_leaderboard(rows, dedup_latest=True, sort_by="pure_desc")

    assert [e.work_title for e in lb] == ["纯爱神作A", "微毒作品B", "图形化测试样本", "冷门情报不足C"]
    assert lb[0].rank == 1
    assert lb[0].report_id == id_new
    assert lb[0].scan_count_for_work == 2
    assert lb[0].pure_love_score == 98
    assert lb[-1].pure_love_score is None

    # 倒序（核爆踩雷榜）应把 RED 排最前，情报不足依然垫底
    lb_asc = build_history_leaderboard(rows, dedup_latest=True, sort_by="pure_asc")
    assert lb_asc[0].work_title == "图形化测试样本"
    assert lb_asc[-1].work_title == "冷门情报不足C"

    # 关键词搜索 & 载体筛选
    lb_manga = build_history_leaderboard(rows, media_filter="manga")
    assert [e.work_title for e in lb_manga] == ["微毒作品B"]

    # 严格零剧透：排行榜页面绝不泄露角色名，且包含殿堂级 TOP 3 错落领奖台与紧凑下榜卡片
    html_page = render_leaderboard_html_page(lb)
    assert "纯爱殿堂" in html_page
    assert "TOP 1 · 纯爱冠军" in html_page
    assert "殿堂首席" in html_page
    assert "其余上榜作品" in html_page
    assert "<svg" in html_page
    # 验证错落领奖台渲染顺序（#2 在左，#1 在中，#3 在右）
    assert html_page.index("TOP 2 · 纯爱亚军") < html_page.index("TOP 1 · 纯爱冠军") < html_page.index("TOP 3 · 纯爱季军")
    for secret in ("秘密女主甲", "神秘黄毛乙", "纯爱女主丁", "男主小陈"):
        assert secret not in html_page

    # 删除旧记录测试
    assert repo.delete_scan_report(id_old) is True
    assert repo.get_scan_report_by_id(id_old) is None


def test_b02_rejected_harass_excluded_from_boundary_radar_and_three_tier_scoring() -> None:
    # 1. 仅存在 B02（被搭讪有效冷拒）时，身体越界与全六维风险必须严格为 0
    clean_rep = AuditReport(
        work_title="冷拒搭讪样本",
        verdict="GREEN",
        verdict_badge="🟢 放心冲",
        radar_counts={"S": 0, "A": 0, "B": 1},
        b_hits=[
            RuleHit(
                rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
                severity="B",
                spoiler_free_tag="单方面搭讪已冷拒",
                source_track="track1_text",
                chapter_or_ref="第3章",
                female_char="女主甲",
                non_mc_entity="搭讪混混",
                detail_summary="女主冷脸甩开并直接离开。",
            )
        ],
    )
    m_clean = analyze_report_visuals(clean_rep)
    by_k_clean = {c.definition.key: c for c in m_clean.categories}
    assert by_k_clean["boundary"].risk_score == 0
    assert by_k_clean["boundary"].hits == []
    assert all(c.risk_score == 0 for c in m_clean.categories)

    # 2. 身体越界三档量级严格分层：一档被动走光 < 二档非男主肢体触碰 < 三档主动脱衣/掀裙露出
    hit_t1 = RuleHit(
        rule_id="A01_PEEPING_GROPING_FANSERVICE",
        severity="A",
        spoiler_free_tag="意外走光被路人看见",
        source_track="track1_text",
        detail_summary="风吹起裙角被路人瞄到。",
    )
    hit_t2 = RuleHit(
        rule_id="S02_NON_MC_INTIMACY",
        severity="S",
        spoiler_free_tag="非男主肢体触碰暧昧",
        source_track="track1_text",
        detail_summary="被配角男性搂腰摸手。",
    )
    hit_t3 = RuleHit(
        rule_id="S02_NON_MC_INTIMACY",
        severity="S",
        spoiler_free_tag="主动脱衣掀裙露出",
        source_track="track1_text",
        detail_summary="女主在贵族面前主动脱光衣服准备侍奉。",
    )
    assert classify_boundary_tier(hit_t1)[0] == 1
    assert classify_boundary_tier(hit_t2)[0] == 2
    assert classify_boundary_tier(hit_t3)[0] == 3

    # 核心女主与前男友/非男主发生实质性行为（骑乘/做爱/开房射精）必须直冲三档最高级，绝不适用二档！
    hit_sex = RuleHit(
        rule_id="S02_NON_MC_INTIMACY",
        severity="S",
        spoiler_free_tag="非男主亲密越界",
        source_track="track1_text",
        detail_summary="核心女主主动拉男友去汽车旅馆，主动骑乘男友并发生性行为（男友戴套射精）。",
    )
    t_sex, lbl_sex = classify_boundary_tier(hit_sex)
    assert t_sex == 3
    assert "实质性行为" in lbl_sex

    def _b_score(h: RuleHit) -> int:
        rep = AuditReport(
            work_title="分档测试",
            verdict="RED" if h.severity == "S" else "YELLOW",
            s_hits=[h] if h.severity == "S" else [],
            a_hits=[h] if h.severity == "A" else [],
        )
        m = analyze_report_visuals(rep)
        return next(c.risk_score for c in m.categories if c.definition.key == "boundary")

    s1, s2, s3 = _b_score(hit_t1), _b_score(hit_t2), _b_score(hit_t3)
    assert s1 < s2 < s3
    assert s1 <= 52
    assert 74 <= s2 <= 88
    assert s3 >= 92


def test_hero_overview_clickable_quote_cards_and_organic_radial_relation_graph() -> None:
    report = _sample_report()
    assert report.summary_dossier is not None
    report.summary_dossier.story_synopsis = "一部校园恋爱轻小说，围绕日常社团互动与三角情感抉择展开。"
    report.summary_dossier.genre_tags = ["现代校园", "恋爱喜剧", "多线党争"]
    report.summary_dossier.romance_structure = "双女主党争线"
    report.summary_dossier.heroines[0].relation_to_mc = "同班女主"
    report.summary_dossier.heroines[1].relation_to_mc = "青梅竹马"

    # 1. 一屏概览（直球模式 + 防剧透模式）
    hero_direct = build_hero_overview_html(report, spoiler_safe=False)
    assert "一部校园恋爱轻小说" in hero_direct
    assert "#现代校园" in hero_direct
    assert "双女主党争线" in hero_direct
    assert "占有欲 / 纯爱党" in hero_direct
    assert "排他后宫爽文党" in hero_direct

    hero_safe = build_hero_overview_html(report, spoiler_safe=True)
    for secret in ("秘密女主甲", "神秘黄毛乙", "纯爱女主丁", "男主小陈"):
        assert secret not in hero_safe

    # 2. 原地可展开 6 大类雷点卡：直球模式直接包含完整触发原文段落与三档越界徽章；防剧透模式隐藏原文与角色名
    cards_direct = build_radar_and_categories_html(report, spoiler_safe=False, auto_open_top=True)
    assert "<details open>" in cards_direct
    assert "绝对不能泄露到顶层的秘密原文台词。" in cards_direct
    assert "触发雷点的原文段落" in cards_direct
    assert "一档·被动走光" in cards_direct
    assert "搭讪明确拒绝" in cards_direct

    cards_safe = build_radar_and_categories_html(report, spoiler_safe=True, auto_open_top=True)
    for secret in ("秘密女主甲", "神秘黄毛乙", "秘密原文台词"):
        assert secret not in cards_safe

    # 3. 有机星轨圆章 + 贝塞尔曲线人物关系图谱 SVG
    rel_svg = build_character_relation_graph_svg(report)
    assert "<svg" in rel_svg
    assert 'd="M ' in rel_svg and " Q " in rel_svg
    assert "<circle" in rel_svg
    assert "同班女主" in rel_svg
    assert "青梅竹马" in rel_svg
    assert "神秘黄毛乙" in rel_svg
    assert "外环虚线：高危第三方" in rel_svg

    gallery = build_character_gallery_html(report)
    assert "主要角色关系星轨图谱" in gallery
    assert 'd="M ' in gallery

    # 4. Streamlit DOMPurify 兼容：embed_svgs_as_data_uri 将所有 <svg> 转为 Base64 data:image/svg+xml <img>
    embedded = embed_svgs_as_data_uri(gallery)
    assert "<svg" not in embedded
    assert 'src="data:image/svg+xml;base64,' in embedded

    # 5. 只管排雷不标爽点：搭讪明确冷拒 / 禁触碰设定静默放行（不扣安全分、不展示爽点模块也不展示 B 级雷点）！
    clean_b02_rep = AuditReport(
        work_title="零雷点静默放行样本",
        verdict="GREEN",
        verdict_badge="🟢 放心冲",
        radar_counts={"S": 0, "A": 0, "B": 2},
        b_hits=[
            RuleHit(
                rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
                severity="B",
                spoiler_free_tag="单方面搭讪已冷拒 / 反杀",
                source_track="track1_text",
                chapter_or_ref="序章",
                female_char="雏形",
                non_mc_entity="西村",
                detail_summary="男主一打席反杀删照。",
                evidence_quote="他把照片删了。",
                extra_note="女主遭非男主男性骚扰，已被果断反杀清算，零憋屈，不计 S 级。",
            ),
            RuleHit(
                rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
                severity="B",
                spoiler_free_tag="圣女禁触碰设定，无人越界",
                source_track="track2_web",
                chapter_or_ref="百度贴吧",
                female_char="西恩",
                non_mc_entity="",
                detail_summary="女一西恩设定为禁止非男主触碰，无人越界。",
            ),
        ],
    )
    clean_metrics = analyze_report_visuals(clean_b02_rep)
    assert clean_metrics.safety_score == 98
    hero_clean = build_hero_overview_html(clean_b02_rep, clean_metrics, spoiler_safe=False)
    assert "纯爱爽点" not in hero_clean
    assert "B 级观察参考" not in hero_clean

    b02_cards = build_radar_and_categories_html(clean_b02_rep, spoiler_safe=False)
    assert "纯爱爽点" not in b02_cards
    assert "零风险 (0)" in b02_cards

    # 6. 真正的 B 级观察（如憋屈桥段未当场反杀）仍支持原地 <details> 点开直达原文！
    obs_b_rep = AuditReport(
        work_title="含憋屈观察直达样本",
        verdict="GREEN",
        verdict_badge="🟢 放心冲",
        radar_counts={"S": 0, "A": 0, "B": 1},
        b_hits=[
            RuleHit(
                rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
                severity="B",
                spoiler_free_tag="口头羞辱 / 憋屈桥段（无身体越界·未当场反杀）",
                source_track="track1_text",
                chapter_or_ref="第90章",
                female_char="奈尔",
                non_mc_entity="图罗",
                detail_summary="反派当众辱骂，女主哭跑，男主未当场反杀。",
                evidence_quote="团员们大声嘲讽。",
            ),
        ],
    )
    obs_hero = build_hero_overview_html(obs_b_rep, spoiler_safe=False)
    assert "B 级观察参考：1" in obs_hero
    obs_cards = build_radar_and_categories_html(obs_b_rep, spoiler_safe=False)
    assert "点开直达 1 条 B 级观察参考" in obs_cards
    assert "团员们大声嘲讽。" in obs_cards

    # 7. 细粒度纯爱分与动态精准徽章：仅题材压抑/追夫火葬场提示 + 非暧昧哥哥/导师监控 → 90+ 绿灯，绝不误挂「含走光或微毒」！
    taste_only_rep = AuditReport(
        work_title="纯爱高避雷追夫书",
        verdict="YELLOW",
        verdict_badge="🟡 谨慎入坑（含走光福利或微毒）",
        radar_counts={"S": 0, "A": 1, "B": 0},
        a_hits=[
            RuleHit(
                rule_id="A05_LATE_POLARIZATION_RISK",
                severity="A",
                spoiler_free_tag="追夫火葬场题材，前期压抑较长",
                source_track="track2_web",
                chapter_or_ref="百度贴吧",
                detail_summary="前期压抑较长，但结局大团圆无配平，女主无实质越界雷。",
            )
        ],
        watchlist_pairs=[
            {"female_char": "奈尔", "role_tier": "core_heroine", "non_mc_partners": "吉登（哥哥，非暧昧）", "reason": "兄妹"},
            {"female_char": "西恩", "role_tier": "core_heroine", "non_mc_partners": "盖尔（导师关系，非暧昧）", "reason": "导师"},
        ],
    )
    taste_m = analyze_report_visuals(taste_only_rep)
    assert taste_m.safety_score is not None and taste_m.safety_score >= 92
    assert taste_m.verdict_tone == "safe"
    taste_hero = build_hero_overview_html(taste_only_rep, taste_m, spoiler_safe=False)
    assert "纯爱无雷（仅题材压抑/口味提示）" in taste_hero
    assert "含走光" not in taste_hero

    # 对比真实一档走光 A01（88分）与真实双标 A02（86分）以及三档 S02（<=34分），拉开清晰分档！
    a01_rep = AuditReport(
        work_title="轻度走光书",
        verdict="YELLOW",
        verdict_badge="🟡 谨慎入坑",
        a_hits=[RuleHit(rule_id="A01_PEEPING_GROPING_FANSERVICE", severity="A", spoiler_free_tag="一档·被动走光", source_track="track1_text", detail_summary="路人意外看到走光")],
    )
    a01_m = analyze_report_visuals(a01_rep)
    assert a01_m.safety_score == 88
    assert "一档走光" in build_hero_overview_html(a01_rep, a01_m, spoiler_safe=False)
    assert a01_m.safety_score < taste_m.safety_score
