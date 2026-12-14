"""Typer command line for question-tagging."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from question_tagging import __version__
from question_tagging.domain import ai_settings, store
from question_tagging.domain.engine import (
    CaseValidationError,
    GateRejected,
    PlanError,
    apply_edits,
    build_draft,
    confirm_review,
    load_case,
    run_agent_review,
    run_review,
)
from question_tagging.domain.model import ModelError

app = typer.Typer(help="题库标注：知识点标签选择与歧义/超纲批注")
console = Console()


def default_db() -> Path:
    return store.db_path()


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write a model-pending draft with program facts."""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = draft["hard_fact_summary"]
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print(
        f"题目 {summary['questions']} 道，候选 {summary['candidates']} 个，"
        f"需处理 {summary['flagged_questions']} 道，覆盖率 {summary['tag_coverage_rate']:.0%}"
    )
    console.print("状态：model_pending（阶段 A，尚未调用模型）")


@app.command()
def run(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """Call the runtime model, run seven gate families and persist the sheet."""
    try:
        case = load_case(input_path)
        review = run_review(case)
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except (ModelError, GateRejected) as exc:
        console.print(f"[red]模型失败或门禁未通过：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(db or default_db())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = review["hard_facts"]["counts"]
    console.print(f"[green]批注 {review['review_id']} 已生成[/green]")
    console.print(
        f"题目 {counts['questions']} 道｜候选 {counts['candidates']} 个"
        f"｜需处理 {counts['flagged_questions']} 道"
        f"｜门禁 {review['gate']['counts']['checks']} 项全过"
    )


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """Run the tool-or-final agent, then gates and persistence."""
    try:
        case = load_case(input_path)
        review = run_agent_review(case)
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except (ModelError, GateRejected, PlanError) as exc:
        console.print(f"[red]模型失败、规划越界或门禁未通过：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(db or default_db())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan = review["agent_plan"]
    counts = review["hard_facts"]["counts"]
    console.print(f"[green]批注 {review['review_id']} 已生成[/green]")
    console.print(
        f"题目 {counts['questions']} 道｜候选 {counts['candidates']} 个"
        f"｜需处理 {counts['flagged_questions']} 道"
        f"｜{plan['step_count']} 步 {plan['tool_calls']} 工具"
        f"｜门禁 {review['gate']['counts']['checks']} 项全过"
    )


def _load(db: Path, review_id: str) -> dict:
    conn = store.connect(db)
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        console.print(f"[red]未找到批注：{review_id}[/red]")
        raise typer.Exit(1)
    return review


@app.command()
def show(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Print the stored tag sheet."""
    review = _load(db or default_db(), review_id)
    console.print(review["sheet_markdown"])


@app.command()
def export(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Export the markdown tag sheet."""
    review = _load(db or default_db(), review_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(review["sheet_markdown"] + "\n", encoding="utf-8")
    console.print(f"[green]已导出：{out}[/green]")


@app.command()
def revise(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    tags_file: Annotated[Path, typer.Option("--tags", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Replace the tag selection (gates re-run) and store a new version."""
    target = db or default_db()
    review = _load(target, review_id)
    payload = json.loads(tags_file.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("tags")
    try:
        edited = apply_edits(review, tags=payload)
    except (GateRejected, ValueError) as exc:
        console.print(f"[red]标签未通过门禁：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(target)
    try:
        store.save_review(conn, edited)
    finally:
        conn.close()
    console.print(f"[green]已生成新版本：{edited['review_id']}[/green]")


@app.command()
def confirm(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Confirm a stored tag sheet after digest verification."""
    target = db or default_db()
    review = _load(target, review_id)
    try:
        confirmed = confirm_review(review)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(target)
    try:
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    console.print(f"[green]已确认：{confirmed['review_id']}[/green]")


@app.command()
def history(
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    limit: Annotated[int, typer.Option("--limit")] = 20,
) -> None:
    """List stored tag sheets."""
    conn = store.connect(db or default_db())
    try:
        items = store.list_reviews(conn, limit=limit)
    finally:
        conn.close()
    table = Table("批注编号", "状态", "题目", "候选", "需处理", "覆盖率")
    for item in items:
        table.add_row(
            item["review_id"],
            item["status"],
            str(item["questions"]),
            str(item["candidates"]),
            str(item["flagged"]),
            f"{item['coverage']:.0%}",
        )
    console.print(table)


@app.command()
def doctor() -> None:
    """Report package, sample and model configuration availability."""
    root = Path(__file__).resolve().parents[2]
    sample = root / "examples" / "question-tagging-case.json"
    console.print(f"package=question_tagging version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    view = ai_settings.settings_view()
    configured = bool(view["base_url"]) and bool(view["model"])
    console.print(f"model_config={'ok' if configured else 'missing'} source={view['source']}")
    if not sample.exists():
        raise typer.Exit(1)


@app.command("settings-show")
def settings_show() -> None:
    """Show the effective model settings (key masked)."""
    view = ai_settings.settings_view()
    table = Table("项", "值")
    table.add_row("来源", str(view["source"]))
    table.add_row("地址", str(view["base_url"]))
    table.add_row("模型", str(view["model"]))
    table.add_row("密钥", str(view["key_masked"]))
    table.add_row("更新时间", str(view["updated_at"]))
    console.print(table)


@app.command("settings-set")
def settings_set(
    base_url: Annotated[str, typer.Option("--base-url")],
    model: Annotated[str, typer.Option("--model")],
    api_key: Annotated[str, typer.Option("--api-key")] = "",
) -> None:
    """Save BYOK settings into the local SQLite row."""
    try:
        view = ai_settings.save_settings(base_url, model, api_key or None)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    console.print(
        f"[green]已保存[/green] 模型 {view['model']}｜密钥 {view['key_masked'] or '未设置'}"
    )


@app.command("settings-clear")
def settings_clear() -> None:
    """Clear the stored API key."""
    view = ai_settings.clear_key()
    console.print(f"[green]已清除密钥[/green] 当前 {view['key_masked'] or '未设置'}")


@app.command("settings-probe")
def settings_probe() -> None:
    """Probe the configured model with one JSON round-trip."""
    try:
        result = ai_settings.probe_saved()
    except (ModelError, ValueError) as exc:
        console.print(f"[red]探测失败：{exc}[/red]")
        raise typer.Exit(3) from exc
    console.print(f"[green]探测成功[/green] 模型 {result['model']}")


if __name__ == "__main__":
    app()
