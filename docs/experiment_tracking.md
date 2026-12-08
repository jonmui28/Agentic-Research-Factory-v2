# GitHub experiment records

Enable experiment publication in each problem's `research-factory.toml`.
The destination must match the problem's GitHub `origin`. Authenticate the
GitHub CLI with an account that can create issues and labels in that repo.

```toml
[experiment_tracking]
repository = "owner/problem-repo"
mlflow_url = "http://127.0.0.1:5002"
branch = "main"
# Optional exact, reviewed repository-relative publication files; no globs.
publish_paths = []
```

`init-problem` configures this destination for new GitHub repositories. For
an existing approved campaign, put the same table in
`experiment-tracking.toml` beside `research-factory.toml` so its approved
config stays intact. A nested campaign can use its own settings file and
publish to the enclosing problem repository's verified `origin`.

For a schema 2 campaign, set `authority.github_writes` to `true` before
approving the charter. It authorizes publication of a summary after the
coordinator records completed measurements. Exact-plan runs use the project
configuration to opt in.

A campaign has one numbered issue labeled `experiment`. Each standalone
exact-plan run gets its own issue. The issue body shows the recorded start and
completion times in UTC. An in-progress campaign shows the most recent
completed step time. Campaign step links also include their completion times.
Long campaigns show the most recent 100 step links and an MLflow experiment
link that covers the full history. Add manual notes as issue comments or
outside the managed section of the issue body.

The factory saves the verified problem code in a ZIP under the problem Git
root, using the actual issue number and the recorded UTC start time.

```text
experiments/0014-20261130T215023Z-geometry-replay-code.zip
```

The ZIP preserves each source path and includes a SHA-256 manifest. Campaigns
package the approved measurement script, initialization and scoring scripts,
and code files declared in `measurement.source_files`. Exact-plan runs package
the fingerprinted project plugin code. Raw datasets and experiment results
remain in their existing local and MLflow records.

The issue shows the local repository path and the ZIP checksum and links to
the MLflow run, where the same ZIP is available in `experiment_source/`. The
ZIP is ready to commit alongside the experiment Markdown in the problem
repository. Publication retries reuse the same issue and archive name. If
historical source bytes can no longer be verified, the issue still records the
execution times and explains that the source archive is unavailable.

## Experiment numbers in every published report

All campaign, exact-plan and standalone publications use a repository-wide
experiment sequence, independent of GitHub issue numbers. The factory puts
`[Experiment 16]` in the issue title and `Experiment 16` in its managed body,
and writes `experiments/0016-<experiment-id>.md` with the same number in its
heading and metadata. `experiments/index.json` preserves the stable key-to-number
mapping; `experiments/INDEX.md` is its readable catalog. After an authorized
publication, the factory commits and pushes the numbered report, both indexes
and `experiments/LATEST.md`. It verifies that the configured remote branch
reports the exact publication commit before returning `published`.

Program publications retain their recorded program experiment number.
Unnumbered executions receive the next available repository number. Retries
reuse the same identity; conflicting numbers fail instead of silently
relabeling an experiment. GitHub receipts keep `number` for the issue number
and record `experiment_number` separately. Existing source ZIP names keep
their historical issue prefix; do not interpret that as an experiment number.
Execution artifacts and pinned source reports remain unchanged.

For a saved custom report or historical backfill, prepare the numbered copy
without running any experiment or writing a GitHub issue:

```powershell
research-factory experiment report --project-dir path/to/problem --key study:structure-conditions --number 16 --title "Structural information conditions" --source studies/structure-conditions/FINDINGS.md --status complete --local-only
```

Omit `--number` only when the experiment has no previously assigned number.
Import existing numbers before allocating new ones in a historical project.
Relative figure and document links are rebased in the copy. Keep the index,
numbered report and linked figures together when committing to GitHub.
Do not assign new numbers to administrative summaries, turn a failed start
into a success, or number separate arms as independent experiments.

## Automatic repository synchronization

GitHub-authorized campaign and exact-plan publications now include Git commit,
push and remote-ref verification. SSH results are published by the local
coordinator after collection, never by the numerical worker. Program replays
using the shared campaign publisher inherit the same publication step.
Local-only projects retain local-only execution.

Set `branch` to the authorized destination. If omitted, the current branch must
already have an `origin` upstream. The destination must exist and the checkout
must match it, apart from previously recorded publication commits. The factory
does not guess a default branch, force-push, merge divergent history or include
unrelated unpublished commits. Unrelated staged and unstaged work stays intact.

The automatic payload is limited to the numbered Markdown report, both report
indexes and the generated latest-publication pointer. Additional figures,
source ZIPs, result bundles, manifests and updated project overviews must be
listed as exact files in `publish_paths` or supplied with repeated `--include`.
Directories, links and artifact manifests do not expand that list. New or
changed local Markdown dependencies must be explicitly included; missing
dependencies stop publication instead of creating broken report links.

For a custom study, finish the result analysis, numbered report, figures and
overview updates, then use the same completion step:

```powershell
research-factory experiment sync --key study:structure-conditions --include studies/structure-conditions/FINDINGS.md --include studies/structure-conditions/results.png --include README.md
```

Without project tracking settings, supply `--repository owner/problem-repo`
and `--branch main` explicitly. `experiment report` also synchronizes when
tracking is configured; `--local-only` prepares a draft or historical backfill
without a push. `sync` never executes measurements or allocates another
experiment number.

The coordinator writes a durable receipt under `runs/_publication/` before
GitHub publication. A failed issue update, commit, push or verification remains
`pending`; new experiment starts are blocked. Retry `experiment publish` if
the issue stage is pending, or `experiment sync --key <recorded-key>` for a file
publication outage. Retries reuse the issue, experiment number and any already
created publication commit. Results and charged starts are retained unchanged.
An outage is never reported as successful GitHub synchronization. Inspect the
receipt's error and reconcile a changed checkout or stale lock before retrying.

## Start the shared MLflow server

P0, P1, and newly scaffolded problems use one MLflow server. With the Conda
environment active, run this once in a terminal before measurements and keep
it running while you work.

```powershell
research-factory tracking serve
```

The command serves the API and UI at `http://127.0.0.1:5002`. It stores the
shared SQLite database and artifacts under `~/.research-factory/mlflow`.
Use the same `--store-dir` whenever you restart if you override that location.

Use the same tracking URL in every participating problem's
`research-factory.toml` and choose a unique experiment name for each problem.

```toml
[mlflow]
tracking_uri = "http://127.0.0.1:5002"
experiment_name = "P0"
```

Each problem's runs appear under its experiment name and carry `problem_id`
and `campaign_id` tags. Set `experiment_tracking.mlflow_url` to the UI that
serves the same data. Loopback links work on the machine running the server.
The factory checks that the shared server responds before taking measurements.

Projects without an `[mlflow]` section retain local SQLite tracking. Results
from before the switch remain in their original databases. Open an old store
from its problem directory with `mlflow server --backend-store-uri sqlite:///mlflow/tracking.db --host 127.0.0.1 --port <old-port>`.
Switching stores does not copy or republish older results.

## Retry or publish an existing result

A GitHub error leaves completed results in MLflow. Reissue the publication
explicitly to recover without repeating the measurements.

```powershell
research-factory experiment publish --charter campaigns/charter.json
research-factory experiment publish --run-id <mlflow-run-id>
```

For a campaign, use the original approved charter. The factory verifies the
MLflow run IDs associated with the recorded results. The local
`github-experiment.json` receipt identifies the issue to update on future
attempts. Designs, proposals, and campaigns with zero completed measurements
have no result issue.
