# Problem repository template

The `.tmpl` files in this directory are the canonical, packaged scaffold used by `research-factory init-problem`. The command renders them into a new independent Git repository. `src/package/` becomes `src/<project_slug>_problem/`.

Placeholders are `PROJECT_NAME`, `PROJECT_SLUG`, `PACKAGE_NAME`, `EXPERIMENT_ID`, and `FRAMEWORK_VERSION`. The command pins the generated package dependency and `research-factory.toml` to the installed factory version.

The generated plugin rejects method review and protocol approval until the project owner implements its checks, runner, analysis, and follow-up policy. It is a starting structure, not a scientific method. See `docs/creating_problem.md` for the complete workflow.
