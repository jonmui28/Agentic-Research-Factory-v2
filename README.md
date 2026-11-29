# Agentic Research Factory

Reusable, approval-gated orchestration for local research experiments. The factory owns intake, plan review, exact-plan or pilot charter approval, execution control, run records, and MLflow tracking. Each research problem owns its own Git repository, executable plugin, requests, protocol, and history. The factory has no P0 or P1 objective code.

## Workspace layout

```text
Documents/
  Agentic-Research-Factory-v2/       shared framework Git repository
  Agentic-Research-Workspace/
    P0/                               independent P0 Git repository
    P1/                               independent P1 Git repository
    P0.code-workspace                 opens factory + P0
    P1.code-workspace                 opens factory + P1
    legacy-mlflow/                    earlier shared tracking store
```

Open the `.code-workspace` file for the problem you are working on. Framework changes belong in the factory repository. Objective code, problem-specific methodology, and experiment history belong in the problem repository. Commit each independently; a run records both Git revisions.

## Install and use

In the `agentic-research-factory` Conda environment, install the framework and the selected problem plugin as editable packages:

```powershell
python -m pip install -e C:\Users\jonmu\Documents\Agentic-Research-Factory-v2
python -m pip install -e C:\Users\jonmu\Documents\Agentic-Research-Workspace\P0
research-factory plugins
research-factory plan --request C:\Users\jonmu\Documents\Agentic-Research-Workspace\P0\requests\toy_request.md
```

`plan` writes a draft under that project's `plans/`. Review the JSON, then explicitly approve and run it:

```powershell
research-factory approve --plan C:\Users\jonmu\Documents\Agentic-Research-Workspace\P0\plans\<plan-id>.json
research-factory run --plan C:\Users\jonmu\Documents\Agentic-Research-Workspace\P0\plans\<plan-id>.json
```

Each run writes `runs/<mlflow-run-id>/` and `mlflow/` within the problem repository. Both are ignored by Git. To draft a follow-up, run `research-factory plan --request <same-request> --from-run <mlflow-run-id>`. Each follow-up needs fresh approval. These examples are deterministic workflow benchmarks; no model-backed scientific analyst is configured yet.

P1 uses the same commands with its own request, `requests/ackley_request.md`, and plugin. The CLI can accept `--project-dir` to select a project root explicitly. It will not run request-supplied code or shell commands.

## Building another project

Use the bundled, version-pinned template to create a separate local Git repository:

```powershell
research-factory init-problem P3 --parent-dir C:\Users\jonmu\Documents\Agentic-Research-Workspace --factory-dir C:\Users\jonmu\Documents\Agentic-Research-Factory-v2
```

The scaffold includes a Python package, plugin entry point, project configuration, request, problem and protocol documents, Git ignore rules, and an optional multi-root workspace file. It cannot run until its problem-specific checks and experiment are implemented. See [creating a problem](docs/creating_problem.md) and the [plugin contract](docs/plugin_contract.md) for the full process. The framework discovers installed plugins by experiment ID and invokes their trusted runner only after plan review and approval.

The currently implemented roles are deterministic. Future model-backed suggestions can use the same plan and approval gate. The project plugin remains responsible for scientific and resource validation. SSH execution is a later adapter, not part of this local workflow. The [system overview](docs/agentic-research-factory-overview.md) describes the scientific workflow, architecture, and roadmap for more complex experiments and remote execution.

For a campaign-level delegation design that lets one coordinator choose and stop experiments from accumulated evidence, see the [agentic campaign implementation plan](docs/agentic_campaign_plan.md). A researcher can begin with a goal such as comparing an optimizer against a baseline and investigating why it fails. The proposed workflow turns that goal into a bounded charter, uses results to choose diagnostic or method changes, and escalates actions outside the approved scope. Codex could supply model-backed analysis, but this campaign integration has not yet been implemented.

Factory 0.4.0 includes [executable P0/P1 pilot charters](docs/campaign_charters.md) and `campaign validate`, `approve`, `status`, and `run` commands. They exercise bounded, deterministic local iteration after one exact charter approval. They do not yet provide model-backed methodology changes or GitHub issue automation.

Historical plans use an older schema and remain as records. Draft new plans with the installed project plugin before running another experiment. The earlier shared MLflow store is archived in `legacy-mlflow/`; new runs use independent project stores.
