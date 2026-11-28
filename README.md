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

To repeat the process using a completed run's result, create a follow-up plan. Replace the ID with the MLflow run ID printed after the earlier run:

```powershell
research-factory plan --request examples/toy_request.md --from-run <mlflow-run-id>
research-factory approve --plan plans/<new-plan-id>.json
research-factory run --plan plans/<new-plan-id>.json
```

The current deterministic next-step proposer centers the next uniform-search batch on the previous best point and halves the prior interval widths. The follow-up plan records its parent run and rationale, and requires its own approval. This checks the repeated workflow and lineage; it does not establish that the adaptive rule is a good optimizer or validate a scientific hypothesis.

Each run is saved in `runs/<mlflow-run-id>/`. MLflow's local database and artifact store are created under `mlflow/`. To inspect runs in the MLflow UI:

```powershell
mlflow ui --backend-store-uri sqlite:///mlflow/tracking.db
```

Open the local URL printed by MLflow, typically `http://127.0.0.1:5000`.

## Commands

- `research-factory plan --request FILE [--trials N] [--seed N] [--from-run RUN_ID]` — run intake, design, review, and (for follow-ups) a bounded deterministic next-step proposal. This only writes a draft plan.
- `research-factory approve --plan FILE` — show the plan and require an explicit typed confirmation. The approval is tied to the exact plan contents.
- `research-factory run --plan FILE` — execute only an eligible plan whose approval still matches its contents.

The demo allows at most 2,000 objective evaluations per run. Its specification uses a fixed synthetic objective and uniform random search; it does not execute code or commands supplied in the request.

## Agent roles

Role instructions live in `agents/`. The initial local coordinator runs deterministic role implementations in sequence:

1. Intake extracts the hypothesis, proposed method, experiment identifier, and constraints.
2. Methods review checks whether the request fits the supported demo and calls out its limits.
3. For a follow-up, the next-step proposer reads the preceding run's best point and bounds, then suggests a narrower search region.
4. Experimental design builds a bounded, structured specification.
5. Plan review determines whether the draft can be approved and executed.
6. Results analysis summarizes the observed run without making claims about a real-world hypothesis.
7. Record keeping saves the manifest, report, result table, lineage, and MLflow artifacts.

These are rule-based agents for a reproducible first milestone. A model-backed agent provider is not configured in this prototype. Add one only after choosing a model/provider and supplying credentials through the environment; keep generated plans subject to the same schema, review, and approval gate.

## Local records and GitHub

`plans/`, `runs/`, and `mlflow/` are ignored by Git so prompts, generated data, and local MLflow state are not committed by accident. Version the experiment code, role instructions, schemas, and documentation. A run manifest records the source revision when the folder is a Git checkout; otherwise it records `unversioned-workspace`.

The intended upstream is [jonmui28/Agentic-Research-Factory-v2](https://github.com/jonmui28/Agentic-Research-Factory-v2), and this workspace is on the local `main` branch tracking `origin/main`. Review, commit, and push code/documentation changes deliberately. Push only selected small fixtures; keep secrets and generated run artifacts out of Git.

## Problem repositories

Each research problem has its own independently versioned repository, mounted under `problems/` as a Git submodule. The factory repository holds shared orchestration, agent roles, approval handling, and common tracking; a problem repository holds that problem's definition, request, and experiment history. P0 is the first problem repository and contains the toy quadratic workflow benchmark. Its trusted runner currently remains in the shared factory code.

Clone the factory together with its problem repositories:

```powershell
git clone --recurse-submodules https://github.com/jonmui28/Agentic-Research-Factory-v2.git
```

If the factory checkout already exists but the problem folders are empty, initialize them with:

```powershell
git submodule update --init --recursive
```

Add future problems as new repositories and submodules (for example, `problems/P1`), rather than creating a repository for every iteration. Each problem repo's history then captures changes to its definition and documented methodology over time.

## Project layout

```text
agents/                      Role instructions
examples/toy_request.md      Sample request for the supported demo
problems/P0/                 P0 problem repo (Git submodule): convex toy workflow benchmark
problems/P1/                 P1 problem repo (Git submodule): adaptive Ackley benchmark
src/research_factory/        CLI, agent pipeline, approval gate, runner, tracking
RESEARCH_SYSTEM_ROADMAP.md   Longer-term implementation sequence
plans/                       Local draft plans (ignored)
runs/                        Local experiment results (ignored)
mlflow/                      Local tracking database and artifacts (ignored)
```

## Current limits and next steps

- `toy-optimization` and `ackley-optimization` are the only executable experiments. Other requests are marked ineligible rather than mapped to unrelated code.
- P1 applies a predeclared deterministic threshold rule to choose a global differential-evolution follow-up or a narrower uniform-random refinement. This is a workflow benchmark, not a model-backed scientific judgment.
- The agents use local deterministic rules, not an LLM. The follow-up rule is a workflow placeholder, not a claim of scientific learning. General scientific method design needs a selected model/provider and domain-specific validation.
- Execution is local only. There is no SSH client, remote host configuration, or remote execution path.
- GitHub publishing is a repository workflow step, not an automatic push from an experiment run.

The next useful milestone is to exercise several approved follow-up cycles locally, then add a model-backed proposer/reviewer adapter behind the same plan schema and approval gate. Keep the optimizer and metrics in trusted Python code.
