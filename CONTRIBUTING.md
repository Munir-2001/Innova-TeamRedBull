# How we work in this repo

## Branches

- **`main` is the project.** It always holds the latest working version, and `make test` passes on it. Nobody pushes to it directly; everything arrives through a pull request.
- **`dev` is where work merges.** Every pull request goes against `dev`; `dev` goes to `main` after a run-through.
- **One short branch per change**, made from `dev`, named after its kind:

  | Prefix | For |
  |---|---|
  | `feat/` | new behaviour |
  | `fix/` | a bug |
  | `perf/` | speed |
  | `docs/` | documentation only |
  | `chore/` | tooling, deps, cleanup |

  Examples: `feat/supplier-language`, `fix/draft-lock`.
- **Keep it small:** one topic, ideally under a day of work. Two unrelated changes means two branches.
- **Delete the branch after merge.** GitHub offers the button on the PR.

First time here? [docs/setup.md](docs/setup.md) gets you from a fresh clone to a running app and green tests.

## The flow

```bash
make hooks                                  # once per clone: the real-data guard before every commit
git switch dev && git pull                  # start from the latest dev
git switch -c fix/short-name                # your branch
# ... work, commit (conventional commits: feat: / fix: / docs: ...)
make test                                   # lint, mypy, pytest, vitest, playwright: must pass
git push -u origin fix/short-name
gh pr create --base dev                     # say what and why; link the issue (#12)
```

- **Review:** one teammate looks at the PR before merge.
- **Merge:** squash for a branch with small fixup commits; a merge commit when the individual commits matter, e.g. hashes quoted in issues.
- **Long-lived branches:** if your branch falls behind `dev`, rebase it (`git pull --rebase origin dev`) before asking for review. Never keep a branch for more than a few days.

## Rules that never bend

- **Live data stays out of git.** The app reads Innova's live data only from local files under `DATA_DIR`. No real Innova data, names, emails or item codes in code, tests, fixtures, logs or commit messages; tests use generated test fixtures. The only exception is the aggregates pack in `results/`, kept by team decision (3 Nov).
- **The real-data guard.** Run `make hooks` once per clone: the pre-commit hook runs `system/agent/scripts/check_no_real_data.py` on the staged files, and CI runs it on the whole tree (`make guard` does the same locally). An invented code it flags goes in `system/agent/scripts/synthetic_codes.txt`; a real one is replaced by an invented value.
- **The tool only advises.** Never write to the ERP or Cyberplan; never send email without a human click.
- **Decisions are deterministic code with tests.** The LLM only extracts and drafts, behind the provider interface; tests use the fake provider.
- **Every engine function takes `as_of`** and reads nothing known after it.
- **Record non-obvious choices** in `docs/reference/decisions.md` and progress in `docs/reference/progress.md`.
- **GitHub is the single source of truth.** Every change goes through a PR against `dev`; issues close only through merged PRs (#17).
- **Status lives in the GitHub issues.** Keep a status label and a "Current status" on each, with aggregates only.

## Current vs archive

- **Current** = everything outside `archive/`: reachable from an entry point (CLI, API route, web route, make target, nightly job, compose, Alembic), a test of such a file, or a living doc. The pipeline code (extraction, linking, engine, daily run) lives in `steps/sNN_*` and `steps/shared`, next to each box's page; the app (API, tools, assistant, web, infra) lives in `system/`. These two are the only folders that are built, linted and tested. Pipeline files are never split: a file serving several boxes goes to `steps/shared/` (or to the box of its entry point) and tags each function with `# Step N · <box>:`.
- **`archive/` is history.** New work never imports from it, and nothing builds, lints, type-checks or tests it. To bring something back, move it out with its tests in its own PR and drop its row from `archive/README.md`.
- **A new file gets a home in `docs/file-index.yaml`**; a new step of the pipeline gets an entry in its `steps/sNN_name/walkthrough.yaml`. Then `make step-docs` (and `make trace` after an engine change); `make test` fails while the generated pages are stale.
- To retire something, `git mv` it under `archive/parked/` (code that could come back, with a note on what would bring it back) or `archive/docs/` (superseded docs), and add a row to `archive/README.md`: old file, what it was, why, what replaced it, date.

## UI rules

Kept from the retired design brief (`archive/docs/DESIGN.md`):

- Standard shadcn/ui in the Vercel style: neutral palette, black/white primary, Geist fonts served locally (no CDN). No bespoke themed looks.
- Colour only carries state (on time, at risk, late, waiting). The tokens live in `system/web/src/app/globals.css`; a unit test checks their AA contrast in light and dark.
- Tables first; keyboard first (`j/k`, Enter, `g` chords, ⌘K); detail in a right-hand sheet.
- Every date is shown relative and absolute, in Italian working days. Every screen takes an `as_of` replay date.
- An element that shows no engine output and leads to no planner decision is removed (CLAUDE.md, "UI").

More context:
- `CLAUDE.md`: the full project rules
- `docs/README.md`: which document says what
- `docs/file-index.md`: every file and its home; `steps/`: the ten boxes of the process diagram
- `docs/reference/architecture.md`: how the pieces fit
