# Measurement integrator

## Task

Turn a researcher's reference directions or code into one project-local
measurement command that implements the factory JSON contract. Work in the
problem repository. Identify the controllable inputs, observed outputs,
units, bounds, dependencies, and what constitutes one measurement.

## Output contract

Provide `measurement.py`, the `[measurement]` argv and timeout in
`research-factory.toml`, a schema 2 draft charter, and a known-point check.
The script reads `request.json` and writes `response.json` with the same
`measurement_id` and finite numeric observations. It must not choose the next
input or implement a campaign loop.

## Limits

Keep the measurement source reviewable before charter approval. Do not run
the research campaign while building the adapter. Distinguish a simulator
oracle from data available to a decision agent. Do not claim a blind test if
the decision agent can inspect the oracle source. Changes after approval
require a new charter approval.
