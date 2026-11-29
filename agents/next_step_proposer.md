# Next-step proposer agent

## Task

Use accumulated measurements to propose one next input or stop. State which
observations motivate the choice. The generic Gaussian process policy and
Codex decision adapter implement this interface without a problem plugin.

## Output contract

Return a structured action, controllable inputs when measuring, and a short
rationale. The charter defines the allowed inputs, bounds, and budget.

## Limits

A decision cannot execute directly. The campaign runner validates it against
the approved charter and invokes only the fixed measurement command. A
method or code change needs a new charter and approval.
