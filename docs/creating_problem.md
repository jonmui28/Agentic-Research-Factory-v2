# Create a research problem

The factory owns the campaign loop, approval gate, decision policies, event
ledger, and MLflow tracking. A problem repository supplies the scientific
goal, input bounds, initial observations, and one measurement operation. No
Python plugin package or problem-specific campaign runner is needed.

## Create P3

With the `agentic-research-factory` Conda environment active:

```powershell
research-factory init-problem P3 `
  --parent-dir C:\Users\jonmu\Documents\Agentic-Research-Workspace `
  --factory-dir C:\Users\jonmu\Documents\Agentic-Research-Factory-v2 `
  --experiment-id p3-experiment
```

The command creates an independent local Git repository, commits the
template, and pushes it to a matching GitHub repository under the account
signed in to `gh`. New repositories default to public. Use
`--visibility private` for a private GitHub repository or `--local-only` for
an independent local Git repository. GitHub provisioning configures
experiment issue publication for the initial charter. Measurements still
require charter approval. The optional `--factory-dir` creates a multi-root
workspace beside the problem directory.

```text
P3/
├── research-factory.toml
├── measurement.py
├── campaigns/charter.json
├── requests/request.md
├── problem.md
├── protocol.md
├── agent_instructions.md
├── experiment_history.md
└── README.md
```

## Define the measurement

The project config contains an argv command with no shell expansion:

```toml
[measurement]
command = ["{python}", "measurement.py", "{request}", "{response}"]
timeout_seconds = 60
source_files = []
```

List any other project-local files imported or read by the script under
`source_files` so their hashes are included in the approval record.

The runner calls this command once per approved measurement. The request is:

```json
{"schema_version": 1, "measurement_id": "p3-pilot-v1:1", "inputs": {"x2": 0.4}}
```

The script writes a response at the supplied path:

```json
{"measurement_id": "p3-pilot-v1:1", "observations": {"x1": 0.23, "y": 1.7}}
```

Only charter `inputs` are controllable. The response must contain finite
numbers for every charter `observations` name. The runner verifies the
measurement ID and required fields. It records stdout, stderr, request,
response, decision, and result for each step. A failed command blocks later
steps until a researcher reconciles the failure and drafts a new charter.

Codex can use the problem's reference directions and code to author
`measurement.py` before approval. The researcher should review that script
and validate it with known points. The approved script hash is pinned, so
changing it requires a new charter approval. For a real instrument, the
script can call an approved external interface in a future authority profile;
the current profile authorizes local execution only.

For text directions and reference code already copied into the problem repo,
the optional Codex authoring command drafts the script without executing it:

```powershell
research-factory measurement draft --instructions protocol.md --reference reference.py
```

It replaces only the untouched scaffold stub and saves
`measurement.draft.json` with source hashes, rationale, and assumptions. It
requires an installed, authenticated Codex CLI. Review both files and run a
known-point check before charter approval. For PDFs or other formats, extract
the relevant reference material into a project text file first.

## Define one generic campaign

`campaigns/charter.json` uses schema 2 for P0, P1, and P2 alike. It names:

- `goal.objective`: observed metric and `maximize` or `minimize`.
- `inputs`: each controllable variable and its inclusive bounds.
- `observations`: objective plus any other measured variables.
- `initial_dataset`: optional CSV with columns for all inputs and observations.
- `budget`: maximum total and new measurements.
- `policy`: `random_search`, `gp_expected_improvement`, or `codex_exec`, with a seed.
- `authority`: the current local, no network, no source changes profile.

For P2, the charter lists only `x2` under `inputs`, lists `x1` and `y`
under `observations`, points to a CSV of five measured triples, and sets
`max_total_measurements` to 30 and `max_new_measurements` to 25. The objective
is `y` with direction `maximize`.
The hidden function `g` remains part of the measurement operation; it is not
given to the decision policy as data.

The Gaussian process policy selects an input using expected improvement. The
default keeps one shared length scale fixed. Set `policy.gp_length_scale` to
`fit_shared` to fit one shared length scale on normalized inputs. GP steps
record the length scale, predictive uncertainty, acquisition, and prediction
error in their local results and MLflow.

The Codex policy gives a model the visible measurement history and asks for a
structured next action or a reasoned stop. Both pass through the same input
bounds, budget, approval, and logging checks. The model's recommendation is
an auditable decision, not a modification to executable code. A true blind
benchmark must keep the simulator oracle outside the model's readable files;
the local workspace by itself does not enforce that boundary.

## Validate, approve, and run

```powershell
research-factory campaign validate --charter campaigns/charter.json
research-factory campaign status --charter campaigns/charter.json
research-factory campaign approve --charter campaigns/charter.json
research-factory campaign run --charter campaigns/charter.json --max-steps 1
```

Validation and status do not run a measurement. Approval asks for an exact
phrase containing the charter hash. It pins the charter, project config,
measurement code, and initial CSV. Each run invocation can be limited with
`--max-steps`; the campaign stops at the approved budget or a policy stop.
Local result files live in the problem repo's ignored `runs/` directory.
New problems record metrics and artifacts under their own experiment on the
[shared MLflow server](experiment_tracking.md).
Git commits and issues document methods and changes between campaigns.

## Review an experiment log

Each executed charter has its own Markdown log at
`runs/_campaigns/<charter-id>/<charter-id>.md`. Use a new charter ID for a
new experiment. The campaign commands refresh only the log for the selected
charter. Put the research question in the charter, add `goal.hypothesis` if
you have a hypothesis, and describe the methods in the problem and protocol
notes. The log captures those notes on its first render.

After a live `campaign propose` call, the log adds the analysis and follow-up
recommendation when the proposal matches the campaign's recorded evidence.
To rebuild a report from existing records, run:

```powershell
research-factory campaign report --charter campaigns/charter.json
```
