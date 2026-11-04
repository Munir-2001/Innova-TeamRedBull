"""`evidence whatif`: Monte Carlo of late customer lines avoided.

Each truly-late customer line the replay's alerts caught before its due is avoided with
probability = save rate (a planner acted in time and it worked). Seeded `random.Random`: the same
seed gives the same numbers. Outputs per rate: mean, p5, p50, p95 of the lines avoided and of
their share of all truly-late customer lines in the window.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass

from innova_agent.evidence.report import Stat
from innova_agent.evidence.stats import mean, quantile

DEFAULT_RATES = (0.2, 0.3, 0.5)
RATE_LABELS = ("low", "mid", "high")
SECTION = "late customer lines avoided"


@dataclass(frozen=True)
class Simulation:
    label: str
    rate: float
    caught: int
    total: int
    avoided: tuple[int, ...]  # one per run

    @property
    def shares(self) -> list[float]:
        return [a / self.total if self.total else 0.0 for a in self.avoided]

    @property
    def mean_avoided(self) -> float:
        return mean([float(a) for a in self.avoided]) or 0.0


def rate_labels(rates: Sequence[float]) -> list[str]:
    """low/mid/high for three rates (in ascending order), else `rate=<r>`."""
    if len(rates) == len(RATE_LABELS):
        order = sorted(range(len(rates)), key=lambda i: rates[i])
        labels = [""] * len(rates)
        for label, i in zip(RATE_LABELS, order, strict=True):
            labels[i] = label
        return labels
    return [f"rate={r:g}" for r in rates]


def simulate(caught: int, total: int, rate: float, runs: int, seed: int, label: str) -> Simulation:
    if not 0.0 <= rate <= 1.0:
        raise ValueError(f"save rate must be within [0, 1], not {rate}")
    if runs < 1:
        raise ValueError("runs must be >= 1")
    rng = random.Random(seed)  # noqa: S311  (a seeded simulation, not security)
    avoided = tuple(sum(rng.random() < rate for _ in range(caught)) for _ in range(runs))
    return Simulation(label, rate, caught, total, avoided)


def simulate_all(
    caught: int, total: int, rates: Sequence[float], runs: int, seed: int
) -> list[Simulation]:
    return [
        simulate(caught, total, rate, runs, seed, label)
        for rate, label in zip(rates, rate_labels(rates), strict=True)
    ]


def whatif_stats(sims: Sequence[Simulation]) -> list[Stat]:
    stats: list[Stat] = []
    for sim in sims:
        group = f"{sim.label} (save rate {sim.rate:g})"
        lines = [float(a) for a in sim.avoided]
        stats.append(Stat(SECTION, group, "caught before due", sim.caught, sim.total))
        stats.append(Stat(SECTION, group, "lines mean", mean(lines), len(lines)))
        for q in (0.05, 0.5, 0.95):
            stats.append(Stat(SECTION, group, f"lines p{round(q * 100)}", quantile(lines, q)))
        stats.append(Stat(SECTION, group, "share mean", mean(sim.shares), len(lines)))
        for q in (0.05, 0.5, 0.95):
            stats.append(Stat(SECTION, group, f"share p{round(q * 100)}", quantile(sim.shares, q)))
    return stats
