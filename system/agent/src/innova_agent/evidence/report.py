"""The shared writer of the evidence outputs: `<out>/<name>.md` and `<out>/<name>.csv`.

Both hold aggregates only: every row is (section, group, metric, value, n, ci_low, ci_high) with
labels chosen by this package (sources, rules, rates) and numbers. Never a code, an account, a
name or a data row.
"""

import csv
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

LARGE = 1000  # from here on, one decimal instead of 4 significant digits (no exponent)
CSV_HEADER = ("section", "group", "metric", "value", "n", "ci_low", "ci_high")
REAL_DATA_NOTE = (
    "real package: only these aggregates (counts, shares, quantiles) may be shared; "
    "never the package or its rows"
)


@dataclass(frozen=True)
class Stat:
    section: str
    group: str
    metric: str
    value: float | None
    n: int | None = None
    ci_low: float | None = None
    ci_high: float | None = None


class OutInsideDataError(ValueError):
    """`--out` is the data folder or inside it (outputs never go next to the package)."""


def check_out_dir(data_dir: Path, out_dir: Path) -> None:
    data, out = data_dir.resolve(), out_dir.resolve()
    if out == data or out.is_relative_to(data):
        raise OutInsideDataError("--out must not be inside --data-dir")


def _num(value: float | int | None) -> str:
    if value is None:
        return ""
    if isinstance(value, int) or float(value).is_integer():
        return str(int(value))
    if abs(value) >= LARGE:
        return f"{value:.1f}"
    return f"{value:.4g}"


def _ci(stat: Stat) -> str:
    if stat.ci_low is None or stat.ci_high is None:
        return ""
    return f"{_num(stat.ci_low)} – {_num(stat.ci_high)}"


def _sections(stats: Sequence[Stat]) -> list[str]:
    seen: list[str] = []
    for stat in stats:
        if stat.section not in seen:
            seen.append(stat.section)
    return seen


def render_md(title: str, meta: Iterable[tuple[str, str]], stats: Sequence[Stat]) -> str:
    lines = [f"# {title}", ""]
    lines += [f"- {name}: {value}" for name, value in meta]
    for section in _sections(stats):
        lines += ["", f"## {section}", "", "| group | metric | value | n | 95 % CI |"]
        lines.append("|---|---|---|---|---|")
        lines += [
            f"| {s.group} | {s.metric} | {_num(s.value)} | {_num(s.n)} | {_ci(s)} |"
            for s in stats
            if s.section == section
        ]
    return "\n".join(lines) + "\n"


def write_outputs(
    out_dir: Path,
    name: str,
    title: str,
    meta: Iterable[tuple[str, str]],
    stats: Sequence[Stat],
) -> tuple[Path, Path]:
    """Write `<name>.md` and `<name>.csv` (long format, `CSV_HEADER`); returns both paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path, csv_path = out_dir / f"{name}.md", out_dir / f"{name}.csv"
    md_path.write_text(render_md(title, list(meta), stats), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADER)
        for s in stats:
            writer.writerow(
                (
                    s.section,
                    s.group,
                    s.metric,
                    *(_num(v) for v in (s.value, s.n, s.ci_low, s.ci_high)),
                )
            )
    return md_path, csv_path
