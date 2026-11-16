# Demo mode

Demo mode replays a 2025 day on Today (`/?demo=1`): a replay-day picker, four demo cases and a
Reset. It runs on Innova's **live** package, read from the local files under `DATA_DIR`, with one
env setting (`DEMO_REAL_DATA=true`). Nothing in the demo writes to the ERP or
Cyberplan, nothing is sent, and the audit log stays append-only.

## What the demo shows

- **Replay window:** every 2025 day, cut at the package's `export_date` and today.
- **Anchor day:** `DEMO_ANCHOR_DAY=YYYY-MM-DD` if set (must be inside the window), else the
  window's busiest day of announced delay emails (ties: the earliest).
- **Demo cases**, picked from the day runs by fixed rules, never hard-coded: starting at the
  anchor, then the busiest days (at most 10 days scanned), each role takes the first matching
  item of the day's ranking:
  - *announced*: a supplier email with a draft (link not by hand);
  - *predicted*: a predicted-late line (our estimate);
  - *high_customer_impact*: the High item with the most customer lines late;
  - *accept*: an `accept` proposal that hits no demand.
  A role with no match is listed under "no case found" in the panel instead of failing.
- **Reset:** appends one marker row to the audit log naming the demo cases; their earlier
  decisions are hidden from the decision log and the Today export. No row is changed or deleted.
- **Badge:** "Dati reali" / "Real data" on the live package in demo mode (top bar and demo
  panel). The generated test fixtures show "Dati sintetici" / "Synthetic data".
- **Logs** carry counts and event keys only (`announced-22`), never a supplier, customer or
  person name; the case labels have no names either.

## Settings (env only, no UI toggle)

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_REAL_DATA` | `false` | `true`: demo mode on the live package (manifest `"synthetic": false`); `make env PROFILE=silver` sets it. `false`: the demo endpoints answer 409 on the live package |
| `DEMO_ANCHOR_DAY` | unset | the demo's first day; unset = the busiest 2025 day |

Both are read by the agent at start (restart it after a change).

## On the live package

`DATA_DIR` points at the live package, read-only: a local copy of it (`docs/setup.md` §3) or
the nightly output's `current` folder (`docs/reference/deploy/innova-onprem.md` §5, `docs/reference/nightly.md`),
which holds the contract package (`contract/MANIFEST.json` with `"synthetic": false`).

```bash
cd ~/Innova-TeamRedBull
make env                          # once: writes .env with fresh secrets
# in .env (or exported in the shell):
#   DATA_DIR=/path/to/output_root/current
#   DEMO_REAL_DATA=true
#   DEMO_ANCHOR_DAY=2025-06-16          # optional; omit for the busiest 2025 day
#   LLM_PROVIDER=fake                   # no LLM needed for the demo
make contract-check DATA_DIR=/path/to/output_root/current
make dev
make create-admin EMAIL=you@innova.example NAME='Your Name'   # first time only
open "http://localhost:3000/?demo=1"
```

Check before showing it: the top bar says **Dati reali**, the panel lists the four cases (or
says which role has no case on the scanned days), and Reset brings you back to the anchor day.
To end the demo, set `DEMO_REAL_DATA=false` (or remove it) and restart: the demo endpoints refuse
the live package again (409) and the badge goes away.

## In the tests

The tests never use real data. The live-package path is tested on a copy of the generated test
fixtures whose manifest says `"synthetic": false` (`system/agent/tests/test_demo_real_data.py`);
`make test-e2e` runs the demo e2e on the fixtures.
