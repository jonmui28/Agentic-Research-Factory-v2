# Architecture

The factory is a reusable Python package. Research projects are independent Git repositories and installable plugin packages. The factory discovers plugins through the `research_factory.problems` entry-point group. It holds no problem objectives, thresholds, or experimental algorithms.

```text
project request → intake → plugin methods review → plugin protocol design
                → factory plan review → exact-plan human approval
                → plugin run → project-local files and MLflow
                → plugin results analysis → next draft
```

The factory stores plans, approvals, runs, and MLflow state under the selected project's root. It infers that root from the request or plan Git repository, or accepts `--project-dir`. A run manifest records both factory and project Git revisions and dirty flags.

Request text is data. A plugin must explicitly validate methods, bounds, and resource limits. The runner invokes only installed plugin code after checking eligibility, plan consistency, and the approval hash. A follow-up plan also binds to the parent run manifest hash. Every iteration requires a new approval.

P0 and P1 are separate example research repositories. Their deterministic suggestion policies are located in their plugins. A later model-backed proposer can produce a suggestion, but the plugin's validation and exact-plan approval still apply. An SSH adapter can later use the same approved plan and write results into the same project-local record format.
