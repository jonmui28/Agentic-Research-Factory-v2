# Research request

Experiment: toy-optimization

## Hypothesis

Uniform random search over the configured bounds can find a point near the known minimum of the synthetic quadratic objective.

## Proposed method

Use uniform random search: sample candidate x and y coordinates independently, evaluate the objective for each candidate, and keep the best observed point. Repeat with a fixed random seed so the run can be reproduced.

## Constraints

Run locally, use no external data or network access, and keep the evaluation budget below 2,000 candidates.
