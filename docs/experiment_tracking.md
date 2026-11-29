# GitHub experiment records

Enable experiment publication in each problem's `research-factory.toml`.
The destination must match the problem's GitHub `origin`. Authenticate the
GitHub CLI with an account that can create issues and labels in that repo.

```toml
[experiment_tracking]
repository = "owner/problem-repo"
mlflow_url = "http://127.0.0.1:5000"
```

For a schema 2 campaign, set `authority.github_writes` to `true` before
approving the charter. It authorizes publication of a summary after the
coordinator records completed measurements. Exact-plan runs use the project
configuration to opt in.

A campaign has one issue labeled `experiment`. After each campaign invocation
that has completed results, the factory updates that issue with the campaign
state, policy, best value, measurement counts, and MLflow run links. Long
campaigns show the most recent 100 run links and an experiment link that
covers the full history. Each standalone exact-plan run gets its own issue.
Add manual notes as issue comments or outside the managed section of the
issue body. Only run summaries and links go to GitHub. Source code, raw data,
and artifacts stay in the problem's local records and MLflow.

## Open MLflow

Set `mlflow_url` to the UI serving that problem's tracking database. With the
configured Conda environment active, run the following from the problem
directory after the first run creates `mlflow/tracking.db`.

```powershell
mlflow server --backend-store-uri sqlite:///mlflow/tracking.db --host 127.0.0.1 --port 5000
```

Use a separate port for each problem UI you run simultaneously and put that
port in the problem configuration. The P0 and P1 drafts use ports 5000 and
5001 respectively. Links with a loopback address work on the
machine hosting that UI while it is running. For collaborators to open the
links remotely, set the URL to a shared UI serving the same tracking data.
The factory continues recording locally to each problem's database.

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
