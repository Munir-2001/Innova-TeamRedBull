"""`innova-agent evidence <replay|workload|whatif|value|dates>`: registered by `cli.build_parser`.

Each command reads a contract package (`--data-dir`), writes `<out>/<name>.md` and
`<out>/<name>.csv` (aggregates only) and refuses an `--out` inside `--data-dir`. See
docs/reference/evidence-sims.md.
"""

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from innova_agent.evidence.dates import (
    dates_stats,
    event_days,
    load_actuals,
    run_predictions,
)
from innova_agent.evidence.replay import (
    ReplayResult,
    caught_split,
    replay_stats,
    run_replay,
    window_universe,
    working_days,
)
from innova_agent.evidence.report import (
    REAL_DATA_NOTE,
    OutInsideDataError,
    Stat,
    check_out_dir,
    write_outputs,
)
from innova_agent.evidence.truth import Truth, load_truth
from innova_agent.evidence.value import (
    CostsError,
    costs_label,
    load_costs,
    replay_workload,
    value_for,
    value_stats,
)
from innova_agent.evidence.whatif import DEFAULT_RATES, Simulation, simulate_all, whatif_stats
from innova_agent.evidence.workload import workload_stats
from innova_agent.pipeline.options import PipelineOptions
from steps.shared.contract.reader import ContractError
from steps.shared.data.base import HONEST_SET
from steps.shared.data.contract_data import ContractData

Meta = list[tuple[str, str]]
HINDSIGHT = "truth uses end-state fields (shipments, receipts) for scoring only; never in a run"


@dataclass(frozen=True)
class Report:
    name: str
    title: str
    meta: Meta
    stats: list[Stat]


# ---- arguments -----------------------------------------------------------------------------------
def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-dir", required=True, type=Path, help="contract package folder")
    p.add_argument("--out", required=True, type=Path, help="output folder (not inside --data-dir)")
    p.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2025, 1, 1))
    p.add_argument("--to", dest="end", type=date.fromisoformat, default=date(2025, 12, 31))
    p.add_argument("--scored-by", default=HONEST_SET, help="risk_scores set")


def _replay_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=("announced", "with_slip"), default="announced")
    p.add_argument("--selection", choices=("top_k", "p_min"), default="top_k")
    p.add_argument("--top-k", type=int, default=50)
    p.add_argument("--p-min", type=float, default=0.6)
    p.add_argument("--step-days", type=int, default=1, help="replay every Nth working day")


def _whatif_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--runs", type=int, default=1000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--save-rates", type=_rates, default=DEFAULT_RATES, help="e.g. 0.2,0.3,0.5")


def _rates(text: str) -> tuple[float, ...]:
    try:
        rates = tuple(float(x) for x in text.split(",") if x.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("save rates must be numbers, e.g. 0.2,0.3,0.5") from exc
    if not rates or any(not 0.0 <= r <= 1.0 for r in rates):
        raise argparse.ArgumentTypeError("save rates must be within [0, 1]")
    return rates


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("evidence", help="evidence simulations on a contract package (aggregates)")
    cmds = p.add_subparsers(dest="evidence_cmd", required=True)
    rp = cmds.add_parser("replay", help="replay the daily pipeline and score it with hindsight")
    _common(rp)
    _replay_args(rp)
    rp.set_defaults(func=_runner(_replay))
    wl = cmds.add_parser("workload", help="predicted-late alerts per week, per selection rule")
    _common(wl)
    wl.set_defaults(func=_runner(_workload))
    wi = cmds.add_parser("whatif", help="Monte Carlo of late customer lines avoided")
    _common(wi)
    _replay_args(wi)
    _whatif_args(wi)
    wi.set_defaults(func=_runner(_whatif))
    va = cmds.add_parser("value", help="hours and euros per year from replay and what-if")
    _common(va)
    _replay_args(va)
    _whatif_args(va)
    va.add_argument("--costs", required=True, type=Path, help="costs YAML (see config/)")
    va.set_defaults(func=_runner(_value))
    dt = cmds.add_parser("dates", help="predicted vs actual dates of the window's delay events")
    _common(dt)
    _replay_args(dt)
    dt.set_defaults(func=_runner(_dates))


# ---- running -------------------------------------------------------------------------------------
Command = Callable[[argparse.Namespace, ContractData, Truth], Report]


def _runner(command: Command) -> Callable[[argparse.Namespace], int]:
    def run(args: argparse.Namespace) -> int:
        try:
            check_out_dir(args.data_dir, args.out)
            costs_ok(args)
            data = ContractData(args.data_dir)
        except (OutInsideDataError, ContractError, CostsError, OSError) as exc:
            print(f"evidence {args.evidence_cmd} refused: {exc}", file=sys.stderr)
            return 1
        with data:
            report = command(args, data, load_truth(args.data_dir))
            kind = "synthetic" if data.synthetic else "real"
            meta = [("package", f"{kind}, export date {data.export_date.isoformat()}")]
            meta += [*report.meta, ("hindsight", HINDSIGHT)]
            md, csv = write_outputs(args.out, report.name, report.title, meta, report.stats)
            if not data.synthetic:
                print(f"note: {REAL_DATA_NOTE}")
        print(f"wrote {md} and {csv}")
        return 0

    return run


def costs_ok(args: argparse.Namespace) -> None:
    """Fail before the replay when the costs file is unreadable or incomplete."""
    if getattr(args, "costs", None) is not None:
        load_costs(args.costs)


def _options(args: argparse.Namespace) -> PipelineOptions:
    return PipelineOptions(
        mode=args.mode,
        risk_scored_by=args.scored_by,
        risk_selection=args.selection,
        risk_top_k=args.top_k,
        risk_p_min=args.p_min,
    )


def _replay_meta(args: argparse.Namespace) -> Meta:
    rule = f"top {args.top_k}" if args.selection == "top_k" else f"p_late >= {args.p_min:g}"
    return [
        ("window", f"{args.start.isoformat()} – {args.end.isoformat()}"),
        ("mode", args.mode),
        ("risk set / rule", f"{args.scored_by} / {rule}"),
        ("step days", str(args.step_days)),
    ]


def _do_replay(args: argparse.Namespace, data: ContractData) -> tuple[ReplayResult, int]:
    """The replay and the number of working days in the window (for per-year scaling)."""
    days = working_days(args.start, args.end, data.export_date, args.step_days)
    window = len(working_days(args.start, args.end, data.export_date))
    return run_replay(data, days, _options(args)), window


def _simulations(args: argparse.Namespace, result: ReplayResult, truth: Truth) -> list[Simulation]:
    split = caught_split(result.alerts, window_universe(result, truth))
    return simulate_all(split.caught, split.total, args.save_rates, args.runs, args.seed)


def _replay(args: argparse.Namespace, data: ContractData, truth: Truth) -> Report:
    result, _ = _do_replay(args, data)
    return Report("replay", "Evidence: replay", _replay_meta(args), replay_stats(result, truth))


def _workload(args: argparse.Namespace, data: ContractData, truth: Truth) -> Report:
    meta = [
        ("window", f"{args.start.isoformat()} – {args.end.isoformat()}"),
        ("risk set", args.scored_by),
    ]
    stats = workload_stats(data, truth, args.start, args.end, args.scored_by)
    return Report("workload", "Evidence: predicted-late workload", meta, stats)


def _whatif_meta(args: argparse.Namespace) -> Meta:
    rates = ",".join(f"{r:g}" for r in args.save_rates)
    return [
        *_replay_meta(args),
        ("runs / seed / save rates", f"{args.runs} / {args.seed} / {rates}"),
    ]


def _whatif(args: argparse.Namespace, data: ContractData, truth: Truth) -> Report:
    result, _ = _do_replay(args, data)
    sims = _simulations(args, result, truth)
    return Report("whatif", "Evidence: what-if", _whatif_meta(args), whatif_stats(sims))


def _value(args: argparse.Namespace, data: ContractData, truth: Truth) -> Report:
    costs = load_costs(args.costs)
    result, window = _do_replay(args, data)
    work = replay_workload(result.alerts, window)
    values = [value_for(costs, work, sim) for sim in _simulations(args, result, truth)]
    meta = [*_whatif_meta(args), ("costs", costs_label(costs, args.costs.name))]
    stats = [
        Stat("inputs", "all", "review units per working day", work.reviews_per_day),
        Stat("inputs", "all", "chases per working day", work.chases_per_day),
        Stat("inputs", "all", "working days in window", work.window_working_days),
        *value_stats(values),
    ]
    return Report("value", "Evidence: value", meta, stats)


def _dates(args: argparse.Namespace, data: ContractData, truth: Truth) -> Report:
    days = event_days(data, args.start, args.end)
    preds = run_predictions(data, days, _options(args))
    window = sum(
        1 for e in data.events() if args.start <= e["as_of"] <= min(args.end, data.export_date)
    )
    meta = [
        ("window", f"{args.start.isoformat()} – {args.end.isoformat()}"),
        ("mode", args.mode),
        ("days run", f"{len(days)} (every day with an announced event, weekends included)"),
        ("rule", "strict: error = actual - predicted in days; only 0 is a match"),
    ]
    stats = dates_stats(preds, load_actuals(args.data_dir), window)
    return Report("dates", "Evidence: predicted vs actual dates (strict)", meta, stats)
