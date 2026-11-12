# Step 8 · Supplier score: weekly risk scores of the open PO lines, appended to the package (kept
#   up to date in parallel).
# Input -> output: features + model files -> risk_scores table.
# Called by: innova_agent/nightly/runner.py (make nightly STEPS=score).
"""Step 3, `score`: weekly risk scores of the open PO lines, appended to the package.

Loads silver's saved model through a model card (JSON, paths relative to the card):

    {"model_version": "risk_v2_2026-11-01",
     "booster": "risk_booster.json",          # xgboost Booster.save_model (binary:logistic)
     "calibrator": "risk_isotonic.joblib",    # sklearn IsotonicRegression fit on validation
     "regressor": "risk_slip_booster.json",   # optional: days late (reg objective)
     "features": ["supplier_group", "qty", ...],          # model input order
     "categories": {"supplier_group": ["1901", "1902"]}}  # training category order

p_late = calibrator(booster(features)) in [0, 1]. expected_slip_days = the regressor's
prediction (≥ 0) when the card has one, else null (the contract allows it). top_reasons = the
three features with the largest positive contributions (`pred_contribs`), joined with ';'.
Rows for (Monday, scored_by) replace any earlier rows for that pair, so a rerun is idempotent.
The calibrator is a pickle (joblib, the format of silver's training): loading it can run code,
so only a card produced by silver's own training is loaded, and model files writable by group
or others are refused.
"""

import json
import stat
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, ValidationError

from innova_agent.machine import ensure_package_allowed
from steps.s01_email_in.package import read_manifest, replace_table
from steps.s08_supplier_score.features import CATEGORICAL, FEATURES, FeatureRows, build_features
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.nightly.config import ScoreConfig

if TYPE_CHECKING:
    import numpy.typing as npt

TOP_REASONS = 3


class ScoreError(ValueError):
    """The model card or the package cannot be scored. Names only, never values."""


class ModelCard(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    model_version: str | None = None
    booster: Path
    calibrator: Path
    regressor: Path | None = None
    features: list[str]
    categories: dict[str, list[str]] = {}


@dataclass(frozen=True)
class ScoreResult:
    as_of: date
    skipped: bool
    counts: dict[str, int]


def _check_model_file(path: Path | None) -> None:
    """The calibrator is a pickle: loading it runs code. Refuse files others could replace."""
    if path is None:
        return
    if not path.is_file():
        raise ScoreError(f"model file missing: {path.name}")
    if path.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise ScoreError(f"model file {path.name} is writable by group or others; refusing")


def load_card(path: Path) -> ModelCard:
    try:
        raw = json.loads(Path(path).read_text("utf-8"))
        card = ModelCard.model_validate(raw)
    except (OSError, ValueError, ValidationError) as exc:
        raise ScoreError(f"model card unreadable: {type(exc).__name__}") from None
    base = Path(path).resolve().parent
    resolved = card.model_copy(
        update={
            "booster": base / card.booster,
            "calibrator": base / card.calibrator,
            "regressor": base / card.regressor if card.regressor else None,
        }
    )
    for model_file in (resolved.booster, resolved.calibrator, resolved.regressor):
        _check_model_file(model_file)
    unsupported = [f for f in card.features if f not in FEATURES]
    if unsupported:
        raise ScoreError(f"features not built by the nightly job: {unsupported}")
    uncoded = [f for f in card.features if f in CATEGORICAL and f not in card.categories]
    if uncoded:
        raise ScoreError(f"categorical features without categories in the card: {uncoded}")
    return resolved


def encode(rows: FeatureRows, card: ModelCard) -> "npt.NDArray[np.float32]":
    """Feature matrix in the card's order; categories → their training code, unknown → NaN."""
    columns = []
    for name in card.features:
        values = rows.table.column(name).to_pylist()
        if name in CATEGORICAL:
            codes = {c: float(i) for i, c in enumerate(card.categories[name])}
            columns.append([codes.get(v, np.nan) if v is not None else np.nan for v in values])
        else:
            columns.append([np.nan if v is None else float(v) for v in values])
    return np.asarray(columns, dtype=np.float32).T.reshape(len(rows.keys), len(card.features))


def _xgb() -> Any:
    try:
        import xgboost
    except ImportError:
        raise ScoreError("xgboost missing: install the extra (uv sync --extra risk)") from None
    return xgboost


def _top_reasons(contribs: "npt.NDArray[Any]", names: list[str]) -> list[str | None]:
    out: list[str | None] = []
    for row in contribs:
        order = [i for i in np.argsort(-row, kind="stable")[:TOP_REASONS] if row[i] > 0]
        out.append(";".join(names[i] for i in order) or None)
    return out


def predict(rows: FeatureRows, card: ModelCard) -> dict[str, list[Any]]:
    """p_late, expected_slip_days and top_reasons per row of `rows`."""
    import joblib

    xgb = _xgb()
    matrix = encode(rows, card)
    types = ["c" if f in CATEGORICAL else "q" for f in card.features]
    dm = xgb.DMatrix(
        matrix, feature_names=card.features, feature_types=types, enable_categorical=True
    )
    booster = xgb.Booster()
    booster.load_model(str(card.booster))
    raw = booster.predict(dm)
    calibrator = joblib.load(card.calibrator)  # noqa: S301 - silver's own model file
    p_late = np.clip(np.asarray(calibrator.predict(raw), dtype=float), 0.0, 1.0)
    slip: list[float | None] = [None] * len(raw)
    if card.regressor is not None:
        regressor = xgb.Booster()
        regressor.load_model(str(card.regressor))
        slip = [round(max(0.0, float(v)), 1) for v in regressor.predict(dm)]
    contribs = booster.predict(dm, pred_contribs=True)[:, : len(card.features)]
    return {
        "p_late": [float(p) for p in p_late],
        "expected_slip_days": slip,
        "top_reasons": _top_reasons(contribs, card.features),
    }


def _existing(data_dir: Path) -> pa.Table:
    path = data_dir / cs.CONTRACT_DIR / cs.RISK_SCORES.file
    if not path.is_file():
        return cs.RISK_SCORES.schema.empty_table()
    return pq.read_table(path).select(cs.RISK_SCORES.schema.names).cast(cs.RISK_SCORES.schema)


def _same_week(table: pa.Table, monday: date, scored_by: str) -> pa.ChunkedArray:
    return pc.and_(
        pc.equal(table.column("as_of"), pa.scalar(monday, pa.date32())),
        pc.equal(table.column("scored_by"), scored_by),
    )


def run_score(cfg: ScoreConfig, data_dir: Path, as_of: date) -> ScoreResult:
    """Score the open lines as of the Monday of `as_of`'s week and append them to the package.
    On another weekday the week is scored only if the package has no rows for it yet."""
    ensure_package_allowed(data_dir)  # MACHINE=laptop: never score a real package
    monday = as_of - timedelta(days=as_of.weekday())
    existing = _existing(data_dir)
    same = _same_week(existing, monday, cfg.scored_by)
    already = int(pc.sum(same).as_py() or 0)
    if as_of != monday and already:
        return ScoreResult(monday, True, {"existing_rows": already})
    card = load_card(cfg.model_card)
    version = cfg.model_version or card.model_version
    if not version:
        raise ScoreError("model_version missing in the card and the config")
    export_date = date.fromisoformat(str(read_manifest(data_dir)["export_date"]))
    rows = build_features(
        data_dir, monday, include_overdue=cfg.include_overdue, live=monday >= export_date
    )
    scores = predict(rows, card) if rows.keys else {
        "p_late": [], "expected_slip_days": [], "top_reasons": []
    }  # fmt: skip
    new = pa.Table.from_pydict(
        {
            "as_of": [monday] * len(rows.keys),
            "a": [k[0] for k in rows.keys],
            "s": [k[1] for k in rows.keys],
            "n": [k[2] for k in rows.keys],
            "r": [k[3] for k in rows.keys],
            **scores,
            "scored_by": [cfg.scored_by] * len(rows.keys),
            "model_version": [version] * len(rows.keys),
        },
        schema=cs.RISK_SCORES.schema,
    )
    kept = existing.filter(pc.invert(same))
    replace_table(data_dir, cs.RISK_SCORES.name, pa.concat_tables([kept, new]))
    check_package(data_dir)
    counts = {
        "scored": new.num_rows,
        "replaced": already,
        "risk_rows": kept.num_rows + new.num_rows,
    }
    return ScoreResult(monday, False, counts)
