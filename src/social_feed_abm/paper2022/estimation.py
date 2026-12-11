"""Mechanism estimation for the ``paper_best_reading`` profile.

Gausen, Luk and Guo (2022) publish the behaviour probabilities (Tables 3 and
6) but not several implementation details that decide how far a story
spreads: whether every viewed tweet gets a reshare decision, how agents enter
deny, how often online agents post, which tweets stay in a feed, and whether
believers keep tweeting the story (see ``BEST_READING_RESULTS.md``).  This
module estimates those unreported mechanism parameters by simulation.  It
never changes a published value.

The analyses are kept apart and labelled:

``calibration`` (E1)
    ABC-SMC against the paper's published chronological run (Fig. 2) only.
    Tables 4, 5 and 7 are never read.
``posterior_predictive`` (E2)
    Draws from the E1 posterior, re-simulated with fresh seeds and five runs
    per draw (as in the paper), give predictive intervals for every Table
    4/5/7 cell.  The tables are held out.
``target_search`` (E3, target-conditioned)
    ABC-SMC that uses Tables 4 and 5, under the Fig. 2 constraint, to ask
    which mechanism values could have produced the paper's results.  Table 7
    stays held out.  This is reverse engineering, not replication evidence,
    and it never feeds back into E1 or E2.
``finalists`` (E4)
    The best E3 particles and the E1 best fit, re-run with fresh seeds and
    more runs, with paired bootstrap intervals and five-run predictive
    intervals, so that selection on Monte Carlo noise shows up.

Everything is standard-library only and deterministic given the seed.  The
caller supplies the simulation ``evaluate`` callbacks (normally backed by a
process pool), so results do not depend on the worker count.
"""

from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .best_reading import (
    FEEDS,
    METRICS,
    BestReadingCase,
    Readings,
    SimulationSettings,
    _ordering_checks,
    _relative_change,
    cell_verdict,
    chronological_consistency,
    derive_seed,
    fit_to_observed,
    initialise_world,
    paper_targets,
    simulate_feed,
)


ESTIMATION_PROFILE = "paper_best_reading_estimation"
SCALES = ("linear", "log", "log_int", "categorical")
LOG_FLOOR = 1e-3  # floor on (1 + relative change) before taking logs

Point = Tuple[float, ...]


# ---------------------------------------------------------------------------
# Parameter space: every parameter is a coordinate in the unit interval.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Dimension:
    """One estimated reading, mapped from a unit-interval coordinate.

    ``linear``: lower + u (upper - lower).  ``log``: log-uniform on
    [lower, upper].  ``log_int``: log-uniform, rounded to an integer.
    ``categorical``: equal-width slices of [0, 1], one per choice (a uniform
    prior over the choices).
    """

    name: str
    scale: str
    lower: Optional[float] = None
    upper: Optional[float] = None
    choices: Tuple[Any, ...] = ()
    rationale: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("dimension name must be nonempty")
        if self.scale not in SCALES:
            raise ValueError("scale must be one of %s" % ", ".join(SCALES))
        if self.scale == "categorical":
            if len(self.choices) < 2:
                raise ValueError("%s needs at least two choices" % self.name)
            return
        if self.lower is None or self.upper is None or not self.lower < self.upper:
            raise ValueError("%s needs lower < upper" % self.name)
        if self.scale in ("log", "log_int") and self.lower <= 0:
            raise ValueError("%s: log scales need a positive lower bound" % self.name)

    def decode(self, u: float) -> Any:
        if not 0.0 <= u <= 1.0:
            raise ValueError("unit coordinate must be within [0, 1]")
        if self.scale == "categorical":
            return self.choices[min(int(u * len(self.choices)), len(self.choices) - 1)]
        lower, upper = float(self.lower), float(self.upper)
        if self.scale == "linear":
            return lower + u * (upper - lower)
        value = math.exp(math.log(lower) + u * (math.log(upper) - math.log(lower)))
        if self.scale == "log_int":
            return int(min(upper, max(lower, round(value))))
        return min(upper, max(lower, value))

    def encode(self, value: Any) -> float:
        """Unit coordinate of ``value`` (a categorical choice maps to its slice centre)."""

        if self.scale == "categorical":
            return (self.choices.index(value) + 0.5) / len(self.choices)
        lower, upper = float(self.lower), float(self.upper)
        if self.scale == "linear":
            return (float(value) - lower) / (upper - lower)
        return (math.log(float(value)) - math.log(lower)) / (
            math.log(upper) - math.log(lower)
        )

    def to_dict(self) -> Dict[str, Any]:
        result = {"name": self.name, "scale": self.scale, "rationale": self.rationale}
        if self.scale == "categorical":
            result["choices"] = list(self.choices)
        else:
            result["bounds"] = [self.lower, self.upper]
        return result

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Dimension":
        bounds = raw.get("bounds") or (None, None)
        return cls(
            name=str(raw["name"]),
            scale=str(raw["scale"]),
            lower=None if bounds[0] is None else float(bounds[0]),
            upper=None if bounds[1] is None else float(bounds[1]),
            choices=tuple(raw.get("choices", ())),
            rationale=str(raw.get("rationale", "")),
        )


@dataclass(frozen=True)
class ParameterSpace:
    dimensions: Tuple[Dimension, ...]

    def __post_init__(self) -> None:
        names = [dimension.name for dimension in self.dimensions]
        if not names or len(set(names)) != len(names):
            raise ValueError("parameter names must be nonempty and unique")

    @property
    def names(self) -> Tuple[str, ...]:
        return tuple(dimension.name for dimension in self.dimensions)

    def decode(self, point: Sequence[float]) -> Dict[str, Any]:
        if len(point) != len(self.dimensions):
            raise ValueError("point has the wrong number of coordinates")
        return {
            dimension.name: dimension.decode(u)
            for dimension, u in zip(self.dimensions, point)
        }

    def readings(self, base: Readings, point: Sequence[float]) -> Readings:
        return base.with_overrides(self.decode(point))

    def to_dict(self) -> List[Dict[str, Any]]:
        return [dimension.to_dict() for dimension in self.dimensions]

    @classmethod
    def from_config(cls, raw: Sequence[Mapping[str, Any]]) -> "ParameterSpace":
        return cls(tuple(Dimension.from_dict(item) for item in raw))


def latin_hypercube(dimensions: int, count: int, seed: int) -> List[Point]:
    """Deterministic Latin hypercube in [0, 1)^dimensions: one point per stratum per axis."""

    if dimensions < 1 or count < 1:
        raise ValueError("dimensions and count must be positive")
    rng = random.Random(seed)
    columns = []
    for _ in range(dimensions):
        strata = list(range(count))
        rng.shuffle(strata)
        columns.append([(stratum + rng.random()) / count for stratum in strata])
    return [tuple(column[index] for column in columns) for index in range(count)]


# ---------------------------------------------------------------------------
# Simulation tasks (process-pool entry point) and per-candidate summaries.
# ---------------------------------------------------------------------------

RunTask = Tuple[BestReadingCase, SimulationSettings, Readings, int, int, Tuple[str, ...]]


def simulate_runs(task: RunTask) -> Dict[str, Any]:
    """Simulate the listed feeds for one case and run index.

    Seeds follow ``best_reading.run_case`` exactly, so a run here equals the
    same run there (common random numbers across candidates and profiles).
    Only the chronological Phi series is kept in full.
    """

    case, settings, readings, base_seed, run_index, feeds = task
    world_seed = derive_seed(base_seed, case.case_name, run_index, "world")
    results = {}
    for feed in feeds:
        agents = initialise_world(case, settings, readings, world_seed)
        rng = random.Random(
            derive_seed(base_seed, case.case_name, run_index, feed, "dynamics")
        )
        series = simulate_feed(agents, case, settings, readings, feed, rng, run_index)
        entry = {
            "phi_avg": series.phi_avg,
            "phi_max": series.phi_max,
            "belief_purity_avg": series.belief_purity_avg,
            "final_believers": series.believers[-1],
            "final_deniers": series.deniers[-1] if series.deniers else 0,
        }
        if feed == "chronological":
            entry["phi"] = list(series.phi)
        results[feed] = entry
    return {"case": case.case_name, "run_index": run_index, "feeds": results}


def run_tasks(
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    base_seed: int,
    n_runs: int,
    feeds: Sequence[str] = FEEDS,
) -> List[RunTask]:
    return [
        (case, settings, readings, base_seed, run_index, tuple(feeds))
        for run_index in range(n_runs)
    ]


def collect_runs(results: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Group ``simulate_runs`` results as case -> feed -> runs ordered by run index."""

    grouped = {}  # type: Dict[str, Dict[str, List[Tuple[int, Dict[str, Any]]]]]
    for result in results:
        for feed, entry in result["feeds"].items():
            grouped.setdefault(result["case"], {}).setdefault(feed, []).append(
                (result["run_index"], entry)
            )
    collected = {}  # type: Dict[str, Dict[str, List[Dict[str, Any]]]]
    for case_name, feeds in grouped.items():
        collected[case_name] = {}
        for feed, entries in feeds.items():
            indexes = [index for index, _ in entries]
            if len(set(indexes)) != len(indexes):
                raise ValueError("duplicate run index for %s %s" % (case_name, feed))
            collected[case_name][feed] = [entry for _, entry in sorted(entries, key=lambda item: item[0])]
    return collected


def fig2_summary(
    chronological_phi: Sequence[Sequence[float]],
    figure_markers: Mapping[Any, float],
    ratio_band: Tuple[float, float] = (0.5, 2.0),
    observed: Optional[Mapping[int, float]] = None,
) -> Dict[str, Any]:
    """The best-reading Fig. 2 test plus an ABC distance, |ln(ratio)|.

    ``observed``, when given, adds the fit of the mean chronological series
    to the observed cascade (the paper reports RMSE 0.18, NRMSE 0.25).
    """

    check = chronological_consistency(chronological_phi, figure_markers, ratio_band)
    ratio = check["ratio"]
    log_ratio = math.log(ratio) if ratio is not None and ratio > 0 else None
    check["log_ratio"] = log_ratio
    check["distance"] = abs(log_ratio) if log_ratio is not None else math.inf
    if observed:
        mean_series = [mean(values) for values in zip(*chronological_phi)]
        check["observed_fit"] = fit_to_observed(mean_series, observed)
    return check


def _log_error(actual: Optional[float], target: float) -> float:
    simulated = LOG_FLOOR if actual is None else max(LOG_FLOOR, 1.0 + actual)
    return math.log(simulated) - math.log(max(LOG_FLOOR, 1.0 + target))


def table_summary(
    case_name: str, feed_runs: Mapping[str, Sequence[Mapping[str, Any]]]
) -> Dict[str, Any]:
    """Relative changes against chronological, with the paper comparison.

    Each scored cell also gets ``log_error`` = ln(1 + simulated) - ln(1 +
    paper): the log of the simulated feed/chronological ratio over the
    paper's, the discrepancy used by the target-conditioned search.
    """

    metric_values = {
        feed: {metric: [run[metric] for run in feed_runs[feed]] for metric in METRICS}
        for feed in FEEDS
    }
    relative = {
        feed: {
            metric: _relative_change(
                metric_values[feed][metric], metric_values["chronological"][metric]
            )
            for metric in METRICS
        }
        for feed in FEEDS
    }
    targets = paper_targets(case_name)
    rows = []
    for feed in FEEDS[1:]:
        for metric in METRICS:
            actual = relative[feed][metric]
            row = {"feed": feed, "metric": metric, "relative_change": actual}  # type: Dict[str, Any]
            if targets is not None:
                target = targets["values"][feed][metric]
                row.update(
                    {
                        "paper_target": target,
                        "paper_table": targets["table"],
                        "scored": metric in targets["scored_metrics"],
                        "log_error": _log_error(actual, target),
                    }
                )
                row.update(cell_verdict(actual, target))
            rows.append(row)
    return {
        "case": case_name,
        "n_runs": len(feed_runs["chronological"]),
        "metric_means": {
            feed: {metric: mean(metric_values[feed][metric]) for metric in METRICS}
            for feed in FEEDS
        },
        "final_believers_mean": {
            feed: mean(run["final_believers"] for run in feed_runs[feed]) for feed in FEEDS
        },
        "relative_changes": rows,
        "ordering": _ordering_checks(relative, targets) if targets is not None else {},
    }


def table_distance(summaries: Sequence[Mapping[str, Any]]) -> float:
    """Root mean square ``log_error`` over the scored cells of the given cases."""

    errors = [
        row["log_error"]
        for summary in summaries
        for row in summary["relative_changes"]
        if row.get("scored")
    ]
    if not errors:
        raise ValueError("no scored cells to compare")
    return math.sqrt(mean(error * error for error in errors))


# ---------------------------------------------------------------------------
# ABC-SMC (Beaumont et al. 2009; Toni et al. 2009) on the unit cube.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SMCSettings:
    particles: int
    max_populations: int
    quantile: float = 0.5
    target_tolerance: float = 0.0
    batch_size: int = 0
    max_proposals_per_population: int = 0
    min_kernel_sd: float = 0.02

    def __post_init__(self) -> None:
        if self.particles < 1 or self.max_populations < 1:
            raise ValueError("particles and max_populations must be positive")
        if not 0.0 < self.quantile < 1.0:
            raise ValueError("quantile must be within (0, 1)")
        if self.target_tolerance < 0 or self.min_kernel_sd <= 0:
            raise ValueError("tolerances and kernel widths must be positive")

    @property
    def effective_batch_size(self) -> int:
        return self.batch_size or self.particles

    @property
    def proposal_budget(self) -> int:
        return self.max_proposals_per_population or 20 * self.particles

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SMCSettings":
        known = {name for name in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{key: value for key, value in raw.items() if key in known})


@dataclass
class Particle:
    point: Point
    distance: float
    weight: float
    record: Any = None


@dataclass
class Population:
    index: int
    tolerance: float
    particles: List[Particle]
    proposals: int
    kernel_sd: Optional[List[float]] = None
    note: str = ""

    @property
    def effective_sample_size(self) -> float:
        return 1.0 / sum(particle.weight ** 2 for particle in self.particles)

    @property
    def acceptance_rate(self) -> float:
        return len(self.particles) / self.proposals if self.proposals else 0.0


Evaluate = Callable[[List[Point]], List[Tuple[float, Any]]]


def weighted_quantile(values: Sequence[float], weights: Sequence[float], q: float) -> float:
    pairs = sorted(zip(values, weights))
    total = sum(weight for _, weight in pairs)
    if total <= 0:
        raise ValueError("weights must have a positive sum")
    running = 0.0
    for value, weight in pairs:
        running += weight
        if running >= q * total - 1e-12:
            return value
    return pairs[-1][0]


def _normalise(particles: List[Particle]) -> None:
    total = sum(particle.weight for particle in particles)
    for particle in particles:
        particle.weight /= total


def _kernel_sd(particles: Sequence[Particle], floor: float) -> List[float]:
    """Per-axis sd: sqrt(2 x weighted variance), the usual ABC-SMC choice."""

    sds = []
    for axis in range(len(particles[0].point)):
        centre = sum(p.weight * p.point[axis] for p in particles)
        variance = sum(p.weight * (p.point[axis] - centre) ** 2 for p in particles)
        sds.append(max(floor, math.sqrt(2.0 * variance)))
    return sds


def _propose(
    rng: random.Random,
    parents: Sequence[Particle],
    cumulative: Sequence[float],
    sds: Sequence[float],
) -> Point:
    for _ in range(1000):
        parent = parents[bisect.bisect_left(cumulative, rng.random() * cumulative[-1])]
        point = tuple(
            value + rng.gauss(0.0, sd) for value, sd in zip(parent.point, sds)
        )
        if all(0.0 <= value <= 1.0 for value in point):
            return point
    raise RuntimeError("could not propose a point inside the unit cube")


def abc_smc(
    initial: Sequence[Tuple[Point, float, Any]],
    evaluate: Evaluate,
    settings: SMCSettings,
    seed: int,
    namespace: str,
    progress: Optional[Callable[[str], None]] = None,
) -> List[Population]:
    """Run ABC-SMC from an evaluated prior sample.

    ``initial`` holds (point, distance, record) for a sample from the uniform
    prior (a Latin hypercube).  Population 1 is plain rejection ABC on that
    sample at the first tolerance.  Each later population perturbs the
    previous one with a Gaussian kernel, keeps proposals within the current
    tolerance (the ``quantile`` of the previous distances, never below
    ``target_tolerance``) and reweights by prior / kernel mixture.  The run
    stops once a population reaches ``target_tolerance`` or after
    ``max_populations``.  Proposals are drawn from seeds derived from
    ``seed``, ``namespace``, population and batch, so the result does not
    depend on how ``evaluate`` parallelises.
    """

    finite = [(point, distance, record) for point, distance, record in initial if math.isfinite(distance)]
    if not finite:
        return [Population(1, math.inf, [], len(initial), note="no finite distance in the prior sample")]
    tolerance = max(
        settings.target_tolerance,
        weighted_quantile([d for _, d, _ in finite], [1.0] * len(finite), settings.quantile),
    )
    first = [
        Particle(point, distance, 1.0, record)
        for point, distance, record in initial
        if distance <= tolerance
    ]
    _normalise(first)
    populations = [
        Population(1, tolerance, first, len(initial), note="rejection ABC on the prior sample")
    ]
    if progress:
        progress("%s population 1: tolerance %.4f, %d accepted of %d" % (namespace, tolerance, len(first), len(initial)))

    for index in range(2, settings.max_populations + 1):
        previous = populations[-1]
        if previous.tolerance <= settings.target_tolerance:
            break
        tolerance = max(
            settings.target_tolerance,
            weighted_quantile(
                [p.distance for p in previous.particles],
                [p.weight for p in previous.particles],
                settings.quantile,
            ),
        )
        sds = _kernel_sd(previous.particles, settings.min_kernel_sd)
        cumulative = []
        running = 0.0
        for particle in previous.particles:
            running += particle.weight
            cumulative.append(running)
        accepted = []  # type: List[Particle]
        proposals = 0
        batch = 0
        while len(accepted) < settings.particles and proposals < settings.proposal_budget:
            rng = random.Random(derive_seed(seed, namespace, index, batch))
            points = [
                _propose(rng, previous.particles, cumulative, sds)
                for _ in range(settings.effective_batch_size)
            ]
            for point, (distance, record) in zip(points, evaluate(points)):
                proposals += 1
                if distance <= tolerance:
                    accepted.append(Particle(point, distance, 0.0, record))
                if len(accepted) >= settings.particles or proposals >= settings.proposal_budget:
                    break
            batch += 1
        if not accepted:
            populations.append(
                Population(index, tolerance, [], proposals, sds, note="no proposal accepted; stopped")
            )
            break
        for particle in accepted:
            density = 0.0
            for parent in previous.particles:
                exponent = sum(
                    ((x - y) / sd) ** 2 for x, y, sd in zip(particle.point, parent.point, sds)
                )
                density += parent.weight * math.exp(-0.5 * exponent)
            particle.weight = 1.0 / density if density > 0 else 0.0
        if sum(particle.weight for particle in accepted) <= 0:
            for particle in accepted:
                particle.weight = 1.0
        _normalise(accepted)
        note = "" if len(accepted) >= settings.particles else "proposal budget exhausted"
        populations.append(Population(index, tolerance, accepted, proposals, sds, note=note))
        if progress:
            progress(
                "%s population %d: tolerance %.4f, %d accepted of %d proposals"
                % (namespace, index, tolerance, len(accepted), proposals)
            )
    return populations


def systematic_resample(weights: Sequence[float], count: int, seed: int) -> List[int]:
    """Indexes drawn by systematic resampling (low variance, deterministic given the seed)."""

    total = sum(weights)
    if total <= 0 or count < 1:
        raise ValueError("weights must have a positive sum and count must be positive")
    offset = random.Random(seed).random()
    indexes = []
    running = 0.0
    index = 0
    for draw in range(count):
        position = (draw + offset) / count * total
        while running + weights[index] < position and index < len(weights) - 1:
            running += weights[index]
            index += 1
        indexes.append(index)
    return indexes


def posterior_summary(space: ParameterSpace, population: Population) -> Dict[str, Any]:
    """Weighted marginals, with contraction against the uniform prior.

    For a continuous axis, contraction = 1 - (posterior 90% interval width in
    unit coordinates) / 0.9; 0 means Fig. 2 does not narrow it at all.
    """

    particles = population.particles
    weights = [particle.weight for particle in particles]
    summary = {}  # type: Dict[str, Any]
    for axis, dimension in enumerate(space.dimensions):
        coordinates = [particle.point[axis] for particle in particles]
        if dimension.scale == "categorical":
            probabilities = {str(choice): 0.0 for choice in dimension.choices}
            for coordinate, weight in zip(coordinates, weights):
                probabilities[str(dimension.decode(coordinate))] += weight
            summary[dimension.name] = {
                "scale": "categorical",
                "posterior_probabilities": probabilities,
                "prior_probability": 1.0 / len(dimension.choices),
            }
            continue
        low, median, high = (
            weighted_quantile(coordinates, weights, q) for q in (0.05, 0.5, 0.95)
        )
        summary[dimension.name] = {
            "scale": dimension.scale,
            "prior_bounds": [dimension.lower, dimension.upper],
            "median": dimension.decode(median),
            "interval_90": [dimension.decode(low), dimension.decode(high)],
            "contraction": 1.0 - (high - low) / 0.9,
        }
    return summary


# ---------------------------------------------------------------------------
# Bootstrap and screening utilities.
# ---------------------------------------------------------------------------


def _percentile_interval(estimates: List[float], confidence: float) -> Optional[Tuple[float, float]]:
    if not estimates:
        return None
    estimates.sort()
    tail = (1.0 - confidence) / 2.0
    low = estimates[int(math.floor(tail * (len(estimates) - 1)))]
    high = estimates[int(math.ceil((1.0 - tail) * (len(estimates) - 1)))]
    return (low, high)


def paired_bootstrap_interval(
    feed_values: Sequence[float],
    base_values: Sequence[float],
    repetitions: int,
    seed: int,
    sample_size: Optional[int] = None,
    confidence: float = 0.95,
) -> Optional[Tuple[float, float]]:
    """Percentile interval of the relative change, resampling paired runs.

    ``sample_size`` = None resamples as many runs as there are (uncertainty of
    the estimate).  ``sample_size`` = 5 gives the spread a five-run study
    (the paper's design) would show under the same model.
    """

    count = len(feed_values)
    if count != len(base_values) or count == 0:
        raise ValueError("paired values must be nonempty and of equal length")
    size = sample_size or count
    rng = random.Random(seed)
    estimates = []
    for _ in range(repetitions):
        indexes = [rng.randrange(count) for _ in range(size)]
        estimate = _relative_change(
            [feed_values[index] for index in indexes],
            [base_values[index] for index in indexes],
        )
        if estimate is not None:
            estimates.append(estimate)
    return _percentile_interval(estimates, confidence)


def bootstrap_fig2_ratio(
    chronological_phi: Sequence[Sequence[float]],
    figure_markers: Mapping[Any, float],
    repetitions: int,
    seed: int,
    confidence: float = 0.95,
) -> Optional[Tuple[float, float]]:
    """Percentile interval of the Fig. 2 ratio, resampling runs."""

    rng = random.Random(seed)
    count = len(chronological_phi)
    estimates = []
    for _ in range(repetitions):
        sample = [chronological_phi[rng.randrange(count)] for _ in range(count)]
        ratio = chronological_consistency(sample, figure_markers)["ratio"]
        if ratio is not None:
            estimates.append(ratio)
    return _percentile_interval(estimates, confidence)


def _ranks(values: Sequence[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        for index in order[position : end + 1]:
            ranks[index] = (position + end) / 2.0
        position = end + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = mean(rx), mean(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def screening(
    space: ParameterSpace,
    points: Sequence[Point],
    outcomes: Mapping[str, Sequence[Optional[float]]],
) -> Dict[str, Any]:
    """Which parameters move which outcome across the prior design.

    Continuous axes: Spearman rank correlation with the outcome.
    Categorical axes: mean outcome per choice.  Missing outcomes are skipped.
    """

    result = {}  # type: Dict[str, Any]
    for axis, dimension in enumerate(space.dimensions):
        entry = {}  # type: Dict[str, Any]
        for outcome, values in outcomes.items():
            pairs = [
                (point[axis], value)
                for point, value in zip(points, values)
                if value is not None and math.isfinite(value)
            ]
            if dimension.scale == "categorical":
                by_choice = {}  # type: Dict[str, List[float]]
                for coordinate, value in pairs:
                    by_choice.setdefault(str(dimension.decode(coordinate)), []).append(value)
                entry[outcome] = {
                    choice: {"mean": mean(values), "n": len(values)}
                    for choice, values in sorted(by_choice.items())
                }
            else:
                entry[outcome] = {
                    "spearman": spearman([c for c, _ in pairs], [v for _, v in pairs]),
                    "n": len(pairs),
                }
        result[dimension.name] = entry
    return result


def predictive_cells(draws: Sequence[Sequence[Mapping[str, Any]]]) -> List[Dict[str, Any]]:
    """Posterior predictive summary of every table cell across parameter draws.

    ``draws`` holds, per draw, the ``table_summary`` of each case.  For each
    cell: the median and 90% predictive interval of the simulated relative
    change, the share of draws at or above the paper's value, and the share
    matching it in direction and within a factor of two.
    """

    cells = {}  # type: Dict[Tuple[str, str, str], List[Mapping[str, Any]]]
    for summaries in draws:
        for summary in summaries:
            for row in summary["relative_changes"]:
                cells.setdefault((summary["case"], row["feed"], row["metric"]), []).append(row)
    rows = []
    for (case_name, feed, metric), entries in cells.items():
        values = sorted(e["relative_change"] for e in entries if e["relative_change"] is not None)
        if not values:
            continue
        uniform = [1.0] * len(values)
        row = {
            "case": case_name,
            "feed": feed,
            "metric": metric,
            "draws": len(entries),
            "median": weighted_quantile(values, uniform, 0.5),
            "interval_90": [
                weighted_quantile(values, uniform, 0.05),
                weighted_quantile(values, uniform, 0.95),
            ],
        }  # type: Dict[str, Any]
        if "paper_target" in entries[0]:
            target = entries[0]["paper_target"]
            row.update(
                {
                    "paper_target": target,
                    "paper_table": entries[0]["paper_table"],
                    "scored": entries[0]["scored"],
                    "share_at_or_above_paper": sum(1 for v in values if v >= target) / len(values),
                    "direction_match_share": mean(1.0 if e["direction_match"] else 0.0 for e in entries),
                    "magnitude_match_share": mean(
                        1.0 if e["magnitude_within_factor_2"] else 0.0 for e in entries
                    ),
                }
            )
        rows.append(row)
    return rows


@dataclass
class CandidateEvaluation:
    """Everything recorded for one evaluated parameter point."""

    point: Point
    parameters: Dict[str, Any]
    fig2: Dict[str, Any]
    tables: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "point": list(self.point),
            "parameters": self.parameters,
            "fig2": json_ready(self.fig2),
            "tables": json_ready(self.tables),
        }


def json_ready(value: Any) -> Any:
    """Replace non-finite floats (JSON has none) with None, recursively."""

    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {key: json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    return value


def population_record(space: ParameterSpace, population: Population) -> Dict[str, Any]:
    return {
        "index": population.index,
        "tolerance": json_ready(population.tolerance),
        "proposals": population.proposals,
        "accepted": len(population.particles),
        "acceptance_rate": population.acceptance_rate,
        "effective_sample_size": population.effective_sample_size if population.particles else 0.0,
        "kernel_sd": population.kernel_sd,
        "note": population.note,
        "particles": [
            {
                "point": list(particle.point),
                "parameters": space.decode(particle.point),
                "distance": json_ready(particle.distance),
                "weight": particle.weight,
                "record": json_ready(particle.record),
            }
            for particle in population.particles
        ],
    }
