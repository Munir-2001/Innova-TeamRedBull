"""`reference.allocate`: the same semantics as `build_impact_v0.py::allocate`."""

from datetime import date

import pytest

from steps.s05_stock_and_other_supply.allocate import allocate

D = date


@pytest.mark.parametrize(
    ("demands", "supplies", "expected"),
    [
        pytest.param(
            [("a", D(2026, 1, 10), 10.0)],
            [(D(2026, 1, 5), 10.0)],
            {"a": D(2026, 1, 5)},
            id="one supply covers one demand on its arrival",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 10.0), ("b", D(2026, 1, 20), 10.0)],
            [(D(2026, 1, 5), 10.0), (D(2026, 1, 25), 10.0)],
            {"a": D(2026, 1, 5), "b": D(2026, 1, 25)},
            id="cover = first supply date where cumulative supply reaches cumulative demand",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 15.0), ("b", D(2026, 1, 20), 5.0)],
            [(D(2026, 1, 5), 10.0), (D(2026, 1, 25), 10.0)],
            {"a": D(2026, 1, 25), "b": D(2026, 1, 25)},
            id="earlier need is served first and takes the second arrival",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 10.0), ("b", D(2026, 1, 20), 10.0), ("c", D(2026, 1, 30), 10.0)],
            [(D(2026, 1, 5), 10.0), (D(2026, 1, 25), 5.0)],
            {"a": D(2026, 1, 5), "b": None, "c": None},
            id="not enough supply -> None for the uncovered demands",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 20.0)],
            [(D(2026, 1, 25), 10.0), (D(2026, 1, 5), 10.0)],
            {"a": D(2026, 1, 25)},
            id="supplies are sorted inside",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 0.0), ("b", D(2026, 1, 20), 5.0)],
            [(D(2026, 1, 15), 5.0)],
            {"a": D(2026, 1, 10), "b": D(2026, 1, 15)},
            id="zero demand before any cumulative demand -> its own need date",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), None), ("b", D(2026, 1, 20), 5.0)],
            [(D(2026, 1, 15), 5.0)],
            {"a": D(2026, 1, 10), "b": D(2026, 1, 15)},
            id="qty None is treated as 0",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), -5.0), ("b", D(2026, 1, 20), 5.0)],
            [(D(2026, 1, 15), 5.0)],
            {"a": D(2026, 1, 10), "b": D(2026, 1, 15)},
            id="negative qty is clamped to 0",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 5.0), ("b", D(2026, 1, 20), 0.0)],
            [(D(2026, 1, 15), 5.0)],
            {"a": D(2026, 1, 15), "b": D(2026, 1, 15)},
            id="zero demand after cumulative demand -> the last consumed supply date (reference)",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 0.1 + 0.2)],
            [(D(2026, 1, 5), 0.3)],
            {"a": D(2026, 1, 5)},
            id="1e-9 tolerance absorbs float noise",
        ),
        pytest.param(
            [("a", D(2026, 1, 10), 10.0)],
            [],
            {"a": None},
            id="no supply at all -> None",
        ),
        pytest.param(
            [],
            [(D(2026, 1, 5), 10.0)],
            {},
            id="no demand -> empty",
        ),
    ],
)
def test_allocate(
    demands: list[tuple[str, date, float | None]],
    supplies: list[tuple[date, float]],
    expected: dict[str, date | None],
) -> None:
    assert allocate(demands, supplies) == expected


def test_allocate_keeps_integer_keys_and_does_not_mutate_inputs() -> None:
    demands = [(0, D(2026, 1, 10), 4.0), (1, D(2026, 1, 12), 4.0)]
    supplies = [(D(2026, 1, 20), 8.0), (D(2026, 1, 1), 1.0)]
    before = list(supplies)

    out = allocate(demands, supplies)

    assert out == {0: D(2026, 1, 20), 1: D(2026, 1, 20)}
    assert supplies == before
