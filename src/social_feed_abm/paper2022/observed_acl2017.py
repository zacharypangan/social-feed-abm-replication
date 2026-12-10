"""Create privacy-conscious strict observed-Phi artifacts from one ACL2017 tree.

This bridge deliberately does not reuse the legacy Phase 2 denominator or emit
raw tweet/user identifiers.  It reads only the configured case tree (plus the
dataset indexes used to validate the case), replaces event identifiers with
stable local sequence labels, and records checksums instead of raw contents.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

from social_feed_abm.acl2017 import (
    PropagationEdge,
    parse_label_file,
    parse_source_tweets,
    parse_tree_file,
)

from .observed import (
    EvidenceBlocker,
    ObservedPhiResult,
    PaperObservedEvent,
    checksums_for_paths,
    reconstruct_hourly_phi,
    sha256_file,
    sha256_json,
)


ELIGIBLE_EVIDENCE_STATUSES = {
    "paper_reported",
    "derived",
    "author_confirmed",
}


@dataclass(frozen=True)
class Acl2017PreprocessingResult:
    """Result metadata returned after the create-only artifacts are written."""

    case_name: str
    status: str
    output_directory: Path
    artifact_paths: Tuple[Path, ...]
    blockers: Tuple[EvidenceBlocker, ...]

    @property
    def exit_code(self) -> int:
        """Use the strict workflow's completed/blocked process convention."""

        return 0 if self.status == "ready" else 2


def preprocess_acl2017_case(
    *,
    config_path: Path,
    case_name: str,
    output_directory: Path,
    repository_root: Optional[Path] = None,
    dataset_directory: Optional[Path] = None,
) -> Acl2017PreprocessingResult:
    """Preprocess exactly one configured case and write create-only JSON.

    ``dataset_directory`` is primarily useful for an explicitly supplied local
    dataset or the synthetic test fixture.  Without it, the location comes
    from ``observed_data.dataset_root`` and the conventional ``twitter15``
    child directory is resolved when necessary.
    """

    config_path = Path(config_path).resolve()
    output_directory = Path(output_directory).resolve()
    repository_root = (
        Path(repository_root).resolve()
        if repository_root is not None
        else config_path.parent.parent.resolve()
    )
    config = _load_json_object(config_path)
    _validate_strict_profile(config)
    selected_case = _select_case(config, case_name)

    observed_config = _mapping(config.get("observed_data"), "observed_data")
    resolved_dataset_directory = _resolve_dataset_directory(
        observed_config=observed_config,
        repository_root=repository_root,
        dataset_directory=dataset_directory,
    )
    paths = _case_input_paths(
        resolved_dataset_directory, str(selected_case["story_id"])
    )
    _validate_case_indexes(selected_case, paths)
    edges = parse_tree_file(paths["case_tree"])
    events = _sanitized_events(edges)

    horizon_hours = _eligible_positive_int(
        selected_case.get("timesteps"), "cases[].timesteps"
    )
    simulation = _mapping(config.get("simulation"), "simulation")
    simulation_population = _eligible_positive_number(
        simulation.get("n_agents"), "simulation.n_agents"
    )
    simulation_average_degree = _eligible_positive_number(
        simulation.get("average_node_degree"),
        "simulation.average_node_degree",
    )
    time_bin_minutes = _eligible_positive_number(
        simulation.get("time_bin_minutes"), "simulation.time_bin_minutes"
    )
    if simulation_population != 1000 or simulation_average_degree != 100:
        raise ValueError(
            "paper_literal observed scaling requires Table 2 values "
            "n_agents=1000 and average_node_degree=100"
        )
    if time_bin_minutes != 60:
        raise ValueError("paper_literal observed preprocessing requires hourly bins")

    (
        mean_followers,
        follower_status,
        follower_source,
        follower_blocker,
    ) = _mean_followers(
        observed_config, case_name
    )
    observed_result = reconstruct_hourly_phi(
        case_name=case_name,
        events=events,
        horizon_hours=horizon_hours,
        mean_real_followers=mean_followers,
        simulation_population=int(simulation_population),
        simulation_average_degree=simulation_average_degree,
    )
    if follower_blocker is not None:
        observed_result = replace(observed_result, blocker=follower_blocker)
    blockers = (
        (observed_result.blocker,) if observed_result.blocker is not None else ()
    )
    counts = _audit_counts(observed_result)
    events_payload = _events_payload(
        case_name=case_name,
        label=str(selected_case["label"]),
        events=events,
        horizon_hours=horizon_hours,
        counts=counts,
    )
    phi_payload = {
        "schema_version": "1.0",
        "track": "paper_literal",
        "artifact_kind": "strict_observed_phi",
        "case_name": case_name,
        "status": observed_result.status,
        "population_proxy_formula": (
            "(simulation_population / simulation_average_degree) "
            "* mean_real_followers"
        ),
        "population_inputs": {
            "simulation_population": int(simulation_population),
            "simulation_average_degree": simulation_average_degree,
            "mean_real_followers_status": follower_status,
            "mean_real_followers": mean_followers,
            "mean_real_followers_source": follower_source,
        },
        "result": observed_result.to_dict(),
    }
    raw_input_checksums = checksums_for_paths(paths)
    manifest_payload = {
        "schema_version": "1.0",
        "track": "paper_literal",
        "artifact_kind": "strict_observed_manifest",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "profile": "paper_literal",
        "case_name": case_name,
        "case_label": str(selected_case["label"]),
        "status": observed_result.status,
        "blockers": [blocker.to_dict() for blocker in blockers],
        "identifier_policy": (
            "Raw tweet and user identifiers are omitted; event identifiers are "
            "local event_XXXXXX sequence labels."
        ),
        "raw_data_policy": (
            "Raw ACL2017 records remain local and are represented only by "
            "named SHA-256 checksums."
        ),
        "source_count_policy": "count_once",
        "horizon_policy": "exclude events with hour >= configured timesteps",
        "counts": counts,
        "input_checksums": {
            "algorithm": "sha256",
            "configuration": sha256_file(config_path),
            "raw_acl2017": raw_input_checksums,
        },
        "artifacts": {
            "sanitized_events.json": sha256_json(events_payload),
            "observed_phi.json": sha256_json(phi_payload),
        },
        "artifact_hash_kind": "canonical_json_sha256",
    }

    artifact_paths = _write_create_only_artifacts(
        output_directory,
        (
            ("sanitized_events.json", events_payload),
            ("observed_phi.json", phi_payload),
            ("manifest.json", manifest_payload),
        ),
    )
    return Acl2017PreprocessingResult(
        case_name=case_name,
        status=observed_result.status,
        output_directory=output_directory,
        artifact_paths=artifact_paths,
        blockers=blockers,
    )


def _load_json_object(path: Path) -> Mapping[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    return _mapping(value, str(path))


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("{0} must be an object".format(field))
    return value


def _validate_strict_profile(config: Mapping[str, Any]) -> None:
    if config.get("profile") != "paper_literal" or config.get("strict") is not True:
        raise ValueError(
            "strict ACL2017 preprocessing requires profile=paper_literal and strict=true"
        )


def _select_case(
    config: Mapping[str, Any], case_name: str
) -> Mapping[str, Any]:
    if not case_name:
        raise ValueError("case_name must not be empty")
    cases = config.get("cases")
    if not isinstance(cases, list):
        raise ValueError("cases must be a list")
    selected = [case for case in cases if case.get("case_name") == case_name]
    if len(selected) != 1:
        raise ValueError(
            "case_name must identify exactly one configured case: {0}".format(
                case_name
            )
        )
    case = _mapping(selected[0], "cases[]")
    for field in ("story_id", "label", "timesteps"):
        if field not in case:
            raise ValueError("configured case is missing {0}".format(field))
    story_id = str(case["story_id"])
    if not story_id or Path(story_id).name != story_id or story_id in {".", ".."}:
        raise ValueError("configured story_id is not a safe filename component")
    return case


def _resolve_dataset_directory(
    *,
    observed_config: Mapping[str, Any],
    repository_root: Path,
    dataset_directory: Optional[Path],
) -> Path:
    if dataset_directory is not None:
        candidate = Path(dataset_directory)
        if not candidate.is_absolute():
            candidate = repository_root / candidate
    else:
        configured_root = observed_config.get("dataset_root")
        if not isinstance(configured_root, str) or not configured_root:
            raise ValueError("observed_data.dataset_root must be configured")
        candidate = Path(configured_root)
        if not candidate.is_absolute():
            candidate = repository_root / candidate

    candidate = candidate.resolve()
    if not (candidate / "tree").is_dir() and (candidate / "twitter15").is_dir():
        candidate = (candidate / "twitter15").resolve()
    for required in ("label.txt", "source_tweets.txt", "tree"):
        if not (candidate / required).exists():
            raise FileNotFoundError(candidate / required)
    return candidate


def _case_input_paths(dataset_directory: Path, story_id: str) -> dict:
    tree_path = (dataset_directory / "tree" / (story_id + ".txt")).resolve()
    tree_root = (dataset_directory / "tree").resolve()
    if tree_path.parent != tree_root:
        raise ValueError("configured story_id resolved outside the tree directory")
    paths = {
        "case_tree": tree_path,
        "labels": (dataset_directory / "label.txt").resolve(),
        "source_tweets": (dataset_directory / "source_tweets.txt").resolve(),
    }
    for path in paths.values():
        if not path.is_file():
            raise FileNotFoundError(path)
    return paths


def _validate_case_indexes(
    selected_case: Mapping[str, Any], paths: Mapping[str, Path]
) -> None:
    story_id = str(selected_case["story_id"])
    labels = parse_label_file(paths["labels"])
    if story_id not in labels:
        raise KeyError("configured story is absent from label.txt")
    if labels[story_id] != str(selected_case["label"]):
        raise ValueError("configured case label does not match ACL2017 label.txt")
    sources = parse_source_tweets(paths["source_tweets"])
    if story_id not in sources:
        raise KeyError("configured story is absent from source_tweets.txt")


def _sanitized_events(edges: Sequence[PropagationEdge]) -> Tuple[PaperObservedEvent, ...]:
    return tuple(
        PaperObservedEvent(
            event_id="event_{0:06d}".format(index),
            delay_minutes=edge.child.delay_minutes,
            event_type=(
                "source"
                if edge.parent.user_id == "ROOT" and edge.parent.tweet_id == "ROOT"
                else "propagation"
            ),
        )
        for index, edge in enumerate(edges, 1)
    )


def _eligible_positive_int(value: Any, field: str) -> int:
    resolved = _eligible_positive_number(value, field)
    if not float(resolved).is_integer():
        raise ValueError("{0} must be an integer".format(field))
    return int(resolved)


def _eligible_positive_number(value: Any, field: str) -> float:
    evidence = _mapping(value, field)
    status = evidence.get("status")
    if status not in ELIGIBLE_EVIDENCE_STATUSES:
        raise ValueError(
            "{0} must have paper_reported, derived, or author_confirmed evidence"
            .format(field)
        )
    raw_value = evidence.get("value")
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise ValueError("{0}.value must be numeric".format(field))
    if raw_value <= 0:
        raise ValueError("{0}.value must be positive".format(field))
    return float(raw_value)


def _mean_followers(
    observed_config: Mapping[str, Any], case_name: str
) -> Tuple[
    Optional[float],
    str,
    Optional[str],
    Optional[EvidenceBlocker],
]:
    by_case = _mapping(
        observed_config.get("mean_real_followers_by_case"),
        "observed_data.mean_real_followers_by_case",
    )
    evidence = by_case.get(case_name)
    if not isinstance(evidence, Mapping):
        return None, "unresolved", None, None
    status = str(evidence.get("status", "unresolved"))
    raw_value = evidence.get("value")
    raw_source = evidence.get("source")
    source = (
        raw_source.strip()
        if isinstance(raw_source, str) and raw_source.strip()
        else None
    )
    if status not in ELIGIBLE_EVIDENCE_STATUSES or raw_value is None:
        return None, status, source, None
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise ValueError("mean_real_followers value must be numeric")
    value = float(raw_value)
    if value <= 0:
        raise ValueError("mean_real_followers value must be positive")
    if source is None:
        return (
            None,
            "unresolved",
            None,
            EvidenceBlocker(
                code="missing_mean_real_followers_source",
                field=(
                    "observed_data.mean_real_followers_by_case."
                    "{0}.source".format(case_name)
                ),
                message=(
                    "A nonempty source is required for the case-specific mean "
                    "follower value; strict observed Phi cannot treat an "
                    "unattributed number as eligible evidence."
                ),
            ),
        )
    return value, status, source, None


def _audit_counts(result: ObservedPhiResult) -> dict:
    return {
        "raw_tree_edge_count": result.total_event_count,
        "sanitized_event_count": result.total_event_count,
        "source_records_before_deduplication": result.source_event_count,
        "source_records_counted": result.counted_source_event_count,
        "duplicate_source_records_excluded": result.duplicate_source_event_count,
        "events_within_horizon_after_source_policy": result.counted_event_count,
        "events_excluded_by_horizon": result.out_of_horizon_event_count,
        "hourly_rows_after_padding": len(result.rows),
    }


def _events_payload(
    *,
    case_name: str,
    label: str,
    events: Sequence[PaperObservedEvent],
    horizon_hours: int,
    counts: Mapping[str, int],
) -> dict:
    source_seen = False
    rows = []
    for event in sorted(events, key=lambda item: (item.delay_minutes, item.event_id)):
        hour = int(event.delay_minutes // 60)
        if hour >= horizon_hours:
            disposition = "excluded_outside_case_horizon"
        elif event.event_type == "source" and source_seen:
            disposition = "excluded_duplicate_source"
        else:
            disposition = "counted"
            if event.event_type == "source":
                source_seen = True
        rows.append(
            {
                "event_id": event.event_id,
                "event_type": event.event_type,
                "delay_minutes": event.delay_minutes,
                "hour": hour,
                "disposition": disposition,
            }
        )
    return {
        "schema_version": "1.0",
        "case_name": case_name,
        "case_label": label,
        "identifier_policy": "local_sequence_labels_only",
        "counts": dict(counts),
        "events": rows,
    }


def _write_create_only_artifacts(
    output_directory: Path,
    artifacts: Sequence[Tuple[str, Mapping[str, Any]]],
) -> Tuple[Path, ...]:
    output_directory.mkdir(parents=True, exist_ok=False)
    paths = []
    for filename, payload in artifacts:
        path = output_directory / filename
        with path.open("x", encoding="utf-8") as destination:
            json.dump(payload, destination, indent=2, sort_keys=True, allow_nan=False)
            destination.write("\n")
        paths.append(path)
    return tuple(paths)
