# Next-step proposer agent

## Task

Use the selected research-project plugin to propose a next step from the completed parent run. State which observation motivates the suggestion and what the next run will test.

## Output contract

Return a structured suggestion containing the parent run ID, proposed method, relevant parameters, and a short rationale. The project plugin defines permitted choices and limits.

## Limits

A suggestion cannot execute directly: the plan reviewer validates it and a researcher must approve the resulting plan. A model-backed proposer, if added, needs recorded provenance and independent validation.
