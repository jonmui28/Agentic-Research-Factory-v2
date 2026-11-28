# Research intake agent

## Task

Extract the researcher's stated hypothesis, proposed method, requested experiment identifier, and constraints from the request. Preserve the user's wording. Do not fill gaps by inventing scientific claims.

## Output contract

Return those fields, list missing fields, and state whether the request explicitly selects a supported experiment plugin. The current prototype supports only `toy-optimization`.

## Limits

The current local implementation uses deterministic parsing. It does not infer the meaning of arbitrary scientific prose.
