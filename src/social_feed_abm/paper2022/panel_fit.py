"""Fit the posting rule, feed window and spreads to the paper's chronological runs.

The paper shows one chronological simulation per case (Figs. 3(a), 5(a) and
B.1(a)): the mean and standard deviation of five runs at each step, decoded
in ``calibration_evidence.json`` as five-run totals of story tweets.  With
Table 3's probabilities fixed, a model setting is scored by how likely those
totals are under it:

* each step's five-run total is a sum of five independent per-run counts with
  the simulated mean and variance at that step: negative binomial, or Poisson
  when the counts are not over-dispersed;
* steps count as independent (a composite likelihood), so ``calibrate`` finds
  the gap a re-fit can open by chance by drawing five-run panels from the
  best fit;
* each case keeps its own best spread ratio for each mechanism (a profile).

The runner is ``scripts/run_paper2022_panel_fit.py``.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from statistics import mean
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .best_reading import Readings
from .recovery import Panel

PANEL_FIT_PROFILE = "paper_best_reading_panel_fit"
RUNS_PER_PANEL = 5

# (mechanism id, spread ratio, case name)
Cell = Tuple[str, float, str]


@dataclass(frozen=True)
class Mechanism:
    """The unpublished rules fitted to the panels."""

    reshare_unit: str
    feed_window: Optional[int]
    story_posting: str
    post_probability: float

    def __post_init__(self) -> None:
        Readings().with_overrides(self.overrides())  # validates every value

    @property
    def id(self) -> str:
        unit = {"per_item": "item", "per_view": "view"}.get(self.reshare_unit, self.reshare_unit)
        window = "latest" if self.feed_window is None else "w%d" % self.feed_window
        posting = "once" if self.story_posting == "once" else "q%g" % self.post_probability
        return "%s_%s_%s" % (unit, window, posting)

    def overrides(self) -> Dict[str, Any]:
        return {
            "reshare_unit": self.reshare_unit,
            "feed_window": self.feed_window,
            "story_posting": self.story_posting,
            "post_probability": self.post_probability,
        }

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.overrides(), id=self.id)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Mechanism":
        window = raw["feed_window"]
        return cls(
            reshare_unit=str(raw["reshare_unit"]),
            feed_window=None if window is None else int(window),
            story_posting=str(raw["story_posting"]),
            post_probability=float(raw["post_probability"]),
        )


def mechanism_grid(raw: Mapping[str, Any]) -> List[Mechanism]:
    """Every declared combination of reshare unit, feed window and posting rule."""

    mechanisms = [
        Mechanism.from_dict(dict(posting, reshare_unit=unit, feed_window=window))
        for unit in raw["reshare_unit"]
        for window in raw["feed_window"]
        for posting in raw["posting"]
    ]
    identifiers = [mechanism.id for mechanism in mechanisms]
    if not mechanisms or len(set(identifiers)) != len(identifiers):
        raise ValueError("the mechanism grid must be non-empty and list each mechanism once")
    return mechanisms


def panel_counts(runs: Sequence[Sequence[float]], panel: Panel) -> List[Tuple[int, ...]]:
    """Each run's story tweets at the panel's steps."""

    counts = []
    for run in runs:
        row = []
        for step in panel.steps:
            tweets = run[step] / panel.phi_per_tweet
            whole = int(round(tweets))
            if abs(tweets - whole) > 1e-6:
                raise ValueError(
                    "Phi at step %d is not a whole number of tweets at %g Phi each"
                    % (step, panel.phi_per_tweet)
                )
            row.append(whole)
        counts.append(tuple(row))
    return counts


@dataclass(frozen=True)
class StepMoments:
    """Per-run mean and variance of story tweets at each panel step."""

    means: Tuple[float, ...]
    variances: Tuple[float, ...]
    runs: int

    def to_dict(self) -> Dict[str, Any]:
        return {"means": list(self.means), "variances": list(self.variances), "runs": self.runs}


def step_moments(counts: Sequence[Sequence[int]], floor_tweets: float) -> StepMoments:
    """Moments of the per-run counts; each mean is at least ``floor_tweets`` over all runs."""

    n_runs = len(counts)
    if n_runs < 2:
        raise ValueError("moments need at least two runs")
    if floor_tweets <= 0:
        raise ValueError("the mean floor must be positive")
    means = []
    variances = []
    for column in zip(*counts):
        average = sum(column) / n_runs
        means.append(max(average, floor_tweets / n_runs))
        variances.append(sum((value - average) ** 2 for value in column) / (n_runs - 1))
    return StepMoments(tuple(means), tuple(variances), n_runs)


def total_log_probability(
    total: int, average: float, variance: float, runs: int = RUNS_PER_PANEL
) -> float:
    """log P(the sum of ``runs`` independent per-run counts equals ``total``).

    Negative binomial with the per-run mean and variance; Poisson when the
    variance does not exceed the mean.  The negative binomial is written with
    ``log1p`` terms so that it tends smoothly to the Poisson as the variance
    approaches the mean (the textbook gamma-function form cancels badly there).
    """

    if total < 0 or average <= 0 or runs < 1:
        raise ValueError("need a non-negative total, a positive mean and at least one run")
    expected = runs * average
    poisson = total * math.log(expected) - math.lgamma(total + 1)
    if variance <= average:
        return poisson - expected
    size = runs * average * average / (variance - average)
    return (
        poisson
        - size * math.log1p(expected / size)
        + sum(math.log1p((index - expected) / (size + expected)) for index in range(total))
    )


class CellScorer:
    """Panel log-likelihood under one cell's moments, caching repeated step totals."""

    def __init__(self, moments: StepMoments) -> None:
        self.moments = moments
        self._terms = {}  # type: Dict[Tuple[int, int], float]

    def score(self, totals: Sequence[int]) -> float:
        if len(totals) != len(self.moments.means):
            raise ValueError("the totals and the moments cover different steps")
        value = 0.0
        for index, total in enumerate(totals):
            term = self._terms.get((index, total))
            if term is None:
                term = total_log_probability(
                    total, self.moments.means[index], self.moments.variances[index]
                )
                self._terms[(index, total)] = term
            value += term
        return value


def panel_log_likelihood(totals: Sequence[int], moments: StepMoments) -> float:
    return CellScorer(moments).score(totals)


def profile(scores: Mapping[Cell, float]) -> Dict[str, Dict[str, Any]]:
    """Each mechanism's log-likelihood with every case at its own best spread ratio.

    Ties go to the smaller ratio.  Every mechanism must cover every case.
    """

    cases = sorted({case for _, _, case in scores})
    best = {}  # type: Dict[Tuple[str, str], Tuple[float, float]]
    for (mechanism, ratio, case), value in scores.items():
        current = best.get((mechanism, case))
        if current is None or value > current[0] or (value == current[0] and ratio < current[1]):
            best[(mechanism, case)] = (value, ratio)
    profiled = {}
    for mechanism in sorted({mechanism for mechanism, _, _ in scores}):
        missing = [case for case in cases if (mechanism, case) not in best]
        if missing:
            raise ValueError("%s has no score for %s" % (mechanism, ", ".join(missing)))
        profiled[mechanism] = {
            "log_likelihood": sum(best[(mechanism, case)][0] for case in cases),
            "cases": {
                case: {
                    "log_likelihood": best[(mechanism, case)][0],
                    "spread_ratio": best[(mechanism, case)][1],
                }
                for case in cases
            },
        }
    return profiled


def ranked(profiled: Mapping[str, Mapping[str, Any]]) -> List[str]:
    """Mechanisms from best to worst profile log-likelihood (ties by id)."""

    return sorted(profiled, key=lambda mechanism: (-profiled[mechanism]["log_likelihood"], mechanism))


def calibrate(
    best: str,
    paper: Mapping[str, Sequence[int]],
    moments: Mapping[Cell, StepMoments],
    draws: Mapping[str, Sequence[Sequence[int]]],
    panels: int,
    coverage: float,
    seed: int,
) -> Dict[str, Any]:
    """Calibrate the profile log-likelihood with five-run panels drawn from the best fit.

    ``draws`` holds fresh per-run counts of the best fit for each case, at the
    spread ratio the paper's panels give it under ``moments``.  Each drawn
    panel is re-fitted with every mechanism and ratio in ``moments``; the
    ``coverage`` point of how far the best re-fit beats the true mechanism is
    the threshold for fitting as well as the best.  The p-values are the
    shares of drawn panels at most as likely under the best fit as the paper's.
    """

    if panels < 2 or not 0.0 < coverage < 1.0:
        raise ValueError("need at least two panels and a coverage within (0, 1)")
    cases = sorted(paper)
    scorers = {cell: CellScorer(cell_moments) for cell, cell_moments in moments.items()}
    by_mechanism = {}  # type: Dict[str, Dict[str, List[CellScorer]]]
    for (mechanism, _, case), scorer in scorers.items():
        by_mechanism.setdefault(mechanism, {}).setdefault(case, []).append(scorer)
    if best not in by_mechanism:
        raise ValueError("the best mechanism has no moments")
    fitted = profile({cell: scorer.score(paper[cell[2]]) for cell, scorer in scorers.items()})
    ratios = {case: fitted[best]["cases"][case]["spread_ratio"] for case in cases}
    own = {case: scorers[(best, ratios[case], case)] for case in cases}
    paper_scores = {case: own[case].score(paper[case]) for case in cases}
    pools = {case: [tuple(run) for run in draws[case]] for case in cases}
    for case in cases:
        if len(pools[case]) < RUNS_PER_PANEL:
            raise ValueError("%s needs at least %d drawn runs" % (case, RUNS_PER_PANEL))

    rng = random.Random(seed)
    gaps = []
    drawn = {case: [] for case in cases}  # type: Dict[str, List[float]]
    for _ in range(panels):
        totals = {
            case: [sum(column) for column in zip(*rng.sample(pools[case], RUNS_PER_PANEL))]
            for case in cases
        }
        refits = {
            mechanism: sum(
                max(scorer.score(totals[case]) for scorer in per_case[case]) for case in cases
            )
            for mechanism, per_case in by_mechanism.items()
        }
        gaps.append(max(refits.values()) - refits[best])
        for case in cases:
            drawn[case].append(own[case].score(totals[case]))
    drawn_totals = [sum(drawn[case][index] for case in cases) for index in range(panels)]
    paper_total = sum(paper_scores.values())
    return {
        "threshold": upper_point(gaps, coverage),
        "coverage": coverage,
        "panels": panels,
        "gap_quantiles": quantiles(gaps),
        "true_mechanism_refits_best_share": mean(1.0 if gap <= 0.0 else 0.0 for gap in gaps),
        "spread_ratios": ratios,
        "paper_log_likelihood": paper_scores,
        "paper_log_likelihood_total": paper_total,
        "drawn_log_likelihood": {case: quantiles(drawn[case]) for case in cases},
        "p_values": {
            case: mean(1.0 if value <= paper_scores[case] else 0.0 for value in drawn[case])
            for case in cases
        },
        "p_value_total": mean(1.0 if value <= paper_total else 0.0 for value in drawn_totals),
    }


def upper_point(values: Sequence[float], coverage: float) -> float:
    """Smallest value with at least ``coverage`` of the values at or below it."""

    ordered = sorted(values)
    return ordered[max(0, int(math.ceil(coverage * len(ordered))) - 1)]


def quantiles(values: Sequence[float]) -> Dict[str, float]:
    ordered = sorted(values)
    last = len(ordered) - 1
    return {
        label: ordered[int(round(share * last))]
        for label, share in (("min", 0.0), ("q05", 0.05), ("median", 0.5), ("q95", 0.95), ("max", 1.0))
    }
