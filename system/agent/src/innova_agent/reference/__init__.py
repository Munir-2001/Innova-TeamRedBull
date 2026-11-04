"""The reference impact engine, ported from silver's `build_supply_demand_links.py` and
`build_impact_v0.py` (docs/silver/2026-10-30/pipeline). Phase 0 = the same outputs as those
scripts; improvements come after parity, each as its own step with tests.

Modules: `schema` (column lists and the config), `links` (events -> demands, as of the email
date), `allocate` (supply to demand), `impact` (per event: cover, delay, slack, proposal),
`run` (whole package -> impact_links / impact_events + checks).
"""
