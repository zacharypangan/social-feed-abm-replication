"""Executable, evidence-gated independent recalibration for the two main cases.

This module connects the transparent surrogate search in ``calibration.py`` to
strict observed-Phi artifacts and chronological Paper-2022 simulations.  It is
an independent recalibration workflow, not a reconstruction of the authors'
unpublished optimizer.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, replace
from numbers import Real
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .calibration import (
    CALIBRATION_CASE_NAMES,
    CALIBRATION_PARAMETER_NAMES,
    IndependentRecalibrationResult,
    run_independent_recalibration,
    validate_calibration_bounds,
)
from .empirical import load_observed_phi_evidence
from .model import initialize_paper_world, run_paper2022
from .schema import (
    EvidenceItem,
    Paper2022Config,
    PAPER_CASE_VALUES,
    PAPER_SIMULATION_VALUES,
    ProbabilityParameters,
    StrictConfigurationBlocked,
    WorldSeeds,
)


RECALIBRATION_OBJECTIVE = "mse_timestep_mean_chronological_phi"
RECALIBRATION_RUN_COUNT = 5
_CASE_ROLES = {
    "false_tupac_hiding": "main_false",
    "nonrumor_justin_bieber_loving_himself": "main_non_false",
}
_CASE_IDENTITIES = {
    "false_tupac_hiding": {
        "story_id": "505369323922522113",
        "label": "false",
    },
    "nonrumor_justin_bieber_loving_himself": {
        "story_id": "692812029611089920",
        "label": "non-rumor",
    },
}
_STANDARD_DEVIATION_FIELDS = {
    "p_online_standard_deviation",
    "p_reshare_standard_deviation",
    "p_reject_standard_deviation",
}


@dataclass(frozen=True)
class RecalibrationSettings:
    """Validated, explicit settings for the repository's derived optimizer."""

    seed: int
    bounds: Mapping[str, Tuple[float, float]]
    initial_design_size: int
    surrogate_iterations: int
    candidate_pool_size: int
    exploration_weight: float
    objective_runs: int
    objective_metric: str
    provenance_status: str
    provenance_source: str

    @classmethod
    def from_raw(cls, raw: Mapping[str, Any]) -> "RecalibrationSettings":
        if not isinstance(raw, Mapping):
            raise TypeError("recalibration must be an object")
        required = {
            "seed",
            "bounds",
            "initial_design_size",
            "surrogate_iterations",
            "candidate_pool_size",
            "exploration_weight",
            "objective_runs",
            "objective_metric",
            "provenance",
        }
        missing = sorted(required - set(raw))
        if missing:
            raise ValueError(
                "recalibration is missing required fields: {0}".format(
                    ", ".join(missing)
                )
            )
        seed = _nonnegative_integer(raw["seed"], "recalibration.seed")
        initial_design_size = _minimum_integer(
            raw["initial_design_size"],
            "recalibration.initial_design_size",
            minimum=2,
        )
        surrogate_iterations = _minimum_integer(
            raw["surrogate_iterations"],
            "recalibration.surrogate_iterations",
            minimum=1,
        )
        candidate_pool_size = _minimum_integer(
            raw["candidate_pool_size"],
            "recalibration.candidate_pool_size",
            minimum=4,
        )
        objective_runs = _minimum_integer(
            raw["objective_runs"],
            "recalibration.objective_runs",
            minimum=1,
        )
        exploration_weight = _finite_number(
            raw["exploration_weight"],
            "recalibration.exploration_weight",
        )
        if exploration_weight < 0.0:
            raise ValueError(
                "recalibration.exploration_weight must be non-negative"
            )
        objective_metric = str(raw["objective_metric"])
        if objective_metric != RECALIBRATION_OBJECTIVE:
            raise ValueError(
                "recalibration.objective_metric must be {0!r}".format(
                    RECALIBRATION_OBJECTIVE
                )
            )
        provenance = raw["provenance"]
        if not isinstance(provenance, Mapping):
            raise TypeError("recalibration.provenance must be an object")
        provenance_status = str(provenance.get("status", ""))
        provenance_source = str(provenance.get("source", ""))
        if provenance_status != "derived":
            raise ValueError(
                "recalibration.provenance.status must be 'derived'; the "
                "repository optimizer is not paper-reported"
            )
        if not provenance_source:
            raise ValueError(
                "recalibration.provenance.source must be a nonempty string"
            )
        return cls(
            seed=seed,
            bounds=validate_calibration_bounds(raw["bounds"]),
            initial_design_size=initial_design_size,
            surrogate_iterations=surrogate_iterations,
            candidate_pool_size=candidate_pool_size,
            exploration_weight=exploration_weight,
            objective_runs=objective_runs,
            objective_metric=objective_metric,
            provenance_status=provenance_status,
            provenance_source=provenance_source,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed,
            "bounds": {
                name: list(self.bounds[name])
                for name in CALIBRATION_PARAMETER_NAMES
            },
            "initial_design_size": self.initial_design_size,
            "surrogate_iterations": self.surrogate_iterations,
            "candidate_pool_size": self.candidate_pool_size,
            "exploration_weight": self.exploration_weight,
            "objective_runs": self.objective_runs,
            "objective_metric": self.objective_metric,
            "provenance": {
                "status": self.provenance_status,
                "source": self.provenance_source,
            },
        }


@dataclass(frozen=True)
class Paper2022RecalibrationResult:
    """Serializable top-level result for the evidence-gated workflow."""

    status: str
    profile: str
    workflow: str
    case_names: Tuple[str, ...]
    blockers: Tuple[str, ...] = ()
    settings: Optional[RecalibrationSettings] = None
    observed_inputs: Mapping[str, Any] = field(default_factory=dict)
    calibration: Optional[IndependentRecalibrationResult] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in {"completed", "blocked"}:
            raise ValueError("recalibration status must be completed or blocked")
        if self.workflow != "independent_recalibration":
            raise ValueError("recalibration workflow must be independent_recalibration")
        if self.case_names != CALIBRATION_CASE_NAMES:
            raise ValueError("recalibration must retain the canonical case order")
        if self.status == "completed":
            if self.blockers:
                raise ValueError("completed recalibration cannot contain blockers")
            if self.settings is None or self.calibration is None:
                raise ValueError(
                    "completed recalibration requires settings and calibration result"
                )
        if self.status == "blocked" and self.calibration is not None:
            raise ValueError("blocked recalibration cannot contain optimizer results")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "profile": self.profile,
            "workflow": self.workflow,
            "case_names": list(self.case_names),
            "blockers": list(self.blockers),
            "settings": None if self.settings is None else self.settings.to_dict(),
            "observed_inputs": _jsonable(self.observed_inputs),
            "calibration": (
                None if self.calibration is None else self.calibration.to_dict()
            ),
            "metadata": _jsonable(self.metadata),
        }


def run_paper2022_recalibration(
    config: Paper2022Config,
) -> Paper2022RecalibrationResult:
    """Run two independent, deterministic chronological calibration searches.

    Missing model evidence, unresolved required fidelity-ledger entries, or an
    absent/ineligible observed artifact produces a structured ``blocked``
    result.  Optimizer execution starts only after every gate passes.
    """

    blockers: List[str] = []
    settings: Optional[RecalibrationSettings] = None
    raw_settings = config.raw_config.get("recalibration")
    if raw_settings is None:
        blockers.append(
            "recalibration: explicit optimizer settings and six-parameter "
            "bounds are not configured."
        )
    else:
        settings = RecalibrationSettings.from_raw(raw_settings)

    if not config.strict:
        blockers.append("recalibration: strict=true is required.")
    if config.profile != "paper_literal":
        blockers.append(
            "recalibration: profile must be paper_literal; legacy_phase6 "
            "cannot produce an evidence-eligible recalibration."
        )
    if config.workflow != "independent_recalibration":
        blockers.append(
            "recalibration: workflow must be independent_recalibration, not {0!r}.".format(
                config.workflow
            )
        )
    if config.n_sims != RECALIBRATION_RUN_COUNT:
        blockers.append(
            "recalibration: simulation.n_sims must remain exactly five."
        )
    if settings is not None and settings.objective_runs != RECALIBRATION_RUN_COUNT:
        blockers.append(
            "recalibration: objective_runs must be exactly five paper-style runs."
        )
    blockers.extend(_fixed_paper_value_blockers(config))

    configured_cases = {paper_case.case_name: paper_case for paper_case in config.cases}
    for case_name in CALIBRATION_CASE_NAMES:
        paper_case = configured_cases.get(case_name)
        if paper_case is None:
            blockers.append(
                "recalibration: missing canonical case {0}.".format(case_name)
            )
            continue
        expected_role = _CASE_ROLES[case_name]
        if paper_case.role != expected_role:
            blockers.append(
                "recalibration: {0} must have role {1!r}.".format(
                    case_name, expected_role
                )
            )

    observed_inputs: Dict[str, Any] = {}
    for case_name in CALIBRATION_CASE_NAMES:
        if case_name not in configured_cases:
            continue
        selected = config.for_case(case_name)
        blockers.extend(_strict_model_blockers(selected, settings))
        blockers.extend(_strict_ledger_blockers(selected))
        try:
            observed_inputs[case_name] = load_observed_phi_evidence(
                config=selected,
                case_name=case_name,
            )
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
            blockers.append(
                "observed_data.{0}: {1}".format(case_name, error)
            )

    blockers = _deduplicate(blockers)
    metadata = {
        "objective": RECALIBRATION_OBJECTIVE,
        "objective_formula": (
            "mean_t((mean_run(Phi_simulated[t]) - Phi_observed[t]) ** 2)"
        ),
        "feed_algorithm": "chronological",
        "case_parameter_sharing": "none",
        "claim_boundary": (
            "Independent deterministic recalibration using the repository's "
            "documented optimizer; not a reconstruction of the paper's "
            "unpublished surrogate, ranges, or stopping rule."
        ),
        "evaluation_counts": {
            "requested_per_case": {
                case_name: (
                    0
                    if settings is None
                    else (
                        settings.initial_design_size
                        + settings.surrogate_iterations
                    )
                )
                for case_name in CALIBRATION_CASE_NAMES
            },
            "requested_total": (
                0
                if settings is None
                else len(CALIBRATION_CASE_NAMES)
                * (
                    settings.initial_design_size
                    + settings.surrogate_iterations
                )
            ),
            "completed_per_case": {
                case_name: 0 for case_name in CALIBRATION_CASE_NAMES
            },
            "completed_total": 0,
        },
    }
    if blockers:
        return Paper2022RecalibrationResult(
            status="blocked",
            profile=config.profile,
            workflow="independent_recalibration",
            case_names=CALIBRATION_CASE_NAMES,
            blockers=tuple(blockers),
            settings=settings,
            observed_inputs=observed_inputs,
            calibration=None,
            metadata={**metadata, "execution_status": "not_executed"},
        )

    assert settings is not None
    objectives = {
        case_name: _chronological_objective(
            config=config.for_case(case_name),
            observed_input=observed_inputs[case_name],
            root_seed=settings.seed,
            objective_runs=settings.objective_runs,
        )
        for case_name in CALIBRATION_CASE_NAMES
    }
    calibration = run_independent_recalibration(
        objectives_by_case=objectives,
        bounds=settings.bounds,
        seed=settings.seed,
        initial_design_size=settings.initial_design_size,
        surrogate_iterations=settings.surrogate_iterations,
        candidate_pool_size=settings.candidate_pool_size,
        minimize=True,
        exploration_weight=settings.exploration_weight,
        metadata={
            "objective": settings.objective_metric,
            "objective_runs": settings.objective_runs,
            "feed_algorithm": "chronological",
        },
    )
    completed_per_case = {
        case_name: calibration.results_by_case[case_name].candidate_count
        for case_name in CALIBRATION_CASE_NAMES
    }
    return Paper2022RecalibrationResult(
        status="completed",
        profile=config.profile,
        workflow="independent_recalibration",
        case_names=CALIBRATION_CASE_NAMES,
        settings=settings,
        observed_inputs=observed_inputs,
        calibration=calibration,
        metadata={
            **metadata,
            "execution_status": "completed",
            "evaluation_counts": {
                **metadata["evaluation_counts"],
                "completed_per_case": completed_per_case,
                "completed_total": sum(completed_per_case.values()),
            },
            "objective_seed_derivation": (
                "sha256(root_seed:paper2022_recalibration_objective:"
                "case_name:run_index), truncated to a non-negative 63-bit "
                "integer, then partitioned by WorldSeeds; these common random "
                "numbers are held fixed across candidate evaluations"
            ),
        },
    )


def _chronological_objective(
    *,
    config: Paper2022Config,
    observed_input: Mapping[str, Any],
    root_seed: int,
    objective_runs: int,
):
    observed_phi = tuple(float(value) for value in observed_input["phi_by_timestep"])
    observed_sha256 = str(observed_input["sha256"])
    case_name = config.case.case_name

    def objective(parameters: Mapping[str, float]) -> Mapping[str, Any]:
        candidate_config = _candidate_config(config, parameters)
        candidate_hash = _candidate_parameter_hash(parameters)
        run_rows = []
        simulated_curves = []
        for run_index in range(objective_runs):
            base_seed = _objective_base_seed(
                root_seed=root_seed,
                case_name=case_name,
                run_index=run_index,
            )
            seeds = WorldSeeds.from_base_seed(base_seed)
            world = initialize_paper_world(candidate_config, seeds)
            run = run_paper2022(
                world.clone(),
                candidate_config,
                "chronological",
            )
            simulated_curve = tuple(float(value) for value in run.phi_by_timestep)
            if len(simulated_curve) != len(observed_phi):
                raise ValueError(
                    "simulated and observed Phi horizons differ for {0}".format(
                        case_name
                    )
                )
            simulated_curves.append(simulated_curve)
            run_rows.append(
                {
                    "run_index": run_index,
                    "objective_base_seed": base_seed,
                    "world_seeds": {
                        "topology": seeds.topology,
                        "beliefs": seeds.beliefs,
                        "states": seeds.states,
                        "activity": seeds.activity,
                        "feed_sampling": seeds.feed_sampling,
                        "behavior": seeds.behavior,
                    },
                    "world_hash": world.world_hash,
                    "feed_algorithm": run.feed_algorithm,
                    "metrics": {
                        "phi_avg": run.phi_avg,
                        "phi_max": run.phi_max,
                        "belief_purity_avg": run.belief_purity_avg,
                        "total_story_tweets": run.total_story_tweets,
                    },
                    "phi_by_timestep": list(simulated_curve),
                }
            )

        mean_simulated_phi = tuple(
            mean(curve[timestep] for curve in simulated_curves)
            for timestep in range(len(observed_phi))
        )
        squared_errors = tuple(
            (simulated - observed) ** 2
            for simulated, observed in zip(mean_simulated_phi, observed_phi)
        )
        score = mean(squared_errors)
        return {
            "score": score,
            "case_name": case_name,
            "feed_algorithm": "chronological",
            "objective_metric": RECALIBRATION_OBJECTIVE,
            "objective_run_count": objective_runs,
            "candidate_parameter_hash": candidate_hash,
            "observed_phi_sha256": observed_sha256,
            "observed_phi_by_timestep": list(observed_phi),
            "mean_simulated_phi_by_timestep": list(mean_simulated_phi),
            "squared_errors_by_timestep": list(squared_errors),
            "run_records": run_rows,
        }

    return objective


def _candidate_config(
    config: Paper2022Config,
    parameters: Mapping[str, float],
) -> Paper2022Config:
    if set(parameters) != set(CALIBRATION_PARAMETER_NAMES):
        raise ValueError("candidate parameters must contain exactly six fields")
    means = {
        "p_online": float(parameters["p_online_mean"]),
        "p_reshare": float(parameters["p_reshare_mean"]),
        "p_reject": float(parameters["p_reject_mean"]),
    }
    source = (
        "derived candidate from the logged independent recalibration search"
    )
    paper_case = config.case
    candidate_case = replace(
        paper_case,
        probabilities=ProbabilityParameters(**means),
        probability_provenance=tuple(
            EvidenceItem(
                evidence_id="cases.{0}.probabilities.{1}".format(
                    paper_case.case_name, probability_name
                ),
                status="derived",
                value=value,
                source=source,
            )
            for probability_name, value in means.items()
        ),
    )
    standard_deviations = {
        "p_online_standard_deviation": float(
            parameters["p_online_standard_deviation"]
        ),
        "p_reshare_standard_deviation": float(
            parameters["p_reshare_standard_deviation"]
        ),
        "p_reject_standard_deviation": float(
            parameters["p_reject_standard_deviation"]
        ),
    }
    candidate_evidence = tuple(
        EvidenceItem(
            evidence_id=item.evidence_id,
            status="derived",
            value=standard_deviations[item.evidence_id],
            source=source,
            model_defining=item.model_defining,
        )
        if item.evidence_id in standard_deviations
        else item
        for item in config.model_evidence
    )
    candidate_cases = tuple(
        candidate_case if item.case_name == candidate_case.case_name else item
        for item in config.cases
    )
    return replace(
        config,
        cases=candidate_cases,
        model_evidence=candidate_evidence,
        selected_case_name=candidate_case.case_name,
    )


def _strict_model_blockers(
    config: Paper2022Config,
    settings: Optional[RecalibrationSettings],
) -> List[str]:
    if settings is None:
        blockers = []
        for item in config.model_evidence:
            if item.evidence_id in _STANDARD_DEVIATION_FIELDS:
                continue
            if (
                item.evidence_id in {"helric_initially_infected", "helric_timesteps"}
                and config.case.role != "appendix_confirmation"
            ):
                continue
            message = item.blocking_message()
            if message:
                blockers.append(message)
        blockers.extend(config.case.blockers())
        return blockers

    midpoint = {
        name: (settings.bounds[name][0] + settings.bounds[name][1]) / 2.0
        for name in CALIBRATION_PARAMETER_NAMES
    }
    candidate = _candidate_config(config, midpoint)
    try:
        candidate.assert_runnable()
    except StrictConfigurationBlocked as error:
        return list(error.blockers)
    return []


def _fixed_paper_value_blockers(config: Paper2022Config) -> List[str]:
    """Keep every non-calibrated Paper-2022 input fixed during fitting."""

    blockers = []
    global_values = {
        "simulation.n_agents": config.n_agents,
        "simulation.average_node_degree": config.average_node_degree,
        "simulation.average_posts_seen": config.average_posts_seen,
        "simulation.average_posts_seen_standard_deviation": (
            config.average_posts_seen_standard_deviation
        ),
        "simulation.n_sims": config.n_sims,
        "simulation.time_bin_minutes": config.time_bin_minutes,
        "simulation.feed_algorithms": config.feed_algorithms,
    }
    for field, actual in global_values.items():
        expected = PAPER_SIMULATION_VALUES[field]
        if not _fixed_values_match(actual, expected):
            blockers.append(
                "recalibration: fixed paper value {0} must be {1!r}, not {2!r}.".format(
                    field, expected, actual
                )
            )

    configured_cases = {paper_case.case_name: paper_case for paper_case in config.cases}
    for case_name in CALIBRATION_CASE_NAMES:
        paper_case = configured_cases.get(case_name)
        if paper_case is None:
            continue
        expected_values = PAPER_CASE_VALUES[case_name]
        case_values = {
            "story_id": paper_case.story_id,
            "label": paper_case.label,
            "initially_infected": paper_case.initially_infected,
            "timesteps": paper_case.timesteps,
        }
        identity = _CASE_IDENTITIES[case_name]
        expected_case_values = {
            "story_id": identity["story_id"],
            "label": identity["label"],
            "initially_infected": expected_values["initially_infected"],
            "timesteps": expected_values["timesteps"],
        }
        for field, actual in case_values.items():
            expected = expected_case_values[field]
            if not _fixed_values_match(actual, expected):
                blockers.append(
                    "recalibration: fixed paper value cases.{0}.{1} must be "
                    "{2!r}, not {3!r}.".format(
                        case_name, field, expected, actual
                    )
                )
    return blockers


def _strict_ledger_blockers(config: Paper2022Config) -> List[str]:
    if config.profile != "paper_literal":
        return []
    ledger_path = config.fidelity_ledger_resolved_path
    if not ledger_path:
        return ["fidelity_ledger_path is required for paper_literal recalibration."]
    try:
        ledger_bytes = Path(ledger_path).read_bytes()
        current_sha256 = hashlib.sha256(ledger_bytes).hexdigest()
        if current_sha256 != config.fidelity_ledger_sha256:
            return [
                "fidelity ledger changed after strict config validation; "
                "refusing recalibration."
            ]
        payload = json.loads(ledger_bytes.decode("utf-8"))
    except (OSError, ValueError) as error:
        return ["fidelity ledger cannot be read: {0}".format(error)]
    blockers = []
    for item in payload.get("items", ()):
        if not isinstance(item, Mapping):
            continue
        blocking_workflows = item.get("blocking_workflows")
        workflow_required = (
            not isinstance(blocking_workflows, list)
            or config.workflow in blocking_workflows
        )
        candidate_supplied_workflows = item.get(
            "candidate_supplied_workflows", ()
        )
        candidate_supplied = (
            isinstance(candidate_supplied_workflows, list)
            and config.workflow in candidate_supplied_workflows
        )
        if (
            item.get("required_for_strict_execution") is True
            and item.get("status") in {"assumed", "unresolved"}
            and workflow_required
            and not candidate_supplied
        ):
            blockers.append(
                "fidelity ledger {0}: required model evidence remains {1}.".format(
                    item.get("id"), item.get("status")
                )
            )
    return blockers


def _fixed_values_match(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return (
            isinstance(actual, (int, float))
            and not isinstance(actual, bool)
            and math.isclose(
                float(actual),
                float(expected),
                rel_tol=0.0,
                abs_tol=1e-12,
            )
        )
    if isinstance(expected, tuple):
        return tuple(actual) == expected
    return actual == expected


def _objective_base_seed(
    *,
    root_seed: int,
    case_name: str,
    run_index: int,
) -> int:
    payload = (
        "{0}:paper2022_recalibration_objective:{1}:{2}".format(
            root_seed, case_name, run_index
        )
    ).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big") & (
        (1 << 63) - 1
    )


def _candidate_parameter_hash(parameters: Mapping[str, float]) -> str:
    normalized = {
        name: float(parameters[name]) for name in CALIBRATION_PARAMETER_NAMES
    }
    return hashlib.sha256(
        json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _nonnegative_integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("{0} must be a non-negative integer".format(label))
    return value


def _minimum_integer(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(
            "{0} must be an integer of at least {1}".format(label, minimum)
        )
    return value


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError("{0} must be numeric".format(label))
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("{0} must be finite".format(label))
    return numeric


def _deduplicate(values: Sequence[str]) -> List[str]:
    return list(dict.fromkeys(str(value) for value in values))


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(nested) for key, nested in value.items()}
    if isinstance(value, tuple):
        return [_jsonable(nested) for nested in value]
    if isinstance(value, list):
        return [_jsonable(nested) for nested in value]
    return value
