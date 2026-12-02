"""Versioned data exchanged by the research roles."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ResearchRequest(Contract):
    question: str
    context: str
    constraints: list[str]


class ResearchBrief(Contract):
    question: str
    hypotheses: list[str]
    constraints: list[str]
    open_questions: list[str]


class DraftDesign(Contract):
    methods: list[str]
    controls: list[str]
    primary_metric: str
    measurement_budget: int
    stopping_rule: str


class Review(Contract):
    verdict: Literal["ready", "revise"]
    findings: list[str]
    requested_changes: list[str]
    unresolved_questions: list[str]


class DesignRevision(Contract):
    previous_design: DraftDesign
    previous_review: Review


class DesignInput(Contract):
    brief: ResearchBrief
    available_methods: list[str]
    revision: DesignRevision | None


class ReviewInput(Contract):
    brief: ResearchBrief
    design: DraftDesign
    previous_review: Review | None


class Source(Contract):
    path: str
    sha256: str
    content: str


class MeasurementDirections(Contract):
    sources: list[Source]


class MeasurementDraft(Contract):
    script: str
    rationale: str
    assumptions: list[str]


class EvidenceItem(Contract):
    id: str = Field(min_length=1)
    kind: Literal["initial", "measurement", "comparison", "diagnostic"]
    details: dict[str, JsonValue]


class CandidateAction(Contract):
    id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    measurement_cost: int = Field(gt=0)
    parameters: dict[str, JsonValue]


class Evidence(Contract):
    schema_version: Literal[1]
    source: Literal["campaign", "replay"]
    question: str = Field(min_length=1)
    remaining_measurements: int = Field(ge=0)
    context: dict[str, JsonValue]
    evidence: list[EvidenceItem]
    actions: list[CandidateAction]


class Finding(Contract):
    claim: str
    evidence_ids: list[str]


class Analysis(Contract):
    findings: list[Finding]
    uncertainties: list[str]
    competing_explanations: list[str]


class MethodProposal(Contract):
    description: str
    measurement_cost: int


class Decision(Contract):
    action: Literal["propose", "ask", "stop"]
    candidate_id: str | None
    question: str | None
    rationale: str
    evidence_ids: list[str]
    expected_outcomes: list[str]
    method_proposal: MethodProposal | None


class ProposalRevision(DesignRevision):
    previous_decision: Decision


class ProposalInput(Contract):
    snapshot: Evidence
    analysis: Analysis
    revision: ProposalRevision | None
    open_proposals: bool


class ProjectSource(Contract):
    id: str
    path: str
    kind: Literal["context", "report", "summary"]
    excerpt: str


class ProjectTable(Contract):
    id: str
    path: str
    columns: list[str]
    example: dict[str, str]


class ProjectSummaryInput(Contract):
    project: str
    focus: str | None
    sources: list[ProjectSource]
    tables: list[ProjectTable]


class FigureFilter(Contract):
    column: str
    value: str


class ProjectFigure(Contract):
    title: str
    caption: str
    table_id: str
    kind: Literal["line", "bar", "scatter"]
    x: str
    y: list[str] = Field(min_length=1, max_length=6)
    x_label: str
    y_label: str
    group: str | None
    filters: list[FigureFilter]
    replicate: str | None
    interval: Literal["none", "t95"]
    evidence_ids: list[str]


class FigureRecipe(Contract):
    title: str
    instructions: str
    evidence_ids: list[str]


class ProjectSummaryOutput(Contract):
    overview: Finding
    milestones: list[Finding]
    findings: list[Finding]
    limitations: list[Finding]
    open_questions: list[Finding]
    figures: list[ProjectFigure]
    figure_recipes: list[FigureRecipe]


SCHEMAS: dict[str, type[Contract]] = {
    "research-request.v1": ResearchRequest,
    "research-brief.v1": ResearchBrief,
    "design-input.v2": DesignInput,
    "draft-design.v1": DraftDesign,
    "design-review-input.v2": ReviewInput,
    "design-review.v2": Review,
    "measurement-directions.v1": MeasurementDirections,
    "measurement-draft.v1": MeasurementDraft,
    "research-evidence.v1": Evidence,
    "research-analysis.v1": Analysis,
    "proposal-input.v3": ProposalInput,
    "experiment-proposal.v2": Decision,
    "project-summary-input.v1": ProjectSummaryInput,
    "project-summary-output.v1": ProjectSummaryOutput,
}

ROLE_CONTRACTS = {
    "research_intake": ("research-request.v1", "research-brief.v1"),
    "experimental_designer": ("design-input.v2", "draft-design.v1"),
    "plan_reviewer": ("design-review-input.v2", "design-review.v2"),
    "measurement_integrator": ("measurement-directions.v1", "measurement-draft.v1"),
    "results_analyst": ("research-evidence.v1", "research-analysis.v1"),
    "next_step_proposer": ("proposal-input.v3", "experiment-proposal.v2"),
    "project_summarizer": ("project-summary-input.v1", "project-summary-output.v1"),
}
