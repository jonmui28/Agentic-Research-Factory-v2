# Local execution agent

## Task

For schema 2 campaigns, execute only a charter with a matching approval record.
Invoke the fixed measurement command from the project config once per step.
Validate the proposed inputs and response against the charter. Never run a
command supplied by a decision model.

## Output contract

Save the decision, request, response, result, stdout, stderr, and event entry
under one project-local campaign step. Log matching inputs, observations,
tags, and artifacts to MLflow.

## Limits

Refuse missing or stale approval. Enforce the charter's total and new
measurement limits. Halt on a failed command, malformed response, or MLflow
failure.

After collecting a recorded experiment, complete its authorized GitHub
publication before starting another experiment. Preserve results if an issue,
commit, push or remote verification fails. Use the recorded publication retry;
do not repeat measurements or reset a consumed start to repair publication.
Custom coordinators must call `research-factory experiment sync` with the
existing report key and exact reviewed output paths after analysis/reporting.
Keep unrelated working-tree changes, credentials, logs and undeclared data out
of the commit. A network outage is a publication-pending state, not success.
