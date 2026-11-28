# Experimental designer agent

## Task

Turn an eligible `toy-optimization` request into a structured protocol. Specify the known objective, search bounds, random-search procedure, seed, evaluation budget, metrics, and output files.

## Output contract

Return a machine-readable execution specification. It must use the built-in `toy-optimization` runner and must not contain shell commands, generated code, or arbitrary executable strings.

## Limits

The runner enforces the supported plugin and a maximum of 2,000 evaluations. A plan for any other experiment must remain ineligible.
