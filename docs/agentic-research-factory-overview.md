# Agentic Research Factory overview

**Snapshot:** November 29, 2026 · factory version 0.5.0 · generic campaign
charter schema 2.

Agentic Research Factory coordinates bounded, sequential research
measurements. The researcher defines the goal, controllable inputs, observed
outputs, starting data, budget, and authority in a charter. The framework
validates and pins that charter, chooses one input at a time, calls a local
measurement operation, records the evidence, and decides whether to continue.

Each research problem has its own repository. It contains the scientific
definition, measurement code, charter, and history. The factory repository
contains reusable orchestration and policy adapters. `init-problem` creates
the problem structure without a Python plugin. P0 and P1 now include draft
schema 2 charters and measurement scripts; their earlier plugin code and
schema 1 charters remain as historical material. The new campaigns are not
approved or run.

The optional `measurement draft` command uses Codex to turn project-local
text directions and reference code into a reviewable measurement script. It
does not execute that script or approve a charter.

The generic policies are seeded random search, Gaussian process expected
improvement, and Codex structured decisions. The Gaussian process adapts its
proposal to measured objective values. Codex can reason over the accumulated
observations and propose a bounded next input or an evidence-based stop.
Neither policy changes executable code or the approved scope. A meaningful
mechanism study would need a charter with appropriate observations and
diagnostic authority; model reasoning alone cannot establish causality.

The proposed P2 fits the same interface: only `x2` is controllable, `x1` and
`y` are observed, and the hidden fixed relation between `x2` and `x1` is in
the measurement operation. An initial CSV can contain 10 measured triples;
a 60 total measurement cap leaves 50 sequential decisions. A separate
simulator or instrument implementation supplies each response. The factory
does not need a P2 plugin or P2 campaign branch.

Approval is required before campaign execution. It pins the charter,
measurement code, configuration, and initial dataset. Each step has a local
decision, request, response, result, and MLflow run. Stopped, failed, or
interrupted campaigns do not silently resume. An approved campaign can publish
an issue labeled `experiment` in its problem repo with the progress summary
and links to MLflow results. See [GitHub experiment records](experiment_tracking.md).

See [creating a problem](creating_problem.md), [campaign charters](campaign_charters.md),
and [architecture](architecture.md) for the operational contract. The old
exact-plan workflow and its historical results remain in the P0/P1 Git
histories. Remote execution and SSH are not part of schema 2 authority yet.
