# Agentic Research Factory: current system overview

**Snapshot:** November 29, 2026 · factory version 0.4.0 · exact-plan schema 3 · pilot campaign charter schema 1.

## What the factory is today

Agentic Research Factory is a reusable, approval-gated workflow for **local, bounded experiments**. It accepts a structured research request, drafts and reviews a plan, requires approval of that exact plan, runs trusted problem-specific Python code, and records the result in project-local files and MLflow. A completed run can seed a new draft with its metrics, parameters, and lineage. Version 0.4.0 also adds a bounded, deterministic pilot campaign runner for P0/P1 after one exact charter approval.

The current system is **not yet a general model-backed research coordinator**. Its named agent roles and pilot campaign decisions are deterministic; no model provider or independent LLM agent runtime is configured. The exact-plan path still requires approval of each plan. The new P0/P1 pilot path can run multiple in-scope local experiments after one charter approval, but its comparison and diagnostic policies are fixed in code. The [campaign implementation plan](agentic_campaign_plan.md) describes the remaining work for broader evidence-driven methodology changes and `run`, `stop`, or `escalate` decisions.

## Research goal and future campaign charter

A goal such as “determine whether this optimization approach outperforms the baseline; if it does not, identify a plausible mechanism and test it” is enough for an analyst to propose useful next experiments. Before the factory can execute those proposals autonomously, the researcher must approve a bounded charter. It defines the objective and direction, a fair baseline comparison (including evaluation budget and replication), permitted diagnostic and method changes, total resources, stopping conditions, and actions that need further review. The researcher can delegate a class of local experiments without preselecting every branch of the methodology.

The intended decision loop tests the comparison first, then investigates competing explanations when performance is poor or uncertain. An agent might propose a replicate to assess run-to-run variation, a surrogate prediction check, or a controlled change to the search strategy. It should state what each experiment would distinguish, what result would change its assessment, and what remains uncertain. A mechanistic conclusion needs evidence from discriminating tests; a single disappointing optimization trace is insufficient.

The pilot runner now preserves charter approval, decisions, and run lineage across invocations and checks prior local and MLflow evidence before another step. Codex is a candidate reasoning harness for a later model-backed analyst and, when useful, specialized reviewers. The factory's validator and problem plugin check whether the pilot action is executable and within the approved charter before the local runner starts. Proposals for novel code, widened scope, or remote work are outside the pilot charters. The current CLI does not invoke Codex.

## Repositories and responsibilities

```text
Agentic-Research-Factory-v2/       shared framework Git repository
Agentic-Research-Workspace/
  P0/                               independent quadratic benchmark Git repository
  P1/                               independent Ackley benchmark Git repository
  P0.code-workspace                 opens factory + P0
  P1.code-workspace                 opens factory + P1
  legacy-mlflow/                    archived, earlier shared MLflow store
```

The factory repository owns the CLI, generic role pipeline, plugin discovery, plan validation, approval gate, local runner, MLflow adapter, and problem-repository template. Each problem repository owns its request, hypothesis and protocol, executable plugin, problem-specific agent guidance, and experiment history. P0/P1 are installed as Python packages in the same environment as the factory and registered through the `research_factory.problems` entry-point group. The factory contains no P0 or P1 objective code.

`research-factory init-problem` can generate another **local** Git repository and, optionally, a multi-root workspace file. Its starter plugin deliberately rejects execution until the new problem's methods, checks, runner, and analysis are implemented. The generated package pins the exact factory version. P0/P1 predate that pin and currently declare a compatible version range. See [creating a problem](creating_problem.md) and the [plugin contract](plugin_contract.md). No P3 research repository or experiment is part of this snapshot.

## Implemented workflow

```text
request Markdown
  → deterministic intake and plugin method review
  → plugin-designed protocol and factory plan review
  → draft plan in the problem repository
  → exact-plan researcher approval
  → trusted plugin execution
  → project-local run files and MLflow record
  → plugin results report
  → optional new draft from a completed run (new approval required)
```

1. **Intake and review.** The request names an `Experiment:` ID and includes hypothesis and proposed method sections; constraints can also be stated. The factory parses those fields; the installed problem plugin checks whether the method belongs to that problem. Generic checks enforce required fields and an evaluation budget of at most 2,000 per run. The project plugin can impose a lower ceiling.
2. **Plan construction.** The plugin supplies a structured protocol, permitted parameters, resource limits, expected outputs, and project-specific checks. The factory records a plan ID, campaign and iteration lineage, review results, original request text, and SHA-256 fingerprints of factory and plugin Python source. A draft marked eligible is still unapproved.
3. **Approval and execution.** The researcher enters `APPROVE <plan-id>`. The approval sidecar binds that action to the exact plan bytes. Before running, the factory recomputes the review and code fingerprints, verifies the approval digest, and, for follow-ups, checks the parent manifest digest and evidence. It calls the installed plugin with a validated protocol. Request text is never treated as executable code.
4. **Result recording.** The plugin writes `results.csv` and returns finite numeric metrics. The factory writes a report and manifest under `runs/<mlflow-run-id>/`, and logs the matching parameters, metrics, tags, and five standard artifacts to the problem's own `mlflow/tracking.db` and artifact store. The manifest records both factory and problem Git revisions, dirty flags, approval hash, timestamps, and parent-run lineage. A failed run records its error and status where possible.
5. **Follow-up draft.** `plan --from-run <run-id>` reads a completed local manifest and asks that problem's plugin for one suggestion. The next plan contains the parent run ID and manifest hash, rationale, method, bounds or algorithm, and a fresh review. It cannot execute under the parent's approval.

The executable plugins are trusted installed Python code running in the current process. They are not isolated in a separate security sandbox. The existing ceiling limits requested evaluations, while each plugin is responsible for honoring its own execution budget.

The [pilot campaign charter guide](campaign_charters.md) describes the separate `campaign validate`, `approve`, `status`, and `run` commands. Their project-owned charters are draft JSON files; neither P0 nor P1 campaign is approved or run in this snapshot. Approval hashes the charter, request, and executable source. The runner records a decision before each step, checks budgets and prior MLflow evidence, and logs campaign authorization in each run. It stops on failed or interrupted work for review. This pilot path is deterministic and supports only its two declared comparison designs.

## What “agents” means here

The files under [`agents/`](../agents/) describe research roles and output expectations. The CLI does **not** automatically load those Markdown files as model prompts or launch separate agent processes. At runtime, [`research_factory.agents`](../src/research_factory/agents.py) calls deterministic intake, reviewer, designer, proposer, and analyst functions, which delegate problem-specific decisions to the installed plugin.

P0's rule narrows uniform-search bounds around the previous best point. P1's predeclared rule switches from global uniform sampling to differential evolution when the best Ackley objective exceeds 1.0; at or below 1.0 it proposes local refinement. These are **data-dependent, fixed rules**, not a model discovering a new scientific mechanism. MLflow stores evidence; it does not train the agents. Codex can analyze results and write GitHub tickets in a conversation, but that work is currently outside the CLI's automatic loop.

For a model-backed campaign, “learning” means revising explanations and next-step choices from recorded evidence, not retraining model weights. Genuine methodology adaptation also requires an interface for the analyst to propose diagnostic or method changes beyond the current one-suggestion rule, plus project-specific validation of those proposals. Independent subagents are optional; a single coordinator can make the first decisions and delegate focused analyses when they add value.

## Verified P0/P1 architecture check

After the factory and problem code were separated, one newly approved 250-evaluation baseline ran in each independent project. Both new `results.csv` files matched the corresponding earlier baseline byte for byte. The new run manifests, plan approval hashes, 250 CSV rows, Git revisions, metrics, and MLflow artifacts were cross-checked.

| Project | New MLflow run ID | Method and seed | Best observed objective | Next draft |
| --- | --- | --- | ---: | --- |
| P0 | `968ca37f4b98463aa28753cf9efc0f68` | Uniform random, seed 7 | 0.3694918215 | Narrower uniform search, seed 8 |
| P1 | `d664e767838e4a3f894f49f3bdc553c6` | Global uniform random, seed 17 | 3.1426043914 | Global differential evolution, seed 18 |

The P0 and P1 follow-up drafts link to these new runs and pass plan validation, but **neither follow-up has been approved or run** as of this snapshot. Their proposed changes and the parent MLflow evidence are recorded in [P0's iteration ticket](https://github.com/jonmui28/P0/issues/2) and [P1's iteration ticket](https://github.com/jonmui28/P1/issues/2). These benchmark runs verify the architecture and reproducibility; they do not establish that either search policy is generally effective or validate a physical-science hypothesis.

## Connected systems and present limits

| System | Current behavior |
| --- | --- |
| MLflow | A separate local SQLite tracking database and artifact directory are created inside each problem repository. The earlier shared store is archived beside P0/P1. There is no shared tracking server. |
| Git and GitHub | The factory and each problem have independent Git histories and GitHub remotes. Run manifests capture both revisions. Code/docs commits, pushes, PRs, and experiment issues are currently performed by the researcher or Codex, not by `plan` or `run`. Generated plans, runs, and MLflow data are Git-ignored. |
| Model provider | None configured in the factory. The role files are documentation, and the current decision policies are deterministic. |
| Execution | Local only. There is no SSH execution adapter, scheduler integration, or remote artifact collection in the factory. |
| Autonomy | The exact-plan path runs one approved plan once. The new P0/P1 pilot path has a charter-wide authority gate, total budget, event ledger, and deterministic stopping rule. It has no model-backed judgment or general methodology proposal interface. |

The current commands are `plugins`, `init-problem`, `plan`, `approve`, `run`, and the `campaign` subcommands. See the [README](../README.md) for examples. A local MLflow run ID is useful for finding full data in its project store; a GitHub issue can show a summary and the ID, but cannot directly display local artifacts to another reader.

## Next build order

The pilot charter, ledger, and bounded local execution are in place for P0/P1; see the [implementation plan](agentic_campaign_plan.md) and [factory issues #8–#13](https://github.com/jonmui28/Agentic-Research-Factory-v2/issues/6#issuecomment-7251935790). The next milestones are broader project-defined candidate actions, stronger recovery and decision evaluation, MLflow-backed issue drafts, and model-backed scientific judgment. Model assistance is useful when the pilot's fixed comparison policies cannot express competing explanations or discriminating experiments.

Remote execution and more complex studies remain later extensions. They need versioned inputs and environments, controls and replicates, resource enforcement, safe SSH or scheduler submission, result reconciliation, and explicit authority for actions outside a local campaign. None is implemented merely by the current GitHub, MLflow, or manual SSH connections.
