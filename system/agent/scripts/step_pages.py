"""The generated sections of each step page (`steps/sNN_*/README.md`), of `steps/shared/README.md`
and the overview diagram of `steps/README.md`. Used by `step_docs.py` (`make step-docs`).

Every block is built from the code and the step's `walkthrough.yaml`:
- per-step diagram: inputs -> scripts -> SQL tables -> outputs
- Inputs / Outputs: the `inputs` / `outputs` lists of the walkthrough
- Scripts: the step folder's files, their role (docs/file-index.yaml) and key functions
- SQL used: the SQL string constants of the step's files, and of the shared functions its
  walkthrough names, read with `ast` (the SQL stays in the Python)
- Shared code used: walkthrough entries that live outside the step folder
- Tests: the tests mapped to the step's files plus the walkthrough tests
"""

import ast
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from steps.shared.contract import schema as cs

SQL_WORDS = re.compile(r"\b(SELECT|WITH|CREATE|INSERT|COPY|DESCRIBE)\b")
TABLE_REF = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)", re.I)
ENGINE_TABLES = {
    "events",
    "supply_demand_links",
    "impact_links",
    "impact_events",
    "audit_log",
    "link_candidates",
    "other_supply",
}
KNOWN = set(cs.BY_NAME) | ENGINE_TABLES


def known(name: str) -> bool:
    """A contract table, an engine table or a table of the extraction store."""
    return name in KNOWN or name.startswith("extract_")


BOX_TITLES = {
    1: "Email in", 2: "Delay event", 3: "PO line", 4: "New date", 5: "Stock and other supply",
    6: "Production orders", 7: "Customer orders", 8: "Supplier score", 9: "Proposal",
    10: "Planner decides",
}  # fmt: skip
GROUPS = (
    ("READ", "READ THE EMAIL", (1, 2, 3, 4)),
    ("MEASURE", "MEASURE THE IMPACT (ERP data)", (5, 6, 7)),
    ("DECIDE", "DECIDE", (8, 9, 10)),
)


@dataclass(frozen=True)
class Sql:
    path: str  # repo-relative file
    symbol: str | None  # enclosing function, if any
    line: int
    text: str

    @property
    def tables(self) -> list[str]:
        return [t for t in TABLE_REF.findall(self.text) if known(t)]


def _render_str(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                parts.append("{" + ast.unparse(v.value) + "}")
        return "".join(parts)
    return None


def sql_in(root: Path, rel: str, symbol: str | None = None) -> list[Sql]:
    """SQL string constants of a file (or of one function / Class.method in it)."""
    tree = ast.parse((root / rel).read_text("utf-8"))
    scope: ast.AST = tree
    if symbol:
        body: Sequence[ast.stmt] = tree.body
        for part in symbol.split("."):
            hit = next(
                (
                    n
                    for n in body
                    if isinstance(n, ast.FunctionDef | ast.ClassDef) and n.name == part
                ),
                None,
            )
            if hit is None:
                return []
            scope, body = hit, hit.body
    owners: dict[int, str] = {}

    def own(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.ClassDef):
                name = f"{prefix}{child.name}"
                if isinstance(child, ast.FunctionDef):
                    for sub in ast.walk(child):
                        owners.setdefault(id(sub), name)
                own(child, f"{name}.")
            else:
                own(child, prefix)

    own(scope, f"{symbol}." if symbol and not isinstance(scope, ast.FunctionDef) else "")
    out: list[Sql] = []
    seen: set[int] = set()
    for node in ast.walk(scope):
        if id(node) in seen or not isinstance(node, ast.Constant | ast.JoinedStr):
            continue
        if isinstance(node, ast.JoinedStr):
            seen |= {id(v) for v in ast.walk(node)}
        text = _render_str(node)
        if text and SQL_WORDS.search(text) and len(text.strip()) > 25:
            if text.lstrip().startswith(('"""', "'")) or text.count("\n") == 0 and " " not in text:
                continue
            if not re.search(r"\b(FROM|INTO|TABLE|VIEW)\b", text):
                continue
            out.append(Sql(rel, owners.get(id(node), symbol), node.lineno, _dedent(text)))
    return out


def _dedent(text: str) -> str:
    lines = [ln.rstrip() for ln in text.strip("\n").splitlines()]
    indents = [len(ln) - len(ln.lstrip()) for ln in lines[1:] if ln.strip()]
    cut = min(indents, default=0)
    return "\n".join([lines[0].strip(), *(ln[cut:] for ln in lines[1:])]).strip()


def _plain(text: str, limit: int = 48) -> str:
    """Text safe inside a Mermaid label."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[`*\"()\[\]{}<>|#]", "", text)
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _names(items: Sequence[str]) -> list[str]:
    """The backticked table / file names of the input or output lines, else short text."""
    names: list[str] = []
    for item in items:
        found = [n for n in re.findall(r"`([a-z_][\w.]*)`", item) if known(n)]
        for n in found or [_plain(item, 36)]:
            if n not in names:
                names.append(n)
    return names


@dataclass(frozen=True)
class StepInfo:
    n: int
    folder: Path
    data: dict[str, Any]
    files: list[str]  # repo-relative .py files in the step folder (no __init__)
    sql: list[Sql]


def step_info(root: Path, folder: Path, entries: Sequence[Any]) -> StepInfo:
    data = yaml.safe_load((folder / "walkthrough.yaml").read_text("utf-8")) or {}
    rel = folder.relative_to(root).as_posix()
    files = sorted(
        p.relative_to(root).as_posix() for p in folder.glob("*.py") if p.name != "__init__.py"
    )
    sql = [s for f in files for s in sql_in(root, f)]
    for e in entries:
        if e.path.endswith(".py") and not e.path.startswith(rel + "/") and e.symbol:
            sql += [s for s in sql_in(root, e.path, e.symbol) if s not in sql]
    return StepInfo(int(data["step"]), folder, data, files, sql)


# ---- blocks -------------------------------------------------------------------------------------
LinkFn = Callable[..., str]


def diagram(info: StepInfo) -> str:
    ins = _names(info.data.get("inputs") or [])[:6]
    outs = _names(info.data.get("outputs") or [])[:5]
    scripts = [Path(f).name for f in info.files] or sorted(
        {Path(e).name for e in _entry_paths(info)}
    )[:5]
    tables = sorted({t for s in info.sql for t in s.tables})[:8]
    lines = ["```mermaid", "flowchart LR"]
    lines.append(f'  IN["Inputs<br/>{"<br/>".join(_plain(i) for i in ins) or "—"}"]')
    lines.append(f'  SC["Scripts<br/>{"<br/>".join(scripts) or "—"}"]')
    if tables:
        lines.append(f'  SQ[("SQL on<br/>{"<br/>".join(tables)}")]')
    lines.append(f'  OUT["Outputs<br/>{"<br/>".join(_plain(o) for o in outs) or "—"}"]')
    lines.append("  IN --> SC")
    lines.append("  SC --> SQ --> OUT" if tables else "  SC --> OUT")
    lines.append("```")
    return "\n".join(lines) + "\n"


def _entry_paths(info: StepInfo) -> list[str]:
    return [e["path"] for e in info.data.get("entries") or []]


def bullets(items: Sequence[str]) -> str:
    return "".join(f"- {i}\n" for i in items) or "- —\n"


def scripts(info: StepInfo, roles: dict[str, str], entries: Sequence[Any], link: LinkFn) -> str:
    if not info.files:
        return (
            "No pipeline file lives in this folder: the code of this box is shared or in the "
            "app (see *Shared code used* and the walkthrough).\n"
        )
    rows = ["| File | Role | Key functions |", "|---|---|---|"]
    for f in info.files:
        named = [e.symbol for e in entries if e.path == f and e.symbol]
        if not named:
            tree = ast.parse((info.folder.parents[1] / f).read_text("utf-8"))
            named = [
                n.name
                for n in tree.body
                if isinstance(n, ast.FunctionDef | ast.ClassDef) and not n.name.startswith("_")
            ][:6]
        fns = ", ".join(link(f, info.folder, s) for s in dict.fromkeys(named)) or "—"
        rows.append(
            f"| {link(f, info.folder, None, f'`{Path(f).name}`')} | {roles.get(f, '')} | {fns} |"
        )
    return "\n".join(rows) + "\n"


def sql_block(info: StepInfo, link: LinkFn) -> str:
    if not info.sql:
        return "No SQL in this step's code: it works on rows already loaded by the shared code.\n"
    parts = [f"<details><summary>{len(info.sql)} queries</summary>\n"]
    for s in info.sql:
        where = (
            link(s.path, info.folder, s.symbol, f"`{Path(s.path).name}` → `{s.symbol}`")
            if s.symbol
            else link(s.path, info.folder)
        )
        tables = ", ".join(f"`{t}`" for t in dict.fromkeys(s.tables)) or "—"
        parts.append(f"{where} (line {s.line}), reads {tables}:\n\n```sql\n{s.text}\n```\n")
    parts.append("</details>\n")
    return "\n".join(parts)


def shared(info: StepInfo, entries: Sequence[Any], link: LinkFn) -> str:
    rel = info.folder.relative_to(info.folder.parents[1]).as_posix()
    outside = [e for e in entries if not e.path.startswith(rel + "/")]
    if not outside:
        return "None: every function this step runs lives in this folder.\n"
    rows = ["| Function | Lives in | What it does here |", "|---|---|---|"]
    for e in outside:
        label = f"`{Path(e.path).name}` → `{e.symbol}`" if e.symbol else f"`{Path(e.path).name}`"
        home = str(Path(e.path).parent)
        rows.append(
            f"| {link(e.path, info.folder, e.symbol, label)} | `{home}` | {e.description} |"
        )
    return "\n".join(rows) + "\n"


def tests(
    info: StepInfo, mapped: dict[str, list[str]], entries: Sequence[Any], test_cell: LinkFn
) -> str:
    seen: list[str] = []
    for f in info.files:
        seen += [t for t in sorted(mapped.get(f, [])) if t not in seen]
    seen += [e.test for e in entries if e.test and e.test not in seen]
    return "".join(f"- {test_cell(t, info.folder)}\n" for t in seen) or "- —\n"


def overview(infos: Sequence[StepInfo]) -> str:
    """steps/README.md: the 3 groups / 10 boxes, each box: inputs -> scripts -> SQL -> outputs."""
    by_n = {i.n: i for i in infos}
    lines = ["```mermaid", "flowchart LR"]
    lines.append('  SILVER[("Silver Mac: real data<br/>nightly export, LLM, risk model")]')
    lines.append(
        '  SHARED["steps/shared<br/>contract reader, ContractData,<br/>engine run, nightly runner"]'
    )
    for key, title, boxes in GROUPS:
        lines.append(f'  subgraph {key}["{title}"]')
        lines.append("    direction TB")
        for n in boxes:
            i = by_n[n]
            ins = ", ".join(_names(i.data.get("inputs") or [])[:3])
            outs = ", ".join(_names(i.data.get("outputs") or [])[:3])
            files = ", ".join(Path(f).name for f in i.files) or "shared / app code"
            tables = ", ".join(sorted({t for s in i.sql for t in s.tables})[:4]) or "—"
            label = (f"<b>{n} {BOX_TITLES[n]}</b><br/>in: {_plain(ins, 60)}<br/>"
                     f"scripts: {_plain(files, 60)}<br/>SQL on: {_plain(tables, 60)}<br/>"
                     f"out: {_plain(outs, 60)}")  # fmt: skip
            lines.append(f'    B{n}["{label}"]')
        lines.append("  end")
    lines += [f"  B{a} --> B{a + 1}" for a in range(1, 10)]
    lines.append('  APP["App: system/web screens + API<br/>Today, event detail"]')
    lines += ["  SILVER -->|contract package| B1", "  SHARED -.- B5", "  B10 --- APP"]
    lines += [f'  click B{n} "{by_n[n].folder.name}/README.md"' for n in sorted(by_n)]
    lines.append("```")
    return "\n".join(lines) + "\n"


def shared_index(root: Path, users: dict[str, dict[str, set[int]]], link: LinkFn) -> str:
    """steps/shared/README.md: each shared file, its functions and the steps that use them."""
    rows = ["| File | Function | Used by steps |", "|---|---|---|"]
    folder = root / "steps" / "shared"
    for f in sorted(users):
        for fn, steps in sorted(users[f].items()):
            used = ", ".join(f"{n} {BOX_TITLES[n]}" for n in sorted(steps))
            rows.append(f"| `{f.removeprefix('steps/shared/')}` | {link(f, folder, fn)} | {used} |")
    return "\n".join(rows) + "\n"


def tagged_functions(root: Path, rel: str) -> dict[str, set[int]]:
    """`# Step N · box:` comments above the functions of a file -> {function: {N}}."""
    out: dict[str, set[int]] = {}
    pending: int | None = None
    cls = ""
    for line in (root / rel).read_text("utf-8").splitlines():
        if m := re.match(r"^class (\w+)", line):
            cls = m.group(1)
        elif re.match(r"^\S", line) and not line.startswith(("#", "@")):
            cls = ""
        if m := re.match(r"^\s*# Step (\d+) · ", line):
            pending = int(m.group(1))
            continue
        if pending is not None:
            if m := re.match(r"^(\s*)(?:def|class) (\w+)", line):
                name = f"{cls}.{m.group(2)}" if m.group(1) and cls else m.group(2)
                out.setdefault(name, set()).add(pending)
                pending = None
            elif not line.strip().startswith("@"):
                pending = None
    return out
