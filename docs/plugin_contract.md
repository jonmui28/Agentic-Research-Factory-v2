# Historical research problem plugin contract

This document describes the legacy exact-plan path. New research projects use
the [generic measurement contract](creating_problem.md) and schema 2 charters;
they do not create or install a Python plugin.

For a version-pinned starter repository, use `research-factory init-problem`; see [creating a problem](creating_problem.md) and the [bundled template](../src/research_factory/templates/problem/TEMPLATE.md).

Each research project is an independent Python package with an entry point:

```toml
[project.entry-points."research_factory.problems"]
my_problem = "my_problem:PLUGIN"
```

`PLUGIN` exposes `experiment_id`, `scope_note`, `max_evaluations` (at most 2,000), and the methods in `research_factory.plugins.ProblemPlugin`: `review_methods`, `suggest_next_step`, `design_protocol`, `protocol_checks`, `run`, and `analyze_results`. The experiment ID must match the `Experiment:` field in the request. Install the project package in the same Python environment as the factory.

The plugin owns objective code, algorithms, metric definitions, limits, and scientific interpretation. `run(protocol, output_dir)` writes `results.csv` and returns finite numeric metrics. `suggest_next_step(previous_run)` uses a completed run to propose the next method; it cannot execute directly. `design_protocol` turns an intake and optional suggestion into a structured protocol. `protocol_checks` must reject unsupported settings. Keep these functions deterministic for reproducible checks, or make model output an explicit reviewed input with recorded provenance.

The factory owns plan IDs, lineage, approval hashes, project-local MLflow, and run manifests. Its current plan schema is version 3. A plan records hashes of the framework and plugin Python source; changing either before execution requires a fresh plan and approval. Older plans remain historical records and must be redrafted before execution with a project plugin. `plans/`, `runs/`, and `mlflow/` should be in each project's `.gitignore`.

Generated projects pin the exact factory version in both `pyproject.toml` and `research-factory.toml`. The CLI enforces the latter during plan, approve, and run. Existing P0/P1 projects do not yet declare that version pin.
