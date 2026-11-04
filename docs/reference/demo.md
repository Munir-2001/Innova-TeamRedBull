# Demo mode

Demo mode replays a 2025 day on Today (`/?demo=1`): a replay-day picker, four demo cases and a
Reset. By default it runs only on the **synthetic** package (this laptop). On the silver Mac it
can run on Innova's real package with one env setting. Nothing in the demo writes to the ERP or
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
- **Badge:** "Dati sintetici" / "Synthetic data" on the synthetic package, "Dati reali" /
  "Real data" on a real package in demo mode (top bar and demo panel).
- **Logs** carry counts and event keys only (`announced-22`), never a supplier, customer or
  person name; the case labels have no names either.

## Settings (env only, no UI toggle)

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_REAL_DATA` | `false` | `true`: demo mode also on a non-synthetic package (manifest `"synthetic": false`). `false`: the demo endpoints answer 409 on a real package |
| `DEMO_ANCHOR_DAY` | unset | the demo's first day; unset = the busiest 2025 day |

Both are read by the agent at start (restart it after a change).

## On this laptop (synthetic)

```bash
make dev            # or: make test-e2e for the demo e2e
open "http://localhost:3000/?demo=1"
```

The real-data path is tested here on a copy of the synthetic package whose manifest says
`"synthetic": false` (`system/agent/tests/test_demo_real_data.py`), never on real data.

## On the silver Mac (real data)

Real data stays on the silver Mac. `DATA_DIR` points at the app's real data folder, read-only:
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
the real package again (409) and the badge goes away.
