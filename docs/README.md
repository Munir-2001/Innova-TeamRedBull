# Docs index

Start with **[team-guide.md](team-guide.md)**: each step from email to decision, with its input, code, output and command, plus the team checklist. Then **[architecture.md](architecture.md)** for the diagram and the code map.

## Living docs: read these

| Doc | What it answers |
|---|---|
| [architecture.md](architecture.md) | How the pieces fit; the file, test and command for each pipeline step |
| [repo-map.md](repo-map.md) | Every folder and file in the repo, one line each, with folder and data-flow diagrams |
| [handoff-2026-10-30.md](handoff-2026-10-30.md) | Data rules and the reference engine (§2, §3); wins over anything older |
| [agent-plan.md](agent-plan.md) | The approved build plan: engine, tools, pipelines, dashboard, assistant |
| [spec.md](spec.md) | The original domain rules (states, triggers, guards, drafting) |
| [data-contract.md](data-contract.md) | The tables the app imports. Part A comes from silver; Part B holds the app rules |
| [contract_v3_schema.md](contract_v3_schema.md) | Column list of the contract, generated from code |
| [data-dictionary.md](data-dictionary.md) | The real export layout (BOM, delay events, Cyberplan, links) |
| [ui-api-contract.md](ui-api-contract.md) | Every endpoint the web calls |
| [decisions.md](decisions.md) | Every non-obvious choice, dated |
| [progress.md](progress.md) | What was done when |

## How-tos

| Doc | For |
|---|---|
| [parity-kit.md](parity-kit.md) | Run the engine on a package and compare with silver's reference |
| [nightly.md](nightly.md) | The three nightly jobs, their config and how silver tests them |
| [demo.md](demo.md) | Demo mode, including real data on silver |
| [deploy/innova-onprem.md](deploy/innova-onprem.md) | Running the app at Innova (for IT) |
| [perf.md](perf.md) | The performance bench and its numbers |
| [label-score.md](label-score.md), [evidence-sims.md](evidence-sims.md) | Evidence tools: labelling scorer, replay / workload / what-if / value |
| [post-parity/](post-parity/) | The two engine fixes made after parity, with silver re-run commands |
| [presentation/](presentation/README.md) | Architecture picture, screenshots and the 3-minute demo path |

## Background

- [phase0-plan.md](phase0-plan.md): how the reference engine was ported and checked for parity.
- [ui-design-brief.md](ui-design-brief.md), [ui-guide/](ui-guide/): the UI brief and guide.

## Do not edit

- [silver/](silver/): exports from the silver Mac exactly as received. Add a new dated folder for a new export.
- [archive/](archive/): superseded docs and screenshot sets, kept for history.
