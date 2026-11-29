# Research agent roles

The Markdown files in `agents/` define reusable research roles. Each definition
declares a model, reasoning effort, and versioned input and output contracts in
YAML front matter. The body supplies the role instructions. The factory ships
these files with the CLI and validates the input and response in Python.

| Role | Contract | Entry point |
| --- | --- | --- |
| Research intake | Request → research brief | Defined for a future planning workflow |
| Experimental designer | Brief and available methods → draft design | Defined for a future planning workflow |
| Plan reviewer | Brief and draft design → scientific review | Defined for a future planning workflow |
| Measurement integrator | Reference materials → script and assumptions | `measurement draft` |
| Results analyst | Evidence snapshot → cited findings and uncertainties | First stage of `campaign propose` |
| Next experiment proposer | Evidence and analysis → proposed test, question, or stop recommendation | Second stage of `campaign propose` |

Edit `model` and `reasoning_effort` in the individual role file to configure
that role. An editable installation picks up edits directly. Rebuild a wheel to
include changes in a packaged installation. Increase the role version when
changing its instructions or model settings. Proposal attempts and successful
measurement drafts record the role hash and requested settings. An unavailable
model produces an error and a rejected record in the proposal workflow.

## Run a proposal checkpoint

From the factory checkout, try the fabricated P1 example.

```powershell
research-factory campaign propose --evidence docs/examples/p1-missing-pair-evidence.json
```

The fixture has two complete matched pairs, one missing arm, and just enough
budget to complete the missing pair. The replay saves its snapshot and proposal
under `runs/_proposals/` by default. Use `--output-dir` to choose a location.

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
