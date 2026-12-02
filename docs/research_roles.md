# Research agent roles

The Markdown files in `agents/` define reusable research roles. Each definition
declares a model, reasoning effort, and versioned input and output contracts in
YAML front matter. The body supplies the role instructions. The factory ships
these files with the CLI and validates the input and response in Python.

| Role | Contract | Entry point |
| --- | --- | --- |
| Research intake | Request → research brief | First stage of `campaign design` |
| Experimental designer | Brief and available methods → draft design | Second stage of `campaign design` |
| Plan reviewer | Brief and draft design → scientific review | Third stage of `campaign design` |
| Measurement integrator | Reference materials → script and assumptions | `measurement draft` |
| Results analyst | Evidence snapshot → cited findings and uncertainties | First stage of `campaign propose` |
| Next experiment proposer | Evidence and analysis → proposed test, question, or stop recommendation | Second stage of `campaign propose` |
| Project summarizer | Recorded experiment reports and tables → project narrative and figure specifications | `project summarize` |

Edit `model` and `reasoning_effort` in the individual role file to configure
that role. An editable installation picks up edits directly. Rebuild a wheel to
include changes in a packaged installation. Increase the role version when
changing its instructions or model settings. Designs, proposals, and successful
measurement drafts record the role hash and requested settings. The design and
proposal workflows save a rejected record if a model call fails.

## Design an initial experiment

From the problem directory, pass a Markdown, text, or JSON request to the
planning agents. A JSON request has three fields. Set `question` and `context`
to strings and `constraints` to an array of strings. You can also pass a question
directly with `--question`.

```powershell
research-factory campaign design --request requests/request.md
```

When you have known methods or a fixed budget, provide them on the command
line. Repeat `--method` to list the available methods.

```powershell
research-factory campaign design --question "Which search finds a better result with the same trial budget?" --method "uniform grid" --method "random sampling" --max-measurements 12
```

The CLI saves the input, brief, draft design, reviewer findings, and model
records under `plans/_designs/<design-id>/design.json`. Review the design,
answer any open questions, and use it to prepare a schema 2 charter. Approval
and measurement execution use the charter commands.

Add `--max-iterations 3` to allow up to three designer and reviewer passes,
including the first. When the review requests revisions, the next pass gives
the designer the full review and the previous draft. The loop stops when the
reviewer accepts a draft, identifies a question that needs the researcher, or
reaches the limit. The design record keeps the draft and review from every
pass. The iteration limit governs planning calls and uses zero measurements.

| Exit code | Result |
| --- | --- |
| 0 | Draft ready for your review |
| 2 | Reviewer requested changes or intake left questions to clarify |
| 1 | Invalid request, rejected design, or model call failure |

## Run a proposal checkpoint

From the factory checkout, try the fabricated P1 example.

```powershell
research-factory campaign propose --evidence docs/examples/p1-missing-pair-evidence.json
```

The fixture has two complete matched pairs, one missing arm, and just enough
budget to complete the missing pair. The replay saves its snapshot and proposal
under `runs/_proposals/` by default. Use `--output-dir` to choose a location.
Open `proposal.md` in the output directory to read the analysis, next step, and
any design review in one place. The CLI prints its path alongside the JSON record.

In a problem repo, analyze a current schema 2 charter.

```powershell
research-factory campaign propose --charter campaigns/charter.json --project-dir .
```

Supply `--actions experiments/candidates.json` when there are concrete
comparisons to consider. The file is an array of entries with `id`,
`description`, `measurement_cost` (a positive integer), and `parameters`
(an object with fixed values such as method name and matched seed). See
the [P1 fixture](examples/p1-missing-pair-evidence.json) for sample entries.
Without a catalog, the agent can ask a question or recommend stopping.
Campaign proposals are saved under `runs/_campaigns/<charter-id>/proposals/`.
Pass a saved `evidence.json` to `--evidence` to compare role settings on the
same snapshot.

For a separate follow-up to a finished campaign, set a prospective planning
budget with `--follow-up-budget` and use `--max-iterations 3` to enable
collaboration among the proposer, designer, and reviewer. An analyst first
summarizes the parent evidence. Each planning pass proposes a candidate,
drafts the experiment, and reviews the draft. If the review requests changes,
the next pass receives the previous proposal, design, and review. Ready
designs, requests for clarification, and exhausted budgets end the loop.
The new measurement budget describes a proposal for researcher approval.

Use `--open-proposals` to request a method beyond the candidate list. Such
a proposal must cite evidence and state a concrete method and measurement
cost. Use zero new measurements for retrospective work on recorded evidence.
It goes through the same planning and review flow. If a proposal was rejected
after its analyst and proposer responses were saved, pass
`--resume-from <proposal.json>` with the original evidence and proposal mode
to reuse those responses and continue into design and review. GP campaign
evidence includes the initial policy and the predictions and observed errors
recorded at each GP step.

The factory checks evidence citations, candidate IDs, declared measurement
costs, and snapshot freshness. Each attempt records the analysis and decision
along with role settings and raw responses. An `ask` or `stop` is advice for
the researcher. The proposal command spends zero measurement budget. The
schema 2 runner and its existing approval process handle actual measurements.
It remains possible to use Gaussian process expected improvement for the
individual points between proposal checkpoints.

The model calls require the authenticated Codex CLI and send the supplied
evidence or reference contents to the configured model. The CLI runs from a
temporary directory with shell and web search disabled. For a blind
evaluation, keep the simulator formula out of the supplied evidence.

## Summarize a project and generate figures

Run the summarizer from the problem repository or point it to the problem
folder in a multi-root workspace.

```powershell
research-factory project summarize --project-dir .
research-factory project summarize --project-dir . --focus "When does structure improve optimization?"
```

The role reads the project's README, Markdown under `experiments/`, saved
campaign reports and summary JSON, and legacy run reports. It can plot CSVs
under `experiments/`, campaign summary folders, and legacy run results. To
include a table available only in MLflow, export it to
`experiments/figure-data/` before invoking the command. The saved evidence
catalog lists which sources and columns the role saw. It uses local files, so
the MLflow server can be stopped.

Each invocation writes a timestamped folder under
`runs/_project_summaries/`. Use `--output-dir` to choose a different parent
folder. The folder contains an evidence-linked `summary.md`, the source
catalog in `evidence.json`, and the role and figure specifications in
`summary.json`. Figures are exported as PNG and PDF. The report gives the
source and instructions for each figure and lists any additional data
needed for plots it could not generate.

The renderer supports line, bar, and scatter plots. It can group comparisons
and average within a specified unit, such as a synthetic library, to weight
units equally. Optional intervals describe uncertainty across those units.
Use an archived contrast column for matched effects. The role receives
excerpts and column previews, and the renderer reads the CSV data locally.
Calling the role uses the authenticated Codex CLI. The command spends zero
measurement budget and saves its outputs to disk.
