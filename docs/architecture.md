# Architecture

The factory and each research problem live in separate Git repositories. A
multi-root workspace can show them together without mixing their histories.
The active schema 2 flow is:

```text
research goal + initial data + budget + authority
  → validate charter and measurement contract
  → researcher approves exact version and code hashes
  → generic policy reads accumulated observations
  → validate proposed input against bounds and budget
  → invoke one local measurement command
  → validate response → local evidence + MLflow
  → repeat or stop
```

The factory owns the CLI, schema validation, random, Gaussian process, and
Codex decision adapters, execution gate, ledger, and MLflow recording. The
problem repo owns its measurement implementation, scientific directions,
initial data, charter, and interpretation. A new problem does not define a
plugin class, register an entry point, or write a campaign state machine.

The measurement command is a fixed argv vector in `research-factory.toml`.
The default script receives request and response JSON paths. The request
contains only controllable inputs. The response contains observations. The
runner checks finite numeric values and a matching measurement ID. Approval
pins the charter and executable inputs. Failed or interrupted work blocks
further execution until reviewed.

The decision policy sees accumulated observations and can propose the next
input. The Codex policy can also propose stopping. No policy can extend its
own authority, edit the measurement code, or change the budget. The current
local command is trusted project code and is not isolated from the network at
an operating system level; use only reviewed local measurement code. A blind
simulator benchmark must put the oracle beyond the decision model's file
access, not merely omit its formula from the prompt.

Schema 1 charters and the plugin-based exact-plan path are historical. They
remain available in Git history for old runs; new campaigns use schema 2.
