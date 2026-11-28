# Prototype architecture

## Components

- **CLI (`research_factory.cli`)** exposes `plan`, `approve`, and `run` as separate steps.
- **Role pipeline (`research_factory.agents`)** performs deterministic intake, method review, protocol design, plan review, results analysis, and a bounded next-step proposal for follow-up plans. Role contracts are described in `agents/`.
- **Plan and approval store** writes drafts below `plans/` and a separate approval record containing the plan's SHA-256 digest.
- **Trusted experiment plugins** run the P0 convex quadratic (`toy_optimization`) and P1 multimodal Ackley (`ackley_optimization`) objectives with fixed algorithms, bounds, seeds, and maximum evaluation counts.
- **Run recorder** writes the local manifest, CSV, plan, approval, and report under `runs/<MLflow-run-id>/`.
- **MLflow adapter** stores tracking metadata in `mlflow/tracking.db` and artifacts below `mlflow/artifacts/`.
- **Problem repositories** are independently versioned Git submodules under `problems/`. They own problem definitions, canonical requests, and human-readable experiment histories; shared workflow and execution code stays in the factory repository.

## State transitions

```text
request → draft plan → reviewed plan → explicit approval → execution → recorded result
                                                              │
                                  completed result → follow-up suggestion → new draft plan
```

Approval is a separate CLI action. It displays the hypothesis, method, constraints, budget, seed, and scope note, then requires the exact phrase `APPROVE <plan-id>`. The approval file binds that confirmation to the exact plan bytes. `run` recomputes the local reviews, checks the approval digest, and verifies that the selected trusted plugin is installed before opening the MLflow run.

For a local follow-up, `plan --from-run <run-id>` reads a completed run manifest and records its digest, metrics, parameters, campaign ID, and iteration in the next plan. P0's deterministic proposer centers a narrower uniform-search region on the prior best point. P1 applies its predeclared objective threshold to switch to global differential evolution after a poor result, or to local uniform refinement after a result at or below threshold. Every follow-up has a new plan and approval. Execution verifies the parent manifest still has the digest used to draft the follow-up. These are deterministic workflow rules, not model-backed research judgments, and optimizer quality is not established by the demo runs.

## Trust boundaries

- Request text is parsed as data. It is never evaluated as Python or passed to a shell.
- The executable protocol is assembled by the local designer and checked against the supported plugin. The runner has no arbitrary command or code field.
- Execution refuses unsupported experiment identifiers, malformed review state, changed plans, and evaluation budgets outside the configured limit.
- The local demo has no network access requirement. MLflow tracking is local; failure to initialize MLflow stops execution.
- Plans, prompts, run outputs, the local tracking database, and artifacts are ignored by Git by default.
- Each follow-up plan is linked to its parent run in the local manifest and MLflow tags. The parent's manifest hash is checked again before execution.
- Problem folders are Git submodules, so a factory commit pins the exact problem-repository revision used by that checkout. Clone with `git clone --recurse-submodules` or initialize an existing checkout with `git submodule update --init --recursive`.

## Extension points

Replace the deterministic next-step proposer with a model-backed adapter after selecting a provider and credentials. Keep its structured suggestion subject to deterministic validation, a plan review, and human approval. Keep new experiment plugins behind the same protocol and resource checks. A future SSH adapter should receive the already approved specification, use a constrained host configuration, and return logs and artifacts to the same run record.
