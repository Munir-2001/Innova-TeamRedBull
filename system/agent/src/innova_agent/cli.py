"""Command-line entry point: `innova-agent <command>`."""

import argparse
import getpass
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from innova_agent.config import get_settings
from innova_agent.logging_setup import configure_logging
from innova_agent.machine import MachineLockError, real_data_root, under_real_root
from innova_agent.models import Role
from steps.shared.stores.current import follow_pointer

log = logging.getLogger("innova_agent.cli")


def _refuse_real_root(out_dir: Path) -> bool:
    """Synthetic data is never written under REAL_DATA_ROOT (read-only real data), whatever
    the machine. Prints the refusal and returns True when `out_dir` is there."""
    if not under_real_root(out_dir, real_data_root(), None):
        return False
    print(
        f"seed-synthetic refused: {out_dir} is under REAL_DATA_ROOT (real data, read-only)",
        file=sys.stderr,
    )
    return True


def _seed_synthetic(args: argparse.Namespace) -> int:
    if _refuse_real_root(Path(args.out or get_settings().data_dir)):
        return 2
    if args.scale == "real":
        return _seed_real(args)
    from innova_agent.fixtures.chain_world import ChainConfig
    from innova_agent.fixtures.chain_writer import write_contract
    from innova_agent.fixtures.scenario import GeneratorConfig
    from innova_agent.fixtures.writer import write_dataset

    cfg = GeneratorConfig(
        seed=args.seed, n_suppliers=args.suppliers, n_lines=args.lines, n_emails=args.emails
    )
    out_dir = Path(args.out or get_settings().data_dir)
    counts = write_dataset(cfg, out_dir)
    log.info("synthetic dataset written", extra={"out_dir": str(out_dir), "counts": counts})
    _world, contract = write_contract(ChainConfig(seed=args.chain_seed), out_dir)
    log.info("synthetic contract package written", extra={"counts": contract})
    return 0


def _seed_real(args: argparse.Namespace) -> int:
    """The real-scale contract package only (no analytics store): for `make bench`."""
    from innova_agent.fixtures.chain_scale import ScaleConfig, write_scaled_contract

    out_dir = Path(args.out or get_settings().data_dir)
    cfg = ScaleConfig(seed=args.chain_seed, factor=args.scale_factor)
    counts = write_scaled_contract(cfg, out_dir)
    print(f"wrote {out_dir / 'contract'}: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))
    return 0


def _bench(args: argparse.Namespace) -> int:
    import json
    from datetime import date

    from innova_agent.bench import BenchConfig, render, run_bench
    from steps.shared.contract.reader import ContractError, check_package

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir)).expanduser()
    out_dir = Path(args.out).expanduser()
    if _is_inside(out_dir, data_dir):
        print("bench refused: --out must be outside the data dir (read-only)", file=sys.stderr)
        return 1
    try:
        package = check_package(data_dir)
    except ContractError as exc:
        print(f"bench failed: {exc}", file=sys.stderr)
        return 1
    day = date.fromisoformat(args.day) if args.day else None
    try:
        result = run_bench(BenchConfig(data_dir, day, args.repeat))
    except RuntimeError as exc:
        print(f"bench failed: {exc}", file=sys.stderr)
        return 1
    text = render(result, package.row_counts)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "bench.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (out_dir / "bench.md").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


def _contract_check(args: argparse.Namespace) -> int:
    from steps.shared.contract.reader import ContractError, check_package

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir))
    try:
        package = check_package(data_dir)
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    kind = "synthetic" if package.synthetic else "real"
    print(
        f"contract OK ({kind}): " + ", ".join(f"{k} {v:,}" for k, v in package.row_counts.items())
    )
    for warning in (*package.warnings, *package.stale):  # names and counts only
        print(f"warning: {warning}")
    return 0


def _create_user(args: argparse.Namespace) -> int:
    from innova_agent import users
    from innova_agent.db import session_scope

    password = os.environ.get("INNOVA_NEW_USER_PASSWORD") or getpass.getpass("Password: ")
    try:
        with session_scope() as session:
            user = users.create_user(
                session,
                email=args.email,
                display_name=args.name,
                role=Role(args.role),
                password=password,
                actor="cli",
            )
            log.info("user created", extra={"user_id": user.id, "role": args.role})
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def _import(args: argparse.Namespace) -> int:
    from innova_agent.importer.run import ImportCheckError, run_import

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir)).expanduser()
    try:
        result = run_import(data_dir, actor="cli")
    except ImportCheckError as exc:
        print(f"import refused: {exc}", file=sys.stderr)
        return 1
    for table, count in result.counts.items():
        print(f"{table:14s} {count:>8,}")
    return 0


def _whereami(args: argparse.Namespace) -> int:
    from innova_agent.whereami import describe

    report = describe(get_settings())
    print("\n".join(report.lines))
    return 0 if report.allowed else 1


def _data_shell(args: argparse.Namespace) -> int:
    from innova_agent.data_shell import shell

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir))
    try:
        return shell(data_dir, args.sql)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1


def _contract_schema(args: argparse.Namespace) -> int:
    from steps.shared.contract.export_schema import render

    text = render()
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text, end="")
    return 0


def _table_errors() -> tuple[type[Exception], ...]:
    """DuckDB and pyarrow failures: their messages can quote data values, so the CLI prints only
    the class name."""
    import duckdb
    import pyarrow as pa

    return (duckdb.Error, pa.ArrowException)


def _is_inside(path: Path, folder: Path) -> bool:
    resolved, root = path.resolve(), folder.resolve()
    return resolved == root or resolved.is_relative_to(root)


def _impact_run(args: argparse.Namespace) -> int:
    from steps.s04_new_date.arrival import parse_ship_days
    from steps.s05_stock_and_other_supply.stock import parse_warehouses
    from steps.shared.contract.reader import ContractError
    from steps.shared.engine.invariants import InvariantError
    from steps.shared.engine.run import REPORT_FILE, run_reference
    from steps.shared.engine.schema import EngineConfig

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir)).expanduser()
    out_dir = Path(args.out).expanduser()
    if _is_inside(out_dir, data_dir):
        print("impact run refused: --out must be outside the data dir (read-only)", file=sys.stderr)
        return 1
    try:
        result = run_reference(
            data_dir,
            EngineConfig(
                arrival=args.arrival,
                margin_t2=args.margin_t2 or get_settings().margin_t2,
                workdays=args.workdays or get_settings().workdays,
                stock_mode=args.stock or get_settings().stock_mode,
                stock_max_age_days=get_settings().stock_max_age_days,
                stock_max_age_basis=get_settings().stock_max_age_basis,
                stock_overdue_max_days=get_settings().stock_overdue_max_days or None,
                overdue_supply_max_days=get_settings().overdue_supply_max_days or None,
                stock_overlap=get_settings().stock_overlap,
                stock_item=get_settings().stock_item,
                stock_backfill=get_settings().stock_backfill,
                stock_warehouses=parse_warehouses(get_settings().stock_warehouses),
                stock_overdue=not args.no_stock_overdue,
                past_due_demand=args.past_due_demand or get_settings().past_due_demand,
                overdue_supply=args.overdue_supply or get_settings().overdue_supply,
                need_date_basis=args.need_date_basis or get_settings().need_date_basis,
                need_date_moves=args.need_date_moves or get_settings().need_date_moves,
                need_date_lines=args.need_date_lines or get_settings().need_date_lines,
                sibling_supply=args.sibling_supply or get_settings().sibling_supply,
                ship_days=get_settings().ship_days,
                ship_days_by_supplier=parse_ship_days(get_settings().ship_days_by_supplier),
            ),
            out_dir,
            aggregates_only=args.aggregates_only,
        )
    except ContractError as exc:
        print(f"impact run failed: {exc}", file=sys.stderr)
        return 1
    except InvariantError as exc:
        print("impact run failed: invariants broken (outputs written):", file=sys.stderr)
        for problem in exc.problems:
            print(f"- {problem}", file=sys.stderr)
        print(f"see {out_dir / REPORT_FILE}", file=sys.stderr)
        return 1
    except _table_errors() as exc:
        print(f"impact run failed: {type(exc).__name__} (details withheld)", file=sys.stderr)
        return 1
    except ValueError as exc:  # a setting the package cannot serve (fixed text, no data)
        print(f"impact run failed: {exc}", file=sys.stderr)
        return 1
    for name, value in (*result.checks, *result.backtest):
        print(f"{name}: {value}")
    if not result.synthetic:
        print(
            f"note: {out_dir} holds real rows (events, links);"
            f" share only {REPORT_FILE} and the compare output"
        )
    print(f"wrote {out_dir}")
    return 0


def _impact_compare(args: argparse.Namespace) -> int:
    from steps.shared.engine.compare import compare_runs

    try:
        report = compare_runs(Path(args.ours).expanduser(), Path(args.reference).expanduser())
    except FileNotFoundError as exc:
        print(f"impact compare failed: {exc}", file=sys.stderr)
        return 1
    except _table_errors() as exc:
        print(f"impact compare failed: {type(exc).__name__} (details withheld)", file=sys.stderr)
        return 1
    print(report, end="")
    return 0


def _eval_cases(args: argparse.Namespace) -> int:
    import json
    import tempfile

    from innova_agent.evals.cases import build_cases
    from innova_agent.fixtures.chain_writer import CASES_FILE
    from steps.shared.contract.reader import ContractError
    from steps.shared.data.contract_data import ContractData

    data_dir = follow_pointer(Path(args.data_dir or get_settings().data_dir)).expanduser()
    try:
        data = ContractData(data_dir)
    except ContractError as exc:
        print(f"eval cases failed: {exc}", file=sys.stderr)
        return 1
    with data, tempfile.TemporaryDirectory() as work:
        if not data.synthetic:
            print("eval cases refused: the package is not synthetic", file=sys.stderr)
            return 1
        truth = json.loads((data_dir / CASES_FILE).read_text("utf-8"))
        cases = build_cases(data, truth, Path(work))
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(c, sort_keys=True) + "\n" for c in cases), encoding="utf-8")
    print(f"wrote {len(cases)} cases to {out}")
    return 0


def _eval_assistant(args: argparse.Namespace) -> int:
    from innova_agent.assistant import evals
    from innova_agent.assistant.llm_loop import LoopLimits
    from innova_agent.pipeline.options import PipelineOptions
    from steps.shared.contract.reader import ContractError
    from steps.shared.data.contract_data import ContractData
    from steps.shared.llm.provider import ChatProvider, OllamaProvider

    settings = get_settings()
    provider_for: evals.ProviderFor = evals.scripted_provider
    if args.provider == "ollama":
        if settings.llm_provider != "ollama":
            print("eval assistant refused: LLM_PROVIDER is not ollama", file=sys.stderr)
            return 2
        ollama = OllamaProvider(settings.ollama_url, settings.llm_model, settings.llm_timeout_s)

        def provider_for(*_: object) -> ChatProvider:
            return ollama

    cases = evals.load_cases(Path(args.cases).expanduser())
    data_dir = follow_pointer(Path(args.data_dir or settings.data_dir)).expanduser()
    try:
        data = ContractData(data_dir)
    except ContractError as exc:
        print(f"eval assistant failed: {exc}", file=sys.stderr)
        return 1
    limits, options = LoopLimits.from_settings(settings), PipelineOptions.from_settings(settings)
    with data:
        results = evals.run_eval(data, cases, provider_for, limits, options)
    print(evals.report(results, args.provider), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="innova-agent")
    sub = parser.add_subparsers(dest="command", required=True)

    seed = sub.add_parser("seed-synthetic", help="generate the synthetic analytics store")
    seed.add_argument("--out", help="output folder (default: DATA_DIR)")
    seed.add_argument("--seed", type=int, default=42)
    seed.add_argument("--suppliers", type=int, default=20)
    seed.add_argument("--lines", type=int, default=500)
    seed.add_argument("--emails", type=int, default=2000)
    seed.add_argument("--chain-seed", type=int, default=7, help="seed of the contract package")
    seed.add_argument(
        "--scale",
        choices=["small", "real"],
        default="small",
        help="small = the test package (default); real = Innova's size, contract package only",
    )
    seed.add_argument(
        "--scale-factor", type=float, default=1.0, help="with --scale real: fraction of real size"
    )
    seed.set_defaults(func=_seed_synthetic)

    bench = sub.add_parser(
        "bench", help="time the impact run, the daily run and the API on a package (aggregates)"
    )
    bench.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    bench.add_argument("--out", required=True, help="folder for bench.json and bench.md")
    bench.add_argument("--day", help="busy day YYYY-MM-DD (default: the day with most events)")
    bench.add_argument("--repeat", type=int, default=20, help="warm requests per endpoint")
    bench.set_defaults(func=_bench)

    user = sub.add_parser(
        "create-user", help="create an app user (password from prompt or INNOVA_NEW_USER_PASSWORD)"
    )
    user.add_argument("--email", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--role", choices=[r.value for r in Role], required=True)
    user.set_defaults(func=_create_user)

    imp = sub.add_parser(
        "import", help="load reference data from DATA_DIR (read-only) into Postgres"
    )
    imp.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    imp.set_defaults(func=_import)

    cc = sub.add_parser("contract-check", help="validate the contract package in DATA_DIR/contract")
    cc.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    cc.set_defaults(func=_contract_check)

    wa = sub.add_parser(
        "whereami", help="machine profile, DATA_DIR and its synthetic/real marker (no data shown)"
    )
    wa.set_defaults(func=_whereami)
    ds = sub.add_parser(
        "data-shell", help="read-only SQL (SELECT / WITH) on the tables in DATA_DIR"
    )
    ds.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    ds.add_argument("--sql", help="run one statement and exit (default: interactive)")
    ds.set_defaults(func=_data_shell)
    sc = sub.add_parser("contract-schema", help="print the contract schema as Markdown (no data)")
    sc.add_argument("--out", help="write to this file instead of stdout")
    sc.set_defaults(func=_contract_schema)

    ir = sub.add_parser(
        "impact-run", help="run the reference impact engine on DATA_DIR/contract (aggregates only)"
    )
    ir.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    ir.add_argument("--out", required=True, help="output folder (parquet files + report.md)")
    ir.add_argument("--arrival", choices=["announced", "risk"], default="announced")
    ir.add_argument(
        "--margin-t2",
        choices=["median", "p80", "off"],
        default=None,
        help="T2 in the customer margin (default: MARGIN_T2, median); 'off' = the reference "
        "slack (parity runs)",
    )
    ir.add_argument(
        "--workdays",
        choices=["off", "on"],
        default=None,
        help="ship days as Italian working days (default: WORKDAYS, off); 'off' = calendar days "
        "(parity runs)",
    )
    ir.add_argument(
        "--stock",
        choices=["off", "on"],
        default=None,
        help="stock on hand at as_of as one arrival (default: STOCK_MODE, on); 'off' = stock "
        "never read (parity runs)",
    )
    ir.add_argument(
        "--no-stock-overdue",
        action="store_true",
        help="with --stock on: do not give the stock to overdue open demand first (measurement)",
    )
    ir.add_argument(
        "--past-due-demand",
        choices=["include", "separate", "exclude"],
        default=None,
        help="demands needed before as_of (default: PAST_DUE_DEMAND, separate); 'include' = "
        "the reference (parity runs)",
    )
    ir.add_argument(
        "--overdue-supply",
        choices=["as_planned", "at_as_of"],
        default=None,
        help="open PO lines past their date (default: OVERDUE_SUPPLY, at_as_of); 'as_planned' = "
        "the reference (parity runs)",
    )
    ir.add_argument(
        "--need-date-basis",
        choices=["completion_minus_1", "production_start"],
        default=None,
        help="component need date (default: NEED_DATE_BASIS, completion_minus_1 = parity)",
    )
    ir.add_argument(
        "--need-date-moves",
        choices=["off", "on"],
        default=None,
        help="planned completion from Cyberplan moves known by as_of (NEED_DATE_MOVES, off)",
    )
    ir.add_argument(
        "--need-date-lines",
        choices=["latest", "earliest"],
        default=None,
        help="several-line order: latest or earliest line date (default: NEED_DATE_LINES, latest)",
    )
    ir.add_argument(
        "--sibling-supply",
        choices=["as_planned", "with_delay"],
        default=None,
        help="the supplier's other lines due before the new arrival (default: SIBLING_SUPPLY)",
    )
    ir.add_argument(
        "--aggregates-only",
        action="store_true",
        help="write only impact_links / impact_events + report.md (what impact-compare reads)",
    )
    ir.set_defaults(func=_impact_run)

    ic = sub.add_parser("impact-compare", help="compare two impact runs (ours vs the reference)")
    ic.add_argument("--ours", required=True, help="folder of parquet files")
    ic.add_argument("--reference", required=True, help="folder of parquet files or a DuckDB file")
    ic.set_defaults(func=_impact_compare)

    ev = sub.add_parser(
        "eval-cases", help="write the 20 pipeline eval cases of a synthetic package (jsonl)"
    )
    ev.add_argument("--data-dir", help="synthetic data folder (default: DATA_DIR)")
    ev.add_argument("--out", required=True, help="jsonl file to write")
    ev.set_defaults(func=_eval_cases)

    ea = sub.add_parser(
        "eval-assistant",
        help="run the assistant model loop on the tool-use eval cases (aggregates only)",
    )
    ea.add_argument("--data-dir", help="synthetic data folder (default: DATA_DIR)")
    ea.add_argument(
        "--cases", required=True, help="jsonl of cases (system/evals/assistant_tools.jsonl)"
    )
    ea.add_argument(
        "--provider",
        choices=["scripted", "ollama"],
        default="scripted",
        help="scripted (deterministic, no LLM) or ollama (refused unless LLM_PROVIDER=ollama)",
    )
    ea.set_defaults(func=_eval_assistant)

    from innova_agent.confirmation_cli import add_parser as add_confirmation_check
    from innova_agent.confirmations_cli import add_parser as add_confirmations
    from innova_agent.connections.cli import add_parser as add_connections
    from innova_agent.evidence.cli import add_parser as add_evidence
    from innova_agent.labels.cli import add_parser as add_label_score
    from innova_agent.listener.cli import add_parser as add_listen
    from innova_agent.nightly.cli import add_parser as add_nightly
    from innova_agent.nightly.link_replay import add_parser as add_link_replay
    from innova_agent.nightly.readings_import import add_parser as add_readings_import
    from innova_agent.nightly.simulate import add_parser as add_simulate
    from innova_agent.originals_cli import add_parser as add_originals
    from innova_agent.stock_backfill_cli import add_parser as add_stock_backfill

    add_label_score(sub)
    add_evidence(sub)
    add_listen(sub)
    add_nightly(sub)
    add_link_replay(sub)
    add_readings_import(sub)
    add_simulate(sub)
    add_confirmation_check(sub)
    add_confirmations(sub)
    add_originals(sub)
    add_stock_backfill(sub)
    add_connections(sub)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging(get_settings().log_level)
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except MachineLockError as exc:  # names the path and the fix, never a data value
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
