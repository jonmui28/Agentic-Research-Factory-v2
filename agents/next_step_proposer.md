# Next-step proposer agent

## Task

For a completed `toy-optimization` run, use its recorded best point and search bounds to propose a follow-up local search region.

## Output contract

Return a structured suggestion containing the parent run ID, proposed bounds for each supported variable, and a short rationale. The current deterministic prototype centers each interval on the previous best observed value and halves its width, clipped to the original `[-5, 5]` domain.

## Limits

This rule exists to exercise the repeated plan/approval/run/log cycle. It is not evidence that the search strategy is effective, and it does not establish a scientific conclusion. The suggestion cannot execute directly: the plan reviewer validates it and a researcher must approve the resulting plan.
