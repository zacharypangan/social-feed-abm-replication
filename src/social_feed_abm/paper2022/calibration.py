"""Deterministic, case-isolated searches for independent recalibration.

This is a transparent replication utility, not a reconstruction of the
paper's unpublished optimizer.  It uses a seeded Latin-hypercube initial
design followed by deterministic candidate pools ranked with an
inverse-distance weighted surrogate and an exploration bonus.  Every evaluated
candidate, score, proposal seed, and acquisition diagnostic is retained.  The
two canonical chronological cases are fitted independently; no parameter
vector or optimizer state is shared between them.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass, field
from numbers import Real
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


CALIBRATION_PARAMETER_NAMES = (
    "p_online_mean",
    "p_online_standard_deviation",
    "p_reshare_mean",
    "p_reshare_standard_deviation",
    "p_reject_mean",
    "p_reject_standard_deviation",
)
CALIBRATION_CASE_NAMES = (
    "false_tupac_hiding",
    "nonrumor_justin_bieber_loving_himself",
)
OPTIMIZER_NAME = "seeded_latin_hypercube_idw_surrogate_v1"


@dataclass(frozen=True)
class CalibrationEvaluation:
    """One objective evaluation with its complete proposal lineage."""

    evaluation_index: int
    candidate_id: str
    phase: str
    proposal_seed: int
    parameters: Mapping[str, float]
    score: float
    objective_metadata: Mapping[str, Any] = field(default_factory=dict)
    proposal_metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "evaluation_index": self.evaluation_index,
            "candidate_id": self.candidate_id,
            "phase": self.phase,
            "proposal_seed": self.proposal_seed,
            "parameters": dict(self.parameters),
            "score": self.score,
            "objective_metadata": _jsonable(self.objective_metadata),
            "proposal_metadata": _jsonable(self.proposal_metadata),
        }


@dataclass(frozen=True)
class CalibrationResult:
    """Serializable result of one case's six-parameter search."""

    workflow: str
    optimizer_name: str
    objective_direction: str
    root_seed: int
    parameter_names: Tuple[str, ...]
    bounds: Mapping[str, Tuple[float, float]]
    initial_design_size: int
    surrogate_iterations: int
    candidate_pool_size: int
    evaluations: Tuple[CalibrationEvaluation, ...]
    best_parameters: Mapping[str, float]
    best_score: float
    seed_metadata: Mapping[str, Any]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def candidate_count(self) -> int:
        return len(self.evaluations)

    @property
    def initial_best_score(self) -> float:
        initial = [row.score for row in self.evaluations if row.phase == "initial_design"]
        if not initial:
            raise ValueError("calibration result has no initial-design evaluations")
        if self.objective_direction == "minimize":
            return min(initial)
        return max(initial)

    @property
    def improved_after_initial_design(self) -> bool:
        if self.objective_direction == "minimize":
            return self.best_score < self.initial_best_score
        return self.best_score > self.initial_best_score

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workflow": self.workflow,
            "optimizer_name": self.optimizer_name,
            "objective_direction": self.objective_direction,
            "root_seed": self.root_seed,
            "parameter_names": list(self.parameter_names),
            "bounds": {
                name: list(self.bounds[name]) for name in self.parameter_names
            },
            "initial_design_size": self.initial_design_size,
            "surrogate_iterations": self.surrogate_iterations,
            "candidate_pool_size": self.candidate_pool_size,
            "candidate_count": self.candidate_count,
            "evaluations": [row.to_dict() for row in self.evaluations],
            "best_parameters": dict(self.best_parameters),
            "best_score": self.best_score,
            "initial_best_score": self.initial_best_score,
            "improved_after_initial_design": self.improved_after_initial_design,
            "seed_metadata": _jsonable(self.seed_metadata),
            "metadata": _jsonable(self.metadata),
        }


@dataclass(frozen=True)
class IndependentRecalibrationResult:
    """Serializable result of the two independent canonical case searches."""

    workflow: str
    optimizer_name: str
    root_seed: int
    case_names: Tuple[str, ...]
    case_seeds: Mapping[str, int]
    results_by_case: Mapping[str, CalibrationResult]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.workflow != "independent_recalibration":
            raise ValueError("workflow must be independent_recalibration")
        if self.optimizer_name != OPTIMIZER_NAME:
            raise ValueError("optimizer_name does not match the calibration search")
        _validate_seed(self.root_seed, "root_seed")
        if tuple(self.case_names) != CALIBRATION_CASE_NAMES:
            raise ValueError(
                "case_names must be the canonical Tupac and Bieber cases in paper order"
            )
        _validate_exact_case_mapping(self.case_seeds, "case_seeds")
        _validate_exact_case_mapping(self.results_by_case, "results_by_case")

        ordered_seeds = []
        for case_name in CALIBRATION_CASE_NAMES:
            case_seed = self.case_seeds[case_name]
            _validate_seed(case_seed, "case_seeds.{}".format(case_name))
            ordered_seeds.append(case_seed)
            result = self.results_by_case[case_name]
            if not isinstance(result, CalibrationResult):
                raise TypeError(
                    "results_by_case.{} must be a CalibrationResult".format(case_name)
                )
            if result.workflow != "independent_recalibration_case_search":
                raise ValueError(
                    "results_by_case.{} has the wrong workflow".format(case_name)
                )
            if result.root_seed != case_seed:
                raise ValueError(
                    "results_by_case.{} root seed does not match case_seeds".format(
                        case_name
                    )
                )
            if result.metadata.get("case_name") != case_name:
                raise ValueError(
                    "results_by_case.{} lacks matching case metadata".format(case_name)
                )
        if len(set(ordered_seeds)) != len(ordered_seeds):
            raise ValueError("case_seeds must be disjoint")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        _require_json_serializable(self.metadata, "metadata")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workflow": self.workflow,
            "optimizer_name": self.optimizer_name,
            "root_seed": self.root_seed,
            "case_names": list(self.case_names),
            "case_seeds": {
                case_name: self.case_seeds[case_name]
                for case_name in CALIBRATION_CASE_NAMES
            },
            "results_by_case": {
                case_name: self.results_by_case[case_name].to_dict()
                for case_name in CALIBRATION_CASE_NAMES
            },
            "metadata": _jsonable(self.metadata),
        }


@dataclass(frozen=True)
class _Proposal:
    parameters: Mapping[str, float]
    proposal_seed: int
    metadata: Mapping[str, Any]


def run_calibration_search(
    objective: Callable[[Mapping[str, float]], Any],
    bounds: Mapping[str, Sequence[float]],
    seed: int,
    initial_design_size: int = 12,
    surrogate_iterations: int = 24,
    candidate_pool_size: int = 128,
    minimize: bool = True,
    exploration_weight: float = 0.15,
    metadata: Optional[Mapping[str, Any]] = None,
) -> CalibrationResult:
    """Run one logged search over all probability means and SDs.

    ``objective`` receives a fresh six-key parameter mapping.  It may return a
    finite numeric score, ``(score, metadata)``, or a mapping containing a
    numeric ``score`` field.  Lower scores are preferred by default.
    """

    validated_bounds = validate_calibration_bounds(bounds)
    _validate_search_settings(
        objective=objective,
        seed=seed,
        initial_design_size=initial_design_size,
        surrogate_iterations=surrogate_iterations,
        candidate_pool_size=candidate_pool_size,
        exploration_weight=exploration_weight,
        metadata=metadata,
    )
    evaluations = []  # type: List[CalibrationEvaluation]
    initial_design_seed = _derive_seed(seed, "initial_design")
    initial_proposals = _latin_hypercube_design(
        validated_bounds,
        root_seed=initial_design_seed,
        design_size=initial_design_size,
    )
    for proposal in initial_proposals:
        evaluations.append(
            _evaluate_proposal(
                objective,
                proposal,
                evaluation_index=len(evaluations),
                phase="initial_design",
            )
        )

    iteration_seeds = []  # type: List[int]
    for iteration in range(surrogate_iterations):
        iteration_seed = _derive_seed(seed, "surrogate_iteration", iteration)
        iteration_seeds.append(iteration_seed)
        pool = _surrogate_candidate_pool(
            evaluations=evaluations,
            bounds=validated_bounds,
            root_seed=iteration_seed,
            iteration=iteration,
            pool_size=candidate_pool_size,
            minimize=minimize,
            exploration_weight=exploration_weight,
        )
        selected = min(
            pool,
            key=lambda proposal: (
                float(proposal.metadata["acquisition_loss"]),
                _parameter_signature(proposal.parameters),
            ),
        )
        evaluations.append(
            _evaluate_proposal(
                objective,
                selected,
                evaluation_index=len(evaluations),
                phase="surrogate_assisted",
            )
        )

    best = _best_evaluation(evaluations, minimize=minimize)
    result_metadata = {
        **dict(metadata or {}),
        "claim_boundary": (
            "One case's independent deterministic search; not a reconstruction "
            "or claim about the paper's unpublished calibration optimizer."
        ),
    }
    return CalibrationResult(
        workflow="independent_recalibration_case_search",
        optimizer_name=OPTIMIZER_NAME,
        objective_direction="minimize" if minimize else "maximize",
        root_seed=seed,
        parameter_names=CALIBRATION_PARAMETER_NAMES,
        bounds=validated_bounds,
        initial_design_size=initial_design_size,
        surrogate_iterations=surrogate_iterations,
        candidate_pool_size=candidate_pool_size,
        evaluations=tuple(evaluations),
        best_parameters=dict(best.parameters),
        best_score=best.score,
        seed_metadata={
            "root_seed": seed,
            "initial_design_seed": initial_design_seed,
            "initial_candidate_seeds": [
                row.proposal_seed
                for row in evaluations
                if row.phase == "initial_design"
            ],
            "surrogate_iteration_seeds": iteration_seeds,
            "surrogate_candidate_seeds": [
                row.proposal_seed
                for row in evaluations
                if row.phase == "surrogate_assisted"
            ],
        },
        metadata=result_metadata,
    )


def run_independent_recalibration(
    objectives_by_case: Mapping[str, Callable[[Mapping[str, float]], Any]],
    bounds: Mapping[str, Sequence[float]],
    seed: int,
    initial_design_size: int = 12,
    surrogate_iterations: int = 24,
    candidate_pool_size: int = 128,
    minimize: bool = True,
    exploration_weight: float = 0.15,
    metadata: Optional[Mapping[str, Any]] = None,
) -> IndependentRecalibrationResult:
    """Fit separate six-parameter vectors for the two chronological cases.

    The objective mapping must contain exactly the canonical Tupac and Bieber
    case IDs.  Each objective is passed to a fresh optimizer invocation with a
    case-specific seed derived from ``seed``; candidate history, surrogate
    state, and best parameters are therefore isolated by construction.
    """

    _validate_exact_case_mapping(objectives_by_case, "objectives_by_case")
    for case_name in CALIBRATION_CASE_NAMES:
        if not callable(objectives_by_case[case_name]):
            raise TypeError(
                "objectives_by_case.{} must be callable".format(case_name)
            )
    _validate_seed(seed, "seed")
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        _require_json_serializable(metadata, "metadata")

    validated_bounds = validate_calibration_bounds(bounds)
    case_seeds = {
        case_name: _derive_seed(seed, "independent_recalibration_case", case_name)
        for case_name in CALIBRATION_CASE_NAMES
    }
    if len(set(case_seeds.values())) != len(CALIBRATION_CASE_NAMES):
        raise RuntimeError("derived calibration case seeds unexpectedly collided")

    results_by_case = {}
    for case_name in CALIBRATION_CASE_NAMES:
        case_seed = case_seeds[case_name]
        results_by_case[case_name] = run_calibration_search(
            objective=objectives_by_case[case_name],
            bounds=validated_bounds,
            seed=case_seed,
            initial_design_size=initial_design_size,
            surrogate_iterations=surrogate_iterations,
            candidate_pool_size=candidate_pool_size,
            minimize=minimize,
            exploration_weight=exploration_weight,
            metadata={
                **dict(metadata or {}),
                "case_name": case_name,
                "parent_recalibration_seed": seed,
                "case_seed": case_seed,
            },
        )

    return IndependentRecalibrationResult(
        workflow="independent_recalibration",
        optimizer_name=OPTIMIZER_NAME,
        root_seed=seed,
        case_names=CALIBRATION_CASE_NAMES,
        case_seeds=case_seeds,
        results_by_case=results_by_case,
        metadata={
            **dict(metadata or {}),
            "seed_derivation": (
                "sha256(root_seed:independent_recalibration_case:case_name), "
                "truncated to a non-negative 63-bit integer"
            ),
            "parameter_sharing": "none",
            "claim_boundary": (
                "Two independent deterministic searches; not a reconstruction "
                "of the paper's unpublished calibration optimizer."
            ),
        },
    )


def validate_calibration_bounds(
    bounds: Mapping[str, Sequence[float]]
) -> Mapping[str, Tuple[float, float]]:
    """Validate and normalize bounds for exactly the six calibration fields."""

    if not isinstance(bounds, Mapping):
        raise TypeError("bounds must be a mapping")
    missing = [name for name in CALIBRATION_PARAMETER_NAMES if name not in bounds]
    extra = [str(name) for name in bounds if name not in CALIBRATION_PARAMETER_NAMES]
    if missing or extra:
        details = []
        if missing:
            details.append("missing: {}".format(", ".join(missing)))
        if extra:
            details.append("unexpected: {}".format(", ".join(sorted(extra))))
        raise ValueError("bounds must define exactly six parameters ({})".format("; ".join(details)))

    validated = {}  # type: Dict[str, Tuple[float, float]]
    for name in CALIBRATION_PARAMETER_NAMES:
        raw = bounds[name]
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) != 2:
            raise TypeError("bounds.{} must be a two-number sequence".format(name))
        lower = _finite_number(raw[0], "bounds.{}[0]".format(name))
        upper = _finite_number(raw[1], "bounds.{}[1]".format(name))
        if lower >= upper:
            raise ValueError("bounds.{} must satisfy lower < upper".format(name))
        if lower < 0.0 or upper > 1.0:
            raise ValueError("bounds.{} must stay within [0, 1]".format(name))
        validated[name] = (lower, upper)
    return validated


def _validate_search_settings(
    objective: Any,
    seed: int,
    initial_design_size: int,
    surrogate_iterations: int,
    candidate_pool_size: int,
    exploration_weight: float,
    metadata: Optional[Mapping[str, Any]],
) -> None:
    if not callable(objective):
        raise TypeError("objective must be callable")
    _validate_seed(seed, "seed")
    if (
        isinstance(initial_design_size, bool)
        or not isinstance(initial_design_size, int)
        or initial_design_size < 2
    ):
        raise ValueError("initial_design_size must be an integer of at least 2")
    if (
        isinstance(surrogate_iterations, bool)
        or not isinstance(surrogate_iterations, int)
        or surrogate_iterations < 1
    ):
        raise ValueError("surrogate_iterations must be a positive integer")
    if (
        isinstance(candidate_pool_size, bool)
        or not isinstance(candidate_pool_size, int)
        or candidate_pool_size < 4
    ):
        raise ValueError("candidate_pool_size must be an integer of at least 4")
    weight = _finite_number(exploration_weight, "exploration_weight")
    if weight < 0.0:
        raise ValueError("exploration_weight must be non-negative")
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        _require_json_serializable(metadata, "metadata")


def _validate_exact_case_mapping(value: Any, label: str) -> None:
    if not isinstance(value, Mapping):
        raise TypeError("{} must be a mapping".format(label))
    actual = set(value)
    expected = set(CALIBRATION_CASE_NAMES)
    missing = sorted(expected - actual)
    extra = sorted(str(name) for name in actual - expected)
    if missing or extra:
        details = []
        if missing:
            details.append("missing: {}".format(", ".join(missing)))
        if extra:
            details.append("unexpected: {}".format(", ".join(extra)))
        raise ValueError(
            "{} must contain exactly the canonical Tupac and Bieber cases ({})".format(
                label, "; ".join(details)
            )
        )


def _validate_seed(value: Any, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("{} must be a non-negative integer".format(label))


def _latin_hypercube_design(
    bounds: Mapping[str, Tuple[float, float]],
    root_seed: int,
    design_size: int,
) -> Tuple[_Proposal, ...]:
    permutations = {}  # type: Dict[str, List[int]]
    for name in CALIBRATION_PARAMETER_NAMES:
        strata = list(range(design_size))
        random.Random(_derive_seed(root_seed, "lhs_permutation", name)).shuffle(strata)
        permutations[name] = strata

    proposals = []  # type: List[_Proposal]
    for candidate_index in range(design_size):
        proposal_seed = _derive_seed(root_seed, "initial_candidate", candidate_index)
        parameters = {}  # type: Dict[str, float]
        strata_record = {}  # type: Dict[str, int]
        for name in CALIBRATION_PARAMETER_NAMES:
            lower, upper = bounds[name]
            stratum = permutations[name][candidate_index]
            jitter = random.Random(
                _derive_seed(proposal_seed, "jitter", name)
            ).random()
            unit_value = (stratum + jitter) / design_size
            parameters[name] = lower + ((upper - lower) * unit_value)
            strata_record[name] = stratum
        proposals.append(
            _Proposal(
                parameters=parameters,
                proposal_seed=proposal_seed,
                metadata={
                    "source": "seeded_latin_hypercube",
                    "design_index": candidate_index,
                    "strata": strata_record,
                },
            )
        )
    return tuple(proposals)


def _surrogate_candidate_pool(
    evaluations: Sequence[CalibrationEvaluation],
    bounds: Mapping[str, Tuple[float, float]],
    root_seed: int,
    iteration: int,
    pool_size: int,
    minimize: bool,
    exploration_weight: float,
) -> Tuple[_Proposal, ...]:
    pool_seed = _derive_seed(root_seed, "surrogate_pool", iteration)
    incumbent = _best_evaluation(evaluations, minimize=minimize)
    already_seen = {_parameter_signature(row.parameters) for row in evaluations}
    proposals = []  # type: List[_Proposal]
    pool_seen = set()  # type: set
    attempts = 0
    max_attempts = pool_size * 20
    while len(proposals) < pool_size and attempts < max_attempts:
        candidate_seed = _derive_seed(pool_seed, "candidate", attempts)
        rng = random.Random(candidate_seed)
        parameters, source = _pool_parameters(
            rng=rng,
            bounds=bounds,
            incumbent=incumbent.parameters,
            iteration=iteration,
            pool_index=attempts,
        )
        signature = _parameter_signature(parameters)
        attempts += 1
        if signature in already_seen or signature in pool_seen:
            continue
        pool_seen.add(signature)
        prediction_loss, nearest_distance = _surrogate_prediction_loss(
            parameters,
            evaluations,
            bounds,
            minimize=minimize,
        )
        score_scale = _loss_scale(evaluations, minimize=minimize)
        acquisition_loss = prediction_loss - (
            exploration_weight * score_scale * nearest_distance
        )
        predicted_score = prediction_loss if minimize else -prediction_loss
        proposals.append(
            _Proposal(
                parameters=parameters,
                proposal_seed=candidate_seed,
                metadata={
                    "source": source,
                    "surrogate": "inverse_distance_weighted",
                    "surrogate_iteration": iteration,
                    "pool_seed": pool_seed,
                    "pool_index": attempts - 1,
                    "predicted_score": predicted_score,
                    "nearest_normalized_distance": nearest_distance,
                    "exploration_weight": exploration_weight,
                    "score_scale": score_scale,
                    "acquisition_loss": acquisition_loss,
                },
            )
        )
    if len(proposals) < pool_size:
        raise RuntimeError("could not generate a unique deterministic candidate pool")
    return tuple(proposals)


def _pool_parameters(
    rng: random.Random,
    bounds: Mapping[str, Tuple[float, float]],
    incumbent: Mapping[str, float],
    iteration: int,
    pool_index: int,
) -> Tuple[Mapping[str, float], str]:
    if pool_index == 0:
        return {
            name: (bounds[name][0] + bounds[name][1]) / 2.0
            for name in CALIBRATION_PARAMETER_NAMES
        }, "bounds_midpoint"

    coordinate_index = pool_index - 1
    coordinate_count = len(CALIBRATION_PARAMETER_NAMES) * 2
    if coordinate_index < coordinate_count:
        name = CALIBRATION_PARAMETER_NAMES[coordinate_index // 2]
        direction = -1.0 if coordinate_index % 2 == 0 else 1.0
        parameters = dict(incumbent)
        lower, upper = bounds[name]
        step = (upper - lower) * (0.2 / math.sqrt(iteration + 1.0))
        parameters[name] = min(upper, max(lower, parameters[name] + (direction * step)))
        return parameters, "incumbent_coordinate_refinement"

    if pool_index % 2 == 0:
        parameters = {}
        local_scale = 0.25 / math.sqrt(iteration + 1.0)
        for name in CALIBRATION_PARAMETER_NAMES:
            lower, upper = bounds[name]
            sampled = rng.gauss(float(incumbent[name]), (upper - lower) * local_scale)
            parameters[name] = min(upper, max(lower, sampled))
        return parameters, "incumbent_local_sample"

    return {
        name: rng.uniform(bounds[name][0], bounds[name][1])
        for name in CALIBRATION_PARAMETER_NAMES
    }, "global_uniform_sample"


def _surrogate_prediction_loss(
    parameters: Mapping[str, float],
    evaluations: Sequence[CalibrationEvaluation],
    bounds: Mapping[str, Tuple[float, float]],
    minimize: bool,
) -> Tuple[float, float]:
    weighted_total = 0.0
    total_weight = 0.0
    nearest = float("inf")
    for evaluation in evaluations:
        distance = _normalized_distance(parameters, evaluation.parameters, bounds)
        nearest = min(nearest, distance)
        loss = evaluation.score if minimize else -evaluation.score
        if distance == 0.0:
            return loss, 0.0
        weight = 1.0 / (distance * distance)
        weighted_total += weight * loss
        total_weight += weight
    return weighted_total / total_weight, nearest


def _normalized_distance(
    left: Mapping[str, float],
    right: Mapping[str, float],
    bounds: Mapping[str, Tuple[float, float]],
) -> float:
    squared = 0.0
    for name in CALIBRATION_PARAMETER_NAMES:
        lower, upper = bounds[name]
        squared += ((float(left[name]) - float(right[name])) / (upper - lower)) ** 2
    return math.sqrt(squared / len(CALIBRATION_PARAMETER_NAMES))


def _loss_scale(
    evaluations: Sequence[CalibrationEvaluation], minimize: bool
) -> float:
    losses = [row.score if minimize else -row.score for row in evaluations]
    spread = max(losses) - min(losses)
    if spread > 0.0:
        return spread
    return max(1.0, abs(losses[0]))


def _evaluate_proposal(
    objective: Callable[[Mapping[str, float]], Any],
    proposal: _Proposal,
    evaluation_index: int,
    phase: str,
) -> CalibrationEvaluation:
    raw_result = objective(dict(proposal.parameters))
    score, objective_metadata = _objective_result(raw_result)
    candidate_id = "candidate-{:04d}-{}".format(
        evaluation_index,
        hashlib.sha256(
            json.dumps(
                proposal.parameters,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:12],
    )
    return CalibrationEvaluation(
        evaluation_index=evaluation_index,
        candidate_id=candidate_id,
        phase=phase,
        proposal_seed=proposal.proposal_seed,
        parameters=dict(proposal.parameters),
        score=score,
        objective_metadata=objective_metadata,
        proposal_metadata=dict(proposal.metadata),
    )


def _objective_result(raw_result: Any) -> Tuple[float, Mapping[str, Any]]:
    metadata = {}  # type: Mapping[str, Any]
    score_raw = raw_result
    if isinstance(raw_result, Mapping):
        if "score" not in raw_result:
            raise ValueError("objective mapping result must contain score")
        score_raw = raw_result["score"]
        metadata = {key: value for key, value in raw_result.items() if key != "score"}
    elif isinstance(raw_result, tuple):
        if len(raw_result) != 2 or not isinstance(raw_result[1], Mapping):
            raise TypeError("objective tuple result must be (score, metadata mapping)")
        score_raw, metadata = raw_result
    score = _finite_number(score_raw, "objective score")
    _require_json_serializable(metadata, "objective metadata")
    return score, dict(metadata)


def _best_evaluation(
    evaluations: Sequence[CalibrationEvaluation], minimize: bool
) -> CalibrationEvaluation:
    if not evaluations:
        raise ValueError("at least one calibration evaluation is required")
    if minimize:
        return min(evaluations, key=lambda row: (row.score, row.candidate_id))
    return max(evaluations, key=lambda row: (row.score, row.candidate_id))


def _parameter_signature(parameters: Mapping[str, float]) -> Tuple[float, ...]:
    return tuple(round(float(parameters[name]), 15) for name in CALIBRATION_PARAMETER_NAMES)


def _derive_seed(root_seed: int, *coordinates: Any) -> int:
    payload = ":".join([str(root_seed)] + [str(value) for value in coordinates])
    return int.from_bytes(hashlib.sha256(payload.encode("utf-8")).digest()[:8], "big") & (
        (1 << 63) - 1
    )


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError("{} must be numeric".format(label))
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("{} must be finite".format(label))
    return result


def _require_json_serializable(value: Any, label: str) -> None:
    try:
        json.dumps(value, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise TypeError("{} must be JSON serializable".format(label)) from error


def _jsonable(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value
