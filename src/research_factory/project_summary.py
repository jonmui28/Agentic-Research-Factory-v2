"""Build a source-linked project report from recorded experiment outputs."""

from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from .experiment_report import campaign_report_paths
from .model_roles import invoke_role, save_role_record
from .project_figures import render_figure
from .proposal_report import write_markdown
from .role_contracts import Finding, ProjectSource, ProjectSummaryInput, ProjectSummaryOutput, ProjectTable


def _safe_file(path: Path, root: Path) -> bool:
    return path.is_file() and path.resolve().is_relative_to(root)


def _record_paths(root: Path) -> tuple[dict[Path, str], set[Path]]:
    reports = root / "experiments"
    sources = {path: "report" for path in reports.rglob("*.md")}
    tables = set(reports.rglob("*.csv"))
    published = {path.name for path in sources}
    sources[root / "README.md"] = "context"
    for directory, children, _ in os.walk(root):
        parent = Path(directory)
        children[:] = [
            name for name in children if not name.startswith(".")
            and name not in {"__pycache__", "node_modules", "mlflow", "experiments"}
            and (parent / name).resolve().is_relative_to(root)
        ]
        if "runs" not in children:
            continue
        children.remove("runs")
        runs = parent / "runs"
        for state in (runs / "_campaigns").glob("*"):
            report, legacy = campaign_report_paths(state)
            if report.name not in published and legacy.name not in published:
                sources[report if report.is_file() else legacy] = "report"
            sources[state / "summary" / "summary.json"] = "summary"
            tables.update((state / "summary").glob("*.csv"))
        for state in runs.glob("[!_]*"):
            sources[state / "report.md"] = "report"
            tables.add(state / "results.csv")
    return (
        {path: kind for path, kind in sources.items() if _safe_file(path, root)},
        {path for path in tables if _safe_file(path, root)},
    )


def _experiment_numbers(root: Path, evidence: ProjectSummaryInput) -> list[int]:
    """Use registered source identities; never infer numbers from issue IDs."""
    index = root / "experiments/index.json"
    if not index.is_file():
        return []
    records = json.loads(index.read_text(encoding="utf-8"))["experiments"]
    paths = {source.path for source in evidence.sources if source.kind == "report"}
    return sorted({row["number"] for row in records
                   if f"experiments/{row['report']}" in paths or row.get("source_report") in paths})


def _excerpt(path: Path, limit: int) -> str:
    text = path.read_text(encoding="utf-8-sig")
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n\n[Middle of source omitted from excerpt.]\n\n" + text[-half:]


def collect_evidence(root: Path, focus: str | None) -> ProjectSummaryInput:
    root = root.resolve()
    sources, tables = _record_paths(root)
    limit = min(9000, 230_000 // max(len(sources), 1))
    records = [
        ProjectSource(id=f"S{index:03d}", path=path.relative_to(root).as_posix(), kind=kind,
                      excerpt=_excerpt(path, limit))
        for index, (path, kind) in enumerate(sorted(sources.items()), 1)
    ]
    catalog = []
    for path in sorted(tables):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames
            first = next(reader, None)
        if not columns or len(set(columns)) != len(columns) or first is None or None in first:
            continue
        catalog.append(ProjectTable(
            id=f"T{len(catalog) + 1:03d}", path=path.relative_to(root).as_posix(), columns=columns,
            example={key: (value or "")[:80] for key, value in first.items()},
        ))
    return ProjectSummaryInput(project=root.name, focus=focus, sources=records, tables=catalog)


def _validate_citations(summary: ProjectSummaryOutput, evidence: ProjectSummaryInput) -> None:
    known = {record.id for record in (*evidence.sources, *evidence.tables)}
    claims = [summary.overview, *summary.milestones, *summary.findings, *summary.limitations,
              *summary.open_questions, *summary.figures, *summary.figure_recipes]
    for claim in claims:
        if not claim.evidence_ids or not set(claim.evidence_ids) <= known:
            raise ValueError("Every summary claim and figure must cite known project evidence IDs.")


def _write_report(directory: Path, root: Path, evidence: ProjectSummaryInput,
                  summary: ProjectSummaryOutput, plots: list[dict]) -> Path:
    def source_link(path: str, label: str) -> str:
        source = root / path
        try:
            target = quote(Path(os.path.relpath(source, directory)).as_posix())
        except ValueError:
            target = source.as_uri()
        return f"[{label}]({target})"

    records = {record.id: record.path for record in (*evidence.sources, *evidence.tables)}

    def citations(ids: list[str]) -> str:
        return " · ".join(source_link(records[id], id) for id in dict.fromkeys(ids))

    def finding(item: Finding) -> str:
        return f"{item.claim} {citations(item.evidence_ids)}"

    numbers = _experiment_numbers(root, evidence)
    coverage = ", ".join(str(number) for number in numbers)
    lines = [f"# Project summary · {evidence.project}", ""]
    if numbers:
        lines.extend([f"**Experiment coverage:** {coverage}.", ""])
    lines.append(finding(summary.overview))
    for heading, items in (
        ("Experiment progression", summary.milestones),
        ("Findings", summary.findings),
        ("Limitations", summary.limitations),
        ("Open questions", summary.open_questions),
    ):
        if items:
            lines.extend(["", f"## {heading}", "", *(f"- {finding(item)}" for item in items)])

    if plots:
        lines.extend(["", "## Figures", ""])
        for figure, result in zip(summary.figures, plots, strict=True):
            lines.extend([f"### {figure.title}", "", f"{figure.caption} {citations(figure.evidence_ids)}", ""])
            if "png" in result:
                lines.extend([f"![{figure.title}]({result['png']})", "", f"[PDF]({result['pdf']})", ""])
            else:
                lines.extend([f"Rendering issue — {result['error']}", ""])
            table = records.get(figure.table_id, figure.table_id)
            lines.append(f"Plot `{', '.join(figure.y)}` against `{figure.x}` as a {figure.kind} chart.")
            if figure.table_id in records:
                lines.append(f"Use {source_link(table, Path(table).name)}.")
            if figure.group:
                lines.append(f"Group by `{figure.group}`.")
            if figure.filters:
                filters = ", ".join(f"`{item.column}={item.value}`" for item in figure.filters)
                lines.append(f"Filter to {filters}.")
            if figure.replicate:
                lines.append(f"Average within `{figure.replicate}` before weighting each replicate equally.")
            if figure.interval == "t95":
                lines.append("Show pointwise 95% Student t intervals across replicate means.")
            lines.append("")
    if summary.figure_recipes:
        lines.extend(["", "## Additional figure recipes", ""])
        for recipe in summary.figure_recipes:
            lines.extend([f"### {recipe.title}", "", f"{recipe.instructions} {citations(recipe.evidence_ids)}", ""])
    lines.extend(["", "## Source inventory", ""])
    lines.extend(f"- {source_link(path, id)} · `{path}`" for id, path in records.items())
    if not numbers:
        return write_markdown(directory / "summary.md", lines)
    prefix = f"{numbers[0]:04d}" if len(numbers) == 1 else f"{numbers[0]:04d}-{numbers[-1]:04d}"
    report = write_markdown(directory / f"{prefix}-summary.md", lines)
    write_markdown(directory / "summary.md", ["# Project summary", "", f"[Open the numbered summary]({report.name})"])
    return report


def summarize_project(root: Path, output_root: Path, focus: str | None) -> dict:
    root = root.resolve()
    evidence = collect_evidence(root, focus)
    if not evidence.tables and not any(source.kind != "context" for source in evidence.sources):
        raise ValueError("No recorded experiments found. Add experiment reports or results before summarizing.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = output_root / f"{stamp}-{uuid4().hex[:8]}"
    directory.mkdir(parents=True, exist_ok=False)
    save_role_record(directory / "evidence.json", evidence.model_dump(mode="json"))
    record = {"status": "started", "invocation": {}}
    save_role_record(directory / "summary.json", record)
    try:
        summary = ProjectSummaryOutput.model_validate(
            invoke_role("project_summarizer", evidence.model_dump(mode="json"), record["invocation"])
        )
        _validate_citations(summary, evidence)
        tables = {table.id: table for table in evidence.tables}
        plots = []
        for index, figure in enumerate(summary.figures, 1):
            table = tables.get(figure.table_id)
            try:
                if table is None or not _safe_file(root / table.path, root):
                    raise ValueError("The requested table is unavailable.")
                plots.append(render_figure(figure, root / table.path, directory, index))
            except (OSError, ValueError, csv.Error) as error:
                plots.append({"error": str(error)})
        report = _write_report(directory, root, evidence, summary, plots)
        record.update(status="complete", report=str(report), summary=summary.model_dump(mode="json"), figures=plots)
    except (OSError, ValueError, RuntimeError) as error:
        record.update(status="failed", error=str(error))
        save_role_record(directory / "summary.json", record)
        raise RuntimeError(f"{error} Summary attempt saved at {directory}.") from error
    save_role_record(directory / "summary.json", record)
    return {"report": record["report"], "record": str(directory / "summary.json"),
            "figures": sum("png" in result for result in plots),
            "figure_recipes": len(summary.figure_recipes), "figure_errors": sum("error" in result for result in plots)}
