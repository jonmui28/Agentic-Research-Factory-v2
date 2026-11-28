# Agentic Research Factory

A small, approval-gated prototype for turning a research request into a reviewed experiment plan, running a bounded local experiment, saving its results, and tracking the run in MLflow.

The current runnable experiment is a deterministic synthetic optimization demo. Its objective is a known two-dimensional convex function. This validates the research workflow and record keeping; it does not test a real scientific hypothesis or support arbitrary experiment methods yet.

## Quick start

Use the existing Conda environment from the repository folder:

```powershell
conda activate agentic-research-factory
python -m pip install -e .
```

The project supports Python 3.11 or newer and MLflow `>=2.17,<4`. The reported environment (Python 3.11.18, MLflow 3.18.0) meets both requirements. In Codex, the same interpreter is available at `C:\Users\jonmu\miniconda3\envs\agentic-research-factory\python.exe` even though Conda itself is not on Codex's command path.

Create a plan from the included request:

```powershell
research-factory plan --request examples/toy_request.md
```

The command prints a plan and saves it under `plans/`. Review it. Approve the exact plan by entering the phrase shown by the command:

```powershell
research-factory approve --plan plans/<plan-id>.json
```

Then run the approved plan:

```powershell
research-factory run --plan plans/<plan-id>.json
```

Each run is saved in `runs/<mlflow-run-id>/`. MLflow's local database and artifact store are created under `mlflow/`. To inspect runs in the MLflow UI:

```powershell
mlflow ui --backend-store-uri sqlite:///mlflow/tracking.db
```

Open the local URL printed by MLflow, typically `http://127.0.0.1:5000`.

## Commands

- `research-factory plan --request FILE [--trials N] [--seed N]` — run the local intake, methods review, design, and plan review stages. This only writes a draft plan.
- `research-factory approve --plan FILE` — show the plan and require an explicit typed confirmation. The approval is tied to the exact plan contents.
- `research-factory run --plan FILE` — execute only an eligible plan whose approval still matches its contents.

The demo allows at most 2,000 objective evaluations per run. Its specification uses a fixed synthetic objective and uniform random search; it does not execute code or commands supplied in the request.

## Agent roles

Role instructions live in `agents/`. The initial local coordinator runs deterministic role implementations in sequence:

1. Intake extracts the hypothesis, proposed method, experiment identifier, and constraints.
2. Methods review checks whether the request fits the supported demo and calls out its limits.
3. Experimental design builds a bounded, structured specification.
4. Plan review determines whether the draft can be approved and executed.
5. Results analysis summarizes the observed run without making claims about a real-world hypothesis.
6. Record keeping saves the manifest, report, result table, and MLflow artifacts.

These are rule-based agents for a reproducible first milestone. A model-backed agent provider is not configured in this prototype. Add one only after choosing a model/provider and supplying credentials through the environment; keep generated plans subject to the same schema, review, and approval gate.

## Local records and GitHub

`plans/`, `runs/`, and `mlflow/` are ignored by Git so prompts, generated data, and local MLflow state are not committed by accident. Version the experiment code, role instructions, schemas, and documentation. A run manifest records the source revision when the folder is a Git checkout; otherwise it records `unversioned-workspace`.

The intended upstream is [jonmui28/Agentic-Research-Factory-v2](https://github.com/jonmui28/Agentic-Research-Factory-v2). The current workspace is not initialized as a Git checkout and has no configured remote. After cloning or initializing it with that repository, review and commit code/documentation changes normally. Push only deliberately selected small fixtures; keep secrets and generated run artifacts out of Git.

## Project layout

```text
agents/                      Role instructions
examples/toy_request.md      Sample request for the supported demo
src/research_factory/        CLI, agent pipeline, approval gate, runner, tracking
RESEARCH_SYSTEM_ROADMAP.md   Longer-term implementation sequence
plans/                       Local draft plans (ignored)
runs/                        Local experiment results (ignored)
mlflow/                      Local tracking database and artifacts (ignored)
```

## Current limits and next steps

- Only `toy-optimization` is executable. A request for another experiment is marked ineligible rather than mapped to unrelated code.
- The agents use local deterministic rules, not an LLM. General scientific method design needs a selected model/provider and domain-specific validation.
- Execution is local only. There is no SSH client, remote host configuration, or remote execution path.
- GitHub publishing is a repository workflow step, not an automatic push from an experiment run.

The next useful milestone is to add a model-backed planning adapter and one trusted experiment plugin for a real, low-risk research task while keeping explicit approval and reproducibility records.
