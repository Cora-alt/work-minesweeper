"""规则裁决引擎、跨卷账本、防剧透渲染与 SQLite 贴吧种子库单元测试。"""

from __future__ import annotations

from pathlib import Path

from minesweeper.config import load_settings
from minesweeper.engine.judge import RuleJudge
from minesweeper.models import (
    AtomicFact,
    AuthorReputationSummary,
    CharacterLedger,
    CharacterRecord,
    CharacterUpdate,
    ChunkExtractionOutput,
    WebAuditResult,
    WebEvidenceItem,
)
from minesweeper.report.renderer import render_markdown_report
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager
from minesweeper.track1_text.ledger import LedgerManager
from minesweeper.track2_web.decoder import annotate_slang_hints


def test_tieba_slang_decoder_hints() -> None:
    settings = load_settings(rules_path=Path("config/presets/strict_harem.yaml"))
    sample = "漫画第四卷体育老师勒🩲、摸🐻、摸辟谷还露内酷，真搞牛，另一部女主是圆角女和神侍女孩，男主🐢"
    hints = annotate_slang_hints(sample, settings.rules)
    joined = "\n".join(hints)
    assert "内裤" in joined
    assert "摸胸" in joined
    assert "摸屁股" in joined
    assert "拉扯勒紧内裤" in joined
    assert "援交" in joined
    assert "神待" in joined or "换取住宿" in joined
    assert "龟男" in joined or "软弱窝囊" in joined


def test_sqlite_seed_import_and_alias_lookup(tmp_path: Path) -> None:
    settings = load_settings()
    db = DatabaseManager(tmp_path / "test.db", settings.schema_path)
    repo = BlacklistRepository(db)

    seed_path = settings.project_root / "data" / "imports" / "tieba_p10554325013_seed.json"
    res1 = repo.import_seed_json(seed_path)
    assert res1["skipped"] is False
    assert res1["imported"] == 16

    # 幂等去重
    res2 = repo.import_seed_json(seed_path)
    assert res2["skipped"] is True

    # 别名与书名秒命中
    hit1 = repo.lookup_work_blacklist("装刀凯 第二季")
    assert hit1 is not None
    assert hit1["entries"][0]["severity"] == "S"

    hit2 = repo.lookup_work_blacklist("剃须")
    assert hit2 is not None
    assert hit2["work"]["canonical_title"] == "剃须。然后捡到女高中生。"

    hit3 = repo.lookup_work_blacklist("有你的小镇")
    assert hit3 is not None
    assert hit3["entries"][0]["severity"] == "S"


def test_judge_non_human_male_and_out_of_band_kill() -> None:
    """校准案例 2：《怪怪守护神》非人式神擦边 + X 场外背刺 → 必判 S 级 RED。"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    web_res = WebAuditResult(
        work_title="怪怪守护神",
        author_name="浜田よしかづ",
        author_reputation=AuthorReputationSummary(
            author_name="浜田よしかづ",
            risk_level="S",
            has_out_of_band_backstab=True,
            platforms=["X (Twitter)"],
            spoiler_free_note="作者在 X 上画出后宫与他人越界剧情，引发近一年口碑大反转。",
            detailed_evidence="作者在 X 账号发布了青梅竹马等后宫角色与其他角色的场外越界创作。",
        ),
        findings=[
            WebEvidenceItem(
                rule_id="S02_NON_MC_INTIMACY",
                severity="S",
                media_scope="manga",
                spoiler_free_tag="非男主亲密/身体越界",
                decoded_summary="青梅竹马未婚妻与雄性式神发生共浴/亲密擦边，虽卡青年漫分级未画实质插入但已越界。",
                verification_status="verified",
                is_recent_reversal=True,
            )
        ],
        timeline_reversal_detected=True,
    )
    report = judge.judge(work_title="怪怪守护神", web_result=web_res)
    assert report.verdict == "RED"
    assert len(report.s_hits) >= 2
    assert any(h.rule_id == "S08_OUT_OF_BAND_BACKSTAB" for h in report.s_hits)


def test_judge_bamboo_precision_no_false_positive_and_no_spoiler_top() -> None:
    """校准案例 5：纯配角背景 B 级隔离、候选女主男配纠缠 A 级追踪、误认匿名对象实为男主 A 级不误杀，且顶层零剧透。"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    ledger_mgr = LedgerManager(work_title="测试样本作品")

    chunk_out = ChunkExtractionOutput(
        atomic_facts=[
            AtomicFact(
                female_char="纯配角甲",
                non_mc_entity="反派乙",
                female_role_hint="side_female",
                category="side_char_dark_past",
                action_or_attitude="纯配角曾被反派欺压，已被男主果断清算，不进后宫。",
                chapter="第10章",
                evidence_quote="反派乙被男主当场彻底清算。",
            ),
            AtomicFact(
                female_char="候选女主丙",
                non_mc_entity="帅哥男配丁",
                female_role_hint="candidate_harem",
                category="candidate_entanglement",
                action_or_attitude="候选女主与具名帅哥男配频繁私下互动、界限模糊。",
                chapter="第18章",
                evidence_quote="两人单独留在办公室谈心许久。",
            ),
            AtomicFact(
                female_char="核心女主戊",
                non_mc_entity="匿名管理员",
                female_role_hint="core_heroine",
                category="misidentified_chat",
                action_or_attitude="误以为匿名管理员是陌生网友而发送私密照，实际该账号就是男主本人。",
                chapter="第25章",
                evidence_quote="屏幕另一端的管理员正是男主自己。",
                actual_target_is_mc=True,
            ),
        ],
        character_updates=[
            CharacterUpdate(name="纯配角甲", role_tier="side_female"),
            CharacterUpdate(
                name="候选女主丙",
                role_tier="candidate_harem",
                close_non_mc_partner="帅哥男配丁",
                watchlist_reason="长期密切互动需跨卷追踪",
            ),
            CharacterUpdate(name="核心女主戊", role_tier="core_heroine"),
        ],
        protagonist_tone_notes=["男主行动力极强，面对反派果断清算不憋屈。"],
    )

    facts = ledger_mgr.apply_chunk_output(0, "第1章~第34章", chunk_out, 0)
    report = judge.judge(
        work_title="测试样本作品",
        atomic_facts=facts,
        ledger=ledger_mgr.ledger,
        watchlist_pairs=ledger_mgr.get_watchlist_pairs(),
    )

    # 必须判 YELLOW（A/B 级预警），绝不误杀 RED！
    assert report.verdict == "YELLOW"
    assert len(report.s_hits) == 0
    assert len(report.a_hits) == 2
    assert len(report.b_hits) == 1
    assert report.b_hits[0].rule_id == "B01_SIDE_CHAR_DARK_PAST"
    a04_hit = next(h for h in report.a_hits if h.rule_id == "A04_MISIDENTIFIED_LEWD_CHAT")
    assert "男主本人" in a04_hit.extra_note
    assert len(report.watchlist_pairs) == 1

    # 防剧透严格断言：在第一个 <details> 之前的顶层可见区，绝不泄露任何具体角色名或原文摘录！
    md = render_markdown_report(report)
    top_visible = md.split("<details>", 1)[0]
    for secret_name in ("纯配角甲", "候选女主丙", "帅哥男配丁", "核心女主戊", "匿名管理员"):
        assert secret_name not in top_visible, f"顶层防剧透区意外泄露了角色名: {secret_name}"
    assert "屏幕另一端的管理员" not in top_visible
    # 而折叠区内必须包含完整取证
    folded_section = md.split("<details>", 1)[1]
    assert "候选女主丙" in folded_section
    assert "核心女主戊" in folded_section


def test_retroactive_tier_upgrade_reclassifies_past_fact() -> None:
    """跨卷慢毒防漏杀：第1卷标为纯配角、第5卷升格为核心女主后，历史越界自动从 B 级升回 S 级。"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    ledger_mgr = LedgerManager(work_title="慢毒测试")

    out1 = ChunkExtractionOutput(
        atomic_facts=[
            AtomicFact(
                female_char="前期路人女",
                non_mc_entity="黄毛男配",
                female_role_hint="side_female",
                category="intimacy_boundary",
                action_or_attitude="与黄毛男配留宿共处一室并接吻。",
                chapter="第3章",
            )
        ],
        character_updates=[CharacterUpdate(name="前期路人女", role_tier="side_female")],
    )
    f1 = ledger_mgr.apply_chunk_output(0, "第1~5章", out1, 0)

    # 后期升格为核心女主
    out2 = ChunkExtractionOutput(
        atomic_facts=[],
        character_updates=[CharacterUpdate(name="前期路人女", role_tier="core_heroine")],
    )
    ledger_mgr.apply_chunk_output(1, "第40~50章", out2, len(f1))

    assert len(ledger_mgr.ledger.retroactive_upgrades) == 1
    report = judge.judge(work_title="慢毒测试", atomic_facts=f1, ledger=ledger_mgr.ledger)
    assert report.verdict == "RED"
    assert len(report.s_hits) == 1
    assert report.s_hits[0].rule_id == "S02_NON_MC_INTIMACY"


def test_mc_self_interaction_and_female_friend_filtered_out() -> None:
    """防误报回归：女主拥抱男主本人、与女性闺蜜相处、独处换衣绝不误判为雷点。"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    ledger_mgr = LedgerManager(work_title="防误报测试")

    out = ChunkExtractionOutput(
        atomic_facts=[
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="男主小明",
                entity_species_gender="mc",
                female_role_hint="core_heroine",
                category="intimacy_boundary",
                action_or_attitude="女主冲上去抱住男主小明保护他。",
                chapter="第18章",
            ),
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="闺蜜小红",
                entity_species_gender="female_human",
                female_role_hint="core_heroine",
                category="candidate_entanglement",
                action_or_attitude="女主和闺蜜小红合租。",
                chapter="第17章",
            ),
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="无",
                female_role_hint="core_heroine",
                category="visual_body_boundary",
                action_or_attitude="女主独自在更衣室换衣服。",
                chapter="第11章",
            ),
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="无",
                female_role_hint="core_heroine",
                category="intimacy_boundary",
                action_or_attitude="女主与男主在宾馆接吻同床共枕。",
                chapter="第21章",
            ),
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="无",
                female_role_hint="core_heroine",
                category="ex_or_substitute",
                action_or_attitude="女主在日记里思念男主，保留男主送的戒指。",
                chapter="特典",
            ),
            AtomicFact(
                female_char="女主甲",
                non_mc_entity="女主乙",
                entity_species_gender="female_human",
                female_role_hint="core_heroine",
                category="intimacy_boundary",
                action_or_attitude="两位后宫女主互相拥抱贴贴给男主看。",
                chapter="第36章",
            ),
        ],
        character_updates=[
            CharacterUpdate(name="男主小明", role_tier="mc", entity_species_gender="mc"),
            CharacterUpdate(name="闺蜜小红", role_tier="side_female", entity_species_gender="female_human"),
            CharacterUpdate(name="女主甲", role_tier="core_heroine", entity_species_gender="female_human"),
            CharacterUpdate(name="女主乙", role_tier="core_heroine", entity_species_gender="female_human"),
        ],
    )
    facts = ledger_mgr.apply_chunk_output(0, "第11~18章", out, 0)
    report = judge.judge(work_title="防误报测试", atomic_facts=facts, ledger=ledger_mgr.ledger)
    assert report.verdict == "GREEN"
    assert len(report.s_hits) == 0
    assert len(report.a_hits) == 0


def test_coercion_slap_back_and_split_counter_reconciled_to_b02() -> None:
    """要挟未遂被女主一巴掌打回去叫滚，或同章/跨块拆成 S04+B02 被男主反杀破局，绝不误判 S 级！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. 女主一巴掌打过去叫他滚（即使反派口头威胁要求脱衣，但未实际发生且当场被扇巴掌拒绝）
    slap_fact = AtomicFact(
        female_char="女主甲",
        non_mc_entity="反派学长",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="反派学长拿把柄威胁女主脱衣并逼迫交往，女主当场一巴掌打过去叫他滚。",
        event_outcome="女主一巴掌甩过去严词冷拒，反派灰溜溜离开，未遂。",
        chapter="第3章",
        chunk_index=0,
    )
    rep_slap = judge.judge(work_title="甩巴掌反杀测试", atomic_facts=[slap_fact])
    assert rep_slap.verdict == "GREEN"
    assert len(rep_slap.s_hits) == 0
    assert len(rep_slap.b_hits) == 1
    assert rep_slap.b_hits[0].rule_id == "B02_REJECTED_OR_COUNTERED_HARASS"
    assert "【最终结果】" in rep_slap.b_hits[0].detail_summary

    # 2. 《青梅竹马找我做恋爱咨询》真实拆条场景：同块拆出 S04(没写结局) + B02(男主反杀删照)
    f_threat = AtomicFact(
        female_char="雏形栞",
        non_mc_entity="西村",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="西村以偷拍到的照片为把柄要挟雏形，提出一打席决胜负，若雏形输则要与其交往。",
        chapter="序章 Part 3/3",
        chunk_index=3,
        evidence_quote="『向老师揭发也可以，不揭发也可以。全都由我的心情决定』西村把手机屏幕给她看。",
    )
    f_counter = AtomicFact(
        female_char="雏形栞",
        non_mc_entity="西村（棒球部前辈）",
        female_role_hint="core_heroine",
        category="harass_countered",
        suggested_rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
        action_or_attitude="男主主动提出一打席决胜负并安全打获胜，勾销全部条件，西村删除照片，零憋屈反杀。",
        mc_countered_cleanly=True,
        chapter="序章 Part 3/3",
        chunk_index=3,
    )
    rep_split = judge.judge(work_title="恋爱咨询回归", atomic_facts=[f_threat, f_counter])
    assert rep_split.verdict == "GREEN"
    assert len(rep_split.s_hits) == 0
    assert len(rep_split.b_hits) == 1
    assert rep_split.b_hits[0].rule_id == "B02_REJECTED_OR_COUNTERED_HARASS"
    assert "西村把手机屏幕给她看" in rep_split.b_hits[0].evidence_quote

    # 3. 跨块悬念反杀：Chunk 2 末尾放狠话要挟，Chunk 3 开头男主破局反杀
    f_c2 = AtomicFact(
        female_char="女主乙",
        non_mc_entity="反派贵族",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="反派贵族拿家族债务威胁女主若不答应婚约就搞垮她家。",
        event_outcome="本块结尾悬念待续",
        chapter="第12章",
        chunk_index=2,
    )
    f_c3 = AtomicFact(
        female_char="女主乙",
        non_mc_entity="反派贵族",
        female_role_hint="core_heroine",
        category="harass_countered",
        suggested_rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
        action_or_attitude="男主次日当众揭穿债务骗局并反杀反派贵族，彻底化解威胁。",
        mc_countered_cleanly=True,
        chapter="第13章",
        chunk_index=3,
    )
    rep_cross = judge.judge(work_title="跨块反杀测试", atomic_facts=[f_c2, f_c3])
    assert rep_cross.verdict == "GREEN"
    assert len(rep_cross.s_hits) == 0
    assert len(rep_cross.b_hits) == 1


def test_real_coercion_violation_or_submission_remains_s_even_if_later_countered() -> None:
    """安全底线回归：若已实际发生肢体摸胸/脱衣或女方被迫屈服履约，哪怕事后男主反杀也必须维持 S 级！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # Subcase A: 反派实际摸胸得手后才被男主打跑
    f_groped = AtomicFact(
        female_char="女主丙",
        non_mc_entity="反派老师",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="反派老师以成绩把柄要挟并在办公室强行摸胸，随后男主冲进来将反派打跑。",
        mc_countered_cleanly=True,
        chapter="第20章",
        chunk_index=4,
    )
    rep_a = judge.judge(work_title="真实越界测试", atomic_facts=[f_groped])
    assert rep_a.verdict == "RED"
    assert len(rep_a.s_hits) == 1
    assert rep_a.s_hits[0].rule_id == "S04_COERCION_MOLESTATION"

    # Subcase B: 女方因把柄被迫屈服答应私下赴约（即使后一块有 B02）
    f_submit = AtomicFact(
        female_char="女主丁",
        non_mc_entity="黄毛学长",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="女主因把柄被迫屈服答应隐瞒男主单独赴约。",
        chapter="第25章",
        chunk_index=5,
    )
    f_later = AtomicFact(
        female_char="女主丁",
        non_mc_entity="黄毛学长",
        female_role_hint="core_heroine",
        category="harass_countered",
        action_or_attitude="后续男主赶到现场解围。",
        mc_countered_cleanly=True,
        chapter="第26章",
        chunk_index=6,
    )
    rep_b = judge.judge(work_title="被迫屈服测试", atomic_facts=[f_submit, f_later])
    assert rep_b.verdict == "RED"
    assert len(rep_b.s_hits) == 1


def test_mc_masked_identity_reconciled_to_a04_not_s07_takeover() -> None:
    """男主匿名网友/超能力马甲剧情：绝不误标成陌生人或男主接盘，仅标 A04 提示初期并非非男主不可；真实前男友 S07 仍铁面保底！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. 前文已确认匿名推特账号实为男主本人；后文女主回忆“那个拥有超能力的混蛋”上传推特视频 -> 自动纠偏为 A04（绝非 S07 接盘）
    f_early = AtomicFact(
        female_char="韩熙珍",
        non_mc_entity="无",
        female_role_hint="core_heroine",
        category="misidentified_chat",
        suggested_rule_id="A04_MISIDENTIFIED_LEWD_CHAT",
        action_or_attitude="韩熙珍误以为匿名推特网友是陌生人，按其指令自慰并发送私密照；实际对象为男主本人。",
        actual_target_is_mc=True,
        chapter="第125章",
        chunk_index=18,
    )
    f_recall = AtomicFact(
        female_char="韩熙珍",
        non_mc_entity="那个混蛋（拥有超能力的男性）",
        female_role_hint="core_heroine",
        category="promiscuous_past",
        suggested_rule_id="S07_PROMISCUOUS_PAST_TAKEOVER",
        action_or_attitude="韩熙珍回忆过去被一个拥有超能力的男性强迫发生性关系，并拍摄自慰视频和裸照上传到推特。",
        chapter="第337章",
        chunk_index=51,
    )
    # 同时夹杂一条 AI 误塞入 A04 的纯男主正常互动（明确“非雷点”）-> 应被过滤
    f_fluff = AtomicFact(
        female_char="尹惠允",
        non_mc_entity="无",
        female_role_hint="core_heroine",
        category="misidentified_chat",
        suggested_rule_id="A04_MISIDENTIFIED_LEWD_CHAT",
        action_or_attitude="尹惠允在便利店买东西被男主核对身份证，此为男主本人与女主的正常互动，非雷点。",
        actual_target_is_mc=True,
        chapter="第67章",
        chunk_index=9,
    )
    rep = judge.judge(work_title="男主马甲防接盘测试", atomic_facts=[f_early, f_recall, f_fluff])
    assert rep.verdict == "YELLOW"
    assert len(rep.s_hits) == 0
    assert len(rep.a_hits) == 2
    for ah in rep.a_hits:
        assert ah.rule_id == "A04_MISIDENTIFIED_LEWD_CHAT"
        assert "实为男主" in ah.spoiler_free_tag
        assert "非接盘" in ah.spoiler_free_tag
        assert "非男主不可" in ah.spoiler_free_tag
        assert ah.non_mc_entity == "无（实为男主匿名马甲）"
        assert "绝非男主接盘" in ah.extra_note

    # 2. 安全底线：若后续 S07 涉及真实第三方（前男友），哪怕同女主有 A04 也绝不撤销 S07！
    f_real_ex = AtomicFact(
        female_char="韩熙珍",
        non_mc_entity="前男友",
        female_role_hint="core_heroine",
        category="promiscuous_past",
        suggested_rule_id="S07_PROMISCUOUS_PAST_TAKEOVER",
        action_or_attitude="韩熙珍坦白大学时曾和前男友同居发生过关系。",
        chapter="第350章",
        chunk_index=53,
    )
    rep_real = judge.judge(work_title="真实前男友保底测试", atomic_facts=[f_early, f_real_ex])
    assert rep_real.verdict == "RED"
    assert len(rep_real.s_hits) == 1
    assert rep_real.s_hits[0].rule_id == "S07_PROMISCUOUS_PAST_TAKEOVER"


def test_public_livestream_exhibitionism_caught_as_s02_even_when_entity_empty() -> None:
    """公开成人直播露出/自慰向观众展示接受打赏，哪怕 AI 把 non_mc_entity 填成'无'，也绝不能放行！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    f_live = AtomicFact(
        female_char="韩熙珍",
        non_mc_entity="无",
        female_role_hint="core_heroine",
        category="visual_body_boundary",
        suggested_rule_id="A01_PEEPING_GROPING_FANSERVICE",
        action_or_attitude="韩熙珍在成人直播中脱衣、自慰，向观众展示胸部、私处，并接受打赏进行性表演。",
        chapter="第83章",
        chunk_index=12,
    )
    f_private_mc = AtomicFact(
        female_char="韩熙珍",
        non_mc_entity="无",
        female_role_hint="core_heroine",
        category="visual_body_boundary",
        action_or_attitude="韩熙珍与男主进行电话性爱和视频通话，发送私密照片给男主本人，属于对男主的正常亲密互动。",
        chapter="第336章",
        chunk_index=51,
    )
    rep = judge.judge(work_title="公开直播露出测试", atomic_facts=[f_live, f_private_mc])
    assert rep.verdict == "RED"
    assert len(rep.s_hits) == 1
    assert rep.s_hits[0].rule_id == "S02_NON_MC_INTIMACY"
    assert rep.s_hits[0].non_mc_entity == "直播间观众 / 公开网友"
    assert "公开直播露出" in rep.s_hits[0].spoiler_free_tag
    assert len(rep.a_hits) == 0


def test_harem_mc_non_monogamy_not_s_and_heroine_non_mc_sex_always_s() -> None:
    """后宫向预设下男主不专一/开后宫绝不打 S 级；确定为女主但有非男主实质性行为无条件打 S 级！"""
    settings = load_settings(rules_path=Path("config/presets/strict_harem.yaml"))
    assert settings.rules.user_profile.allow_mc_harem_intimacy is True
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. Track 1: 男主开后宫不专一 → 放行，不打 S 级
    f_harem = AtomicFact(
        female_char="无",
        non_mc_entity="无",
        category="mc_collapse",
        suggested_rule_id="S06_MC_SIMP_OR_GIVE_AWAY",
        action_or_attitude="本作为后宫向作品，男主不专一，同时与多位女主交往开后宫。",
        chapter="第10章",
    )
    rep_harem = judge.judge(work_title="后宫向放行测试", atomic_facts=[f_harem])
    assert rep_harem.verdict == "GREEN"
    assert len(rep_harem.s_hits) == 0

    # 2. Track 2: 网评只说“男主不专一/多女主”不打 S 级；IF 线未配平降为 A05；但女主跟男社员做菜无条件 S 级！
    from minesweeper.models import WebAuditResult, WebEvidenceItem

    web_res = WebAuditResult(
        work_title="后宫网评测试",
        raw_snippet_count=10,
        findings=[
            WebEvidenceItem(
                rule_id="S01_NTR_CHEATING",
                severity="S",
                spoiler_free_tag="男主不专一多女主",
                decoded_summary="男主不专一，与多位女角发展后宫向关系，非单一纯爱。",
                verification_status="verified",
            ),
            WebEvidenceItem(
                rule_id="S09_BAIT_BOYFRIEND_OR_END_PAIRING",
                severity="S",
                spoiler_free_tag="走 IF 线分支",
                decoded_summary="正篇单线结局，其余女角以 IF 线各自收束，未见把败犬硬塞给路人男配平。",
                verification_status="verified",
            ),
        ],
    )
    rep_web_ok = judge.judge(work_title="后宫网评测试", web_result=web_res)
    assert rep_web_ok.verdict == "GREEN"
    assert "纯爱无雷" in rep_web_ok.verdict_badge
    assert len(rep_web_ok.s_hits) == 0
    assert len(rep_web_ok.a_hits) == 1
    assert rep_web_ok.a_hits[0].rule_id == "A05_LATE_POLARIZATION_RISK"

    # 3. 确定为女主但是有非男主实质性行为（即便 AI 误标成 A01）→ 无条件强制升格 S 级！
    f_sex_downgraded = AtomicFact(
        female_char="社长女主",
        non_mc_entity="男社员",
        female_role_hint="core_heroine",
        category="visual_body_boundary",
        suggested_rule_id="A01_PEEPING_GROPING_FANSERVICE",
        action_or_attitude="核心女主社长为了巩固地位与男社员开房发生性关系。",
        chapter="第17话",
    )
    rep_sex = judge.judge(work_title="女主非男主性爱必S测试", atomic_facts=[f_sex_downgraded])
    assert rep_sex.verdict == "RED"
    assert len(rep_sex.s_hits) == 1
    assert rep_sex.s_hits[0].rule_id == "S02_NON_MC_INTIMACY"


def test_combat_injury_filtered_and_female_on_female_downgraded_except_femboy() -> None:
    """纯奇幻战斗贯穿伤（鱼叉贯穿等）不判雷；同为女性高跟鞋踩胸降级为 A 级同性提示；若是伪娘/生理男性仍保持 S 级！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. 鱼叉贯穿纯战斗重伤 → 彻底过滤，0 S / 0 A
    f_harpoon = AtomicFact(
        female_char="莎朗",
        non_mc_entity="溺亡女巫",
        entity_species_gender="non_human_male",
        female_role_hint="core_heroine",
        category="abduction_harass",
        suggested_rule_id="S05_ABDUCTION_TRAIN_HARASS",
        action_or_attitude="溺亡女巫用鱼叉贯穿莎朗身躯，造成胸腹贯穿伤，莎朗濒死。",
        chapter="第234章",
    )
    rep_combat = judge.judge(work_title="战斗重伤过滤测试", atomic_facts=[f_harpoon])
    assert rep_combat.verdict == "GREEN"
    assert len(rep_combat.s_hits) == 0
    assert len(rep_combat.a_hits) == 0

    # 2. 同为女性（female_human）高跟鞋踩胸舔唇 → 降级为 A 级女女/百合向提示，不判 S 级
    f_female_heel = AtomicFact(
        female_char="莎朗",
        non_mc_entity="黛拉",
        entity_species_gender="female_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="黛拉以高跟鞋反复踩踏莎朗胸脯，感受鞋底传来的乳房触感并舔唇，将手指探入其口中。",
        chapter="第156章",
    )
    rep_yuri = judge.judge(work_title="女女降级测试", atomic_facts=[f_female_heel])
    assert rep_yuri.verdict == "YELLOW"
    assert len(rep_yuri.s_hits) == 0
    assert len(rep_yuri.a_hits) == 1
    assert "同性，非男性越界" in rep_yuri.a_hits[0].spoiler_free_tag

    # 3. 如果穿高跟鞋的是伪娘（生理男性）→ 绝不降级，依然保持 S 级！
    f_femboy_heel = AtomicFact(
        female_char="莎朗",
        non_mc_entity="黛拉（伪娘）",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="伪娘黛拉以高跟鞋反复踩踏莎朗胸脯并舔唇羞辱。",
        chapter="第156章",
    )
    rep_femboy = judge.judge(work_title="伪娘保底S测试", atomic_facts=[f_femboy_heel])
    assert rep_femboy.verdict == "RED"
    assert len(rep_femboy.s_hits) == 1
    assert rep_femboy.s_hits[0].rule_id == "S04_COERCION_MOLESTATION"


def test_fantasy_villain_verbal_trash_talk_not_s_while_real_tearing_stays_s() -> None:
    """奇幻/打斗小说防误杀：男性反派纯口头放狠话恐吓（零实质身体越界、零屈服）归 B02 不判 S；一旦真正撕扯裙摆/动手仍保底 S！"""
    settings = load_settings()
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. 男性反派战前放狠话嘴炮（声称要轮奸/逼迫卖淫，但未实施实际身体猥亵）→ B02，0 S！
    f_trash_talk = AtomicFact(
        female_char="圣女甲",
        non_mc_entity="反派伯爵",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="反派伯爵在战前对圣女甲进行言语威胁，声称要活抓后逼迫卖淫和轮奸，但未实施实际身体猥亵。",
        chapter="第42章",
    )
    f_unexecuted_threat = AtomicFact(
        female_char="圣女甲",
        non_mc_entity="反派伯爵",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="abduction_harass",
        suggested_rule_id="S05_ABDUCTION_TRAIN_HARASS",
        action_or_attitude="反派手下包围并口头恐吓，遭受死亡威胁和轮奸恐吓，属于绑架凌辱未遂。",
        chapter="第43章",
        is_no_penetration_borderline=True,  # 模拟 LLM 误将“未遂”当作无插入擦边打标
    )
    f_female_villain_talk = AtomicFact(
        female_char="圣女甲",
        non_mc_entity="女反派艾雅（女）",
        entity_species_gender="female_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="女反派艾雅对圣女甲言语威胁，声称要活挖子宫、逼迫卖淫。",
        chapter="第43章",
    )
    rep_talk = judge.judge(
        work_title="奇幻反派嘴炮测试",
        atomic_facts=[f_trash_talk, f_unexecuted_threat, f_female_villain_talk],
    )
    assert rep_talk.verdict == "GREEN"
    assert len(rep_talk.s_hits) == 0
    assert len(rep_talk.a_hits) == 0
    assert len(rep_talk.b_hits) == 2
    assert all(b.rule_id == "B02_REJECTED_OR_COUNTERED_HARASS" for b in rep_talk.b_hits)

    # 2. 一旦反派真正动手撕扯裙摆 → 依然铁面保底 S04！
    f_tear = AtomicFact(
        female_char="圣女甲",
        non_mc_entity="反派伯爵",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="反派伯爵将圣女甲按倒并撕扯其裙摆，同时威胁轮奸。",
        chapter="第44章",
        is_no_penetration_borderline=True,
    )
    rep_real = judge.judge(work_title="实质撕扯裙摆测试", atomic_facts=[f_tear])
    assert rep_real.verdict == "RED"
    assert len(rep_real.s_hits) == 1
    assert rep_real.s_hits[0].rule_id == "S04_COERCION_MOLESTATION"


def test_honeytrap_fake_oral_and_classroom_public_exhibition_are_s_while_mc_femdom_play_is_not_s10() -> None:
    """图一美人计诱脱裤+嘴唇逼近非男主肉棒铁打 S02；上课时/当着全班做爱露出抓 S02；图二私下掀裙给男主看情趣不误判 S10/女女百合！"""
    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    ledger = CharacterLedger(
        work_title="校园测试",
        characters={
            "岛牧涉": CharacterRecord(canonical_name="岛牧涉", role_tier="mc", entity_species_gender="mc"),
            "日高玲奈": CharacterRecord(
                canonical_name="日高玲奈", role_tier="core_heroine", entity_species_gender="female_human", aliases=["玲奈"]
            ),
            "苫前杏实": CharacterRecord(
                canonical_name="苫前杏实", role_tier="candidate_harem", entity_species_gender="female_human", aliases=["杏实"]
            ),
            "置户美森": CharacterRecord(
                canonical_name="置户美森", role_tier="candidate_harem", entity_species_gender="female_human", aliases=["美森"]
            ),
            # 模拟 LLM 写脏账本把两个男生错标成 female_human，也不得放跑美人计假装口交！
            "天卖同学、标津同学": CharacterRecord(
                canonical_name="天卖同学、标津同学", role_tier="named_male_rival", entity_species_gender="female_human"
            ),
        },
    )

    # 1. 图一场景：即便 LLM 错归 harass_countered 且把两个男生名填进 female_char，诱脱裤+嘴唇靠近肉棒假装口交也必须顶格 S02！
    f_honeytrap = AtomicFact(
        female_char="天卖同学、标津同学",
        non_mc_entity="天卖同学、标津同学",
        entity_species_gender="male_human",
        female_role_hint="candidate_harem",
        category="harass_countered",
        suggested_rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
        action_or_attitude="天卖和标津两名男生在女厕所被玲奈和杏实诱导脱裤，玲奈和杏实假装要口交，实则由美森拍照要挟。",
        event_outcome="玲奈和杏实以拍照要挟成功（照片虽删但口头威胁保留），天卖和标津被吓退，未发生实质身体越界。",
        evidence_quote="玲奈同学和杏实同学的嘴唇靠近了肉棒。她们像接吻一样撅起嘴唇。",
        chapter="17.杏实",
    )
    rep_ht = judge.judge(work_title="美人计假装口交测试", atomic_facts=[f_honeytrap], ledger=ledger)
    assert rep_ht.verdict == "RED"
    assert len(rep_ht.s_hits) == 1
    assert len(rep_ht.b_hits) == 0
    assert rep_ht.s_hits[0].rule_id == "S02_NON_MC_INTIMACY"
    assert "日高玲奈" in rep_ht.s_hits[0].female_char and "苫前杏实" in rep_ht.s_hits[0].female_char

    # 2. 图二场景：美森掀裙给男主看、女主逆推玩弄男主（无非男主男性在场）→ 绝不误判 S10 偏爱非男主，也不误标 A05 女女百合！
    f_mc_play_1 = AtomicFact(
        female_char="置户美森",
        non_mc_entity="无",
        entity_species_gender="female_human",
        female_role_hint="candidate_harem",
        category="favoritism_double_standard",
        suggested_rule_id="S10_DOUBLE_STANDARD_FAVORITISM",
        action_or_attitude="美森在玲奈命令下主动掀起裙子向男主展示橙色内裤，随后玲奈与杏实按住男主脱裤玩弄并拍照要挟。此为女主对男主主动露出，非对非男主越界。",
        event_outcome="三人拍下男主裸露照后离开。",
        chapter="1.契机",
    )
    f_mc_play_2 = AtomicFact(
        female_char="日高玲奈",
        non_mc_entity="无",
        entity_species_gender="female_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="玲奈与杏实按住男主脱其裤子玩弄其生殖器，命令美森掀裙露内裤供男主观看，构成对男主的强制猥亵。",
        chapter="1.契机",
    )
    rep_play = judge.judge(work_title="女S逆推男主情趣测试", atomic_facts=[f_mc_play_1, f_mc_play_2], ledger=ledger)
    assert rep_play.verdict == "GREEN"
    assert len(rep_play.s_hits) == 0
    assert len(rep_play.a_hits) == 0

    # 3. 公众露出场景：班会前/上课时当着全班面公开手淫颜射或口交吞精（即便对象是男主、non_mc_entity='无'）→ 必须抓成 S02 公众露出！
    f_class_public_1 = AtomicFact(
        female_char="日高玲奈",
        non_mc_entity="无",
        entity_species_gender="female_human",
        female_role_hint="core_heroine",
        category="coercion_humiliation",
        suggested_rule_id="S04_COERCION_MOLESTATION",
        action_or_attitude="次日班会前，玲奈与杏实再次在教室内按住男主，命令美森脱其裤子并当众手淫至射精，玲奈与杏实亦向男主展示内裤。",
        event_outcome="男主在教室内被强制手淫射精，美森被颜射哭泣，全班无视。",
        evidence_quote="然后，我的小鸡鸡今天也暴露在大家面前。",
        chapter="2.阳痿，好逊",
    )
    f_class_public_2 = AtomicFact(
        female_char="置户美森",
        non_mc_entity="无",
        entity_species_gender="mc",
        female_role_hint="candidate_harem",
        category="intimacy_boundary",
        suggested_rule_id="S02_NON_MC_INTIMACY",
        action_or_attitude="上课时美森被玲奈命令握住男主阴茎撸动，最终用嘴接住男主射出的精液并吞下。",
        chapter="7.换座位",
    )
    rep_pub = judge.judge(
        work_title="教室当众性行为公众露出测试",
        atomic_facts=[f_class_public_1, f_class_public_2],
        ledger=ledger,
    )
    assert rep_pub.verdict == "RED"
    assert len(rep_pub.s_hits) == 2
    assert all(h.rule_id == "S02_NON_MC_INTIMACY" for h in rep_pub.s_hits)
    assert all("公众场合露出" in h.spoiler_free_tag for h in rep_pub.s_hits)
    assert all("全班同学" in h.non_mc_entity for h in rep_pub.s_hits)


def test_non_mc_flirt_seduction_is_s_strict_a02_and_non_sexual_family_divorce_filtered() -> None:
    """女主对非男主调情式诱惑/美人计一律 S02；对人娇对主傲仅抓『对主差+对非男主男撒娇』；原生家庭踩脚/女主暴打男配/无第三者离别/导师传话全放行！"""
    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    # 1. 女主对非男主男性调情式诱惑/美人计套情报（即便被误归 harass_countered 且未碰触）→ 一律顶格 S02！
    f_flirt_bait = AtomicFact(
        female_char="特工女主",
        non_mc_entity="敌方少爷",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="harass_countered",
        suggested_rule_id="B02_REJECTED_OR_COUNTERED_HARASS",
        action_or_attitude="特工女主为套取情报，主动对敌方少爷施展美人计，以调情式诱惑和抛媚眼挑逗对方，最终套话成功后脱身未发生身体接触。",
        chapter="第12章",
    )
    rep_flirt = judge.judge(work_title="美人计调情诱惑测试", atomic_facts=[f_flirt_bait])
    assert rep_flirt.verdict == "RED"
    assert len(rep_flirt.s_hits) == 1
    assert len(rep_flirt.b_hits) == 0
    assert rep_flirt.s_hits[0].rule_id == "S02_NON_MC_INTIMACY"
    assert "调情式诱惑" in rep_flirt.s_hits[0].spoiler_free_tag

    # 2. A02 对人娇对主傲严格校验：过滤女女吃醋/爱慕男主/反向纯爱排他；保留真·对主冷淡且对非男主男性撒娇脸红！
    ledger_wives = CharacterLedger(
        work_title="跨物种妻子测试",
        characters={
            "伯格": CharacterRecord(canonical_name="伯格", role_tier="mc", entity_species_gender="mc"),
            "奈尔": CharacterRecord(
                canonical_name="奈尔",
                role_tier="core_heroine",
                entity_species_gender="female_human",
                close_non_mc_partners=["吉登（哥哥，非暧昧）"],
            ),
            "西恩": CharacterRecord(
                canonical_name="西恩",
                role_tier="core_heroine",
                entity_species_gender="female_human",
                close_non_mc_partners=["盖尔（导师关系，非暧昧）"],
            ),
            "凯拉": CharacterRecord(canonical_name="凯拉", role_tier="side_female", entity_species_gender="female_human"),
            "利亚": CharacterRecord(canonical_name="利亚", role_tier="antagonist", entity_species_gender="female_human"),
            "吉登": CharacterRecord(canonical_name="吉登", role_tier="named_male_rival", entity_species_gender="male_human"),
            "盖尔": CharacterRecord(canonical_name="盖尔", role_tier="named_male_rival", entity_species_gender="male_human"),
        },
    )

    false_facts = [
        # 哥哥餐桌踩脚、骂母亲之死（原生家庭非性苛责）
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="吉登",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="coercion_humiliation",
            suggested_rule_id="S04_COERCION_MOLESTATION",
            action_or_attitude="吉登在餐桌下用鞋跟狠狠踩奈尔的脚，逼迫她继续进食，以母亲之死羞辱她。",
            chapter="第18章",
        ),
        # 女主命士兵暴打吟游诗人砸竖琴（明确非性猥亵）
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="吟游诗人",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="coercion_humiliation",
            suggested_rule_id="S04_COERCION_MOLESTATION",
            action_or_attitude="奈尔命士兵将吟游诗人绑架殴打并砸碎其竖琴，属对非男主男性的暴力胁迫，非性猥亵。",
            chapter="第181章",
        ),
        # 追夫火葬场中无第三者介入，男主以为妻子不想过下去而准备和平离别
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="无",
            entity_species_gender="mc",
            female_role_hint="core_heroine",
            category="mc_collapse",
            suggested_rule_id="S06_MC_SIMP_OR_GIVE_AWAY",
            action_or_attitude="男主偷听到妻子们希望废除一夫多妻制后，内心决定放手让其中一人离开、独自准备离别。",
            chapter="第143章",
        ),
        # 女女吃醋/面对王女客气/反向纯爱排他/爱慕男主日记 → 全都不是 A02 对人娇对主傲
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="凯拉",
            entity_species_gender="female_human",
            female_role_hint="core_heroine",
            category="attitude_double_standard",
            action_or_attitude="奈尔对凯拉（兔人族女性）主动触碰男主表现出强烈嫉妒和敌意，对男主亲近依赖。",
            chapter="第69章",
        ),
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="利亚",
            entity_species_gender="female_human",
            female_role_hint="core_heroine",
            category="attitude_double_standard",
            action_or_attitude="奈尔对王女利亚的挑衅没有反抗显得顺从，与对男主的亲密态度形成对比。",
            chapter="第143章",
        ),
        AtomicFact(
            female_char="早坂茜",
            non_mc_entity="男学生们",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="attitude_double_standard",
            action_or_attitude="早坂茜对男主撒娇倒贴，对其他男学生极度厌恶，属反向双标。",
            chapter="第10话",
        ),
        # 非暧昧导师替圣女向男主传话表达思念 → 不是 A03 男女配暧昧纠缠
        AtomicFact(
            female_char="西恩",
            non_mc_entity="盖尔",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="candidate_entanglement",
            action_or_attitude="盖尔向男主转述圣女一直想念他、为他流泪自责，替圣女辩解。",
            chapter="第113章",
        ),
    ]
    rep_clean = judge.judge(work_title="高避雷纯爱书测试", atomic_facts=false_facts, ledger=ledger_wives)
    assert rep_clean.verdict == "GREEN"
    assert len(rep_clean.s_hits) == 0
    assert len(rep_clean.a_hits) == 0

    # 3. 真正的 A02 对人娇对主傲（对男主冷脸态度差 + 对非男主男性撒娇脸红）→ 依然精准捕获！
    f_real_a02 = AtomicFact(
        female_char="双标女主",
        non_mc_entity="帅哥学长",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="attitude_double_standard",
        action_or_attitude="双标女主平时对男主冷脸嫌弃、态度恶劣，却在帅哥学长面前满脸通红主动撒娇讨好、刻意摆出没有男友的态度。",
        chapter="第6话",
    )
    rep_a02 = judge.judge(work_title="真对人娇对主傲测试", atomic_facts=[f_real_a02])
    assert rep_a02.verdict == "YELLOW"
    assert len(rep_a02.a_hits) == 1
    assert rep_a02.a_hits[0].rule_id == "A02_DOUBLE_STANDARD_TSUNDERE"


def test_b02_only_keeps_real_heroine_harass_counter_and_labels_uncountered_as_frustration() -> None:
    """B02 严格收紧：无关决斗/箭雨/葬礼/前妻挽留/女配追男主被拒全清出；未当场反杀标为「憋屈桥段」；仅女主遭非男主男性骚扰拦阻才标「反杀」！"""
    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    ledger = CharacterLedger(
        work_title="B02精准测试",
        characters={
            "伯格": CharacterRecord(canonical_name="伯格", role_tier="mc", entity_species_gender="mc"),
            "西恩": CharacterRecord(canonical_name="西恩", role_tier="core_heroine", entity_species_gender="female_human"),
            "奈尔": CharacterRecord(canonical_name="奈尔", role_tier="core_heroine", entity_species_gender="female_human"),
            "凯拉": CharacterRecord(canonical_name="凯拉", role_tier="side_female", entity_species_gender="female_human"),
        },
    )

    facts = [
        # 1. 无关剧情（全应清出 B02）
        AtomicFact(
            female_char="凯拉",
            non_mc_entity="伯格",
            entity_species_gender="mc",
            category="harass_countered",
            action_or_attitude="凯拉依偎在男主伯格身上，被伯格推开拒绝。",
            chapter="第72章",
        ),
        AtomicFact(
            female_char="西恩",
            non_mc_entity="无",
            category="harass_countered",
            action_or_attitude="战场遭军队箭雨偷袭，护卫举盾护住圣女，仅战场危机。",
            chapter="第115章",
        ),
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="无",
            category="harass_countered",
            action_or_attitude="奈尔离婚后试图挽留伯格，被伯格冷静推开。",
            chapter="第168章",
        ),
        AtomicFact(
            female_char="西恩",
            non_mc_entity="盖尔",
            entity_species_gender="male_human",
            category="harass_countered",
            action_or_attitude="盖尔仅作为葬礼协助者与西恩正常对话，无任何越界接触，属正常社交，非雷点。",
            chapter="第216章",
        ),
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="迦利亚斯",
            entity_species_gender="male_human",
            category="harass_countered",
            action_or_attitude="精灵剑士拔剑阻止男主带走妻子，与男主真剑决斗被男主打倒。",
            chapter="第58章",
        ),
        # 2. 真正的女主遭非男主男性伸手骚扰被当场拦阻反杀 → 保留为「单方面搭讪已冷拒 / 反杀」
        AtomicFact(
            female_char="西恩",
            non_mc_entity="受伤男子",
            entity_species_gender="male_human",
            category="harass_countered",
            action_or_attitude="受伤男子伸手想触碰圣女，圣女后退，护卫当场举剑警告逼退，未发生实质接触。",
            mc_countered_cleanly=True,
            chapter="第62章",
        ),
        # 3. 遭反派当众辱骂、女主哭跑且男主未当场反杀 → 保留 B02 但必须如实标成「憋屈桥段」，绝不写“零憋屈反杀”！
        AtomicFact(
            female_char="奈尔",
            non_mc_entity="图罗",
            entity_species_gender="male_human",
            category="harass_countered",
            action_or_attitude="图罗下令团员当众辱骂奈尔，奈尔流泪逃回住处，男主未当场反杀。",
            chapter="第90章",
        ),
    ]

    rep = judge.judge(work_title="B02精准测试", atomic_facts=facts, ledger=ledger)
    assert rep.verdict == "GREEN"
    assert len(rep.s_hits) == 0
    assert len(rep.a_hits) == 0
    assert len(rep.b_hits) == 2

    by_ch = {b.chapter_or_ref: b for b in rep.b_hits}
    assert "单方面搭讪已冷拒" in by_ch["第62章"].spoiler_free_tag
    assert "零憋屈" in by_ch["第62章"].extra_note
    assert "憋屈桥段" in by_ch["第90章"].spoiler_free_tag
    assert "未当场反杀" in by_ch["第90章"].spoiler_free_tag
    assert "不标为「零憋屈反杀」" in by_ch["第90章"].extra_note


def test_passerby_chatter_downgrade_clothed_kiss_safe_and_negated_seduction() -> None:
    """覆盖四类精准误判修复：
    1) 路人仅口嗨评价外貌（无走光无接触）→ A01 降一档至 B 级观察（0 雷达风险、0 扣分、不静默隐藏），真走光仍留 A01；
    2) 女主与男主衣着完整接吻被旁人推门撞见（无裸露无性行为）→ 放行安全，若衣衫不整/赤裸/性行为被撞见仍判 S02；
    3) 帮同学捡笔“并无勾引意图”（零身体接触）→ 绝不因否定词命中“勾引”误判 S02 且直接放行，真调情美人计仍判 S02；
    4) 已知对象是男主的正常亲密互动误塞进 misidentified_chat → 自动放行，真匿名网友误认仍保留 A04。
    """
    from minesweeper.report.visuals import analyze_report_visuals, is_pure_love_highlight_hit

    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    ledger = CharacterLedger(work_title="纯爱精准降噪测试")
    ledger.characters["金宇镇"] = CharacterRecord(
        canonical_name="金宇镇",
        role_tier="mc",
        entity_species_gender="mc",
    )
    ledger.characters["徐艺琳"] = CharacterRecord(
        canonical_name="徐艺琳",
        role_tier="core_heroine",
        entity_species_gender="female_human",
    )

    # Part A: 应降档/放行的安全场景组
    safe_and_chatter_facts = [
        # 1. 网吧路人口嗨评价外貌（零走光零接触）→ 应从 A01 降一档至 B 级观察
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="网吧内男性顾客",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="visual_body_boundary",
            suggested_rule_id="A01_PEEPING_GROPING_FANSERVICE",
            action_or_attitude="金宇镇带徐艺琳进入网吧后，周围男性顾客视线集中到徐艺琳身上，并伴随评价外貌和下流窃窃私语（如“快看那脸蛋”“去搭个讪呗”）。",
            event_outcome="仅为被动视觉围观与言语意淫，无实质肢体接触，金宇镇递耳机让她隔绝噪音，未发生进一步越界。",
            evidence_quote="“哇靠，快看那脸蛋。”“去搭个讪呗。”“那种丫头以后肯定当明星吧？”",
            chapter="第16章 网吧",
        ),
        # 2. 空教室与男主衣着完整接吻被学长推门撞见（无身体裸露、无性行为）→ 应放行安全
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="韩江",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="intimacy_boundary",
            suggested_rule_id="S02_NON_MC_INTIMACY",
            action_or_attitude="徐艺琳在空教室与男主金宇镇接吻、被抱上课桌，正进行亲密行为时被韩江推门撞见；徐艺琳用牙齿咬住男主下唇不愿分开。",
            event_outcome="韩江目击两人接吻场面后呆愣，随后离开；徐艺琳未停止亲密动作。",
            evidence_quote="走进教室的韩江学长看着我和徐艺琳露出呆愣表情。徐艺琳却用牙齿咬住我的下唇不愿松开。",
            chapter="第79章 接吻",
        ),
        # 3. 课堂笑着帮后排男生捡笔（“并无勾引意图”，零身体接触）→ 绝不误判 S02 且直接放行
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="后排男生",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="visual_body_boundary",
            suggested_rule_id="A01_PEEPING_GROPING_FANSERVICE",
            action_or_attitude="课堂上徐艺琳笑着捡起滚到脚边的笔递给后排男生，对方瞬间露出坠入爱河的表情；徐艺琳本人并无勾引意图，仅客观吸引。",
            event_outcome="仅递笔互动，无实质身体接触，男生单方面心动。",
            evidence_quote="她笑着捡起笔递给后排男生，对方瞬间露出坠入爱河的表情。",
            chapter="第164章 对话",
        ),
        # 4. 已知对象是男主的正常亲密互动误塞进 misidentified_chat → 自动放行
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="无（实为男主金宇镇本人）",
            entity_species_gender="mc",
            female_role_hint="core_heroine",
            category="misidentified_chat",
            suggested_rule_id="A04_MISIDENTIFIED_LEWD_CHAT",
            action_or_attitude="徐艺琳在酒店主动挽住男主金宇镇胳膊相拥而眠，对象明确是男主本人，属女主×男主正常亲密互动，非越界。",
            event_outcome="正常情侣亲密互动，无第三者介入。",
            actual_target_is_mc=True,
            chapter="第283章",
        ),
        # 5. “误以为要接吻”并非误认人物身份（对方明知是男主）→ 自动放行
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="无（实为男主金宇镇本人）",
            entity_species_gender="mc",
            female_role_hint="core_heroine",
            category="misidentified_chat",
            suggested_rule_id="A04_MISIDENTIFIED_LEWD_CHAT",
            action_or_attitude="金宇镇醉酒凑近脸，她误以为要接吻而闭眼，但男主最终克制推开。该对象实为男主金宇镇本人，非第三者。",
            event_outcome="未发生接吻，事件结束。",
            actual_target_is_mc=True,
            chapter="第262章",
        ),
    ]

    rep = judge.judge(work_title="纯爱精准降噪测试", atomic_facts=safe_and_chatter_facts, ledger=ledger)
    assert rep.verdict == "GREEN"
    assert len(rep.s_hits) == 0
    assert len(rep.a_hits) == 0
    assert len(rep.b_hits) == 1
    chatter_hit = rep.b_hits[0]
    assert chatter_hit.chapter_or_ref == "第16章 网吧"
    assert "路人口嗨" in chatter_hit.spoiler_free_tag
    assert is_pure_love_highlight_hit(chatter_hit) is False
    vis = analyze_report_visuals(rep)
    assert vis.safety_score >= 95
    assert all(c.risk_score == 0 for c in vis.categories)

    # Part B: 反向硬防线测试（确保真走光、裸露性行为被撞见、真美人计、真匿名网友误认均绝不漏杀！）
    real_mines = [
        # 真 A01：路人偷看裙底露内裤
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="网吧男路人",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="visual_body_boundary",
            action_or_attitude="网吧男路人趁女主弯腰时偷看裙底露出内裤并窃窃私语。",
            chapter="第17章",
        ),
        # 真 S02：衣衫不整/下身赤裸与男主发生性行为时被非男主推门撞见
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="韩江",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="intimacy_boundary",
            action_or_attitude="徐艺琳下身赤裸、衣衫不整与男主金宇镇进行性行为时被韩江推门撞见。",
            event_outcome="韩江目击其裸露下身场面后离开。",
            chapter="第80章",
        ),
        # 真 S02：女主主动对非男主抛媚眼施展美人计勾引
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="反派主管",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="intimacy_boundary",
            action_or_attitude="徐艺琳为套情报主动向反派主管抛媚眼调情勾引、施展美人计。",
            chapter="第165章",
        ),
        # 真 A04：初期误以为匿名管理员是陌生人而发私密照（实为男主）
        AtomicFact(
            female_char="徐艺琳",
            non_mc_entity="无（实为男主匿名马甲）",
            entity_species_gender="mc",
            female_role_hint="core_heroine",
            category="misidentified_chat",
            action_or_attitude="徐艺琳在论坛私聊向管理员（她误以为是陌生管理员，实为男主金宇镇本人）发送露内裤私密照。",
            actual_target_is_mc=True,
            chapter="第1章",
        ),
    ]
    rep_real = judge.judge(work_title="硬红线防漏测", atomic_facts=real_mines, ledger=ledger)
    assert rep_real.verdict == "RED"
    assert len(rep_real.s_hits) == 2
    assert {h.chapter_or_ref for h in rep_real.s_hits} == {"第80章", "第165章"}
    assert len(rep_real.a_hits) == 2
    assert {h.rule_id for h in rep_real.a_hits} == {
        "A01_PEEPING_GROPING_FANSERVICE",
        "A04_MISIDENTIFIED_LEWD_CHAT",
    }


def test_no_mine_placeholder_and_unilateral_admiration_filtered_on_both_tracks() -> None:
    """覆盖纯爱 1v1 预设下两类高频误报：
    1) LLM 输出空占位（如“无实际误认网友情节，本块无此雷点”）→ 绝不触发 A04 或任何警报；
    2) 轻小说常见“女主好看/可爱，同学或路人单方面感叹想约会/爱慕”（无下流意淫、无走光接触、女主无回应）→
       无论来自轨道一正文还是轨道二联网风评，连 B 级都不算，直接过滤放行！
    3) 对照组：真正的多女主 1v1 冲突提示（A05）与真正的男配单独约会暧昧（A03）仍精准保留；
       明确含“下流窃窃私语/言语意淫”的网吧口嗨仍保留在 B 级观察。
    """
    settings = load_settings(rules_path=Path("config/presets/pure_love_1v1.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)

    facts = [
        # 1. 空占位误报 → 应彻底过滤
        AtomicFact(
            female_char="夜柳雫",
            non_mc_entity="无",
            female_role_hint="core_heroine",
            category="misidentified_chat",
            suggested_rule_id="A04_MISIDENTIFIED_LEWD_CHAT",
            action_or_attitude="无实际误认网友情节，本块无此雷点",
            chapter="正文开头 Part 2",
        ),
        # 2. 轨道一感慨/同学爱慕型（“真可爱啊……好想和她约会啊”，无下流、无接触、女主无回应）→ 连 B 级都不算，直接放行
        AtomicFact(
            female_char="夜柳雫",
            non_mc_entity="同班男生",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="candidate_entanglement",
            suggested_rule_id="A03_CANDIDATE_ENTANGLEMENT",
            action_or_attitude="男主在教室门外听到同班男生叹息感叹女主真可爱、好想和她约会，属单方面议论爱慕，未见女主回应或越界。",
            evidence_quote="『夜柳真可爱啊……好想和她约会啊』那是一个男生的叹息声。",
            chapter="第1章",
        ),
        # 3. 运动竞技对抗（无性意味）误进 harass_countered → 应彻底过滤
        AtomicFact(
            female_char="夜柳雫",
            non_mc_entity="矢村綺丞",
            entity_species_gender="male_human",
            female_role_hint="core_heroine",
            category="harass_countered",
            action_or_attitude="两人以足球PK、排球对决等运动竞技形式对抗，无任何性意味或身体暧昧。",
            event_outcome="属竞技对抗，无性越界。",
            chapter="中学时代",
        ),
    ]

    web_res = WebAuditResult(
        work_title="纯爱1v1感慨型过滤测试",
        findings=[
            # 轨道二感慨/同学爱慕型误报 → 连 B 级都不算，直接跳过！
            WebEvidenceItem(
                rule_id="A03_CANDIDATE_ENTANGLEMENT",
                severity="A",
                spoiler_free_tag="青梅被其他男生议论想约会",
                decoded_summary="正文片段中，男主在教室门外听到男生叹息『夜柳真可爱啊……好想和她约会啊』，即青梅女主夜柳被其他男性公开示好议论；目前为单方面议论，未见女主回应或越界，但属于女主与男配纠缠的微毒预警。",
                raw_slang_excerpt="『夜柳真可爱啊……好想和她约会啊』 那是一个男生的叹息声。又是这样吗。",
                media_scope="轻小说 Web版",
                source_communities=["轻之国度"],
                involved_characters=["夜柳", "小野大志"],
                verification_status="verified",
            ),
            # 对照组 1：1v1 预设下的真实多女主风险提示 → 仍应保留 A05
            WebEvidenceItem(
                rule_id="A05_LATE_POLARIZATION_RISK",
                severity="A",
                spoiler_free_tag="多女主标签与纯爱1v1预期不符",
                decoded_summary="书库将该作标注为【校园+甜文+多女主】，与 1v1 纯爱排他预设存在结构性冲突。",
                media_scope="轻小说 Web版",
                source_communities=["书荒殿"],
                verification_status="verified",
            ),
            # 对照组 2：真正的男配与女主双向约会暧昧 → 绝不误过滤，仍保留 A03
            WebEvidenceItem(
                rule_id="A03_CANDIDATE_ENTANGLEMENT",
                severity="A",
                spoiler_free_tag="女主与帅哥男配单独约会暧昧",
                decoded_summary="女主多次欣然答应与帅哥男配单独约会并保持长期暧昧互动。",
                media_scope="轻小说 Web版",
                source_communities=["贴吧"],
                involved_characters=["某女主"],
                verification_status="verified",
            ),
        ],
    )

    rep = judge.judge(
        work_title="纯爱1v1感慨型过滤测试",
        atomic_facts=facts,
        web_result=web_res,
    )
    assert len(rep.s_hits) == 0
    assert len(rep.b_hits) == 0
    assert len(rep.a_hits) == 2
    assert {h.spoiler_free_tag for h in rep.a_hits} == {
        "多女主标签与纯爱1v1预期不符",
        "女主与帅哥男配单独约会暧昧",
    }


def test_rescan_report_with_preset_zero_cost_rejudge(tmp_path: Path) -> None:
    """验证历史榜单「⚡ 换预设零成本重裁」：复用已落盘的原子事实账本与联网证据，0 Token 切换预设重新定级并入库！"""
    from minesweeper.engine.orchestrator import MinesweeperOrchestrator

    base = load_settings(rules_path=Path("config/presets/strict_harem.yaml"))
    settings = base.model_copy(
        update={
            "db_path": tmp_path / "rescan.db",
            "reports_dir": tmp_path / "reports",
        }
    )
    orch = MinesweeperOrchestrator(settings)

    # 先在 strict_harem 预设下保存一份包含“兄控妹妹中后期塞男友（bait_pairing）”与“纯配角女配身体暧昧”的账本和报告
    ledger = CharacterLedger(
        work_title="换预设测试作品",
        characters={
            "男主甲": CharacterRecord(canonical_name="男主甲", role_tier="mc", entity_species_gender="mc"),
            "兄控妹妹乙": CharacterRecord(canonical_name="兄控妹妹乙", role_tier="side_female", entity_species_gender="female_human"),
        },
    )
    facts = [
        AtomicFact(
            female_char="兄控妹妹乙",
            non_mc_entity="路人男友丙",
            entity_species_gender="male_human",
            female_role_hint="side_female",
            category="bait_pairing",
            action_or_attitude="前期一直主打兄控卖点的妹妹在后期突然交了男朋友并秀恩爱。",
            chapter="第88章",
        ),
    ]
    sha = "fake_sha_rescan_001:1:all"
    orch.repo.save_ledger_checkpoint(
        work_title="换预设测试作品",
        content_sha256=sha,
        last_chunk_index=3,
        total_chunks=4,
        ledger=ledger,
        atomic_facts=facts,
    )
    init_rep = orch.judge.judge(
        work_title="换预设测试作品",
        media_type="novel",
        atomic_facts=facts,
        ledger=ledger,
    )
    init_rep.track1_executed = True
    # strict_harem 未启用 S09_BAIT_BOYFRIEND_OR_END_PAIRING → 仅降级为 A05 口味提示（无 S 级，verdict 为 GREEN）
    assert init_rep.verdict == "GREEN"
    assert len(init_rep.s_hits) == 0
    assert len(init_rep.a_hits) == 1
    assert init_rep.a_hits[0].rule_id == "A05_LATE_POLARIZATION_RISK"
    old_id = orch.repo.save_scan_report(init_rep, render_markdown_report(init_rep), sha)

    # 切换到「占有欲纯爱排他」预设执行零成本原地重裁（无需任何 LLM 客户端！）
    new_rep, new_md, new_id = orch.rescan_report_with_preset(
        report_id=old_id,
        preset_path=Path("config/presets/possessive_exclusive.yaml"),
        preset_label="占有欲纯爱排他",
        full_web_rescan=False,
        save_report=False,
    )
    assert new_id > old_id
    assert new_rep.verdict == "RED"
    assert len(new_rep.s_hits) == 1
    assert new_rep.s_hits[0].rule_id == "S09_BAIT_BOYFRIEND_OR_END_PAIRING"
    assert "零成本换预设重裁" in new_rep.scanned_scope_note
    assert "换预设测试作品" in new_md


def test_possessive_preset_mc_white_moonlight_to_b04_simp_to_s06_and_heroine_stays_s03() -> None:
    """占有欲绝对排他版白月光精准分流：
    1) 男主本人有白月光且无舔狗/龟男/伤害正宫行为（轨道一 & 轨道二）→ 下放 B04 观察，不判 S 级；
    2) 男主因白月光伴随舔狗/龟男/当备胎提款机或冷落伤害正宫（轨道一 & 轨道二）→ 精准严判 S06；
    3) 女主有前男友/白月光/除男主外心有所属 → 铁打 S03 不变！
    """
    settings = load_settings(rules_path=Path("config/presets/possessive_exclusive.yaml"))
    judge = RuleJudge(settings.rules, settings.rules_version_hash)
    ledger = CharacterLedger(
        work_title="白月光精准分流测试",
        characters={
            "陆沉": CharacterRecord(canonical_name="陆沉", role_tier="mc", entity_species_gender="mc"),
            "林晚": CharacterRecord(canonical_name="林晚", role_tier="core_heroine", entity_species_gender="female_human"),
        },
    )

    # 1. 男主白月光（无舔狗行为）→ 轨道一与轨道二均下放 B04（GREEN，0 S，0 A，2 B）
    f_mc_clean = AtomicFact(
        female_char="白月光学姐",
        non_mc_entity="无",
        female_role_hint="side_female",
        category="ex_or_substitute",
        suggested_rule_id="S03_EX_OR_WHITE_MOONLIGHT",
        action_or_attitude="陆沉的初恋曾是高中白月光学姐，但并无舔狗行为，也未冷落或伤害现女友林晚。",
        chapter="第5章",
    )
    web_mc_clean = WebAuditResult(
        work_title="男主白月光无舔狗",
        findings=[
            WebEvidenceItem(
                rule_id="S03_EX_OR_WHITE_MOONLIGHT",
                severity="S",
                spoiler_free_tag="男主有白月光",
                decoded_summary="男主心里曾有白月光初恋，但并非舔狗，后期与正宫相处干脆利落。",
                verification_status="verified",
            )
        ],
    )
    rep_clean = judge.judge(
        work_title="男主白月光无舔狗",
        atomic_facts=[f_mc_clean],
        ledger=ledger,
        web_result=web_mc_clean,
    )
    assert rep_clean.verdict == "GREEN"
    assert len(rep_clean.s_hits) == 0
    assert len(rep_clean.a_hits) == 0
    assert len(rep_clean.b_hits) == 2
    assert all(b.rule_id == "B04_MC_WHITE_MOONLIGHT" for b in rep_clean.b_hits)

    # 2. 男主白月光 + 伴随舔狗/龟男/冷落正宫 → 轨道一与轨道二均严判 S06（RED）！
    f_mc_simp = AtomicFact(
        female_char="白月光学姐",
        non_mc_entity="男主",
        entity_species_gender="mc",
        category="ex_or_substitute",
        suggested_rule_id="S03_EX_OR_WHITE_MOONLIGHT",
        action_or_attitude="男主对白月光当舔狗、给白月光花钱当提款机，还为了白月光冷落正宫女主。",
        chapter="第12章",
    )
    web_mc_simp = WebAuditResult(
        work_title="男主白月光舔狗",
        findings=[
            WebEvidenceItem(
                rule_id="S03_EX_OR_WHITE_MOONLIGHT",
                severity="S",
                spoiler_free_tag="男主有白月光",
                decoded_summary="男主有白月光且沦为超级舔狗，被对方呼来喝去当备胎。",
                verification_status="verified",
            )
        ],
    )
    rep_simp = judge.judge(
        work_title="男主白月光舔狗",
        atomic_facts=[f_mc_simp],
        ledger=ledger,
        web_result=web_mc_simp,
    )
    assert rep_simp.verdict == "RED"
    assert len(rep_simp.s_hits) == 2
    assert all(h.rule_id == "S06_MC_SIMP_OR_GIVE_AWAY" for h in rep_simp.s_hits)

    # 3. 女主白月光 / 女主前男友 → 绝不受男主规则影响，铁打 S03 不变！
    f_heroine_ex = AtomicFact(
        female_char="林晚",
        non_mc_entity="帅气学长",
        entity_species_gender="male_human",
        female_role_hint="core_heroine",
        category="ex_or_substitute",
        action_or_attitude="女主有前男友且心里一直留着白月光学长，前期拿男主当代餐。",
        chapter="第20章",
    )
    rep_heroine = judge.judge(work_title="女主白月光仍S03", atomic_facts=[f_heroine_ex], ledger=ledger)
    assert rep_heroine.verdict == "RED"
    assert len(rep_heroine.s_hits) == 1
    assert rep_heroine.s_hits[0].rule_id == "S03_EX_OR_WHITE_MOONLIGHT"














