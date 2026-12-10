"""Paper-2022 experiment orchestration and outcome reporting.

This module deliberately sits above the paper model.  It gives every feed
objective the same initialized world for a given run, aggregates the five
paper-style replications, and evaluates only simulated *outcomes* against the
published intervention targets.  Configured paper inputs are recorded as
provenance; they are never reported as replication matches.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .empirical import empirical_validation_verdict
from .model import initialize_paper_world, run_paper2022
from .schema import ExperimentResult, Paper2022Config, RunResult, WorldSeeds


PAPER_RUN_COUNT = 5
PAPER_FEED_ALGORITHMS = ("chronological", "popularity", "belief", "random")
PAPER_WORKFLOWS = (
    "published_parameter_replay",
    "independent_recalibration",
    "appendix_confirmation",
)
OUTCOME_STATUSES = frozenset(
    {
        "blocked",
        "mechanism_pass",
        "direction_pass",
        "magnitude_compatible",
        "empirical_validation_pass",
    }
)
RUN_METRICS = ("phi_avg", "phi_max", "belief_purity_avg")
TABLE_METRIC_NAMES = {
    "phi_avg": "change_phi_avg",
    "phi_max": "change_phi_max",
    "belief_purity_avg": "change_belief_purity",
}
CANONICAL_PAPER_TARGETS = {
    "false_tupac_hiding": {
        "paper_table": "4",
        "case_role": "main_false",
        "values": {
            "popularity": (6.04, 1.11, -0.10),
            "belief": (1.42, 0.11, 0.32),
            "random": (-0.04, 0.0, -0.07),
        },
    },
    "nonrumor_justin_bieber_loving_himself": {
        "paper_table": "5",
        "case_role": "main_non_false",
        "values": {
            "popularity": (6.15, 2.44, -0.35),
            "belief": (0.63, 0.10, 0.58),
            "random": (-0.37, -0.37, 0.01),
        },
    },
    "false_helric_fredou": {
        "paper_table": "7",
        "case_role": "appendix_confirmation",
        "values": {
            "popularity": (1.23, 0.0, 0.31),
            "belief": (0.52, 0.0, 0.94),
            "random": (-0.43, 0.0, 0.47),
        },
    },
}


@dataclass(frozen=True)
class RobustnessResult:
    """Separate 50-run analysis that never replaces the five-run paper result."""

    status: str
    profile: str
    workflow: str
    run_count_per_feed_case: int
    feed_algorithms: Tuple[str, ...]
    blockers: Tuple[str, ...] = ()
    case_summaries: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "profile": self.profile,
            "workflow": self.workflow,
            "run_count_per_feed_case": self.run_count_per_feed_case,
            "feed_algorithms": list(self.feed_algorithms),
            "blockers": list(self.blockers),
            "case_summaries": self.case_summaries,
            "metadata": self.metadata,
        }


def run_paper2022_experiment(config: Paper2022Config) -> ExperimentResult:
    """Run a strict, paired Paper-2022 experiment.

    A multi-case config is expanded into selected case configs when the schema
    exposes ``for_case``.  For each case and run index, one world is initialized
    and cloned for all four feed objectives.  Thus feed comparisons are paired
    on topology, initial agent state, and initial posts.
    """

    selected_case_name = _plain_value(getattr(config, "selected_case_name", None))
    cases = tuple(getattr(config, "cases", ()) or ())
    if selected_case_name is None and len(cases) > 1 and hasattr(config, "for_case"):
        selected_cases = _cases_for_workflow(config, cases)
        case_results = tuple(
            run_paper2022_experiment(config.for_case(_case_name(case)))
            for case in selected_cases
        )
        return _combine_case_results(config, case_results)

    blockers = list(_configuration_blockers(config))
    workflow = str(_plain_value(getattr(config, "workflow", "published_parameter_replay")))
    if workflow not in PAPER_WORKFLOWS:
        blockers.append(
            "Unknown paper2022 workflow {!r}; expected one of {}.".format(
                workflow, ", ".join(PAPER_WORKFLOWS)
            )
        )
    selected_case = _selected_case(config)
    case_role = str(getattr(selected_case, "role", "")) if selected_case is not None else ""
    selected_name = _case_name(selected_case) if selected_case is not None else ""
    if workflow == "appendix_confirmation" and case_role != "appendix_confirmation":
        blockers.append("appendix_confirmation may run only appendix cases (Table 6 inputs).")
    if workflow == "appendix_confirmation" and selected_name != "false_helric_fredou":
        blockers.append("appendix_confirmation admits only the canonical Helric/Fredou case.")
    if workflow in {"published_parameter_replay", "independent_recalibration"} and (
        case_role == "appendix_confirmation"
    ):
        blockers.append(
            "Appendix cases must use the appendix_confirmation workflow, not {}.".format(
                workflow
            )
        )
    if workflow == "independent_recalibration":
        if selected_name not in {
            "false_tupac_hiding",
            "nonrumor_justin_bieber_loving_himself",
        }:
            blockers.append(
                "independent_recalibration admits only the canonical Tupac and Bieber cases."
            )
        blockers.append(
            "independent_recalibration requires an eligible observed-data objective and "
            "a separately logged optimizer; this experiment runner will not relabel a "
            "published-parameter replay as recalibration."
        )
    configured_runs = _int_config_value(config, ("n_sims",), PAPER_RUN_COUNT)
    feeds = tuple(
        str(_plain_value(value))
        for value in (_config_value(config, ("feed_algorithms",), PAPER_FEED_ALGORITHMS) or ())
    )
    if configured_runs != PAPER_RUN_COUNT:
        blockers.append(
            "Paper-style replication requires exactly five runs; configured n_sims={}.".format(
                configured_runs
            )
        )
    if feeds != PAPER_FEED_ALGORITHMS:
        blockers.append(
            "Paper-style replication requires feed_algorithms in this exact order: {}.".format(
                ", ".join(PAPER_FEED_ALGORITHMS)
            )
        )

    case_name = _selected_case_name(config)
    blockers.extend(_fidelity_ledger_blockers(config, case_name, case_role))
    targets = _paper_targets(config, case_name)
    blockers.extend(
        _paper_target_blockers(
            targets,
            case_name=case_name,
            case_role=case_role,
            strict=bool(getattr(config, "strict", True)),
            profile=_profile(config),
        )
    )
    provenance = _input_provenance(config, case_name)
    if blockers:
        case_summary = _case_summary_record(
            case_name,
            (),
            (),
            {},
            {},
            (),
            provenance,
        )
        blocked_verdicts = tuple(_blocked_target(target, blockers) for target in targets)
        return ExperimentResult(
            profile=_profile(config),
            workflow=workflow,
            status="blocked",
            blockers=tuple(_deduplicate(blockers)),
            summaries={
                "cases": {case_name: case_summary},
                "relative_effects": [],
                "input_provenance": list(provenance),
            },
            verdicts=blocked_verdicts + (_empirical_validation_verdict(config, case_name),),
            metadata=_experiment_metadata(
                config,
                (case_name,),
                execution_status="not_executed",
                claim_eligibility="model_evidence_blocked",
            ),
        )

    base_seed = _configured_base_seed(config)
    runs: Dict[str, List[RunResult]] = {feed: [] for feed in PAPER_FEED_ALGORITHMS}
    world_hashes: List[str] = []
    seed_records: List[Mapping[str, int]] = []

    for run_index in range(PAPER_RUN_COUNT):
        seeds = _world_seeds(base_seed, run_index)
        world = initialize_paper_world(config, seeds)
        world_hash = str(getattr(world, "world_hash"))
        world_hashes.append(world_hash)
        seed_records.append(_seed_mapping(seeds, run_index))

        for feed_algorithm in PAPER_FEED_ALGORITHMS:
            cloned_world = world.clone() if hasattr(world, "clone") else copy.deepcopy(world)
            if str(getattr(cloned_world, "world_hash")) != world_hash:
                raise RuntimeError("Cloning changed the initialized world hash")
            result = run_paper2022(cloned_world, config, feed_algorithm)
            result_feed = str(getattr(result, "feed_algorithm"))
            if result_feed != feed_algorithm:
                raise RuntimeError(
                    "Paper model returned feed_algorithm={!r} for requested {!r}".format(
                        result_feed, feed_algorithm
                    )
                )
            if str(getattr(result, "world_hash")) != world_hash:
                raise RuntimeError("Paper model result does not preserve the paired world hash")
            runs[feed_algorithm].append(result)

    frozen_runs = {feed: tuple(feed_runs) for feed, feed_runs in runs.items()}
    timestep_summaries = _summarize_timesteps(frozen_runs)
    metric_summaries = _summarize_run_metrics(frozen_runs)
    relative_effects = _relative_effect_rows(
        case_name=case_name,
        runs=frozen_runs,
        metric_summaries=metric_summaries,
        targets=targets,
        base_seed=base_seed,
    )
    outcomes = tuple(_outcome_for_effect(row) for row in relative_effects) + (
        _empirical_validation_verdict(
            config,
            case_name,
            chronological_runs=frozen_runs["chronological"],
            base_seed=base_seed,
        ),
    )

    flat_runs = tuple(
        result
        for feed in PAPER_FEED_ALGORITHMS
        for result in frozen_runs[feed]
    )
    case_summary = _case_summary_record(
        case_name,
        tuple(world_hashes),
        tuple(seed_records),
        timestep_summaries,
        metric_summaries,
        relative_effects,
        provenance,
    )
    return ExperimentResult(
        profile=_profile(config),
        workflow=workflow,
        status="completed",
        blockers=(),
        runs=flat_runs,
        summaries={
            "cases": {case_name: case_summary},
            "relative_effects": list(relative_effects),
            "input_provenance": list(provenance),
        },
        verdicts=outcomes,
        metadata=_experiment_metadata(
            config,
            (case_name,),
            execution_status="completed",
            claim_eligibility=_outcome_claim_eligibility(outcomes),
        ),
    )


def run_paper2022_robustness(config: Paper2022Config) -> RobustnessResult:
    """Run a disjoint 50-run robustness analysis without changing paper results."""

    selected_case_name = _plain_value(getattr(config, "selected_case_name", None))
    cases = tuple(getattr(config, "cases", ()) or ())
    if selected_case_name is None and len(cases) > 1 and hasattr(config, "for_case"):
        selected_cases = _cases_for_workflow(config, cases)
        results = tuple(
            run_paper2022_robustness(config.for_case(_case_name(case)))
            for case in selected_cases
        )
        blockers = tuple(
            "{}: {}".format(case_name, blocker)
            for result in results
            for case_name in (next(iter(result.case_summaries), "case"),)
            for blocker in result.blockers
        )
        summaries = {
            case_name: summary
            for result in results
            for case_name, summary in result.case_summaries.items()
        }
        return RobustnessResult(
            status="blocked" if blockers else "completed",
            profile=_profile(config),
            workflow=str(getattr(config, "workflow", "published_parameter_replay")),
            run_count_per_feed_case=50,
            feed_algorithms=PAPER_FEED_ALGORITHMS,
            blockers=blockers,
            case_summaries=summaries,
            metadata={
                "seed_namespace": "robustness_50",
                "replaces_five_run_paper_result": False,
            },
        )

    workflow = str(getattr(config, "workflow", "published_parameter_replay"))
    case_name = _selected_case_name(config)
    selected_case = _selected_case(config)
    case_role = str(getattr(selected_case, "role", "")) if selected_case is not None else ""
    blockers = list(_configuration_blockers(config))
    if workflow not in {"published_parameter_replay", "appendix_confirmation"}:
        blockers.append(
            "50-run robustness is available only after published replay or appendix confirmation."
        )
    if int(getattr(config, "n_sims", PAPER_RUN_COUNT)) != PAPER_RUN_COUNT:
        blockers.append("The separate robustness path requires an unchanged five-run paper config.")
    feeds = tuple(getattr(config, "feed_algorithms", ()) or ())
    if feeds != PAPER_FEED_ALGORITHMS:
        blockers.append("The robustness path requires the canonical four feed algorithms.")
    blockers.extend(_fidelity_ledger_blockers(config, case_name, case_role))
    targets = _paper_targets(config, case_name)
    blockers.extend(
        _paper_target_blockers(
            targets,
            case_name=case_name,
            case_role=case_role,
            strict=bool(getattr(config, "strict", True)),
            profile=_profile(config),
        )
    )
    if blockers:
        return RobustnessResult(
            status="blocked",
            profile=_profile(config),
            workflow=workflow,
            run_count_per_feed_case=50,
            feed_algorithms=PAPER_FEED_ALGORITHMS,
            blockers=tuple(_deduplicate(blockers)),
            case_summaries={case_name: {"completed": False, "n_sims": 0}},
            metadata={
                "seed_namespace": "robustness_50",
                "replaces_five_run_paper_result": False,
            },
        )

    robustness_base_seed = _partition_seed(
        _configured_base_seed(config), "robustness_50"
    )
    runs: Dict[str, List[RunResult]] = {feed: [] for feed in PAPER_FEED_ALGORITHMS}
    world_hashes = []  # type: List[str]
    seed_records = []  # type: List[Mapping[str, int]]
    for run_index in range(50):
        seeds = _world_seeds(robustness_base_seed, run_index)
        world = initialize_paper_world(config, seeds)
        world_hash = str(world.world_hash)
        world_hashes.append(world_hash)
        seed_records.append(_seed_mapping(seeds, run_index))
        for feed_algorithm in PAPER_FEED_ALGORITHMS:
            cloned_world = world.clone()
            result = run_paper2022(cloned_world, config, feed_algorithm)
            if result.feed_algorithm != feed_algorithm or result.world_hash != world_hash:
                raise RuntimeError("Robustness run violated paired-world invariants")
            runs[feed_algorithm].append(result)

    frozen_runs = {feed: tuple(feed_runs) for feed, feed_runs in runs.items()}
    timestep_summaries = _summarize_timesteps(frozen_runs)
    metric_summaries = _summarize_run_metrics(frozen_runs)
    relative_effects = _relative_effect_rows(
        case_name=case_name,
        runs=frozen_runs,
        metric_summaries=metric_summaries,
        targets=targets,
        base_seed=robustness_base_seed,
    )
    return RobustnessResult(
        status="completed",
        profile=_profile(config),
        workflow=workflow,
        run_count_per_feed_case=50,
        feed_algorithms=PAPER_FEED_ALGORITHMS,
        case_summaries={
            case_name: {
                "completed": True,
                "n_sims": 50,
                "feed_algorithms": list(PAPER_FEED_ALGORITHMS),
                "world_hashes": world_hashes,
                "seeds": seed_records,
                "timestep_summaries": timestep_summaries,
                "metric_summaries": metric_summaries,
                "relative_effects": list(relative_effects),
            }
        },
        metadata={
            "seed_namespace": "robustness_50",
            "seed_namespace_base": robustness_base_seed,
            "replaces_five_run_paper_result": False,
            "paper_result_run_count_remains": PAPER_RUN_COUNT,
        },
    )


def deterministic_paired_bootstrap_ci(
    baseline: Sequence[float],
    intervention: Sequence[float],
    seed: int,
    repetitions: int = 5000,
    confidence: float = 0.95,
) -> Optional[Tuple[float, float]]:
    """Return a deterministic percentile CI for a paired relative effect.

    Relative change is first computed for each paired run.  Bootstrap samples
    then resample those paired effects and average them.  A zero chronological
    value makes that pair undefined, so the function explicitly returns
    ``None`` rather than changing the paired sample.
    """

    if len(baseline) != len(intervention):
        raise ValueError("Paired bootstrap inputs must have equal length")
    if not baseline:
        return None
    if repetitions < 1:
        raise ValueError("repetitions must be positive")
    if confidence <= 0.0 or confidence >= 1.0:
        raise ValueError("confidence must be between zero and one")

    paired_effects = _paired_relative_effects(baseline, intervention)
    if paired_effects is None:
        return None
    rng = random.Random(seed)
    sample_count = len(paired_effects)
    effects: List[float] = []
    for _ in range(repetitions):
        indices = [rng.randrange(sample_count) for _ in range(sample_count)]
        effects.append(mean(paired_effects[index] for index in indices))

    if not effects:
        return None
    effects.sort()
    tail = (1.0 - confidence) / 2.0
    return (_quantile(effects, tail), _quantile(effects, 1.0 - tail))


def _paired_relative_effects(
    baseline: Sequence[float], intervention: Sequence[float]
) -> Optional[Tuple[float, ...]]:
    effects = []  # type: List[float]
    for baseline_value, intervention_value in zip(baseline, intervention):
        baseline_float = float(baseline_value)
        if baseline_float == 0.0:
            return None
        effects.append((float(intervention_value) - baseline_float) / baseline_float)
    return tuple(effects)


def _configuration_blockers(config: Paper2022Config) -> Tuple[str, ...]:
    if not bool(getattr(config, "strict", True)):
        messages: List[str] = []
        case = _selected_case(config)
        for item in tuple(getattr(config, "model_evidence", ()) or ()):
            if (
                getattr(item, "evidence_id", "")
                in {"helric_initially_infected", "helric_timesteps"}
                and case is not None
                and getattr(case, "role", "") != "appendix_confirmation"
            ):
                continue
            if getattr(item, "status", None) == "unresolved" or getattr(
                item, "value", None
            ) is None:
                message = item.blocking_message()
                if message:
                    messages.append(str(message))
        if case is not None:
            for item in tuple(getattr(case, "probability_provenance", ()) or ()) + tuple(
                getattr(case, "case_evidence", ()) or ()
            ):
                if getattr(item, "status", None) == "unresolved" or getattr(
                    item, "value", None
                ) is None:
                    message = item.blocking_message()
                    if message:
                        messages.append(str(message))
        return tuple(messages)
    blocker_method = getattr(config, "blockers", None)
    if blocker_method is None:
        return ()
    return tuple(str(blocker) for blocker in blocker_method())


def _cases_for_workflow(config: Paper2022Config, cases: Sequence[Any]) -> Tuple[Any, ...]:
    workflow = str(getattr(config, "workflow", "published_parameter_replay"))
    if workflow == "appendix_confirmation":
        return tuple(
            case
            for case in cases
            if _case_name(case) == "false_helric_fredou"
            and getattr(case, "role", "") == workflow
        )
    if workflow == "independent_recalibration":
        allowed = {
            "false_tupac_hiding",
            "nonrumor_justin_bieber_loving_himself",
        }
        return tuple(case for case in cases if _case_name(case) in allowed)
    if workflow == "published_parameter_replay":
        return tuple(case for case in cases if getattr(case, "role", "") != "appendix_confirmation")
    return tuple(cases)


def _combine_case_results(
    config: Paper2022Config, case_results: Sequence[ExperimentResult]
) -> ExperimentResult:
    workflow = str(getattr(config, "workflow", "published_parameter_replay"))
    if not case_results:
        blocker = "No cases are eligible for the {} workflow.".format(workflow)
        return ExperimentResult(
            profile=_profile(config),
            workflow=workflow,
            status="blocked",
            blockers=(blocker,),
            metadata=_experiment_metadata(
                config,
                (),
                execution_status="not_executed",
                claim_eligibility="workflow_blocked",
            ),
        )
    blockers = tuple(
        "{}: {}".format(
            _result_case_names(result)[0] if _result_case_names(result) else "case",
            blocker,
        )
        for result in case_results
        for blocker in result.blockers
    )
    cases: Dict[str, Any] = {}
    relative_effects: List[Mapping[str, Any]] = []
    input_provenance: List[Mapping[str, Any]] = []
    runs: List[RunResult] = []
    verdicts: List[Mapping[str, Any]] = []
    for result in case_results:
        result_cases = result.summaries.get("cases", {})
        if isinstance(result_cases, Mapping):
            cases.update(result_cases)
        relative_effects.extend(result.summaries.get("relative_effects", ()))
        input_provenance.extend(result.summaries.get("input_provenance", ()))
        runs.extend(result.runs)
        verdicts.extend(result.verdicts)
    case_names = tuple(cases)
    return ExperimentResult(
        profile=_profile(config),
        workflow=workflow,
        status="blocked" if blockers else "completed",
        blockers=blockers,
        runs=tuple(runs),
        summaries={
            "cases": cases,
            "relative_effects": relative_effects,
            "input_provenance": input_provenance,
        },
        verdicts=tuple(verdicts),
        metadata=_experiment_metadata(
            config,
            case_names,
            execution_status="not_executed" if blockers else "completed",
            claim_eligibility=(
                "model_evidence_blocked"
                if blockers
                else _outcome_claim_eligibility(verdicts)
            ),
        ),
    )


def _result_case_names(result: ExperimentResult) -> Tuple[str, ...]:
    cases = result.summaries.get("cases", {})
    return tuple(str(name) for name in cases) if isinstance(cases, Mapping) else ()


def _case_summary_record(
    case_name: str,
    world_hashes: Sequence[str],
    seeds: Sequence[Mapping[str, int]],
    timestep_summaries: Mapping[str, Any],
    metric_summaries: Mapping[str, Any],
    relative_effects: Sequence[Mapping[str, Any]],
    input_provenance: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any]:
    completed_n_sims = len(world_hashes)
    if len(seeds) != completed_n_sims:
        raise ValueError("case summary world hashes and seed records must align")
    return {
        "case_name": case_name,
        "requested_n_sims": PAPER_RUN_COUNT,
        "completed_n_sims": completed_n_sims,
        "n_sims": completed_n_sims,
        "feed_algorithms": list(PAPER_FEED_ALGORITHMS),
        "world_hashes": list(world_hashes),
        "seeds": list(seeds),
        "timestep_summaries": timestep_summaries,
        "metric_summaries": metric_summaries,
        "relative_effects": list(relative_effects),
        "input_provenance": list(input_provenance),
    }


def _experiment_metadata(
    config: Paper2022Config,
    case_names: Sequence[str],
    execution_status: str,
    claim_eligibility: str,
) -> Mapping[str, Any]:
    reporting = getattr(config, "reporting", {})
    requested_robustness_runs = 0
    if isinstance(reporting, Mapping):
        requested_robustness_runs = int(reporting.get("robustness_n_sims", 0) or 0)
    return {
        "case_names": list(case_names),
        "paper_style_run_count_per_feed_case": PAPER_RUN_COUNT,
        "feed_algorithms": list(PAPER_FEED_ALGORITHMS),
        "execution_status": execution_status,
        "claim_eligibility": claim_eligibility,
        "paired_world_initialization": True,
        "robustness_analysis_requested_run_count": requested_robustness_runs,
        "robustness_analysis_run_count": 0,
        "robustness_analysis_status": (
            "not_run" if requested_robustness_runs else "not_requested"
        ),
        "robustness_replaces_paper_result": False,
        "outcome_status_vocabulary": sorted(OUTCOME_STATUSES),
        "configured_inputs_are_outcome_matches": False,
        "strict": bool(getattr(config, "strict", True)),
    }


def _outcome_claim_eligibility(
    verdicts: Sequence[Mapping[str, Any]]
) -> str:
    intervention = [
        row for row in verdicts if row.get("metric") != "empirical_validation"
    ]
    if any(row.get("status") == "blocked" for row in intervention):
        return "outcome_blocked"
    if any(
        row.get("paper_target") not in (None, 0, 0.0)
        and row.get("status") == "mechanism_pass"
        for row in intervention
    ):
        return "direction_failed"
    if not intervention or any(
        row.get("status") != "magnitude_compatible" for row in intervention
    ):
        return "magnitude_incompatible"
    empirical = [
        row for row in verdicts if row.get("metric") == "empirical_validation"
    ]
    if not empirical or any(row.get("status") == "blocked" for row in empirical):
        return "empirical_validation_blocked"
    if any(
        row.get("status") != "empirical_validation_pass" for row in empirical
    ):
        return "empirical_validation_incompatible"
    return "empirical_validation_pass"


def _configured_base_seed(config: Paper2022Config) -> int:
    raw_seed = None
    evidence_value = getattr(config, "evidence_value", None)
    if callable(evidence_value):
        try:
            raw_seed = evidence_value("random_seeds")
        except KeyError:
            raw_seed = None
    if raw_seed is None:
        raw_seed = _config_value(config, ("base_seed", "seed"), 2022)
    if isinstance(raw_seed, Mapping):
        if "base_seed" in raw_seed:
            raw_seed = raw_seed["base_seed"]
        else:
            encoded = json.dumps(raw_seed, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
            raw_seed = int.from_bytes(hashlib.sha256(encoded).digest()[:4], "big")
    return int(raw_seed)


def _world_seeds(base_seed: int, run_index: int) -> WorldSeeds:
    run_seed = base_seed + (run_index * 10_000)
    from_base_seed = getattr(WorldSeeds, "from_base_seed", None)
    if callable(from_base_seed):
        return from_base_seed(run_seed)
    return WorldSeeds(
        topology=_partition_seed(run_seed, "topology"),
        beliefs=_partition_seed(run_seed, "beliefs"),
        states=_partition_seed(run_seed, "states"),
        activity=_partition_seed(run_seed, "activity"),
        feed_sampling=_partition_seed(run_seed, "feed_sampling"),
        behavior=_partition_seed(run_seed, "behavior"),
    )


def _partition_seed(base_seed: int, stream: str) -> int:
    payload = "{}:{}".format(base_seed, stream).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:4], "big")


def _seed_mapping(seeds: WorldSeeds, run_index: int) -> Mapping[str, int]:
    if is_dataclass(seeds):
        raw = asdict(seeds)
    elif hasattr(seeds, "to_dict"):
        raw = seeds.to_dict()
    else:
        raw = dict(vars(seeds))
    return {"run_index": run_index, **{str(key): int(value) for key, value in raw.items()}}


def _summarize_timesteps(
    runs: Mapping[str, Tuple[RunResult, ...]]
) -> Mapping[str, Mapping[str, Tuple[Mapping[str, Any], ...]]]:
    summary: Dict[str, Mapping[str, Tuple[Mapping[str, Any], ...]]] = {}
    series_fields = {
        "phi": "phi_by_timestep",
        "belief_purity": "belief_purity_by_timestep",
    }
    for feed, feed_runs in runs.items():
        feed_summary: Dict[str, Tuple[Mapping[str, Any], ...]] = {}
        for public_name, field_name in series_fields.items():
            series = [tuple(float(value) for value in getattr(run, field_name)) for run in feed_runs]
            lengths = {len(values) for values in series}
            if len(lengths) != 1:
                raise RuntimeError(
                    "Inconsistent {} series lengths for {}".format(public_name, feed)
                )
            rows = []
            for timestep, values in enumerate(zip(*series)):
                rows.append(
                    {
                        "timestep": timestep,
                        "mean": mean(values),
                        "sample_sd": _sample_sd(values),
                        "n": len(values),
                    }
                )
            feed_summary[public_name] = tuple(rows)
        summary[feed] = feed_summary
    return summary


def _summarize_run_metrics(
    runs: Mapping[str, Tuple[RunResult, ...]]
) -> Mapping[str, Mapping[str, Mapping[str, Any]]]:
    summary: Dict[str, Mapping[str, Mapping[str, Any]]] = {}
    for feed, feed_runs in runs.items():
        metrics: Dict[str, Mapping[str, Any]] = {}
        for metric in RUN_METRICS:
            values = tuple(float(getattr(run, metric)) for run in feed_runs)
            metrics[metric] = {
                "mean": mean(values),
                "sample_sd": _sample_sd(values),
                "n": len(values),
                "run_values": values,
            }
        metrics["total_story_tweets"] = _integer_metric_summary(
            tuple(int(getattr(run, "total_story_tweets")) for run in feed_runs)
        )
        summary[feed] = metrics
    return summary


def _integer_metric_summary(values: Tuple[int, ...]) -> Mapping[str, Any]:
    return {
        "mean": mean(values),
        "sample_sd": _sample_sd(values),
        "n": len(values),
        "run_values": values,
    }


def _relative_effect_rows(
    case_name: str,
    runs: Mapping[str, Tuple[RunResult, ...]],
    metric_summaries: Mapping[str, Mapping[str, Mapping[str, Any]]],
    targets: Sequence[Mapping[str, Any]],
    base_seed: int,
) -> Tuple[Mapping[str, Any], ...]:
    target_index = {
        (str(target.get("feed_algorithm")), str(target.get("metric"))): target
        for target in targets
    }
    rows: List[Mapping[str, Any]] = []
    baseline_feed = "chronological"
    for feed in PAPER_FEED_ALGORITHMS:
        if feed == baseline_feed:
            continue
        for run_metric, table_metric in TABLE_METRIC_NAMES.items():
            baseline_values = tuple(
                float(getattr(result, run_metric)) for result in runs[baseline_feed]
            )
            intervention_values = tuple(
                float(getattr(result, run_metric)) for result in runs[feed]
            )
            baseline_mean = float(metric_summaries[baseline_feed][run_metric]["mean"])
            intervention_mean = float(metric_summaries[feed][run_metric]["mean"])
            paired_effects = _paired_relative_effects(
                baseline_values, intervention_values
            )
            effect = None
            if baseline_mean != 0.0:
                effect = (intervention_mean - baseline_mean) / baseline_mean
            mean_paired_effect = (
                None if paired_effects is None else mean(paired_effects)
            )
            bootstrap_seed = _partition_seed(
                base_seed, "bootstrap:{}:{}:{}".format(case_name, feed, table_metric)
            )
            ci = deterministic_paired_bootstrap_ci(
                baseline_values,
                intervention_values,
                seed=bootstrap_seed,
            )
            target = target_index.get((feed, table_metric)) or target_index.get(
                (feed, run_metric)
            )
            target_value = None if target is None else target.get("target_value")
            rows.append(
                {
                    "case_name": case_name,
                    "feed_algorithm": feed,
                    "baseline_algorithm": baseline_feed,
                    "metric": table_metric,
                    "run_metric": run_metric,
                    "baseline_mean": baseline_mean,
                    "intervention_mean": intervention_mean,
                    "relative_effect": effect,
                    "mean_paired_effect": mean_paired_effect,
                    "paired_run_count": len(baseline_values),
                    "bootstrap_seed": bootstrap_seed,
                    "bootstrap_repetitions": 5000,
                    "bootstrap_ci_95": None if ci is None else tuple(ci),
                    "paper_target": target_value,
                    "paper_table": None if target is None else target.get("paper_table"),
                    "target_source": None if target is None else target.get("source"),
                }
            )
    return tuple(rows)


def _outcome_for_effect(effect: Mapping[str, Any]) -> Mapping[str, Any]:
    actual = effect.get("relative_effect")
    target = effect.get("paper_target")
    ci = effect.get("bootstrap_ci_95")
    if actual is None or ci is None:
        status = "blocked"
        reason = "Chronological baseline is zero, so the relative effect is undefined."
    elif target is None:
        status = "mechanism_pass"
        reason = "The mechanism ran, but no paper outcome target was configured."
    else:
        target_float = float(target)
        actual_float = float(actual)
        lower, upper = float(ci[0]), float(ci[1])
        target_in_interval = lower <= target_float <= upper
        if target_float == 0.0 and target_in_interval:
            status = "magnitude_compatible"
            reason = "The paired bootstrap 95% interval contains the published zero effect."
        elif target_float != 0.0 and not _same_direction(actual_float, target_float):
            status = "mechanism_pass"
            reason = "The mechanism ran, but the published nonzero effect direction was not reproduced."
        elif target_float != 0.0 and target_in_interval:
            status = "magnitude_compatible"
            reason = (
                "The direction is reproduced and the published effect lies within "
                "the paired bootstrap 95% interval."
            )
        elif target_float != 0.0:
            status = "direction_pass"
            reason = "The simulated effect has the published direction but not a compatible magnitude."
        else:
            status = "mechanism_pass"
            reason = "The published zero effect is outside the paired bootstrap 95% interval."
    if status not in OUTCOME_STATUSES:
        raise AssertionError("Unexpected outcome status: {}".format(status))
    return {
        "case_name": effect.get("case_name"),
        "feed_algorithm": effect.get("feed_algorithm"),
        "metric": effect.get("metric"),
        "paper_table": effect.get("paper_table"),
        "paper_target": target,
        "actual_effect": actual,
        "bootstrap_ci_95": ci,
        "status": status,
        "reason": reason,
    }


def _same_direction(actual: float, target: float) -> bool:
    return (actual > 0.0 and target > 0.0) or (actual < 0.0 and target < 0.0)


def _blocked_target(
    target: Mapping[str, Any], blockers: Sequence[str]
) -> Mapping[str, Any]:
    return {
        "case_name": target.get("case_name"),
        "feed_algorithm": target.get("feed_algorithm"),
        "metric": target.get("metric"),
        "paper_table": target.get("paper_table"),
        "paper_target": target.get("target_value"),
        "actual_effect": None,
        "bootstrap_ci_95": None,
        "status": "blocked",
        "reason": "; ".join(str(value) for value in blockers),
    }


def _empirical_validation_verdict(
    config: Paper2022Config,
    case_name: str,
    chronological_runs: Optional[Sequence[RunResult]] = None,
    base_seed: int = 2022,
) -> Mapping[str, Any]:
    """Compatibility wrapper around the isolated empirical gate."""

    return empirical_validation_verdict(
        config=config,
        case_name=case_name,
        chronological_runs=chronological_runs,
        base_seed=base_seed,
    )


def _paper_targets(
    config: Paper2022Config, case_name: str
) -> Tuple[Mapping[str, Any], ...]:
    raw_targets = getattr(config, "paper_targets", None)
    if raw_targets:
        candidates = _structured_target_candidates(raw_targets, case_name)
        candidates.extend(_walk_mappings(raw_targets))
    else:
        ledger_path = _plain_value(getattr(config, "fidelity_ledger_path", None))
        payload = _load_ledger(ledger_path)
        candidates = _ledger_target_candidates(payload, case_name)
        if payload is not None:
            candidates.extend(_walk_mappings(payload))

    normalized: List[Mapping[str, Any]] = []
    for candidate in candidates:
        target = _normalize_target(candidate, case_name)
        if target is not None and target["case_name"] == case_name:
            normalized.append(target)
    unique: Dict[Tuple[str, str, str], Mapping[str, Any]] = {}
    for target in normalized:
        key = (
            str(target["case_name"]),
            str(target["feed_algorithm"]),
            str(target["metric"]),
        )
        existing = unique.get(key)
        if existing is not None and (
            existing.get("target_value") != target.get("target_value")
            or str(existing.get("paper_table")) != str(target.get("paper_table"))
            or existing.get("provenance_status") != target.get("provenance_status")
        ):
            conflicted = dict(existing)
            conflicted["conflict"] = (
                "Conflicting target/provenance rows were supplied for {} / {}.".format(
                    key[1], key[2]
                )
            )
            unique[key] = conflicted
        else:
            unique[key] = target
    return tuple(unique[key] for key in sorted(unique))


def _fidelity_ledger_blockers(
    config: Paper2022Config, case_name: str, case_role: str
) -> Tuple[str, ...]:
    """Require a readable machine-checkable ledger for literal paper claims."""

    if not bool(getattr(config, "strict", True)) or _profile(config) != "paper_literal":
        return ()
    raw_path = str(getattr(config, "fidelity_ledger_path", "") or "")
    if not raw_path:
        return ("fidelity_ledger_path is required for paper_literal execution.",)
    ledger_path = _resolve_ledger_path(raw_path)
    if ledger_path is None:
        return ("fidelity ledger is not readable: {}".format(raw_path),)
    try:
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return ("fidelity ledger is invalid JSON: {}".format(error),)
    blockers: List[str] = []
    if not isinstance(payload, Mapping):
        return ("fidelity ledger root must be a mapping.",)
    if str(payload.get("schema_version", "")) != "1.0":
        blockers.append("fidelity ledger schema_version must be 1.0.")
    if not payload.get("ledger_id"):
        blockers.append("fidelity ledger must define ledger_id.")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        blockers.append("fidelity ledger must contain a non-empty items list.")
    else:
        required_fields = {"id", "category", "status", "paper_reference", "implementation", "tests"}
        for index, item in enumerate(items):
            if not isinstance(item, Mapping):
                blockers.append("fidelity ledger item {} must be a mapping.".format(index))
                continue
            missing = sorted(required_fields - set(item))
            if missing:
                blockers.append(
                    "fidelity ledger item {} is missing {}.".format(
                        item.get("id", index), ", ".join(missing)
                    )
                )
            item_id = str(item.get("id", index))
            item_status = item.get("status")
            appendix_only = item_id == "unresolved_helric_fixed_parameters"
            if (
                item.get("required_for_strict_execution") is True
                and item_status in {"assumed", "unresolved"}
                and not (appendix_only and case_role != "appendix_confirmation")
            ):
                blockers.append(
                    "fidelity ledger {}: required model evidence remains {}.".format(
                        item_id, item_status
                    )
                )
    ledger_targets = []  # type: List[Mapping[str, Any]]
    for candidate in _ledger_target_candidates(payload, case_name):
        normalized = _normalize_target(candidate, case_name)
        if normalized is not None:
            ledger_targets.append(normalized)
    blockers.extend(
        _paper_target_blockers(
            ledger_targets,
            case_name=case_name,
            case_role=case_role,
            strict=True,
            profile="paper_literal",
        )
    )
    return tuple(blockers)


def _resolve_ledger_path(path_value: str) -> Optional[Path]:
    path = Path(path_value)
    candidates = [path]
    if not path.is_absolute():
        candidates.append(Path(__file__).resolve().parents[3] / path)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _paper_target_blockers(
    targets: Sequence[Mapping[str, Any]],
    case_name: str,
    case_role: str,
    strict: bool,
    profile: str,
) -> Tuple[str, ...]:
    """Lock exact paper outcome targets for literal paper workflows."""

    if not strict or profile != "paper_literal":
        return ()
    blockers: List[str] = []
    canonical = CANONICAL_PAPER_TARGETS.get(case_name)
    if canonical is None:
        blockers.append(
            "paper_targets.{}: unknown case cannot run as paper_literal.".format(case_name)
        )
        return tuple(blockers)
    expected_table = str(canonical["paper_table"])
    if case_role != canonical["case_role"]:
        blockers.append(
            "paper_targets.{}: role {!r} does not match locked paper role {!r}.".format(
                case_name, case_role, canonical["case_role"]
            )
        )

    metric_order = tuple(TABLE_METRIC_NAMES.values())
    canonical_values = {
        (feed, metric): float(value)
        for feed, values in canonical["values"].items()
        for metric, value in zip(metric_order, values)
    }
    expected_keys = {
        (feed, metric)
        for feed in ("popularity", "belief", "random")
        for metric in TABLE_METRIC_NAMES.values()
    }
    actual = {
        (str(target.get("feed_algorithm")), str(target.get("metric"))): target
        for target in targets
    }
    for feed, metric in sorted(expected_keys - set(actual)):
        blockers.append(
            "paper_targets.{}: missing Table {} target for {} / {}.".format(
                case_name, expected_table, feed, metric
            )
        )
    for key in sorted(expected_keys & set(actual)):
        target = actual[key]
        if str(target.get("paper_table")) != expected_table:
            blockers.append(
                "paper_targets.{}: {} / {} must cite Table {}, not {!r}.".format(
                    case_name, key[0], key[1], expected_table, target.get("paper_table")
                )
            )
        if target.get("provenance_status") != "paper_reported":
            blockers.append(
                "paper_targets.{}: {} / {} must have paper_reported provenance.".format(
                    case_name, key[0], key[1]
                )
            )
        expected_value = canonical_values[key]
        actual_value = float(target.get("target_value"))
        if not math.isclose(actual_value, expected_value, rel_tol=0.0, abs_tol=1e-12):
            blockers.append(
                "paper_targets.{}: {} / {} must equal locked Table {} value {}, not {}.".format(
                    case_name,
                    key[0],
                    key[1],
                    expected_table,
                    expected_value,
                    actual_value,
                )
            )
        if target.get("conflict"):
            blockers.append(
                "paper_targets.{}: {}".format(case_name, target["conflict"])
            )
    return tuple(blockers)


def _structured_target_candidates(
    raw_targets: Any, default_case_name: str
) -> List[Mapping[str, Any]]:
    """Flatten the canonical ``case -> rows -> feed -> metric`` target shape."""

    if not isinstance(raw_targets, Mapping):
        return []
    candidates: List[Mapping[str, Any]] = []
    for case_key, case_payload in raw_targets.items():
        if not isinstance(case_payload, Mapping):
            continue
        explicit_case = case_payload.get("case_name")
        case_name = str(explicit_case or case_key or default_case_name)
        paper_table = case_payload.get("paper_table") or case_payload.get("table")
        provenance_status = case_payload.get("status") or case_payload.get("provenance")
        source = case_payload.get("source") or case_payload.get("citation")
        rows = case_payload.get("rows", case_payload)
        if not isinstance(rows, Mapping):
            continue
        for feed_name, metric_values in rows.items():
            canonical_feed = _canonical_feed(str(feed_name))
            if canonical_feed not in PAPER_FEED_ALGORITHMS or not isinstance(
                metric_values, Mapping
            ):
                continue
            for metric_name, target_payload in metric_values.items():
                if _canonical_target_metric(str(metric_name)) is None:
                    continue
                if isinstance(target_payload, Mapping):
                    candidate = dict(target_payload)
                    if "target_value" not in candidate and "value" in candidate:
                        candidate["target_value"] = candidate["value"]
                else:
                    candidate = {"target_value": target_payload}
                candidate.update(
                    {
                        "case_name": case_name,
                        "feed_algorithm": canonical_feed,
                        "metric": str(metric_name),
                    }
                )
                candidate.setdefault("paper_table", paper_table)
                candidate.setdefault("source", source)
                candidate.setdefault("provenance_status", provenance_status)
                candidates.append(candidate)
    return candidates


def _ledger_target_candidates(
    payload: Any, selected_case_name: str
) -> List[Mapping[str, Any]]:
    candidates: List[Mapping[str, Any]] = []
    for row in _walk_mappings(payload):
        if row.get("category") != "table_target":
            continue
        values = row.get("value")
        columns = row.get("column_order")
        if not isinstance(values, Mapping) or not isinstance(columns, Sequence):
            continue
        implementation = row.get("implementation", {})
        symbol = (
            implementation.get("symbol", "")
            if isinstance(implementation, Mapping)
            else ""
        )
        ledger_case_name = selected_case_name
        if "paper_targets." in str(symbol):
            ledger_case_name = str(symbol).rsplit(".", 1)[-1]
        if ledger_case_name != selected_case_name:
            continue
        paper_reference = row.get("paper_reference", {})
        paper_table = (
            paper_reference.get("table")
            if isinstance(paper_reference, Mapping)
            else None
        )
        for feed, metric_values in values.items():
            canonical_feed = _canonical_feed(str(feed))
            if canonical_feed == "chronological" or not isinstance(
                metric_values, Sequence
            ):
                continue
            for metric, target_value in zip(columns, metric_values):
                candidates.append(
                    {
                        "case_name": ledger_case_name,
                        "feed_algorithm": canonical_feed,
                        "metric": str(metric),
                        "target_value": target_value,
                        "paper_table": paper_table,
                        "source": row.get("id"),
                        "provenance_status": row.get("status"),
                    }
                )
    return candidates


def _normalize_target(
    row: Mapping[str, Any], default_case_name: str
) -> Optional[Mapping[str, Any]]:
    metric = row.get("metric") or row.get("outcome_metric")
    feed = row.get("feed_algorithm") or row.get("feed") or row.get("algorithm")
    case_name = row.get("case_name") or row.get("case") or default_case_name
    target_value = row.get("target_value")
    if target_value is None:
        target_value = row.get("published_value")
    category = str(row.get("category") or row.get("kind") or "").lower()
    if target_value is None and ("target" in category or "effect" in category):
        target_value = row.get("value")
    if metric is None or feed is None or target_value is None:
        return None
    canonical_metric = _canonical_target_metric(str(metric))
    canonical_feed = _canonical_feed(str(feed))
    if canonical_metric is None or canonical_feed == "chronological":
        return None
    try:
        numeric_target = float(target_value)
    except (TypeError, ValueError):
        return None
    paper_table = row.get("paper_table") or row.get("table") or row.get("paper_location")
    return {
        "case_name": str(case_name),
        "feed_algorithm": canonical_feed,
        "metric": canonical_metric,
        "target_value": numeric_target,
        "paper_table": paper_table,
        "source": row.get("source") or row.get("citation"),
        "provenance_status": row.get("provenance_status") or row.get("status"),
    }


def _canonical_target_metric(metric: str) -> Optional[str]:
    normalized = metric.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "phi_avg": "change_phi_avg",
        "phi_avg_mean": "change_phi_avg",
        "phi_avg_relative_change": "change_phi_avg",
        "change_phi_avg": "change_phi_avg",
        "phi_max": "change_phi_max",
        "phi_max_mean": "change_phi_max",
        "phi_max_relative_change": "change_phi_max",
        "change_phi_max": "change_phi_max",
        "belief_purity": "change_belief_purity",
        "belief_purity_avg": "change_belief_purity",
        "belief_purity_relative_change": "change_belief_purity",
        "change_belief_purity": "change_belief_purity",
    }
    return aliases.get(normalized)


def _canonical_feed(feed: str) -> str:
    normalized = feed.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "belief_based": "belief",
        "belief_based_objective": "belief",
        "popularity_based": "popularity",
        "popularity_based_objective": "popularity",
        "random_objective": "random",
        "chronological_objective": "chronological",
    }
    return aliases.get(normalized, normalized)


def _load_ledger(path_value: Any) -> Optional[Any]:
    if path_value in (None, ""):
        return None
    path = Path(str(path_value))
    candidates = [path]
    if not path.is_absolute():
        repository_root = Path(__file__).resolve().parents[3]
        candidates.append(repository_root / path)
    for candidate in candidates:
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return None


def _walk_mappings(value: Any) -> List[Mapping[str, Any]]:
    rows: List[Mapping[str, Any]] = []
    if isinstance(value, Mapping):
        rows.append(value)
        for nested in value.values():
            rows.extend(_walk_mappings(nested))
    elif isinstance(value, (list, tuple)):
        for nested in value:
            rows.extend(_walk_mappings(nested))
    return rows


def _input_provenance(
    config: Paper2022Config, case_name: str
) -> Tuple[Mapping[str, Any], ...]:
    rows: List[Mapping[str, Any]] = []
    case = _selected_case(config)
    probabilities = getattr(case, "probabilities", None) if case is not None else None
    provenance_items = tuple(getattr(case, "probability_provenance", ()) or ())
    for name in ("p_online", "p_reshare", "p_reject"):
        value = getattr(probabilities, name, None) if probabilities is not None else None
        evidence = next(
            (
                item
                for item in provenance_items
                if str(getattr(item, "evidence_id", "")).endswith("." + name)
            ),
            None,
        )
        if value is None and evidence is None:
            continue
        provenance = _plain_value(getattr(evidence, "status", None))
        status = (
            "configured_from_paper"
            if str(provenance) == "paper_reported"
            else "configured_with_{}".format(provenance or "unknown_provenance")
        )
        rows.append(
            {
                "case_name": case_name,
                "input": name,
                "status": status,
                "provenance": provenance,
                "source": _plain_value(getattr(evidence, "source", None)),
                "configured_value": value,
            }
        )
    return tuple(rows)


def _selected_case(config: Paper2022Config) -> Optional[Any]:
    try:
        return getattr(config, "case", None)
    except (AttributeError, ValueError):
        return None


def _selected_case_name(config: Paper2022Config) -> str:
    selected = _plain_value(getattr(config, "selected_case_name", None))
    if selected:
        return str(selected)
    case_name = _plain_value(getattr(config, "case_name", None))
    if case_name:
        return str(case_name)
    case = _selected_case(config)
    if case is not None:
        return _case_name(case)
    cases = tuple(getattr(config, "cases", ()) or ())
    if len(cases) == 1:
        return _case_name(cases[0])
    return "unknown_case"


def _case_name(case: Any) -> str:
    if isinstance(case, Mapping):
        value = case.get("case_name") or case.get("name")
    else:
        value = getattr(case, "case_name", None) or getattr(case, "name", None)
    if value is None:
        raise ValueError("Paper case is missing case_name")
    return str(_plain_value(value))


def _profile(config: Paper2022Config) -> str:
    return str(_plain_value(getattr(config, "profile", "paper_literal")))


def _config_value(config: Any, names: Iterable[str], default: Any) -> Any:
    for name in names:
        if hasattr(config, name):
            return _plain_value(getattr(config, name))
    return default


def _int_config_value(config: Any, names: Iterable[str], default: int) -> int:
    return int(_config_value(config, names, default))


def _plain_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "value"):
        return _plain_value(getattr(value, "value"))
    return value


def _sample_sd(values: Sequence[float]) -> float:
    return 0.0 if len(values) < 2 else float(stdev(values))


def _quantile(sorted_values: Sequence[float], probability: float) -> float:
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return float(sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight)


def _deduplicate(values: Iterable[str]) -> List[str]:
    return list(dict.fromkeys(str(value) for value in values))
