# Agentic Research Factory

Reusable, approval gated orchestration for sequential research measurements.
The factory owns charter validation, decisions, execution control, a local
event ledger, and MLflow tracking. Each research problem has an independent
Git repository with a goal, input and observation definitions, a measurement
script, and optional initial data. The active campaign path has no
problem-specific Python plugin or campaign design.

## Start a problem

Install the factory in the `agentic-research-factory` Conda environment:

```powershell
python -m pip install -e C:\Users\jonmu\Documents\Agentic-Research-Factory-v2
research-factory init-problem P3 `
  --parent-dir C:\Users\jonmu\Documents\Agentic-Research-Workspace `
  --factory-dir C:\Users\jonmu\Documents\Agentic-Research-Factory-v2
```

The new repository contains a version pinned `research-factory.toml`, a
`measurement.py` stub, and a generic schema 2 draft charter. Implement and
check the measurement operation before approval. See [creating a problem](docs/creating_problem.md).

`init-problem` also creates and pushes a matching public repository on
GitHub and configures experiment issues. Use `--visibility private` for a
private repository or `--local-only` to skip GitHub setup.

Ask the intake, designer, and reviewer roles to draft the scientific design
from a research request. Use the resulting design to prepare the charter.

```powershell
research-factory campaign design --request requests/request.md
```

Codex can draft that script from project-local directions and code:

```powershell
research-factory measurement draft --instructions protocol.md --reference reference.py
```

This creates a reviewable draft and does not run a measurement.

## Run a campaign

From a problem repository:

```powershell
research-factory campaign validate --charter campaigns/charter.json
research-factory campaign status --charter campaigns/charter.json
research-factory campaign approve --charter campaigns/charter.json
research-factory campaign run --charter campaigns/charter.json --max-steps 1
```

Approval binds the exact charter, measurement code, config, and initial CSV.
The runner measures one point per step and logs its decision, request,
response, result, and MLflow run. `--max-steps` bounds one invocation;
the charter bounds the whole campaign. P0 and P1 have separate draft generic
charters in their own repositories. They have not been approved or run.

The decision policy can be seeded random search, Gaussian process expected
improvement, or Codex using a structured decision response. A project's
measurement script defines how to evaluate each point. The
[charter guide](docs/campaign_charters.md) explains the policy options
and evidence records.

Use `campaign propose` to ask the versioned results analyst and next experiment
proposer to recommend a scientific comparison. It saves the evidence,
rationale, and role settings for review. See [research agent roles](docs/research_roles.md)
for the commands and a synthetic P1 example.

To summarize a problem's experiment history and generate figures from its
recorded results, run `research-factory project summarize` in the problem
repository. The command saves an evidence-linked Markdown report and figures
alongside the local run records. See [the project summarizer guide](docs/research_roles.md#summarize-a-project-and-generate-figures).

Each problem can publish an issue labeled `experiment` in its own GitHub
repository, with links to the recorded MLflow results. See the
[experiment tracking guide](docs/experiment_tracking.md) for setup and retries.

Authorized experiment publication also commits and pushes the numbered report
and report indexes, then verifies the configured GitHub branch. Figures, result
bundles and overview updates use an explicit file list. Publication failures
retain results and block new experiment starts until synchronization succeeds.
Custom coordinators use `research-factory experiment sync`; it never reruns
measurements or consumes a new experiment slot.

Start the shared MLflow service once with `research-factory tracking serve`
before running P0, P1, or any newly scaffolded problem. Each problem gets
its own experiment in the shared UI at `http://127.0.0.1:5002`.

The older `plan`, `approve`, `run`, and `plugins` commands are retained for
historical exact-plan experiments. New problems should use schema 2 campaigns.
The [SSH campaign guide](docs/ssh-campaigns.md) explains how to run an approved
numerical campaign on a Slurm worker and import its evidence for local analysis.

See the [architecture](docs/architecture.md) and [overview](docs/agentic-research-factory-overview.md).
