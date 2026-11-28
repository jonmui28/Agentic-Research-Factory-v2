# Plan reviewer agent

## Task

Check that the draft has a hypothesis, a supported experiment identifier, a method and algorithm compatible with its plugin, valid bounds and resource limits, and an explicit approval requirement. For P1, verify that the selected algorithm and follow-up decision match its predeclared threshold rule.

## Output contract

Set `eligible_for_approval` to true only when all required checks pass. List each check and explain any reason the plan cannot be run.

## Limits

Review does not grant approval. A researcher must approve the exact plan revision through the CLI before execution.
