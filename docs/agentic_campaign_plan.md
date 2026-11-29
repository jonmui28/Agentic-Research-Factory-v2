# Plan: delegated, evidence-driven research campaigns

**Status:** roadmap for the reusable factory. The first bounded P0/P1 local campaign runner and draft charters are implemented in factory 0.4.0; model-backed scientific decisions and general campaign policies remain proposals. The existing exact-plan workflow still uses plan schema 3. This document does not authorize an experiment.

## Goal and boundary

A researcher should be able to state a goal, approve a bounded scope of authority, and let one coordinator decide which permitted experiment to run next and when to stop. The coordinator must use recorded evidence, explain each choice, and ask the researcher when a useful next step exceeds its authority. Multiple model agents are optional; the first implementation can use existing P0 and P1 plugins.

The factory owns campaign state, authority, scheduling, validation, evidence assembly, decision records, and reporting. Each problem repository owns its scientific methods, executable plugin, metrics, and interpretation. MLflow remains the run and artifact record; an append-only campaign ledger records *why* the next action was chosen. GitHub issues present a concise human-readable account of proposed changes and observed results.

## Current state and required change

| Current workflow | Campaign workflow to build |
| --- | --- |
| `plan`, `approve`, and `run` are separate manual commands. | Approve one campaign charter, then let the coordinator carry out plans inside its limits. |
| `plugin.suggest_next_step` returns one predeclared follow-up. | A decision policy chooses `run`, `stop`, or `escalate` from accumulated evidence and valid candidate actions. |
| Plans record a parent run and source fingerprints. | Every decision also records the charter hash, evidence snapshot, alternatives, budget remaining, and stop assessment. |
| Each run has project-local files and MLflow artifacts. | The coordinator reconciles each run with MLflow before using it as evidence or starting another. |
| Codex currently writes experiment tickets manually. | Generate an issue draft from the decision ledger and MLflow results; publish only within authorized GitHub scope. |

The existing exact-plan approval path remains available. Delegation is a second authorization mode, not an implicit approval of arbitrary future code or commands.

## Campaign charter: what the researcher delegates

Add a versioned, machine-readable charter, drafted for review and approved by an exact hash. It should contain:

- **Research goal:** primary metric and direction, baseline, target or decision objective, and the question to investigate if the approach does not improve. State what would count as a meaningful outcome and the limits of any mechanistic conclusion.
- **Comparison design:** comparable evaluation budgets, baseline implementation, independent seeds or replicates, treatment of noise or failures, and the evidence needed before claiming improvement or a mechanism.
- **Allowed work:** project/plugin ID and version, permitted method families and parameter ranges, diagnostic experiments, local execution profile, data references, output locations, and whether issue updates are authorized. Specify whether the coordinator may choose among existing methods or propose new implementations for review.
- **Total resources:** maximum runs, total evaluations, per-run evaluations, wall time, storage, and any money or remote-compute limit. The factory's current 2,000-evaluation per-run ceiling still applies.
- **Stopping rules:** success criteria, confirmation or replication requirement, budget exhaustion, no valid next action, evidence of a plateau, invalid data, and explicit researcher stop.
- **Escalation rules:** new algorithm or executable code, wider bounds, new data, increased resources, SSH/remote execution, uncertain or conflicting results, and any action outside the charter.
- **Provenance:** framework and project revisions or immutable package digests, environment version, charter hash, researcher, approval time, and campaign ID.

An illustrative P1 charter might permit only local uniform sampling and differential evolution within `[-5, 5]`, at most four runs of 250 evaluations each, and require two independent seeds before treating a target as robust. This is a proposed example, not an active setting. A P0 charter could permit local uniform refinement and stop after a confirmed objective below a chosen target or after its total budget is spent.

A researcher may instead begin with a broad question such as “does Bayesian optimization beat a baseline at a matched evaluation budget, and if not, why?” The model can help draft the comparison, candidate explanations, and diagnostics. The researcher then reviews the charter's concrete authority and resource limits before execution. The goal alone authorizes proposals, not experiments.

Approval of the charter grants only the listed authority. Each generated plan still receives a unique ID and SHA-256 digest. Its execution record identifies `authorization_type: campaign`, the charter digest, and the coordinator decision ID. A plan outside the charter enters `needs_researcher_review` and cannot run. Do not represent delegated authorization as if the researcher typed `APPROVE <plan-id>` for that individual plan.

## Coordinator decision loop

Use one coordinator process with a durable state machine:

```text
draft charter → researcher approval → active campaign
active → collect and verify evidence → assess goal and stop rules
       → choose run / stop / escalate
run → create structured plan → plugin and charter validation → execute
    → reconcile local files and MLflow → record decision and result → active
stop or escalate → final report or researcher review
```

For every iteration, the coordinator should:

1. Read an immutable snapshot of the charter and all completed campaign runs. Verify each referenced local manifest and MLflow run ID, status, parameters, metrics, and artifact list. Reject missing or inconsistent evidence.
2. Compute campaign-wide progress: best and comparable-run metrics, uncertainty or seed sensitivity, failures, time, evaluations used, and remaining authority. Distinguish a single lucky observation from replicated evidence.
3. Ask the decision policy for candidate actions. Initially adapt the existing plugin's `suggest_next_step`; later let a model-backed analyst propose diagnostic or method changes as well as plugin-generated alternatives such as replicate, diagnose noise, refine bounds, or stop. The plugin and charter determine which proposals are valid for execution.
4. Produce a structured decision: `run`, `stop`, or `escalate`; evidence references; competing explanations; alternatives considered; rationale; the observation that would discriminate between explanations; expected learning or improvement; stop assessment; and uncertainty. A stop must state which criterion was met.
5. Validate the chosen plan against the plugin, charter, remaining budget, parent-manifest digest, source fingerprints, and allowed execution profile. Only then invoke the trusted runner.
6. Persist the decision and run outcome before selecting another action. Use idempotent run IDs and recovery rules so a crash or retry cannot launch the same approved step twice.

Use project-local append-only JSONL or SQLite for the campaign ledger. MLflow is the measurement source; the ledger is the decision source. A GitHub issue is a readable summary, not the sole source of run data. Record failed and rejected decisions as well as successful runs.

## Decision policy and model-backed extension

Start with a deterministic policy that can use the full campaign history, remaining budget, and stop criteria. This proves autonomous control without introducing model variability. The initial adapter may consume the existing P0/P1 suggestion, but a policy with only one possible run action has limited research judgment. Extend the project plugin contract with optional candidate-action generation and strict action validation before claiming broader methodology adaptation.

For questions that require scientific judgment, add a model-backed analyst behind the same structured decision interface. Give it a bounded evidence packet containing metrics, reports, selected plots or diagnostics, controls, and known limitations. Require it to state competing explanations and propose experiments that distinguish them. Record model/provider ID, prompt and schema versions, input evidence IDs, output, rejected alternatives, and reviewer findings. The model must not supply executable shell commands or bypass plugin/charter checks. It uses accumulated evidence to change recommendations; it does not train its weights unless a separate learning system is deliberately built.

Codex can provide the reasoning harness for this analyst and optional focused reviewers. An interactive Codex session can first exercise the loop with a researcher supervising it; a durable unattended campaign needs a programmatic integration and the factory's own persistent ledger, authorization checks, and recovery logic. Markdown role files provide guidance but do not launch independent agents. A model's ability to suggest a novel diagnostic is useful only when the project can either express it through a validated experiment interface or route the required code change to researcher review. Do not equate selecting among a fixed menu with unrestricted methodology adaptation.

## Implementation sequence and gates

### 0. Preserve the current workflow

Freeze the current P0/P1 baseline and record their local MLflow run IDs and Git revisions. Decide whether the two pending follow-up plans will run under the existing exact-plan gate or be superseded. **Any change to factory or plugin Python source invalidates those drafts' code fingerprints; regenerate them after implementation.** Keep historical plans and manifests readable. Pin P0/P1 to a tested framework version before a delegated campaign, since they currently declare a compatibility range.

**Gate:** existing `plan`, `approve`, `run`, and historical-run review continue to work; no campaign command executes without a charter.

### 1. Add charter, ledger, and read-only decisions

Implement a charter schema, validation, approval digest, campaign status, evidence snapshot, and append-only decision ledger in the factory. Add CLI operations such as `campaign draft`, `campaign approve`, `campaign status`, and `campaign step --propose-only`. Keep each problem's files under its own repository.

**Gate:** replay P0/P1 manifests to produce reproducible `run`, `stop`, or `escalate` decisions without executing anything. Reject a modified charter, a changed source digest, malformed metrics, a missing parent manifest, and a mismatched MLflow record.

### 2. Add bounded delegated local execution

Connect the coordinator to the existing plan validator and local runner. Atomically reserve each step and decrement campaign-wide budgets before execution; reconcile actual usage afterward. Provide `campaign run`, `campaign resume`, and `campaign stop`. Fail closed after an interrupted run until its state is reconciled. Keep exact-plan approval as an option for campaigns without delegated execution.

**Gate:** one charter approval permits only in-scope local runs. No run starts after budget exhaustion, after a stop, or when the plan, plugin code, data reference, or execution profile differs from the approved scope. A retry does not duplicate an MLflow run.

### 3. Test decision quality with P0 and P1

For **P0**, replay the seed-7 baseline and subsequent local refinement. Confirm that the coordinator uses prior metrics, accounts for stochastic variation, and stops at a charter target or resource limit. Test a regression case where the latest run is worse than the campaign best: the policy must retain both facts rather than silently treating the latest point as the best incumbent.

For **P1**, replay the seed-17 Ackley baseline (best objective about 3.1426), then verify that an allowed global method change is considered. Add at least one alternative candidate, such as an independent uniform replicate or a diagnostic run, so the coordinator makes a reviewable choice rather than merely applying the predeclared 1.0 threshold. Test plateau, conflicting seeds, target reached, and insufficient budget. These synthetic tests validate workflow decisions, not general optimizer superiority.

**Gate:** decision records cite the evidence that changed the chosen method or stopped the campaign. Replay with the same evidence produces the same deterministic decisions. Independent seeded runs support any performance claim; a single best point does not.

### 4. Automate experiment tickets and final reports

Generate a project-local Markdown issue draft for each decision. Separate **observed MLflow result**, **proposed change**, **authorization**, and **outcome after execution**. Include run and plan IDs, hashes, parameters, metrics versus parent and baseline, artifact checks, Git revisions, rationale, uncertainty, and stop status. Publish or update GitHub issues only if the charter authorizes that external write; never publish raw private data or assume a local MLflow URL is accessible to GitHub readers.

**Gate:** a completed run's issue and final campaign report agree with the manifest and MLflow. A rejected or stopped decision has a reason and no fabricated run result.

### 5. Add model-backed judgment only where it earns its place

Evaluate a Codex-backed analyst on a fixed set of P1 evidence snapshots and later on a more diagnostic problem with multiple plausible failure causes. Ask it to compare the optimizer with a matched-budget baseline, distinguish noise from a stable performance gap, and propose tests whose possible outcomes separate competing mechanisms. Compare its proposals with the deterministic policy for validity, information gained, cost, and ability to revise a methodology from new evidence. Keep a deterministic validator and human escalation for novel code, remote work, or widened authority.

**Gate:** model suggestions are structured, traceable, and either validated or rejected. The coordinator remains able to stop and recover if the model or provider is unavailable. Model output never runs directly.

## Definition of done for the first agentic milestone

- A researcher approves one P0 or P1 charter with explicit goal, scope, budget, and stop conditions.
- The coordinator completes at least two local iterations without a new human decision **only when each plan stays inside that charter**, or stops earlier for a recorded reason.
- Each choice names the evidence used, alternatives, remaining budget, and expected purpose. Stop and escalation decisions are as auditable as run decisions.
- Every run has matching local files, MLflow parameters/metrics/artifacts, plan and charter hashes, source revisions, and campaign lineage.
- Budget, code-change, malformed-evidence, missing-plugin, duplicate-resume, and out-of-scope-action checks prevent execution.
- The final report explains what was learned about the benchmark, what remains uncertain, and why the coordinator stopped. GitHub tickets distinguish plans from actual MLflow results.

This milestone establishes delegated research control on small local problems. It does not imply that the coordinator can infer an unknown physical mechanism or that a single optimization run establishes method quality. Those claims require richer diagnostics, controls, replication, and eventually a model-backed analyst evaluated on research-specific evidence.
