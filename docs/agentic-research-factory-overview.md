# Agentic Research Factory: System Overview

**Implementation snapshot:** framework version 0.3.0, plan schema version 3.

## Executive summary

The Agentic Research Factory (ARF) is a reusable workflow for turning a structured research request into a reviewed, bounded experiment; requiring a person to approve the exact plan; running trusted problem-specific code; and preserving a traceable record of the result. Its goal is to make experimental work more explicit, reviewable, reproducible, and repeatable.

The factory separates shared workflow controls from scientific problem code. The framework handles request intake, plan construction and validation, exact-plan approval, execution gating, run records, and MLflow tracking. Each research problem lives in its own Git repository and contributes an installed Python plugin that defines the objective or data, permitted methods, protocol checks, trusted runner, metrics, and interpretation.

The implemented system is a local prototype. Its named agents are deterministic Python roles, not independent LLM agents. The request is treated as data and is never executed as code. The runner invokes only the selected installed plugin after plan validation and approval. A follow-up experiment can use a completed run as evidence, but it creates a new plan and requires new approval.

The scientific workflow starts with a hypothesis and a protocol that specifies how to test it. A researcher reviews the design, then uses the recorded results to judge the hypothesis and decide what to test next. The factory preserves the evidence needed to trace both decisions.

The next milestones are to reproduce a known experiment on a second compute host and to support studies with baselines, replicates, and versioned inputs. Both build on the same reviewed plan and run record. [Go-forward roadmap](#go-forward-roadmap)

## Scientific approach

ARF models an experiment as a controlled cycle rather than as an open-ended agent instruction:

1. **Make the question explicit.** A Markdown request supplies a hypothesis, proposed method, constraints, and an experiment identifier. Intake preserves these fields and flags missing required information.
2. **Check fit and feasibility.** The problem plugin reviews whether the requested method belongs to that problem and whether the evaluation budget is within its limits. A generic reviewer also checks required fields, plugin availability, and the factory's evaluation ceiling.
3. **Specify the protocol.** The plugin turns the request into structured fields such as experiment ID, method, trial count, seed, bounds or algorithm, resource limits, metrics, and expected outputs. Problem-specific checks validate executable settings.
4. **Review before execution.** The factory assembles a plan and records the review result. An eligible plan is only eligible for approval; it is not yet authorized to run.
5. **Approve the exact plan.** A researcher reviews the plan and types its required approval phrase. The approval record binds to a SHA-256 digest of the plan file. Any plan change invalidates that approval.
6. **Run trusted experiment code.** The CLI revalidates the plan and source fingerprints. The runner checks approval and any parent evidence, then calls the installed problem plugin with the structured protocol and an output directory.
7. **Record and interpret results.** The plugin writes raw results and returns finite numeric metrics. The plugin's analysis method creates a report; the factory writes a manifest and logs corresponding parameters, metrics, tags, and artifacts to MLflow.
8. **Propose the next test.** For a follow-up, the problem plugin receives the completed run's metrics and parameters and returns a structured suggestion. That suggestion is reviewed into a fresh plan, and the cycle returns to human approval.

Each protocol records a seed and a trial budget. The factory validates a maximum of 2,000 requested evaluations, and a plugin can set a lower limit. The trusted plugin is responsible for honoring the budget during execution. A successful run includes a CSV and finite numeric metrics.

## System architecture

~~~mermaid
flowchart LR
    Researcher["Researcher"] --> Request["Markdown request<br/>hypothesis, method, constraints, experiment ID"]
    Request --> CLI["research-factory CLI<br/>plan / approve / run"]
    CLI --> Intake["Research intake<br/>deterministic parser"]
    Intake --> Methods["Methods reviewer"]
    Methods --> Designer["Experimental designer"]
    Designer --> Reviewer["Plan reviewer"]
    Plugin["Installed problem plugin<br/>review · design · checks · run · analyze · suggest"] -. "trusted problem-specific logic" .-> Methods
    Plugin -.-> Designer
    Plugin -.-> Reviewer
    Reviewer --> Draft["Project plans/<br/>plan JSON"]
    Draft -->|"review and approval phrase"| Researcher
    Researcher --> Approval["Approval sidecar<br/>plan SHA-256 + time + local account"]
    Draft --> Gate["Execution gate<br/>revalidate plan, code, approval, parent"]
    Approval --> Gate
    Gate --> Runner["Local runner"]
    Runner --> PluginRun["Plugin runner(protocol, output_dir)"]
    Runner -->|"start tracking run"| MLflow["Local MLflow<br/>SQLite tracking DB + artifacts"]
    MLflow -->|"assign run ID"| Runner
    PluginRun --> RunFiles["Project run directory<br/>plan · approval · results.csv<br/>report · manifest"]
    RunFiles -->|"record metrics and artifacts"| MLflow
    Git["Factory Git repo +<br/>problem Git repo"] -->|"revisions and dirty flags"| RunFiles
    Git -. "manual commit / push / review" .-> GitHub["GitHub remotes"]
    RunFiles --> Followup["Optional follow-up context<br/>metrics, parameters, manifest hash"]
    Followup -->|"plugin suggestion"| Plugin
    Followup -->|"new draft; approval required again"| CLI
~~~

**Boundary note:** The request describes what to study; the installed plugin contains the executable scientific method. The factory does not convert arbitrary request text into shell commands or generated executable code. Plugins are trusted installed Python code, however; the current runner does not isolate a plugin in a separate security sandbox.

## Components and agent roles

The term “agent” refers to a focused role in the workflow. Role instructions under the repository's agents directory document the tasks and output contracts. At runtime, the current implementation uses deterministic Python functions and calls into the selected plugin; it does not load those Markdown files as prompts for a model.

| Role or component | Responsibility | Implementation and output |
| --- | --- | --- |
| CLI coordinator | Routes plan, approve, run, plugin-list, and problem-scaffold commands; resolves the project root and checks project configuration. | Python argparse CLI. The project root is inferred from the request or plan's Git repository, or supplied with --project-dir. |
| Research intake | Extracts hypothesis, proposed method, experiment ID, and constraints; reports missing fields. | Deterministic Markdown-heading and Experiment-field parser in intake_agent. It does not infer arbitrary prose. |
| Methods reviewer | Checks the method against an installed problem plugin and verifies required fields and the trial budget. | methods_reviewer_agent combines generic checks with plugin.review_methods. |
| Experimental designer | Converts intake and any follow-up suggestion into a structured protocol. | experimental_designer_agent calls plugin.design_protocol. |
| Plan reviewer | Checks hypothesis, plugin and method match, bounded budget, follow-up parent linkage, approval requirement, and problem-specific protocol rules. | plan_reviewer_agent combines generic checks with plugin.protocol_checks; it marks eligibility but never grants approval. |
| Next-step proposer | Uses a completed run to propose one bounded follow-up and explain what it will test. | Used only for a follow-up; delegates to plugin.suggest_next_step. A suggestion cannot execute directly. |
| Human researcher | Judges whether the plan is scientifically appropriate and approves that exact revision. | Runs the approve command and types APPROVE followed by the plan ID. |
| Local execution | Enforces the approval gate, verifies inputs and lineage, invokes the selected plugin, and records completion or failure. | run_approved_plan. It accepts structured protocol data, not request-supplied commands. |
| Results analyst | Summarizes metrics within the problem's stated scope and limitations. | Delegates to plugin.analyze_results; writes report.md. |
| Record keeper | Keeps local artifacts and the tracking record associated with one run ID. | Implemented in the runner and MLflow adapter rather than as a separate autonomous process. |

## Technical lifecycle

### 1. Project and plugin discovery

A problem project is an independent Git repository and Python package. It registers an entry point in the research_factory.problems group. The factory discovers installed entry points, validates the plugin interface, rejects duplicate experiment IDs, and matches the request's Experiment field to the project configuration in research-factory.toml. Generated projects can pin the exact factory version in that configuration.

A plugin provides an experiment_id, scope_note, max_evaluations, and six operations:

- review_methods(intake, trials)
- suggest_next_step(previous_run)
- design_protocol(intake, methods_review, trials, seed, suggestion)
- protocol_checks(intake, methods_review, protocol, suggestion)
- run(protocol, output_dir)
- analyze_results(metrics, plan)

The plugin owns the problem-specific objective or data path, algorithm, method checks, metric definitions, protocol details, and scientific interpretation. This keeps the framework generic while allowing separate projects to version their methods independently.

### 2. Draft and review

The plan command reads a request file, resolves the project root, checks the configured experiment ID, and writes a JSON draft using schema version 3 in the project's plans directory. An available plugin is one of the checks for approval eligibility. The CLI supports a default of 250 trials and seed 7; trials must be from 1 through 2,000, and seeds must be nonnegative 32-bit signed integers.

A plan records its ID and UTC creation time; the original request text; intake and methods-review results; structured protocol; plan-review checks; optional parent-run context and follow-up suggestion; campaign and iteration lineage; approval state; scope note; and SHA-256 fingerprints of framework and problem Python source. The plan is a reviewable intermediate artifact, not an instruction to execute immediately.

The approve and run commands reload the plan from the selected project's plans directory and recompute its intake, plugin review, protocol, plan review, lineage, scope, and code fingerprints. Plans must match the installed project plugin. Obsolete plan schemas must be redrafted.

### 3. Exact-plan approval and execution gate

To approve an eligible plan, type `APPROVE <plan-id>` when the CLI prompts. The sidecar records the plan ID, SHA-256 of the plan file, UTC approval time, and local account name. Any byte change requires fresh approval. A change to validated plan contents or the captured Python sources can also invalidate the draft and require regeneration.

For a follow-up, the plan includes a hash of the parent run manifest. Before execution, the runner confirms that the parent manifest still exists, its digest matches, and its recorded run ID, experiment ID, status, metrics, parameters, campaign, and iteration match the evidence included in the plan.

Once those checks pass, the runner selects the plugin by experiment ID and calls plugin.run(protocol, output_dir). The framework checks that the plugin returned a nonempty mapping of finite numeric metrics and wrote results.csv. A plugin failure or invalid output causes a FAILED manifest and error.txt where possible, and the tracking run is tagged as failed.

### 4. Run records and reproducibility

The MLflow run ID is also the local run directory name: runs/<run-id>/. A successful run contains:

- `plan.json` and `approval.json`, snapshots of the parsed plan and approval record. The approval digest refers to the original draft file bytes.
- results.csv, the plugin's raw result table;
- report.md, the plugin's scoped analysis;
- manifest.json, tying the run to approval, source revisions, dirty-state flags, configuration, metrics, timestamps, files, experiment ID, and campaign/iteration/parent lineage.

The manifest records both the framework and problem Git revisions and whether each repository was dirty when the run started. The plan's code fingerprints cover Python source files in the framework package and plugin package. These complement one another: Git identifies repository revisions and dirty state; code fingerprints detect executable-source changes between plan creation and execution.

The run record improves auditability, but is not a complete environment capture. Dependency lock state, external datasets, hardware details, and any plugin-specific inputs must be recorded by the project where needed for reproducibility.

## External systems and repositories

| System | Use in the current design | Integration status |
| --- | --- | --- |
| Factory Git repository | Versions shared orchestration, validation, approval, tracking, scaffolding, and docs. | The run manifest records its revision and dirty state. |
| Problem Git repository | Versions one problem's definition, plugin code, protocol, requests, and history. | The run manifest records its revision and dirty state. Each problem is installed into the same Python environment as the factory. |
| GitHub | Hosts Git remotes for code review, collaboration, and publication. | No GitHub API or automatic push is called by plan or run. Commits, pushes, and pull requests are deliberate repository workflows. Generated plans, runs, and MLflow state stay project-local and should be Git-ignored. |
| MLflow | Tracks experiment runs, parameters, metrics, tags, and artifacts. | The current adapter creates a project-local SQLite database at mlflow/tracking.db and a local artifact directory under mlflow/artifacts. It does not require a remote tracking server. |
| Python package environment | Installs the factory and problem plugins. | Plugin discovery uses installed Python package entry points; plugins must be installed in the same environment. |
| Local filesystem | Stores requests, drafts, approvals, run outputs, and MLflow data. | Each problem's project root owns its plans/, runs/, and mlflow/ directories. |

MLflow records the experiment ID, trial count, seed, protocol parameters (including search bounds or algorithm when present), source revisions, approved plan hash, metrics, artifacts, and workflow / lineage tags. The MLflow run ID is shared with the local output directory and manifest. Failed runs preserve available error and run artifacts where possible.

## Operational commands

Typical use from an installed environment:

~~~powershell
research-factory plugins
research-factory plan --request <path-to-project-request.md>
research-factory approve --plan <project-root>\plans\<plan-id>.json
research-factory run --plan <project-root>\plans\<plan-id>.json
~~~

Use the init-problem command to scaffold a new independent project repository. The scaffold creates local Git structure and a starter plugin; it does not create a GitHub remote or execute experiments. See [creating_problem.md](creating_problem.md), [plugin_contract.md](plugin_contract.md), and [architecture.md](architecture.md) for related project guidance.

## Current scope and limitations

- **Execution on the machine running the CLI.** Manual SSH authentication to Penn Locust has been verified separately. The proposed remote execution workflow appears in the roadmap below.
- **Deterministic workflow roles.** No LLM-backed planning or autonomous multi-agent runtime is configured. Intake is based on a structured Markdown template; plugin behavior defines the meaningful scientific checks.
- **Problem-specific rigor.** The framework can enforce explicit checks and limits, but only the project plugin can express domain-specific constraints. A green plan review is not proof of methodological validity.
- **Trusted plugins.** The runner calls installed Python plugin code in-process. Requests are treated as data, but plugins are trusted code and are not isolated by a security sandbox.
- **Local tracking.** MLflow uses project-local SQLite and file artifacts by default. There is no shared tracking service, scheduler, or remote artifact store configured.
- **Repository operations are manual.** GitHub publication and reviews are not automatic, and run artifacts are not automatically committed.
- **Prototype budgets.** Each plugin may impose a smaller maximum; the factory-wide ceiling is 2,000 evaluations per run.

## Go-forward roadmap

The milestones below are proposed. Start with an existing deterministic benchmark on a second host to exercise the execution and recording path. Then use the same path for a study with multiple conditions, pinned data, and replicated measurements.

### 1. Define the experiment and execution contracts

Version the protocol and result formats before adding another execution backend. In the proposed plan, record the experiment design, dataset version and checksum, factory and plugin revisions or immutable build IDs, dependency lock or image digest, and the version or digest of the selected execution profile. Include the requested workload and resource limits in the approval digest. A change to the selected host profile, input version, code, environment, or limits requires a new reviewed approval.

Keep the project plugin responsible for scientific validation, output schemas, and interpretation. Add an execution interface for preflight, submission, status, cancellation, and artifact collection. Have the local and remote implementations return the same result format so analysis, tracking, and follow-up planning can use either. Preserve existing local workflows and keep historical plans and manifests readable.

**Milestone check.** The existing P0 or P1 benchmark completes through the local execution interface. A change to an approved input digest or execution profile is rejected before the experiment starts.

### 2. Run the same benchmark on one remote compute host

Use a configured SSH execution profile for the first pilot, with a verified host key and a designated working directory. Penn Locust is a candidate because manual authentication has already succeeded. Confirm the approved compute path, available environment, and scheduler requirements before running a workload. If Locust requires scheduled jobs, use its login host for staging and submission and run the experiment on an allocated compute node.

1. **Preflight and stage.** Reserve the run ID on the coordinator. Stage the exact approved plan bytes, approval record, and a manifest of the pinned code, environment, and inputs in a per-run remote directory. Verify those identifiers and the approved resource profile before launch.
2. **Submit and monitor.** Invoke a fixed worker entry point for the installed problem plugin. Use a scheduler adapter where required and record the scheduler job ID or worker handle alongside the factory run ID. Persist upload, submission, execution, and collection status so a disconnect can be reconciled. Use the run ID as a stable submission key. If the outcome of submission is unclear, reconcile it with the remote worker or scheduler before retrying. Apply the approved CPU, memory, GPU, wall time, and storage limits through the execution backend and scheduler as applicable.
3. **Collect and reconcile.** Retrieve the result table, metrics, logs, exit status, and runtime metadata. Check file digests and required outputs before finalizing the run. Record the host profile, job ID, executed revisions, input and environment digests, and any failure reason. The coordinator writes the local manifest and logs to MLflow under its reserved run ID, so the worker can operate without access to the coordinator's SQLite database. Make collection retryable if execution succeeds but the transfer fails.

~~~mermaid
flowchart LR
    Plan["Approved plan and pinned inputs"] --> Coordinator["Factory coordinator"]
    Coordinator -->|stage and submit| Host["Remote host or scheduler"]
    Host --> Worker["Compute worker<br/>installed experiment plugin"]
    Worker -->|outputs and execution metadata| Coordinator
    Coordinator --> Records["Project run manifest and MLflow"]
~~~

**Milestone check.** Approve separate local and remote plans for the same benchmark with equivalent scientific protocols, inputs, and seeds. Compare metrics and outputs using documented tolerances. Verify that a rejected preflight starts no job, a connection interruption can be reconciled without duplicate submission, a timeout or cancellation preserves the terminal status, and a failed download can resume under the same run ID. A successful run becomes eligible for follow-up once its outputs have been verified and its manifest is complete.

### 3. Support a more complex research study

Use a dataset-backed study that compares one method against a baseline. Extend the plugin contract and plan schema to express the following:

| Capability | What the plan or run should record |
| --- | --- |
| Dataset and split provenance | Dataset version and digest, split definition or split seed, preprocessing version, and the inputs used by each condition. |
| Comparisons and replicates | Baseline and candidate methods, parameter ranges, paired seeds or splits where appropriate, per-trial metrics, and the prespecified aggregation rule. |
| Scientific decision criteria | Primary metric, effect threshold or success criterion, uncertainty method, stopping rule, and how held-out evidence will be used where applicable. |
| Staged execution | Dependencies such as data preparation, training, and evaluation, with explicit stage inputs, outputs, and resource limits. Start with stages inside one plugin run. |
| Workload and compute budget | Total budget across conditions and repetitions, permitted parallelism, and limits on wall time, CPU, memory, GPU, and output size. Enforce limits through the runner or scheduler as applicable. |
| Analysis and follow-up | Per-condition results, aggregate estimates and uncertainty, failed trials or protocol deviations, and the evidence behind the next proposed test. Preserve the parent run and require fresh approval for the next plan. |

Use the declared experiment design to size the workload. Keep the existing evaluation ceiling for current plugins until a versioned budget policy can account for the total work across stages and replicates.

**Milestone check.** Complete one project-owned study with versioned inputs, a baseline, repeated trials, and an analysis that reports uncertainty and deviations. Reproduce a selected comparison from its manifest, then draft a follow-up whose rationale cites the recorded evidence.

### 4. Add model assistance and shared services where needed

Once the deterministic path handles the richer protocol, pilot model assistance for drafting protocols, spotting missing controls, and proposing follow-ups. Store the suggestion as reviewable plan input with its model identifier, prompt or template version, and cited evidence. Revalidate the stored suggestion with deterministic plugin checks and present it for human approval. Compare proposed designs with the deterministic baseline and domain review before expanding the model's role.

GitHub can distribute reviewed code revisions for remote workers. Keep publication in the repository review workflow and keep per-run artifacts in the tracking and artifact stores. Start with coordinator-owned MLflow and consider a shared tracking server and artifact store when multiple coordinators or collaborators need a common view.
