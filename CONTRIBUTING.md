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
- **Record non-obvious choices** in `docs/decisions.md` and progress in `docs/progress.md`.
- **Status lives in the GitHub issues.** Keep a status label and a "Current status" on each, with aggregates only.

More context:
- `CLAUDE.md`: the full project rules
- `docs/README.md`: which document says what
- `docs/architecture.md`: how the pieces fit
