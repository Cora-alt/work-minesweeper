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
    assert {"strict_harem", "pure_love_1v1", "light_anti_ntr"}.issubset(presets.keys())
    for name, path in presets.items():
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        cfg = RulesConfig.model_validate(data)
        assert len(cfg.severity_rules.S_CRITICAL_KILL.rules) >= 6, f"Preset {name} missing S rules"

