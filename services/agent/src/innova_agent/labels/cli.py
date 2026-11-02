"""`innova-agent label-score`: registered by `cli.build_parser`."""

import argparse


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("label-score", help="score the hand-labelled email sample (aggregates only)")
    p.add_argument("--dir", type=str, required=True, help="folder with labelling_part*.xlsx")
    p.add_argument("--key", type=str, required=True, help="labelling_key.csv")
    p.set_defaults(func=_not_ready)


def _not_ready(args: argparse.Namespace) -> int:
    raise NotImplementedError("label-score is being built")
