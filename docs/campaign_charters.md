# Executable P0/P1 pilot charters

Factory 0.4.0 adds a bounded local campaign runner for two versioned, problem-owned JSON charters:

- P0: `P0/campaigns/p0-refinement-pilot-v1.json` compares local refinement with a global continuation after a shared initial search. Three blocks use nine runs and at most 2,250 objective evaluations.
- P1: `P1/campaigns/p1-method-comparison-pilot-v1.json` compares uniform random search with differential evolution on three matched 250-evaluation seeds. If the result lacks the charter's clear pilot signal, a matched 500-evaluation pair tests budget sensitivity. At most eight runs and 2,500 evaluations are allowed.

The numeric thresholds and seed lists are examples chosen for a small workflow pilot. They do not establish statistical significance or a unique optimization failure mechanism. The earlier seed-7 and seed-17 baselines remain historical evidence and do not count toward either new charter's budget. Neither charter is approved merely by being stored in Git.

## Review and use

Run these commands in the `agentic-research-factory` Conda environment with the factory and selected problem installed as editable packages. Replace `<P0-or-P1>` and `<charter-file>` with the intended problem directory and JSON filename.

```powershell
$project = 'C:\Users\jonmu\Documents\Agentic-Research-Workspace\P0'
$charter = Join-Path $project 'campaigns\p0-refinement-pilot-v1.json'
research-factory campaign validate --charter $charter --project-dir $project
research-factory campaign status --charter $charter --project-dir $project
```

`validate` checks the JSON schema, plugin identity, request, limits, seeds, and allowed methods. `status` shows the next action and completed comparisons without executing it. To delegate execution, review the exact charter and then run:

```powershell
research-factory campaign approve --charter $charter --project-dir $project
research-factory campaign run --charter $charter --project-dir $project --max-steps 1
research-factory campaign status --charter $charter --project-dir $project
```

`approve` requires typing the charter ID and the displayed digest prefix. It binds the approval to the charter bytes, request bytes, framework and plugin Python source fingerprints, and local account. `run` defaults to at most one new experiment per invocation; increase `--max-steps` only when you want the approved campaign to progress across multiple steps without another prompt. Every step still checks remaining run and evaluation budgets, the plugin's protocol checks, the charter's method and bounds, prior manifests and MLflow records, and the approval digest. A ledger reservation and lock prevent a concurrent or interrupted step from silently rerunning. Failed or interrupted campaigns require review before resuming.

Use `research-factory campaign stop --charter $charter --project-dir $project --reason '...'` to record a permanent researcher stop for this charter. A later campaign needs a new charter ID and approval.

The runner stores generated plans under the problem's ignored `plans/` directory, results and an append-only event ledger under ignored `runs/`, and measurements and artifacts under that problem's local `mlflow/` directory. Each run's manifest and MLflow tags identify the campaign authorization and charter digest. No SSH, network access, source change, or GitHub write is delegated by these charters.

## Current limits

These pilots use **deterministic decision policies**. P0 updates its refinement bounds from the shared initial result. P1 decides whether to run the budget diagnostic from its three paired outcomes. Codex is not called by `campaign run`, and the current runner cannot invent a new diagnostic or alter the algorithm implementation. A model-backed decision interface, broader plugin action contract, issue generation, and researcher escalation workflow remain future work in the [campaign implementation plan](agentic_campaign_plan.md).

Do not approve or run either charter until you are ready for the new experiments. The previously drafted individual P0/P1 follow-up plans remain separate and unapproved; factory 0.4.0 changes their source fingerprints, so they must be redrafted if the exact-plan route is chosen later.
