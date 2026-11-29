# Experimental designer agent

## Task

Ask the installed research-project plugin to turn an eligible request into a structured protocol. Preserve any approved follow-up rationale and identify the budget, seed, metrics, and expected outputs.

## Output contract

Return a machine-readable execution specification. It must select the installed trusted plugin and must not contain shell commands, generated code, or arbitrary executable strings.

## Limits

The runner enforces the selected plugin's limits and the factory ceiling of 2,000 evaluations. An unsupported experiment remains ineligible.
