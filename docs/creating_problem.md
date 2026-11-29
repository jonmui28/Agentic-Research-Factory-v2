# Create a new research problem

`research-factory init-problem` generates a separate local Git repository from the [bundled template](../src/research_factory/templates/problem/TEMPLATE.md). The factory remains reusable; the new repository owns its objective or data, trusted runner, method checks, project-specific agent guidance, and experiment history.

## Create P3 locally

Activate the `agentic-research-factory` Conda environment and install this factory version. From any directory, run:

```powershell
research-factory init-problem P3 `
  --parent-dir C:\Users\jonmu\Documents\Agentic-Research-Workspace `
  --factory-dir C:\Users\jonmu\Documents\Agentic-Research-Factory-v2 `
  --experiment-id p3-experiment
```

The parent directory must already exist. The command refuses to overwrite an existing `P3` folder or `P3.code-workspace`. It creates `P3/` as an independent local Git repository on `main` and writes `P3.code-workspace` beside it. It does not create a GitHub repository or run an experiment. If `--factory-dir` is omitted, no workspace file is created. If `--experiment-id` is omitted, the default is `p3-experiment`.

The resulting structure is:

```text
P3/
├── .gitignore
├── README.md
├── pyproject.toml
├── research-factory.toml
├── problem.md
├── protocol.md
├── agent_instructions.md
├── experiment_history.md
├── requests/request.md
└── src/p3_problem/
    ├── __init__.py
    ├── plugin.py
    └── experiment.py
```

The exact factory version is pinned twice: `pyproject.toml` declares `agentic-research-factory==<version>`, and `research-factory.toml` declares `framework_version = "<version>"`. The CLI checks the latter when planning, approving, and running. This also works with editable installs, where a dependency resolver alone may not detect a later source upgrade. When upgrading, update both pins together, reinstall the project, and draft fresh plans. Existing P0/P1 repositories predate this pin and continue to use their current compatibility range unless updated separately.

## Turn the scaffold into a real problem

1. Define the hypothesis, inputs, controls or baselines, limits, and success criteria in `problem.md` and `protocol.md`.
2. Replace the TODO request in `requests/request.md`. Its `Experiment:` value must match `PLUGIN.experiment_id` and `[project].experiment_id` in `research-factory.toml`.
3. Implement the six methods in `src/p3_problem/plugin.py` and the bounded runner in `experiment.py`. The runner must write `results.csv` and return finite numeric metrics. The current factory ceiling is 2,000 evaluations per run.
4. Keep `review_methods` ineligible and `protocol_checks` failing until all executable parameters and resource limits are validated. Define a follow-up suggestion that cites the parent run ID and explains what the next iteration tests.
5. Install the P3 package in the same Python environment as the factory, then verify discovery and draft a plan:

```powershell
cd C:\Users\jonmu\Documents\Agentic-Research-Workspace\P3
python -m pip install -e .
research-factory plugins
research-factory plan --request requests/request.md
```

The untouched template appears in `research-factory plugins`, but its plan reports `needs revision` and exits with code 2. This is expected. Once the plugin is implemented, review a new eligible plan before using `approve` and `run`. Each run and follow-up requires its own exact-plan approval. Generated `plans/`, `runs/`, and `mlflow/` stay local and are ignored by Git.

## Publish P3 when ready

Commit the problem code and documentation in P3, then use the authenticated GitHub CLI to create its remote. For the current public repository convention:

```powershell
git add .
git commit -m "Initialize P3 research problem"
gh repo create jonmui28/P3 --public --source . --remote origin --push
```

Keep framework enhancements in the factory repository and P3 methods, results interpretation, and experiment history in P3. A run manifest records both Git revisions. Publishing the new repository is a separate, deliberate step; `init-problem` never pushes automatically.
