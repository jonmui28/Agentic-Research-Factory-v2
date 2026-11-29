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
