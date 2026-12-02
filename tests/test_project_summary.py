import json
import sys

import pytest

from research_factory import cli, project_summary
from research_factory.model_roles import load_role
from research_factory.project_figures import _by_checkpoint


def test_project_summary_cli_links_evidence_and_renders_a_figure(tmp_path, monkeypatch, capsys):
    project = tmp_path / "Example"
    experiments = project / "experiments"
    archive = project / "benchmarks/test/runs/_campaigns/check"
    experiments.mkdir(parents=True)
    (archive / "summary").mkdir(parents=True)
    (experiments / "0040-check.md").write_text("# Check\n\nRegret fell over the recorded runs.\n", encoding="utf-8")
    (archive / "check.md").write_text("Duplicate generated report", encoding="utf-8")
    (archive / "github-experiment.json").write_text(
        '{"key": "campaign:check", "number": 40}', encoding="utf-8",
    )
    (archive / "summary/summary.json").write_text('{"status": "complete"}', encoding="utf-8")
    (archive / "summary/regret.csv").write_text(
        "evaluation,regret,library,policy\n10,8,D1,base\n20,3,D1,base\n10,6,D2,base\n20,2,D2,base\n",
        encoding="utf-8",
    )
    assert load_role("project_summarizer").metadata.output_schema == "project-summary-output.v1"

    def mock_role(role, evidence, trace):
        assert role == "project_summarizer"
        assert evidence["focus"] == "fixed budgets"
        published = next(source for source in evidence["sources"] if source["kind"] == "report")
        assert published["path"] == "experiments/0040-check.md"
        assert len([source for source in evidence["sources"] if source["kind"] == "report"]) == 1
        table = evidence["tables"][0]["id"]
        trace.update(status="valid")
        figure = {
            "title": "Regret by measurement", "caption": "Mean across independent libraries.",
            "table_id": table, "kind": "line", "x": "evaluation", "y": ["regret"],
            "x_label": "Measurements", "y_label": "Regret (pp)", "group": "policy",
            "filters": [{"column": "policy", "value": "base"}], "replicate": "library",
            "interval": "t95", "evidence_ids": [table],
        }
        return {
            "overview": {"claim": "Regret fell over the recorded runs.", "evidence_ids": [published["id"]]},
            "milestones": [], "findings": [], "limitations": [], "open_questions": [],
            "figures": [figure, {**figure, "title": "Missing column", "y": ["unmeasured"]}],
            "figure_recipes": [{"title": "Calibration", "instructions": "Export observed and predicted intervals.",
                                "evidence_ids": [published["id"]]}],
        }

    monkeypatch.setattr(project_summary, "invoke_role", mock_role)
    destination = tmp_path / "output"
    monkeypatch.setattr(sys, "argv", ["research-factory", "project", "summarize", "--project-dir", str(project),
                                     "--output-dir", str(destination), "--focus", "fixed budgets"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    output = json.loads(capsys.readouterr().out)
    assert (output["figures"], output["figure_recipes"], output["figure_errors"]) == (1, 1, 1)
    directory = next(destination.iterdir())
    assert (directory / "figures/figure-01.png").read_bytes().startswith(b"\x89PNG")
    assert (directory / "figures/figure-01.pdf").read_bytes().startswith(b"%PDF")
    report = (directory / "summary.md").read_text(encoding="utf-8")
    assert "experiments/0040-check.md" in report
    assert "Export observed and predicted intervals." in report
    assert "Unknown CSV columns: unmeasured" in report
    assert "figures/figure-01.png" in report
    assert json.loads((directory / "summary.json").read_bytes())["invocation"]["status"] == "valid"


def test_figure_weights_replicates_equally():
    values = [(20, 0.0, "A"), (20, 0.0, "A"), (20, 6.0, "B")]
    assert _by_checkpoint(values, False) == {20: (3.0, None)}
