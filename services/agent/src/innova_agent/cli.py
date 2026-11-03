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
from innova_agent.models import Role

log = logging.getLogger("innova_agent.cli")


def _seed_synthetic(args: argparse.Namespace) -> int:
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
    from innova_agent.contract.reader import ContractError, check_package

    data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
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
    from innova_agent.contract.reader import ContractError, check_package

    data_dir = Path(args.data_dir or get_settings().data_dir)
    try:
        package = check_package(data_dir)
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    kind = "synthetic" if package.synthetic else "real"
    print(
        f"contract OK ({kind}): " + ", ".join(f"{k} {v:,}" for k, v in package.row_counts.items())
    )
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

    data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
    try:
        result = run_import(data_dir, actor="cli")
    except ImportCheckError as exc:
        print(f"import refused: {exc}", file=sys.stderr)
        return 1
    for table, count in result.counts.items():
        print(f"{table:14s} {count:>8,}")
    return 0


def _backtest(args: argparse.Namespace) -> int:
    from datetime import date

    from innova_agent.api.ui import rules_config
    from innova_agent.engine.backtest import render_markdown, run_backtest
    from innova_agent.readmodel.service import ReadService
    from innova_agent.readmodel.store import DataStore

    settings = get_settings()
    data_dir = Path(args.data_dir or settings.data_dir).expanduser()
    service = ReadService(DataStore(data_dir), rules_config(settings))
    result = run_backtest(service, date.fromisoformat(args.start), date.fromisoformat(args.end))
    text = render_markdown(result)
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def _replay(args: argparse.Namespace) -> int:
    from datetime import date

    from innova_agent.api.ui import rules_config
    from innova_agent.engine.run import run_engine
    from innova_agent.readmodel.service import ReadService
    from innova_agent.readmodel.store import DataStore

    settings = get_settings()
    data_dir = Path(args.data_dir or settings.data_dir).expanduser()
    service = ReadService(DataStore(data_dir), rules_config(settings))
    from innova_agent.llm.provider import build_provider

    run = run_engine(
        service, date.fromisoformat(args.as_of), actor="cli", provider=build_provider(settings)
    )
    print(f"as_of {run.as_of}: {run.candidates} candidates, {run.created} new follow-ups")
    return 0


def _contract_schema(args: argparse.Namespace) -> int:
    from innova_agent.contract.export_schema import render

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
    from innova_agent.contract.reader import ContractError
    from innova_agent.reference.invariants import InvariantError
    from innova_agent.reference.run import REPORT_FILE, run_reference
    from innova_agent.reference.schema import EngineConfig

    data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
    out_dir = Path(args.out).expanduser()
    if _is_inside(out_dir, data_dir):
        print("impact run refused: --out must be outside the data dir (read-only)", file=sys.stderr)
        return 1
    try:
        result = run_reference(
            data_dir,
            EngineConfig(
                arrival=args.arrival, margin_t2=args.margin_t2 or get_settings().margin_t2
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
    from innova_agent.reference.compare import compare_runs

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

    from innova_agent.contract.reader import ContractError
    from innova_agent.data.contract_data import ContractData
    from innova_agent.fixtures.chain_writer import CASES_FILE
    from innova_agent.pipeline.cases import build_cases

    data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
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
    from innova_agent.contract.reader import ContractError
    from innova_agent.data.contract_data import ContractData
    from innova_agent.llm.provider import ChatProvider, OllamaProvider
    from innova_agent.pipeline.options import PipelineOptions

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
    data_dir = Path(args.data_dir or settings.data_dir).expanduser()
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


def _worker(_args: argparse.Namespace) -> int:
    from innova_agent.worker import run_forever

    run_forever()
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

    bt = sub.add_parser("backtest", help="replay the trigger engine day by day (aggregates only)")
    bt.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    bt.add_argument("--start", default="2025-04-01")
    bt.add_argument("--end", default="2025-12-31")
    bt.add_argument("--out", default="backtest.md")
    bt.set_defaults(func=_backtest)

    rp = sub.add_parser("replay", help="run the engine for one as_of date and persist candidates")
    rp.add_argument("--as-of", required=True)
    rp.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    rp.set_defaults(func=_replay)

    cc = sub.add_parser("contract-check", help="validate the contract package in DATA_DIR/contract")
    cc.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    cc.set_defaults(func=_contract_check)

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
    ea.add_argument("--cases", required=True, help="jsonl of cases (evals/assistant_tools.jsonl)")
    ea.add_argument(
        "--provider",
        choices=["scripted", "ollama"],
        default="scripted",
        help="scripted (deterministic, no LLM) or ollama (refused unless LLM_PROVIDER=ollama)",
    )
    ea.set_defaults(func=_eval_assistant)

    from innova_agent.evidence.cli import add_parser as add_evidence
    from innova_agent.labels.cli import add_parser as add_label_score
    from innova_agent.nightly.cli import add_parser as add_nightly

    add_label_score(sub)
    add_evidence(sub)
    add_nightly(sub)

    worker = sub.add_parser("worker", help="run the job worker")
    worker.set_defaults(func=_worker)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging(get_settings().log_level)
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
