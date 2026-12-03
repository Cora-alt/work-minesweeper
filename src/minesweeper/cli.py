"""Work Minesweeper CLI 入口（Typer + Rich，默认终端严格零剧透展示）。"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
)
from rich.table import Table

from minesweeper.config import load_settings
from minesweeper.engine.orchestrator import MinesweeperOrchestrator
from minesweeper.llm.client import create_llm_client
from minesweeper.models import AuditReport
from minesweeper.storage.blacklist_repo import BlacklistRepository
from minesweeper.storage.database import DatabaseManager
from minesweeper.storage.tieba_importer import TiebaThreadImporter

app = typer.Typer(
    name="minesweeper",
    help="小说/漫画双轨 AI 排雷 Agent（本地正文显微审计 + 全网风评检索 + 防剧透体检报告）",
    add_completion=False,
)
console = Console()


def _print_spoiler_free_summary(report: AuditReport, saved_path: Path | None, show_spoilers: bool) -> None:
    color = {"RED": "red", "YELLOW": "yellow", "GREEN": "green"}.get(report.verdict, "white")
    header_text = (
        f"[bold {color}]{report.verdict_badge}[/bold {color}]\n"
        f"作品：《{report.work_title}》"
        + (f" ｜ 作者：{report.author_name}" if report.author_name else "")
        + f"\n范围：{report.scanned_scope_note}"
        + f"\n命中统计：S级={report.radar_counts.get('S', 0)} ｜ A级={report.radar_counts.get('A', 0)} ｜ B级={report.radar_counts.get('B', 0)}"
    )
    console.print(Panel(header_text, title="防剧透体检结论", border_style=color))

    if report.radar_tags:
        tbl = Table(title="一图流雷点雷达（零剧透）")
        tbl.add_column("等级", justify="center")
        tbl.add_column("雷点标签")
        tbl.add_column("次数", justify="right")
        tbl.add_column("检出轨道")
        for item in report.radar_tags:
            sev = str(item["severity"])
            badge = {"S": "[red]🔴 S级[/red]", "A": "[yellow]🟡 A级[/yellow]", "B": "[cyan]🔵 B级[/cyan]"}.get(sev, sev)
            tbl.add_row(badge, str(item["tag"]), str(item["count"]), str(item["source"]))
        console.print(tbl)

    if report.positive_signals:
        console.print("[green]正面/爽点信号：[/green]" + " ｜ ".join(report.positive_signals))
    console.print(f"[bold]无剧透建议：[/bold]{report.spoiler_free_advice}")
    console.print(f"[bold]作者前科摘要：[/bold]{report.author_summary_spoiler_free}")

    if saved_path:
        console.print(f"\n完整防剧透折叠报告已保存至：[bold cyan]{saved_path}[/bold cyan]")

    u = report.usage
    if u.llm_calls > 0:
        console.print(
            f"[dim]API统计: 调用 {u.llm_calls} 次 | 输入 {u.prompt_tokens:,} (缓存命中 {u.cache_hit_tokens:,}) | "
            f"输出 {u.completion_tokens:,} | 耗时 {u.elapsed_seconds:.1f}s[/dim]"
        )

    if show_spoilers:
        console.print("\n[bold magenta]=== 已手动开启剧透细节展示 ===[/bold magenta]")
        for label, hits in [("S 级明细", report.s_hits), ("A 级明细", report.a_hits), ("B 级隔离", report.b_hits)]:
            if not hits:
                continue
            console.print(f"\n[bold]{label}（{len(hits)} 条）：[/bold]")
            for i, h in enumerate(hits, start=1):
                console.print(
                    f"  {i}. [{h.rule_id}] ({h.chapter_or_ref}) {h.female_char} × {h.non_mc_entity} -> {h.detail_summary}"
                )
                if h.evidence_quote:
                    console.print(f"     [dim]原文：{h.evidence_quote}[/dim]")
                if h.extra_note:
                    console.print(f"     [cyan]备注：{h.extra_note}[/cyan]")


@app.command("init-db")
def init_db(
    import_default_seed: bool = typer.Option(
        True, "--import-seed/--no-import-seed", help="是否自动导入贴吧 p/10554325013 首批种子黑名单"
    ),
) -> None:
    """初始化本地 SQLite 数据库并可选导入首批贴吧种子黑名单。"""
    settings = load_settings()
    db = DatabaseManager(settings.db_path, settings.schema_path)
    repo = BlacklistRepository(db)
    console.print(f"[green]SQLite 数据库初始化完成：[/green]{settings.db_path}")
    if import_default_seed:
        seed_file = settings.project_root / "data" / "imports" / "tieba_p10554325013_seed.json"
        if seed_file.exists():
            res = repo.import_seed_json(seed_file)
            console.print(f"[cyan]种子导入结果：[/cyan]{res}")
        else:
            console.print(f"[yellow]未找到默认种子文件：{seed_file}[/yellow]")


@app.command("seed-import")
def seed_import(
    json_file: Path = typer.Argument(..., exists=True, help="结构化避雷种子 JSON 文件路径"),
) -> None:
    """导入贴吧/手动整理的避雷种子 JSON 到本地 SQLite 黑名单库。"""
    settings = load_settings()
    db = DatabaseManager(settings.db_path, settings.schema_path)
    repo = BlacklistRepository(db)
    res = repo.import_seed_json(json_file)
    console.print(f"[green]导入完成：[/green]{res}")


@app.command("import-thread")
def import_thread(
    thread_file: Path = typer.Argument(..., exists=True, help="保存的贴吧/论坛排雷帖文件（.txt / .html / .pdf）"),
    source_name: str | None = typer.Option(None, "--source-name", "-s", help="来源标签（如 贴吧-青梅竹马动漫吧）"),
    source_url: str = typer.Option("", "--source-url", help="原帖 URL（可选，用于溯源）"),
) -> None:
    """Phase 2：AI 自动清洗贴吧/论坛排雷长帖（TXT/HTML/PDF）、解码黑话并批量写入本地黑名单。"""
    settings = load_settings()
    db = DatabaseManager(settings.db_path, settings.schema_path)
    repo = BlacklistRepository(db)
    llm = create_llm_client(settings)
    importer = TiebaThreadImporter(settings, llm, repo)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task("准备解析避雷长帖...", total=None)

        def _on_prog(done: int, total: int, msg: str) -> None:
            progress.update(task_id, total=total, completed=done, description=msg)

        res = importer.import_thread_file(
            file_path=thread_file,
            source_name=source_name,
            source_url=source_url,
            on_progress=_on_prog,
        )

    console.print(f"[green]批量洗数与入库完成：[/green]{res}")


@app.command("lookup")
def lookup(
    title: str = typer.Argument(..., help="要查询的作品名或别名"),
    show_spoilers: bool = typer.Option(False, "--show-spoilers", help="展开剧透细节（默认关闭）"),
) -> None:
    """秒查本地 SQLite 黑名单库（零 Token 消耗）。"""
    settings = load_settings()
    orch = MinesweeperOrchestrator(settings)
    rec = orch.repo.lookup_work_blacklist(title)
    if not rec:
        console.print(f"[yellow]本地黑名单库未收录《{title}》，可使用 `minesweeper scan --title \"{title}\"` 进行全网排雷。[/yellow]")
        raise typer.Exit(code=0)
    report = orch.judge.judge(
        work_title=str(rec["work"]["canonical_title"]),
        author_name=str(rec["work"].get("author_name") or ""),
        blacklist_record=rec,
        scanned_scope_note="本地 SQLite 黑名单秒查",
    )
    _print_spoiler_free_summary(report, None, show_spoilers=show_spoilers)


@app.command("list-blacklist")
def list_blacklist() -> None:
    """查看本地 SQLite 黑名单已收录作品列表（防剧透）。"""
    settings = load_settings()
    db = DatabaseManager(settings.db_path, settings.schema_path)
    repo = BlacklistRepository(db)
    rows = repo.list_blacklist_summary()
    tbl = Table(title=f"本地 SQLite 避雷黑名单（共 {len(rows)} 条）")
    tbl.add_column("等级", justify="center")
    tbl.add_column("作品名")
    tbl.add_column("作者")
    tbl.add_column("防剧透标签")
    tbl.add_column("来源")
    for r in rows:
        tags = json.loads(r["spoiler_free_tags_json"] or "[]")
        sev = str(r["severity"])
        badge = {"S": "[red]🔴 S[/red]", "A": "[yellow]🟡 A[/yellow]", "B": "[cyan]🔵 B[/cyan]"}.get(sev, sev)
        tbl.add_row(badge, r["canonical_title"], r["author_name"] or "-", " / ".join(tags[:3]), r["source_ref"] or "-")
    console.print(tbl)


@app.command("scan")
def scan(
    file: Path | None = typer.Option(None, "--file", "-f", exists=True, help="本地小说文件路径（.txt / .epub）"),
    title: str | None = typer.Option(None, "--title", "-t", help="作品名（漫画/动漫直接输名称+作者即可风评排雷）"),
    author: str | None = typer.Option(None, "--author", "-a", help="作者 / 漫画家 / 原作者名（推荐填写，防同名撞车）"),
    media: str = typer.Option("mixed", "--media", "-m", help="作品载体：manga / anime / novel / game / mixed"),
    alias: str = typer.Option("", "--alias", help="别名或日文原名（逗号分隔，可选）"),
    focus: str = typer.Option("", "--focus", help="特别关注的雷点线索（可选）"),
    web: bool = typer.Option(True, "--web/--no-web", help="是否同时执行轨道二全网风评检索"),
    deep_web: bool = typer.Option(True, "--deep-web/--std-web", help="是否启用轨道二双轮深度风评检索"),
    start_chapter: int = typer.Option(1, "--start-chapter", min=1, help="起始章节序号（1-based，用于区间试扫）"),
    max_chapters: int | None = typer.Option(None, "--max-chapters", min=1, help="最多扫描章节数（如先试扫前 34 章）"),
    concurrency: int = typer.Option(4, "--concurrency", "-c", min=1, max=8, help="轨道一并发波次大小"),
    force: bool = typer.Option(False, "--force", help="忽略本地黑名单秒判与缓存，强制重新扫描"),
    summary: bool = typer.Option(True, "--summary/--no-summary", help="是否生成折叠区「结局归宿 & 男女主双侧雷点总结」"),
    show_spoilers: bool = typer.Option(False, "--show-spoilers", help="在终端同时打印剧透细节（默认仅展示防剧透结论）"),
) -> None:
    """运行双轨排雷扫描（支持漫画/动漫名称+作者风评排雷、本地小说正文深扫或双轨联动）。"""
    settings = load_settings()
    orch = MinesweeperOrchestrator(settings)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task("准备扫描...", total=None)

        def _on_status(msg: str) -> None:
            progress.update(task_id, description=msg)

        def _on_progress(done: int, total: int, label: str) -> None:
            progress.update(task_id, total=total, completed=done, description=f"轨道一审计中: {label}")

        report, _md, saved_path = orch.scan(
            file_path=file,
            work_title=title,
            author_name=author,
            media_type=media,
            aliases=alias,
            focus_hint=focus,
            enable_web=web,
            deep_web=deep_web,
            start_chapter=start_chapter,
            max_chapters=max_chapters,
            concurrency=concurrency,
            force=force,
            enable_summary=summary,
            save_report=True,
            on_status=_on_status,
            on_progress=_on_progress,
        )

    _print_spoiler_free_summary(report, saved_path, show_spoilers=show_spoilers)


if __name__ == "__main__":
    app()
