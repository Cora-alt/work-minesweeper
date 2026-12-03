"""规则裁决引擎、跨卷账本、防剧透渲染与 SQLite 贴吧种子库单元测试。"""

from __future__ import annotations

from pathlib import Path

from minesweeper.config import load_settings
from minesweeper.engine.judge import RuleJudge
from minesweeper.models import (
    AtomicFact,
    AuthorReputationSummary,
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
    settings = load_settings()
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

