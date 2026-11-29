# Generic campaign charters

Schema 2 is the active campaign interface in factory 0.5.0. It replaces the
P0/P1-specific schema 1 pilot designs. The old charters remain in their
problem repositories as historical drafts and cannot be approved or executed
by the active CLI.

A charter fixes the objective, controllable input bounds, required observed
fields, initial dataset, measurement budget, decision policy, and execution
authority. The same runner uses those fields for any bounded numeric problem.
The problem repository supplies `measurement.py`, which reads one JSON
request and writes one JSON response. See [creating_problem.md](creating_problem.md)
for the exact contract.

The approval record pins SHA-256 hashes of the charter, project config,
measurement script, and initial CSV. No campaign measurement runs without
that record. Each completed measurement has an event entry, local evidence,
and an MLflow run. An invalid result or failed command halts the campaign.
The record also pins the framework runner and tracking source and any additional
project-local files declared in `measurement.source_files`.

Enable `authority.github_writes` before approval to publish the campaign
summary and MLflow links to the configured problem repo. See
[GitHub experiment records](experiment_tracking.md).

Three decision policies are currently available:

| Policy | Decision process | Use |
| --- | --- | --- |
| `random_search` | Seeded uniform exploration | Baseline and workflow check |
| `gp_expected_improvement` | Gaussian process surrogate and expected improvement | Bounded numerical optimization |
| `codex_exec` | Codex reads evidence and returns a structured measure or stop action | Evidence-based judgment within approved bounds |

The policy may recommend an input or stop. It cannot change the objective,
budget, script, execution location, or authority. Those changes require a new
charter and approval. `codex_exec` needs an installed, authenticated Codex CLI.
Its model output is retained in the step directory. The framework checks the
returned input against the approved bounds before executing it.

P0 and P1 each have a draft schema 2 charter. Neither draft is approved.
Those examples exercise the same generic decision and measurement path as a
future P2 with one controllable variable, two observed outputs, 10 initial
rows, and 50 new measurements.
