"""Typed, quarantined schemas for the Paper-2022 proxy workflow.

The strict ``paper_literal`` workflow accepts only evidence attributable to the
paper, a derivation, or an author confirmation.  Proxy reconstruction has a
different evidentiary contract and therefore lives in this module with a
different track and provenance vocabulary.  Nothing here extends the strict
ledger's evidence-status enum.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from numbers import Real
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple


PROXY_TRACK = "paper_proxy"
PROXY_PROFILE = "paper_proxy"
PROXY_PROVENANCE = "proxy_estimated"
PROXY_CLAIM_CLASSES = (
    "proxy_exploration",
    "target_conditioned_reconstruction",
)
PROXY_EVIDENCE_MODES = ("repository_only", "paper_target_conditioned")
PROXY_ROLES = ("calibration", "evaluation", "secondary_only")
PROXY_RESULT_STATUSES = ("ready", "blocked")
PROXY_IDENTIFIABILITY_STATUSES = (
    "data_informed",
    "non_identifiable",
)

EVIDENCE_MODE_CLAIM_CLASS = {
    "repository_only": "proxy_exploration",
    "paper_target_conditioned": "target_conditioned_reconstruction",
}

MECHANISM_ENUMERATIONS = {
    "probability_family": ("fixed", "clipped_normal", "beta"),
    "probability_sampling_cadence": (
        "per_agent_initialization",
        "per_agent_per_timestep",
        "per_decision",
    ),
    "initial_story_post_rule": ("source_once", "all_initial_believers"),
    "scheduler_order": ("fixed", "shuffled"),
    "tweet_visibility": ("immediate", "next_timestep"),
    "popularity_combination": (
        "lexicographic",
        "sum",
        "product",
        "normalized_weighted_sum",
    ),
    "barabasi_albert": (
        "m50_bidirectional",
        "m100_directed",
    ),
    "initial_belief_distribution": ("uniform", "symmetric_beta"),
}

REPOSITORY_ONLY_TARGET_MECHANISMS = (
    "probability_family",
    "probability_sampling_cadence",
    "initial_story_post_rule",
    "scheduler_order",
    "tweet_visibility",
    "barabasi_albert",
)

CANONICAL_PROXY_ASSUMPTIONS = (
    "repository_default:root_seed=2022",
    "repository_default:follower_bootstrap_repetitions=2000",
    "repository_default:follower_bootstrap_confidence=0.95",
    "repository_default:stage1_retain_fraction=0.10",
    "repository_default:identifiability_bound_margin_fraction=0.025",
)


@dataclass(frozen=True)
class Stage1Settings:
    """Repository-chosen broad design used before compatibility inference."""

    design_size: int = 256
    runs_per_configuration: int = 3
    retain_fraction: Optional[float] = 0.10
    near_optimal_tolerance: Optional[float] = None

    def __post_init__(self) -> None:
        _positive_int(self.design_size, "stage1.design_size")
        _positive_int(
            self.runs_per_configuration,
            "stage1.runs_per_configuration",
        )
        if (self.retain_fraction is None) == (
            self.near_optimal_tolerance is None
        ):
            raise ValueError(
                "stage1 must set exactly one of retain_fraction or "
                "near_optimal_tolerance"
            )
        if self.retain_fraction is not None:
            _fraction_closed_right(
                self.retain_fraction, "stage1.retain_fraction"
            )
        if self.near_optimal_tolerance is not None:
            tolerance = _finite_number(
                self.near_optimal_tolerance,
                "stage1.near_optimal_tolerance",
            )
            if tolerance < 0.0:
                raise ValueError(
                    "stage1.near_optimal_tolerance must be non-negative"
                )

    @property
    def candidate_count(self) -> int:
        """Compatibility alias used by the inference runner."""

        return self.design_size

    @property
    def runs_per_candidate(self) -> int:
        """Compatibility alias used by the inference runner."""

        return self.runs_per_configuration

    @classmethod
    def from_raw(cls, raw: Any) -> "Stage1Settings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "stage1")
        design_size = _aliased_value(
            value,
            "design_size",
            "candidate_count",
            default=256,
            field="stage1",
        )
        runs = _aliased_value(
            value,
            "runs_per_configuration",
            "runs_per_candidate",
            default=3,
            field="stage1",
        )
        has_retain = "retain_fraction" in value
        has_tolerance = "near_optimal_tolerance" in value
        if has_retain and has_tolerance:
            raise ValueError(
                "stage1 cannot set both retain_fraction and "
                "near_optimal_tolerance"
            )
        retain = value.get("retain_fraction", 0.10)
        tolerance = value.get("near_optimal_tolerance")
        if has_tolerance:
            retain = None
        return cls(
            design_size=design_size,
            runs_per_configuration=runs,
            retain_fraction=retain,
            near_optimal_tolerance=tolerance,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "design_size": self.design_size,
            "runs_per_configuration": self.runs_per_configuration,
            "retain_fraction": self.retain_fraction,
            "near_optimal_tolerance": self.near_optimal_tolerance,
        }


@dataclass(frozen=True)
class SMCSettings:
    """Sequential compatibility-particle settings."""

    particles: int = 256
    tolerance_populations: int = 4
    runs_per_particle: int = 5

    def __post_init__(self) -> None:
        _positive_int(self.particles, "smc.particles")
        _positive_int(
            self.tolerance_populations, "smc.tolerance_populations"
        )
        _positive_int(self.runs_per_particle, "smc.runs_per_particle")

    @classmethod
    def from_raw(cls, raw: Any) -> "SMCSettings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "smc")
        return cls(
            particles=value.get("particles", 256),
            tolerance_populations=value.get("tolerance_populations", 4),
            runs_per_particle=value.get("runs_per_particle", 5),
        )

    def to_dict(self) -> Dict[str, int]:
        return {
            "particles": self.particles,
            "tolerance_populations": self.tolerance_populations,
            "runs_per_particle": self.runs_per_particle,
        }


@dataclass(frozen=True)
class IdentifiabilitySettings:
    """Thresholds for deciding whether proxy parameters may be frozen."""

    interval_mass: float = 0.90
    max_prior_width_fraction: float = 0.60
    bound_margin_fraction: float = 0.025
    require_synthetic_recovery: bool = True

    def __post_init__(self) -> None:
        _fraction_closed_right(
            self.interval_mass, "identifiability.interval_mass"
        )
        _fraction_closed_right(
            self.max_prior_width_fraction,
            "identifiability.max_prior_width_fraction",
        )
        margin = _finite_number(
            self.bound_margin_fraction,
            "identifiability.bound_margin_fraction",
        )
        if not 0.0 <= margin < 0.5:
            raise ValueError(
                "identifiability.bound_margin_fraction must be in [0, 0.5)"
            )
        if not isinstance(self.require_synthetic_recovery, bool):
            raise TypeError(
                "identifiability.require_synthetic_recovery must be a boolean"
            )

    @classmethod
    def from_raw(cls, raw: Any) -> "IdentifiabilitySettings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "identifiability")
        return cls(
            interval_mass=value.get("interval_mass", 0.90),
            max_prior_width_fraction=value.get(
                "max_prior_width_fraction", 0.60
            ),
            bound_margin_fraction=value.get(
                "bound_margin_fraction", 0.025
            ),
            require_synthetic_recovery=value.get(
                "require_synthetic_recovery", True
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "interval_mass": self.interval_mass,
            "max_prior_width_fraction": self.max_prior_width_fraction,
            "bound_margin_fraction": self.bound_margin_fraction,
            "require_synthetic_recovery": self.require_synthetic_recovery,
        }


@dataclass(frozen=True)
class PredictiveSettings:
    run_sets: int = 50

    def __post_init__(self) -> None:
        _positive_int(self.run_sets, "predictive.run_sets")

    @classmethod
    def from_raw(cls, raw: Any) -> "PredictiveSettings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "predictive")
        return cls(
            run_sets=value.get(
                "run_sets", value.get("independent_seed_sets", 50)
            )
        )

    def to_dict(self) -> Dict[str, int]:
        return {"run_sets": self.run_sets}


@dataclass(frozen=True)
class SensitivitySettings:
    posterior_draws: int = 100
    paired_worlds_per_draw: int = 5
    feeds: Tuple[str, ...] = (
        "chronological",
        "popularity",
        "belief",
        "random",
    )

    def __post_init__(self) -> None:
        _positive_int(
            self.posterior_draws, "sensitivity.posterior_draws"
        )
        _positive_int(
            self.paired_worlds_per_draw,
            "sensitivity.paired_worlds_per_draw",
        )
        expected = ("chronological", "popularity", "belief", "random")
        feeds = tuple(self.feeds)
        object.__setattr__(self, "feeds", feeds)
        if feeds != expected:
            raise ValueError(
                "sensitivity.feeds must contain exactly chronological, "
                "popularity, belief, random in paper order"
            )

    @classmethod
    def from_raw(cls, raw: Any) -> "SensitivitySettings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "sensitivity")
        return cls(
            posterior_draws=value.get("posterior_draws", 100),
            paired_worlds_per_draw=value.get(
                "paired_worlds_per_draw", 5
            ),
            feeds=tuple(
                value.get(
                    "feeds",
                    value.get(
                        "feed_algorithms",
                        (
                            "chronological",
                            "popularity",
                            "belief",
                            "random",
                        ),
                    ),
                )
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "posterior_draws": self.posterior_draws,
            "paired_worlds_per_draw": self.paired_worlds_per_draw,
            "feed_algorithms": list(self.feeds),
        }


@dataclass(frozen=True)
class FollowerBootstrapSettings:
    repetitions: int = 2000
    confidence: float = 0.95

    def __post_init__(self) -> None:
        _positive_int(self.repetitions, "follower_bootstrap.repetitions")
        confidence = _finite_number(
            self.confidence, "follower_bootstrap.confidence"
        )
        if not 0.0 < confidence < 1.0:
            raise ValueError(
                "follower_bootstrap.confidence must be between zero and one"
            )

    @classmethod
    def from_raw(cls, raw: Any) -> "FollowerBootstrapSettings":
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        value = _mapping(raw, "follower_bootstrap")
        return cls(
            repetitions=value.get(
                "repetitions",
                value.get("bootstrap_repetitions", 2000),
            ),
            confidence=value.get(
                "confidence",
                value.get("bootstrap_confidence", 0.95),
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "repetitions": self.repetitions,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class ProxyEvidence:
    """One proxy-only input with enough lineage to audit its use."""

    evidence_id: str
    value: Any
    source: str
    artifact_kind: str = "proxy_evidence"
    lineage_id: str = "unassigned"
    role: str = "calibration"
    estimator: str = "unspecified_proxy_estimator"
    assumptions: Tuple[str, ...] = ()
    uncertainty: Mapping[str, Any] = field(default_factory=dict)
    input_hashes: Mapping[str, str] = field(default_factory=dict)
    split_id: str = ""
    seeds: Mapping[str, int] = field(default_factory=dict)
    claim_class: str = "proxy_exploration"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        _nonempty(self.evidence_id, "evidence_id")
        _nonempty(self.source, "source")
        _validate_proxy_envelope(
            track=self.track,
            provenance=self.provenance,
            artifact_kind=self.artifact_kind,
            lineage_id=self.lineage_id,
            role=self.role,
            estimator=self.estimator,
            claim_class=self.claim_class,
            assumptions=self.assumptions,
            input_hashes=self.input_hashes,
            seeds=self.seeds,
        )
        _jsonable(self.value, "value")
        _validate_uncertainty(self.uncertainty, self.value)
        if self.split_id:
            _nonempty(self.split_id, "split_id")

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ProxyEvidence":
        value = _mapping(raw, "ProxyEvidence")
        lineage = value.get("lineage_id", value.get("lineage", "unassigned"))
        if isinstance(lineage, Mapping):
            lineage = lineage.get("lineage_id", lineage.get("id", "unassigned"))
        return cls(
            evidence_id=str(value.get("evidence_id", value.get("id", ""))),
            value=value.get("value"),
            source=str(value.get("source", "")),
            artifact_kind=str(value.get("artifact_kind", "proxy_evidence")),
            lineage_id=str(lineage),
            role=str(value.get("role", "calibration")),
            estimator=str(
                value.get("estimator", "unspecified_proxy_estimator")
            ),
            assumptions=_string_tuple(
                value.get("assumptions", ()), "assumptions"
            ),
            uncertainty=_mapping_copy(
                value.get("uncertainty", {}), "uncertainty"
            ),
            input_hashes=_hash_mapping(
                value.get(
                    "input_hashes",
                    value.get("hashes", value.get("source_input_checksums", {})),
                ),
                "input_hashes",
            ),
            split_id=str(value.get("split_id", "")),
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            claim_class=str(value.get("claim_class", "proxy_exploration")),
            provenance=str(
                value.get("provenance", value.get("status", PROXY_PROVENANCE))
            ),
            track=str(value.get("track", PROXY_TRACK)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "value": _json_copy(self.value),
            "source": self.source,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "lineage_id": self.lineage_id,
            "role": self.role,
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "uncertainty": _json_copy(self.uncertainty),
            "input_hashes": dict(self.input_hashes),
            "split_id": self.split_id,
            "seeds": dict(self.seeds),
            "claim_class": self.claim_class,
            "provenance": self.provenance,
        }


@dataclass(frozen=True)
class ProxySplitManifest:
    """Pre-fit, hash-addressed split contract using local identifiers only."""

    source_lineage_id: str
    split_definitions: Mapping[str, Any]
    split_memberships: Mapping[str, Any]
    source_input_checksums: Mapping[str, str]
    target_evidence: Sequence[Mapping[str, Any]]
    disjointness_audit: Mapping[str, Any]
    generated_counts: Mapping[str, Any]
    manifest_content_hash: str = ""
    split_membership_hashes: Mapping[str, str] = field(default_factory=dict)
    seeds: Mapping[str, int] = field(default_factory=dict)
    schema_version: str = "1.0"
    track: str = PROXY_TRACK
    artifact_kind: str = "proxy_split_manifest"
    hash_algorithm: str = "sha256"
    salt: str = "paper2022-proxy-split-v1"

    def __post_init__(self) -> None:
        _nonempty(self.schema_version, "schema_version")
        if self.track != PROXY_TRACK:
            raise ValueError("ProxySplitManifest.track must be paper_proxy")
        if self.artifact_kind != "proxy_split_manifest":
            raise ValueError(
                "ProxySplitManifest.artifact_kind must be proxy_split_manifest"
            )
        _nonempty(self.source_lineage_id, "source_lineage_id")
        if self.hash_algorithm != "sha256":
            raise ValueError("ProxySplitManifest.hash_algorithm must be sha256")
        if self.salt != "paper2022-proxy-split-v1":
            raise ValueError(
                "ProxySplitManifest.salt must be paper2022-proxy-split-v1"
            )
        definitions = _mapping_copy(
            self.split_definitions, "split_definitions"
        )
        memberships = _mapping_copy(
            self.split_memberships, "split_memberships"
        )
        if not memberships:
            raise ValueError("split_memberships must not be empty")
        membership_hashes = _hash_mapping(
            self.split_membership_hashes, "split_membership_hashes"
        )
        unknown_membership_hashes = set(membership_hashes) - set(memberships)
        if unknown_membership_hashes:
            raise ValueError(
                "split_membership_hashes names must exist in split_memberships"
            )
        checksums = _hash_mapping(
            self.source_input_checksums, "source_input_checksums"
        )
        targets = tuple(
            _validated_target_evidence(row, index)
            for index, row in enumerate(self.target_evidence)
        )
        audit = _mapping_copy(
            self.disjointness_audit, "disjointness_audit"
        )
        if "passed" in audit and audit["passed"] is not True:
            raise ValueError("disjointness_audit.passed must be true")
        for key, result in audit.items():
            if (
                str(key).endswith(("_pass", "_disjoint", "_is_disjoint"))
                and result is not True
            ):
                raise ValueError(
                    "disjointness_audit.{0} must be true".format(key)
                )
        counts = _mapping_copy(self.generated_counts, "generated_counts")
        _validate_nonnegative_counts(counts, "generated_counts")
        seeds = _seed_mapping(self.seeds, "seeds")
        if self.manifest_content_hash:
            _sha256(self.manifest_content_hash, "manifest_content_hash")
        object.__setattr__(self, "split_definitions", definitions)
        object.__setattr__(self, "split_memberships", memberships)
        object.__setattr__(
            self, "split_membership_hashes", membership_hashes
        )
        object.__setattr__(self, "source_input_checksums", checksums)
        object.__setattr__(self, "target_evidence", targets)
        object.__setattr__(self, "disjointness_audit", audit)
        object.__setattr__(self, "generated_counts", counts)
        object.__setattr__(self, "seeds", seeds)
        if not self.manifest_content_hash:
            object.__setattr__(
                self,
                "manifest_content_hash",
                _sha256_json(self._content_dict()),
            )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ProxySplitManifest":
        value = _mapping(raw, "ProxySplitManifest")
        return cls(
            source_lineage_id=str(value.get("source_lineage_id", "")),
            split_definitions=_mapping_copy(
                value.get("split_definitions", {}), "split_definitions"
            ),
            split_memberships=_mapping_copy(
                value.get("split_memberships", {}), "split_memberships"
            ),
            source_input_checksums=_hash_mapping(
                value.get(
                    "source_input_checksums",
                    value.get("input_hashes", {}),
                ),
                "source_input_checksums",
            ),
            target_evidence=tuple(value.get("target_evidence", ())),
            disjointness_audit=_mapping_copy(
                value.get("disjointness_audit", {}), "disjointness_audit"
            ),
            generated_counts=_mapping_copy(
                value.get("generated_counts", {}), "generated_counts"
            ),
            manifest_content_hash=str(
                value.get("manifest_content_hash", "")
            ),
            split_membership_hashes=_hash_mapping(
                value.get("split_membership_hashes", {}),
                "split_membership_hashes",
            ),
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            schema_version=str(value.get("schema_version", "1.0")),
            track=str(value.get("track", PROXY_TRACK)),
            artifact_kind=str(
                value.get("artifact_kind", "proxy_split_manifest")
            ),
            hash_algorithm=str(value.get("hash_algorithm", "sha256")),
            salt=str(value.get("salt", "paper2022-proxy-split-v1")),
        )

    @property
    def split_id(self) -> str:
        return self.manifest_content_hash

    def _content_dict(self) -> Dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "source_lineage_id": self.source_lineage_id,
            "hash_algorithm": self.hash_algorithm,
            "salt": self.salt,
            "split_definitions": _json_copy(self.split_definitions),
            "split_memberships": _json_copy(self.split_memberships),
            "split_membership_hashes": dict(
                sorted(self.split_membership_hashes.items())
            ),
            "source_input_checksums": dict(
                sorted(self.source_input_checksums.items())
            ),
            "target_evidence": _json_copy(self.target_evidence),
            "disjointness_audit": _json_copy(self.disjointness_audit),
            "generated_counts": _json_copy(self.generated_counts),
        }
        if self.seeds:
            result["seeds"] = dict(sorted(self.seeds.items()))
        return result

    def to_dict(self) -> Dict[str, Any]:
        return {
            **self._content_dict(),
            "manifest_content_hash": self.manifest_content_hash,
        }


@dataclass(frozen=True)
class Proxy2022Config:
    """Complete proxy inference contract with repository-chosen defaults."""

    schema_version: str = "1.0"
    profile: str = PROXY_PROFILE
    track: str = PROXY_TRACK
    artifact_kind: str = "proxy2022_config"
    workflow: str = "proxy_mechanism_inference"
    provenance: str = PROXY_PROVENANCE
    evidence_mode: str = "repository_only"
    claim_class: str = "proxy_exploration"
    role: str = "calibration"
    estimator: str = "compatibility_smc"
    lineage_id: str = "proxy2022_config"
    assumptions: Tuple[str, ...] = CANONICAL_PROXY_ASSUMPTIONS
    input_hashes: Mapping[str, str] = field(default_factory=dict)
    root_seed: int = 2022
    fit_fraction: float = 0.75
    time_bin_minutes: int = 60
    stage1: Stage1Settings = field(default_factory=Stage1Settings)
    smc: SMCSettings = field(default_factory=SMCSettings)
    identifiability: IdentifiabilitySettings = field(
        default_factory=IdentifiabilitySettings
    )
    predictive: PredictiveSettings = field(default_factory=PredictiveSettings)
    sensitivity: SensitivitySettings = field(
        default_factory=SensitivitySettings
    )
    follower_bootstrap: FollowerBootstrapSettings = field(
        default_factory=FollowerBootstrapSettings
    )
    mechanism_space: Mapping[str, Sequence[str]] = field(
        default_factory=lambda: dict(MECHANISM_ENUMERATIONS)
    )
    target_mechanisms: Tuple[str, ...] = REPOSITORY_ONLY_TARGET_MECHANISMS
    parameter_bounds: Mapping[str, Sequence[float]] = field(
        default_factory=dict
    )
    targets: Tuple[ProxyEvidence, ...] = ()
    split_manifest: Optional[ProxySplitManifest] = None
    seeds: Mapping[str, int] = field(default_factory=dict)
    raw_config: Mapping[str, Any] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        _nonempty(self.schema_version, "schema_version")
        if self.profile != PROXY_PROFILE:
            raise ValueError("Proxy2022Config.profile must be paper_proxy")
        _validate_proxy_envelope(
            track=self.track,
            provenance=self.provenance,
            artifact_kind=self.artifact_kind,
            lineage_id=self.lineage_id,
            role=self.role,
            estimator=self.estimator,
            claim_class=self.claim_class,
            assumptions=self.assumptions,
            input_hashes=self.input_hashes,
            seeds=self.seeds,
        )
        if self.evidence_mode not in PROXY_EVIDENCE_MODES:
            raise ValueError(
                "evidence_mode must be one of {0}".format(
                    ", ".join(PROXY_EVIDENCE_MODES)
                )
            )
        expected_claim = EVIDENCE_MODE_CLAIM_CLASS[self.evidence_mode]
        if self.claim_class != expected_claim:
            raise ValueError(
                "{0} evidence requires claim_class={1}".format(
                    self.evidence_mode, expected_claim
                )
            )
        _seed(self.root_seed, "root_seed")
        _fraction_open(self.fit_fraction, "fit_fraction")
        _positive_int(self.time_bin_minutes, "time_bin_minutes")

        object.__setattr__(
            self, "stage1", Stage1Settings.from_raw(self.stage1)
        )
        object.__setattr__(self, "smc", SMCSettings.from_raw(self.smc))
        object.__setattr__(
            self,
            "identifiability",
            IdentifiabilitySettings.from_raw(self.identifiability),
        )
        object.__setattr__(
            self,
            "predictive",
            PredictiveSettings.from_raw(self.predictive),
        )
        object.__setattr__(
            self,
            "sensitivity",
            SensitivitySettings.from_raw(self.sensitivity),
        )
        object.__setattr__(
            self,
            "follower_bootstrap",
            FollowerBootstrapSettings.from_raw(self.follower_bootstrap),
        )
        mechanism_space = _validate_mechanism_space(self.mechanism_space)
        target_mechanisms = _string_tuple(
            self.target_mechanisms, "target_mechanisms"
        )
        if len(set(target_mechanisms)) != len(target_mechanisms):
            raise ValueError("target_mechanisms must not contain duplicates")
        unknown_targets = sorted(
            set(target_mechanisms) - set(MECHANISM_ENUMERATIONS)
        )
        if unknown_targets:
            raise ValueError(
                "unknown target mechanisms: {0}".format(
                    ", ".join(unknown_targets)
                )
            )
        allowed_targets = (
            set(REPOSITORY_ONLY_TARGET_MECHANISMS)
            if self.evidence_mode == "repository_only"
            else set(MECHANISM_ENUMERATIONS)
        )
        disallowed_targets = sorted(set(target_mechanisms) - allowed_targets)
        if disallowed_targets:
            raise ValueError(
                "{0} evidence cannot target mechanisms: {1}".format(
                    self.evidence_mode, ", ".join(disallowed_targets)
                )
            )
        bounds = _validate_bounds(self.parameter_bounds)
        targets = tuple(self.targets)
        if any(not isinstance(item, ProxyEvidence) for item in targets):
            raise TypeError("targets must contain ProxyEvidence instances")
        for item in targets:
            if item.track != self.track:
                raise ValueError("target evidence track does not match config")
            if self.evidence_mode == "repository_only":
                if item.claim_class != "proxy_exploration":
                    raise ValueError(
                        "repository_only mode cannot consume "
                        "target-conditioned evidence"
                    )
                if _looks_like_paper_target(item.artifact_kind):
                    raise ValueError(
                        "repository_only mode cannot consume paper targets"
                    )
        if self.split_manifest is not None and not isinstance(
            self.split_manifest, ProxySplitManifest
        ):
            raise TypeError("split_manifest must be a ProxySplitManifest")
        assumptions = _string_tuple(self.assumptions, "assumptions")
        for required in CANONICAL_PROXY_ASSUMPTIONS:
            if required not in assumptions:
                raise ValueError(
                    "Proxy2022Config assumptions must record {0}".format(
                        required
                    )
                )
        seeds = dict(_seed_mapping(self.seeds, "seeds"))
        root_recorded = seeds.get("root")
        if root_recorded is not None and root_recorded != self.root_seed:
            raise ValueError("seeds.root must match root_seed")
        seeds.setdefault("root", self.root_seed)
        object.__setattr__(self, "mechanism_space", mechanism_space)
        object.__setattr__(self, "target_mechanisms", target_mechanisms)
        object.__setattr__(self, "parameter_bounds", bounds)
        object.__setattr__(self, "targets", targets)
        object.__setattr__(self, "assumptions", assumptions)
        object.__setattr__(self, "input_hashes", _hash_mapping(
            self.input_hashes, "input_hashes"
        ))
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(
            self,
            "raw_config",
            _mapping_copy(self.raw_config, "raw_config"),
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Proxy2022Config":
        """Parse canonical fields plus documented orchestration aliases.

        Accepted aliases are ``bounds`` for ``parameter_bounds``,
        ``evidence`` for ``targets`` and ``mechanisms`` for
        ``mechanism_space``.  Stage-one also accepts
        ``candidate_count``/``runs_per_candidate``.
        """

        value = _mapping(raw, "Proxy2022Config")
        evidence_mode = str(value.get("evidence_mode", "repository_only"))
        expected_claim = EVIDENCE_MODE_CLAIM_CLASS.get(evidence_mode)
        claim_class = str(
            value.get(
                "claim_class",
                expected_claim if expected_claim is not None else "",
            )
        )
        raw_targets = value.get("targets", value.get("evidence", ()))
        if not isinstance(raw_targets, Sequence) or isinstance(
            raw_targets, (str, bytes)
        ):
            raise TypeError("targets must be a sequence")
        targets = tuple(
            item
            if isinstance(item, ProxyEvidence)
            else ProxyEvidence.from_dict(item)
            for item in raw_targets
        )
        split_raw = value.get("split_manifest")
        split_manifest = (
            None
            if split_raw is None
            else (
                split_raw
                if isinstance(split_raw, ProxySplitManifest)
                else ProxySplitManifest.from_dict(split_raw)
            )
        )
        assumptions_raw = value.get(
            "assumptions", CANONICAL_PROXY_ASSUMPTIONS
        )
        root_seed = value.get(
            "root_seed",
            _mapping(value.get("seeds", {}), "seeds").get("root", 2022),
        )
        split_settings = _mapping(value.get("split", {}), "split")
        preprocessing = _mapping(
            value.get("preprocessing", {}), "preprocessing"
        )
        follower_scenarios = _mapping(
            value.get("follower_scenarios", {}), "follower_scenarios"
        )
        inverse_follower = _mapping(
            follower_scenarios.get("paper_figure_inverse", {}),
            "follower_scenarios.paper_figure_inverse",
        )
        default_targets = (
            REPOSITORY_ONLY_TARGET_MECHANISMS
            if evidence_mode == "repository_only"
            else tuple(MECHANISM_ENUMERATIONS)
        )
        return cls(
            schema_version=str(value.get("schema_version", "1.0")),
            profile=str(value.get("profile", PROXY_PROFILE)),
            track=str(value.get("track", PROXY_TRACK)),
            artifact_kind=str(
                value.get("artifact_kind", "proxy2022_config")
            ),
            workflow=str(
                value.get("workflow", "proxy_mechanism_inference")
            ),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            evidence_mode=evidence_mode,
            claim_class=claim_class,
            role=str(value.get("role", "calibration")),
            estimator=str(value.get("estimator", "compatibility_smc")),
            lineage_id=str(value.get("lineage_id", "proxy2022_config")),
            assumptions=_string_tuple(assumptions_raw, "assumptions"),
            input_hashes=_hash_mapping(
                value.get(
                    "input_hashes",
                    value.get("source_input_checksums", {}),
                ),
                "input_hashes",
            ),
            root_seed=root_seed,
            fit_fraction=value.get(
                "fit_fraction",
                split_settings.get("main_case_fit_fraction", 0.75),
            ),
            time_bin_minutes=value.get(
                "time_bin_minutes",
                preprocessing.get("time_bin_minutes", 60),
            ),
            stage1=Stage1Settings.from_raw(value.get("stage1")),
            smc=SMCSettings.from_raw(
                value.get("smc", value.get("smc_abc"))
            ),
            identifiability=IdentifiabilitySettings.from_raw(
                value.get("identifiability")
            ),
            predictive=PredictiveSettings.from_raw(
                value.get("predictive", value.get("predictive_checks"))
            ),
            sensitivity=SensitivitySettings.from_raw(
                value.get("sensitivity")
            ),
            follower_bootstrap=FollowerBootstrapSettings.from_raw(
                value.get(
                    "follower_bootstrap",
                    {
                        "repetitions": inverse_follower.get(
                            "bootstrap_repetitions", 2000
                        ),
                        "confidence": inverse_follower.get(
                            "confidence", 0.95
                        ),
                    },
                )
            ),
            mechanism_space=value.get(
                "mechanism_space",
                value.get("mechanisms", MECHANISM_ENUMERATIONS),
            ),
            target_mechanisms=tuple(
                value.get(
                    "target_mechanisms", default_targets
                )
            ),
            parameter_bounds=value.get(
                "parameter_bounds", value.get("bounds", {})
            ),
            targets=targets,
            split_manifest=split_manifest,
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            raw_config=value,
        )

    @property
    def bootstrap_repetitions(self) -> int:
        return self.follower_bootstrap.repetitions

    @property
    def bootstrap_confidence(self) -> float:
        return self.follower_bootstrap.confidence

    def to_dict(self) -> Dict[str, Any]:
        result = _mapping_copy(self.raw_config, "raw_config")
        result.update({
            "schema_version": self.schema_version,
            "profile": self.profile,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "workflow": self.workflow,
            "provenance": self.provenance,
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "role": self.role,
            "estimator": self.estimator,
            "lineage_id": self.lineage_id,
            "assumptions": list(self.assumptions),
            "input_hashes": dict(self.input_hashes),
            "root_seed": self.root_seed,
            "fit_fraction": self.fit_fraction,
            "time_bin_minutes": self.time_bin_minutes,
            "stage1": self.stage1.to_dict(),
            "smc_abc": self.smc.to_dict(),
            "identifiability": self.identifiability.to_dict(),
            "predictive_checks": {
                "independent_seed_sets": self.predictive.run_sets,
            },
            "sensitivity": self.sensitivity.to_dict(),
            "follower_bootstrap": self.follower_bootstrap.to_dict(),
            "mechanisms": {
                name: list(values)
                for name, values in self.mechanism_space.items()
            },
            "target_mechanisms": list(self.target_mechanisms),
            "parameter_bounds": {
                name: list(bounds)
                for name, bounds in self.parameter_bounds.items()
            },
            "targets": [item.to_dict() for item in self.targets],
            "seeds": dict(self.seeds),
        })
        if self.split_manifest is not None:
            result["split_manifest"] = self.split_manifest.to_dict()
        return result


@dataclass(frozen=True)
class CompatibilityParticle:
    """One weighted particle retained by compatibility inference."""

    parameters: Mapping[str, float]
    weight: float
    distance: float
    population: int
    particle_id: str = ""
    seed: Optional[int] = None

    def __post_init__(self) -> None:
        parameters = _numeric_mapping(self.parameters, "parameters")
        for name, raw_value in parameters.items():
            if _is_probability_parameter(name) and not 0.0 <= raw_value <= 1.0:
                raise ValueError(
                    "parameters.{0} must be in [0, 1]".format(name)
                )
        weight = _finite_number(self.weight, "weight")
        if not 0.0 <= weight <= 1.0:
            raise ValueError("weight must be in [0, 1]")
        distance = _finite_number(self.distance, "distance")
        if distance < 0.0:
            raise ValueError("distance must be non-negative")
        _nonnegative_int(self.population, "population")
        if self.particle_id:
            _nonempty(self.particle_id, "particle_id")
        if self.seed is not None:
            _seed(self.seed, "seed")
        object.__setattr__(self, "parameters", parameters)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CompatibilityParticle":
        value = _mapping(raw, "CompatibilityParticle")
        return cls(
            parameters=_mapping_copy(
                value.get("parameters", {}), "parameters"
            ),
            weight=value.get("weight"),
            distance=value.get("distance"),
            population=value.get("population"),
            particle_id=str(value.get("particle_id", "")),
            seed=value.get("seed"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "particle_id": self.particle_id,
            "parameters": dict(self.parameters),
            "weight": self.weight,
            "distance": self.distance,
            "population": self.population,
            "seed": self.seed,
        }


@dataclass(frozen=True)
class IdentifiabilityReport:
    """Explicit report that prevents weak proxy estimates from being frozen."""

    overall_status: str
    parameters: Mapping[str, Mapping[str, Any]]
    ridge_pairs: Tuple[Tuple[str, str], ...] = ()
    claim_class: str = "proxy_exploration"
    reasons: Tuple[str, ...] = ()
    evidence_mode: str = "repository_only"
    lineage_id: str = "proxy_identifiability"
    estimator: str = "compatibility_identifiability_diagnostics"
    assumptions: Tuple[str, ...] = ()
    uncertainty: Mapping[str, Any] = field(default_factory=dict)
    input_hashes: Mapping[str, str] = field(default_factory=dict)
    split_id: str = ""
    seeds: Mapping[str, int] = field(default_factory=dict)
    role: str = "calibration"
    artifact_kind: str = "proxy_identifiability_report"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        if self.overall_status not in PROXY_IDENTIFIABILITY_STATUSES:
            raise ValueError(
                "overall_status must be one of {0}".format(
                    ", ".join(PROXY_IDENTIFIABILITY_STATUSES)
                )
            )
        if self.evidence_mode not in PROXY_EVIDENCE_MODES:
            raise ValueError("invalid identifiability evidence_mode")
        if (
            self.claim_class
            != EVIDENCE_MODE_CLAIM_CLASS[self.evidence_mode]
        ):
            raise ValueError(
                "identifiability claim_class does not match evidence_mode"
            )
        _validate_proxy_envelope(
            track=self.track,
            provenance=self.provenance,
            artifact_kind=self.artifact_kind,
            lineage_id=self.lineage_id,
            role=self.role,
            estimator=self.estimator,
            claim_class=self.claim_class,
            assumptions=self.assumptions,
            input_hashes=self.input_hashes,
            seeds=self.seeds,
        )
        parameter_rows_raw = _mapping(self.parameters, "parameters")
        parameter_rows = {}
        for name, diagnostics in parameter_rows_raw.items():
            _nonempty(str(name), "parameters key")
            parameter_rows[str(name)] = _mapping_copy(
                diagnostics, "parameters.{0}".format(name)
            )
        ridge_pairs = []
        for index, pair in enumerate(self.ridge_pairs):
            if (
                not isinstance(pair, Sequence)
                or isinstance(pair, (str, bytes))
                or len(pair) != 2
            ):
                raise ValueError(
                    "ridge_pairs[{0}] must contain two parameter names".format(
                        index
                    )
                )
            left, right = str(pair[0]), str(pair[1])
            _nonempty(left, "ridge_pairs left")
            _nonempty(right, "ridge_pairs right")
            if left == right:
                raise ValueError("ridge pair members must be distinct")
            ridge_pairs.append((left, right))
        reasons = _string_tuple(self.reasons, "reasons")
        if self.overall_status == "non_identifiable" and not reasons:
            raise ValueError(
                "non_identifiable reports require at least one reason"
            )
        _validate_uncertainty(self.uncertainty, None)
        object.__setattr__(self, "parameters", parameter_rows)
        object.__setattr__(self, "ridge_pairs", tuple(ridge_pairs))
        object.__setattr__(self, "reasons", reasons)

    @property
    def status(self) -> str:
        return self.overall_status

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "IdentifiabilityReport":
        value = _mapping(raw, "IdentifiabilityReport")
        status = str(
            value.get(
                "overall_status",
                value.get("status", "non_identifiable"),
            )
        )
        parameters_raw = _mapping(
            value.get("parameters", {}), "parameters"
        )
        parameters = {}
        for name, diagnostics in parameters_raw.items():
            parameters[str(name)] = (
                {"reason": diagnostics}
                if isinstance(diagnostics, str)
                else _mapping_copy(
                    diagnostics, "parameters.{0}".format(name)
                )
            )
        return cls(
            overall_status=status,
            parameters=parameters,
            ridge_pairs=tuple(
                tuple(pair) for pair in value.get("ridge_pairs", ())
            ),
            claim_class=str(value.get("claim_class", "proxy_exploration")),
            reasons=_string_tuple(value.get("reasons", ()), "reasons"),
            evidence_mode=str(
                value.get(
                    "evidence_mode", "repository_only"
                )
            ),
            lineage_id=str(
                value.get("lineage_id", "proxy_identifiability")
            ),
            estimator=str(
                value.get(
                    "estimator",
                    "compatibility_identifiability_diagnostics",
                )
            ),
            assumptions=_string_tuple(
                value.get("assumptions", ()), "assumptions"
            ),
            uncertainty=_mapping_copy(
                value.get("uncertainty", {}), "uncertainty"
            ),
            input_hashes=_hash_mapping(
                value.get("input_hashes", {}), "input_hashes"
            ),
            split_id=str(value.get("split_id", "")),
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            role=str(value.get("role", "calibration")),
            artifact_kind=str(
                value.get(
                    "artifact_kind", "proxy_identifiability_report"
                )
            ),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            track=str(value.get("track", PROXY_TRACK)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "status": self.overall_status,
            "parameters": _json_copy(self.parameters),
            "ridge_pairs": [list(pair) for pair in self.ridge_pairs],
            "claim_class": self.claim_class,
            "reasons": list(self.reasons),
            "evidence_mode": self.evidence_mode,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "provenance": self.provenance,
            "lineage_id": self.lineage_id,
            "role": self.role,
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "uncertainty": _json_copy(self.uncertainty),
            "input_hashes": dict(self.input_hashes),
            "split_id": self.split_id,
            "seeds": dict(self.seeds),
        }


@dataclass(frozen=True)
class FrozenProxyEstimate:
    """Hash-addressed estimate eligible only after identifiability gates."""

    parameter_values: Mapping[str, float]
    intervals_90: Mapping[str, Sequence[float]]
    evidence_mode: str
    claim_class: str
    lineage: Mapping[str, Any]
    source_hashes: Tuple[str, ...]
    estimate_hash: str = ""
    estimator: str = "compatibility_smc"
    assumptions: Tuple[str, ...] = ()
    split_id: str = ""
    seeds: Mapping[str, int] = field(default_factory=dict)
    role: str = "calibration"
    artifact_kind: str = "frozen_proxy_estimate"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        if self.evidence_mode not in PROXY_EVIDENCE_MODES:
            raise ValueError("invalid FrozenProxyEstimate evidence_mode")
        if (
            self.claim_class
            != EVIDENCE_MODE_CLAIM_CLASS[self.evidence_mode]
        ):
            raise ValueError(
                "FrozenProxyEstimate claim_class does not match evidence_mode"
            )
        lineage = _mapping_copy(self.lineage, "lineage")
        lineage_id = str(
            lineage.get("lineage_id", lineage.get("id", "proxy_estimate"))
        )
        _validate_proxy_envelope(
            track=self.track,
            provenance=self.provenance,
            artifact_kind=self.artifact_kind,
            lineage_id=lineage_id,
            role=self.role,
            estimator=self.estimator,
            claim_class=self.claim_class,
            assumptions=self.assumptions,
            input_hashes={},
            seeds=self.seeds,
        )
        parameters = _numeric_mapping(
            self.parameter_values, "parameter_values"
        )
        intervals_raw = _mapping(self.intervals_90, "intervals_90")
        if set(intervals_raw) != set(parameters):
            raise ValueError(
                "intervals_90 must contain exactly the parameter value keys"
            )
        intervals = {}
        for name, interval in intervals_raw.items():
            lower, upper = _interval(
                interval, "intervals_90.{0}".format(name)
            )
            point = parameters[name]
            if not lower <= point <= upper:
                raise ValueError(
                    "parameter value must lie inside its 90% interval"
                )
            if _is_probability_parameter(name) and not (
                0.0 <= lower <= upper <= 1.0
            ):
                raise ValueError(
                    "probability parameter intervals must lie in [0, 1]"
                )
            intervals[name] = (lower, upper)
        hashes = tuple(self.source_hashes)
        for index, digest in enumerate(hashes):
            _sha256(digest, "source_hashes[{0}]".format(index))
        if len(set(hashes)) != len(hashes):
            raise ValueError("source_hashes must not contain duplicates")
        if self.estimate_hash:
            _sha256(self.estimate_hash, "estimate_hash")
        object.__setattr__(self, "parameter_values", parameters)
        object.__setattr__(self, "intervals_90", intervals)
        object.__setattr__(self, "lineage", lineage)
        object.__setattr__(self, "source_hashes", hashes)
        if not self.estimate_hash:
            object.__setattr__(
                self,
                "estimate_hash",
                _sha256_json(self._content_dict()),
            )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "FrozenProxyEstimate":
        value = _mapping(raw, "FrozenProxyEstimate")
        return cls(
            parameter_values=_mapping_copy(
                value.get("parameter_values", value.get("values", {})),
                "parameter_values",
            ),
            intervals_90=_mapping_copy(
                value.get("intervals_90", value.get("intervals", {})),
                "intervals_90",
            ),
            evidence_mode=str(value.get("evidence_mode", "")),
            claim_class=str(value.get("claim_class", "")),
            lineage=_mapping_copy(value.get("lineage", {}), "lineage"),
            source_hashes=tuple(value.get("source_hashes", ())),
            estimate_hash=str(value.get("estimate_hash", "")),
            estimator=str(value.get("estimator", "compatibility_smc")),
            assumptions=_string_tuple(
                value.get("assumptions", ()), "assumptions"
            ),
            split_id=str(value.get("split_id", "")),
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            role=str(value.get("role", "calibration")),
            artifact_kind=str(
                value.get("artifact_kind", "frozen_proxy_estimate")
            ),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            track=str(value.get("track", PROXY_TRACK)),
        )

    def _content_dict(self) -> Dict[str, Any]:
        return {
            "parameter_values": dict(sorted(self.parameter_values.items())),
            "intervals_90": {
                name: list(self.intervals_90[name])
                for name in sorted(self.intervals_90)
            },
            "evidence_mode": self.evidence_mode,
            "claim_class": self.claim_class,
            "lineage": _json_copy(self.lineage),
            "source_hashes": list(self.source_hashes),
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "split_id": self.split_id,
            "seeds": dict(sorted(self.seeds.items())),
            "role": self.role,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "provenance": self.provenance,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {**self._content_dict(), "estimate_hash": self.estimate_hash}


@dataclass(frozen=True)
class ProxyDatasetEnvelope:
    """Generic result envelope distinct from ``data.ProxyDatasetArtifact``."""

    status: str
    lineage_id: str
    sanitized_corpus_summaries: Mapping[str, Any]
    fnn_priors: Mapping[str, Any]
    split_manifest: Optional[ProxySplitManifest]
    input_checksums: Mapping[str, str]
    blockers: Tuple[str, ...] = ()
    claim_class: str = "proxy_exploration"
    estimator: str = "prepare_proxy_dataset"
    assumptions: Tuple[str, ...] = ()
    uncertainty: Mapping[str, Any] = field(default_factory=dict)
    seeds: Mapping[str, int] = field(default_factory=dict)
    role: str = "calibration"
    artifact_hash: str = ""
    schema_version: str = "1.0"
    artifact_kind: str = "proxy_dataset"
    provenance: str = PROXY_PROVENANCE
    track: str = PROXY_TRACK

    def __post_init__(self) -> None:
        if self.status not in PROXY_RESULT_STATUSES:
            raise ValueError("ProxyDatasetEnvelope status must be ready or blocked")
        _nonempty(self.schema_version, "schema_version")
        _validate_proxy_envelope(
            track=self.track,
            provenance=self.provenance,
            artifact_kind=self.artifact_kind,
            lineage_id=self.lineage_id,
            role=self.role,
            estimator=self.estimator,
            claim_class=self.claim_class,
            assumptions=self.assumptions,
            input_hashes=self.input_checksums,
            seeds=self.seeds,
        )
        summaries = _mapping_copy(
            self.sanitized_corpus_summaries,
            "sanitized_corpus_summaries",
        )
        priors = _mapping_copy(self.fnn_priors, "fnn_priors")
        _reject_raw_identifier_fields(summaries)
        _reject_raw_identifier_fields(priors)
        blockers = _string_tuple(self.blockers, "blockers")
        if self.status == "ready":
            if blockers:
                raise ValueError("ready proxy dataset cannot contain blockers")
            if self.split_manifest is None:
                raise ValueError(
                    "ready proxy dataset requires a split_manifest"
                )
        elif not blockers:
            raise ValueError("blocked proxy dataset requires blockers")
        if self.split_manifest is not None and not isinstance(
            self.split_manifest, ProxySplitManifest
        ):
            raise TypeError(
                "split_manifest must be a ProxySplitManifest or None"
            )
        _validate_uncertainty(self.uncertainty, None)
        if self.artifact_hash:
            _sha256(self.artifact_hash, "artifact_hash")
        object.__setattr__(
            self, "sanitized_corpus_summaries", summaries
        )
        object.__setattr__(self, "fnn_priors", priors)
        object.__setattr__(self, "blockers", blockers)
        if not self.artifact_hash:
            object.__setattr__(
                self,
                "artifact_hash",
                _sha256_json(self._content_dict()),
            )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ProxyDatasetEnvelope":
        value = _mapping(raw, "ProxyDatasetEnvelope")
        split_raw = value.get(
            "split_manifest", value.get("split")
        )
        split = (
            None
            if split_raw is None
            else (
                split_raw
                if isinstance(split_raw, ProxySplitManifest)
                else ProxySplitManifest.from_dict(split_raw)
            )
        )
        return cls(
            status=str(value.get("status", "blocked")),
            lineage_id=str(value.get("lineage_id", "proxy_dataset")),
            sanitized_corpus_summaries=_mapping_copy(
                value.get(
                    "sanitized_corpus_summaries",
                    value.get("corpus_summaries", {}),
                ),
                "sanitized_corpus_summaries",
            ),
            fnn_priors=_mapping_copy(
                value.get("fnn_priors", value.get("priors", {})),
                "fnn_priors",
            ),
            split_manifest=split,
            input_checksums=_hash_mapping(
                value.get(
                    "input_checksums",
                    value.get("source_input_checksums", {}),
                ),
                "input_checksums",
            ),
            blockers=_string_tuple(value.get("blockers", ()), "blockers"),
            claim_class=str(value.get("claim_class", "proxy_exploration")),
            estimator=str(value.get("estimator", "prepare_proxy_dataset")),
            assumptions=_string_tuple(
                value.get("assumptions", ()), "assumptions"
            ),
            uncertainty=_mapping_copy(
                value.get("uncertainty", {}), "uncertainty"
            ),
            seeds=_seed_mapping(value.get("seeds", {}), "seeds"),
            role=str(value.get("role", "calibration")),
            artifact_hash=str(value.get("artifact_hash", "")),
            schema_version=str(value.get("schema_version", "1.0")),
            artifact_kind=str(value.get("artifact_kind", "proxy_dataset")),
            provenance=str(value.get("provenance", PROXY_PROVENANCE)),
            track=str(value.get("track", PROXY_TRACK)),
        )

    def _content_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "lineage_id": self.lineage_id,
            "sanitized_corpus_summaries": _json_copy(
                self.sanitized_corpus_summaries
            ),
            "fnn_priors": _json_copy(self.fnn_priors),
            "split_manifest": (
                None
                if self.split_manifest is None
                else self.split_manifest.to_dict()
            ),
            "input_checksums": dict(sorted(self.input_checksums.items())),
            "blockers": list(self.blockers),
            "claim_class": self.claim_class,
            "estimator": self.estimator,
            "assumptions": list(self.assumptions),
            "uncertainty": _json_copy(self.uncertainty),
            "seeds": dict(sorted(self.seeds.items())),
            "role": self.role,
            "schema_version": self.schema_version,
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "provenance": self.provenance,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {**self._content_dict(), "artifact_hash": self.artifact_hash}


def _validate_proxy_envelope(
    *,
    track: str,
    provenance: str,
    artifact_kind: str,
    lineage_id: str,
    role: str,
    estimator: str,
    claim_class: str,
    assumptions: Sequence[str],
    input_hashes: Mapping[str, str],
    seeds: Mapping[str, int],
) -> None:
    if track != PROXY_TRACK:
        raise ValueError("proxy artifacts must set track=paper_proxy")
    if provenance != PROXY_PROVENANCE:
        raise ValueError(
            "proxy artifacts must set provenance=proxy_estimated"
        )
    _nonempty(artifact_kind, "artifact_kind")
    _nonempty(lineage_id, "lineage_id")
    if role not in PROXY_ROLES:
        raise ValueError(
            "role must be one of {0}".format(", ".join(PROXY_ROLES))
        )
    _nonempty(estimator, "estimator")
    if claim_class not in PROXY_CLAIM_CLASSES:
        raise ValueError(
            "claim_class must be one of {0}".format(
                ", ".join(PROXY_CLAIM_CLASSES)
            )
        )
    _string_tuple(assumptions, "assumptions")
    _hash_mapping(input_hashes, "input_hashes")
    _seed_mapping(seeds, "seeds")


def _validate_mechanism_space(
    raw: Mapping[str, Sequence[str]]
) -> Dict[str, Tuple[str, ...]]:
    value = _mapping(raw, "mechanism_space")
    unknown_keys = sorted(set(value) - set(MECHANISM_ENUMERATIONS))
    if unknown_keys:
        raise ValueError(
            "unknown mechanism-space keys: {0}".format(
                ", ".join(unknown_keys)
            )
        )
    result = {}
    for name, allowed in MECHANISM_ENUMERATIONS.items():
        choices = _string_tuple(value.get(name, allowed), "mechanism_space." + name)
        if not choices:
            raise ValueError(
                "mechanism_space.{0} must not be empty".format(name)
            )
        if len(set(choices)) != len(choices):
            raise ValueError(
                "mechanism_space.{0} must not contain duplicates".format(name)
            )
        invalid = sorted(set(choices) - set(allowed))
        if invalid:
            raise ValueError(
                "mechanism_space.{0} contains invalid values: {1}".format(
                    name, ", ".join(invalid)
                )
            )
        result[name] = choices
    return result


def _validate_bounds(
    raw: Mapping[str, Sequence[float]]
) -> Dict[str, Tuple[float, float]]:
    value = _mapping(raw, "parameter_bounds")
    bounds = {}
    for name, interval in value.items():
        parameter_name = str(name)
        _nonempty(parameter_name, "parameter_bounds key")
        lower, upper = _interval(
            interval, "parameter_bounds.{0}".format(parameter_name)
        )
        if lower >= upper:
            raise ValueError(
                "parameter_bounds.{0} lower bound must be below upper".format(
                    parameter_name
                )
            )
        if _is_probability_parameter(parameter_name) and not (
            0.0 <= lower < upper <= 1.0
        ):
            raise ValueError(
                "probability parameter bounds must lie in [0, 1]"
            )
        bounds[parameter_name] = (lower, upper)
    return bounds


def _validated_target_evidence(
    raw: Mapping[str, Any], index: int
) -> Dict[str, Any]:
    value = _mapping_copy(
        raw, "target_evidence[{0}]".format(index)
    )
    evidence_id = value.get("evidence_id", value.get("id"))
    content_hash = value.get("content_hash", value.get("sha256"))
    lineage_id = value.get("lineage_id")
    role = value.get("role", value.get("usage_role"))
    _nonempty(str(evidence_id or ""), "target_evidence.evidence_id")
    _sha256(content_hash, "target_evidence.content_hash")
    _nonempty(str(lineage_id or ""), "target_evidence.lineage_id")
    if role not in PROXY_ROLES:
        raise ValueError(
            "target_evidence.role must be one of {0}".format(
                ", ".join(PROXY_ROLES)
            )
        )
    value["evidence_id"] = str(evidence_id)
    value["content_hash"] = str(content_hash)
    value["lineage_id"] = str(lineage_id)
    value["role"] = str(role)
    return value


def _looks_like_paper_target(artifact_kind: str) -> bool:
    normalized = artifact_kind.lower()
    return any(
        token in normalized
        for token in ("paper_figure", "paper_table", "digitized", "paper_target")
    )


def _validate_uncertainty(raw: Mapping[str, Any], value: Any) -> None:
    uncertainty = _mapping_copy(raw, "uncertainty")
    if "confidence" in uncertainty:
        confidence = _finite_number(
            uncertainty["confidence"], "uncertainty.confidence"
        )
        if not 0.0 < confidence < 1.0:
            raise ValueError("uncertainty.confidence must be in (0, 1)")
    if "standard_deviation" in uncertainty:
        sd = _finite_number(
            uncertainty["standard_deviation"],
            "uncertainty.standard_deviation",
        )
        if sd < 0.0:
            raise ValueError(
                "uncertainty.standard_deviation must be non-negative"
            )
    if "lower" in uncertainty or "upper" in uncertainty:
        if "lower" not in uncertainty or "upper" not in uncertainty:
            raise ValueError(
                "uncertainty lower and upper must be recorded together"
            )
        lower = _finite_number(uncertainty["lower"], "uncertainty.lower")
        upper = _finite_number(uncertainty["upper"], "uncertainty.upper")
        if lower > upper:
            raise ValueError("uncertainty.lower must not exceed upper")
        if isinstance(value, Real) and not isinstance(value, bool):
            point = _finite_number(value, "value")
            if not lower <= point <= upper:
                raise ValueError(
                    "numeric evidence value must lie inside uncertainty bounds"
                )


def _reject_raw_identifier_fields(value: Any, path: str = "") -> None:
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key).lower()
            full_path = "{0}.{1}".format(path, key) if path else key
            if key in {
                "raw_id",
                "raw_user_id",
                "raw_tweet_id",
                "raw_story_id",
                "user_id",
                "tweet_id",
            }:
                raise ValueError(
                    "proxy dataset cannot contain raw identifier field {0}".format(
                        full_path
                    )
                )
            _reject_raw_identifier_fields(child, full_path)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, child in enumerate(value):
            _reject_raw_identifier_fields(
                child, "{0}[{1}]".format(path, index)
            )


def _validate_nonnegative_counts(value: Any, path: str) -> None:
    if isinstance(value, Mapping):
        for name, child in value.items():
            _validate_nonnegative_counts(
                child, "{0}.{1}".format(path, name)
            )
        return
    if value is None:
        return
    _nonnegative_int(value, path)


def _numeric_mapping(
    raw: Mapping[str, Any], field_name: str
) -> Dict[str, float]:
    value = _mapping(raw, field_name)
    if not value:
        raise ValueError("{0} must not be empty".format(field_name))
    result = {}
    for raw_name, raw_value in value.items():
        name = str(raw_name)
        _nonempty(name, field_name + " key")
        result[name] = _finite_number(
            raw_value, "{0}.{1}".format(field_name, name)
        )
    return result


def _is_probability_parameter(name: str) -> bool:
    normalized = name.lower()
    return (
        normalized.startswith("p_")
        or "probability" in normalized
        or normalized.endswith("_fraction")
        or normalized.endswith("_proportion")
    )


def _mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("{0} must be a mapping".format(field_name))
    return value


def _mapping_copy(value: Any, field_name: str) -> Dict[str, Any]:
    return dict(_json_copy(_mapping(value, field_name)))


def _jsonable(value: Any, field_name: str) -> None:
    try:
        json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise TypeError(
            "{0} must be finite JSON data: {1}".format(field_name, error)
        )


def _json_copy(value: Any) -> Any:
    _jsonable(value, "value")
    return json.loads(json.dumps(value, sort_keys=True, allow_nan=False))


def _nonempty(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("{0} must be a nonempty string".format(field_name))
    return value


def _string_tuple(value: Any, field_name: str) -> Tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise TypeError("{0} must be a sequence of strings".format(field_name))
    result = tuple(value)
    for index, item in enumerate(result):
        _nonempty(item, "{0}[{1}]".format(field_name, index))
    return result


def _finite_number(value: Any, field_name: str) -> float:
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


def _nonnegative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            "{0} must be a non-negative integer".format(field_name)
        )
    return value


def _seed(value: Any, field_name: str) -> int:
    return _nonnegative_int(value, field_name)


def _fraction_open(value: Any, field_name: str) -> float:
    numeric = _finite_number(value, field_name)
    if not 0.0 < numeric < 1.0:
        raise ValueError("{0} must be in (0, 1)".format(field_name))
    return numeric


def _fraction_closed_right(value: Any, field_name: str) -> float:
    numeric = _finite_number(value, field_name)
    if not 0.0 < numeric <= 1.0:
        raise ValueError("{0} must be in (0, 1]".format(field_name))
    return numeric


def _interval(value: Any, field_name: str) -> Tuple[float, float]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "{0} must contain a lower and upper value".format(field_name)
        )
    return (
        _finite_number(value[0], field_name + "[0]"),
        _finite_number(value[1], field_name + "[1]"),
    )


def _hash_mapping(value: Any, field_name: str) -> Dict[str, str]:
    raw = _mapping(value, field_name)
    result = {}
    for raw_name, raw_digest in raw.items():
        name = str(raw_name)
        _nonempty(name, field_name + " key")
        result[name] = _sha256(
            raw_digest, "{0}.{1}".format(field_name, name)
        )
    return result


def _seed_mapping(value: Any, field_name: str) -> Dict[str, int]:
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


def _aliased_value(
    value: Mapping[str, Any],
    canonical: str,
    alias: str,
    *,
    default: Any,
    field: str,
) -> Any:
    if canonical in value and alias in value and value[canonical] != value[alias]:
        raise ValueError(
            "{0}.{1} and alias {2} disagree".format(
                field, canonical, alias
            )
        )
    return value.get(canonical, value.get(alias, default))


# One canonical dataset wire type is defined beside the privacy-sensitive
# preprocessing code.  Re-export it here so callers do not encounter a second,
# incompatible ``ProxyDatasetArtifact`` schema.
from .data import ProxyDatasetArtifact  # noqa: E402,F401
