"""`innova-agent evidence ...`: registered by `cli.build_parser`."""

import argparse


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("evidence", help="evidence simulations on a contract package (aggregates)")
    p.set_defaults(func=_not_ready)


def _not_ready(args: argparse.Namespace) -> int:
    raise NotImplementedError("evidence is being built")
