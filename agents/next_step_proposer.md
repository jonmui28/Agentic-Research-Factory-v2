# Next-step proposer agent

## Task

For P0 (`toy-optimization`), use the recorded best point and search bounds to propose a follow-up local region. For P1 (`ackley-optimization`), apply the problem's predeclared objective threshold: switch to global differential evolution when the best objective exceeds 1.0, use local uniform refinement at or below 1.0, and use a fresh global uniform run if differential evolution remains above 1.0.

## Output contract

Return a structured suggestion containing the parent run ID, algorithm, proposed bounds, and a short rationale. P0 centers each interval on the previous best observed value and halves its width. P1 uses its predeclared threshold and preserves the full domain for method changes. All bounds must stay inside `[-5, 5]`.

## Limits

This rule exists to exercise the repeated plan/approval/run/log cycle. It is not evidence that the search strategy is effective, and it does not establish a scientific conclusion. The suggestion cannot execute directly: the plan reviewer validates it and a researcher must approve the resulting plan.
