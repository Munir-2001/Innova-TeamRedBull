"""The assistant panel on a delay event (docs/reference/agent-plan.md §4 flow 3, §7): rule-based
first.

A keyword router (`router.py`) maps the planner's question to a fixed tool sequence, the tools run
through the registry, a template (`templates.py`) renders the answer in Italian or English, and
the validator (`validate.py`) checks that every number in the text comes from a tool output. The
optional model loop (`llm_loop.py`, off by default) reuses the same validator and falls back to
these rules; a what-if is always computed by the tools.
"""
