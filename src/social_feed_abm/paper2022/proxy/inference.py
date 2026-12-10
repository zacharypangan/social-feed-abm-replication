"""Dependency-light inference utilities for the quarantined paper-2022 proxy.

This module deliberately does not make a replication claim.  It supports a
target-conditioned proxy analysis when the paper leaves model-defining inputs
unreported, and records enough design, seed, and lineage information to replay
that analysis.  The simulator is supplied as a callback so this file remains
independent of optional scientific Python packages and of the strict model's
configuration schema.

The public workflow is:

``run_stage1_lhs``
    Deterministic Latin-hypercube exploration with common random numbers,
    a near-optimal ensemble, and finite-difference/Morris-style screening.
``run_smc_abc``
    Deterministic sequential Monte Carlo approximate Bayesian computation
    with covariance-whitened distances and resumable population checkpoints.
``assess_identifiability``
    A fail-closed 90%-interval contraction, boundary, ridge, and synthetic
    recovery gate.
``evaluate_holdout`` and ``run_uncertainty_sensitivity``
    Evaluation-only analyses using seed namespaces independent of fitting.

The three convenience wrappers at the end accept mappings or typed objects.
They intentionally use duck typing so the proxy schema can evolve without
coupling this numerical kernel to a particular serialization class.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import random
from dataclasses import dataclass, field, replace
from statistics import mean
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    MutableMapping,
    Optional,
    Sequence,
    Tuple,
)


ENGINE_VERSION = "paper2022-proxy-inference-v1"

DEFAULT_STAGE1_CANDIDATES = 256
DEFAULT_STAGE1_RUNS = 3
DEFAULT_SMC_PARTICLES = 256
DEFAULT_SMC_POPULATIONS = 4
DEFAULT_SMC_RUNS = 5
DEFAULT_HOLDOUT_SEED_SETS = 50
DEFAULT_SENSITIVITY_POSTERIOR_DRAWS = 100
DEFAULT_SENSITIVITY_PAIRED_WORLDS = 5
PAPER_FEED_ALGORITHMS = (
    "chronological",
    "popularity",
    "belief",
    "random",
)

ALLOWED_EVIDENCE_MODES = (
    "repository_only",
    "paper_target_conditioned",
)
CLAIM_CLASS_BY_EVIDENCE_MODE = {
    "repository_only": "proxy_exploration",
    "paper_target_conditioned": "target_conditioned_reconstruction",
}
PROHIBITED_PROXY_CLAIMS = (
    "author_confirmation",
    "empirical_validation",
    "paper_literal",
    "published_parameter_replay",
    "replication",
)
MODEL_GENERATED_TARGET_ORIGINS = (
    "candidate_simulation",
    "legacy_phase6_output",
    "paper2022_proxy_output",
    "strict_run_output",
)
REPOSITORY_ONLY_UNIDENTIFIABLE_BLOCKS = (
    "belief",
    "belief_update",
    "popularity",
    "popularity_combination",
    "verified",
    "verified_user",
    "verified_user_effect",
)


Evaluator = Callable[..., Mapping[str, float]]
CheckpointHook = Callable[[Mapping[str, Any]], None]


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _hash_payload(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _derived_seed(root_seed: int, *coordinates: Any) -> int:
    payload = [int(root_seed)] + [str(value) for value in coordinates]
    # Python's hash is process-randomized; a digest makes replay portable.
    return int(_hash_payload(payload)[:16], 16) % (2**63 - 1)


def _finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("%s must be numeric" % label)
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("%s must be finite" % label)
    return result


def _positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("%s must be a positive integer" % label)
    return value


def _probability(value: Any, label: str, allow_zero: bool = True) -> float:
    result = _finite_float(value, label)
    lower_ok = result >= 0.0 if allow_zero else result > 0.0
    if not lower_ok or result > 1.0:
        raise ValueError("%s must be in %s" % (label, "[0, 1]" if allow_zero else "(0, 1]"))
    return result


def _pairs(mapping: Mapping[str, float]) -> Tuple[Tuple[str, float], ...]:
    return tuple(
        (str(key), _finite_float(value, "mapping[%s]" % key))
        for key, value in sorted(mapping.items(), key=lambda item: str(item[0]))
    )


def _mapping(pairs: Sequence[Tuple[str, float]]) -> Dict[str, float]:
    return {name: value for name, value in pairs}


def _config_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        raw = to_dict()
        if not isinstance(raw, Mapping):
            raise TypeError("to_dict() must return a mapping")
        return raw
    if hasattr(value, "__dict__"):
        return vars(value)
    raise TypeError("configuration/artifact must be a mapping or typed object")


def _lookup(value: Any, *names: str, default: Any = None) -> Any:
    mapping = _config_mapping(value)
    for name in names:
        if name in mapping:
            return mapping[name]
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _invoke_evaluator(
    evaluator: Evaluator,
    parameters: Mapping[str, float],
    seed: int,
    context: Optional[Mapping[str, Any]] = None,
) -> Mapping[str, float]:
    """Call a two- or three-argument evaluator without hiding callback errors."""

    if not callable(evaluator):
        raise TypeError("evaluator must be callable")
    use_context = False
    try:
        signature = inspect.signature(evaluator)
        positional = [
            item
            for item in signature.parameters.values()
            if item.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(
            item.kind == inspect.Parameter.VAR_POSITIONAL
            for item in signature.parameters.values()
        )
        use_context = has_varargs or len(positional) >= 3
    except (TypeError, ValueError):
        # Builtins and some callables do not expose a signature.  Their most
        # portable contract is the required two-argument form.
        use_context = False
    raw = (
        evaluator(parameters, seed, dict(context or {}))
        if use_context
        else evaluator(parameters, seed)
    )
    if not isinstance(raw, Mapping) or not raw:
        raise TypeError("evaluator must return a nonempty summary mapping")
    return {
        str(name): _finite_float(value, "evaluator summary %s" % name)
        for name, value in raw.items()
    }


@dataclass(frozen=True)
class ParameterSpec:
    """A continuous, uniformly bounded proxy parameter."""

    name: str
    lower: float
    upper: float
    block: str = "behavior_probability"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("parameter name must be a nonempty string")
        lower = _finite_float(self.lower, "%s lower bound" % self.name)
        upper = _finite_float(self.upper, "%s upper bound" % self.name)
        if lower >= upper:
            raise ValueError("%s bounds must satisfy lower < upper" % self.name)
        if not isinstance(self.block, str) or not self.block:
            raise ValueError("parameter block must be a nonempty string")
        object.__setattr__(self, "lower", lower)
        object.__setattr__(self, "upper", upper)

    @property
    def width(self) -> float:
        return self.upper - self.lower

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "lower": self.lower,
            "upper": self.upper,
            "block": self.block,
        }

    @classmethod
    def from_raw(cls, raw: Any) -> "ParameterSpec":
        if isinstance(raw, cls):
            return raw
        value = _config_mapping(raw)
        bounds = value.get("bounds")
        if bounds is not None:
            if not isinstance(bounds, Sequence) or len(bounds) != 2:
                raise ValueError("parameter bounds must contain lower and upper")
            lower, upper = bounds
        else:
            lower, upper = value.get("lower"), value.get("upper")
        return cls(
            name=str(value["name"]),
            lower=_finite_float(lower, "parameter lower"),
            upper=_finite_float(upper, "parameter upper"),
            block=str(value.get("block", "behavior_probability")),
        )


@dataclass(frozen=True)
class SummaryTarget:
    """Observed summaries and the covariance used to whiten discrepancies."""

    names: Tuple[str, ...]
    observed: Tuple[float, ...]
    covariance: Tuple[Tuple[float, ...], ...]
    target_id: str = "calibration"

    def __post_init__(self) -> None:
        if not self.names or len(set(self.names)) != len(self.names):
            raise ValueError("target summary names must be nonempty and unique")
        if len(self.observed) != len(self.names):
            raise ValueError("target observed values do not match summary names")
        size = len(self.names)
        if len(self.covariance) != size:
            raise ValueError("target covariance has the wrong row count")
        for row in self.covariance:
            if len(row) != size:
                raise ValueError("target covariance must be square")
        for value in self.observed:
            _finite_float(value, "target observed value")
        for row in self.covariance:
            for value in row:
                _finite_float(value, "target covariance value")
        for index in range(size):
            if self.covariance[index][index] < 0.0:
                raise ValueError("target covariance diagonal cannot be negative")
            for other in range(size):
                if not math.isclose(
                    self.covariance[index][other],
                    self.covariance[other][index],
                    rel_tol=1e-10,
                    abs_tol=1e-12,
                ):
                    raise ValueError("target covariance must be symmetric")
        if not isinstance(self.target_id, str) or not self.target_id:
            raise ValueError("target_id must be a nonempty string")

    @classmethod
    def from_mapping(
        cls,
        observed: Mapping[str, float],
        covariance: Optional[Any] = None,
        target_id: str = "calibration",
    ) -> "SummaryTarget":
        if not isinstance(observed, Mapping) or not observed:
            raise ValueError("observed summaries must be a nonempty mapping")
        names = tuple(sorted(str(name) for name in observed))
        values = tuple(
            _finite_float(observed[name], "observed[%s]" % name) for name in names
        )
        if covariance is None:
            matrix = tuple(
                tuple(1.0 if row == column else 0.0 for column in range(len(names)))
                for row in range(len(names))
            )
        elif isinstance(covariance, Mapping):
            matrix = tuple(
                tuple(
                    _finite_float(
                        _config_mapping(covariance[name])[other],
                        "covariance[%s][%s]" % (name, other),
                    )
                    for other in names
                )
                for name in names
            )
        else:
            if not isinstance(covariance, Sequence):
                raise TypeError("covariance must be a matrix or nested mapping")
            matrix = tuple(
                tuple(_finite_float(value, "covariance value") for value in row)
                for row in covariance
            )
        return cls(names=names, observed=values, covariance=matrix, target_id=target_id)

    @classmethod
    def from_raw(cls, raw: Any) -> "SummaryTarget":
        if isinstance(raw, cls):
            return raw
        value = _config_mapping(raw)
        observed = value.get("observed", value.get("summaries", value.get("values")))
        if isinstance(observed, Mapping):
            explicit_names = value.get("names")
            if explicit_names is not None:
                if (
                    not isinstance(explicit_names, Sequence)
                    or isinstance(explicit_names, (str, bytes))
                ):
                    raise TypeError("target names must be a sequence")
                names = tuple(str(item) for item in explicit_names)
                if set(names) != {str(name) for name in observed}:
                    raise ValueError(
                        "explicit target names must match observed summaries"
                    )
                covariance = value.get("covariance")
                if not isinstance(covariance, Sequence):
                    raise TypeError(
                        "explicit target names require a covariance matrix"
                    )
                return cls(
                    names=names,
                    observed=tuple(
                        _finite_float(
                            observed[name], "observed[%s]" % name
                        )
                        for name in names
                    ),
                    covariance=tuple(
                        tuple(
                            _finite_float(item, "covariance value")
                            for item in row
                        )
                        for row in covariance
                    ),
                    target_id=str(
                        value.get("target_id", value.get("id", "calibration"))
                    ),
                )
            return cls.from_mapping(
                observed,
                covariance=value.get("covariance"),
                target_id=str(value.get("target_id", value.get("id", "calibration"))),
            )
        names = tuple(str(item) for item in value["names"])
        return cls(
            names=names,
            observed=tuple(float(item) for item in observed),
            covariance=tuple(tuple(float(item) for item in row) for row in value["covariance"]),
            target_id=str(value.get("target_id", value.get("id", "calibration"))),
        )

    @property
    def observed_mapping(self) -> Dict[str, float]:
        return dict(zip(self.names, self.observed))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "names": list(self.names),
            "observed": self.observed_mapping,
            "covariance": [list(row) for row in self.covariance],
        }

    @property
    def target_hash(self) -> str:
        return _hash_payload(self.to_dict())


@dataclass(frozen=True)
class Stage1Settings:
    candidate_count: int = DEFAULT_STAGE1_CANDIDATES
    runs_per_candidate: int = DEFAULT_STAGE1_RUNS
    root_seed: int = 2022
    near_optimal_fraction: float = 0.10
    near_optimal_relative_tolerance: float = 0.05
    near_optimal_absolute_tolerance: float = 0.0
    screening_delta_fraction: float = 0.05
    screening_trajectories: int = 4
    include_simulation_covariance: bool = True
    evidence_mode: str = "repository_only"

    def __post_init__(self) -> None:
        _positive_int(self.candidate_count, "candidate_count")
        _positive_int(self.runs_per_candidate, "runs_per_candidate")
        _positive_int(self.screening_trajectories, "screening_trajectories")
        if isinstance(self.root_seed, bool) or not isinstance(self.root_seed, int):
            raise TypeError("root_seed must be an integer")
        _probability(self.near_optimal_fraction, "near_optimal_fraction", False)
        if _finite_float(
            self.near_optimal_relative_tolerance,
            "near_optimal_relative_tolerance",
        ) < 0.0:
            raise ValueError("near_optimal_relative_tolerance cannot be negative")
        if _finite_float(
            self.near_optimal_absolute_tolerance,
            "near_optimal_absolute_tolerance",
        ) < 0.0:
            raise ValueError("near_optimal_absolute_tolerance cannot be negative")
        delta = _probability(
            self.screening_delta_fraction,
            "screening_delta_fraction",
            False,
        )
        if delta >= 0.5:
            raise ValueError("screening_delta_fraction must be below 0.5")
        validate_evidence_mode(self.evidence_mode)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_count": self.candidate_count,
            "runs_per_candidate": self.runs_per_candidate,
            "root_seed": self.root_seed,
            "near_optimal_fraction": self.near_optimal_fraction,
            "near_optimal_relative_tolerance": self.near_optimal_relative_tolerance,
            "near_optimal_absolute_tolerance": self.near_optimal_absolute_tolerance,
            "screening_delta_fraction": self.screening_delta_fraction,
            "screening_trajectories": self.screening_trajectories,
            "include_simulation_covariance": self.include_simulation_covariance,
            "evidence_mode": self.evidence_mode,
        }


@dataclass(frozen=True)
class SMCABCSettings:
    particles: int = DEFAULT_SMC_PARTICLES
    populations: int = DEFAULT_SMC_POPULATIONS
    runs_per_particle: int = DEFAULT_SMC_RUNS
    root_seed: int = 2022
    epsilon_quantile: float = 0.50
    perturb_scale: float = 0.12
    initial_pool_multiplier: int = 2
    max_attempt_multiplier: int = 200
    include_simulation_covariance: bool = True
    evidence_mode: str = "repository_only"

    def __post_init__(self) -> None:
        _positive_int(self.particles, "particles")
        _positive_int(self.populations, "populations")
        _positive_int(self.runs_per_particle, "runs_per_particle")
        _positive_int(self.initial_pool_multiplier, "initial_pool_multiplier")
        _positive_int(self.max_attempt_multiplier, "max_attempt_multiplier")
        if self.initial_pool_multiplier < 1:
            raise ValueError("initial_pool_multiplier must be at least one")
        if isinstance(self.root_seed, bool) or not isinstance(self.root_seed, int):
            raise TypeError("root_seed must be an integer")
        _probability(self.epsilon_quantile, "epsilon_quantile", False)
        if _finite_float(self.perturb_scale, "perturb_scale") <= 0.0:
            raise ValueError("perturb_scale must be positive")
        validate_evidence_mode(self.evidence_mode)

    def kernel_dict(self) -> Dict[str, Any]:
        """Settings that must remain stable when resuming more populations."""

        return {
            "particles": self.particles,
            "runs_per_particle": self.runs_per_particle,
            "root_seed": self.root_seed,
            "epsilon_quantile": self.epsilon_quantile,
            "perturb_scale": self.perturb_scale,
            "initial_pool_multiplier": self.initial_pool_multiplier,
            "max_attempt_multiplier": self.max_attempt_multiplier,
            "include_simulation_covariance": self.include_simulation_covariance,
            "evidence_mode": self.evidence_mode,
        }

    def to_dict(self) -> Dict[str, Any]:
        result = self.kernel_dict()
        result["populations"] = self.populations
        return result


@dataclass(frozen=True)
class CandidateEvaluation:
    candidate_id: str
    index: int
    parameters: Tuple[Tuple[str, float], ...]
    distance: float
    run_seeds: Tuple[int, ...]
    run_summaries: Tuple[Tuple[Tuple[str, float], ...], ...]
    mean_summary: Tuple[Tuple[str, float], ...]
    mechanism: Tuple[Tuple[str, str], ...] = ()

    @property
    def parameter_mapping(self) -> Dict[str, float]:
        return _mapping(self.parameters)

    @property
    def mean_summary_mapping(self) -> Dict[str, float]:
        return _mapping(self.mean_summary)

    @property
    def mechanism_mapping(self) -> Dict[str, Any]:
        return {
            name: json.loads(serialized)
            for name, serialized in self.mechanism
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "index": self.index,
            "parameters": self.parameter_mapping,
            "distance": self.distance,
            "run_seeds": list(self.run_seeds),
            "run_summaries": [_mapping(item) for item in self.run_summaries],
            "mean_summary": self.mean_summary_mapping,
            "mechanism": self.mechanism_mapping,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CandidateEvaluation":
        return cls(
            candidate_id=str(raw["candidate_id"]),
            index=int(raw["index"]),
            parameters=_pairs(_config_mapping(raw["parameters"])),
            distance=float(raw["distance"]),
            run_seeds=tuple(int(item) for item in raw["run_seeds"]),
            run_summaries=tuple(
                _pairs(_config_mapping(item)) for item in raw["run_summaries"]
            ),
            mean_summary=_pairs(_config_mapping(raw["mean_summary"])),
            mechanism=_mechanism_pairs(raw.get("mechanism", {})),
        )


@dataclass(frozen=True)
class ScreeningEffect:
    parameter: str
    trajectories: int
    mean_effect_on_distance: float
    mean_absolute_effect_on_distance: float
    distance_effect_standard_deviation: float
    summary_effects: Tuple[Tuple[str, Tuple[float, float, float]], ...]
    run_seeds: Tuple[int, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameter": self.parameter,
            "trajectories": self.trajectories,
            "mean_effect_on_distance": self.mean_effect_on_distance,
            "mean_absolute_effect_on_distance": self.mean_absolute_effect_on_distance,
            "distance_effect_standard_deviation": self.distance_effect_standard_deviation,
            "run_seeds": list(self.run_seeds),
            "summary_effects": {
                name: {
                    "mean": values[0],
                    "mean_absolute": values[1],
                    "standard_deviation": values[2],
                }
                for name, values in self.summary_effects
            },
        }


@dataclass(frozen=True)
class Stage1Result:
    records: Tuple[CandidateEvaluation, ...]
    near_optimal: Tuple[CandidateEvaluation, ...]
    screening: Tuple[ScreeningEffect, ...]
    threshold: float
    design_hash: str
    result_hash: str
    evidence_mode: str
    status: str = "proxy_compatibility_estimated"

    @property
    def best(self) -> CandidateEvaluation:
        return min(self.records, key=lambda item: (item.distance, item.index))

    @property
    def training_seeds(self) -> Tuple[int, ...]:
        seeds = set()
        for record in self.records:
            seeds.update(record.run_seeds)
        for effect in self.screening:
            seeds.update(effect.run_seeds)
        return tuple(sorted(seeds))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "evidence_mode": self.evidence_mode,
            "design_hash": self.design_hash,
            "result_hash": self.result_hash,
            "threshold": self.threshold,
            "best_candidate_id": self.best.candidate_id,
            "records": [record.to_dict() for record in self.records],
            "near_optimal": [record.to_dict() for record in self.near_optimal],
            "screening": [effect.to_dict() for effect in self.screening],
        }


@dataclass(frozen=True)
class SMCParticle:
    particle_id: str
    population: int
    parameters: Tuple[Tuple[str, float], ...]
    weight: float
    distance: float
    run_seeds: Tuple[int, ...]
    mean_summary: Tuple[Tuple[str, float], ...]
    mechanism: Tuple[Tuple[str, str], ...] = ()

    @property
    def parameter_mapping(self) -> Dict[str, float]:
        return _mapping(self.parameters)

    @property
    def mean_summary_mapping(self) -> Dict[str, float]:
        return _mapping(self.mean_summary)

    @property
    def mechanism_mapping(self) -> Dict[str, Any]:
        return {
            name: json.loads(serialized)
            for name, serialized in self.mechanism
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "particle_id": self.particle_id,
            "population": self.population,
            "parameters": self.parameter_mapping,
            "weight": self.weight,
            "distance": self.distance,
            "run_seeds": list(self.run_seeds),
            "mean_summary": self.mean_summary_mapping,
            "mechanism": self.mechanism_mapping,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SMCParticle":
        return cls(
            particle_id=str(raw["particle_id"]),
            population=int(raw["population"]),
            parameters=_pairs(_config_mapping(raw["parameters"])),
            weight=float(raw["weight"]),
            distance=float(raw["distance"]),
            run_seeds=tuple(int(item) for item in raw["run_seeds"]),
            mean_summary=_pairs(_config_mapping(raw["mean_summary"])),
            mechanism=_mechanism_pairs(raw.get("mechanism", {})),
        )


@dataclass(frozen=True)
class SMCPopulation:
    index: int
    epsilon: float
    attempts: int
    accepted: int
    run_seeds: Tuple[int, ...]
    particles: Tuple[SMCParticle, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "epsilon": self.epsilon,
            "attempts": self.attempts,
            "accepted": self.accepted,
            "acceptance_rate": self.accepted / self.attempts,
            "run_seeds": list(self.run_seeds),
            "particles": [particle.to_dict() for particle in self.particles],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SMCPopulation":
        return cls(
            index=int(raw["index"]),
            epsilon=float(raw["epsilon"]),
            attempts=int(raw["attempts"]),
            accepted=int(raw["accepted"]),
            run_seeds=tuple(int(item) for item in raw["run_seeds"]),
            particles=tuple(
                SMCParticle.from_dict(_config_mapping(item))
                for item in raw["particles"]
            ),
        )


@dataclass(frozen=True)
class SMCCheckpoint:
    design_hash: str
    populations: Tuple[SMCPopulation, ...]
    checkpoint_hash: str
    engine_version: str = ENGINE_VERSION

    @classmethod
    def build(
        cls,
        design_hash: str,
        populations: Sequence[SMCPopulation],
    ) -> "SMCCheckpoint":
        body = {
            "engine_version": ENGINE_VERSION,
            "design_hash": design_hash,
            "populations": [population.to_dict() for population in populations],
        }
        return cls(
            design_hash=design_hash,
            populations=tuple(populations),
            checkpoint_hash=_hash_payload(body),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_version": self.engine_version,
            "design_hash": self.design_hash,
            "populations": [population.to_dict() for population in self.populations],
            "checkpoint_hash": self.checkpoint_hash,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SMCCheckpoint":
        populations = tuple(
            SMCPopulation.from_dict(_config_mapping(item))
            for item in raw.get("populations", ())
        )
        result = cls(
            engine_version=str(raw.get("engine_version", ENGINE_VERSION)),
            design_hash=str(raw["design_hash"]),
            populations=populations,
            checkpoint_hash=str(raw["checkpoint_hash"]),
        )
        expected = cls.build(result.design_hash, populations)
        if result.engine_version != ENGINE_VERSION:
            raise ValueError("SMC checkpoint engine version does not match")
        if result.checkpoint_hash != expected.checkpoint_hash:
            raise ValueError("SMC checkpoint hash verification failed")
        return result


@dataclass(frozen=True)
class SMCABCResult:
    populations: Tuple[SMCPopulation, ...]
    design_hash: str
    result_hash: str
    evidence_mode: str
    replayed_populations: int = 0
    status: str = "proxy_compatibility_estimated"

    @property
    def final_particles(self) -> Tuple[SMCParticle, ...]:
        return self.populations[-1].particles

    @property
    def training_seeds(self) -> Tuple[int, ...]:
        seeds = set()
        for population in self.populations:
            seeds.update(population.run_seeds)
        return tuple(sorted(seeds))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "evidence_mode": self.evidence_mode,
            "design_hash": self.design_hash,
            "result_hash": self.result_hash,
            "replayed_populations": self.replayed_populations,
            "populations": [population.to_dict() for population in self.populations],
        }


@dataclass(frozen=True)
class ParameterIdentifiability:
    parameter: str
    status: str
    interval_90: Tuple[float, float]
    interval_width_fraction: float
    contraction_pass: bool
    bound_pinned: bool
    synthetic_recovery_pass: bool
    reasons: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameter": self.parameter,
            "status": self.status,
            "interval_90": list(self.interval_90),
            "interval_width_fraction": self.interval_width_fraction,
            "contraction_pass": self.contraction_pass,
            "bound_pinned": self.bound_pinned,
            "synthetic_recovery_pass": self.synthetic_recovery_pass,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class IdentifiabilityAssessment:
    overall_status: str
    parameters: Tuple[ParameterIdentifiability, ...]
    ridge_pairs: Tuple[Tuple[str, str, float], ...]
    credible_mass: float
    contraction_threshold: float
    claim_eligible: bool
    reasons: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "claim_eligible": self.claim_eligible,
            "credible_mass": self.credible_mass,
            "contraction_threshold": self.contraction_threshold,
            "parameters": {
                item.parameter: item.to_dict() for item in self.parameters
            },
            "ridge_pairs": [
                {"left": left, "right": right, "correlation": correlation}
                for left, right, correlation in self.ridge_pairs
            ],
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class TargetDescriptor:
    target_id: str
    source_group: str
    split: str
    origin: str
    checksum: str

    def __post_init__(self) -> None:
        for name in ("target_id", "source_group", "split", "origin", "checksum"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError("%s must be a nonempty string" % name)
        if self.split not in ("calibration", "holdout", "synthetic"):
            raise ValueError("target split must be calibration, holdout, or synthetic")

    @classmethod
    def from_raw(cls, raw: Any) -> "TargetDescriptor":
        if isinstance(raw, cls):
            return raw
        value = _config_mapping(raw)
        return cls(
            target_id=str(value["target_id"]),
            source_group=str(value.get("source_group", value["target_id"])),
            split=str(value["split"]),
            origin=str(value["origin"]),
            checksum=str(value["checksum"]),
        )

    def to_dict(self) -> Dict[str, str]:
        return {
            "target_id": self.target_id,
            "source_group": self.source_group,
            "split": self.split,
            "origin": self.origin,
            "checksum": self.checksum,
        }


@dataclass(frozen=True)
class LeakageAudit:
    passed: bool
    violations: Tuple[str, ...]
    calibration_target_ids: Tuple[str, ...]
    holdout_target_ids: Tuple[str, ...]

    def assert_passed(self) -> None:
        if not self.passed:
            raise ValueError(
                "proxy target leakage/circularity check failed: "
                + "; ".join(self.violations)
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "violations": list(self.violations),
            "calibration_target_ids": list(self.calibration_target_ids),
            "holdout_target_ids": list(self.holdout_target_ids),
        }


@dataclass(frozen=True)
class FrozenEstimate:
    """Immutable proxy estimate with a content hash and explicit non-claim."""

    parameter_values: Tuple[Tuple[str, float], ...]
    intervals_90: Tuple[Tuple[str, Tuple[float, float]], ...]
    lineage: Tuple[Tuple[str, str], ...]
    source_hashes: Tuple[str, ...]
    evidence_mode: str
    claim_class: str
    estimate_hash: str
    mechanism_ensemble: Tuple[Tuple[str, str, float], ...] = ()
    provenance: str = "proxy_estimated"
    track: str = "paper_proxy"
    claim_eligibility: str = "not_a_replication_claim"

    @property
    def values(self) -> Dict[str, float]:
        return _mapping(self.parameter_values)

    @property
    def intervals(self) -> Dict[str, Tuple[float, float]]:
        return dict(self.intervals_90)

    @property
    def lineage_mapping(self) -> Dict[str, Any]:
        return {
            name: json.loads(serialized)
            for name, serialized in self.lineage
        }

    def unsigned_dict(self) -> Dict[str, Any]:
        return {
            "parameter_values": self.values,
            "intervals_90": {
                name: list(interval) for name, interval in self.intervals_90
            },
            "lineage": self.lineage_mapping,
            "source_hashes": list(self.source_hashes),
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "mechanism_ensemble": [
                {
                    "mechanism_id": mechanism_id,
                    "values": json.loads(serialized),
                    "weight": weight,
                }
                for mechanism_id, serialized, weight in self.mechanism_ensemble
            ],
            "provenance": self.provenance,
            "track": self.track,
            "claim_eligibility": self.claim_eligibility,
        }

    def to_dict(self) -> Dict[str, Any]:
        result = self.unsigned_dict()
        result["estimate_hash"] = self.estimate_hash
        return result


@dataclass(frozen=True)
class WeightedParameterSet:
    parameters: Tuple[Tuple[str, float], ...]
    weight: float
    member_id: str
    mechanism: Tuple[Tuple[str, str], ...] = ()

    @property
    def parameter_mapping(self) -> Dict[str, float]:
        return _mapping(self.parameters)

    @property
    def mechanism_mapping(self) -> Dict[str, Any]:
        return _mechanism_mapping(self.mechanism)

    @classmethod
    def from_raw(cls, raw: Any, index: int = 0) -> "WeightedParameterSet":
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, SMCParticle):
            return cls(
                parameters=raw.parameters,
                weight=raw.weight,
                member_id=raw.particle_id,
                mechanism=raw.mechanism,
            )
        value = _config_mapping(raw)
        parameters = value.get(
            "parameters",
            value.get("parameter_values", value.get("values")),
        )
        if not isinstance(parameters, Mapping):
            # A plain mapping of parameter names is also accepted.
            parameters = {
                name: item
                for name, item in value.items()
                if name not in ("weight", "member_id", "particle_id")
                and isinstance(item, (int, float))
                and not isinstance(item, bool)
            }
        return cls(
            parameters=_pairs(parameters),
            weight=_finite_float(value.get("weight", 1.0), "ensemble weight"),
            member_id=str(
                value.get("member_id", value.get("particle_id", "member-%04d" % index))
            ),
            mechanism=_mechanism_pairs(value.get("mechanism", {})),
        )


@dataclass(frozen=True)
class HoldoutMemberResult:
    member_id: str
    weight: float
    distance: float
    mean_summary: Tuple[Tuple[str, float], ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "member_id": self.member_id,
            "weight": self.weight,
            "distance": self.distance,
            "mean_summary": _mapping(self.mean_summary),
        }


@dataclass(frozen=True)
class HoldoutResult:
    target_id: str
    members: Tuple[HoldoutMemberResult, ...]
    run_seeds: Tuple[int, ...]
    mean_distance: float
    distance_interval_90: Tuple[float, float]
    predictive_intervals_90: Tuple[Tuple[str, Tuple[float, float]], ...]
    leakage_audit: LeakageAudit
    result_hash: str
    status: str = "holdout_evaluated"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "target_id": self.target_id,
            "run_seeds": list(self.run_seeds),
            "mean_distance": self.mean_distance,
            "distance_interval_90": list(self.distance_interval_90),
            "predictive_intervals_90": {
                name: list(interval) for name, interval in self.predictive_intervals_90
            },
            "members": [member.to_dict() for member in self.members],
            "leakage_audit": self.leakage_audit.to_dict(),
            "result_hash": self.result_hash,
        }


@dataclass(frozen=True)
class SensitivityEffect:
    parameter: str
    summary: str
    mean: float
    interval_90: Tuple[float, float]
    probability_positive: float
    mean_absolute: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameter": self.parameter,
            "summary": self.summary,
            "mean": self.mean,
            "interval_90": list(self.interval_90),
            "probability_positive": self.probability_positive,
            "mean_absolute": self.mean_absolute,
        }


@dataclass(frozen=True)
class SensitivityResult:
    effects: Tuple[SensitivityEffect, ...]
    run_seeds: Tuple[int, ...]
    ensemble_size: int
    result_hash: str
    status: str = "uncertainty_propagated_sensitivity"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "ensemble_size": self.ensemble_size,
            "run_seeds": list(self.run_seeds),
            "effects": [effect.to_dict() for effect in self.effects],
            "result_hash": self.result_hash,
        }


@dataclass(frozen=True)
class CounterfactualSensitivitySummary:
    feed_algorithm: str
    summary: str
    aggregation: str
    follower_scenario: str
    median: float
    interval_95: Tuple[float, float]
    sample_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feed_algorithm": self.feed_algorithm,
            "summary": self.summary,
            "aggregation": self.aggregation,
            "follower_scenario": self.follower_scenario,
            "median": self.median,
            "interval_95": list(self.interval_95),
            "sample_count": self.sample_count,
        }


@dataclass(frozen=True)
class CounterfactualSensitivityResult:
    posterior_draws: int
    paired_worlds_per_draw: int
    feed_algorithms: Tuple[str, ...]
    follower_scenarios: Tuple[str, ...]
    summaries: Tuple[CounterfactualSensitivitySummary, ...]
    run_seeds: Tuple[int, ...]
    result_hash: str
    status: str = "posterior_counterfactual_sensitivity"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "posterior_draws": self.posterior_draws,
            "paired_worlds_per_draw": self.paired_worlds_per_draw,
            "feed_algorithms": list(self.feed_algorithms),
            "follower_scenarios": list(self.follower_scenarios),
            "summaries": [row.to_dict() for row in self.summaries],
            "run_seeds": list(self.run_seeds),
            "result_hash": self.result_hash,
        }


@dataclass(frozen=True)
class MechanismAlternative:
    """One discrete model-mechanism combination."""

    mechanism_id: str
    values: Tuple[Tuple[str, str], ...]

    @property
    def mapping(self) -> Dict[str, Any]:
        return _mechanism_mapping(self.values)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mechanism_id": self.mechanism_id,
            "values": self.mapping,
        }


@dataclass(frozen=True)
class MechanismRun:
    alternative: MechanismAlternative
    stage1: Stage1Result
    smc: SMCABCResult
    score: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "alternative": self.alternative.to_dict(),
            "score": self.score,
            "stage1": self.stage1.to_dict(),
            "smc": self.smc.to_dict(),
        }


@dataclass(frozen=True)
class MechanismEnsembleResult:
    runs: Tuple[MechanismRun, ...]
    retained_mechanism_ids: Tuple[str, ...]
    threshold: float
    uncertainty_status: str
    result_hash: str

    @property
    def retained_runs(self) -> Tuple[MechanismRun, ...]:
        retained = set(self.retained_mechanism_ids)
        return tuple(
            run
            for run in self.runs
            if run.alternative.mechanism_id in retained
        )

    @property
    def best(self) -> MechanismRun:
        return min(
            self.runs,
            key=lambda run: (run.score, run.alternative.mechanism_id),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "runs": [run.to_dict() for run in self.runs],
            "retained_mechanism_ids": list(self.retained_mechanism_ids),
            "threshold": self.threshold,
            "uncertainty_status": self.uncertainty_status,
            "result_hash": self.result_hash,
        }


@dataclass(frozen=True)
class ProxyWorkflowResult:
    """Typed-friendly result returned by the convenience estimation wrapper."""

    status: str
    evidence_mode: str
    claim_class: str
    stage1: Optional[Stage1Result] = None
    smc: Optional[SMCABCResult] = None
    mechanisms: Optional[MechanismEnsembleResult] = None
    identifiability: Optional[IdentifiabilityAssessment] = None
    frozen_estimate: Optional[FrozenEstimate] = None
    reasons: Tuple[str, ...] = ()

    @property
    def training_seeds(self) -> Tuple[int, ...]:
        seeds = set()
        if self.mechanisms is not None:
            for run in self.mechanisms.runs:
                seeds.update(run.stage1.training_seeds)
                seeds.update(run.smc.training_seeds)
        else:
            if self.stage1 is not None:
                seeds.update(self.stage1.training_seeds)
            if self.smc is not None:
                seeds.update(self.smc.training_seeds)
        return tuple(sorted(seeds))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "stage1": None if self.stage1 is None else self.stage1.to_dict(),
            "smc": None if self.smc is None else self.smc.to_dict(),
            "mechanisms": (
                None if self.mechanisms is None else self.mechanisms.to_dict()
            ),
            "identifiability": (
                None if self.identifiability is None else self.identifiability.to_dict()
            ),
            "frozen_estimate": (
                None if self.frozen_estimate is None else self.frozen_estimate.to_dict()
            ),
            "reasons": list(self.reasons),
            "training_seeds": list(self.training_seeds),
        }


def validate_evidence_mode(evidence_mode: str) -> None:
    if evidence_mode in PROHIBITED_PROXY_CLAIMS:
        raise ValueError(
            "%s is a prohibited proxy evidence/claim mode" % evidence_mode
        )
    if evidence_mode not in ALLOWED_EVIDENCE_MODES:
        raise ValueError(
            "unsupported proxy evidence mode %r; expected one of %s"
            % (evidence_mode, ", ".join(ALLOWED_EVIDENCE_MODES))
        )


def claim_class_for_evidence_mode(evidence_mode: str) -> str:
    validate_evidence_mode(evidence_mode)
    return CLAIM_CLASS_BY_EVIDENCE_MODE[evidence_mode]


def covariance_whitened_distance(
    simulated: Mapping[str, float],
    observed: Mapping[str, float],
    covariance: Any,
    ridge: float = 1e-9,
) -> float:
    """Return ``sqrt((sim-obs)' Sigma^-1 (sim-obs))`` using pure Python."""

    if set(simulated) != set(observed):
        missing = sorted(set(observed) - set(simulated))
        extra = sorted(set(simulated) - set(observed))
        raise ValueError(
            "summary keys differ; missing=%s extra=%s" % (missing, extra)
        )
    names = tuple(sorted(observed))
    if isinstance(covariance, Mapping):
        matrix = [
            [
                _finite_float(
                    _config_mapping(covariance[name])[other],
                    "covariance[%s][%s]" % (name, other),
                )
                for other in names
            ]
            for name in names
        ]
    else:
        matrix = [
            [_finite_float(value, "covariance value") for value in row]
            for row in covariance
        ]
    if len(matrix) != len(names) or any(len(row) != len(names) for row in matrix):
        raise ValueError("covariance shape does not match summaries")
    ridge_value = _finite_float(ridge, "ridge")
    if ridge_value < 0.0:
        raise ValueError("ridge cannot be negative")
    difference = [
        _finite_float(simulated[name], "simulated[%s]" % name)
        - _finite_float(observed[name], "observed[%s]" % name)
        for name in names
    ]
    if all(
        row == column or matrix[row][column] == 0.0
        for row in range(len(matrix))
        for column in range(len(matrix))
    ):
        squared = 0.0
        for index, value in enumerate(difference):
            variance = matrix[index][index] + ridge_value
            if variance <= 0.0:
                raise ValueError(
                    "diagonal covariance must be positive after ridge regularization"
                )
            squared += value * value / variance
        return math.sqrt(squared)
    for index in range(len(matrix)):
        matrix[index][index] += ridge_value
    solution = _solve_linear_system(matrix, difference)
    squared = sum(left * right for left, right in zip(difference, solution))
    if squared < -1e-8:
        raise ValueError("covariance is not positive semidefinite")
    return math.sqrt(max(0.0, squared))


def _solve_linear_system(
    matrix: Sequence[Sequence[float]],
    vector: Sequence[float],
) -> List[float]:
    size = len(vector)
    augmented = [
        [float(value) for value in matrix[row]] + [float(vector[row])]
        for row in range(size)
    ]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) <= 1e-18:
            raise ValueError("covariance is singular after ridge regularization")
        if pivot != column:
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        pivot_value = augmented[column][column]
        augmented[column] = [value / pivot_value for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor == 0.0:
                continue
            augmented[row] = [
                current - factor * pivot_item
                for current, pivot_item in zip(augmented[row], augmented[column])
            ]
    return [augmented[row][-1] for row in range(size)]


def latin_hypercube(
    specs: Sequence[ParameterSpec],
    count: int,
    root_seed: int,
    namespace: str = "stage1",
) -> Tuple[Dict[str, float], ...]:
    """Create a deterministic Latin hypercube without NumPy."""

    count = _positive_int(count, "Latin-hypercube count")
    normalized = _normalize_specs(specs)
    columns = {}  # type: Dict[str, List[float]]
    for spec in normalized:
        rng = random.Random(_derived_seed(root_seed, namespace, spec.name))
        strata = list(range(count))
        rng.shuffle(strata)
        columns[spec.name] = [
            spec.lower + spec.width * ((strata[index] + rng.random()) / count)
            for index in range(count)
        ]
    return tuple(
        {spec.name: columns[spec.name][index] for spec in normalized}
        for index in range(count)
    )


def run_stage1_lhs(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    settings: Optional[Stage1Settings] = None,
    checkpoint_hook: Optional[CheckpointHook] = None,
    context: Optional[Mapping[str, Any]] = None,
) -> Stage1Result:
    """Run deterministic stage-1 exploration and local effect screening."""

    settings = settings or Stage1Settings()
    validate_evidence_mode(settings.evidence_mode)
    normalized = _normalize_specs(specs)
    target = SummaryTarget.from_raw(target)
    mechanism = _mechanism_pairs((context or {}).get("mechanism", {}))
    design_body = {
        "engine_version": ENGINE_VERSION,
        "kind": "stage1_lhs",
        "specs": [spec.to_dict() for spec in normalized],
        "target": target.to_dict(),
        "settings": settings.to_dict(),
        "mechanism": _mechanism_mapping(mechanism),
    }
    design_hash = _hash_payload(design_body)
    points = latin_hypercube(
        normalized,
        settings.candidate_count,
        settings.root_seed,
        namespace="stage1-lhs",
    )
    common_seeds = tuple(
        _derived_seed(settings.root_seed, "stage1", "run", run_index)
        for run_index in range(settings.runs_per_candidate)
    )
    records = []  # type: List[CandidateEvaluation]
    for index, parameters in enumerate(points):
        distance, run_summaries, mean_summary = _evaluate_parameter_set(
            parameters,
            common_seeds,
            target,
            evaluator,
            settings.include_simulation_covariance,
            context,
        )
        candidate_body = {
            "design_hash": design_hash,
            "index": index,
            "parameters": parameters,
        }
        record = CandidateEvaluation(
            candidate_id=_hash_payload(candidate_body),
            index=index,
            parameters=_pairs(parameters),
            distance=distance,
            run_seeds=common_seeds,
            run_summaries=tuple(_pairs(item) for item in run_summaries),
            mean_summary=_pairs(mean_summary),
            mechanism=mechanism,
        )
        records.append(record)
        if checkpoint_hook is not None:
            checkpoint_hook(
                {
                    "kind": "stage1_candidate",
                    "design_hash": design_hash,
                    "completed": index + 1,
                    "record": record.to_dict(),
                }
            )
    ordered = sorted(records, key=lambda item: (item.distance, item.index))
    best_distance = ordered[0].distance
    tolerance = max(
        settings.near_optimal_absolute_tolerance,
        settings.near_optimal_relative_tolerance * max(best_distance, 1e-12),
    )
    threshold = best_distance + tolerance
    selected = [record for record in ordered if record.distance <= threshold]
    minimum = min(
        len(ordered),
        max(1, int(math.ceil(len(ordered) * settings.near_optimal_fraction))),
    )
    if len(selected) < minimum:
        selected = ordered[:minimum]
        threshold = selected[-1].distance
    screening = _screen_near_optimal(
        normalized,
        target,
        evaluator,
        settings,
        selected,
        context,
    )
    result_body = {
        "design_hash": design_hash,
        "records": [record.to_dict() for record in records],
        "near_optimal_ids": [record.candidate_id for record in selected],
        "threshold": threshold,
        "screening": [effect.to_dict() for effect in screening],
        "evidence_mode": settings.evidence_mode,
    }
    result = Stage1Result(
        records=tuple(records),
        near_optimal=tuple(selected),
        screening=tuple(screening),
        threshold=threshold,
        design_hash=design_hash,
        result_hash=_hash_payload(result_body),
        evidence_mode=settings.evidence_mode,
    )
    if checkpoint_hook is not None:
        checkpoint_hook(
            {
                "kind": "stage1_complete",
                "design_hash": design_hash,
                "result_hash": result.result_hash,
            }
        )
    return result


def _screen_near_optimal(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    settings: Stage1Settings,
    near_optimal: Sequence[CandidateEvaluation],
    context: Optional[Mapping[str, Any]],
) -> Tuple[ScreeningEffect, ...]:
    anchors = near_optimal[: min(settings.screening_trajectories, len(near_optimal))]
    effects_by_parameter = {}  # type: Dict[str, List[Tuple[float, Dict[str, float]]]]
    for spec in specs:
        effects_by_parameter[spec.name] = []
        step = spec.width * settings.screening_delta_fraction
        for anchor_index, anchor in enumerate(anchors):
            base = anchor.parameter_mapping
            lower_value = max(spec.lower, base[spec.name] - step)
            upper_value = min(spec.upper, base[spec.name] + step)
            if upper_value <= lower_value:
                continue
            lower_parameters = dict(base)
            upper_parameters = dict(base)
            lower_parameters[spec.name] = lower_value
            upper_parameters[spec.name] = upper_value
            # Plus/minus evaluations share seeds: this is a paired elementary
            # effect, while the screening namespace remains separate from fit.
            seeds = tuple(
                _derived_seed(
                    settings.root_seed,
                    "stage1-screen",
                    spec.name,
                    anchor_index,
                    run_index,
                )
                for run_index in range(settings.runs_per_candidate)
            )
            lower_distance, _, lower_summary = _evaluate_parameter_set(
                lower_parameters,
                seeds,
                target,
                evaluator,
                settings.include_simulation_covariance,
                context,
            )
            upper_distance, _, upper_summary = _evaluate_parameter_set(
                upper_parameters,
                seeds,
                target,
                evaluator,
                settings.include_simulation_covariance,
                context,
            )
            denominator = upper_value - lower_value
            summary_effects = {
                name: (upper_summary[name] - lower_summary[name]) / denominator
                for name in target.names
            }
            effects_by_parameter[spec.name].append(
                (
                    (upper_distance - lower_distance) / denominator,
                    summary_effects,
                    seeds,
                )
            )
    results = []
    for spec in specs:
        raw = effects_by_parameter[spec.name]
        distance_effects = [item[0] for item in raw]
        summary_rows = []
        for summary_name in target.names:
            values = [item[1][summary_name] for item in raw]
            summary_rows.append(
                (
                    summary_name,
                    (
                        mean(values),
                        mean(abs(value) for value in values),
                        _standard_deviation(values),
                    ),
                )
            )
        results.append(
            ScreeningEffect(
                parameter=spec.name,
                trajectories=len(raw),
                mean_effect_on_distance=mean(distance_effects),
                mean_absolute_effect_on_distance=mean(
                    abs(value) for value in distance_effects
                ),
                distance_effect_standard_deviation=_standard_deviation(
                    distance_effects
                ),
                summary_effects=tuple(summary_rows),
                run_seeds=tuple(
                    sorted(
                        {
                            seed
                            for item in raw
                            for seed in item[2]
                        }
                    )
                ),
            )
        )
    return tuple(results)


def run_smc_abc(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    settings: Optional[SMCABCSettings] = None,
    checkpoint_hook: Optional[CheckpointHook] = None,
    replay_checkpoint: Optional[Any] = None,
    context: Optional[Mapping[str, Any]] = None,
) -> SMCABCResult:
    """Run or resume a covariance-whitened SMC-ABC analysis."""

    settings = settings or SMCABCSettings()
    validate_evidence_mode(settings.evidence_mode)
    normalized = _normalize_specs(specs)
    target = SummaryTarget.from_raw(target)
    mechanism = _mechanism_pairs((context or {}).get("mechanism", {}))
    design_body = {
        "engine_version": ENGINE_VERSION,
        "kind": "smc_abc",
        "specs": [spec.to_dict() for spec in normalized],
        "target": target.to_dict(),
        "settings": settings.kernel_dict(),
        "mechanism": _mechanism_mapping(mechanism),
    }
    design_hash = _hash_payload(design_body)
    populations = []  # type: List[SMCPopulation]
    replayed = 0
    if replay_checkpoint is not None:
        checkpoint = (
            replay_checkpoint
            if isinstance(replay_checkpoint, SMCCheckpoint)
            else SMCCheckpoint.from_dict(_config_mapping(replay_checkpoint))
        )
        if checkpoint.design_hash != design_hash:
            raise ValueError("SMC replay checkpoint design does not match")
        populations.extend(checkpoint.populations)
        replayed = len(populations)
        if replayed > settings.populations:
            raise ValueError("checkpoint contains more populations than requested")
        _validate_replayed_populations(populations, settings)
    for population_index in range(len(populations), settings.populations):
        run_seeds = tuple(
            _derived_seed(
                settings.root_seed,
                "smc",
                "population",
                population_index,
                "run",
                run_index,
            )
            for run_index in range(settings.runs_per_particle)
        )
        if population_index == 0:
            population = _initial_smc_population(
                normalized,
                target,
                evaluator,
                settings,
                design_hash,
                run_seeds,
                mechanism,
                context,
            )
        else:
            population = _next_smc_population(
                normalized,
                target,
                evaluator,
                settings,
                design_hash,
                population_index,
                populations[-1],
                run_seeds,
                mechanism,
                context,
            )
        populations.append(population)
        if checkpoint_hook is not None:
            checkpoint_hook(SMCCheckpoint.build(design_hash, populations).to_dict())
    if not populations:
        raise RuntimeError("SMC-ABC produced no populations")
    result_body = {
        "design_hash": design_hash,
        "evidence_mode": settings.evidence_mode,
        "populations": [population.to_dict() for population in populations],
    }
    return SMCABCResult(
        populations=tuple(populations),
        design_hash=design_hash,
        result_hash=_hash_payload(result_body),
        evidence_mode=settings.evidence_mode,
        replayed_populations=replayed,
    )


def _initial_smc_population(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    settings: SMCABCSettings,
    design_hash: str,
    run_seeds: Tuple[int, ...],
    mechanism: Tuple[Tuple[str, str], ...],
    context: Optional[Mapping[str, Any]],
) -> SMCPopulation:
    pool_count = max(
        settings.particles,
        settings.particles * settings.initial_pool_multiplier,
    )
    proposals = latin_hypercube(
        specs,
        pool_count,
        settings.root_seed,
        namespace="smc-initial",
    )
    evaluated = []
    for proposal_index, parameters in enumerate(proposals):
        distance, _, summary = _evaluate_parameter_set(
            parameters,
            run_seeds,
            target,
            evaluator,
            settings.include_simulation_covariance,
            context,
        )
        evaluated.append((distance, proposal_index, parameters, summary))
    evaluated.sort(key=lambda item: (item[0], item[1]))
    accepted = evaluated[: settings.particles]
    epsilon = accepted[-1][0]
    weight = 1.0 / settings.particles
    particles = tuple(
        SMCParticle(
            particle_id=_hash_payload(
                {
                    "design_hash": design_hash,
                    "population": 0,
                    "rank": rank,
                    "proposal_index": proposal_index,
                    "parameters": parameters,
                }
            ),
            population=0,
            parameters=_pairs(parameters),
            weight=weight,
            distance=distance,
            run_seeds=run_seeds,
            mean_summary=_pairs(summary),
            mechanism=mechanism,
        )
        for rank, (distance, proposal_index, parameters, summary) in enumerate(accepted)
    )
    return SMCPopulation(
        index=0,
        epsilon=epsilon,
        attempts=pool_count,
        accepted=len(particles),
        run_seeds=run_seeds,
        particles=particles,
    )


def _next_smc_population(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    settings: SMCABCSettings,
    design_hash: str,
    population_index: int,
    previous: SMCPopulation,
    run_seeds: Tuple[int, ...],
    mechanism: Tuple[Tuple[str, str], ...],
    context: Optional[Mapping[str, Any]],
) -> SMCPopulation:
    threshold = _weighted_quantile(
        [particle.distance for particle in previous.particles],
        [particle.weight for particle in previous.particles],
        settings.epsilon_quantile,
    )
    previous_weights = _normalized_weights(
        [particle.weight for particle in previous.particles]
    )
    accepted_raw = []
    attempts = 0
    maximum_attempts = settings.particles * settings.max_attempt_multiplier
    while len(accepted_raw) < settings.particles and attempts < maximum_attempts:
        proposal_rng = random.Random(
            _derived_seed(
                settings.root_seed,
                "smc",
                "population",
                population_index,
                "proposal",
                attempts,
            )
        )
        parent_index = _weighted_choice(previous_weights, proposal_rng.random())
        parent = previous.particles[parent_index].parameter_mapping
        parameters = {}
        for spec in specs:
            standard_deviation = settings.perturb_scale * spec.width
            proposed = parent[spec.name] + proposal_rng.gauss(
                0.0, standard_deviation
            )
            parameters[spec.name] = _reflect_to_bounds(
                proposed, spec.lower, spec.upper
            )
        distance, _, summary = _evaluate_parameter_set(
            parameters,
            run_seeds,
            target,
            evaluator,
            settings.include_simulation_covariance,
            context,
        )
        attempts += 1
        if distance <= threshold:
            unnormalized_weight = _smc_importance_weight(
                parameters,
                specs,
                previous.particles,
                settings.perturb_scale,
            )
            accepted_raw.append(
                (distance, attempts - 1, parameters, summary, unnormalized_weight)
            )
    if len(accepted_raw) < settings.particles:
        raise RuntimeError(
            "SMC-ABC population %d accepted %d/%d particles after %d attempts "
            "(epsilon=%g)"
            % (
                population_index,
                len(accepted_raw),
                settings.particles,
                attempts,
                threshold,
            )
        )
    weights = _normalized_weights([item[4] for item in accepted_raw])
    particles = tuple(
        SMCParticle(
            particle_id=_hash_payload(
                {
                    "design_hash": design_hash,
                    "population": population_index,
                    "accepted_index": index,
                    "proposal_index": item[1],
                    "parameters": item[2],
                }
            ),
            population=population_index,
            parameters=_pairs(item[2]),
            weight=weights[index],
            distance=item[0],
            run_seeds=run_seeds,
            mean_summary=_pairs(item[3]),
            mechanism=mechanism,
        )
        for index, item in enumerate(accepted_raw)
    )
    return SMCPopulation(
        index=population_index,
        epsilon=threshold,
        attempts=attempts,
        accepted=len(particles),
        run_seeds=run_seeds,
        particles=particles,
    )


def _smc_importance_weight(
    parameters: Mapping[str, float],
    specs: Sequence[ParameterSpec],
    previous: Sequence[SMCParticle],
    perturb_scale: float,
) -> float:
    log_terms = []
    for particle in previous:
        if particle.weight <= 0.0:
            continue
        previous_values = particle.parameter_mapping
        log_density = math.log(particle.weight)
        for spec in specs:
            standard_deviation = perturb_scale * spec.width
            z_value = (
                parameters[spec.name] - previous_values[spec.name]
            ) / standard_deviation
            log_density += (
                -0.5 * z_value * z_value
                - math.log(standard_deviation)
                - 0.5 * math.log(2.0 * math.pi)
            )
        log_terms.append(log_density)
    if not log_terms:
        return 1.0
    maximum = max(log_terms)
    denominator = math.exp(maximum) * sum(
        math.exp(value - maximum) for value in log_terms
    )
    if denominator <= 0.0 or not math.isfinite(denominator):
        return 1.0
    # The bounded uniform prior is constant and cancels on normalization.
    return 1.0 / denominator


def _validate_replayed_populations(
    populations: Sequence[SMCPopulation],
    settings: SMCABCSettings,
) -> None:
    for expected_index, population in enumerate(populations):
        if population.index != expected_index:
            raise ValueError("SMC checkpoint population indexes are not contiguous")
        if len(population.particles) != settings.particles:
            raise ValueError("SMC checkpoint particle count does not match settings")
        expected_seeds = tuple(
            _derived_seed(
                settings.root_seed,
                "smc",
                "population",
                expected_index,
                "run",
                run_index,
            )
            for run_index in range(settings.runs_per_particle)
        )
        if population.run_seeds != expected_seeds:
            raise ValueError("SMC checkpoint run seeds do not match design")


def assess_identifiability(
    specs: Sequence[ParameterSpec],
    particles: Sequence[Any],
    synthetic_truth: Optional[Mapping[str, float]] = None,
    credible_mass: float = 0.90,
    contraction_threshold: float = 0.60,
    bound_margin_fraction: float = 0.02,
    ridge_correlation_threshold: float = 0.90,
) -> IdentifiabilityAssessment:
    """Apply the approved fail-closed identifiability rule.

    A parameter is data-informed only when its central 90% interval occupies no
    more than 60% of the configured bound width, is not pinned to either bound,
    and contains the known value in a synthetic-recovery experiment.  Strong
    weighted posterior correlation is reported as a ridge, not identification.
    """

    normalized = _normalize_specs(specs)
    members = _normalize_ensemble(particles)
    credible_mass = _probability(credible_mass, "credible_mass", False)
    contraction_threshold = _probability(
        contraction_threshold, "contraction_threshold", False
    )
    bound_margin_fraction = _probability(
        bound_margin_fraction, "bound_margin_fraction"
    )
    ridge_correlation_threshold = _probability(
        ridge_correlation_threshold,
        "ridge_correlation_threshold",
        False,
    )
    weights = _normalized_weights([member.weight for member in members])
    alpha = (1.0 - credible_mass) / 2.0
    raw = {}  # type: Dict[str, Dict[str, Any]]
    for spec in normalized:
        values = [member.parameter_mapping[spec.name] for member in members]
        interval = (
            _weighted_quantile(values, weights, alpha),
            _weighted_quantile(values, weights, 1.0 - alpha),
        )
        fraction = (interval[1] - interval[0]) / spec.width
        contraction_pass = fraction <= contraction_threshold + 1e-15
        margin = spec.width * bound_margin_fraction
        bound_pinned = (
            interval[0] <= spec.lower + margin
            or interval[1] >= spec.upper - margin
        )
        recovery_pass = (
            synthetic_truth is not None
            and spec.name in synthetic_truth
            and interval[0]
            <= _finite_float(
                synthetic_truth[spec.name], "synthetic truth %s" % spec.name
            )
            <= interval[1]
        )
        reasons = []
        if not contraction_pass:
            reasons.append(
                "90%% interval width exceeds %.0f%% of the configured range"
                % (100.0 * contraction_threshold)
            )
        if bound_pinned:
            reasons.append("90% interval is pinned to a configured bound")
        if synthetic_truth is None or spec.name not in synthetic_truth:
            reasons.append("synthetic recovery was not demonstrated")
        elif not recovery_pass:
            reasons.append("synthetic truth is outside the 90% interval")
        raw[spec.name] = {
            "interval": interval,
            "fraction": fraction,
            "contraction_pass": contraction_pass,
            "bound_pinned": bound_pinned,
            "recovery_pass": recovery_pass,
            "reasons": reasons,
        }
    ridge_pairs = []
    ridge_names = set()
    for left_index, left in enumerate(normalized):
        for right in normalized[left_index + 1 :]:
            correlation = _weighted_correlation(
                [member.parameter_mapping[left.name] for member in members],
                [member.parameter_mapping[right.name] for member in members],
                weights,
            )
            if abs(correlation) >= ridge_correlation_threshold:
                ridge_pairs.append((left.name, right.name, correlation))
                ridge_names.add(left.name)
                ridge_names.add(right.name)
    parameter_rows = []
    for spec in normalized:
        info = raw[spec.name]
        reasons = list(info["reasons"])
        if spec.name in ridge_names:
            reasons.append("posterior participates in a high-correlation ridge")
            status = "non_identifiable"
        elif reasons:
            status = "non_identifiable"
        else:
            status = "data_informed"
        parameter_rows.append(
            ParameterIdentifiability(
                parameter=spec.name,
                status=status,
                interval_90=info["interval"],
                interval_width_fraction=info["fraction"],
                contraction_pass=info["contraction_pass"],
                bound_pinned=info["bound_pinned"],
                synthetic_recovery_pass=info["recovery_pass"],
                reasons=tuple(reasons),
            )
        )
    if all(item.status == "data_informed" for item in parameter_rows):
        overall = "data_informed"
    else:
        overall = "non_identifiable"
    return IdentifiabilityAssessment(
        overall_status=overall,
        parameters=tuple(parameter_rows),
        ridge_pairs=tuple(ridge_pairs),
        credible_mass=credible_mass,
        contraction_threshold=contraction_threshold,
        claim_eligible=overall == "data_informed",
    )


def repository_only_identifiability(
    specs: Sequence[ParameterSpec],
) -> IdentifiabilityAssessment:
    """Return the mandatory non-fit report for target-only mechanism blocks."""

    normalized = _normalize_specs(specs)
    rows = []
    reasons = []
    for spec in normalized:
        if spec.block in REPOSITORY_ONLY_UNIDENTIFIABLE_BLOCKS:
            reason = (
                "%s is target-only under repository_only evidence and cannot be fit"
                % spec.block
            )
        else:
            reason = (
                "repository_only evidence cannot demonstrate synthetic recovery"
            )
        reasons.append("%s: %s" % (spec.name, reason))
        rows.append(
            ParameterIdentifiability(
                parameter=spec.name,
                status="non_identifiable",
                interval_90=(spec.lower, spec.upper),
                interval_width_fraction=1.0,
                contraction_pass=False,
                bound_pinned=True,
                synthetic_recovery_pass=False,
                reasons=(reason,),
            )
        )
    return IdentifiabilityAssessment(
        overall_status="non_identifiable",
        parameters=tuple(rows),
        ridge_pairs=(),
        credible_mass=0.90,
        contraction_threshold=0.60,
        claim_eligible=False,
        reasons=tuple(reasons),
    )


def _merge_identifiability(
    fitted: IdentifiabilityAssessment,
    excluded: Optional[IdentifiabilityAssessment],
) -> IdentifiabilityAssessment:
    if excluded is None or not excluded.parameters:
        return fitted
    return IdentifiabilityAssessment(
        overall_status="non_identifiable",
        parameters=tuple(
            sorted(
                fitted.parameters + excluded.parameters,
                key=lambda item: item.parameter,
            )
        ),
        ridge_pairs=fitted.ridge_pairs,
        credible_mass=fitted.credible_mass,
        contraction_threshold=fitted.contraction_threshold,
        claim_eligible=False,
        reasons=tuple(fitted.reasons + excluded.reasons),
    )


def _blocked_identifiability(
    specs: Sequence[ParameterSpec],
    reasons: Sequence[str],
) -> IdentifiabilityAssessment:
    normalized = _normalize_specs(specs)
    detail = tuple(str(reason) for reason in reasons)
    rows = tuple(
        ParameterIdentifiability(
            parameter=spec.name,
            status="non_identifiable",
            interval_90=(spec.lower, spec.upper),
            interval_width_fraction=1.0,
            contraction_pass=False,
            bound_pinned=True,
            synthetic_recovery_pass=False,
            reasons=detail,
        )
        for spec in normalized
    )
    return IdentifiabilityAssessment(
        overall_status="non_identifiable",
        parameters=rows,
        ridge_pairs=(),
        credible_mass=0.90,
        contraction_threshold=0.60,
        claim_eligible=False,
        reasons=detail,
    )


def check_leakage_and_circularity(
    calibration_targets: Sequence[Any],
    holdout_targets: Sequence[Any],
    evaluator_lineage_hashes: Sequence[str] = (),
) -> LeakageAudit:
    """Audit split independence and reject simulator-generated targets."""

    calibration = tuple(TargetDescriptor.from_raw(item) for item in calibration_targets)
    holdout = tuple(TargetDescriptor.from_raw(item) for item in holdout_targets)
    violations = []
    for item in calibration:
        if item.split not in ("calibration", "synthetic"):
            violations.append(
                "calibration target %s has split %s" % (item.target_id, item.split)
            )
    for item in holdout:
        if item.split != "holdout":
            violations.append(
                "holdout target %s has split %s" % (item.target_id, item.split)
            )
    calibration_ids = {item.target_id for item in calibration}
    holdout_ids = {item.target_id for item in holdout}
    calibration_groups = {item.source_group for item in calibration}
    holdout_groups = {item.source_group for item in holdout}
    calibration_checksums = {item.checksum for item in calibration}
    holdout_checksums = {item.checksum for item in holdout}
    for target_id in sorted(calibration_ids & holdout_ids):
        violations.append("target_id appears in calibration and holdout: %s" % target_id)
    for group in sorted(calibration_groups & holdout_groups):
        violations.append("source_group crosses calibration and holdout: %s" % group)
    for checksum in sorted(calibration_checksums & holdout_checksums):
        violations.append("target checksum crosses calibration and holdout: %s" % checksum)
    lineage_hashes = set(str(item) for item in evaluator_lineage_hashes)
    for item in calibration + holdout:
        if item.origin in MODEL_GENERATED_TARGET_ORIGINS:
            violations.append(
                "target %s is circular model output (%s)"
                % (item.target_id, item.origin)
            )
        if item.checksum in lineage_hashes:
            violations.append(
                "target %s checksum appears in evaluator lineage" % item.target_id
            )
    return LeakageAudit(
        passed=not violations,
        violations=tuple(sorted(set(violations))),
        calibration_target_ids=tuple(sorted(calibration_ids)),
        holdout_target_ids=tuple(sorted(holdout_ids)),
    )


def freeze_estimate(
    parameter_values: Mapping[str, float],
    intervals_90: Mapping[str, Sequence[float]],
    lineage: Mapping[str, Any],
    source_hashes: Sequence[str],
    evidence_mode: str = "repository_only",
    mechanism_ensemble: Sequence[Any] = (),
) -> FrozenEstimate:
    """Freeze a derived proxy estimate and compute its immutable content hash."""

    validate_evidence_mode(evidence_mode)
    claim_class = claim_class_for_evidence_mode(evidence_mode)
    if not parameter_values:
        raise ValueError("cannot freeze an empty parameter estimate")
    value_pairs = _pairs(parameter_values)
    interval_rows = []
    for name, _ in value_pairs:
        if name not in intervals_90:
            raise ValueError("missing 90% interval for %s" % name)
        interval = intervals_90[name]
        if not isinstance(interval, Sequence) or len(interval) != 2:
            raise ValueError("interval for %s must contain two values" % name)
        lower = _finite_float(interval[0], "%s interval lower" % name)
        upper = _finite_float(interval[1], "%s interval upper" % name)
        if lower > upper:
            raise ValueError("interval for %s has lower > upper" % name)
        interval_rows.append((name, (lower, upper)))
    if not isinstance(lineage, Mapping) or not lineage:
        raise ValueError("frozen estimates require nonempty lineage")
    lineage_rows = tuple(
        (str(name), _canonical_json(value))
        for name, value in sorted(lineage.items(), key=lambda item: str(item[0]))
    )
    hashes = tuple(sorted(str(value) for value in source_hashes))
    if not hashes:
        raise ValueError("frozen estimates require at least one source hash")
    mechanism_rows = []
    raw_mechanism_weights = []
    for index, raw in enumerate(mechanism_ensemble):
        if isinstance(raw, MechanismAlternative):
            mechanism_id = raw.mechanism_id
            values = raw.mapping
            weight = 1.0
        else:
            item = _config_mapping(raw)
            values = item.get("values", item.get("mechanism", {}))
            mechanism_id = str(
                item.get(
                    "mechanism_id",
                    _hash_payload({"mechanism": values, "index": index}),
                )
            )
            weight = _finite_float(item.get("weight", 1.0), "mechanism weight")
        if weight < 0.0:
            raise ValueError("mechanism weights cannot be negative")
        mechanism_rows.append(
            (mechanism_id, _canonical_json(_config_mapping(values)))
        )
        raw_mechanism_weights.append(weight)
    normalized_mechanism_weights = (
        _normalized_weights(raw_mechanism_weights)
        if raw_mechanism_weights
        else []
    )
    frozen_mechanisms = tuple(
        (mechanism_id, serialized, weight)
        for (mechanism_id, serialized), weight in zip(
            mechanism_rows, normalized_mechanism_weights
        )
    )
    unsigned = {
        "parameter_values": dict(value_pairs),
        "intervals_90": {
            name: list(interval) for name, interval in interval_rows
        },
        "lineage": {
            name: json.loads(serialized)
            for name, serialized in lineage_rows
        },
        "source_hashes": list(hashes),
        "evidence_mode": evidence_mode,
        "claim_class": claim_class,
        "mechanism_ensemble": [
            {
                "mechanism_id": mechanism_id,
                "values": json.loads(serialized),
                "weight": weight,
            }
            for mechanism_id, serialized, weight in frozen_mechanisms
        ],
        "provenance": "proxy_estimated",
        "track": "paper_proxy",
        "claim_eligibility": "not_a_replication_claim",
    }
    return FrozenEstimate(
        parameter_values=value_pairs,
        intervals_90=tuple(interval_rows),
        lineage=lineage_rows,
        source_hashes=hashes,
        evidence_mode=evidence_mode,
        claim_class=claim_class,
        estimate_hash=_hash_payload(unsigned),
        mechanism_ensemble=frozen_mechanisms,
    )


def verify_frozen_estimate(raw: Any) -> bool:
    if isinstance(raw, FrozenEstimate):
        return raw.estimate_hash == _hash_payload(raw.unsigned_dict())
    value = dict(_config_mapping(raw))
    estimate_hash = str(value.pop("estimate_hash", ""))
    return bool(estimate_hash) and estimate_hash == _hash_payload(value)


def evaluate_holdout(
    ensemble: Sequence[Any],
    target: SummaryTarget,
    evaluator: Evaluator,
    runs_per_member: int = DEFAULT_HOLDOUT_SEED_SETS,
    root_seed: int = 2022,
    training_seeds: Sequence[int] = (),
    calibration_targets: Sequence[Any] = (),
    holdout_targets: Sequence[Any] = (),
    evaluator_lineage_hashes: Sequence[str] = (),
    context: Optional[Mapping[str, Any]] = None,
) -> HoldoutResult:
    """Evaluate a frozen ensemble on a target that was not used for fitting."""

    members = _normalize_ensemble(ensemble)
    target = SummaryTarget.from_raw(target)
    runs_per_member = _positive_int(runs_per_member, "runs_per_member")
    audit = check_leakage_and_circularity(
        calibration_targets,
        holdout_targets,
        evaluator_lineage_hashes,
    )
    audit.assert_passed()
    run_seeds = tuple(
        _derived_seed(root_seed, "holdout", target.target_id, run_index)
        for run_index in range(runs_per_member)
    )
    overlap = set(run_seeds) & {int(seed) for seed in training_seeds}
    if overlap:
        raise ValueError("holdout seeds overlap training seeds: %s" % sorted(overlap))
    normalized_weights = _normalized_weights([member.weight for member in members])
    member_results = []
    predictive = {name: [] for name in target.names}
    predictive_weights = {name: [] for name in target.names}
    distances = []
    for member, weight in zip(members, normalized_weights):
        member_context = dict(context or {})
        member_context["mechanism"] = member.mechanism_mapping
        distance, run_summaries, mean_summary = _evaluate_parameter_set(
            member.parameter_mapping,
            run_seeds,
            target,
            evaluator,
            include_simulation_covariance=True,
            context=member_context,
        )
        distances.append(distance)
        member_results.append(
            HoldoutMemberResult(
                member_id=member.member_id,
                weight=weight,
                distance=distance,
                mean_summary=_pairs(mean_summary),
            )
        )
        for summary in run_summaries:
            for name in target.names:
                predictive[name].append(summary[name])
                predictive_weights[name].append(weight / runs_per_member)
    intervals = tuple(
        (
            name,
            (
                _weighted_quantile(
                    predictive[name], predictive_weights[name], 0.05
                ),
                _weighted_quantile(
                    predictive[name], predictive_weights[name], 0.95
                ),
            ),
        )
        for name in target.names
    )
    distance_interval = (
        _weighted_quantile(distances, normalized_weights, 0.05),
        _weighted_quantile(distances, normalized_weights, 0.95),
    )
    body = {
        "target": target.to_dict(),
        "run_seeds": list(run_seeds),
        "members": [member.to_dict() for member in member_results],
        "predictive_intervals_90": {
            name: list(interval) for name, interval in intervals
        },
        "distance_interval_90": list(distance_interval),
        "leakage_audit": audit.to_dict(),
    }
    return HoldoutResult(
        target_id=target.target_id,
        members=tuple(member_results),
        run_seeds=run_seeds,
        mean_distance=sum(
            weight * distance
            for weight, distance in zip(normalized_weights, distances)
        ),
        distance_interval_90=distance_interval,
        predictive_intervals_90=intervals,
        leakage_audit=audit,
        result_hash=_hash_payload(body),
    )


def run_uncertainty_sensitivity(
    ensemble: Sequence[Any],
    specs: Sequence[ParameterSpec],
    evaluator: Evaluator,
    runs_per_member: int = DEFAULT_SMC_RUNS,
    root_seed: int = 2022,
    delta_fraction: float = 0.05,
    forbidden_seeds: Sequence[int] = (),
    context: Optional[Mapping[str, Any]] = None,
) -> SensitivityResult:
    """Propagate posterior uncertainty through paired elementary effects."""

    members = _normalize_ensemble(ensemble)
    normalized_specs = _normalize_specs(specs)
    runs_per_member = _positive_int(runs_per_member, "runs_per_member")
    delta_fraction = _probability(delta_fraction, "delta_fraction", False)
    weights = _normalized_weights([member.weight for member in members])
    effect_values = {}  # type: Dict[Tuple[str, str], List[float]]
    all_run_seeds = set()
    forbidden = {int(seed) for seed in forbidden_seeds}
    for spec in normalized_specs:
        seeds = tuple(
            _derived_seed(
                root_seed,
                "uncertainty-sensitivity",
                spec.name,
                run_index,
            )
            for run_index in range(runs_per_member)
        )
        all_run_seeds.update(seeds)
        overlap = set(seeds) & forbidden
        if overlap:
            raise ValueError(
                "sensitivity seeds overlap fit/holdout seeds: %s" % sorted(overlap)
            )
        for member in members:
            member_context = dict(context or {})
            member_context["mechanism"] = member.mechanism_mapping
            parameters = member.parameter_mapping
            center = parameters[spec.name]
            step = spec.width * delta_fraction
            lower_value = max(spec.lower, center - step)
            upper_value = min(spec.upper, center + step)
            if upper_value <= lower_value:
                raise ValueError("cannot perturb parameter %s" % spec.name)
            lower = dict(parameters)
            upper = dict(parameters)
            lower[spec.name] = lower_value
            upper[spec.name] = upper_value
            lower_runs = [
                _invoke_evaluator(evaluator, lower, seed, member_context)
                for seed in seeds
            ]
            upper_runs = [
                _invoke_evaluator(evaluator, upper, seed, member_context)
                for seed in seeds
            ]
            names = tuple(sorted(lower_runs[0]))
            for lower_summary, upper_summary in zip(lower_runs, upper_runs):
                if set(lower_summary) != set(names) or set(upper_summary) != set(names):
                    raise ValueError("evaluator summary keys changed across runs")
            denominator = upper_value - lower_value
            for name in names:
                value = mean(
                    (upper_summary[name] - lower_summary[name]) / denominator
                    for lower_summary, upper_summary in zip(lower_runs, upper_runs)
                )
                effect_values.setdefault((spec.name, name), []).append(value)
    rows = []
    for (parameter, summary), values in sorted(effect_values.items()):
        rows.append(
            SensitivityEffect(
                parameter=parameter,
                summary=summary,
                mean=sum(weight * value for weight, value in zip(weights, values)),
                interval_90=(
                    _weighted_quantile(values, weights, 0.05),
                    _weighted_quantile(values, weights, 0.95),
                ),
                probability_positive=sum(
                    weight
                    for weight, value in zip(weights, values)
                    if value > 0.0
                ),
                mean_absolute=sum(
                    weight * abs(value) for weight, value in zip(weights, values)
                ),
            )
        )
    body = {
        "effects": [row.to_dict() for row in rows],
        "run_seeds": sorted(all_run_seeds),
        "ensemble_size": len(members),
    }
    return SensitivityResult(
        effects=tuple(rows),
        run_seeds=tuple(sorted(all_run_seeds)),
        ensemble_size=len(members),
        result_hash=_hash_payload(body),
    )


def run_counterfactual_sensitivity(
    ensemble: Sequence[Any],
    evaluator: Evaluator,
    posterior_draws: int = DEFAULT_SENSITIVITY_POSTERIOR_DRAWS,
    paired_worlds_per_draw: int = DEFAULT_SENSITIVITY_PAIRED_WORLDS,
    feed_algorithms: Sequence[str] = PAPER_FEED_ALGORITHMS,
    follower_scenarios: Sequence[Any] = (),
    root_seed: int = 2022,
    forbidden_seeds: Sequence[int] = (),
    context: Optional[Mapping[str, Any]] = None,
) -> CounterfactualSensitivityResult:
    """Propagate parameter, mechanism, world, feed, and follower uncertainty.

    Each posterior draw selects a weighted ensemble member.  A world seed is
    shared across all four feed algorithms within that draw/follower scenario,
    enabling paired contrasts against chronological while remaining independent
    of calibration and holdout seed namespaces.
    """

    members = _normalize_ensemble(ensemble)
    posterior_draws = _positive_int(posterior_draws, "posterior_draws")
    paired_worlds_per_draw = _positive_int(
        paired_worlds_per_draw, "paired_worlds_per_draw"
    )
    feeds = tuple(str(feed) for feed in feed_algorithms)
    if not feeds or len(set(feeds)) != len(feeds):
        raise ValueError("feed_algorithms must be nonempty and unique")
    if "chronological" not in feeds:
        raise ValueError(
            "counterfactual sensitivity requires chronological as the baseline"
        )
    scenarios = _normalize_follower_scenarios(follower_scenarios)
    scenario_ids = tuple(item[0] for item in scenarios)
    weights = _normalized_weights([member.weight for member in members])
    forbidden = {int(seed) for seed in forbidden_seeds}
    values = {}  # type: Dict[Tuple[str, str, str, str], List[float]]
    run_seeds = set()
    expected_names = None  # type: Optional[Tuple[str, ...]]
    for draw_index in range(posterior_draws):
        selection_rng = random.Random(
            _derived_seed(root_seed, "counterfactual", "posterior", draw_index)
        )
        member = members[
            _weighted_choice(weights, selection_rng.random())
        ]
        for scenario_id, scenario_payload in scenarios:
            for world_index in range(paired_worlds_per_draw):
                seed = _derived_seed(
                    root_seed,
                    "counterfactual",
                    "world",
                    draw_index,
                    scenario_id,
                    world_index,
                )
                if seed in forbidden:
                    raise ValueError(
                        "counterfactual sensitivity seed overlaps fit/holdout: %d"
                        % seed
                    )
                run_seeds.add(seed)
                feed_outputs = {}
                for feed in feeds:
                    run_context = dict(context or {})
                    run_context.update(
                        {
                            "feed_algorithm": feed,
                            "follower_scenario": dict(scenario_payload),
                            "follower_scenario_id": scenario_id,
                            "mechanism": member.mechanism_mapping,
                            "posterior_draw": draw_index,
                            "paired_world": world_index,
                            "member_id": member.member_id,
                        }
                    )
                    output = dict(
                        _invoke_evaluator(
                            evaluator,
                            member.parameter_mapping,
                            seed,
                            run_context,
                        )
                    )
                    names = tuple(sorted(output))
                    if expected_names is None:
                        expected_names = names
                    elif names != expected_names:
                        raise ValueError(
                            "counterfactual evaluator summary keys changed"
                        )
                    feed_outputs[feed] = output
                    for name, value in output.items():
                        values.setdefault(
                            (feed, name, "level", scenario_id), []
                        ).append(value)
                        values.setdefault(
                            (feed, name, "level", "all"), []
                        ).append(value)
                chronological = feed_outputs["chronological"]
                for feed in feeds:
                    if feed == "chronological":
                        continue
                    for name in expected_names or ():
                        difference = feed_outputs[feed][name] - chronological[name]
                        values.setdefault(
                            (
                                feed,
                                name,
                                "paired_difference_from_chronological",
                                scenario_id,
                            ),
                            [],
                        ).append(difference)
                        values.setdefault(
                            (
                                feed,
                                name,
                                "paired_difference_from_chronological",
                                "all",
                            ),
                            [],
                        ).append(difference)
    summaries = []
    for (feed, name, aggregation, scenario_id), samples in sorted(values.items()):
        equal_weights = [1.0] * len(samples)
        summaries.append(
            CounterfactualSensitivitySummary(
                feed_algorithm=feed,
                summary=name,
                aggregation=aggregation,
                follower_scenario=scenario_id,
                median=_weighted_quantile(samples, equal_weights, 0.50),
                interval_95=(
                    _weighted_quantile(samples, equal_weights, 0.025),
                    _weighted_quantile(samples, equal_weights, 0.975),
                ),
                sample_count=len(samples),
            )
        )
    body = {
        "posterior_draws": posterior_draws,
        "paired_worlds_per_draw": paired_worlds_per_draw,
        "feed_algorithms": list(feeds),
        "follower_scenarios": list(scenario_ids),
        "summaries": [row.to_dict() for row in summaries],
        "run_seeds": sorted(run_seeds),
    }
    return CounterfactualSensitivityResult(
        posterior_draws=posterior_draws,
        paired_worlds_per_draw=paired_worlds_per_draw,
        feed_algorithms=feeds,
        follower_scenarios=scenario_ids,
        summaries=tuple(summaries),
        run_seeds=tuple(sorted(run_seeds)),
        result_hash=_hash_payload(body),
    )


def enumerate_mechanisms(
    mechanism_grid: Optional[Mapping[str, Sequence[Any]]],
    evidence_mode: str,
    root_seed: int = 2022,
    max_combinations: int = 64,
) -> Tuple[MechanismAlternative, ...]:
    """Enumerate a deterministic, bounded subset of a discrete mechanism grid.

    Mixed-radix indexes avoid materializing a potentially large Cartesian
    product.  When a grid exceeds ``max_combinations``, evenly spaced indexes
    are rotated by a stable seed-derived offset.
    """

    validate_evidence_mode(evidence_mode)
    max_combinations = _positive_int(max_combinations, "max_combinations")
    grid = dict(mechanism_grid or {})
    if not grid:
        values = ()
        return (
            MechanismAlternative(
                mechanism_id=_hash_payload({"mechanism": {}}),
                values=values,
            ),
        )
    keys = tuple(sorted(str(name) for name in grid))
    categories = []
    for name in keys:
        raw_values = grid[name]
        if isinstance(raw_values, (str, bytes)) or not isinstance(
            raw_values, Sequence
        ):
            raise TypeError("mechanism %s alternatives must be a sequence" % name)
        values = tuple(raw_values)
        if not values:
            raise ValueError("mechanism %s has no alternatives" % name)
        # Force JSON compatibility now so hashing/checkpointing cannot fail
        # after expensive evaluations have started.
        for value in values:
            _canonical_json(value)
        categories.append(values)
    if evidence_mode == "repository_only":
        prohibited = []
        for name, values in zip(keys, categories):
            searchable = (name + " " + _canonical_json(values)).lower()
            if any(
                token in searchable
                for token in ("belief", "popularity", "verified")
            ):
                prohibited.append(name)
        if prohibited:
            raise ValueError(
                "repository_only cannot enumerate target-only mechanisms: %s"
                % ", ".join(prohibited)
            )
    total = 1
    for values in categories:
        total *= len(values)
    count = min(total, max_combinations)
    if count == total:
        indexes = list(range(total))
    else:
        base = [int(math.floor(index * total / count)) for index in range(count)]
        offset = _derived_seed(root_seed, "mechanism-grid-offset") % total
        indexes = sorted({(index + offset) % total for index in base})
        # The evenly spaced positions are unique before rotation; this is a
        # defensive fill for unusual integer arithmetic/platform behavior.
        cursor = 0
        while len(indexes) < count:
            candidate = (offset + cursor) % total
            if candidate not in indexes:
                indexes.append(candidate)
            cursor += 1
        indexes.sort()
    alternatives = []
    for combination_index in indexes:
        remainder = combination_index
        selected = {}
        for name, values in reversed(list(zip(keys, categories))):
            selected[name] = values[remainder % len(values)]
            remainder //= len(values)
        selected = {name: selected[name] for name in keys}
        pairs = _mechanism_pairs(selected)
        alternatives.append(
            MechanismAlternative(
                mechanism_id=_hash_payload({"mechanism": selected}),
                values=pairs,
            )
        )
    return tuple(
        sorted(alternatives, key=lambda item: item.mechanism_id)
    )


def run_mechanism_grid(
    specs: Sequence[ParameterSpec],
    target: SummaryTarget,
    evaluator: Evaluator,
    mechanism_grid: Optional[Mapping[str, Sequence[Any]]],
    stage1_settings: Optional[Stage1Settings] = None,
    smc_settings: Optional[SMCABCSettings] = None,
    max_combinations: int = 64,
    near_optimal_fraction: float = 0.25,
    near_optimal_relative_tolerance: float = 0.05,
    near_optimal_absolute_tolerance: float = 0.0,
    context: Optional[Mapping[str, Any]] = None,
    checkpoint_hook: Optional[CheckpointHook] = None,
) -> MechanismEnsembleResult:
    """Fit continuous parameters within each discrete mechanism alternative."""

    stage1_settings = stage1_settings or Stage1Settings()
    smc_settings = smc_settings or SMCABCSettings(
        root_seed=stage1_settings.root_seed,
        evidence_mode=stage1_settings.evidence_mode,
    )
    if stage1_settings.evidence_mode != smc_settings.evidence_mode:
        raise ValueError("stage-1 and SMC evidence modes must match")
    near_optimal_fraction = _probability(
        near_optimal_fraction, "near_optimal_fraction", False
    )
    relative_tolerance = _finite_float(
        near_optimal_relative_tolerance,
        "near_optimal_relative_tolerance",
    )
    absolute_tolerance = _finite_float(
        near_optimal_absolute_tolerance,
        "near_optimal_absolute_tolerance",
    )
    if relative_tolerance < 0.0 or absolute_tolerance < 0.0:
        raise ValueError("mechanism near-optimal tolerances cannot be negative")
    alternatives = enumerate_mechanisms(
        mechanism_grid,
        stage1_settings.evidence_mode,
        root_seed=stage1_settings.root_seed,
        max_combinations=max_combinations,
    )
    # The approved counts are total compatibility budgets, not counts to
    # multiply by every discrete mechanism. Allocate them deterministically
    # across the balanced mechanism design.
    per_mechanism_stage1 = max(
        1,
        int(math.ceil(stage1_settings.candidate_count / len(alternatives))),
    )
    per_mechanism_particles = max(
        1,
        int(math.ceil(smc_settings.particles / len(alternatives))),
    )
    mechanism_stage1_settings = replace(
        stage1_settings,
        candidate_count=per_mechanism_stage1,
    )
    mechanism_smc_settings = replace(
        smc_settings,
        particles=per_mechanism_particles,
    )
    runs = []
    for alternative in alternatives:
        run_context = dict(context or {})
        run_context["mechanism"] = alternative.mapping

        def mechanism_checkpoint(
            checkpoint: Mapping[str, Any],
            *,
            mechanism_id: str = alternative.mechanism_id,
        ) -> None:
            if checkpoint_hook is not None:
                checkpoint_hook(
                    {
                        "track": "paper_proxy",
                        "artifact_kind": "proxy_inference_checkpoint",
                        "mechanism_id": mechanism_id,
                        "checkpoint": dict(checkpoint),
                    }
                )

        stage_result = run_stage1_lhs(
            specs,
            target,
            evaluator,
            mechanism_stage1_settings,
            checkpoint_hook=mechanism_checkpoint,
            context=run_context,
        )
        smc_result = run_smc_abc(
            specs,
            target,
            evaluator,
            mechanism_smc_settings,
            checkpoint_hook=mechanism_checkpoint,
            context=run_context,
        )
        score = sum(
            particle.weight * particle.distance
            for particle in smc_result.final_particles
        )
        runs.append(
            MechanismRun(
                alternative=alternative,
                stage1=stage_result,
                smc=smc_result,
                score=score,
            )
        )
    ordered = sorted(
        runs,
        key=lambda run: (run.score, run.alternative.mechanism_id),
    )
    best_score = ordered[0].score
    threshold = best_score + max(
        absolute_tolerance,
        relative_tolerance * max(best_score, 1e-12),
    )
    retained = [run for run in ordered if run.score <= threshold]
    minimum = min(
        len(ordered),
        max(1, int(math.ceil(len(ordered) * near_optimal_fraction))),
    )
    if len(retained) < minimum:
        retained = ordered[:minimum]
        threshold = retained[-1].score
    uncertainty_status = (
        "mechanism_equivalence_set"
        if len(retained) > 1
        else "single_mechanism_retained_within_grid"
    )
    body = {
        "runs": [run.to_dict() for run in runs],
        "retained_mechanism_ids": [
            run.alternative.mechanism_id for run in retained
        ],
        "threshold": threshold,
        "uncertainty_status": uncertainty_status,
    }
    return MechanismEnsembleResult(
        runs=tuple(runs),
        retained_mechanism_ids=tuple(
            run.alternative.mechanism_id for run in retained
        ),
        threshold=threshold,
        uncertainty_status=uncertainty_status,
        result_hash=_hash_payload(body),
    )


def estimate_proxy_parameters(config: Any, dataset: Any) -> ProxyWorkflowResult:
    """Run the approved two-stage proxy inference through a duck-typed API.

    Expected fields may be provided by mapping key or object attribute:
    ``parameter_specs``, ``target``, and ``evaluator``; optional ``stage1``,
    ``smc``, ``evidence_mode``, ``synthetic_truth``, mechanism alternatives,
    target descriptors, and evaluator lineage hashes.  Evidence mode determines
    the only legal serialized claim class.
    """

    evidence_mode = str(
        _lookup(config, "evidence_mode", default="repository_only")
    )
    validate_evidence_mode(evidence_mode)
    claim_class = claim_class_for_evidence_mode(evidence_mode)
    configured_claim = _lookup(config, "claim_class", default=None)
    if configured_claim is not None and str(configured_claim) != claim_class:
        raise ValueError(
            "claim_class %r is inconsistent with evidence_mode %r; expected %r"
            % (configured_claim, evidence_mode, claim_class)
        )
    specs = _coerce_specs(
        _lookup(config, "parameter_specs", "parameters", default=())
    )
    if evidence_mode == "repository_only":
        excluded_specs = tuple(
            spec
            for spec in specs
            if spec.block in REPOSITORY_ONLY_UNIDENTIFIABLE_BLOCKS
        )
        fit_specs = tuple(spec for spec in specs if spec not in excluded_specs)
        excluded_report = (
            repository_only_identifiability(excluded_specs)
            if excluded_specs
            else None
        )
    else:
        excluded_specs = ()
        fit_specs = specs
        excluded_report = None
    if not fit_specs:
        report = excluded_report or _blocked_identifiability(
            specs, ("no parameters are eligible for fitting",)
        )
        return ProxyWorkflowResult(
            status="non_identifiable",
            evidence_mode=evidence_mode,
            claim_class=claim_class,
            identifiability=report,
            reasons=report.reasons,
        )
    dataset_value = dataset if dataset is not None else {}
    target_raw = _lookup(
        dataset_value, "calibration_target", "target", default=None
    )
    evaluator = _lookup(
        dataset_value,
        "evaluator",
        default=_lookup(config, "evaluator", default=None),
    )
    blockers = []
    if target_raw is None:
        blockers.append("calibration target is unavailable")
    if not callable(evaluator):
        blockers.append("simulation evaluator callback is unavailable")
    if blockers:
        report = _blocked_identifiability(specs, blockers)
        return ProxyWorkflowResult(
            status="blocked",
            evidence_mode=evidence_mode,
            claim_class=claim_class,
            identifiability=report,
            reasons=tuple(blockers),
        )
    target = SummaryTarget.from_raw(target_raw)
    calibration_descriptors = _lookup(
        dataset_value,
        "calibration_descriptors",
        "calibration_targets",
        default=(),
    )
    holdout_descriptors = _lookup(
        dataset_value, "holdout_descriptors", "holdout_targets", default=()
    )
    lineage_hashes = _lookup(
        dataset_value, "evaluator_lineage_hashes", default=()
    )
    audit = check_leakage_and_circularity(
        calibration_descriptors, holdout_descriptors, lineage_hashes
    )
    audit.assert_passed()
    stage_settings = _coerce_stage1_settings(
        _lookup(config, "stage1", "stage1_settings", default={}),
        config,
    )
    smc_settings = _coerce_smc_settings(
        _lookup(config, "smc_abc", "smc", "smc_settings", default={}),
        config,
    )
    if (
        stage_settings.evidence_mode != evidence_mode
        or smc_settings.evidence_mode != evidence_mode
    ):
        raise ValueError(
            "nested inference settings must use config evidence_mode %r"
            % evidence_mode
        )
    mechanism_settings_raw = _lookup(
        config, "mechanism_design", "mechanism_settings", default={}
    )
    mechanism_settings = _config_mapping(mechanism_settings_raw)
    configured_mechanisms = _lookup(
        config, "mechanism_grid", "mechanisms", default={}
    )
    if evidence_mode == "repository_only":
        configured_mechanisms = {
            str(name): values
            for name, values in _config_mapping(configured_mechanisms).items()
            if not any(
                token in str(name).lower()
                for token in ("belief", "popularity", "verified")
            )
        }
    mechanism_result = run_mechanism_grid(
        fit_specs,
        target,
        evaluator,
        mechanism_grid=configured_mechanisms,
        stage1_settings=stage_settings,
        smc_settings=smc_settings,
        max_combinations=int(
            mechanism_settings.get("max_combinations", 64)
        ),
        near_optimal_fraction=float(
            mechanism_settings.get("near_optimal_fraction", 0.25)
        ),
        near_optimal_relative_tolerance=float(
            mechanism_settings.get("near_optimal_relative_tolerance", 0.05)
        ),
        near_optimal_absolute_tolerance=float(
            mechanism_settings.get("near_optimal_absolute_tolerance", 0.0)
        ),
        context={"split": "calibration"},
        checkpoint_hook=_lookup(config, "checkpoint_hook", default=None),
    )
    best_run = mechanism_result.best
    retained_particles = tuple(
        particle
        for run in mechanism_result.retained_runs
        for particle in run.smc.final_particles
    )
    synthetic_truth = _lookup(dataset_value, "synthetic_truth", default=None)
    fitted_identifiability = assess_identifiability(
        fit_specs,
        retained_particles,
        synthetic_truth=synthetic_truth,
    )
    identifiability = _merge_identifiability(
        fitted_identifiability, excluded_report
    )
    estimates = {}
    intervals = {}
    weights = [particle.weight for particle in retained_particles]
    for spec in fit_specs:
        values = [
            particle.parameter_mapping[spec.name]
            for particle in retained_particles
        ]
        estimates[spec.name] = _weighted_quantile(values, weights, 0.50)
        intervals[spec.name] = (
            _weighted_quantile(values, weights, 0.05),
            _weighted_quantile(values, weights, 0.95),
        )
    training_seeds = tuple(
        sorted(
            {
                seed
                for run in mechanism_result.runs
                for seed in (
                    run.stage1.training_seeds
                    + run.smc.training_seeds
                )
            }
        )
    )
    source_lineage_id = _lookup(
        dataset_value, "source_lineage_id", default=None
    )
    split_manifest = _lookup(dataset_value, "split_manifest", default={})
    split_manifest_hash = (
        _config_mapping(split_manifest).get("manifest_content_hash")
        if isinstance(split_manifest, Mapping)
        else None
    )
    frozen = freeze_estimate(
        estimates,
        intervals,
        lineage={
            "engine_version": ENGINE_VERSION,
            "stage1_design_hash": best_run.stage1.design_hash,
            "stage1_result_hash": best_run.stage1.result_hash,
            "smc_design_hash": best_run.smc.design_hash,
            "smc_result_hash": best_run.smc.result_hash,
            "mechanism_result_hash": mechanism_result.result_hash,
            "mechanism_uncertainty_status": mechanism_result.uncertainty_status,
            "target_hash": target.target_hash,
            "claim_class": claim_class,
            "training_seeds": list(training_seeds),
            "source_lineage_id": source_lineage_id,
            "split_manifest_hash": split_manifest_hash,
        },
        source_hashes=(
            target.target_hash,
            best_run.stage1.result_hash,
            best_run.smc.result_hash,
            mechanism_result.result_hash,
        ),
        evidence_mode=evidence_mode,
        mechanism_ensemble=tuple(
            {
                "mechanism_id": run.alternative.mechanism_id,
                "values": run.alternative.mapping,
                "weight": 1.0,
            }
            for run in mechanism_result.retained_runs
        ),
    )
    return ProxyWorkflowResult(
        status=identifiability.overall_status,
        evidence_mode=evidence_mode,
        claim_class=claim_class,
        stage1=best_run.stage1,
        smc=best_run.smc,
        mechanisms=mechanism_result,
        identifiability=identifiability,
        frozen_estimate=frozen,
        reasons=identifiability.reasons,
    )


def evaluate_proxy_holdout(config: Any, frozen_estimate: Any) -> HoldoutResult:
    """Evaluate a frozen estimate/ensemble using holdout fields in ``config``."""

    raw_estimate = _config_mapping(frozen_estimate)
    if "estimate_hash" in raw_estimate and not verify_frozen_estimate(raw_estimate):
        raise ValueError("frozen estimate hash verification failed")
    ensemble_raw = _lookup(
        config,
        "holdout_ensemble",
        "ensemble",
        default=_default_frozen_ensemble(raw_estimate),
    )
    follower_scenario_raw = _lookup(
        config,
        "holdout_follower_scenario",
        default={
            "scenario_id": "holdout",
            "mode": "effective_participant_population",
        },
    )
    if isinstance(follower_scenario_raw, str):
        follower_scenario = {
            "scenario_id": follower_scenario_raw,
            "mode": follower_scenario_raw,
        }
    else:
        follower_scenario = dict(_config_mapping(follower_scenario_raw))
    if follower_scenario.get("mode") == "paper_figure_inverse":
        raise ValueError(
            "paper_figure_inverse follower mode is quarantined from holdout evaluation"
        )
    return evaluate_holdout(
        ensemble=ensemble_raw,
        target=SummaryTarget.from_raw(
            _lookup(config, "holdout_target", "target")
        ),
        evaluator=_lookup(config, "holdout_evaluator", "evaluator"),
        runs_per_member=int(
            _lookup(
                config,
                "holdout_seed_sets",
                "holdout_runs",
                "runs_per_member",
                default=DEFAULT_HOLDOUT_SEED_SETS,
            )
        ),
        root_seed=int(_lookup(config, "holdout_seed", "root_seed", default=2022)),
        training_seeds=_lookup(config, "training_seeds", default=()),
        calibration_targets=_lookup(
            config, "calibration_descriptors", "calibration_targets", default=()
        ),
        holdout_targets=_lookup(
            config, "holdout_descriptors", "holdout_targets", default=()
        ),
        evaluator_lineage_hashes=_lookup(
            config, "evaluator_lineage_hashes", default=()
        ),
        context={
            "phase": "holdout",
            "split": "holdout",
            "follower_scenario": follower_scenario,
        },
    )


def run_proxy_sensitivity(
    config: Any,
    frozen_estimate: Any,
) -> CounterfactualSensitivityResult:
    """Run the approved posterior counterfactual sensitivity analysis."""

    raw_estimate = _config_mapping(frozen_estimate)
    if "estimate_hash" in raw_estimate and not verify_frozen_estimate(raw_estimate):
        raise ValueError("frozen estimate hash verification failed")
    ensemble_raw = _lookup(
        config,
        "sensitivity_ensemble",
        "ensemble",
        default=_default_frozen_ensemble(raw_estimate),
    )
    return run_counterfactual_sensitivity(
        ensemble=ensemble_raw,
        evaluator=_lookup(config, "sensitivity_evaluator", "evaluator"),
        posterior_draws=int(
            _lookup(
                config,
                "posterior_draws",
                default=DEFAULT_SENSITIVITY_POSTERIOR_DRAWS,
            )
        ),
        paired_worlds_per_draw=int(
            _lookup(
                config,
                "paired_worlds_per_draw",
                default=DEFAULT_SENSITIVITY_PAIRED_WORLDS,
            )
        ),
        feed_algorithms=_lookup(
            config, "feed_algorithms", default=PAPER_FEED_ALGORITHMS
        ),
        follower_scenarios=_lookup(
            config, "follower_scenarios", default=()
        ),
        root_seed=int(_lookup(config, "sensitivity_seed", "root_seed", default=2022)),
        forbidden_seeds=_lookup(
            config, "forbidden_seeds", "training_and_holdout_seeds", default=()
        ),
        context={"phase": "sensitivity", "split": "evaluation"},
    )


def _default_frozen_ensemble(
    raw_estimate: Mapping[str, Any],
) -> Tuple[Mapping[str, Any], ...]:
    parameters = raw_estimate.get(
        "parameter_values", raw_estimate.get("values")
    )
    if not isinstance(parameters, Mapping):
        raise ValueError("frozen estimate does not contain parameter values")
    mechanisms = raw_estimate.get("mechanism_ensemble", ())
    if mechanisms:
        rows = []
        for index, mechanism in enumerate(mechanisms):
            item = _config_mapping(mechanism)
            rows.append(
                {
                    "parameters": parameters,
                    "weight": item.get("weight", 1.0),
                    "member_id": item.get(
                        "mechanism_id", "frozen-mechanism-%04d" % index
                    ),
                    "mechanism": item.get("values", item.get("mechanism", {})),
                }
            )
        return tuple(rows)
    return (
        {
            "parameters": parameters,
            "weight": 1.0,
            "member_id": raw_estimate.get("estimate_hash", "frozen-estimate"),
            "mechanism": {},
        },
    )


def _normalize_follower_scenarios(
    raw: Sequence[Any],
) -> Tuple[Tuple[str, Mapping[str, Any]], ...]:
    if not raw:
        return (
            (
                "baseline",
                {
                    "scenario_id": "baseline",
                    "mode": "effective_participant_population",
                },
            ),
        )
    rows = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            payload = {"scenario_id": item, "mode": item}
        else:
            payload = dict(_config_mapping(item))
        scenario_id = str(
            payload.get(
                "scenario_id",
                payload.get("name", payload.get("mode", "scenario-%04d" % index)),
            )
        )
        if not scenario_id:
            raise ValueError("follower scenario id cannot be empty")
        payload["scenario_id"] = scenario_id
        rows.append((scenario_id, payload))
    identifiers = [item[0] for item in rows]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("follower scenario ids must be unique")
    return tuple(rows)


def _mechanism_pairs(raw: Any) -> Tuple[Tuple[str, str], ...]:
    if raw is None:
        return ()
    if isinstance(raw, tuple) and all(
        isinstance(item, tuple)
        and len(item) == 2
        and isinstance(item[0], str)
        and isinstance(item[1], str)
        for item in raw
    ):
        # Internal representation is already canonical JSON.
        for _, serialized in raw:
            json.loads(serialized)
        return tuple(sorted(raw))
    mapping = _config_mapping(raw)
    return tuple(
        (str(name), _canonical_json(value))
        for name, value in sorted(mapping.items(), key=lambda item: str(item[0]))
    )


def _mechanism_mapping(
    pairs: Sequence[Tuple[str, str]],
) -> Dict[str, Any]:
    return {
        name: json.loads(serialized)
        for name, serialized in pairs
    }


def _coerce_stage1_settings(raw: Any, parent: Any) -> Stage1Settings:
    if isinstance(raw, Stage1Settings):
        return raw
    value = _config_mapping(raw)
    root_seed = int(
        value.get("root_seed", _lookup(parent, "root_seed", default=2022))
    )
    evidence_mode = str(
        value.get(
            "evidence_mode",
            _lookup(parent, "evidence_mode", default="repository_only"),
        )
    )
    aliases = {
        "design_size": "candidate_count",
        "runs_per_configuration": "runs_per_candidate",
        "retain_fraction": "near_optimal_fraction",
    }
    normalized_value = dict(value)
    for alias, canonical in aliases.items():
        if alias in normalized_value and canonical not in normalized_value:
            normalized_value[canonical] = normalized_value[alias]
    fields = {
        name: normalized_value[name]
        for name in (
            "candidate_count",
            "runs_per_candidate",
            "near_optimal_fraction",
            "near_optimal_relative_tolerance",
            "near_optimal_absolute_tolerance",
            "screening_delta_fraction",
            "screening_trajectories",
            "include_simulation_covariance",
        )
        if name in normalized_value
    }
    return Stage1Settings(
        root_seed=root_seed,
        evidence_mode=evidence_mode,
        **fields,
    )


def _coerce_smc_settings(raw: Any, parent: Any) -> SMCABCSettings:
    if isinstance(raw, SMCABCSettings):
        return raw
    value = _config_mapping(raw)
    root_seed = int(
        value.get("root_seed", _lookup(parent, "root_seed", default=2022))
    )
    evidence_mode = str(
        value.get(
            "evidence_mode",
            _lookup(parent, "evidence_mode", default="repository_only"),
        )
    )
    normalized_value = dict(value)
    if (
        "tolerance_populations" in normalized_value
        and "populations" not in normalized_value
    ):
        normalized_value["populations"] = normalized_value[
            "tolerance_populations"
        ]
    fields = {
        name: normalized_value[name]
        for name in (
            "particles",
            "populations",
            "runs_per_particle",
            "epsilon_quantile",
            "perturb_scale",
            "initial_pool_multiplier",
            "max_attempt_multiplier",
            "include_simulation_covariance",
        )
        if name in normalized_value
    }
    return SMCABCSettings(
        root_seed=root_seed,
        evidence_mode=evidence_mode,
        **fields,
    )


def _coerce_specs(raw: Any) -> Tuple[ParameterSpec, ...]:
    if isinstance(raw, Mapping):
        rows = []
        for name, value in raw.items():
            if isinstance(value, Mapping):
                item = dict(value)
                item.setdefault("name", name)
            elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                item = {"name": name, "bounds": value}
            else:
                raise TypeError("parameter %s must define bounds" % name)
            rows.append(ParameterSpec.from_raw(item))
        return _normalize_specs(rows)
    return _normalize_specs([ParameterSpec.from_raw(item) for item in raw])


def _normalize_specs(specs: Sequence[ParameterSpec]) -> Tuple[ParameterSpec, ...]:
    normalized = tuple(
        item if isinstance(item, ParameterSpec) else ParameterSpec.from_raw(item)
        for item in specs
    )
    if not normalized:
        raise ValueError("at least one parameter specification is required")
    names = [item.name for item in normalized]
    if len(set(names)) != len(names):
        raise ValueError("parameter names must be unique")
    return tuple(sorted(normalized, key=lambda item: item.name))


def _normalize_ensemble(raw: Sequence[Any]) -> Tuple[WeightedParameterSet, ...]:
    members = tuple(
        WeightedParameterSet.from_raw(item, index)
        for index, item in enumerate(raw)
    )
    if not members:
        raise ValueError("ensemble cannot be empty")
    names = set(members[0].parameter_mapping)
    for member in members:
        if member.weight < 0.0:
            raise ValueError("ensemble weights cannot be negative")
        if set(member.parameter_mapping) != names:
            raise ValueError("all ensemble members must have the same parameters")
    if sum(member.weight for member in members) <= 0.0:
        raise ValueError("ensemble weights must contain positive mass")
    return members


def _evaluate_parameter_set(
    parameters: Mapping[str, float],
    run_seeds: Sequence[int],
    target: SummaryTarget,
    evaluator: Evaluator,
    include_simulation_covariance: bool,
    context: Optional[Mapping[str, Any]],
) -> Tuple[float, Tuple[Dict[str, float], ...], Dict[str, float]]:
    runs = tuple(
        dict(_invoke_evaluator(evaluator, parameters, seed, context))
        for seed in run_seeds
    )
    expected = set(target.names)
    for run in runs:
        if set(run) != expected:
            raise ValueError(
                "evaluator summary keys must exactly match target; expected=%s got=%s"
                % (sorted(expected), sorted(run))
            )
    means = {
        name: mean(run[name] for run in runs)
        for name in target.names
    }
    covariance = [list(row) for row in target.covariance]
    if include_simulation_covariance and len(runs) > 1:
        simulation_covariance = _sample_covariance(runs, target.names)
        # Covariance of a sample mean is the run covariance divided by n.
        target_is_diagonal = all(
            row == column or target.covariance[row][column] == 0.0
            for row in range(len(target.names))
            for column in range(len(target.names))
        )
        for row in range(len(target.names)):
            for column in range(len(target.names)):
                if target_is_diagonal and row != column:
                    # With only 3--5 common-random-number runs, off-diagonal
                    # Monte Carlo covariance is rank deficient and unstable.
                    # Preserve an explicitly diagonal target design and its
                    # O(k) whitening path while still adding marginal MC error.
                    continue
                covariance[row][column] += (
                    simulation_covariance[row][column] / len(runs)
                )
    distance = covariance_whitened_distance(
        means,
        target.observed_mapping,
        covariance,
    )
    return distance, runs, means


def _sample_covariance(
    runs: Sequence[Mapping[str, float]],
    names: Sequence[str],
) -> List[List[float]]:
    size = len(runs)
    means = {name: mean(run[name] for run in runs) for name in names}
    denominator = size - 1
    return [
        [
            sum(
                (run[left] - means[left]) * (run[right] - means[right])
                for run in runs
            )
            / denominator
            for right in names
        ]
        for left in names
    ]


def _standard_deviation(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("standard deviation requires values")
    if len(values) == 1:
        return 0.0
    center = mean(values)
    return math.sqrt(
        sum((value - center) ** 2 for value in values) / (len(values) - 1)
    )


def _normalized_weights(weights: Sequence[float]) -> List[float]:
    values = [_finite_float(value, "weight") for value in weights]
    if any(value < 0.0 for value in values):
        raise ValueError("weights cannot be negative")
    total = sum(values)
    if total <= 0.0 or not math.isfinite(total):
        raise ValueError("weights must contain positive finite mass")
    return [value / total for value in values]


def _weighted_quantile(
    values: Sequence[float],
    weights: Sequence[float],
    quantile: float,
) -> float:
    if len(values) != len(weights) or not values:
        raise ValueError("weighted quantile values/weights must be nonempty and aligned")
    quantile = _probability(quantile, "quantile")
    normalized = _normalized_weights(weights)
    ordered = sorted(
        (
            (_finite_float(value, "quantile value"), weight)
            for value, weight in zip(values, normalized)
        ),
        key=lambda item: item[0],
    )
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative + 1e-15 >= quantile:
            return value
    return ordered[-1][0]


def _weighted_choice(weights: Sequence[float], draw: float) -> int:
    cumulative = 0.0
    for index, weight in enumerate(weights):
        cumulative += weight
        if draw <= cumulative:
            return index
    return len(weights) - 1


def _weighted_correlation(
    left: Sequence[float],
    right: Sequence[float],
    weights: Sequence[float],
) -> float:
    normalized = _normalized_weights(weights)
    left_mean = sum(weight * value for weight, value in zip(normalized, left))
    right_mean = sum(weight * value for weight, value in zip(normalized, right))
    covariance = sum(
        weight * (left_value - left_mean) * (right_value - right_mean)
        for weight, left_value, right_value in zip(normalized, left, right)
    )
    left_variance = sum(
        weight * (value - left_mean) ** 2
        for weight, value in zip(normalized, left)
    )
    right_variance = sum(
        weight * (value - right_mean) ** 2
        for weight, value in zip(normalized, right)
    )
    denominator = math.sqrt(left_variance * right_variance)
    if denominator <= 1e-18:
        return 0.0
    return covariance / denominator


def _reflect_to_bounds(value: float, lower: float, upper: float) -> float:
    width = upper - lower
    if width <= 0.0:
        raise ValueError("cannot reflect into empty bounds")
    # A modulo reflection is stable even for a very large Gaussian draw.
    offset = (value - lower) % (2.0 * width)
    if offset <= width:
        return lower + offset
    return upper - (offset - width)


__all__ = [
    "ALLOWED_EVIDENCE_MODES",
    "CLAIM_CLASS_BY_EVIDENCE_MODE",
    "DEFAULT_HOLDOUT_SEED_SETS",
    "DEFAULT_SENSITIVITY_PAIRED_WORLDS",
    "DEFAULT_SENSITIVITY_POSTERIOR_DRAWS",
    "DEFAULT_SMC_PARTICLES",
    "DEFAULT_SMC_POPULATIONS",
    "DEFAULT_SMC_RUNS",
    "DEFAULT_STAGE1_CANDIDATES",
    "DEFAULT_STAGE1_RUNS",
    "ENGINE_VERSION",
    "PAPER_FEED_ALGORITHMS",
    "CandidateEvaluation",
    "CounterfactualSensitivityResult",
    "CounterfactualSensitivitySummary",
    "FrozenEstimate",
    "HoldoutResult",
    "IdentifiabilityAssessment",
    "LeakageAudit",
    "MechanismAlternative",
    "MechanismEnsembleResult",
    "MechanismRun",
    "ParameterIdentifiability",
    "ParameterSpec",
    "ProxyWorkflowResult",
    "SMCABCResult",
    "SMCABCSettings",
    "SMCCheckpoint",
    "SMCParticle",
    "SMCPopulation",
    "SensitivityResult",
    "Stage1Result",
    "Stage1Settings",
    "SummaryTarget",
    "TargetDescriptor",
    "WeightedParameterSet",
    "assess_identifiability",
    "check_leakage_and_circularity",
    "claim_class_for_evidence_mode",
    "covariance_whitened_distance",
    "estimate_proxy_parameters",
    "enumerate_mechanisms",
    "evaluate_holdout",
    "evaluate_proxy_holdout",
    "freeze_estimate",
    "latin_hypercube",
    "repository_only_identifiability",
    "run_counterfactual_sensitivity",
    "run_mechanism_grid",
    "run_proxy_sensitivity",
    "run_smc_abc",
    "run_stage1_lhs",
    "run_uncertainty_sensitivity",
    "validate_evidence_mode",
    "verify_frozen_estimate",
]
