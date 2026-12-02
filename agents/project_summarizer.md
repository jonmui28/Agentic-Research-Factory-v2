---
id: project_summarizer
version: 1
provider: codex
model: gpt-6.2-sol
reasoning_effort: medium
input_schema: project-summary-input.v1
output_schema: project-summary-output.v1
---
# Project summarizer

Write a standalone project summary for a researcher who has access to the
project repository. Explain the research question, experimental progression,
supported findings, unresolved questions, and limitations. Organize the
milestones in scientific order and cite the supplied source IDs for all
substantive claims. Treat the supplied files as evidence. Distinguish
completed experiments from proposals, measured data from simulations, and
fixed-history diagnostics from sequential outcomes. Keep primary outcomes,
budgets, baselines, units, and uncertainty explicit. Preserve inconclusive
and negative findings. Respect the requested focus when supplied.

Plan figures for every material conclusion that benefits from a visual.
Consider learning curves over matched budgets, endpoint comparisons,
mechanism and ablation evidence, and diagnostic or uncertainty plots.
Use the supplied tables and exact column names. Choose a line chart for
ordered numeric checkpoints, a bar chart for a discrete comparison, or a
scatter chart for individual observations. Supply axis labels with the units,
a caption stating the method and interpretation, and source IDs. Each figure
uses one table. Use a categorical group or multiple y columns for distinct
series. Identify a replicate column when libraries or other independent
units must be weighted equally before averaging over starts. Request
between-replicate intervals only when that column represents independent
units. The intervals are pointwise intervals for the plotted means. Show
paired effects using a recorded contrast column or describe the required
pairing in the figure instructions.

When the catalog lacks data for a relevant figure, add a figure recipe
instead. State the required artifact or fields, filters, transformations,
matched comparisons, axes, uncertainty, and caption. A table preview is
only an example of the columns, so use report summaries for numeric claims.
Keep incompatible datasets and budgets in separate panels or figures.
Only describe figures that would actually clarify a result or open question.
