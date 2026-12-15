"""Parameter recovery for the ``paper_best_reading`` profile.

Gausen, Luk and Guo (2022) calibrate their behaviour probabilities by
minimising the error between simulated and observed Phi under the
chronological feed (Section 4.3).  This module repeats that calibration on the
best-reading model with the mechanism reading held fixed.  If a reading
matches the paper's code, the published probabilities should come out as a
good fit; if the published values fit far worse than others in the authors'
own search ranges, the reading is wrong.

* Search design: Table 3's values are points of one Sobol sequence on round
  ranges (``experiments/paper2022/calibration_evidence.json``), so candidates
  are drawn exactly as the authors drew theirs.
* Error: the mean squared error between the mean Phi of five runs and the
  observed series.  ``expected_error`` estimates it without bias from any
  number of runs.
* ``recovery_test``: pool, small calibrations, fresh-seed re-evaluation and a
  verdict on the published values.
* ``panel_check`` and ``error_by_runs``: the paper's own chronological panels
  and Fig. A.1, as a direct test of a reading at the published values.
* ``independent_search``: feeds the simulator to the repository's surrogate
  search, with means and standard deviations free.

Chronological runs come from ``paper2022.chronological``, a fast equivalent of
the best-reading simulator under that feed.

Standard-library only and deterministic given the seeds.  Callers supply the
``simulate`` callback (normally backed by a process pool), so results do not
depend on the worker count.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace
from statistics import mean, median, pstdev
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .best_reading import (
    BestReadingCase,
    Readings,
    SimulationSettings,
    clipped_normal_mean,
    derive_seed,
)
from .calibration import run_calibration_search
from .chronological import chronological_runs


RECOVERY_PROFILE = "paper_best_reading_recovery"
PROBABILITIES = ("p_reshare", "p_reject", "p_online")
PANEL_STATISTICS = ("first_step", "early", "late", "level")
VERDICTS = ("recovered", "not_identified", "not_recovered")

Series = Sequence[float]
Simulate = Callable[[Sequence[Mapping[str, float]], int, str], List[List[List[float]]]]


# ---------------------------------------------------------------------------
# The paper's search design.
# ---------------------------------------------------------------------------

_SOBOL_BITS = 30
# Bratley and Fox (1988) primitive polynomials and initial direction numbers.
_SOBOL_POLYNOMIALS = (1, 3, 7, 11, 13, 19)
_SOBOL_INITIAL = ((1,), (1,), (1, 1), (1, 3, 7), (1, 1, 5), (1, 3, 1, 1))


def _direction_numbers(dimension: int) -> List[int]:
    if dimension == 0:
        numbers = [1] * _SOBOL_BITS
    else:
        polynomial = _SOBOL_POLYNOMIALS[dimension]
        degree = polynomial.bit_length() - 1
        numbers = list(_SOBOL_INITIAL[dimension])
        for index in range(len(numbers), _SOBOL_BITS):
            value = numbers[index - degree]
            for lag in range(1, degree + 1):
                if (polynomial >> (degree - lag)) & 1:
                    value ^= numbers[index - lag] << lag
            numbers.append(value)
    return [number << (_SOBOL_BITS - 1 - index) for index, number in enumerate(numbers)]


_SOBOL_DIRECTIONS = tuple(
    _direction_numbers(dimension) for dimension in range(len(_SOBOL_POLYNOMIALS))
)


def sobol_point(position: int, dimensions: int = len(PROBABILITIES)) -> Tuple[float, ...]:
    """The Sobol point at ``position`` in Gray-code order.

    The order of the ``sobol`` and ``sobol_seq`` Python packages: position 0
    is the origin and position 1 is (0.5, 0.5, ...).
    """

    if not 1 <= dimensions <= len(_SOBOL_DIRECTIONS):
        raise ValueError("dimensions must be within [1, %d]" % len(_SOBOL_DIRECTIONS))
    if not 0 <= position < 1 << _SOBOL_BITS:
        raise ValueError("position is outside the sequence")
    gray = position ^ (position >> 1)
    point = []
    for directions in _SOBOL_DIRECTIONS[:dimensions]:
        value = 0
        for bit, direction in enumerate(directions):
            if (gray >> bit) & 1:
                value ^= direction
        point.append(value / (1 << _SOBOL_BITS))
    return tuple(point)


@dataclass(frozen=True)
class SearchDesign:
    """One case's published search ranges and its point in the Sobol sequence."""

    case_name: str
    position: int
    parameters: Tuple[str, ...]
    ranges: Tuple[Tuple[float, float], ...]

    def __post_init__(self) -> None:
        if sorted(self.parameters) != sorted(PROBABILITIES):
            raise ValueError("the design must cover %s" % ", ".join(PROBABILITIES))
        if len(self.ranges) != len(self.parameters):
            raise ValueError("every parameter needs one range")
        if any(not 0.0 <= low < high <= 1.0 for low, high in self.ranges):
            raise ValueError("ranges must satisfy 0 <= low < high <= 1")

    def candidate(self, position: int) -> Dict[str, float]:
        """Parameter values at a position of the sequence."""

        return {
            name: low + unit * (high - low)
            for name, (low, high), unit in zip(
                self.parameters, self.ranges, sobol_point(position, len(self.parameters))
            )
        }

    @classmethod
    def from_evidence(cls, evidence: Mapping[str, Any], case_name: str) -> "SearchDesign":
        item = evidence_item(evidence, "search_design")
        entry = item["cases"][case_name]
        parameters = tuple(item["dimension_order"])
        return cls(
            case_name=case_name,
            position=int(entry["position"]),
            parameters=parameters,
            ranges=tuple(
                (float(entry["ranges"][name][0]), float(entry["ranges"][name][1]))
                for name in parameters
            ),
        )


def evidence_item(evidence: Mapping[str, Any], item_id: str) -> Mapping[str, Any]:
    for item in evidence.get("items", ()):
        if item.get("id") == item_id:
            return item
    raise ValueError("evidence file has no item %s" % item_id)


def published_parameters(case: BestReadingCase) -> Dict[str, float]:
    return {name: getattr(case, name) for name in PROBABILITIES}


# ---------------------------------------------------------------------------
# Calibration error.
# ---------------------------------------------------------------------------


def expected_error(
    runs: Sequence[Series], observed: Mapping[int, float], averaged_runs: int
) -> float:
    """Expected squared error of the mean of ``averaged_runs`` runs.

    With exactly that many runs this is the plain error of their mean, the
    quantity a calibration sees.  With more runs it is an unbiased estimate of
    that error's expected value: the squared distance of the long-run mean
    plus the variance left after averaging ``averaged_runs`` runs.
    """

    count = len(runs)
    if count != averaged_runs and count < 2:
        raise ValueError("at least two runs are needed to estimate the variance")
    total = 0.0
    for hour, target in observed.items():
        values = [run[hour] for run in runs]
        average = math.fsum(values) / count
        total += (average - target) ** 2
        if count != averaged_runs:
            variance = math.fsum((value - average) ** 2 for value in values) / (count - 1)
            total += variance / averaged_runs - variance / count
    return total / len(observed)


def root(value: float) -> float:
    return math.sqrt(max(0.0, value))


def error_by_runs(
    runs: Sequence[Series], observed: Mapping[int, float], counts: Sequence[int]
) -> Dict[int, float]:
    """Expected root error against the number of averaged runs (Fig. A.1)."""

    return {count: root(expected_error(runs, observed, count)) for count in counts}


def group_errors(
    runs: Sequence[Series],
    observed: Mapping[int, float],
    averaged_runs: int,
    groups: int,
    seed: int,
) -> List[float]:
    """Errors of random groups of distinct runs: the spread one calibration call sees."""

    if len(runs) < averaged_runs:
        raise ValueError("not enough runs for one group")
    rng = random.Random(seed)
    return [
        expected_error(rng.sample(runs, averaged_runs), observed, averaged_runs)
        for _ in range(groups)
    ]


def no_spread_error(seed_phi: float, observed: Mapping[int, float]) -> float:
    """Squared error of a model whose story is never shared after the seed step."""

    return mean(
        ((seed_phi if hour == 0 else 0.0) - target) ** 2 for hour, target in observed.items()
    )


# ---------------------------------------------------------------------------
# Recovery test.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecoverySettings:
    averaged_runs: int = 5
    pool_size: int = 320
    block_size: int = 32
    reference_points: int = 64
    evaluation_runs: int = 30
    finalists: int = 4
    confirmation_runs: int = 150
    near_best_noise_sds: float = 1.0
    identified_share: float = 0.25
    groups: int = 2000

    def __post_init__(self) -> None:
        if self.averaged_runs < 1 or self.groups < 2 or self.finalists < 1:
            raise ValueError("averaged_runs, groups and finalists must be positive")
        if self.block_size < 1 or self.pool_size % self.block_size:
            raise ValueError("pool_size must be a multiple of block_size")
        if not 1 <= self.reference_points <= self.pool_size:
            raise ValueError("reference_points must be within the pool")
        if min(self.evaluation_runs, self.confirmation_runs) < max(2, self.averaged_runs):
            raise ValueError("evaluation and confirmation need at least averaged_runs runs")
        if self.near_best_noise_sds <= 0 or not 0.0 < self.identified_share < 1.0:
            raise ValueError("near_best_noise_sds and identified_share are out of range")


def recovery_verdict(
    published_error: float,
    best_error: float,
    noise: float,
    reference_errors: Sequence[float],
    near_best_noise_sds: float,
    identified_share: float,
) -> Dict[str, Any]:
    """Compare the published values with the best fit and with typical points."""

    limit = best_error + near_best_noise_sds * noise
    near_best_share = mean(1.0 if error <= limit else 0.0 for error in reference_errors)
    if published_error > limit:
        verdict = "not_recovered"
    elif near_best_share > identified_share:
        verdict = "not_identified"
    else:
        verdict = "recovered"
    excess = published_error - best_error
    return {
        "verdict": verdict,
        "excess_in_noise_units": excess / noise if noise > 0 else (0.0 if excess <= 0 else None),
        "near_best_share": near_best_share,
        "reference_share_better_than_published": mean(
            1.0 if error < published_error else 0.0 for error in reference_errors
        ),
    }


def recovery_test(
    design: SearchDesign,
    published: Mapping[str, float],
    observed: Mapping[int, float],
    simulate: Simulate,
    settings: RecoverySettings,
    seed: int,
) -> Dict[str, Any]:
    """Calibrate over the authors' design and judge the published values.

    ``simulate(candidates, n_runs, stage)`` returns each candidate's
    chronological Phi series; every stage must use fresh seeds, so no point is
    judged on the runs that selected it.
    """

    averaged = settings.averaged_runs
    positions = list(range(1, settings.pool_size + 1))
    candidates = {position: design.candidate(position) for position in positions}

    pool_errors = {
        position: expected_error(runs, observed, averaged)
        for position, runs in zip(
            positions,
            simulate([candidates[position] for position in positions], averaged, "pool"),
        )
    }
    winners = [
        min(positions[start : start + settings.block_size], key=lambda item: (pool_errors[item], item))
        for start in range(0, settings.pool_size, settings.block_size)
    ]

    references = positions[: settings.reference_points]
    evaluated = sorted(set(references) | set(winners))
    evaluation_runs = simulate(
        [candidates[position] for position in evaluated] + [dict(published)],
        settings.evaluation_runs,
        "evaluation",
    )
    errors = {
        position: expected_error(runs, observed, averaged)
        for position, runs in zip(evaluated, evaluation_runs)
    }

    finalists = sorted(evaluated, key=lambda item: (errors[item], item))[: settings.finalists]
    confirmation_runs = simulate(
        [candidates[position] for position in finalists] + [dict(published)],
        settings.confirmation_runs,
        "confirmation",
    )
    confirmed = [expected_error(runs, observed, averaged) for runs in confirmation_runs]
    published_error = confirmed[-1]
    best_index = min(range(len(confirmed)), key=lambda index: confirmed[index])
    best_position = finalists[best_index] if best_index < len(finalists) else None
    best_parameters = dict(published) if best_position is None else candidates[best_position]

    best_groups = group_errors(
        confirmation_runs[best_index],
        observed,
        averaged,
        settings.groups,
        derive_seed(seed, "best_fit_groups"),
    )
    published_groups = group_errors(
        confirmation_runs[-1],
        observed,
        averaged,
        settings.groups,
        derive_seed(seed, "published_groups"),
    )
    noise = pstdev(best_groups)
    verdict = recovery_verdict(
        published_error,
        confirmed[best_index],
        noise,
        [errors[position] for position in references],
        settings.near_best_noise_sds,
        settings.identified_share,
    )
    ranked = sorted((error, position) for position, error in errors.items())
    return {
        "published": {
            "parameters": dict(published),
            "root_error": root(published_error),
            "root_error_evaluation_stage": root(
                expected_error(evaluation_runs[-1], observed, averaged)
            ),
            "wins_against_best_share": mean(
                1.0 if mine <= best else 0.0
                for mine, best in zip(published_groups, best_groups)
            ),
        },
        "best_fit": {
            "position": best_position,
            "is_published_point": best_position is None,
            "parameters": best_parameters,
            "root_error": root(confirmed[best_index]),
            "root_error_68": [root(value) for value in _interval(best_groups, 0.6827)],
            "ratio_to_published": _ratios(best_parameters, published),
        },
        "noise_squared_error": noise,
        "verdict": verdict,
        "winners": _winner_summary([candidates[position] for position in winners], published),
        "evaluated_points": [
            {
                "position": position,
                "parameters": candidates[position],
                "root_error": root(error),
            }
            for error, position in ranked
        ],
        "reference_root_error_quantiles": _quantiles(
            [root(errors[position]) for position in references]
        ),
        "pool": [
            {"position": position, "root_error": root(pool_errors[position])}
            for position in positions
        ],
        "simulated_runs": settings.pool_size * averaged
        + (len(evaluated) + 1) * settings.evaluation_runs
        + (len(finalists) + 1) * settings.confirmation_runs,
    }


def _winner_summary(
    winners: Sequence[Mapping[str, float]], published: Mapping[str, float]
) -> Dict[str, Any]:
    """How the small calibrations' best points compare with the published values."""

    summary = {"count": len(winners), "points": [dict(winner) for winner in winners]}  # type: Dict[str, Any]
    for name in PROBABILITIES:
        values = sorted(winner[name] for winner in winners)
        summary[name] = {
            "median": median(values),
            "range": [values[0], values[-1]],
            "median_ratio_to_published": median(values) / published[name],
            "published_inside_range": values[0] <= published[name] <= values[-1],
        }
    return summary


def _ratios(parameters: Mapping[str, float], published: Mapping[str, float]) -> Dict[str, float]:
    return {name: parameters[name] / published[name] for name in PROBABILITIES}


# ---------------------------------------------------------------------------
# The paper's published chronological runs.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Panel:
    """Five-run totals decoded from one published chronological panel."""

    case_name: str
    phi_per_tweet: float
    steps: Tuple[int, ...]
    totals: Tuple[int, ...]
    runs: int = 5

    def __post_init__(self) -> None:
        if len(self.steps) != len(self.totals) or not self.steps:
            raise ValueError("a panel needs one total per step")
        if list(self.steps) != sorted(set(self.steps)):
            raise ValueError("panel steps must increase")

    def mean_phi(self) -> Dict[int, float]:
        return {
            step: total / self.runs * self.phi_per_tweet
            for step, total in zip(self.steps, self.totals)
        }

    @classmethod
    def from_evidence(cls, evidence: Mapping[str, Any], case_name: str) -> "Panel":
        entry = evidence_item(evidence, "chronological_panels")["cases"][case_name]
        return cls(
            case_name=case_name,
            phi_per_tweet=float(entry["phi_per_tweet"]),
            steps=tuple(int(step) for step in entry["steps"]),
            totals=tuple(int(total) for total in entry["story_tweets_over_five_runs"]),
        )


def panel_statistics(phi_by_step: Mapping[int, float], steps: Sequence[int]) -> Dict[str, float]:
    """Level and shape of a mean chronological series at a panel's steps."""

    early = [step for step in steps if 2 <= step <= 8]
    late = list(steps)[-max(1, len(steps) // 3) :]
    return {
        "first_step": phi_by_step[1],
        "early": mean(phi_by_step[step] for step in early),
        "late": mean(phi_by_step[step] for step in late),
        "level": mean(phi_by_step[step] for step in steps),
    }


def panel_check(
    runs: Sequence[Series], panel: Panel, groups: int, tail_share: float, seed: int
) -> Dict[str, Any]:
    """Could groups of five simulated runs look like the published panel?"""

    if len(runs) < panel.runs:
        raise ValueError("not enough runs for one group")
    paper = panel_statistics(panel.mean_phi(), panel.steps)
    per_run = [
        panel_statistics({step: run[step] for step in panel.steps}, panel.steps) for run in runs
    ]
    rng = random.Random(seed)
    samples = [rng.sample(per_run, panel.runs) for _ in range(groups)]
    result = {}  # type: Dict[str, Any]
    for name in PANEL_STATISTICS:
        grouped = [mean(run[name] for run in sample) for sample in samples]
        low = mean(1.0 if value <= paper[name] + 1e-12 else 0.0 for value in grouped)
        high = mean(1.0 if value >= paper[name] - 1e-12 else 0.0 for value in grouped)
        share = min(1.0, 2.0 * min(low, high))
        simulated = mean(run[name] for run in per_run)
        result[name] = {
            "paper": paper[name],
            "simulated_mean": simulated,
            "simulated_95": _interval(grouped, 0.95),
            "ratio_to_paper": simulated / paper[name] if paper[name] > 0 else None,
            "tail_share": share,
            "outside": share < tail_share,
        }
    return result


# ---------------------------------------------------------------------------
# Independent search and profile map.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SearchTask:
    """One sequential ``run_calibration_search`` call on the best-reading simulator."""

    case: BestReadingCase
    settings: SimulationSettings
    readings: Readings
    observed: Mapping[int, float]
    averaged_runs: int
    bounds: Mapping[str, Tuple[float, float]]
    seed: int
    bank_seed: int
    initial_design_size: int
    surrogate_iterations: int
    candidate_pool_size: int


def spread_candidate(
    case: BestReadingCase, readings: Readings, parameters: Mapping[str, float]
) -> Tuple[BestReadingCase, Readings]:
    """Case and readings for the search engine's six means and standard deviations."""

    return (
        replace(case, **{name: parameters[name + "_mean"] for name in PROBABILITIES}),
        readings.with_overrides(
            {name + "_sd": parameters[name + "_standard_deviation"] for name in PROBABILITIES}
        ),
    )


def effective_probabilities(parameters: Mapping[str, float]) -> Dict[str, float]:
    """Mean probability an agent ends up with once draws are clipped to [0, 1]."""

    return {
        name: clipped_normal_mean(
            parameters[name + "_mean"], parameters[name + "_standard_deviation"]
        )
        for name in PROBABILITIES
    }


def independent_search(task: SearchTask) -> Dict[str, Any]:
    """Process-pool entry point: one search, every evaluation with its own seeds."""

    evaluations = []  # type: List[float]

    def objective(parameters: Mapping[str, float]) -> float:
        case, readings = spread_candidate(task.case, task.readings, parameters)
        base_seed = derive_seed(task.seed, "evaluation", len(evaluations))
        runs = chronological_runs(
            (case, task.settings, readings, base_seed, task.bank_seed, 0, task.averaged_runs)
        )
        error = expected_error(runs, task.observed, task.averaged_runs)
        evaluations.append(error)
        return error

    result = run_calibration_search(
        objective,
        task.bounds,
        task.seed,
        initial_design_size=task.initial_design_size,
        surrogate_iterations=task.surrogate_iterations,
        candidate_pool_size=task.candidate_pool_size,
    )
    return {
        "best_parameters": dict(result.best_parameters),
        "best_root_error_in_search": root(result.best_score),
        "evaluations": len(result.evaluations),
        "optimizer": result.optimizer_name,
    }


def profile_summary(
    errors: Mapping[Tuple[float, float], float], noise: float, near_best_noise_sds: float
) -> Dict[str, Any]:
    """Best and near-best P_reshare multipliers at each P_online multiplier.

    ``errors`` maps (P_online multiplier, P_reshare multiplier) to the expected
    squared error.  ``noise`` is the five-run error's standard deviation at the
    map's best point.
    """

    best_point = min(errors, key=lambda key: (errors[key], key))
    limit = errors[best_point] + near_best_noise_sds * noise
    rows = []
    for online in sorted({key[0] for key in errors}):
        row = {key[1]: value for key, value in errors.items() if key[0] == online}
        rows.append(
            {
                "p_online_multiplier": online,
                "best_p_reshare_multiplier": min(row, key=lambda key: (row[key], key)),
                "near_best_p_reshare_multipliers": sorted(
                    key for key, value in row.items() if value <= limit
                ),
                "root_error": {str(key): root(row[key]) for key in sorted(row)},
            }
        )
    return {
        "best": {
            "p_online_multiplier": best_point[0],
            "p_reshare_multiplier": best_point[1],
            "root_error": root(errors[best_point]),
        },
        "published_root_error": root(errors[(1.0, 1.0)]) if (1.0, 1.0) in errors else None,
        "published_is_near_best": (
            errors[(1.0, 1.0)] <= limit if (1.0, 1.0) in errors else None
        ),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Small helpers.
# ---------------------------------------------------------------------------


def _interval(values: Sequence[float], coverage: float) -> List[float]:
    ordered = sorted(values)
    tail = (1.0 - coverage) / 2.0
    last = len(ordered) - 1
    return [ordered[int(math.floor(tail * last))], ordered[int(math.ceil((1.0 - tail) * last))]]


def _quantiles(values: Sequence[float]) -> Dict[str, float]:
    ordered = sorted(values)
    last = len(ordered) - 1
    return {
        label: ordered[int(round(share * last))]
        for label, share in (("min", 0.0), ("q25", 0.25), ("median", 0.5), ("q75", 0.75), ("max", 1.0))
    }
