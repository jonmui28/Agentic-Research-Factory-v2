# Problem repository template

The `.tmpl` files in this directory are the packaged scaffold used by
`research-factory init-problem`. The command renders them into an independent
Git repository with a measurement script and a generic schema 2 charter.

Placeholders are `PROJECT_NAME`, `PROJECT_SLUG`, `EXPERIMENT_ID`, and
`FRAMEWORK_VERSION`. The command pins the configuration and charter to the
installed factory version.

The generated measurement script refuses to execute until the project owner
implements the operation. The project provides the measurement; the factory
provides approval, sequential decisions, logging, and stopping. See
`docs/creating_problem.md` for the complete workflow.
