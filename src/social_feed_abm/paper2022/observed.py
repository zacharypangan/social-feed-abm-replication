"""Observed-data helpers for the strict paper-2022 replication path.

The original paper scales real cascade counts with a case-specific population
proxy.  These helpers keep that calculation separate from the legacy Phase 2
approximation and fail closed when the required follower metadata is absent.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple


EVIDENCE_STATUSES = {
    "paper_reported",
    "derived",
    "author_confirmed",
    "assumed",
    "unresolved",
}


@dataclass(frozen=True)
class EvidenceBlocker:
    """A machine-readable reason an evidence-dependent calculation is blocked."""

    code: str
    field: str
    message: str
    status: str = "unresolved"
    required_for: Tuple[str, ...] = ("observed_phi", "empirical_validation")

    def __post_init__(self) -> None:
        if self.status not in EVIDENCE_STATUSES:
            raise ValueError("invalid evidence status: {0}".format(self.status))

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PaperObservedEvent:
    """One source or propagation event used to reconstruct observed Phi."""

    event_id: str
    delay_minutes: float
    event_type: str

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("event_id must not be empty")
        if self.delay_minutes < 0:
            raise ValueError("delay_minutes must be non-negative")
        if self.event_type not in {"source", "propagation"}:
            raise ValueError("event_type must be 'source' or 'propagation'")


@dataclass(frozen=True)
class ExcludedObservedEvent:
    """An event omitted because it falls outside the configured case horizon."""

    event_id: str
    delay_minutes: float
    hour: int
    event_type: str
    reason: str = "outside_case_horizon"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ObservedPhiRow:
    """One hourly observed count and its scaled Phi value, when available."""

    hour: int
    event_count: int
    phi: Optional[float]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ObservedPhiResult:
    """Observed hourly Phi plus complete inclusion and exclusion accounting."""

    case_name: str
    status: str
    horizon_hours: int
    population_proxy: Optional[float]
    total_event_count: int
    counted_event_count: int
    source_event_count: int
    counted_source_event_count: int
    duplicate_source_event_count: int
    out_of_horizon_event_count: int
    rows: Tuple[ObservedPhiRow, ...]
    out_of_horizon_events: Tuple[ExcludedObservedEvent, ...]
    duplicate_source_event_ids: Tuple[str, ...]
    blocker: Optional[EvidenceBlocker] = None

    def to_dict(self) -> dict:
        return {
            "case_name": self.case_name,
            "status": self.status,
            "horizon_hours": self.horizon_hours,
            "population_proxy": self.population_proxy,
            "total_event_count": self.total_event_count,
            "counted_event_count": self.counted_event_count,
            "source_event_count": self.source_event_count,
            "counted_source_event_count": self.counted_source_event_count,
            "duplicate_source_event_count": self.duplicate_source_event_count,
            "out_of_horizon_event_count": self.out_of_horizon_event_count,
            "rows": [row.to_dict() for row in self.rows],
            "out_of_horizon_events": [
                event.to_dict() for event in self.out_of_horizon_events
            ],
            "duplicate_source_event_ids": list(self.duplicate_source_event_ids),
            "blocker": self.blocker.to_dict() if self.blocker else None,
        }


def case_population_proxy(
    simulation_population: int,
    simulation_average_degree: float,
    mean_real_followers: float,
) -> float:
    """Return ``(simulation population / degree) * mean real followers``."""

    if simulation_population <= 0:
        raise ValueError("simulation_population must be positive")
    if simulation_average_degree <= 0:
        raise ValueError("simulation_average_degree must be positive")
    if mean_real_followers <= 0:
        raise ValueError("mean_real_followers must be positive")
    return (
        float(simulation_population)
        / float(simulation_average_degree)
        * float(mean_real_followers)
    )


def missing_follower_metadata_blocker(case_name: str) -> EvidenceBlocker:
    """Describe the strict-data blocker for a case lacking follower metadata."""

    return EvidenceBlocker(
        code="missing_mean_real_followers",
        field="observed_data.mean_real_followers_by_case.{0}".format(case_name),
        message=(
            "Mean real follower count is required for the paper's case-specific "
            "population proxy; empirical validation cannot use a fixed simulated "
            "population denominator."
        ),
    )


def reconstruct_hourly_phi(
    case_name: str,
    events: Sequence[PaperObservedEvent],
    horizon_hours: int,
    mean_real_followers: Optional[float],
    simulation_population: int = 1000,
    simulation_average_degree: float = 100.0,
) -> ObservedPhiResult:
    """Count source once, audit horizon exclusions, and scale hourly Phi.

    A missing ``mean_real_followers`` value does not fall back to 1,000.  Event
    counts and exclusions are still returned, while ``phi`` is ``None`` and the
    result carries a structured evidence blocker.
    """

    if not case_name:
        raise ValueError("case_name must not be empty")
    if horizon_hours <= 0:
        raise ValueError("horizon_hours must be positive")

    counts = Counter()  # type: Counter[int]
    source_event_count = 0
    counted_source_event_count = 0
    counted_event_count = 0
    duplicate_source_ids = []  # type: list[str]
    excluded = []  # type: list[ExcludedObservedEvent]

    ordered_events = sorted(events, key=lambda event: (event.delay_minutes, event.event_id))
    for event in ordered_events:
        hour = int(event.delay_minutes // 60)
        if event.event_type == "source":
            source_event_count += 1

        if hour >= horizon_hours:
            excluded.append(
                ExcludedObservedEvent(
                    event_id=event.event_id,
                    delay_minutes=event.delay_minutes,
                    hour=hour,
                    event_type=event.event_type,
                )
            )
            continue

        if event.event_type == "source":
            if counted_source_event_count:
                duplicate_source_ids.append(event.event_id)
                continue
            counted_source_event_count = 1

        counts[hour] += 1
        counted_event_count += 1

    blocker = None  # type: Optional[EvidenceBlocker]
    population_proxy = None  # type: Optional[float]
    if mean_real_followers is None:
        blocker = missing_follower_metadata_blocker(case_name)
    else:
        population_proxy = case_population_proxy(
            simulation_population=simulation_population,
            simulation_average_degree=simulation_average_degree,
            mean_real_followers=mean_real_followers,
        )

    rows = tuple(
        ObservedPhiRow(
            hour=hour,
            event_count=counts[hour],
            phi=(
                counts[hour] / population_proxy
                if population_proxy is not None
                else None
            ),
        )
        for hour in range(horizon_hours)
    )
    return ObservedPhiResult(
        case_name=case_name,
        status="blocked" if blocker else "ready",
        horizon_hours=horizon_hours,
        population_proxy=population_proxy,
        total_event_count=len(events),
        counted_event_count=counted_event_count,
        source_event_count=source_event_count,
        counted_source_event_count=counted_source_event_count,
        duplicate_source_event_count=len(duplicate_source_ids),
        out_of_horizon_event_count=len(excluded),
        rows=rows,
        out_of_horizon_events=tuple(excluded),
        duplicate_source_event_ids=tuple(duplicate_source_ids),
        blocker=blocker,
    )


def paper_rmse(
    observed_phi: Sequence[float], simulated_phi: Sequence[float]
) -> float:
    """Return strict paper-style RMSE for equal, non-empty finite series."""

    observed, simulated = _validated_phi_pair(observed_phi, simulated_phi)
    squared_error = sum(
        (observed_value - simulated_value) ** 2
        for observed_value, simulated_value in zip(observed, simulated)
    )
    return math.sqrt(squared_error / len(observed))


def equation_7_nrmse(
    observed_phi: Sequence[float], simulated_phi: Sequence[float]
) -> float:
    """Return Equation 7 NRMSE using the *simulated* Phi range.

    The legacy metric normalizes by the observed range.  The paper describes
    ``Phi_max`` and ``Phi_min`` over the simulation timesteps, so the strict
    path intentionally uses ``max(simulated_phi) - min(simulated_phi)`` and
    refuses a zero-width range instead of manufacturing a zero error.
    """

    observed, simulated = _validated_phi_pair(observed_phi, simulated_phi)
    simulated_range = max(simulated) - min(simulated)
    if simulated_range == 0:
        raise ValueError(
            "Equation 7 NRMSE is undefined when simulated Phi has zero range"
        )
    return paper_rmse(observed, simulated) / simulated_range


def _validated_phi_pair(
    observed_phi: Sequence[float], simulated_phi: Sequence[float]
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    if len(observed_phi) != len(simulated_phi):
        raise ValueError("observed and simulated Phi must have equal length")
    if not observed_phi:
        raise ValueError("observed and simulated Phi must not be empty")

    observed = tuple(float(value) for value in observed_phi)
    simulated = tuple(float(value) for value in simulated_phi)
    if not all(math.isfinite(value) for value in observed + simulated):
        raise ValueError("observed and simulated Phi must contain finite values")
    return observed, simulated


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Return the lowercase SHA-256 digest of a file without loading it at once."""

    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while True:
            chunk = source.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    """Return SHA-256 for canonical UTF-8 JSON, independent of key order."""

    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def checksums_for_paths(paths: Mapping[str, Path]) -> dict:
    """Return deterministically ordered SHA-256 checksums for named inputs."""

    return {name: sha256_file(paths[name]) for name in sorted(paths)}
