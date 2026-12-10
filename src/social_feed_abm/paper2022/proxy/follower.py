"""Follower/exposure proxy scenarios for the isolated Paper-2022 track.

Neither scenario supplies strict follower metadata.  The repository-only mode
uses effective distinct participation as an exposure-population proxy.  The
paper-figure mode inverts the paper's ``D = 10 F`` scaling, but is explicitly
target-conditioned and cannot be reused to evaluate the curve that supplied
the inversion.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from numbers import Real
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .schema import (
    EVIDENCE_MODE_CLAIM_CLASS,
    PROXY_CLAIM_CLASSES,
    PROXY_EVIDENCE_MODES,
    PROXY_PROVENANCE,
    PROXY_ROLES,
    PROXY_TRACK,
)


FOLLOWER_PROXY_MODES = (
    "effective_participant_population",
    "paper_figure_inverse",
)
FOLLOWER_MODE_EVIDENCE_MODE = {
    "effective_participant_population": "repository_only",
    "paper_figure_inverse": "paper_target_conditioned",
}
PAPER_EXPOSURE_PER_MEAN_FOLLOWER = 10.0
DEFAULT_BOOTSTRAP_REPETITIONS = 2000
DEFAULT_BOOTSTRAP_CONFIDENCE = 0.95
DEFAULT_ROOT_SEED = 2022

FOLLOWER_DEFAULT_ASSUMPTIONS = (
    "repository_default:root_seed=2022",
    "repository_default:follower_bootstrap_repetitions=2000",
    "repository_default:follower_bootstrap_confidence=0.95",
)
_MODE_ASSUMPTIONS = {
    "effective_participant_population": (
        "effective distinct participants approximate the exposure population D",
        "D/10 is reported only as a simulator-scaling proxy, not follower metadata",
    ),
    "paper_figure_inverse": (
        "paper Table 2 scaling implies D=(1000/100)*F=10F",
        "digitized paper-figure targets condition the estimate",
        "the fitted paper curve is prohibited from evaluation evidence",
    ),
}
_MODE_ESTIMATORS = {
    "effective_participant_population": (
        "weighted_effective_distinct_participant_exposure"
    ),
    "paper_figure_inverse": "weighted_inverse_D_equals_10F",
}


@dataclass(frozen=True)
class FollowerProxyScenario:
    """Validated inputs for one follower/exposure proxy estimate."""

    case_name: str
    mode: str
    observations: Tuple[float, ...]
    weights: Tuple[float, ...] = ()
    observation_standard_deviations: Tuple[float, ...] = ()
    scenario_id: str = ""
    source: str = "proxy scenario input"
    lineage_id: str = "proxy_follower_scenario"
    role: str = "calibration"
    estimator: str = ""
    assumptions: Tuple[str, ...] = ()
    input_hashes: Mapping[str, str] = field(default_factory=dict)
    split_id: str = ""
    seeds: Mapping[str, int] = field(default_factory=dict)
    root_seed: int = DEFAULT_ROOT_SEED
    bootstrap_repetitions: int = DEFAULT_BOOTSTRAP_REPETITIONS
    bootstrap_confidence: float = DEFAULT_BOOTSTRAP_CONFIDENCE
    sensitivity_multiplier_interval: Optional[Tuple[float, float]] = None
    evidence_mode: str = ""
    claim_class: str = ""
    artifact_kind: str = "follower_proxy_scenario"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        _nonempty(self.case_name, "case_name")
        if self.mode not in FOLLOWER_PROXY_MODES:
            raise ValueError(
                "mode must be one of {0}".format(
                    ", ".join(FOLLOWER_PROXY_MODES)
                )
            )
        if self.track != PROXY_TRACK:
            raise ValueError("follower scenarios must set track=paper_proxy")
        if self.provenance != PROXY_PROVENANCE:
            raise ValueError(
                "follower scenarios must set provenance=proxy_estimated"
            )
        if self.artifact_kind != "follower_proxy_scenario":
            raise ValueError(
                "artifact_kind must be follower_proxy_scenario"
            )
        if self.role not in PROXY_ROLES:
            raise ValueError(
                "role must be one of {0}".format(", ".join(PROXY_ROLES))
            )
        _nonempty(self.source, "source")
        _nonempty(self.lineage_id, "lineage_id")

        expected_evidence_mode = FOLLOWER_MODE_EVIDENCE_MODE[self.mode]
        evidence_mode = self.evidence_mode or expected_evidence_mode
        if evidence_mode != expected_evidence_mode:
            raise ValueError(
                "{0} requires evidence_mode={1}".format(
                    self.mode, expected_evidence_mode
                )
            )
        expected_claim = EVIDENCE_MODE_CLAIM_CLASS[evidence_mode]
        claim_class = self.claim_class or expected_claim
        if claim_class != expected_claim:
            raise ValueError(
                "{0} requires claim_class={1}".format(
                    self.mode, expected_claim
                )
            )
        if evidence_mode not in PROXY_EVIDENCE_MODES:
            raise ValueError("invalid evidence_mode")
        if claim_class not in PROXY_CLAIM_CLASSES:
            raise ValueError("invalid claim_class")
        if self.mode == "paper_figure_inverse" and self.role == "evaluation":
            raise ValueError(
                "paper_figure_inverse is circular for evaluation and may only "
                "be calibration or secondary_only evidence"
            )

        observations = _positive_values(self.observations, "observations")
        if self.mode == "paper_figure_inverse" and len(observations) < 2:
            raise ValueError(
                "paper_figure_inverse needs at least two digitized population "
                "proxy observations for bootstrap uncertainty"
            )
        if self.weights:
            weights = _positive_values(self.weights, "weights")
            if len(weights) != len(observations):
                raise ValueError(
                    "weights must contain one value per observation"
                )
        elif self.mode == "paper_figure_inverse":
            raise ValueError(
                "paper_figure_inverse requires explicit point weights"
            )
        else:
            weights = tuple(1.0 for _ in observations)
        normalized_weights = _normalize_weights(weights)
        if self.observation_standard_deviations:
            observation_standard_deviations = _nonnegative_values(
                self.observation_standard_deviations,
                "observation_standard_deviations",
            )
            if len(observation_standard_deviations) != len(observations):
                raise ValueError(
                    "observation standard deviations must match observations"
                )
        else:
            observation_standard_deviations = tuple(
                0.0 for _ in observations
            )

        _seed(self.root_seed, "root_seed")
        _positive_int(
            self.bootstrap_repetitions, "bootstrap_repetitions"
        )
        confidence = _finite(
            self.bootstrap_confidence, "bootstrap_confidence"
        )
        if not 0.0 < confidence < 1.0:
            raise ValueError(
                "bootstrap_confidence must be between zero and one"
            )

        interval = self.sensitivity_multiplier_interval
        if interval is None:
            interval = (
                (0.75, 1.25)
                if self.mode == "effective_participant_population"
                else (1.0, 1.0)
            )
        lower_multiplier, upper_multiplier = _interval(
            interval, "sensitivity_multiplier_interval"
        )
        if (
            lower_multiplier <= 0.0
            or lower_multiplier > 1.0
            or upper_multiplier < 1.0
        ):
            raise ValueError(
                "sensitivity_multiplier_interval must be positive and contain 1"
            )

        estimator = self.estimator or _MODE_ESTIMATORS[self.mode]
        _nonempty(estimator, "estimator")
        assumptions = _unique_strings(
            tuple(self.assumptions)
            + FOLLOWER_DEFAULT_ASSUMPTIONS
            + _MODE_ASSUMPTIONS[self.mode],
            "assumptions",
        )
        hashes = _hashes(self.input_hashes, "input_hashes")
        scenario_id = self.scenario_id or "{0}:{1}".format(
            self.case_name, self.mode
        )
        _nonempty(scenario_id, "scenario_id")
        seeds = _seeds(self.seeds, "seeds")
        if "root" in seeds and seeds["root"] != self.root_seed:
            raise ValueError("seeds.root must match root_seed")
        seeds.setdefault("root", self.root_seed)
        derived_bootstrap_seed = _derive_seed(
            self.root_seed, self.case_name, self.mode, "follower_bootstrap"
        )
        if (
            "bootstrap" in seeds
            and seeds["bootstrap"] != derived_bootstrap_seed
        ):
            raise ValueError(
                "seeds.bootstrap must match the isolated derived seed"
            )
        seeds.setdefault("bootstrap", derived_bootstrap_seed)

        object.__setattr__(self, "observations", observations)
        object.__setattr__(self, "weights", normalized_weights)
        object.__setattr__(
            self,
            "observation_standard_deviations",
            observation_standard_deviations,
        )
        object.__setattr__(self, "scenario_id", scenario_id)
        object.__setattr__(self, "evidence_mode", evidence_mode)
        object.__setattr__(self, "claim_class", claim_class)
        object.__setattr__(self, "estimator", estimator)
        object.__setattr__(self, "assumptions", assumptions)
        object.__setattr__(self, "input_hashes", hashes)
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(
            self,
            "sensitivity_multiplier_interval",
            (lower_multiplier, upper_multiplier),
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "FollowerProxyScenario":
        value = _mapping(raw, "FollowerProxyScenario")
        observations = value.get(
            "observations",
            value.get(
                "values",
                value.get(
                    "population_proxy_values",
                    value.get("distinct_participant_counts", ()),
                ),
            ),
        )
        return cls(
            case_name=str(value.get("case_name", "")),
            mode=str(value.get("mode", "")),
            observations=tuple(observations),
            weights=tuple(value.get("weights", ())),
            observation_standard_deviations=tuple(
                value.get("observation_standard_deviations", ())
            ),
            scenario_id=str(value.get("scenario_id", "")),
            source=str(value.get("source", "proxy scenario input")),
            lineage_id=str(
                value.get("lineage_id", "proxy_follower_scenario")
            ),
            role=str(value.get("role", "calibration")),
            estimator=str(value.get("estimator", "")),
            assumptions=tuple(value.get("assumptions", ())),
            input_hashes=dict(
                value.get(
                    "input_hashes", value.get("source_hashes", {})
                )
            ),
            split_id=str(value.get("split_id", "")),
            seeds=dict(value.get("seeds", {})),
            root_seed=value.get("root_seed", DEFAULT_ROOT_SEED),
            bootstrap_repetitions=value.get(
                "bootstrap_repetitions",
                DEFAULT_BOOTSTRAP_REPETITIONS,
            ),
            bootstrap_confidence=value.get(
                "bootstrap_confidence", DEFAULT_BOOTSTRAP_CONFIDENCE
            ),
            sensitivity_multiplier_interval=(
                None
                if value.get("sensitivity_multiplier_interval") is None
                else tuple(value["sensitivity_multiplier_interval"])
            ),
            evidence_mode=str(value.get("evidence_mode", "")),
            claim_class=str(value.get("claim_class", "")),
            artifact_kind=str(
                value.get("artifact_kind", "follower_proxy_scenario")
            ),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            track=str(value.get("track", PROXY_TRACK)),
        )

    @classmethod
    def from_effective_participants(
        cls,
        *,
        case_name: str,
        distinct_participant_counts: Sequence[float],
        weights: Sequence[float] = (),
        **metadata: Any
    ) -> "FollowerProxyScenario":
        return cls(
            case_name=case_name,
            mode="effective_participant_population",
            observations=tuple(distinct_participant_counts),
            weights=tuple(weights),
            **metadata
        )

    @classmethod
    def from_paper_figure_points(
        cls,
        *,
        case_name: str,
        event_counts: Sequence[float],
        phi_values: Sequence[float],
        digitization_standard_deviations: Optional[
            Sequence[float]
        ] = None,
        weights: Optional[Sequence[float]] = None,
        **metadata: Any
    ) -> "FollowerProxyScenario":
        counts = _positive_values(event_counts, "event_counts")
        phi = _positive_values(phi_values, "phi_values")
        if len(counts) != len(phi):
            raise ValueError(
                "event_counts and phi_values must have equal length"
            )
        population_values = tuple(
            count / phi_value
            for count, phi_value in zip(counts, phi)
        )
        if weights is not None and digitization_standard_deviations is not None:
            raise ValueError(
                "supply weights or digitization_standard_deviations, not both"
            )
        if digitization_standard_deviations is not None:
            standard_deviations = _positive_values(
                digitization_standard_deviations,
                "digitization_standard_deviations",
            )
            if len(standard_deviations) != len(phi):
                raise ValueError(
                    "digitization standard deviations must match figure points"
                )
            point_weights = tuple(
                1.0
                / (
                    (count / (phi_value * phi_value) * standard_deviation)
                    ** 2
                )
                for count, phi_value, standard_deviation in zip(
                    counts, phi, standard_deviations
                )
            )
        elif weights is not None:
            point_weights = tuple(weights)
        else:
            raise ValueError(
                "paper figure inversion requires explicit weights or "
                "digitization uncertainty"
            )
        return cls(
            case_name=case_name,
            mode="paper_figure_inverse",
            observations=population_values,
            weights=point_weights,
            observation_standard_deviations=tuple(
                count
                / (phi_value * phi_value)
                * standard_deviation
                for count, phi_value, standard_deviation in zip(
                    counts, phi, standard_deviations
                )
            )
            if digitization_standard_deviations is not None
            else (),
            **metadata
        )

    @property
    def evaluation_allowed(self) -> bool:
        return self.mode != "paper_figure_inverse"

    def estimate(self) -> "FollowerProxyEstimate":
        return estimate_follower_proxy(self)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_name": self.case_name,
            "scenario_id": self.scenario_id,
            "mode": self.mode,
            "observations": list(self.observations),
            "weights": list(self.weights),
            "observation_standard_deviations": list(
                self.observation_standard_deviations
            ),
            "source": self.source,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "provenance": self.provenance,
            "lineage_id": self.lineage_id,
            "role": self.role,
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "input_hashes": dict(self.input_hashes),
            "split_id": self.split_id,
            "seeds": dict(self.seeds),
            "root_seed": self.root_seed,
            "bootstrap_repetitions": self.bootstrap_repetitions,
            "bootstrap_confidence": self.bootstrap_confidence,
            "sensitivity_multiplier_interval": list(
                self.sensitivity_multiplier_interval or ()
            ),
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "evaluation_allowed": self.evaluation_allowed,
            "strict_eligible": False,
        }


@dataclass(frozen=True)
class FollowerProxyEstimate:
    """Serializable follower scenario result with bootstrap uncertainty."""

    case_name: str
    scenario_id: str
    mode: str
    population_proxy: float
    mean_followers_proxy: float
    population_proxy_ci: Tuple[float, float]
    mean_followers_proxy_ci: Tuple[float, float]
    sensitivity_population_interval: Tuple[float, float]
    sensitivity_mean_followers_interval: Tuple[float, float]
    normalized_weights: Tuple[float, ...]
    observation_standard_deviations: Tuple[float, ...]
    bootstrap_repetitions: int
    bootstrap_confidence: float
    bootstrap_sample_hash: str
    evidence_mode: str
    claim_class: str
    lineage_id: str
    role: str
    estimator: str
    assumptions: Tuple[str, ...]
    input_hashes: Mapping[str, str]
    split_id: str
    seeds: Mapping[str, int]
    artifact_hash: str = ""
    artifact_kind: str = "follower_proxy_estimate"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        _nonempty(self.case_name, "case_name")
        _nonempty(self.scenario_id, "scenario_id")
        if self.mode not in FOLLOWER_PROXY_MODES:
            raise ValueError("invalid follower proxy mode")
        expected_evidence = FOLLOWER_MODE_EVIDENCE_MODE[self.mode]
        if self.evidence_mode != expected_evidence:
            raise ValueError("estimate evidence_mode does not match mode")
        if (
            self.claim_class
            != EVIDENCE_MODE_CLAIM_CLASS[self.evidence_mode]
        ):
            raise ValueError("estimate claim_class does not match evidence_mode")
        if self.track != PROXY_TRACK or self.provenance != PROXY_PROVENANCE:
            raise ValueError("follower estimates must stay on the proxy track")
        if self.artifact_kind != "follower_proxy_estimate":
            raise ValueError("invalid follower estimate artifact_kind")
        if self.role not in PROXY_ROLES:
            raise ValueError("invalid follower estimate role")
        if self.mode == "paper_figure_inverse" and self.role == "evaluation":
            raise ValueError(
                "paper figure inverse estimates cannot be evaluation evidence"
            )
        _nonempty(self.lineage_id, "lineage_id")
        _nonempty(self.estimator, "estimator")
        population_proxy = _positive(
            self.population_proxy, "population_proxy"
        )
        followers = _positive(
            self.mean_followers_proxy, "mean_followers_proxy"
        )
        if not math.isclose(
            population_proxy,
            PAPER_EXPOSURE_PER_MEAN_FOLLOWER * followers,
            rel_tol=1e-12,
            abs_tol=0.0,
        ):
            raise ValueError("estimate must preserve D=10F")
        population_ci = _ordered_positive_interval(
            self.population_proxy_ci, "population_proxy_ci"
        )
        follower_ci = _ordered_positive_interval(
            self.mean_followers_proxy_ci,
            "mean_followers_proxy_ci",
        )
        for d_value, f_value in zip(population_ci, follower_ci):
            if not math.isclose(
                d_value,
                PAPER_EXPOSURE_PER_MEAN_FOLLOWER * f_value,
                rel_tol=1e-12,
                abs_tol=0.0,
            ):
                raise ValueError("bootstrap intervals must preserve D=10F")
        if not population_ci[0] <= population_proxy <= population_ci[1]:
            raise ValueError("population point must lie inside bootstrap CI")
        sensitivity_population = _ordered_positive_interval(
            self.sensitivity_population_interval,
            "sensitivity_population_interval",
        )
        sensitivity_followers = _ordered_positive_interval(
            self.sensitivity_mean_followers_interval,
            "sensitivity_mean_followers_interval",
        )
        for d_value, f_value in zip(
            sensitivity_population, sensitivity_followers
        ):
            if not math.isclose(
                d_value,
                PAPER_EXPOSURE_PER_MEAN_FOLLOWER * f_value,
                rel_tol=1e-12,
                abs_tol=0.0,
            ):
                raise ValueError("sensitivity intervals must preserve D=10F")
        weights = _positive_values(
            self.normalized_weights, "normalized_weights"
        )
        if not math.isclose(sum(weights), 1.0, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("normalized_weights must sum to one")
        _positive_int(
            self.bootstrap_repetitions, "bootstrap_repetitions"
        )
        if not 0.0 < _finite(
            self.bootstrap_confidence, "bootstrap_confidence"
        ) < 1.0:
            raise ValueError("bootstrap_confidence must be in (0, 1)")
        _sha256(self.bootstrap_sample_hash, "bootstrap_sample_hash")
        _unique_strings(self.assumptions, "assumptions")
        hashes = _hashes(self.input_hashes, "input_hashes")
        seeds = _seeds(self.seeds, "seeds")
        if self.artifact_hash:
            _sha256(self.artifact_hash, "artifact_hash")
        object.__setattr__(self, "population_proxy_ci", population_ci)
        object.__setattr__(self, "mean_followers_proxy_ci", follower_ci)
        object.__setattr__(
            self, "sensitivity_population_interval", sensitivity_population
        )
        object.__setattr__(
            self,
            "sensitivity_mean_followers_interval",
            sensitivity_followers,
        )
        object.__setattr__(self, "normalized_weights", weights)
        standard_deviations = _nonnegative_values(
            self.observation_standard_deviations,
            "observation_standard_deviations",
        )
        if len(standard_deviations) != len(weights):
            raise ValueError(
                "observation standard deviations must match weights"
            )
        object.__setattr__(
            self,
            "observation_standard_deviations",
            standard_deviations,
        )
        object.__setattr__(self, "input_hashes", hashes)
        object.__setattr__(self, "seeds", seeds)
        if not self.artifact_hash:
            object.__setattr__(
                self, "artifact_hash", _sha256_json(self._content_dict())
            )

    @property
    def evaluation_allowed(self) -> bool:
        return self.mode != "paper_figure_inverse"

    @property
    def empirical_validation_allowed(self) -> bool:
        return False

    @property
    def circularity_status(self) -> str:
        return (
            "paper_target_conditioned_no_evaluation"
            if self.mode == "paper_figure_inverse"
            else "none"
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "FollowerProxyEstimate":
        value = _mapping(raw, "FollowerProxyEstimate")
        return cls(
            case_name=str(value.get("case_name", "")),
            scenario_id=str(value.get("scenario_id", "")),
            mode=str(value.get("mode", "")),
            population_proxy=value.get("population_proxy"),
            mean_followers_proxy=value.get("mean_followers_proxy"),
            population_proxy_ci=tuple(value.get("population_proxy_ci", ())),
            mean_followers_proxy_ci=tuple(
                value.get("mean_followers_proxy_ci", ())
            ),
            sensitivity_population_interval=tuple(
                value.get("sensitivity_population_interval", ())
            ),
            sensitivity_mean_followers_interval=tuple(
                value.get("sensitivity_mean_followers_interval", ())
            ),
            normalized_weights=tuple(value.get("normalized_weights", ())),
            observation_standard_deviations=tuple(
                value.get("observation_standard_deviations", ())
            ),
            bootstrap_repetitions=value.get("bootstrap_repetitions"),
            bootstrap_confidence=value.get("bootstrap_confidence"),
            bootstrap_sample_hash=str(
                value.get("bootstrap_sample_hash", "")
            ),
            evidence_mode=str(value.get("evidence_mode", "")),
            claim_class=str(value.get("claim_class", "")),
            lineage_id=str(value.get("lineage_id", "")),
            role=str(value.get("role", "")),
            estimator=str(value.get("estimator", "")),
            assumptions=tuple(value.get("assumptions", ())),
            input_hashes=dict(value.get("input_hashes", {})),
            split_id=str(value.get("split_id", "")),
            seeds=dict(value.get("seeds", {})),
            artifact_hash=str(value.get("artifact_hash", "")),
            artifact_kind=str(
                value.get("artifact_kind", "follower_proxy_estimate")
            ),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            track=str(value.get("track", PROXY_TRACK)),
        )

    def _content_dict(self) -> Dict[str, Any]:
        return {
            "case_name": self.case_name,
            "scenario_id": self.scenario_id,
            "mode": self.mode,
            "population_proxy": self.population_proxy,
            "mean_followers_proxy": self.mean_followers_proxy,
            "population_proxy_ci": list(self.population_proxy_ci),
            "mean_followers_proxy_ci": list(
                self.mean_followers_proxy_ci
            ),
            "sensitivity_population_interval": list(
                self.sensitivity_population_interval
            ),
            "sensitivity_mean_followers_interval": list(
                self.sensitivity_mean_followers_interval
            ),
            "normalized_weights": list(self.normalized_weights),
            "observation_standard_deviations": list(
                self.observation_standard_deviations
            ),
            "bootstrap_repetitions": self.bootstrap_repetitions,
            "bootstrap_confidence": self.bootstrap_confidence,
            "bootstrap_sample_hash": self.bootstrap_sample_hash,
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "lineage_id": self.lineage_id,
            "role": self.role,
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "input_hashes": dict(sorted(self.input_hashes.items())),
            "split_id": self.split_id,
            "seeds": dict(sorted(self.seeds.items())),
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "provenance": self.provenance,
            "evaluation_allowed": self.evaluation_allowed,
            "empirical_validation_allowed": False,
            "strict_eligible": False,
            "circularity_status": self.circularity_status,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {**self._content_dict(), "artifact_hash": self.artifact_hash}


def estimate_follower_proxy(
    scenario: FollowerProxyScenario,
) -> FollowerProxyEstimate:
    """Estimate one scenario with a deterministic weighted bootstrap."""

    if not isinstance(scenario, FollowerProxyScenario):
        raise TypeError("scenario must be a FollowerProxyScenario")
    point_population = sum(
        value * weight
        for value, weight in zip(
            scenario.observations, scenario.weights
        )
    )
    rng = random.Random(scenario.seeds["bootstrap"])
    estimates = []
    count = len(scenario.observations)
    indexes = tuple(range(count))
    for _ in range(scenario.bootstrap_repetitions):
        selected = rng.choices(
            indexes, weights=scenario.weights, k=count
        )
        estimates.append(
            sum(
                max(
                    1e-12,
                    rng.gauss(
                        scenario.observations[index],
                        scenario.observation_standard_deviations[index],
                    ),
                )
                for index in selected
            )
            / count
        )
    estimates.sort()
    tail = (1.0 - scenario.bootstrap_confidence) / 2.0
    population_ci = (
        _quantile(estimates, tail),
        _quantile(estimates, 1.0 - tail),
    )
    # The weighted point can lie slightly outside a small empirical bootstrap
    # interval.  Include it so the serialized uncertainty contract remains
    # internally coherent without changing the bootstrap samples.
    population_ci = (
        min(population_ci[0], point_population),
        max(population_ci[1], point_population),
    )
    multiplier_interval = scenario.sensitivity_multiplier_interval
    assert multiplier_interval is not None
    sensitivity_population = (
        point_population * multiplier_interval[0],
        point_population * multiplier_interval[1],
    )
    bootstrap_sample_hash = _sha256_json(estimates)
    return FollowerProxyEstimate(
        case_name=scenario.case_name,
        scenario_id=scenario.scenario_id,
        mode=scenario.mode,
        population_proxy=point_population,
        mean_followers_proxy=(
            point_population / PAPER_EXPOSURE_PER_MEAN_FOLLOWER
        ),
        population_proxy_ci=population_ci,
        mean_followers_proxy_ci=tuple(
            value / PAPER_EXPOSURE_PER_MEAN_FOLLOWER
            for value in population_ci
        ),
        sensitivity_population_interval=sensitivity_population,
        sensitivity_mean_followers_interval=tuple(
            value / PAPER_EXPOSURE_PER_MEAN_FOLLOWER
            for value in sensitivity_population
        ),
        normalized_weights=scenario.weights,
        observation_standard_deviations=(
            scenario.observation_standard_deviations
        ),
        bootstrap_repetitions=scenario.bootstrap_repetitions,
        bootstrap_confidence=scenario.bootstrap_confidence,
        bootstrap_sample_hash=bootstrap_sample_hash,
        evidence_mode=scenario.evidence_mode,
        claim_class=scenario.claim_class,
        lineage_id=scenario.lineage_id,
        role=scenario.role,
        estimator=scenario.estimator,
        assumptions=scenario.assumptions,
        input_hashes=scenario.input_hashes,
        split_id=scenario.split_id,
        seeds=scenario.seeds,
    )


def run_follower_proxy_scenario(
    scenario: FollowerProxyScenario,
) -> FollowerProxyEstimate:
    """Public workflow alias."""

    return estimate_follower_proxy(scenario)


def effective_participant_population(
    *,
    case_name: str,
    distinct_participant_counts: Sequence[float],
    weights: Sequence[float] = (),
    **metadata: Any
) -> FollowerProxyEstimate:
    scenario = FollowerProxyScenario.from_effective_participants(
        case_name=case_name,
        distinct_participant_counts=distinct_participant_counts,
        weights=weights,
        **metadata
    )
    return estimate_follower_proxy(scenario)


def paper_figure_inverse(
    *,
    case_name: str,
    population_proxy_values: Optional[Sequence[float]] = None,
    weights: Optional[Sequence[float]] = None,
    event_counts: Optional[Sequence[float]] = None,
    phi_values: Optional[Sequence[float]] = None,
    digitization_standard_deviations: Optional[Sequence[float]] = None,
    **metadata: Any
) -> FollowerProxyEstimate:
    if population_proxy_values is not None:
        if event_counts is not None or phi_values is not None:
            raise ValueError(
                "supply population_proxy_values or event_counts/phi_values"
            )
        if weights is None:
            raise ValueError(
                "paper_figure_inverse requires explicit point weights"
            )
        scenario = FollowerProxyScenario(
            case_name=case_name,
            mode="paper_figure_inverse",
            observations=tuple(population_proxy_values),
            weights=tuple(weights),
            **metadata
        )
    else:
        if event_counts is None or phi_values is None:
            raise ValueError(
                "paper_figure_inverse requires population proxy values or "
                "paired event_counts and phi_values"
            )
        scenario = FollowerProxyScenario.from_paper_figure_points(
            case_name=case_name,
            event_counts=event_counts,
            phi_values=phi_values,
            digitization_standard_deviations=(
                digitization_standard_deviations
            ),
            weights=weights,
            **metadata
        )
    return estimate_follower_proxy(scenario)


FollowerProxyResult = FollowerProxyEstimate


def _quantile(values: Sequence[float], probability: float) -> float:
    position = probability * (len(values) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(values[lower])
    fraction = position - lower
    return float(
        values[lower] + fraction * (values[upper] - values[lower])
    )


def _derive_seed(root_seed: int, *parts: Any) -> int:
    payload = ":".join([str(root_seed)] + [str(part) for part in parts])
    return int.from_bytes(
        hashlib.sha256(payload.encode("utf-8")).digest()[:4], "big"
    )


def _normalize_weights(weights: Sequence[float]) -> Tuple[float, ...]:
    total = sum(weights)
    if total <= 0.0:
        raise ValueError("weights must have positive total")
    return tuple(value / total for value in weights)


def _positive_values(
    values: Sequence[float], field_name: str
) -> Tuple[float, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError("{0} must be a sequence".format(field_name))
    result = tuple(
        _positive(value, "{0}[{1}]".format(field_name, index))
        for index, value in enumerate(values)
    )
    if not result:
        raise ValueError("{0} must not be empty".format(field_name))
    return result


def _nonnegative_values(
    values: Sequence[float], field_name: str
) -> Tuple[float, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError("{0} must be a sequence".format(field_name))
    result = tuple(
        _finite(value, "{0}[{1}]".format(field_name, index))
        for index, value in enumerate(values)
    )
    if not result:
        raise ValueError("{0} must not be empty".format(field_name))
    if any(value < 0.0 for value in result):
        raise ValueError("{0} values must be non-negative".format(field_name))
    return result


def _ordered_positive_interval(
    value: Sequence[float], field_name: str
) -> Tuple[float, float]:
    lower, upper = _interval(value, field_name)
    if lower <= 0.0 or upper <= 0.0 or lower > upper:
        raise ValueError(
            "{0} must be a positive ordered interval".format(field_name)
        )
    return (lower, upper)


def _interval(
    value: Sequence[float], field_name: str
) -> Tuple[float, float]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError("{0} must contain two numbers".format(field_name))
    return (
        _finite(value[0], field_name + "[0]"),
        _finite(value[1], field_name + "[1]"),
    )


def _positive(value: Any, field_name: str) -> float:
    numeric = _finite(value, field_name)
    if numeric <= 0.0:
        raise ValueError("{0} must be positive".format(field_name))
    return numeric


def _finite(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError("{0} must be a finite number".format(field_name))
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("{0} must be finite".format(field_name))
    return numeric


def _positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("{0} must be a positive integer".format(field_name))
    return value


def _seed(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            "{0} must be a non-negative integer".format(field_name)
        )
    return value


def _nonempty(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("{0} must be a nonempty string".format(field_name))
    return value


def _unique_strings(
    values: Sequence[str], field_name: str
) -> Tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError("{0} must be a sequence of strings".format(field_name))
    result = []
    seen = set()
    for index, value in enumerate(values):
        _nonempty(value, "{0}[{1}]".format(field_name, index))
        if value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)


def _mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("{0} must be a mapping".format(field_name))
    return value


def _hashes(value: Any, field_name: str) -> Dict[str, str]:
    raw = _mapping(value, field_name)
    result = {}
    for raw_name, raw_digest in raw.items():
        name = str(raw_name)
        _nonempty(name, field_name + " key")
        result[name] = _sha256(
            raw_digest, "{0}.{1}".format(field_name, name)
        )
    return result


def _seeds(value: Any, field_name: str) -> Dict[str, int]:
    raw = _mapping(value, field_name)
    result = {}
    for raw_name, raw_seed in raw.items():
        name = str(raw_name)
        _nonempty(name, field_name + " key")
        result[name] = _seed(
            raw_seed, "{0}.{1}".format(field_name, name)
        )
    return result


def _sha256(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError("{0} must be a SHA-256 string".format(field_name))
    normalized = value.lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise ValueError("{0} must be a SHA-256 digest".format(field_name))
    return normalized


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
