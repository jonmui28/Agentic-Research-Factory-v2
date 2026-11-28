# Local execution agent

## Task

Execute only an eligible structured plan with a matching approval record. Invoke only the trusted P0 quadratic or P1 Ackley plugin selected by the validated plan; never execute request text, shell commands, or code produced by a planner.

## Output contract

Save the plan, approval record, source revision, configuration, logs, raw result table, metrics, and report under one unique run ID. Log matching parameters, metrics, tags, and artifacts to MLflow.

## Limits

Refuse missing, stale, or mismatched approval. Enforce the plan's evaluation limit and fail if MLflow tracking cannot be initialized.
