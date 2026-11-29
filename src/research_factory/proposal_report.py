"""Readable Markdown companion to a saved experiment proposal."""

from __future__ import annotations

import json
from pathlib import Path

from .role_contracts import Evidence


def render_proposal_report(record_path: Path) -> Path:
    record = json.loads(record_path.read_text(encoding="utf-8"))
    evidence = Evidence.model_validate_json(record_path.with_name("evidence.json").read_text(encoding="utf-8"))
    lines = [
        "# Experiment proposal",
        "",
        evidence.question,
        "",
        f"- Status `{record['status']}`",
        f"- Execution authorized **{'yes' if record['execution_authorized'] else 'no'}**",
        f"- Measurement budget considered **{evidence.remaining_measurements}**",
    ]
    if evidence.context.get("charter_id"):
        lines.append(f"- Source campaign `{evidence.context['charter_id']}`")
    iterations = record.get("iterations", [])
    if "max_iterations" in record:
        lines.append(f"- Planning passes **{len(iterations)} of {record['max_iterations']}**")
    lines.extend(["", "[Proposal record](proposal.json) · [Evidence snapshot](evidence.json)"])

    def section(heading: str, items: list[str]) -> None:
        if items:
            lines.extend(["", heading, "", *(f"- {item}" for item in items)])

    def citations(ids: list[str]) -> str:
        return " (" + ", ".join(f"`{item}`" for item in ids) + ")" if ids else ""

    if record.get("error"):
        lines.extend(["", "## Validation result", "", record["error"]])
    if analysis := record.get("analysis"):
        lines.extend(["", "## Results analysis"])
        section("### Findings", [
            finding["claim"] + citations(finding["evidence_ids"]) for finding in analysis["findings"]
        ])
        section("### Uncertainties", analysis["uncertainties"])
        section("### Competing explanations", analysis["competing_explanations"])

    if decision := record.get("decision"):
        lines.extend(["", "## Next-step proposal", "", f"Decision `{decision['action']}`"])
        selected = next((item for item in evidence.actions if item.id == decision["candidate_id"]), None)
        if selected:
            lines.extend(["", f"**{selected.description}**", "", f"Candidate measurement cost **{selected.measurement_cost}**."])
        if decision.get("question"):
            lines.extend(["", f"**Question for the researcher**", "", decision["question"]])
        lines.extend(["", decision["rationale"] + citations(decision["evidence_ids"])])
        section("### Expected outcomes", decision["expected_outcomes"])

    if iterations:
        latest = iterations[-1]
        if design := latest.get("design"):
            lines.extend([
                "", "## Experimental design", "",
                f"- Methods {', '.join(design['methods'])}",
                f"- New measurement budget **{design['measurement_budget']}**",
                f"- Primary metric {design['primary_metric']}",
                f"- Stopping rule {design['stopping_rule']}",
            ])
            section("### Controls", design["controls"])
        if review := latest.get("review"):
            lines.extend(["", "## Design review", "", f"Reviewer verdict `{review['verdict']}`"])
            section("### Findings", review["findings"])
            section("### Requested changes", review["requested_changes"])
            section("### Open questions", review["unresolved_questions"])
        if len(iterations) > 1:
            section("## Planning history", [
                f"Pass {entry['number']} · `{entry['status']}`"
                + (f" · `{entry['decision']['candidate_id']}`" if entry["decision"]["candidate_id"] else "")
                for entry in iterations
            ])

    if not record["execution_authorized"]:
        lines.extend(["", "A future experiment requires separate approval."])
    output = record_path.with_suffix(".md")
    temporary = output.with_suffix(".md.tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(output)
    return output
