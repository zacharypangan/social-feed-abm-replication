"""Privacy-safe proxy-data preparation for the paper-2022 workflow.

This module deliberately keeps raw social-media identifiers at the input
boundary.  Public dataclasses serialize only aggregate statistics and local,
sequential identifiers.  Proxy artifacts are exploratory inputs for the
``paper_proxy`` track; they do not resolve evidence blockers in the literal
replication.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from numbers import Real
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from social_feed_abm.acl2017 import PropagationEdge, TreeNode, parse_tree_file


PROXY_TRACK = "paper_proxy"
PROXY_PROVENANCE = "proxy_estimated"
PROXY_DATA_SCHEMA_VERSION = "paper2022-proxy-data-v1"
PROXY_SPLIT_SCHEMA_VERSION = "paper2022-proxy-split-v1"
PROXY_SPLIT_SALT = "paper2022-proxy-split-v1"
HASH_ALGORITHM = "sha256"

POPULATION_PRIOR_TRAIN = "population_prior_train"
MAIN_CASE_FIT = "main_case_fit"
TEMPORAL_FORECAST = "temporal_forecast"
DISTRIBUTION_SHIFT = "distribution_shift"
CONDITIONAL_HOLDOUT = "conditional_holdout"
PROXY_SPLIT_NAMES = (
    POPULATION_PRIOR_TRAIN,
    MAIN_CASE_FIT,
    TEMPORAL_FORECAST,
    DISTRIBUTION_SHIFT,
    CONDITIONAL_HOLDOUT,
)

MAIN_CASE_FALSE_ROLE = "main_case_false"
MAIN_CASE_NON_FALSE_ROLE = "main_case_non_false"
CONDITIONAL_HOLDOUT_ROLE = "conditional_holdout"
SELECTED_CASE_ROLES = (
    MAIN_CASE_FALSE_ROLE,
    MAIN_CASE_NON_FALSE_ROLE,
    CONDITIONAL_HOLDOUT_ROLE,
)
MAIN_CASE_ROLES = (MAIN_CASE_FALSE_ROLE, MAIN_CASE_NON_FALSE_ROLE)

_LOCAL_CASCADE_ID = re.compile(r"^cascade_[0-9]{6}$")
_LOCAL_EVENT_ID = re.compile(r"^event_[0-9]{6}$")
_SAFE_LABEL = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class SanitizedParentCandidate:
    """One preserved candidate-parent row without raw node identifiers."""

    candidate_id: str
    row_order: int
    parent_event_id: Optional[str]
    parent_delay_minutes: Optional[float]
    is_root: bool
    is_valid: bool
    rejection_reason: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "row_order": self.row_order,
            "parent_event_id": self.parent_event_id,
            "parent_delay_minutes": self.parent_delay_minutes,
            "is_root": self.is_root,
            "is_valid": self.is_valid,
            "rejection_reason": self.rejection_reason,
        }


@dataclass(frozen=True)
class SanitizedCascadeEvent:
    """One exact-child-deduplicated event with local identifiers only."""

    event_id: str
    delay_minutes: float
    hour: int
    is_source: bool
    canonical_parent_event_id: Optional[str]
    candidate_parents: Tuple[SanitizedParentCandidate, ...]
    distinct_valid_parent_count: int
    parent_ambiguous: bool
    depth: Optional[int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "delay_minutes": self.delay_minutes,
            "hour": self.hour,
            "is_source": self.is_source,
            "canonical_parent_event_id": self.canonical_parent_event_id,
            "candidate_parents": [
                candidate.to_dict() for candidate in self.candidate_parents
            ],
            "distinct_valid_parent_count": self.distinct_valid_parent_count,
            "parent_ambiguous": self.parent_ambiguous,
            "depth": self.depth,
        }


@dataclass(frozen=True)
class ExcludedNegativeDelayEvent:
    """Sanitized record of one exact child excluded from the primary view."""

    excluded_event_id: str
    delay_minutes: float
    source_candidate: bool
    original_row_orders: Tuple[int, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "excluded_event_id": self.excluded_event_id,
            "delay_minutes": self.delay_minutes,
            "source_candidate": self.source_candidate,
            "original_row_orders": list(self.original_row_orders),
        }


@dataclass(frozen=True)
class TimeShiftSensitivity:
    """Separate all-events view after translating the minimum delay to zero."""

    applied: bool
    shift_minutes: float
    event_count: int
    summary: Mapping[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "applied": self.applied,
            "shift_minutes": self.shift_minutes,
            "event_count": self.event_count,
            "summary": _jsonable(self.summary),
        }


@dataclass(frozen=True)
class PreparedACLCascade:
    """Privacy-safe ACL cascade proxy artifact."""

    track: str
    artifact_kind: str
    schema_version: str
    provenance: str
    cascade_id: str
    canonical_parent_rule: str
    events: Tuple[SanitizedCascadeEvent, ...]
    excluded_negative_delay_events: Tuple[ExcludedNegativeDelayEvent, ...]
    accounting: Mapping[str, Any]
    summary: Mapping[str, Any]
    time_shift_sensitivity: TimeShiftSensitivity

    def __post_init__(self) -> None:
        if self.track != PROXY_TRACK:
            raise ValueError("track must be paper_proxy")
        if self.provenance != PROXY_PROVENANCE:
            raise ValueError("provenance must be proxy_estimated")
        if not _LOCAL_CASCADE_ID.fullmatch(self.cascade_id):
            raise ValueError("cascade_id must be a sequential local cascade ID")
        expected_ids = [
            "event_{0:06d}".format(index)
            for index in range(1, len(self.events) + 1)
        ]
        if [event.event_id for event in self.events] != expected_ids:
            raise ValueError("event IDs must be sequential and local")

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "schema_version": self.schema_version,
            "provenance": self.provenance,
            "cascade_id": self.cascade_id,
            "canonical_parent_rule": self.canonical_parent_rule,
            "events": [event.to_dict() for event in self.events],
            "excluded_negative_delay_events": [
                event.to_dict() for event in self.excluded_negative_delay_events
            ],
            "accounting": _jsonable(self.accounting),
            "summary": _jsonable(self.summary),
            "time_shift_sensitivity": self.time_shift_sensitivity.to_dict(),
        }
        _assert_privacy_safe_serialized(payload)
        return payload


@dataclass(frozen=True)
class FakeNewsNetAggregatePriors:
    """Aggregate-only FakeNewsNet priors; never a cascade validation target."""

    track: str
    artifact_kind: str
    schema_version: str
    provenance: str
    groups: Tuple[Mapping[str, Any], ...]
    totals: Mapping[str, Any]
    overlap_audit: Mapping[str, Any]
    source_input_checksums: Mapping[str, str]
    claim_boundary: str

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "schema_version": self.schema_version,
            "provenance": self.provenance,
            "groups": [_jsonable(group) for group in self.groups],
            "totals": _jsonable(self.totals),
            "overlap_audit": _jsonable(self.overlap_audit),
            "source_input_checksums": dict(self.source_input_checksums),
            "claim_boundary": self.claim_boundary,
        }
        _assert_privacy_safe_serialized(payload)
        return payload


@dataclass(frozen=True)
class TargetEvidenceReference:
    """Hashed target evidence assigned to calibration or evaluation."""

    evidence_id: str
    lineage_id: str
    content_hash: str
    usage_role: str
    split_name: str

    def __post_init__(self) -> None:
        _require_safe_label(self.evidence_id, "evidence_id")
        _require_safe_label(self.lineage_id, "lineage_id")
        _require_sha256(self.content_hash, "content_hash")
        if self.usage_role not in {"calibration", "evaluation"}:
            raise ValueError("usage_role must be calibration or evaluation")
        if self.split_name not in PROXY_SPLIT_NAMES:
            raise ValueError("target evidence split_name is not recognized")
        calibration_splits = {POPULATION_PRIOR_TRAIN, MAIN_CASE_FIT}
        if self.usage_role == "calibration" and self.split_name not in calibration_splits:
            raise ValueError("calibration evidence must belong to a calibration split")
        if self.usage_role == "evaluation" and self.split_name in calibration_splits:
            raise ValueError("evaluation evidence cannot belong to a calibration split")

    def to_dict(self) -> Dict[str, str]:
        return {
            "evidence_id": self.evidence_id,
            "lineage_id": self.lineage_id,
            "content_hash": self.content_hash,
            "usage_role": self.usage_role,
            "split_name": self.split_name,
        }


@dataclass(frozen=True)
class ProxyDatasetSplitManifest:
    """Hashed, privacy-safe manifest for the fixed proxy-data assignments."""

    track: str
    artifact_kind: str
    schema_version: str
    source_lineage_id: str
    hash_algorithm: str
    salt: str
    split_definitions: Mapping[str, Any]
    split_memberships: Mapping[str, Any]
    split_membership_hashes: Mapping[str, str]
    source_input_checksums: Mapping[str, str]
    target_evidence: Tuple[TargetEvidenceReference, ...]
    disjointness_audit: Mapping[str, Any]
    generated_counts: Mapping[str, Any]
    manifest_content_hash: str

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "schema_version": self.schema_version,
            "source_lineage_id": self.source_lineage_id,
            "hash_algorithm": self.hash_algorithm,
            "salt": self.salt,
            "split_definitions": _jsonable(self.split_definitions),
            "split_memberships": _jsonable(self.split_memberships),
            "split_membership_hashes": dict(self.split_membership_hashes),
            "source_input_checksums": dict(self.source_input_checksums),
            "target_evidence": [
                evidence.to_dict() for evidence in self.target_evidence
            ],
            "disjointness_audit": _jsonable(self.disjointness_audit),
            "generated_counts": _jsonable(self.generated_counts),
            "manifest_content_hash": self.manifest_content_hash,
        }
        expected_hash = _canonical_sha256(
            {key: value for key, value in payload.items() if key != "manifest_content_hash"}
        )
        if expected_hash != self.manifest_content_hash:
            raise ValueError("manifest_content_hash does not match manifest contents")
        _assert_privacy_safe_serialized(payload)
        return payload


@dataclass(frozen=True)
class ProxyDatasetArtifact:
    """Complete privacy-safe proxy input artifact for downstream workflows."""

    track: str
    artifact_kind: str
    schema_version: str
    provenance: str
    source_lineage_id: str
    source_input_checksums: Mapping[str, str]
    acl_corpora: Mapping[str, Any]
    selected_cascades: Mapping[str, Any]
    fakenewsnet_aggregate_priors: Mapping[str, Any]
    split_manifest: Mapping[str, Any]
    snapshot_validation: Mapping[str, Any]
    generated_counts: Mapping[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "track": self.track,
            "artifact_kind": self.artifact_kind,
            "schema_version": self.schema_version,
            "provenance": self.provenance,
            "source_lineage_id": self.source_lineage_id,
            "source_input_checksums": dict(self.source_input_checksums),
            "acl_corpora": _jsonable(self.acl_corpora),
            "selected_cascades": _jsonable(self.selected_cascades),
            "fakenewsnet_aggregate_priors": _jsonable(
                self.fakenewsnet_aggregate_priors
            ),
            "split_manifest": _jsonable(self.split_manifest),
            "snapshot_validation": _jsonable(self.snapshot_validation),
            "generated_counts": _jsonable(self.generated_counts),
        }
        _validate_proxy_dataset_artifact_payload(payload)
        _assert_privacy_safe_serialized(payload)
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProxyDatasetArtifact":
        """Validate and reconstruct an artifact without access to raw data."""

        _validate_proxy_dataset_artifact_payload(payload)
        _assert_privacy_safe_serialized(payload)
        return cls(
            track=str(payload["track"]),
            artifact_kind=str(payload["artifact_kind"]),
            schema_version=str(payload["schema_version"]),
            provenance=str(payload["provenance"]),
            source_lineage_id=str(payload["source_lineage_id"]),
            source_input_checksums=dict(payload["source_input_checksums"]),
            acl_corpora=dict(payload["acl_corpora"]),
            selected_cascades=dict(payload["selected_cascades"]),
            fakenewsnet_aggregate_priors=dict(
                payload["fakenewsnet_aggregate_priors"]
            ),
            split_manifest=dict(payload["split_manifest"]),
            snapshot_validation=dict(payload["snapshot_validation"]),
            generated_counts=dict(payload["generated_counts"]),
        )


@dataclass
class _ChildGroup:
    child: TreeNode
    first_row_order: int
    rows: List[Tuple[int, PropagationEdge]]


@dataclass(frozen=True)
class _BuiltPrimary:
    events: Tuple[SanitizedCascadeEvent, ...]
    event_identity_by_id: Mapping[str, TreeNode]
    accounting: Mapping[str, Any]
    summary: Mapping[str, Any]


def prepare_acl_cascade(
    edges: Sequence[PropagationEdge],
    *,
    cascade_id: str = "cascade_000001",
    horizon_hours: Optional[float] = None,
) -> PreparedACLCascade:
    """Deduplicate and summarize one ACL cascade without serializing raw IDs.

    Exact child tuples are event identities.  Every parent row is retained as a
    sanitized candidate.  The canonical parent is the valid candidate with the
    latest delay not after the child; equal-delay candidates use earliest
    original row order.  Negative-delay children are excluded from the primary
    artifact and separately included in a globally shifted sensitivity view.
    """

    if not _LOCAL_CASCADE_ID.fullmatch(cascade_id):
        raise ValueError("cascade_id must look like cascade_000001")
    validated_horizon = _optional_positive_number(horizon_hours, "horizon_hours")
    edge_rows = _validated_edges(edges)
    primary, excluded = _build_primary(
        edge_rows,
        shift_minutes=0.0,
        exclude_negative_children=True,
        horizon_hours=validated_horizon,
    )

    nonroot_delays = [
        node.delay_minutes
        for edge in edge_rows
        for node in (edge.parent, edge.child)
        if not _is_root(node)
    ]
    minimum_delay = min(nonroot_delays) if nonroot_delays else 0.0
    shift_minutes = max(0.0, -minimum_delay)
    if shift_minutes > 0.0:
        shifted, _ignored = _build_primary(
            edge_rows,
            shift_minutes=shift_minutes,
            exclude_negative_children=False,
            horizon_hours=validated_horizon,
        )
        shifted_event_count = len(shifted.events)
        shifted_summary = shifted.summary
    else:
        shifted_event_count = len(primary.events)
        shifted_summary = primary.summary
    sensitivity = TimeShiftSensitivity(
        applied=shift_minutes > 0.0,
        shift_minutes=shift_minutes,
        event_count=shifted_event_count,
        summary=shifted_summary,
    )
    return PreparedACLCascade(
        track=PROXY_TRACK,
        artifact_kind="acl_cascade_proxy",
        schema_version=PROXY_DATA_SCHEMA_VERSION,
        provenance=PROXY_PROVENANCE,
        cascade_id=cascade_id,
        canonical_parent_rule=(
            "latest parent delay <= child delay; earliest original row order "
            "breaks equal-delay ties"
        ),
        events=primary.events,
        excluded_negative_delay_events=excluded,
        accounting=primary.accounting,
        summary=primary.summary,
        time_shift_sensitivity=sensitivity,
    )


def prepare_acl_cascade_file(
    tree_file: Path,
    *,
    cascade_id: str = "cascade_000001",
    horizon_hours: Optional[float] = None,
) -> PreparedACLCascade:
    """Read one raw tree file and return an identifier-free proxy artifact."""

    return prepare_acl_cascade(
        parse_tree_file(Path(tree_file)),
        cascade_id=cascade_id,
        horizon_hours=horizon_hours,
    )


def summarize_fakenewsnet_aggregate_priors(
    csv_files: Mapping[str, Path],
    *,
    comparison_tweet_ids_by_role: Optional[Mapping[str, Iterable[str]]] = None,
) -> FakeNewsNetAggregatePriors:
    """Summarize local minimal FakeNewsNet CSVs without emitting record values."""

    if not isinstance(csv_files, Mapping) or not csv_files:
        raise ValueError("csv_files must be a nonempty mapping")
    comparison = comparison_tweet_ids_by_role or {}
    if not isinstance(comparison, Mapping):
        raise TypeError("comparison_tweet_ids_by_role must be a mapping")
    for role in comparison:
        _require_safe_label(str(role), "comparison role")

    group_rows = []
    all_tweet_counts = Counter()  # type: Counter[str]
    all_article_keys = Counter()  # type: Counter[Tuple[str, str]]
    total_missing = Counter()
    checksums = {}
    comparison_sets = {
        str(role): {str(value) for value in values}
        for role, values in comparison.items()
    }

    for group_name in sorted(csv_files):
        _require_safe_label(str(group_name), "FakeNewsNet group name")
        file_path = Path(csv_files[group_name])
        if not file_path.is_file():
            raise FileNotFoundError(file_path)
        checksums[str(group_name)] = sha256_file(file_path)
        article_count = 0
        tweet_occurrence_count = 0
        within_article_duplicate_count = 0
        tweet_counts = []
        group_tweet_ids = Counter()  # type: Counter[str]
        group_article_ids = Counter()  # type: Counter[str]
        missing = Counter()

        csv.field_size_limit(2**31 - 1)
        with file_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields = tuple(reader.fieldnames or ())
            required = {"id", "title", "tweet_ids"}
            if not required.issubset(fields) or not ({"url", "news_url"} & set(fields)):
                raise ValueError(
                    "FakeNewsNet CSV must contain id, URL, title, and tweet_ids columns"
                )
            for row in reader:
                article_count += 1
                for field_name in fields:
                    if not (row.get(field_name) or "").strip():
                        safe_field_name = _safe_fakenewsnet_field_name(field_name)
                        missing[safe_field_name] += 1
                        total_missing[safe_field_name] += 1
                article_id = (row.get("id") or "").strip()
                if article_id:
                    group_article_ids[article_id] += 1
                    all_article_keys[(str(group_name), article_id)] += 1
                tweet_ids = [
                    value.strip()
                    for value in (row.get("tweet_ids") or "").split("\t")
                    if value.strip()
                ]
                tweet_counts.append(len(tweet_ids))
                tweet_occurrence_count += len(tweet_ids)
                within_article_duplicate_count += len(tweet_ids) - len(set(tweet_ids))
                group_tweet_ids.update(tweet_ids)
                all_tweet_counts.update(tweet_ids)

        group_rows.append(
            {
                "group": str(group_name),
                "article_count": article_count,
                "tweet_id_occurrence_count": tweet_occurrence_count,
                "unique_tweet_id_count": len(group_tweet_ids),
                "zero_tweet_article_count": sum(count == 0 for count in tweet_counts),
                "missing_field_counts": dict(sorted(missing.items())),
                "within_article_duplicate_occurrence_count": (
                    within_article_duplicate_count
                ),
                "cross_article_duplicate_occurrence_count": sum(
                    count - 1 for count in group_tweet_ids.values()
                ),
                "duplicate_article_id_occurrence_count": sum(
                    count - 1 for count in group_article_ids.values()
                ),
                "tweet_count_distribution": _distribution_summary(tweet_counts),
            }
        )

    totals = {
        "group_count": len(group_rows),
        "article_count": sum(int(row["article_count"]) for row in group_rows),
        "tweet_id_occurrence_count": sum(all_tweet_counts.values()),
        "unique_tweet_id_count": len(all_tweet_counts),
        "repeated_tweet_id_occurrence_count": sum(
            count - 1 for count in all_tweet_counts.values()
        ),
        "zero_tweet_article_count": sum(
            int(row["zero_tweet_article_count"]) for row in group_rows
        ),
        "missing_field_counts": dict(sorted(total_missing.items())),
        "duplicate_article_id_occurrence_count": sum(
            count - 1 for count in all_article_keys.values()
        ),
    }
    comparison_overlap = {
        role: len(set(all_tweet_counts) & values)
        for role, values in comparison_sets.items()
    }
    overlap_audit = {
        "comparison_roles": [
            {
                "role": role,
                "overlap_count": comparison_overlap[role],
                "no_overlap": comparison_overlap[role] == 0,
            }
            for role in sorted(comparison_overlap)
        ],
        "all_comparisons_have_no_overlap": all(
            count == 0 for count in comparison_overlap.values()
        ),
    }
    return FakeNewsNetAggregatePriors(
        track=PROXY_TRACK,
        artifact_kind="fakenewsnet_aggregate_priors",
        schema_version=PROXY_DATA_SCHEMA_VERSION,
        provenance=PROXY_PROVENANCE,
        groups=tuple(group_rows),
        totals=totals,
        overlap_audit=overlap_audit,
        source_input_checksums=checksums,
        claim_boundary=(
            "Article-associated tweet-volume priors only; not follower, exposure, "
            "behavior-probability, or empirical-cascade evidence."
        ),
    )


def build_proxy_split_manifest(
    *,
    twitter15_source_keys: Sequence[str],
    eligible_twitter16_source_keys: Sequence[str],
    selected_twitter15_source_keys: Mapping[str, str],
    prepared_selected_cascades: Mapping[str, PreparedACLCascade],
    main_case_horizons_hours: Mapping[str, float],
    source_input_checksums: Mapping[str, str],
    target_evidence: Sequence[TargetEvidenceReference],
    source_lineage_id: str,
    salt: str = PROXY_SPLIT_SALT,
) -> ProxyDatasetSplitManifest:
    """Build the fixed, hashed, mutually audited proxy split manifest.

    Raw source keys are used only to assign pseudorandomly ordered sequential
    local cascade IDs.  Neither raw keys nor their hashes are serialized.
    """

    _require_safe_label(source_lineage_id, "source_lineage_id")
    if salt != PROXY_SPLIT_SALT:
        raise ValueError("the proxy split salt is version-locked")
    t15_keys = _unique_nonempty_strings(twitter15_source_keys, "twitter15_source_keys")
    t16_keys = _unique_nonempty_strings(
        eligible_twitter16_source_keys, "eligible_twitter16_source_keys"
    )
    _require_exact_keys(
        selected_twitter15_source_keys, SELECTED_CASE_ROLES, "selected cases"
    )
    _require_exact_keys(
        prepared_selected_cascades, SELECTED_CASE_ROLES, "prepared selected cascades"
    )
    _require_exact_keys(
        main_case_horizons_hours, MAIN_CASE_ROLES, "main case horizons"
    )
    selected_values = {
        role: str(selected_twitter15_source_keys[role])
        for role in SELECTED_CASE_ROLES
    }
    if len(set(selected_values.values())) != len(SELECTED_CASE_ROLES):
        raise ValueError("selected Twitter15 source keys must be distinct")
    missing_selected = sorted(set(selected_values.values()) - set(t15_keys))
    if missing_selected:
        raise ValueError("every selected source key must exist in Twitter15")
    for role, cascade in prepared_selected_cascades.items():
        if not isinstance(cascade, PreparedACLCascade):
            raise TypeError("prepared_selected_cascades values must be prepared cascades")
        _assert_sequential_event_ids(cascade.events, role)

    horizons = {
        role: _positive_number(main_case_horizons_hours[role], role + " horizon")
        for role in MAIN_CASE_ROLES
    }
    checksums = _validated_checksums(source_input_checksums)
    evidence = tuple(sorted(target_evidence, key=lambda item: item.evidence_id))
    _validate_target_evidence_disjointness(evidence)

    qualified_keys = [
        ("twitter15", source_key) for source_key in t15_keys
    ] + [
        ("twitter16", source_key) for source_key in t16_keys
    ]
    local_ids = _assign_local_cascade_ids(qualified_keys, salt=salt)

    population_ids = sorted(
        local_ids[("twitter15", source_key)]
        for source_key in t15_keys
        if source_key not in set(selected_values.values())
    )
    shift_ids = sorted(
        local_ids[("twitter16", source_key)] for source_key in t16_keys
    )

    fit_cases = []
    forecast_cases = []
    for role in MAIN_CASE_ROLES:
        cascade = prepared_selected_cascades[role]
        cascade_id = local_ids[("twitter15", selected_values[role])]
        boundary_minutes = 0.75 * horizons[role] * 60.0
        horizon_minutes = horizons[role] * 60.0
        fit_event_ids = sorted(
            event.event_id
            for event in cascade.events
            if 0.0 <= event.delay_minutes < boundary_minutes
        )
        forecast_event_ids = sorted(
            event.event_id
            for event in cascade.events
            if boundary_minutes <= event.delay_minutes < horizon_minutes
        )
        fit_cases.append(
            {
                "cascade_id": cascade_id,
                "event_ids": fit_event_ids,
            }
        )
        forecast_cases.append(
            {
                "cascade_id": cascade_id,
                "event_ids": forecast_event_ids,
            }
        )

    holdout_cascade = prepared_selected_cascades[CONDITIONAL_HOLDOUT_ROLE]
    holdout_id = local_ids[
        ("twitter15", selected_values[CONDITIONAL_HOLDOUT_ROLE])
    ]
    memberships = {
        POPULATION_PRIOR_TRAIN: {"cascade_ids": population_ids},
        MAIN_CASE_FIT: {"cases": sorted(fit_cases, key=lambda row: row["cascade_id"])},
        TEMPORAL_FORECAST: {
            "cases": sorted(forecast_cases, key=lambda row: row["cascade_id"])
        },
        DISTRIBUTION_SHIFT: {"cascade_ids": shift_ids},
        CONDITIONAL_HOLDOUT: {
            "cases": [
                {
                    "cascade_id": holdout_id,
                    "event_ids": [
                        event.event_id for event in holdout_cascade.events
                    ],
                }
            ]
        },
    }
    definitions = {
        POPULATION_PRIOR_TRAIN: {
            "role": "calibration_population_prior",
            "assignment": (
                "every eligible Twitter15 cascade except the two configured "
                "main cases and configured conditional holdout"
            ),
        },
        MAIN_CASE_FIT: {
            "role": "calibration",
            "assignment": (
                "events in [0, 0.75 * configured horizon) for each main case"
            ),
        },
        TEMPORAL_FORECAST: {
            "role": "evaluation",
            "assignment": (
                "events in [0.75 * configured horizon, configured horizon) "
                "for each main case"
            ),
        },
        DISTRIBUTION_SHIFT: {
            "role": "evaluation",
            "assignment": "all eligible Twitter16 cascades",
        },
        CONDITIONAL_HOLDOUT: {
            "role": "target_conditioned_evaluation_only",
            "assignment": (
                "configured appendix case raw-shape proxy and separately hashed "
                "target metadata; never used for fitting"
            ),
        },
    }
    membership_hashes = {
        split_name: _canonical_sha256(memberships[split_name])
        for split_name in PROXY_SPLIT_NAMES
    }
    disjointness = _split_disjointness_audit(memberships, evidence)
    if not disjointness["passed"]:
        raise ValueError("proxy split disjointness audit failed")
    generated_counts = _split_generated_counts(memberships)

    base_payload = {
        "track": PROXY_TRACK,
        "artifact_kind": "proxy_split_manifest",
        "schema_version": PROXY_SPLIT_SCHEMA_VERSION,
        "source_lineage_id": source_lineage_id,
        "hash_algorithm": HASH_ALGORITHM,
        "salt": salt,
        "split_definitions": definitions,
        "split_memberships": memberships,
        "split_membership_hashes": membership_hashes,
        "source_input_checksums": checksums,
        "target_evidence": [item.to_dict() for item in evidence],
        "disjointness_audit": disjointness,
        "generated_counts": generated_counts,
    }
    manifest_hash = _canonical_sha256(base_payload)
    return ProxyDatasetSplitManifest(
        track=PROXY_TRACK,
        artifact_kind="proxy_split_manifest",
        schema_version=PROXY_SPLIT_SCHEMA_VERSION,
        source_lineage_id=source_lineage_id,
        hash_algorithm=HASH_ALGORITHM,
        salt=salt,
        split_definitions=definitions,
        split_memberships=memberships,
        split_membership_hashes=membership_hashes,
        source_input_checksums=checksums,
        target_evidence=evidence,
        disjointness_audit=disjointness,
        generated_counts=generated_counts,
        manifest_content_hash=manifest_hash,
    )


def prepare_proxy_dataset(config: Mapping[str, Any]) -> ProxyDatasetArtifact:
    """Prepare both ACL corpora, selected cases, FakeNewsNet priors, and splits.

    Relative input paths are resolved against the repository root containing
    this module.  The configured snapshot checks are mandatory: this function
    fails rather than silently preparing a different local dataset version.
    """

    config_data = _config_mapping(config)
    if config_data.get("track") != PROXY_TRACK:
        raise ValueError("proxy dataset config track must be paper_proxy")
    source_data = _required_mapping(config_data, "source_data")
    paper_values = _required_mapping(config_data, "paper_fixed_values")
    cases = _required_mapping(paper_values, "cases")
    preprocessing = _required_mapping(config_data, "preprocessing")
    snapshot_checks = _required_mapping(config_data, "snapshot_checks")
    split_config = _required_mapping(config_data, "split")
    _validate_preprocessing_contract(preprocessing)
    if split_config.get("namespace") != PROXY_SPLIT_SALT:
        raise ValueError("split.namespace must be paper2022-proxy-split-v1")
    if split_config.get("hash_algorithm") != HASH_ALGORITHM:
        raise ValueError("split.hash_algorithm must be sha256")
    if float(split_config.get("main_case_fit_fraction", -1.0)) != 0.75:
        raise ValueError("split.main_case_fit_fraction must be 0.75")

    repository_root = Path(__file__).resolve().parents[4]
    twitter15_directory = _resolve_configured_directory(
        source_data.get("twitter15_directory"),
        repository_root,
        "source_data.twitter15_directory",
    )
    twitter16_directory = _resolve_configured_directory(
        source_data.get("twitter16_directory"),
        repository_root,
        "source_data.twitter16_directory",
    )
    t15_tree_files = sorted((twitter15_directory / "tree").glob("*.txt"))
    t16_tree_files = sorted((twitter16_directory / "tree").glob("*.txt"))
    expected_cascade_counts = _required_mapping(
        snapshot_checks, "cascade_counts"
    )
    _assert_snapshot_count(
        len(t15_tree_files),
        expected_cascade_counts.get("twitter15"),
        "Twitter15 cascade count",
    )
    _assert_snapshot_count(
        len(t16_tree_files),
        expected_cascade_counts.get("twitter16"),
        "Twitter16 cascade count",
    )
    t15_keys = tuple(file_path.stem for file_path in t15_tree_files)
    t16_keys = tuple(file_path.stem for file_path in t16_tree_files)

    selected_keys, horizons, configured_case_name_by_role = (
        _selected_case_configuration(cases)
    )
    local_ids = _assign_local_cascade_ids(
        [("twitter15", value) for value in t15_keys]
        + [("twitter16", value) for value in t16_keys],
        salt=PROXY_SPLIT_SALT,
    )

    selected_prepared = {}
    selected_raw_tweet_values = {}
    corpus_records = {"twitter15": [], "twitter16": []}
    corpus_accounting = {
        "twitter15": Counter(),
        "twitter16": Counter(),
    }
    selected_role_by_key = {
        source_key: role for role, source_key in selected_keys.items()
    }

    for dataset_name, tree_files in (
        ("twitter15", t15_tree_files),
        ("twitter16", t16_tree_files),
    ):
        for tree_file in tree_files:
            raw_source_key = tree_file.stem
            edges = parse_tree_file(tree_file)
            role = (
                selected_role_by_key.get(raw_source_key)
                if dataset_name == "twitter15"
                else None
            )
            horizon = horizons.get(role) if role in MAIN_CASE_ROLES else None
            prepared = prepare_acl_cascade(
                edges,
                cascade_id=local_ids[(dataset_name, raw_source_key)],
                horizon_hours=horizon,
            )
            accounting_counter = corpus_accounting[dataset_name]
            accounting_counter["edge_row_count"] += int(
                prepared.accounting["input_edge_row_count"]
            )
            accounting_counter["distinct_child_count"] += int(
                prepared.accounting["exact_child_group_count"]
            )
            accounting_counter["duplicate_child_edge_row_count"] += int(
                prepared.accounting["duplicate_child_edge_row_count"]
            )
            accounting_counter["negative_delay_edge_row_count"] += int(
                prepared.accounting["negative_delay_edge_row_count"]
            )
            accounting_counter["negative_delay_exact_child_count"] += int(
                prepared.accounting["negative_delay_exact_child_count"]
            )
            corpus_records[dataset_name].append(
                {
                    "cascade_id": prepared.cascade_id,
                    "accounting": dict(prepared.accounting),
                    "summary": _compact_corpus_summary(prepared.summary),
                    "time_shift_sensitivity": {
                        "applied": prepared.time_shift_sensitivity.applied,
                        "shift_minutes": (
                            prepared.time_shift_sensitivity.shift_minutes
                        ),
                        "event_count": prepared.time_shift_sensitivity.event_count,
                        "summary": _compact_corpus_summary(
                            prepared.time_shift_sensitivity.summary
                        ),
                    },
                }
            )
            if role is not None:
                selected_prepared[role] = prepared
                selected_raw_tweet_values[role] = {
                    edge.child.tweet_id for edge in edges
                }

    for dataset_name in corpus_records:
        corpus_records[dataset_name].sort(key=lambda row: row["cascade_id"])
    _require_exact_keys(
        selected_prepared, SELECTED_CASE_ROLES, "prepared selected cases"
    )
    _assert_selected_snapshot_checks(
        selected_prepared,
        configured_case_name_by_role=configured_case_name_by_role,
        snapshot_checks=snapshot_checks,
    )
    configured_negative_count = snapshot_checks.get("negative_delay_exclusions")
    observed_negative_count = sum(
        int(values["negative_delay_edge_row_count"])
        for values in corpus_accounting.values()
    )
    _assert_snapshot_count(
        observed_negative_count,
        configured_negative_count,
        "ACL negative-delay edge-row count",
    )

    fakenews_files = _fakenewsnet_files_from_config(
        source_data.get("fakenewsnet_files"),
        repository_root,
    )
    fakenewsnet = summarize_fakenewsnet_aggregate_priors(
        fakenews_files,
        comparison_tweet_ids_by_role=selected_raw_tweet_values,
    )
    _assert_snapshot_count(
        int(fakenewsnet.totals["article_count"]),
        snapshot_checks.get("fakenewsnet_article_count"),
        "FakeNewsNet article count",
    )
    _assert_snapshot_count(
        int(fakenewsnet.totals["tweet_id_occurrence_count"]),
        snapshot_checks.get("fakenewsnet_tweet_id_occurrences"),
        "FakeNewsNet tweet-ID occurrence count",
    )

    source_checksums = {
        "twitter15_snapshot": _snapshot_file_set_sha256(
            [
                twitter15_directory / "label.txt",
                twitter15_directory / "source_tweets.txt",
                *t15_tree_files,
            ]
        ),
        "twitter16_snapshot": _snapshot_file_set_sha256(
            [
                twitter16_directory / "label.txt",
                twitter16_directory / "source_tweets.txt",
                *t16_tree_files,
            ]
        ),
        **{
            "fakenewsnet_" + group: digest
            for group, digest in fakenewsnet.source_input_checksums.items()
        },
    }
    lineage_hash = _canonical_sha256(source_checksums)
    source_lineage_id = "local_snapshot_" + lineage_hash[:16]
    target_evidence = _target_evidence_from_config(config_data)
    manifest = build_proxy_split_manifest(
        twitter15_source_keys=t15_keys,
        eligible_twitter16_source_keys=t16_keys,
        selected_twitter15_source_keys=selected_keys,
        prepared_selected_cascades=selected_prepared,
        main_case_horizons_hours={
            role: horizons[role] for role in MAIN_CASE_ROLES
        },
        source_input_checksums=source_checksums,
        target_evidence=target_evidence,
        source_lineage_id=source_lineage_id,
    )
    selected_payload = {
        role: selected_prepared[role].to_dict()
        for role in SELECTED_CASE_ROLES
    }
    snapshot_validation = {
        "status": "passed",
        "configured_checks": _jsonable(snapshot_checks),
        "observed": {
            "cascade_counts": {
                "twitter15": len(t15_tree_files),
                "twitter16": len(t16_tree_files),
            },
            "selected_distinct_child_counts": {
                configured_case_name_by_role[role]: int(
                    selected_prepared[role].accounting["exact_child_group_count"]
                )
                for role in SELECTED_CASE_ROLES
            },
            "selected_horizon_exclusions_after_deduplication": {
                configured_case_name_by_role[role]: int(
                    selected_prepared[role].accounting[
                        "out_of_horizon_event_count"
                    ]
                )
                for role in MAIN_CASE_ROLES
            },
            "selected_in_horizon_distinct_participant_counts": {
                configured_case_name_by_role[role]: int(
                    selected_prepared[role].accounting[
                        "in_horizon_distinct_participant_count"
                    ]
                )
                for role in SELECTED_CASE_ROLES
            },
            "negative_delay_exclusions": observed_negative_count,
            "fakenewsnet_article_count": int(
                fakenewsnet.totals["article_count"]
            ),
            "fakenewsnet_tweet_id_occurrences": int(
                fakenewsnet.totals["tweet_id_occurrence_count"]
            ),
        },
    }
    artifact = ProxyDatasetArtifact(
        track=PROXY_TRACK,
        artifact_kind="proxy_dataset",
        schema_version=PROXY_DATA_SCHEMA_VERSION,
        provenance=PROXY_PROVENANCE,
        source_lineage_id=source_lineage_id,
        source_input_checksums=source_checksums,
        acl_corpora={
            dataset_name: {
                "cascade_count": len(corpus_records[dataset_name]),
                "aggregate_accounting": dict(corpus_accounting[dataset_name]),
                "cascade_records": corpus_records[dataset_name],
            }
            for dataset_name in ("twitter15", "twitter16")
        },
        selected_cascades=selected_payload,
        fakenewsnet_aggregate_priors=fakenewsnet.to_dict(),
        split_manifest=manifest.to_dict(),
        snapshot_validation=snapshot_validation,
        generated_counts={
            "acl_cascade_count": len(t15_tree_files) + len(t16_tree_files),
            "acl_primary_event_count": sum(
                int(values["distinct_child_count"])
                - int(values["negative_delay_exact_child_count"])
                for values in corpus_accounting.values()
            ),
            "selected_cascade_count": len(selected_payload),
            "fakenewsnet_article_count": int(
                fakenewsnet.totals["article_count"]
            ),
        },
    )
    artifact.to_dict()
    return artifact


def sha256_file(file_path: Path) -> str:
    """Hash file bytes without exposing file contents."""

    digest = hashlib.sha256()
    with Path(file_path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _config_mapping(config: Any) -> Mapping[str, Any]:
    if isinstance(config, Mapping):
        return config
    to_dict = getattr(config, "to_dict", None)
    if callable(to_dict):
        value = to_dict()
        if isinstance(value, Mapping):
            return value
    raise TypeError("config must be a mapping or expose to_dict()")


def _required_mapping(parent: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = parent.get(key)
    if not isinstance(value, Mapping):
        raise ValueError("{} must be configured as a mapping".format(key))
    return value


def _resolve_configured_directory(
    raw_value: Any,
    repository_root: Path,
    label: str,
) -> Path:
    if not isinstance(raw_value, str) or not raw_value:
        raise ValueError("{} must be a nonempty path".format(label))
    candidate = Path(raw_value)
    if not candidate.is_absolute():
        candidate = repository_root / candidate
    candidate = candidate.resolve()
    if not candidate.is_dir():
        raise FileNotFoundError(candidate)
    for required_name in ("label.txt", "source_tweets.txt", "tree"):
        if not (candidate / required_name).exists():
            raise FileNotFoundError(candidate / required_name)
    return candidate


def _validate_preprocessing_contract(preprocessing: Mapping[str, Any]) -> None:
    exact_values = {
        "time_bin_minutes": 60,
        "source_count_policy": "count_once",
        "canonical_parent_rule": "latest_valid_delay_then_original_row",
        "negative_delay_primary_policy": "exclude",
        "negative_delay_sensitivity": "shift_cascade_to_zero",
        "identifier_policy": "local_sequential_only",
    }
    for key, expected in exact_values.items():
        if preprocessing.get(key) != expected:
            raise ValueError(
                "preprocessing.{} must equal {!r}".format(key, expected)
            )
    expected_identity = ["user_id", "tweet_id", "delay_minutes"]
    if list(preprocessing.get("child_deduplication_identity", ())) != expected_identity:
        raise ValueError(
            "preprocessing.child_deduplication_identity must be the exact child tuple"
        )


def _selected_case_configuration(
    cases: Mapping[str, Any],
) -> Tuple[Mapping[str, str], Mapping[str, float], Mapping[str, str]]:
    configured_role_to_proxy_role = {
        "main_false": MAIN_CASE_FALSE_ROLE,
        "main_non_false": MAIN_CASE_NON_FALSE_ROLE,
        "conditional_holdout": CONDITIONAL_HOLDOUT_ROLE,
    }
    selected_keys = {}
    horizons = {}
    case_name_by_role = {}
    for case_name, raw_case in cases.items():
        _require_safe_label(str(case_name), "configured case name")
        if not isinstance(raw_case, Mapping):
            raise TypeError("paper_fixed_values.cases entries must be mappings")
        configured_role = raw_case.get("role")
        if configured_role not in configured_role_to_proxy_role:
            continue
        proxy_role = configured_role_to_proxy_role[str(configured_role)]
        if proxy_role in selected_keys:
            raise ValueError("configured selected case roles must be unique")
        raw_source_key = raw_case.get("story_id")
        if not isinstance(raw_source_key, str) or not raw_source_key:
            raise ValueError("selected case story_id must be configured")
        selected_keys[proxy_role] = raw_source_key
        case_name_by_role[proxy_role] = str(case_name)
        if proxy_role in MAIN_CASE_ROLES:
            horizons[proxy_role] = _positive_number(
                raw_case.get("timesteps"),
                "{} timesteps".format(case_name),
            )
    _require_exact_keys(selected_keys, SELECTED_CASE_ROLES, "configured selected cases")
    _require_exact_keys(horizons, MAIN_CASE_ROLES, "configured main horizons")
    _require_exact_keys(
        case_name_by_role, SELECTED_CASE_ROLES, "configured case names"
    )
    return selected_keys, horizons, case_name_by_role


def _assert_snapshot_count(observed: int, expected: Any, label: str) -> None:
    if isinstance(expected, bool) or not isinstance(expected, int):
        raise ValueError("{} expected snapshot count must be an integer".format(label))
    if observed != expected:
        raise ValueError(
            "{} mismatch: expected {}, observed {}".format(label, expected, observed)
        )


def _assert_selected_snapshot_checks(
    selected: Mapping[str, PreparedACLCascade],
    *,
    configured_case_name_by_role: Mapping[str, str],
    snapshot_checks: Mapping[str, Any],
) -> None:
    expected_distinct = _required_mapping(
        snapshot_checks, "selected_distinct_child_counts"
    )
    for role in SELECTED_CASE_ROLES:
        case_name = configured_case_name_by_role[role]
        _assert_snapshot_count(
            int(selected[role].accounting["exact_child_group_count"]),
            expected_distinct.get(case_name),
            "{} distinct-child count".format(case_name),
        )
    expected_exclusions = _required_mapping(
        snapshot_checks,
        "selected_horizon_exclusions_after_deduplication",
    )
    for role in MAIN_CASE_ROLES:
        case_name = configured_case_name_by_role[role]
        _assert_snapshot_count(
            int(selected[role].accounting["out_of_horizon_event_count"]),
            expected_exclusions.get(case_name),
            "{} horizon exclusion count".format(case_name),
        )
    expected_participants = _required_mapping(
        snapshot_checks,
        "selected_in_horizon_distinct_participant_counts",
    )
    for role in SELECTED_CASE_ROLES:
        case_name = configured_case_name_by_role[role]
        _assert_snapshot_count(
            int(
                selected[role].accounting[
                    "in_horizon_distinct_participant_count"
                ]
            ),
            expected_participants.get(case_name),
            "{} in-horizon distinct-participant count".format(case_name),
        )


def _fakenewsnet_files_from_config(
    raw_files: Any,
    repository_root: Path,
) -> Mapping[str, Path]:
    if (
        isinstance(raw_files, (str, bytes))
        or not isinstance(raw_files, Sequence)
        or not raw_files
    ):
        raise ValueError("source_data.fakenewsnet_files must be a nonempty list")
    result = {}
    for item in raw_files:
        if not isinstance(item, Mapping):
            raise TypeError("FakeNewsNet file entries must be mappings")
        source = str(item.get("source", ""))
        label = str(item.get("label", ""))
        _require_safe_label(source, "FakeNewsNet source")
        _require_safe_label(label, "FakeNewsNet label")
        group_name = source + "_" + label
        if group_name in result:
            raise ValueError("FakeNewsNet source/label groups must be unique")
        raw_path = item.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            raise ValueError("FakeNewsNet file path must be configured")
        file_path = Path(raw_path)
        if not file_path.is_absolute():
            file_path = repository_root / file_path
        file_path = file_path.resolve()
        if not file_path.is_file():
            raise FileNotFoundError(file_path)
        result[group_name] = file_path
    return result


def _snapshot_file_set_sha256(files: Sequence[Path]) -> str:
    """Hash an ordered local snapshot without serializing identifier filenames."""

    file_hashes = [sha256_file(file_path) for file_path in files]
    return _canonical_sha256(
        {
            "file_count": len(file_hashes),
            "file_content_hashes": file_hashes,
        }
    )


def _target_evidence_from_config(
    config: Mapping[str, Any],
) -> Tuple[TargetEvidenceReference, ...]:
    raw_records = config.get("target_evidence_records", ())
    if raw_records in (None, ()):
        return ()
    if isinstance(raw_records, (str, bytes)) or not isinstance(raw_records, Sequence):
        raise TypeError("target_evidence_records must be a sequence")
    records = []
    for raw_record in raw_records:
        if not isinstance(raw_record, Mapping):
            raise TypeError("target evidence records must be mappings")
        records.append(
            TargetEvidenceReference(
                evidence_id=str(raw_record.get("evidence_id", "")),
                lineage_id=str(raw_record.get("lineage_id", "")),
                content_hash=str(raw_record.get("content_hash", "")),
                usage_role=str(raw_record.get("usage_role", "")),
                split_name=str(raw_record.get("split_name", "")),
            )
        )
    _validate_target_evidence_disjointness(records)
    return tuple(records)


def _compact_corpus_summary(summary: Mapping[str, Any]) -> Mapping[str, Any]:
    result = dict(summary)
    hourly = result.pop("hourly", ())
    result["hourly_nonzero"] = [
        dict(row) for row in hourly if int(row["event_count"]) > 0
    ]
    return result


def _safe_fakenewsnet_field_name(field_name: str) -> str:
    aliases = {
        "id": "article_identifier",
        "url": "article_url",
        "news_url": "article_url",
        "title": "article_title",
        "tweet_ids": "associated_tweet_identifiers",
    }
    return aliases.get(str(field_name), "other_field")


def _validate_proxy_dataset_artifact_payload(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("proxy dataset artifact must be a mapping")
    required = {
        "track",
        "artifact_kind",
        "schema_version",
        "provenance",
        "source_lineage_id",
        "source_input_checksums",
        "acl_corpora",
        "selected_cascades",
        "fakenewsnet_aggregate_priors",
        "split_manifest",
        "snapshot_validation",
        "generated_counts",
    }
    if set(payload) != required:
        raise ValueError("proxy dataset artifact fields do not match the schema")
    if payload["track"] != PROXY_TRACK:
        raise ValueError("proxy dataset artifact track must be paper_proxy")
    if payload["artifact_kind"] != "proxy_dataset":
        raise ValueError("proxy dataset artifact kind is invalid")
    if payload["schema_version"] != PROXY_DATA_SCHEMA_VERSION:
        raise ValueError("proxy dataset artifact schema version is invalid")
    if payload["provenance"] != PROXY_PROVENANCE:
        raise ValueError("proxy dataset artifact provenance is invalid")
    _require_safe_label(str(payload["source_lineage_id"]), "source_lineage_id")
    _validated_checksums(payload["source_input_checksums"])
    for field_name in (
        "acl_corpora",
        "selected_cascades",
        "fakenewsnet_aggregate_priors",
        "split_manifest",
        "snapshot_validation",
        "generated_counts",
    ):
        if not isinstance(payload[field_name], Mapping):
            raise TypeError("{} must be a mapping".format(field_name))


def _build_primary(
    edge_rows: Tuple[PropagationEdge, ...],
    *,
    shift_minutes: float,
    exclude_negative_children: bool,
    horizon_hours: Optional[float],
) -> Tuple[_BuiltPrimary, Tuple[ExcludedNegativeDelayEvent, ...]]:
    groups_by_child = {}  # type: Dict[TreeNode, _ChildGroup]
    for row_order, edge in enumerate(edge_rows):
        group = groups_by_child.get(edge.child)
        if group is None:
            group = _ChildGroup(
                child=edge.child,
                first_row_order=row_order,
                rows=[],
            )
            groups_by_child[edge.child] = group
        group.rows.append((row_order, edge))

    source_groups = [
        group
        for group in groups_by_child.values()
        if any(_is_root(edge.parent) for _row, edge in group.rows)
    ]
    eligible_source_groups = [
        group
        for group in source_groups
        if not exclude_negative_children or group.child.delay_minutes >= 0.0
    ]
    canonical_source_group = (
        min(eligible_source_groups, key=lambda group: group.first_row_order)
        if eligible_source_groups
        else None
    )

    excluded_groups = [
        group
        for group in groups_by_child.values()
        if exclude_negative_children and group.child.delay_minutes < 0.0
    ]
    excluded = tuple(
        ExcludedNegativeDelayEvent(
            excluded_event_id="excluded_{0:06d}".format(index),
            delay_minutes=group.child.delay_minutes,
            source_candidate=group in source_groups,
            original_row_orders=tuple(row for row, _edge in group.rows),
        )
        for index, group in enumerate(
            sorted(excluded_groups, key=lambda item: item.first_row_order),
            1,
        )
    )

    included_groups = []
    for group in groups_by_child.values():
        if group in excluded_groups:
            continue
        if group in source_groups and group is not canonical_source_group:
            continue
        included_groups.append(group)
    included_groups.sort(
        key=lambda group: (
            0 if group is canonical_source_group else 1,
            group.child.delay_minutes + shift_minutes,
            group.first_row_order,
        )
    )

    event_id_by_identity = {
        group.child: "event_{0:06d}".format(index)
        for index, group in enumerate(included_groups, 1)
    }
    if canonical_source_group is not None:
        source_event_id = event_id_by_identity[canonical_source_group.child]
        for source_group in source_groups:
            if source_group not in excluded_groups:
                event_id_by_identity[source_group.child] = source_event_id

    candidate_sequence = 0
    event_rows = []
    canonical_parent_by_event = {}
    ambiguous_event_count = 0
    unresolved_parent_event_count = 0
    invalid_candidate_reason_counts = Counter()

    for group in included_groups:
        event_id = event_id_by_identity[group.child]
        is_source = group is canonical_source_group
        candidate_rows = list(group.rows)
        if is_source:
            for source_group in source_groups:
                if source_group is not group and source_group not in excluded_groups:
                    candidate_rows.extend(source_group.rows)
        candidate_rows.sort(key=lambda item: item[0])

        sanitized_candidates = []
        valid_nonroot = []
        distinct_valid_parent_ids = set()
        child_delay = group.child.delay_minutes + shift_minutes
        for row_order, edge in candidate_rows:
            candidate_sequence += 1
            parent = edge.parent
            parent_event_id = None
            parent_delay = None
            is_root = _is_root(parent)
            valid = False
            reason = None

            if is_root:
                if is_source:
                    valid = True
                else:
                    reason = "root_parent_for_non_source"
            else:
                parent_delay = parent.delay_minutes + shift_minutes
                parent_event_id = event_id_by_identity.get(parent)
                if parent_event_id is None:
                    reason = "parent_not_in_primary_events"
                elif parent_event_id == event_id:
                    reason = "self_parent"
                elif parent_delay > child_delay:
                    reason = "parent_after_child"
                else:
                    valid = True
                    valid_nonroot.append(
                        (parent_delay, row_order, parent_event_id)
                    )
                    distinct_valid_parent_ids.add(parent_event_id)
            if reason is not None:
                invalid_candidate_reason_counts[reason] += 1
            sanitized_candidates.append(
                SanitizedParentCandidate(
                    candidate_id="candidate_{0:06d}".format(candidate_sequence),
                    row_order=row_order,
                    parent_event_id=parent_event_id,
                    parent_delay_minutes=parent_delay,
                    is_root=is_root,
                    is_valid=valid,
                    rejection_reason=reason,
                )
            )

        canonical_parent = None
        if not is_source and valid_nonroot:
            _delay, _row_order, canonical_parent = min(
                valid_nonroot,
                key=lambda item: (-item[0], item[1], item[2]),
            )
        if not is_source and canonical_parent is None:
            unresolved_parent_event_count += 1
        ambiguous = len(distinct_valid_parent_ids) > 1
        ambiguous_event_count += int(ambiguous)
        canonical_parent_by_event[event_id] = canonical_parent
        event_rows.append(
            {
                "event_id": event_id,
                "identity": group.child,
                "delay_minutes": child_delay,
                "is_source": is_source,
                "canonical_parent_event_id": canonical_parent,
                "candidate_parents": tuple(sanitized_candidates),
                "distinct_valid_parent_count": len(distinct_valid_parent_ids),
                "parent_ambiguous": ambiguous,
            }
        )

    depth_by_event = _event_depths(
        canonical_parent_by_event,
        source_event_ids={
            str(row["event_id"]) for row in event_rows if row["is_source"]
        },
    )
    events = tuple(
        SanitizedCascadeEvent(
            event_id=str(row["event_id"]),
            delay_minutes=float(row["delay_minutes"]),
            hour=int(float(row["delay_minutes"]) // 60),
            is_source=bool(row["is_source"]),
            canonical_parent_event_id=(
                str(row["canonical_parent_event_id"])
                if row["canonical_parent_event_id"] is not None
                else None
            ),
            candidate_parents=row["candidate_parents"],
            distinct_valid_parent_count=int(row["distinct_valid_parent_count"]),
            parent_ambiguous=bool(row["parent_ambiguous"]),
            depth=depth_by_event.get(str(row["event_id"])),
        )
        for row in event_rows
    )
    summary = _cascade_summary(events, horizon_hours=horizon_hours)
    source_edge_row_count = sum(
        1 for edge in edge_rows if _is_root(edge.parent)
    )
    unique_source_child_count = len(source_groups)
    horizon_minutes = (
        horizon_hours * 60.0 if horizon_hours is not None else None
    )
    out_of_horizon_event_count = sum(
        horizon_minutes is not None and event.delay_minutes >= horizon_minutes
        for event in events
    )
    primary_participants = {
        str(row["identity"].user_id) for row in event_rows
    }
    in_horizon_participants = {
        str(row["identity"].user_id)
        for row in event_rows
        if horizon_minutes is None
        or float(row["delay_minutes"]) < horizon_minutes
    }
    accounting = {
        "input_edge_row_count": len(edge_rows),
        "exact_child_group_count": len(groups_by_child),
        "duplicate_child_edge_row_count": len(edge_rows) - len(groups_by_child),
        "source_edge_row_count": source_edge_row_count,
        "unique_source_child_count": unique_source_child_count,
        "counted_source_event_count": sum(event.is_source for event in events),
        "additional_source_child_count": max(0, unique_source_child_count - 1),
        "negative_delay_exact_child_count": len(excluded_groups),
        "negative_delay_edge_row_count": sum(
            len(group.rows) for group in excluded_groups
        ),
        "primary_nonnegative_event_count": len(events),
        "primary_distinct_participant_count": len(primary_participants),
        "out_of_horizon_event_count": out_of_horizon_event_count,
        "in_horizon_event_count": len(events) - out_of_horizon_event_count,
        "in_horizon_distinct_participant_count": len(
            in_horizon_participants
        ),
        "ambiguous_parent_event_count": ambiguous_event_count,
        "unresolved_parent_event_count": unresolved_parent_event_count,
        "invalid_candidate_reason_counts": dict(
            sorted(invalid_candidate_reason_counts.items())
        ),
    }
    identity_by_id = {
        event_id_by_identity[group.child]: group.child
        for group in included_groups
    }
    return (
        _BuiltPrimary(
            events=events,
            event_identity_by_id=identity_by_id,
            accounting=accounting,
            summary=summary,
        ),
        excluded,
    )


def _cascade_summary(
    events: Sequence[SanitizedCascadeEvent],
    *,
    horizon_hours: Optional[float],
) -> Mapping[str, Any]:
    if horizon_hours is not None:
        horizon_minutes = horizon_hours * 60.0
        analysis_events = [
            event for event in events if event.delay_minutes < horizon_minutes
        ]
        hourly_hours = list(range(max(1, int(math.ceil(horizon_hours)))))
    else:
        analysis_events = list(events)
        maximum_hour = max((event.hour for event in analysis_events), default=0)
        horizon_minutes = float(maximum_hour + 1) * 60.0
        hourly_hours = sorted(
            {event.hour for event in analysis_events if event.hour >= 0}
        ) or [0]

    hourly_counts = Counter()
    hourly_hour_set = set(hourly_hours)
    for event in analysis_events:
        if event.hour in hourly_hour_set:
            hourly_counts[event.hour] += 1
    event_count = len(analysis_events)
    cumulative = 0
    hourly_rows = []
    for hour in hourly_hours:
        count = hourly_counts[hour]
        cumulative += count
        hourly_rows.append(
            {
                "hour": hour,
                "event_count": count,
                "normalized_event_count": count / event_count if event_count else 0.0,
                "cumulative_event_count": cumulative,
                "cumulative_fraction": cumulative / event_count if event_count else 0.0,
            }
        )
    peak_count = max(hourly_counts.values(), default=0)
    peak_hour = (
        min(hour for hour, count in hourly_counts.items() if count == peak_count)
        if peak_count
        else None
    )

    early_end = 0.25 * horizon_minutes
    late_start = 0.75 * horizon_minutes
    early_count = sum(event.delay_minutes < early_end for event in analysis_events)
    late_count = sum(event.delay_minutes >= late_start for event in analysis_events)
    middle_count = event_count - early_count - late_count

    event_ids = {event.event_id for event in analysis_events}
    children_by_parent = defaultdict(list)  # type: Dict[str, List[str]]
    event_by_id = {event.event_id: event for event in analysis_events}
    generation_times = []
    for event in analysis_events:
        parent_id = event.canonical_parent_event_id
        if parent_id is not None and parent_id in event_ids:
            children_by_parent[parent_id].append(event.event_id)
            generation_times.append(
                event.delay_minutes - event_by_id[parent_id].delay_minutes
            )

    depth_counts = Counter(
        event.depth for event in analysis_events if event.depth is not None
    )
    depths = [
        int(event.depth)
        for event in analysis_events
        if event.depth is not None
    ]
    offspring_counts = [
        len(children_by_parent[event.event_id]) for event in analysis_events
    ]
    offspring_histogram = Counter(offspring_counts)
    source_ids = [event.event_id for event in analysis_events if event.is_source]
    root_subtree_sizes = []
    if source_ids:
        root_id = source_ids[0]
        for child_id in children_by_parent[root_id]:
            root_subtree_sizes.append(
                _subtree_size(child_id, children_by_parent, allowed_ids=event_ids)
            )
    root_subtree_sizes.sort(reverse=True)
    rooted_event_ids = set()
    if source_ids:
        stack = [source_ids[0]]
        while stack:
            event_id = stack.pop()
            if event_id in rooted_event_ids:
                continue
            rooted_event_ids.add(event_id)
            stack.extend(children_by_parent[event_id])

    return {
        "analysis_horizon_hours": horizon_hours,
        "event_count": event_count,
        "source_event_count": sum(event.is_source for event in analysis_events),
        "hourly": hourly_rows,
        "peak": {
            "hour": peak_hour,
            "event_count": peak_count,
            "normalized_event_count": (
                peak_count / event_count if event_count else 0.0
            ),
        },
        "early_middle_late": {
            "early_boundary_fraction": 0.25,
            "late_boundary_fraction": 0.75,
            "early_event_count": early_count,
            "middle_event_count": middle_count,
            "late_event_count": late_count,
            "early_event_fraction": early_count / event_count if event_count else 0.0,
            "middle_event_fraction": middle_count / event_count if event_count else 0.0,
            "late_event_fraction": late_count / event_count if event_count else 0.0,
        },
        "depth": {
            "resolved_event_count": len(depths),
            "unresolved_event_count": event_count - len(depths),
            "maximum": max(depths) if depths else None,
            "mean": statistics.fmean(depths) if depths else None,
            "histogram": {
                str(depth): depth_counts[depth] for depth in sorted(depth_counts)
            },
        },
        "width": {
            "maximum": max(depth_counts.values()) if depth_counts else 0,
            "by_depth": {
                str(depth): depth_counts[depth] for depth in sorted(depth_counts)
            },
        },
        "offspring": {
            **_distribution_summary(offspring_counts),
            "leaf_count": sum(count == 0 for count in offspring_counts),
            "leaf_fraction": (
                sum(count == 0 for count in offspring_counts) / event_count
                if event_count
                else 0.0
            ),
            "histogram": {
                str(count): offspring_histogram[count]
                for count in sorted(offspring_histogram)
            },
        },
        "root_subtrees": {
            "count": len(root_subtree_sizes),
            "sizes_descending": root_subtree_sizes,
            "largest_size": max(root_subtree_sizes, default=0),
            "largest_fraction_of_nonroot_events": (
                max(root_subtree_sizes, default=0) / max(1, event_count - 1)
            ),
            "rooted_event_count": len(rooted_event_ids),
            "unrooted_event_count": event_count - len(rooted_event_ids),
        },
        "generation_time_minutes": _distribution_summary(generation_times),
    }


def _event_depths(
    parent_by_event: Mapping[str, Optional[str]],
    *,
    source_event_ids: set,
) -> Mapping[str, Optional[int]]:
    depths = {}  # type: Dict[str, Optional[int]]

    def resolve(event_id: str, active: set) -> Optional[int]:
        if event_id in depths:
            return depths[event_id]
        if event_id in source_event_ids:
            depths[event_id] = 0
            return 0
        if event_id in active:
            depths[event_id] = None
            return None
        parent_id = parent_by_event.get(event_id)
        if parent_id is None or parent_id not in parent_by_event:
            depths[event_id] = None
            return None
        parent_depth = resolve(parent_id, active | {event_id})
        depths[event_id] = None if parent_depth is None else parent_depth + 1
        return depths[event_id]

    for event_id in parent_by_event:
        resolve(event_id, set())
    return depths


def _subtree_size(
    root_id: str,
    children_by_parent: Mapping[str, Sequence[str]],
    *,
    allowed_ids: set,
) -> int:
    visited = set()
    stack = [root_id]
    while stack:
        event_id = stack.pop()
        if event_id in visited or event_id not in allowed_ids:
            continue
        visited.add(event_id)
        stack.extend(children_by_parent.get(event_id, ()))
    return len(visited)


def _distribution_summary(values: Sequence[Real]) -> Mapping[str, Any]:
    numeric = [float(value) for value in values]
    if not numeric:
        return {
            "count": 0,
            "minimum": None,
            "maximum": None,
            "mean": None,
            "median": None,
            "p90": None,
            "p95": None,
            "standard_deviation": None,
            "mean_to_median_ratio": None,
        }
    ordered = sorted(numeric)
    median = statistics.median(ordered)
    return {
        "count": len(ordered),
        "minimum": ordered[0],
        "maximum": ordered[-1],
        "mean": statistics.fmean(ordered),
        "median": median,
        "p90": _quantile(ordered, 0.90),
        "p95": _quantile(ordered, 0.95),
        "standard_deviation": (
            statistics.pstdev(ordered) if len(ordered) > 1 else 0.0
        ),
        "mean_to_median_ratio": (
            statistics.fmean(ordered) / median if median != 0 else None
        ),
    }


def _quantile(ordered: Sequence[float], probability: float) -> float:
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + ((ordered[upper] - ordered[lower]) * fraction)


def _split_disjointness_audit(
    memberships: Mapping[str, Any],
    evidence: Sequence[TargetEvidenceReference],
) -> Mapping[str, Any]:
    population = set(memberships[POPULATION_PRIOR_TRAIN]["cascade_ids"])
    distribution = set(memberships[DISTRIBUTION_SHIFT]["cascade_ids"])
    fit_pairs = _event_membership_pairs(memberships[MAIN_CASE_FIT]["cases"])
    forecast_pairs = _event_membership_pairs(
        memberships[TEMPORAL_FORECAST]["cases"]
    )
    fit_cascades = {cascade_id for cascade_id, _event_id in fit_pairs}
    forecast_cascades = {
        cascade_id for cascade_id, _event_id in forecast_pairs
    }
    holdout_pairs = _event_membership_pairs(
        memberships[CONDITIONAL_HOLDOUT]["cases"]
    )
    holdout_cascades = {
        cascade_id for cascade_id, _event_id in holdout_pairs
    }
    selected_cascades = fit_cascades | forecast_cascades | holdout_cascades

    calibration_evidence = [
        item for item in evidence if item.usage_role == "calibration"
    ]
    evaluation_evidence = [
        item for item in evidence if item.usage_role == "evaluation"
    ]
    lineage_overlap = sorted(
        {item.lineage_id for item in calibration_evidence}
        & {item.lineage_id for item in evaluation_evidence}
    )
    content_overlap = sorted(
        {item.content_hash for item in calibration_evidence}
        & {item.content_hash for item in evaluation_evidence}
    )
    evidence_id_overlap = sorted(
        {item.evidence_id for item in calibration_evidence}
        & {item.evidence_id for item in evaluation_evidence}
    )
    audit = {
        "population_vs_selected_cascade_overlap_count": len(
            population & selected_cascades
        ),
        "population_vs_distribution_cascade_overlap_count": len(
            population & distribution
        ),
        "selected_vs_distribution_cascade_overlap_count": len(
            selected_cascades & distribution
        ),
        "main_fit_vs_forecast_event_overlap_count": len(fit_pairs & forecast_pairs),
        "conditional_holdout_vs_fit_event_overlap_count": len(
            holdout_pairs & fit_pairs
        ),
        "conditional_holdout_vs_forecast_event_overlap_count": len(
            holdout_pairs & forecast_pairs
        ),
        "main_fit_and_forecast_share_only_configured_case_cascades": (
            fit_cascades == forecast_cascades and len(fit_cascades) == 2
        ),
        "calibration_evaluation_evidence_id_overlap_count": len(
            evidence_id_overlap
        ),
        "calibration_evaluation_lineage_overlap_count": len(lineage_overlap),
        "calibration_evaluation_content_hash_overlap_count": len(content_overlap),
    }
    audit["passed"] = (
        all(
            value == 0
            for key, value in audit.items()
            if key.endswith("_count")
        )
        and audit["main_fit_and_forecast_share_only_configured_case_cascades"]
    )
    return audit


def _split_generated_counts(memberships: Mapping[str, Any]) -> Mapping[str, Any]:
    return {
        POPULATION_PRIOR_TRAIN: {
            "cascade_count": len(
                memberships[POPULATION_PRIOR_TRAIN]["cascade_ids"]
            ),
            "event_count": None,
        },
        MAIN_CASE_FIT: {
            "cascade_count": len(memberships[MAIN_CASE_FIT]["cases"]),
            "event_count": sum(
                len(row["event_ids"])
                for row in memberships[MAIN_CASE_FIT]["cases"]
            ),
        },
        TEMPORAL_FORECAST: {
            "cascade_count": len(memberships[TEMPORAL_FORECAST]["cases"]),
            "event_count": sum(
                len(row["event_ids"])
                for row in memberships[TEMPORAL_FORECAST]["cases"]
            ),
        },
        DISTRIBUTION_SHIFT: {
            "cascade_count": len(memberships[DISTRIBUTION_SHIFT]["cascade_ids"]),
            "event_count": None,
        },
        CONDITIONAL_HOLDOUT: {
            "cascade_count": len(memberships[CONDITIONAL_HOLDOUT]["cases"]),
            "event_count": sum(
                len(row["event_ids"])
                for row in memberships[CONDITIONAL_HOLDOUT]["cases"]
            ),
        },
    }


def _event_membership_pairs(cases: Sequence[Mapping[str, Any]]) -> set:
    return {
        (str(row["cascade_id"]), str(event_id))
        for row in cases
        for event_id in row["event_ids"]
    }


def _validate_target_evidence_disjointness(
    evidence: Sequence[TargetEvidenceReference],
) -> None:
    if any(not isinstance(item, TargetEvidenceReference) for item in evidence):
        raise TypeError("target_evidence must contain TargetEvidenceReference items")
    evidence_ids = [item.evidence_id for item in evidence]
    if len(evidence_ids) != len(set(evidence_ids)):
        raise ValueError("target evidence IDs must be unique")
    calibration = [item for item in evidence if item.usage_role == "calibration"]
    evaluation = [item for item in evidence if item.usage_role == "evaluation"]
    calibration_lineages = {item.lineage_id for item in calibration}
    evaluation_lineages = {item.lineage_id for item in evaluation}
    if calibration_lineages & evaluation_lineages:
        raise ValueError(
            "the same target evidence lineage cannot be used in calibration and "
            "evaluation, including redigitizations"
        )
    calibration_hashes = {item.content_hash for item in calibration}
    evaluation_hashes = {item.content_hash for item in evaluation}
    if calibration_hashes & evaluation_hashes:
        raise ValueError(
            "the same target evidence content cannot be used in calibration and "
            "evaluation"
        )


def _assign_local_cascade_ids(
    qualified_keys: Sequence[Tuple[str, str]],
    *,
    salt: str,
) -> Mapping[Tuple[str, str], str]:
    if len(qualified_keys) != len(set(qualified_keys)):
        raise ValueError("dataset-qualified cascade keys must be unique")
    ordered = sorted(
        qualified_keys,
        key=lambda item: _canonical_sha256(
            {
                "namespace": salt,
                "dataset": item[0],
                "raw_source_key": item[1],
            }
        ),
    )
    return {
        item: "cascade_{0:06d}".format(index)
        for index, item in enumerate(ordered, 1)
    }


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validated_edges(edges: Sequence[PropagationEdge]) -> Tuple[PropagationEdge, ...]:
    if isinstance(edges, (str, bytes)) or not isinstance(edges, Sequence):
        raise TypeError("edges must be a sequence")
    result = tuple(edges)
    for edge in result:
        if not isinstance(edge, PropagationEdge):
            raise TypeError("edges must contain PropagationEdge values")
        for node in (edge.parent, edge.child):
            if not math.isfinite(float(node.delay_minutes)):
                raise ValueError("node delays must be finite")
    return result


def _is_root(node: TreeNode) -> bool:
    return node.user_id == "ROOT" and node.tweet_id == "ROOT"


def _validated_checksums(values: Mapping[str, str]) -> Mapping[str, str]:
    if not isinstance(values, Mapping) or not values:
        raise ValueError("source_input_checksums must be a nonempty mapping")
    result = {}
    for logical_name, digest in sorted(values.items()):
        _require_safe_label(str(logical_name), "checksum logical name")
        _require_sha256(str(digest), "source input checksum")
        result[str(logical_name)] = str(digest)
    return result


def _unique_nonempty_strings(values: Sequence[str], label: str) -> Tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError("{} must be a sequence".format(label))
    result = tuple(str(value) for value in values)
    if not result or any(not value for value in result):
        raise ValueError("{} must contain nonempty values".format(label))
    if len(result) != len(set(result)):
        raise ValueError("{} must not contain duplicates".format(label))
    return result


def _require_exact_keys(
    value: Mapping[str, Any],
    expected: Sequence[str],
    label: str,
) -> None:
    if not isinstance(value, Mapping):
        raise TypeError("{} must be a mapping".format(label))
    actual = set(value)
    required = set(expected)
    if actual != required:
        missing = sorted(required - actual)
        extra = sorted(str(item) for item in actual - required)
        raise ValueError(
            "{} must have exact keys; missing={}, unexpected={}".format(
                label, missing, extra
            )
        )


def _assert_sequential_event_ids(
    events: Sequence[SanitizedCascadeEvent],
    label: str,
) -> None:
    expected = [
        "event_{0:06d}".format(index)
        for index in range(1, len(events) + 1)
    ]
    actual = [event.event_id for event in events]
    if actual != expected:
        raise ValueError("{} event IDs are not sequential".format(label))


def _positive_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError("{} must be numeric".format(label))
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError("{} must be finite and positive".format(label))
    return result


def _optional_positive_number(value: Any, label: str) -> Optional[float]:
    if value is None:
        return None
    return _positive_number(value, label)


def _require_safe_label(value: str, label: str) -> None:
    if not isinstance(value, str) or not _SAFE_LABEL.fullmatch(value):
        raise ValueError("{} must be a safe local label".format(label))


def _require_sha256(value: str, label: str) -> None:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError("{} must be a lowercase SHA-256 digest".format(label))


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def _assert_privacy_safe_serialized(payload: Mapping[str, Any]) -> None:
    """Reject identifier-bearing field names from public proxy artifacts."""

    forbidden_keys = {
        "user_id",
        "tweet_id",
        "story_id",
        "source_tweet_id",
        "parent_user_id",
        "parent_tweet_id",
        "source_text",
        "title",
        "url",
        "news_url",
        "raw_source_key",
    }

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            overlap = forbidden_keys & {str(key) for key in value}
            if overlap:
                raise ValueError(
                    "proxy serialization contains forbidden raw fields: {}".format(
                        ", ".join(sorted(overlap))
                    )
                )
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(payload)
