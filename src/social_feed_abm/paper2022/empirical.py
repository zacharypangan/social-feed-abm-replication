"""Evidence-gated empirical validation for the strict paper-2022 workflow.

The observed artifact is intentionally treated as an input, not as proof of a
replication match.  This module validates the preprocessing contract, compares
exactly five chronological simulation curves with the observed hourly curve,
and bootstraps the mean run-level errors.  It does not manufacture an empirical
result when evidence or a paper comparison target is unavailable.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .observed import equation_7_nrmse, paper_rmse, sha256_file, sha256_json


ELIGIBLE_OBSERVED_PROVENANCE = frozenset(
    {"paper_reported", "derived", "author_confirmed"}
)
EMPIRICAL_BOOTSTRAP_REPETITIONS = 5000
FALSE_CASE_NAME = "false_tupac_hiding"
FALSE_CASE_PAPER_ERRORS = {"rmse": 0.18, "nrmse": 0.25}
POPULATION_PROXY_FORMULA = (
    "(simulation_population / simulation_average_degree) * mean_real_followers"
)


def empirical_validation_verdict(
    *,
    config: Any,
    case_name: str,
    chronological_runs: Optional[Sequence[Any]] = None,
    base_seed: int = 2022,
) -> Mapping[str, Any]:
    """Return the empirical-validation outcome for one paper case.

    Absence of a configured artifact preserves the project's fail-closed
    behavior.  Invalid evidence is reported as ``blocked``.  A valid comparison
    returns ``empirical_validation_pass`` except for the false Tupac case, where
    both published error values must also fall inside their corresponding
    bootstrap 95% intervals.  A completed but incompatible Tupac comparison is
    a ``mechanism_pass`` rather than an empirical pass.
    """

    paper_target = (
        dict(FALSE_CASE_PAPER_ERRORS) if case_name == FALSE_CASE_NAME else None
    )
    explicit = _empirical_config(config)
    try:
        artifact_reference = _artifact_reference_for_case(explicit, case_name)
    except ValueError as exc:
        return _verdict(
            case_name=case_name,
            status="blocked",
            reason="Empirical validation evidence is ineligible: {0}".format(exc),
            paper_target=paper_target,
        )
    if artifact_reference is None:
        reason = (
            "Empirical validation is gated until a strict observed_phi.json "
            "artifact with eligible case-specific follower evidence is configured."
        )
        if explicit.get("reason") or explicit.get("note"):
            reason = str(explicit.get("reason") or explicit.get("note"))
        return _verdict(
            case_name=case_name,
            status="blocked",
            reason=reason,
            paper_target=paper_target,
        )

    if chronological_runs is None:
        return _verdict(
            case_name=case_name,
            status="blocked",
            reason=(
                "The observed artifact is configured, but no completed "
                "chronological paper-style runs are available for comparison."
            ),
            paper_target=paper_target,
        )

    try:
        artifact_path, artifact_metadata, observed_phi = _load_observed_phi(
            config=config,
            case_name=case_name,
            artifact_reference=artifact_reference,
        )
        run_metrics = _run_error_metrics(
            case_name=case_name,
            chronological_runs=chronological_runs,
            observed_phi=observed_phi,
        )
        rmse_values = tuple(row["rmse"] for row in run_metrics)
        nrmse_values = tuple(row["nrmse"] for row in run_metrics)
        rmse_seed = _partition_seed(base_seed, case_name, "empirical_rmse")
        nrmse_seed = _partition_seed(base_seed, case_name, "empirical_nrmse")
        rmse_ci = deterministic_mean_bootstrap_ci(
            rmse_values,
            seed=rmse_seed,
        )
        nrmse_ci = deterministic_mean_bootstrap_ci(
            nrmse_values,
            seed=nrmse_seed,
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return _verdict(
            case_name=case_name,
            status="blocked",
            reason="Empirical validation evidence is ineligible: {0}".format(exc),
            paper_target=paper_target,
        )

    actual = {
        "mean_rmse": mean(rmse_values),
        "mean_nrmse": mean(nrmse_values),
    }
    intervals = {
        "rmse": rmse_ci,
        "nrmse": nrmse_ci,
    }
    compatibility = None
    if case_name == FALSE_CASE_NAME:
        compatibility = {
            metric: _target_in_interval(
                FALSE_CASE_PAPER_ERRORS[metric], interval
            )
            for metric, interval in intervals.items()
        }
        if all(compatibility.values()):
            status = "empirical_validation_pass"
            reason = (
                "The strict observed curve was compared with exactly five "
                "chronological runs, and both published false-case errors lie "
                "inside their bootstrap 95% intervals."
            )
        else:
            status = "mechanism_pass"
            incompatible = [
                metric.upper()
                for metric, is_compatible in compatibility.items()
                if not is_compatible
            ]
            reason = (
                "The strict observed comparison completed, but the published "
                "false-case {0} value(s) fall outside the corresponding "
                "bootstrap 95% interval(s)."
            ).format(" and ".join(incompatible))
    else:
        status = "empirical_validation_pass"
        reason = (
            "The eligible strict observed curve was compared with exactly five "
            "chronological runs; the paper reports no case-specific RMSE/NRMSE "
            "target for this case."
        )

    return _verdict(
        case_name=case_name,
        status=status,
        reason=reason,
        paper_target=paper_target,
        actual_effect=actual,
        bootstrap_ci_95=intervals,
        extra={
            "run_count": len(run_metrics),
            "run_errors": list(run_metrics),
            "observed_phi_by_timestep": list(observed_phi),
            "bootstrap_repetitions": EMPIRICAL_BOOTSTRAP_REPETITIONS,
            "bootstrap_seeds": {"rmse": rmse_seed, "nrmse": nrmse_seed},
            "paper_target_compatible": compatibility,
            "observed_artifact": {
                "path": str(artifact_path),
                **artifact_metadata,
            },
        },
    )


def load_observed_phi_evidence(
    *,
    config: Any,
    case_name: str,
) -> Mapping[str, Any]:
    """Load one eligible, ready observed-Phi artifact for calibration.

    This is the public read-only entry point for consumers that need the same
    strict evidence checks as empirical validation but do not yet have
    simulation runs.  It deliberately raises when the case artifact is absent
    or ineligible so a caller can turn that condition into an evidence-blocked
    result without substituting a synthetic objective.
    """

    explicit = _empirical_config(config)
    artifact_reference = _artifact_reference_for_case(explicit, case_name)
    if artifact_reference is None:
        raise ValueError(
            "no case-specific observed_phi artifact is configured for {0}".format(
                case_name
            )
        )
    artifact_path, artifact_metadata, observed_phi = _load_observed_phi(
        config=config,
        case_name=case_name,
        artifact_reference=artifact_reference,
    )
    return {
        "path": str(artifact_path),
        **dict(artifact_metadata),
        "phi_by_timestep": observed_phi,
    }


def deterministic_mean_bootstrap_ci(
    values: Sequence[float],
    *,
    seed: int,
    repetitions: int = EMPIRICAL_BOOTSTRAP_REPETITIONS,
    confidence: float = 0.95,
) -> Tuple[float, float]:
    """Return a deterministic percentile interval for a sample mean."""

    if not values:
        raise ValueError("bootstrap values must not be empty")
    if repetitions < 1:
        raise ValueError("bootstrap repetitions must be positive")
    if not 0.0 < confidence < 1.0:
        raise ValueError("bootstrap confidence must be between zero and one")
    numeric = tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in numeric):
        raise ValueError("bootstrap values must be finite")

    rng = random.Random(int(seed))
    sample_count = len(numeric)
    estimates = []
    for _ in range(repetitions):
        estimates.append(
            mean(numeric[rng.randrange(sample_count)] for _ in range(sample_count))
        )
    estimates.sort()
    tail = (1.0 - confidence) / 2.0
    return (_quantile(estimates, tail), _quantile(estimates, 1.0 - tail))


def _load_observed_phi(
    *,
    config: Any,
    case_name: str,
    artifact_reference: Any,
) -> Tuple[Path, Mapping[str, Any], Tuple[float, ...]]:
    if not isinstance(artifact_reference, Mapping):
        raise ValueError(
            "observed_data.empirical_validation.observed_phi_artifact must be an object"
        )
    provenance = str(
        artifact_reference.get(
            "status", artifact_reference.get("provenance", "")
        )
    )
    if provenance not in ELIGIBLE_OBSERVED_PROVENANCE:
        raise ValueError(
            "observed artifact provenance must be one of {0}; got {1!r}".format(
                ", ".join(sorted(ELIGIBLE_OBSERVED_PROVENANCE)),
                provenance,
            )
        )
    source = artifact_reference.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("observed artifact provenance requires a nonempty source")
    raw_path = artifact_reference.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("observed artifact path must be a nonempty string")
    artifact_path = _resolve_artifact_path(raw_path)
    if not artifact_path.is_file():
        raise ValueError(
            "configured observed artifact does not exist: {0}".format(artifact_path)
        )

    expected_file_sha = artifact_reference.get("sha256")
    actual_file_sha = sha256_file(artifact_path)
    if expected_file_sha is not None:
        expected_file_sha = _validated_sha256(expected_file_sha, "sha256")
        if actual_file_sha != expected_file_sha:
            raise ValueError("observed artifact SHA-256 checksum does not match")

    payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("observed artifact must contain a JSON object")
    expected_canonical_sha = artifact_reference.get("canonical_json_sha256")
    actual_canonical_sha = sha256_json(payload)
    if expected_canonical_sha is not None:
        expected_canonical_sha = _validated_sha256(
            expected_canonical_sha, "canonical_json_sha256"
        )
        if actual_canonical_sha != expected_canonical_sha:
            raise ValueError(
                "observed artifact canonical JSON checksum does not match"
            )

    observed_phi = _validate_observed_payload(
        config=config,
        case_name=case_name,
        payload=payload,
    )
    return (
        artifact_path,
        {
            "track": payload["track"],
            "artifact_kind": payload["artifact_kind"],
            "provenance_status": provenance,
            "source": source,
            "sha256": actual_file_sha,
            "canonical_json_sha256": actual_canonical_sha,
        },
        observed_phi,
    )


def _validate_observed_payload(
    *,
    config: Any,
    case_name: str,
    payload: Mapping[str, Any],
) -> Tuple[float, ...]:
    if payload.get("track") != "paper_literal":
        raise ValueError(
            "observed artifact track must be 'paper_literal'; proxy artifacts "
            "are not eligible for strict empirical validation"
        )
    if payload.get("artifact_kind") != "strict_observed_phi":
        raise ValueError(
            "observed artifact artifact_kind must be 'strict_observed_phi'"
        )
    if payload.get("case_name") != case_name:
        raise ValueError("observed artifact case_name does not match the selected case")
    if payload.get("status") != "ready":
        raise ValueError("observed artifact status must be 'ready'")
    if payload.get("population_proxy_formula") != POPULATION_PROXY_FORMULA:
        raise ValueError("observed artifact does not use the strict population proxy")

    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise ValueError("observed artifact result must be an object")
    if result.get("case_name") != case_name:
        raise ValueError("observed artifact result case_name does not match")
    if result.get("status") != "ready" or result.get("blocker") is not None:
        raise ValueError("observed artifact result must be ready and unblocked")

    selected_case = getattr(config, "case", None)
    expected_horizon = getattr(selected_case, "timesteps", None)
    if isinstance(expected_horizon, bool) or not isinstance(expected_horizon, int):
        raise ValueError("selected case must define an integer timestep horizon")
    if result.get("horizon_hours") != expected_horizon:
        raise ValueError(
            "observed artifact horizon does not match the selected case timesteps"
        )

    population_inputs = payload.get("population_inputs")
    if not isinstance(population_inputs, Mapping):
        raise ValueError("observed artifact population_inputs must be an object")
    follower_status = str(population_inputs.get("mean_real_followers_status", ""))
    if follower_status not in ELIGIBLE_OBSERVED_PROVENANCE:
        raise ValueError("mean follower evidence provenance is not eligible")
    simulation_population = _finite_positive(
        population_inputs.get("simulation_population"),
        "population_inputs.simulation_population",
    )
    simulation_degree = _finite_positive(
        population_inputs.get("simulation_average_degree"),
        "population_inputs.simulation_average_degree",
    )
    mean_followers = _finite_positive(
        population_inputs.get("mean_real_followers"),
        "population_inputs.mean_real_followers",
    )
    artifact_follower_source = population_inputs.get(
        "mean_real_followers_source"
    )
    if (
        not isinstance(artifact_follower_source, str)
        or not artifact_follower_source.strip()
    ):
        raise ValueError(
            "observed artifact mean follower evidence requires a nonempty source"
        )
    (
        configured_followers,
        configured_follower_status,
        configured_follower_source,
    ) = _configured_mean_followers(config, case_name)
    if not math.isclose(
        mean_followers, configured_followers, rel_tol=1e-12, abs_tol=0.0
    ):
        raise ValueError(
            "observed artifact mean follower count does not match config evidence"
        )
    if follower_status != configured_follower_status:
        raise ValueError(
            "observed artifact mean follower provenance does not match config evidence"
        )
    if artifact_follower_source.strip() != configured_follower_source:
        raise ValueError(
            "observed artifact mean follower source does not match config evidence"
        )
    if simulation_population != float(getattr(config, "n_agents")):
        raise ValueError("observed artifact simulation population does not match config")
    if simulation_degree != float(getattr(config, "average_node_degree")):
        raise ValueError("observed artifact average degree does not match config")
    expected_proxy = simulation_population / simulation_degree * mean_followers
    population_proxy = _finite_positive(
        result.get("population_proxy"), "result.population_proxy"
    )
    if not math.isclose(population_proxy, expected_proxy, rel_tol=1e-12, abs_tol=0.0):
        raise ValueError("observed artifact population proxy is inconsistent")

    rows = result.get("rows")
    if not isinstance(rows, list) or len(rows) != expected_horizon:
        raise ValueError(
            "observed artifact rows must contain exactly one row per case hour"
        )
    values = []
    for expected_hour, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError("each observed artifact row must be an object")
        hour = row.get("hour")
        if isinstance(hour, bool) or not isinstance(hour, int) or hour != expected_hour:
            raise ValueError(
                "observed artifact hours must be contiguous from zero through horizon-1"
            )
        event_count = row.get("event_count")
        if (
            isinstance(event_count, bool)
            or not isinstance(event_count, int)
            or event_count < 0
        ):
            raise ValueError("observed artifact event_count must be non-negative")
        phi = row.get("phi")
        if phi is None:
            raise ValueError("observed artifact Phi values must not be null")
        phi_value = _finite_nonnegative(phi, "rows[].phi")
        expected_phi = event_count / population_proxy
        if not math.isclose(phi_value, expected_phi, rel_tol=1e-12, abs_tol=1e-15):
            raise ValueError("observed artifact Phi is inconsistent with event counts")
        values.append(phi_value)
    return tuple(values)


def _run_error_metrics(
    *,
    case_name: str,
    chronological_runs: Sequence[Any],
    observed_phi: Sequence[float],
) -> Tuple[Mapping[str, float], ...]:
    if len(chronological_runs) != 5:
        raise ValueError(
            "empirical validation requires exactly five chronological runs"
        )
    rows = []
    for run_index, run in enumerate(chronological_runs):
        if getattr(run, "case_name", None) != case_name:
            raise ValueError("chronological run case_name does not match observed data")
        if getattr(run, "feed_algorithm", None) != "chronological":
            raise ValueError("empirical validation accepts chronological runs only")
        simulated_phi = tuple(getattr(run, "phi_by_timestep", ()))
        if len(simulated_phi) != len(observed_phi):
            raise ValueError(
                "chronological simulation and observed Phi horizons must match"
            )
        rows.append(
            {
                "run_index": run_index,
                "rmse": paper_rmse(observed_phi, simulated_phi),
                "nrmse": equation_7_nrmse(observed_phi, simulated_phi),
            }
        )
    return tuple(rows)


def _empirical_config(config: Any) -> Mapping[str, Any]:
    observed = getattr(config, "observed_data", {})
    if not isinstance(observed, Mapping):
        return {}
    explicit = observed.get("empirical_validation", {})
    return explicit if isinstance(explicit, Mapping) else {}


def _configured_mean_followers(
    config: Any, case_name: str
) -> Tuple[float, str, str]:
    observed = getattr(config, "observed_data", {})
    if not isinstance(observed, Mapping):
        raise ValueError("observed_data must be an object")
    by_case = observed.get("mean_real_followers_by_case")
    if not isinstance(by_case, Mapping):
        raise ValueError(
            "observed_data.mean_real_followers_by_case must be configured"
        )
    evidence = by_case.get(case_name)
    if not isinstance(evidence, Mapping):
        raise ValueError(
            "case-specific mean follower evidence must be configured"
        )
    status = str(evidence.get("status", ""))
    if status not in ELIGIBLE_OBSERVED_PROVENANCE:
        raise ValueError(
            "case-specific mean follower evidence provenance is not eligible"
        )
    raw_source = evidence.get("source")
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise ValueError(
            "case-specific mean follower evidence requires a nonempty source"
        )
    source = raw_source.strip()
    return (
        _finite_positive(
            evidence.get("value"),
            "observed_data.mean_real_followers_by_case.{0}.value".format(
                case_name
            ),
        ),
        status,
        source,
    )


def _artifact_reference_for_case(
    explicit: Mapping[str, Any], case_name: str
) -> Any:
    by_case = explicit.get(
        "observed_phi_artifacts",
        explicit.get("observed_phi_artifact_by_case"),
    )
    if by_case is not None:
        if not isinstance(by_case, Mapping):
            raise ValueError(
                "observed_data.empirical_validation.observed_phi_artifacts "
                "must be an object keyed by case_name"
            )
        return by_case.get(case_name)
    return explicit.get("observed_phi_artifact")


def _resolve_artifact_path(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if path.is_absolute():
        return path.resolve()
    repository_root = Path(__file__).resolve().parents[3]
    return (repository_root / path).resolve()


def _partition_seed(base_seed: int, case_name: str, metric: str) -> int:
    payload = "{0}:empirical:{1}:{2}".format(base_seed, case_name, metric).encode(
        "utf-8"
    )
    return int.from_bytes(hashlib.sha256(payload).digest()[:4], "big")


def _target_in_interval(
    target: float, interval: Tuple[float, float]
) -> bool:
    lower, upper = interval
    return (
        lower <= target <= upper
        or math.isclose(target, lower, rel_tol=1e-12, abs_tol=1e-15)
        or math.isclose(target, upper, rel_tol=1e-12, abs_tol=1e-15)
    )


def _quantile(sorted_values: Sequence[float], probability: float) -> float:
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = probability * (len(sorted_values) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(sorted_values[lower])
    fraction = position - lower
    return float(
        sorted_values[lower]
        + fraction * (sorted_values[upper] - sorted_values[lower])
    )


def _validated_sha256(value: Any, field: str) -> str:
    normalized = str(value).lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise ValueError("{0} must be a lowercase SHA-256 digest".format(field))
    return normalized


def _finite_positive(value: Any, field: str) -> float:
    numeric = _finite_nonnegative(value, field)
    if numeric <= 0.0:
        raise ValueError("{0} must be positive".format(field))
    return numeric


def _finite_nonnegative(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError("{0} must be a finite number".format(field))
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        raise ValueError("{0} must be a finite number".format(field))
    if not math.isfinite(numeric) or numeric < 0.0:
        raise ValueError("{0} must be finite and non-negative".format(field))
    return numeric


def _verdict(
    *,
    case_name: str,
    status: str,
    reason: str,
    paper_target: Optional[Mapping[str, float]],
    actual_effect: Optional[Mapping[str, float]] = None,
    bootstrap_ci_95: Optional[Mapping[str, Tuple[float, float]]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Mapping[str, Any]:
    result: Dict[str, Any] = {
        "case_name": case_name,
        "feed_algorithm": "chronological",
        "metric": "empirical_validation",
        "paper_table": None,
        "paper_target": paper_target,
        "actual_effect": actual_effect,
        "bootstrap_ci_95": bootstrap_ci_95,
        "status": status,
        "reason": reason,
    }
    if extra:
        result.update(extra)
    return result
