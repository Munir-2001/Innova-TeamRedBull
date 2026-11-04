# How we work in this repo

## Branches

- **`main` is the project.** It always holds the latest working version, and `make test` passes on it. Nobody pushes to it directly; everything arrives through a pull request.
- **One short branch per change**, made from `main`, named after its kind:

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

## The flow

```bash
git switch main && git pull                 # start from the latest main
git switch -c fix/short-name                # your branch
# ... work, commit (conventional commits: feat: / fix: / docs: ...)
make test                                   # lint, mypy, pytest, vitest, playwright: must pass
git push -u origin fix/short-name
gh pr create --base main                    # say what and why; link the issue (#12)
```

- **Review:** one teammate looks at the PR before merge.
- **Merge:** squash for a branch with small fixup commits; a merge commit when the individual commits matter, e.g. hashes quoted in issues.
- **Long-lived branches:** if your branch falls behind `main`, rebase it (`git pull --rebase origin main`) before asking for review. Never keep a branch for more than a few days.

## Rules that never bend

- **Synthetic data only.** No real Innova data, names, emails or item codes in code, tests, fixtures, logs or commit messages. The only exception is the aggregates pack in `results/`, kept by team decision (3 Nov).
- **The tool only advises.** Never write to the ERP or Cyberplan; never send email without a human click.
- **Decisions are deterministic code with tests.** The LLM only extracts and drafts, behind the provider interface; tests use the fake provider.
- **Every engine function takes `as_of`** and reads nothing known after it.
- **Record non-obvious choices** in `docs/reference/decisions.md` and progress in `docs/reference/progress.md`.
- **Status lives in the GitHub issues.** Keep a status label and a "Current status" on each, with aggregates only.

## Where things go

- **Running code, queries and config go in `system/`** (agent, web, infra, config, evals, silver). It is the only folder that is built, linted and tested.
- **`previous-materials/` is read-only history.** Never import from it and never add to it except to retire something; say why in its README.
- **A new business step gets a row in `docs/how-it-works.md`** (rule, code, test, screen); a new file gets a line in `docs/repo-map.md`.

## UI rules

Kept from the retired design brief (`previous-materials/design-tooling/`):

- Standard shadcn/ui in the Vercel style: neutral palette, black/white primary, Geist fonts served locally (no CDN). No bespoke themed looks.
- Colour only carries state (on time, at risk, late, waiting). The tokens live in `system/web/src/app/globals.css`; a unit test checks their AA contrast in light and dark.
- Tables first; keyboard first (`j/k`, Enter, `g` chords, ⌘K); detail in a right-hand sheet.
- Every date is shown relative and absolute, in Italian working days. Every screen takes an `as_of` replay date.
- An element that shows no engine output and leads to no planner decision is removed (CLAUDE.md, "UI").

More context:
- `CLAUDE.md`: the full project rules
- `docs/README.md`: which document says what
- `docs/repo-map.md`: every folder and file
- `docs/reference/architecture.md`: how the pieces fit
