# Run an approved campaign over SSH and Slurm

The Windows coordinator approves the charter, stages the configured project
files over SSH, and submits one Slurm job on the target cluster. Initialization,
measurement, numerical policy decisions, and scoring run on the allocated node.
Design, review, analysis, reporting, and GitHub publication run on the
coordinator.

## Worker configuration

Use an existing SSH account with a verified host key and noninteractive
authentication. The coordinator uses `~/.ssh/id_ed25519` with strict host
key checking. If the server requires interactive authentication, complete it
through the site's normal login flow before using the launcher.

The worker needs Python 3.11 or newer, SQLite 3.31 or newer, and the project's
pinned Python package versions. The coordinator uploads the matching factory
source with each job.
Keep the worker environment and its run directory on storage available to the
compute node. The worker records its hostname, Slurm job ID, Python version,
and numerical library versions. Codex and GitHub credentials stay on the coordinator.

Save a worker profile as JSON on the coordinator. Use the host and scheduler settings for your worker.

```json
{
  "host": "login.example.edu",
  "user": "<your SSH user>",
  "account": "research",
  "partition": "cpu",
  "qos": "normal",
  "minutes": 5,
  "memory_mb": 2048,
  "python": "research-factory-workers/conda-worker/bin/python"
}
```

An SSH charter uses `authority.execution = "ssh_slurm"` and sets
`authority.remote_execution` to `true`. Set `execution.backend` to
`"ssh_slurm"`. Optional `execution.initialize` and `execution.score`
entries name project-local Python scripts. The worker passes the absolute
charter path to each script as its sole argument. Declare any additional
files they need under `measurement.source_files` in the project config so
the launcher bundles and pins them. With an initializer, point the charter
at a fresh CSV path and give it exactly the difference between the approved
total and new measurement budgets as its starting measurement budget.

## Approve and run on the coordinator

Start the existing shared MLflow server on the coordinator if needed. From
the project directory, validate, approve, and run the exact same charter and
profile.

```powershell
research-factory campaign validate --charter campaigns/remote.json --ssh-profile worker.json
research-factory campaign approve --charter campaigns/remote.json --ssh-profile worker.json
research-factory campaign run --charter campaigns/remote.json --ssh-profile worker.json
```

The approval phrase binds the charter, pinned files, and worker profile.
The run command submits, waits, and imports results. A repeat call uses the
same job receipt to collect results after an interrupted connection. If a
job has ended without a result archive, the launcher reports its Slurm log
and preserves the remote state. Review that state before deciding whether
another run should be approved.

The worker records in a job-private MLflow store. On completion, the
coordinator retrieves the artifacts and imports the runs, metrics and metric
histories into the project's existing shared MLflow experiment. It verifies
the remote evidence and keeps the original worker run IDs and event log.
MLflow on the coordinator is reachable through its existing local address.
The compute node needs no route to it.

After import, use the usual local `campaign propose --charter ...` workflow
to analyze the evidence and review a follow-up.

A retrospective fixed-schedule charter can set
`"measurement_unit": "replay_block"` and leave `initial_dataset` null.
Each scheduled input then represents one audit block. The campaign report
and GitHub issue count the blocks and state that the replay uses zero new
acquisitions. Pin the archived input under `measurement.source_files` and
have the measurement command validate its provenance before scoring.
