"""Phase 2 贴吧长帖解析器与折叠感情线总结档案单元测试。"""

from __future__ import annotations

from pathlib import Path

import yaml

from minesweeper.config import RulesConfig
from minesweeper.models import (
    AuditReport,
    HeroineDossier,
    NovelSummaryDossier,
    ProtagonistDossier,
)
from minesweeper.report.renderer import render_markdown_report
from minesweeper.storage.tieba_importer import extract_raw_thread_text, split_thread_text
from minesweeper.user_settings import list_rule_presets


def test_extract_raw_thread_html_strips_ads_and_scripts(tmp_path: Path) -> None:
    html_file = tmp_path / "tieba_sample.html"
    html_file.write_text(
        """
        <html><head><script>alert(1)</script></head>
        <body>
            <div>豆包工作 · AI新时代，用豆包工作；新用户送会员，签到领额度 · 广告</div>
            <p>《测试作品A》</p>
            <p>女主是个圆角女，男主当接盘侠，还被黄毛真搞牛。</p>
            <div>登录后查看全部评论内容</div>
        </body></html>
        """,
        encoding="utf-8",
    )
    cleaned = extract_raw_thread_text(html_file)
    assert "alert(1)" not in cleaned
    assert "豆包工作" not in cleaned
    assert "登录后查看全部评论内容" not in cleaned
    assert "《测试作品A》" in cleaned
    assert "圆角女" in cleaned


def test_split_thread_text_respects_max_chars() -> None:
    text = "\n".join(f"第{i}楼 《作品{i}》 雷点内容测试行。" for i in range(1, 200))
    chunks = split_thread_text(text, max_chars=500)
    assert len(chunks) > 3
    assert all(len(c) <= 550 for c in chunks)


def test_dossier_is_strictly_folded_below_spoiler_barrier() -> None:
    report = AuditReport(
        work_title="机密测试作品",
        verdict="YELLOW",
        verdict_badge="🟡 谨慎入坑（含微毒）",
        radar_counts={"S": 0, "A": 1, "B": 0},
        summary_dossier=NovelSummaryDossier(
            is_partial_scan=False,
            ending_type="单女主纯爱HE",
            final_partner_summary="男主小明最后与神秘官配小红结婚。",
            overall_romance_verdict="整体纯爱，但中期存在微毒。",
            protagonist=ProtagonistDossier(
                name="男主小明",
                personality_and_agency="行动力强",
                red_flags=[],
                strengths=["果断反杀反派"],
            ),
            heroines=[
                HeroineDossier(
                    name="神秘官配小红",
                    role_position="核心女主",
                    exclusivity_rating="纯爱排他",
                    red_flags=[],
                    highlights=["从头到尾双向唯一"],
                    ending_relationship="最终正宫结婚",
                )
            ],
        ),
    )
    md = render_markdown_report(report)
    top_visible, folded = md.split("<details>", 1)
    assert "神秘官配小红" not in top_visible
    assert "男主小明" not in top_visible
    assert "结婚" not in top_visible
    assert "神秘官配小红" in folded
    assert "最终正宫结婚" in folded


def test_all_rule_presets_are_valid_yaml_configs() -> None:
    presets = list_rule_presets()
    assert {"strict_harem", "pure_love_1v1", "light_anti_ntr", "possessive_exclusive"}.issubset(presets.keys())
    for name, path in presets.items():
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        cfg = RulesConfig.model_validate(data)
        assert len(cfg.severity_rules.S_CRITICAL_KILL.rules) >= 6, f"Preset {name} missing S rules"


def test_possessive_exclusive_preset_enforces_s09_s10_and_side_female_intimacy() -> None:
    from minesweeper.engine.judge import RuleJudge
    from minesweeper.models import AtomicFact
    from minesweeper.track1_text.prompts import build_atomic_extraction_system_prompt

    presets = list_rule_presets()
    raw = yaml.safe_load(presets["possessive_exclusive"].read_text(encoding="utf-8"))
    rules = RulesConfig.model_validate(raw)

    # 1. Prompt 自动注入个人红线偏好与 S09 / S10 检测指令
    sys_prompt = build_atomic_extraction_system_prompt(rules)
    assert "S09_BAIT_BOYFRIEND_OR_END_PAIRING" in sys_prompt
    assert "S10_DOUBLE_STANDARD_FAVORITISM" in sys_prompt
    assert "风能进雨能进就是男主不能进" in sys_prompt

    # 2. 确定性裁决器精准命中：兄控妹妹塞男友(S09) + 风能进男主不能进(S10) + 女配与男配身体暧昧(S02)
    judge = RuleJudge(rules, "possessive_test")
    facts = [
        AtomicFact(
            female_char="兄控妹妹甲",
            non_mc_entity="空降男友",
            female_role_hint="side_female",
            category="bait_pairing",
            action_or_attitude="前期以兄控卖点吸引读者，后期突然冒出男友。",
            chapter="第88章",
        ),
        AtomicFact(
            female_char="女主乙",
            non_mc_entity="贵族老师",
            female_role_hint="core_heroine",
            category="favoritism_double_standard",
            action_or_attitude="愿意向贵族脱衣侍奉，男主救下后却捂住身体不让男主看并斥责男主。",
            chapter="第42章",
        ),
        AtomicFact(
            female_char="女配丙",
            non_mc_entity="配角男丁",
            female_role_hint="side_female",
            category="intimacy_boundary",
            action_or_attitude="女配丙与配角男丁在房间内身体贴靠暧昧互动。",
            chapter="第19章",
        ),
    ]
    report = judge.judge(work_title="占有欲预设验证", atomic_facts=facts)
    assert report.verdict == "RED"
    hit_ids = {h.rule_id for h in report.s_hits}
    assert "S09_BAIT_BOYFRIEND_OR_END_PAIRING" in hit_ids
    assert "S10_DOUBLE_STANDARD_FAVORITISM" in hit_ids
    assert "S02_NON_MC_INTIMACY" in hit_ids

