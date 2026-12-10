"""Typed configuration and result records for the strict 2022 paper model.

The paper leaves several model-defining values unspecified.  This module keeps
those values paired with their evidence status so strict runs fail closed
instead of silently inheriting defaults from the exploratory Phase 1--6 model.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


EVIDENCE_STATUSES = (
    "paper_reported",
    "derived",
    "author_confirmed",
    "assumed",
    "unresolved",
)
STRICT_BLOCKING_STATUSES = ("assumed", "unresolved")
PAPER_PROFILES = ("paper_literal", "legacy_phase6")
FEED_ALGORITHMS = ("chronological", "popularity", "belief", "random")
AGENT_STATES = ("susceptible", "believe", "deny", "cured")
EXPERIMENT_WORKFLOWS = (
    "published_parameter_replay",
    "independent_recalibration",
    "appendix_confirmation",
)
EXPERIMENT_STATUSES = ("completed", "blocked")
OUTCOME_STATUSES = (
    "blocked",
    "mechanism_pass",
    "direction_pass",
    "magnitude_compatible",
    "empirical_validation_pass",
)
RUN_EVENT_TYPES = (
    "online",
    "story_tweet",
    "ordinary_tweet",
    "view_post",
    "story_reshare",
    "story_evidence",
    "belief_update",
    "state_believe",
    "state_deny",
    "reject",
)

PAPER_SIMULATION_VALUES = {
    "simulation.n_agents": 1000,
    "simulation.average_node_degree": 100,
    "simulation.average_posts_seen": 40,
    "simulation.average_posts_seen_standard_deviation": 20,
    "simulation.n_sims": 5,
    "simulation.time_bin_minutes": 60,
    "simulation.feed_algorithms": FEED_ALGORITHMS,
}

PAPER_CASE_VALUES = {
    "false_tupac_hiding": {
        "initially_infected": 0.7,
        "timesteps": 80,
        "p_online": 0.10714111,
        "p_reshare": 0.03669678,
        "p_reject": 0.01459229,
        "probability_table": "3",
    },
    "nonrumor_justin_bieber_loving_himself": {
        "initially_infected": 0.5,
        "timesteps": 40,
        "p_online": 0.06335449,
        "p_reshare": 0.0770166,
        "p_reject": 0.06335449,
        "probability_table": "3",
    },
    "false_helric_fredou": {
        "p_online": 0.1000195,
        "p_reshare": 0.02094727,
        "p_reject": 0.00696533,
        "probability_table": "6",
    },
}

PAPER_TABLE_TARGET_VALUES = {
    "table_4_false_targets": {
        "chronological": [0.0, 0.0, 0.0],
        "popularity": [6.04, 1.11, -0.10],
        "belief": [1.42, 0.11, 0.32],
        "random": [-0.04, 0.0, -0.07],
    },
    "table_5_non_false_targets": {
        "chronological": [0.0, 0.0, 0.0],
        "popularity": [6.15, 2.44, -0.35],
        "belief": [0.63, 0.10, 0.58],
        "random": [-0.37, -0.37, 0.01],
    },
    "table_7_appendix_targets": {
        "chronological": [0.0, 0.0, 0.0],
        "popularity": [1.23, 0.0, 0.31],
        "belief": [0.52, 0.0, 0.94],
        "random": [-0.43, 0.0, 0.47],
    },
}

REQUIRED_FIDELITY_LEDGER_ITEMS = (
    "parameter_table_2_shared",
    "parameter_nposts_standard_deviation",
    "parameter_table_2_false_case",
    "parameter_table_2_non_false_case",
    "parameter_table_3_probability_means",
    "parameter_table_6_probability_means",
    "table_4_false_targets",
    "table_5_non_false_targets",
    "table_7_appendix_targets",
    "figure_1_legal_state_transitions",
    "figure_7_sensitivity_protocol",
    "unresolved_figure_7_mse_definition",
    "unresolved_probability_distribution_family",
    "unresolved_probability_standard_deviations",
    "unresolved_probability_sampling_cadence",
    "unresolved_bayesian_parameters_and_sign",
    "unresolved_state_initialization_and_thresholds",
    "unresolved_initial_story_post_rule",
    "unresolved_verified_user_effects",
    "unresolved_popularity_combination",
    "unresolved_ba_construction",
    "unresolved_scheduler_visibility_seeds",
    "unresolved_helric_fixed_parameters",
)

REQUIRED_MODEL_EVIDENCE = (
    "probability_distribution_family",
    "probability_sampling_cadence",
    "p_reshare_standard_deviation",
    "p_reject_standard_deviation",
    "p_online_standard_deviation",
    "bayesian_true_distribution_mean",
    "bayesian_true_distribution_standard_deviation",
    "bayesian_agent_distribution_mean_rule",
    "bayesian_agent_distribution_standard_deviation",
    "bayesian_exponent_sign_interpretation",
    "initial_belief_distribution",
    "initial_state_assignment",
    "initial_story_post_rule",
    "online_post_and_read_rule",
    "state_transition_thresholds",
    "verified_user_proportion",
    "verified_user_reshare_effect",
    "popularity_score_combination",
    "barabasi_albert_construction",
    "scheduler_order",
    "tweet_visibility_window",
    "random_seeds",
    "helric_initially_infected",
    "helric_timesteps",
)

APPENDIX_ONLY_EVIDENCE = (
    "helric_initially_infected",
    "helric_timesteps",
)


class StrictConfigurationBlocked(RuntimeError):
    """Raised when strict execution depends on assumed or unresolved evidence."""

    def __init__(self, blockers: Sequence[str]):
        self.blockers = tuple(blockers)
        detail = "; ".join(self.blockers) if self.blockers else "unknown blocker"
        super().__init__("Strict paper2022 execution is blocked: " + detail)


@dataclass(frozen=True)
class EvidenceItem:
    """One model input together with its replication provenance."""

    evidence_id: str
    status: str
    value: Any = None
    source: str = ""
    blocker: str = ""
    model_defining: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_id, str) or not self.evidence_id:
            raise ValueError("evidence_id must be a nonempty string")
        if self.status not in EVIDENCE_STATUSES:
            raise ValueError(
                "%s has invalid evidence status %r"
                % (self.evidence_id, self.status)
            )
        if not isinstance(self.source, str) or not isinstance(self.blocker, str):
            raise TypeError("evidence source and blocker must be strings")
        if not isinstance(self.model_defining, bool):
            raise TypeError("evidence model_defining must be a boolean")
        if (
            self.model_defining
            and self.status not in STRICT_BLOCKING_STATUSES
            and not self.source
        ):
            raise ValueError(
                "%s requires an explicit evidence source" % self.evidence_id
            )

    @classmethod
    def from_raw(
        cls,
        evidence_id: str,
        raw: Any,
        force_model_defining: Optional[bool] = None,
    ) -> "EvidenceItem":
        if isinstance(raw, Mapping) and (
            "status" in raw or "provenance" in raw or "value" in raw
        ):
            status = str(raw.get("status", raw.get("provenance", "unresolved")))
            value = raw.get("value")
            source = str(raw.get("source", raw.get("paper_table", "")))
            blocker_raw = raw.get("blocker", "")
            blocker = str(blocker_raw) if blocker_raw else ""
            requested_model_defining = bool(raw.get("model_defining", True))
        else:
            status = "unresolved"
            value = raw
            source = "configuration value without an explicit evidence wrapper"
            blocker = "explicit provenance wrapper is required"
            requested_model_defining = True
        model_defining = (
            bool(force_model_defining)
            if force_model_defining is not None
            else requested_model_defining
        )
        if status not in EVIDENCE_STATUSES:
            raise ValueError(
                "%s has invalid evidence status %r; expected one of %s"
                % (evidence_id, status, ", ".join(EVIDENCE_STATUSES))
            )
        if (
            force_model_defining is True
            and status not in STRICT_BLOCKING_STATUSES
            and not source
        ):
            status = "unresolved"
            blocker = "explicit source or paper_table is required"
        return cls(
            evidence_id=evidence_id,
            status=status,
            value=copy.deepcopy(value),
            source=source,
            blocker=blocker,
            model_defining=model_defining,
        )

    def blocking_message(self) -> Optional[str]:
        if not self.model_defining or self.status not in STRICT_BLOCKING_STATUSES:
            return None
        reason = self.blocker or "evidence status is %s" % self.status
        return "%s: %s" % (self.evidence_id, reason)


@dataclass(frozen=True)
class ProbabilityParameters:
    p_online: float
    p_reshare: float
    p_reject: float

    def __post_init__(self) -> None:
        for name in ("p_online", "p_reshare", "p_reject"):
            _validate_probability(name, getattr(self, name))

    def as_dict(self) -> Dict[str, float]:
        return {
            "p_online": self.p_online,
            "p_reshare": self.p_reshare,
            "p_reject": self.p_reject,
        }


@dataclass(frozen=True)
class PaperCase:
    case_name: str
    story_id: str
    label: str
    role: str
    initially_infected: Optional[float]
    timesteps: Optional[int]
    probabilities: ProbabilityParameters
    probability_provenance: Tuple[EvidenceItem, ...] = field(default_factory=tuple)
    case_evidence: Tuple[EvidenceItem, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.case_name:
            raise ValueError("case_name must not be empty")
        if not self.story_id:
            raise ValueError("story_id must not be empty")
        if not self.label or not self.role:
            raise ValueError("case label and role must not be empty")
        if any(
            not isinstance(item, EvidenceItem)
            for item in self.probability_provenance + self.case_evidence
        ):
            raise TypeError("case provenance entries must be EvidenceItem instances")
        if self.initially_infected is not None:
            _validate_probability("initially_infected", self.initially_infected)
        if self.timesteps is not None:
            _validate_positive_int("timesteps", self.timesteps)

    def blockers(self) -> Tuple[str, ...]:
        messages = []
        for item in self.probability_provenance:
            message = item.blocking_message()
            if message:
                messages.append(message)
        for item in self.case_evidence:
            message = item.blocking_message()
            if message:
                messages.append(message)
        return tuple(messages)


@dataclass(frozen=True)
class Paper2022Config:
    """Experiment-wide paper configuration with an optional selected case."""

    schema_version: str
    profile: str
    workflow: str
    strict: bool
    fidelity_ledger_path: str
    n_agents: int
    average_node_degree: float
    average_posts_seen: float
    average_posts_seen_standard_deviation: float
    n_sims: int
    feed_algorithms: Tuple[str, ...]
    time_bin_minutes: int
    cases: Tuple[PaperCase, ...]
    model_evidence: Tuple[EvidenceItem, ...]
    observed_data: Mapping[str, Any] = field(default_factory=dict)
    reporting: Mapping[str, Any] = field(default_factory=dict)
    paper_targets: Mapping[str, Any] = field(default_factory=dict)
    selected_case_name: Optional[str] = None
    fidelity_ledger_resolved_path: str = ""
    fidelity_ledger_sha256: str = ""
    raw_config: Mapping[str, Any] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if not self.schema_version:
            raise ValueError("schema_version must not be empty")
        if self.profile not in PAPER_PROFILES:
            raise ValueError(
                "profile must be one of %s" % ", ".join(PAPER_PROFILES)
            )
        if self.profile == "paper_literal" and not self.strict:
            raise ValueError("paper_literal profile must set strict=true")
        if self.workflow not in EXPERIMENT_WORKFLOWS:
            raise ValueError(
                "workflow must be one of %s"
                % ", ".join(EXPERIMENT_WORKFLOWS)
            )
        if not isinstance(self.strict, bool):
            raise TypeError("strict must be a boolean")
        if bool(self.fidelity_ledger_resolved_path) != bool(
            self.fidelity_ledger_sha256
        ):
            raise ValueError(
                "resolved fidelity ledger path and checksum must be recorded together"
            )
        if self.fidelity_ledger_sha256 and not _is_sha256(
            self.fidelity_ledger_sha256
        ):
            raise ValueError("fidelity ledger checksum must be a SHA-256 digest")
        _validate_positive_int("n_agents", self.n_agents)
        _validate_nonnegative_number("average_node_degree", self.average_node_degree)
        if self.n_agents > 1 and self.average_node_degree > 2 * (self.n_agents - 1):
            raise ValueError("average_node_degree is impossible for the population")
        _validate_nonnegative_number("average_posts_seen", self.average_posts_seen)
        _validate_nonnegative_number(
            "average_posts_seen_standard_deviation",
            self.average_posts_seen_standard_deviation,
        )
        _validate_positive_int("n_sims", self.n_sims)
        _validate_positive_int("time_bin_minutes", self.time_bin_minutes)
        if not self.cases:
            raise ValueError("cases must contain at least one case")
        if not self.feed_algorithms:
            raise ValueError("feed_algorithms must not be empty")
        unknown = [
            algorithm
            for algorithm in self.feed_algorithms
            if algorithm not in FEED_ALGORITHMS
        ]
        if unknown:
            raise ValueError("unknown feed algorithms: %s" % ", ".join(unknown))
        if len(set(self.feed_algorithms)) != len(self.feed_algorithms):
            raise ValueError("feed_algorithms must not contain duplicates")
        if len(set(case.case_name for case in self.cases)) != len(self.cases):
            raise ValueError("case_name values must be unique")
        if self.selected_case_name is not None:
            self.get_case(self.selected_case_name)
        _validate_model_evidence(self.model_evidence)

    @classmethod
    def from_dict(
        cls,
        raw: Mapping[str, Any],
        case_name: Optional[str] = None,
    ) -> "Paper2022Config":
        """Parse the canonical strict config and provenance-wrapped variants.

        Canonical files keep Table 2 scalars under ``simulation`` and omitted
        paper details under ``model_evidence``.  For programmatic fixtures, any
        scalar may instead be ``{"value": ..., "provenance": ...}``.
        """

        if not isinstance(raw, Mapping):
            raise TypeError("Paper2022Config.from_dict expects a mapping")
        profile = str(raw.get("profile", "paper_literal"))
        strict_default = profile == "paper_literal"
        strict_raw = raw.get("strict", strict_default)
        if not isinstance(strict_raw, bool):
            raise TypeError("strict must be a boolean")
        strict = strict_raw
        workflow = str(raw.get("workflow", "published_parameter_replay"))
        lock_paper_values = profile == "paper_literal" and workflow in (
            "published_parameter_replay",
            "appendix_confirmation",
        )
        simulation_raw = raw.get("simulation", raw.get("model", {}))
        if not isinstance(simulation_raw, Mapping):
            raise TypeError("simulation must be a mapping")

        scalar_evidence = []  # type: List[EvidenceItem]
        n_agents = _parse_scalar(
            simulation_raw,
            ("n_agents",),
            "simulation.n_agents",
            scalar_evidence,
            required=True,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES["simulation.n_agents"],
            lock_paper_value=lock_paper_values,
        )
        average_node_degree = _parse_scalar(
            simulation_raw,
            ("average_node_degree", "avg_followers", "average_followers"),
            "simulation.average_node_degree",
            scalar_evidence,
            required=True,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES[
                "simulation.average_node_degree"
            ],
            lock_paper_value=lock_paper_values,
        )
        average_posts_seen = _parse_scalar(
            simulation_raw,
            ("average_posts_seen", "avg_viewed_posts"),
            "simulation.average_posts_seen",
            scalar_evidence,
            required=True,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES[
                "simulation.average_posts_seen"
            ],
            lock_paper_value=lock_paper_values,
        )
        average_posts_seen_standard_deviation = _parse_scalar(
            simulation_raw,
            (
                "average_posts_seen_standard_deviation",
                "avg_viewed_posts_std",
            ),
            "simulation.average_posts_seen_standard_deviation",
            scalar_evidence,
            required=True,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES[
                "simulation.average_posts_seen_standard_deviation"
            ],
            lock_paper_value=lock_paper_values,
        )
        n_sims = _parse_scalar(
            simulation_raw,
            ("n_sims",),
            "simulation.n_sims",
            scalar_evidence,
            default=5,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES["simulation.n_sims"],
            lock_paper_value=lock_paper_values,
        )
        time_bin_minutes = _parse_scalar(
            simulation_raw,
            ("time_bin_minutes",),
            "simulation.time_bin_minutes",
            scalar_evidence,
            default=60,
            require_provenance=strict,
            paper_expected=PAPER_SIMULATION_VALUES[
                "simulation.time_bin_minutes"
            ],
            lock_paper_value=lock_paper_values,
        )
        feed_raw = simulation_raw.get("feed_algorithms", FEED_ALGORITHMS)
        if isinstance(feed_raw, Mapping) and "value" in feed_raw:
            feed_item = EvidenceItem.from_raw(
                "simulation.feed_algorithms",
                feed_raw,
                force_model_defining=True,
            )
            scalar_evidence.append(feed_item)
            feed_raw = feed_item.value
            _validate_paper_reported_value(
                feed_item,
                PAPER_SIMULATION_VALUES["simulation.feed_algorithms"],
            )
        elif strict:
            feed_item = EvidenceItem.from_raw(
                "simulation.feed_algorithms",
                feed_raw,
                force_model_defining=True,
            )
            scalar_evidence.append(feed_item)
        if isinstance(feed_raw, str) or not isinstance(feed_raw, Sequence):
            raise TypeError("simulation.feed_algorithms must be a sequence")
        feed_algorithms = tuple(_normalize_feed_algorithm(str(item)) for item in feed_raw)
        if lock_paper_values:
            _validate_locked_value(
                "simulation.feed_algorithms",
                feed_algorithms,
                PAPER_SIMULATION_VALUES["simulation.feed_algorithms"],
            )

        evidence_mapping = raw.get("model_evidence", raw.get("evidence", {}))
        if not isinstance(evidence_mapping, Mapping):
            raise TypeError("model_evidence must be a mapping")
        evidence_by_id = {}  # type: Dict[str, EvidenceItem]
        for evidence_id in REQUIRED_MODEL_EVIDENCE:
            if evidence_id in evidence_mapping:
                item = EvidenceItem.from_raw(
                    evidence_id,
                    evidence_mapping[evidence_id],
                    force_model_defining=True,
                )
            else:
                item = EvidenceItem(
                    evidence_id=evidence_id,
                    status="unresolved",
                    value=None,
                    source="not present in configuration",
                    blocker="required model-defining evidence is missing",
                )
            evidence_by_id[evidence_id] = item
        for evidence_id, value in evidence_mapping.items():
            if evidence_id not in evidence_by_id:
                evidence_by_id[str(evidence_id)] = EvidenceItem.from_raw(
                    str(evidence_id), value
                )
        for item in scalar_evidence:
            evidence_by_id[item.evidence_id] = item

        cases_raw = raw.get("cases", raw.get("selected_cases", ()))
        if isinstance(cases_raw, Mapping):
            cases_iterable = []
            for mapped_name, case_value in cases_raw.items():
                if not isinstance(case_value, Mapping):
                    raise TypeError("each case must be a mapping")
                copied_case = dict(case_value)
                copied_case.setdefault("case_name", mapped_name)
                cases_iterable.append(copied_case)
        elif isinstance(cases_raw, Sequence) and not isinstance(cases_raw, str):
            cases_iterable = list(cases_raw)
        else:
            raise TypeError("cases must be a sequence or mapping")
        cases = tuple(
            _parse_case(
                item,
                require_provenance=strict,
                lock_paper_values=lock_paper_values,
            )
            for item in cases_iterable
        )

        selected = case_name
        if selected is None and raw.get("selected_case_name") is not None:
            selected = str(raw["selected_case_name"])
        if selected is None and len(cases) == 1:
            selected = cases[0].case_name

        targets_raw = raw.get("paper_targets", {})
        if not isinstance(targets_raw, Mapping):
            targets_raw = {
                str(index): copy.deepcopy(item)
                for index, item in enumerate(targets_raw)
            } if isinstance(targets_raw, Sequence) and not isinstance(targets_raw, str) else {}
        schema_version = str(raw.get("schema_version", "1.0"))
        fidelity_ledger_path = str(raw.get("fidelity_ledger_path", ""))
        resolved_ledger_path = ""
        ledger_sha256 = ""
        if profile == "paper_literal" and strict:
            resolved_ledger_path, ledger_sha256 = _validate_fidelity_ledger(
                fidelity_ledger_path,
                schema_version,
            )
        return cls(
            schema_version=schema_version,
            profile=profile,
            workflow=workflow,
            strict=strict,
            fidelity_ledger_path=fidelity_ledger_path,
            n_agents=int(n_agents),
            average_node_degree=float(average_node_degree),
            average_posts_seen=float(average_posts_seen),
            average_posts_seen_standard_deviation=float(
                average_posts_seen_standard_deviation
            ),
            n_sims=int(n_sims),
            feed_algorithms=feed_algorithms,
            time_bin_minutes=int(time_bin_minutes),
            cases=cases,
            model_evidence=tuple(evidence_by_id.values()),
            observed_data=copy.deepcopy(raw.get("observed_data", {})),
            reporting=copy.deepcopy(raw.get("reporting", {})),
            paper_targets=copy.deepcopy(targets_raw),
            selected_case_name=selected,
            fidelity_ledger_resolved_path=resolved_ledger_path,
            fidelity_ledger_sha256=ledger_sha256,
            raw_config=copy.deepcopy(dict(raw)),
        )

    @property
    def case(self) -> PaperCase:
        if self.selected_case_name is not None:
            return self.get_case(self.selected_case_name)
        if len(self.cases) == 1:
            return self.cases[0]
        raise ValueError(
            "a case must be selected with config.for_case(case_name)"
        )

    def get_case(self, case_name: str) -> PaperCase:
        for paper_case in self.cases:
            if paper_case.case_name == case_name:
                return paper_case
        raise KeyError("unknown paper2022 case: %s" % case_name)

    def for_case(self, case_name: str) -> "Paper2022Config":
        self.get_case(case_name)
        return replace(self, selected_case_name=case_name)

    def evidence(self, evidence_id: str) -> EvidenceItem:
        for item in self.model_evidence:
            if item.evidence_id == evidence_id:
                return item
        raise KeyError("unknown model evidence: %s" % evidence_id)

    def evidence_value(self, evidence_id: str) -> Any:
        return self.evidence(evidence_id).value

    def blockers(self) -> Tuple[str, ...]:
        messages = []  # type: List[str]
        selected_case = None  # type: Optional[PaperCase]
        if self.selected_case_name is not None or len(self.cases) == 1:
            selected_case = self.case
        for item in self.model_evidence:
            if (
                item.evidence_id in APPENDIX_ONLY_EVIDENCE
                and selected_case is not None
                and selected_case.role != "appendix_confirmation"
            ):
                continue
            message = item.blocking_message()
            if message:
                messages.append(message)
        if selected_case is not None:
            messages.extend(selected_case.blockers())
        else:
            for paper_case in self.cases:
                messages.extend(paper_case.blockers())
        return tuple(messages)

    def assert_runnable(self) -> None:
        blockers = self.blockers()
        if self.strict and blockers:
            raise StrictConfigurationBlocked(blockers)

    def probability_standard_deviation(self, probability_name: str) -> float:
        key = "%s_standard_deviation" % probability_name
        value = self.evidence_value(key)
        if value is None:
            raise StrictConfigurationBlocked(("%s has no value" % key,))
        return float(value)

    def to_dict(self) -> Dict[str, Any]:
        result = copy.deepcopy(dict(self.raw_config))
        if not result:
            result = _jsonable(asdict(self))
        if self.selected_case_name is not None:
            result["selected_case_name"] = self.selected_case_name
        if self.fidelity_ledger_resolved_path:
            result["fidelity_ledger_resolved_path"] = (
                self.fidelity_ledger_resolved_path
            )
            result["fidelity_ledger_sha256"] = self.fidelity_ledger_sha256
        return result


@dataclass(frozen=True)
class WorldSeeds:
    """Independent deterministic streams used by the paper model."""

    topology: int
    beliefs: int
    states: int
    activity: int
    feed_sampling: int
    behavior: int

    def __post_init__(self) -> None:
        for name in (
            "topology",
            "beliefs",
            "states",
            "activity",
            "feed_sampling",
            "behavior",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("world seed %s must be a non-negative integer" % name)

    @classmethod
    def from_base_seed(cls, base_seed: int) -> "WorldSeeds":
        if isinstance(base_seed, bool) or not isinstance(base_seed, int):
            raise TypeError("base_seed must be an integer")
        if base_seed < 0:
            raise ValueError("base_seed must be non-negative")
        values = {}
        for stream_name in (
            "topology",
            "beliefs",
            "states",
            "activity",
            "feed_sampling",
            "behavior",
        ):
            digest = hashlib.sha256(
                ("paper2022:%d:%s" % (base_seed, stream_name)).encode("utf-8")
            ).digest()
            values[stream_name] = int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)
        return cls(**values)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "WorldSeeds":
        return cls(
            topology=int(raw["topology"]),
            beliefs=int(raw["beliefs"]),
            states=int(raw["states"]),
            activity=int(raw["activity"]),
            feed_sampling=int(raw["feed_sampling"]),
            behavior=int(raw["behavior"]),
        )

    def as_dict(self) -> Dict[str, int]:
        return asdict(self)


@dataclass
class PaperPost:
    post_id: str
    author_id: int
    timestamp: int
    sequence: int
    story_id: str
    is_story: bool
    source_post_id: Optional[str] = None
    retweet_count: int = 0

    def __post_init__(self) -> None:
        if (
            isinstance(self.sequence, bool)
            or not isinstance(self.sequence, int)
            or self.sequence < 0
        ):
            raise ValueError("post sequence must be a non-negative integer")
        if self.post_id != "post-%08d" % self.sequence:
            raise ValueError("post_id must be the stable ID derived from sequence")
        if isinstance(self.author_id, bool) or not isinstance(self.author_id, int) or self.author_id < 0:
            raise ValueError("post author_id must be a non-negative integer")
        if isinstance(self.timestamp, bool) or not isinstance(self.timestamp, int):
            raise TypeError("post timestamp must be an integer timestep")
        if not self.story_id:
            raise ValueError("post story_id must not be empty")
        if not isinstance(self.is_story, bool):
            raise TypeError("post is_story must be a boolean")
        if self.source_post_id is not None and not _is_stable_post_id(
            self.source_post_id
        ):
            raise ValueError("post source_post_id must use a stable post ID")
        if self.source_post_id == self.post_id:
            raise ValueError("a post cannot retweet itself")
        if isinstance(self.retweet_count, bool) or not isinstance(self.retweet_count, int) or self.retweet_count < 0:
            raise ValueError("post retweet_count must be a non-negative integer")


@dataclass
class PaperAgent:
    agent_id: int
    belief: float
    state: str = "susceptible"
    followees: set = field(default_factory=set)
    followers: set = field(default_factory=set)
    post_ids: List[str] = field(default_factory=list)
    story_tweet_count: int = 0
    verified: bool = False
    sampled_probabilities: Dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if isinstance(self.agent_id, bool) or not isinstance(self.agent_id, int) or self.agent_id < 0:
            raise ValueError("agent_id must be a non-negative integer")
        _validate_probability("agent belief", self.belief)
        if self.state not in AGENT_STATES:
            raise ValueError("invalid paper2022 agent state: %s" % self.state)
        if not isinstance(self.followees, set) or not isinstance(self.followers, set):
            raise TypeError("agent followees and followers must be sets")
        if not isinstance(self.post_ids, list):
            raise TypeError("agent post_ids must be a list")
        if len(set(self.post_ids)) != len(self.post_ids) or any(
            not _is_stable_post_id(post_id) for post_id in self.post_ids
        ):
            raise ValueError("agent post_ids must be unique stable post IDs")
        if not isinstance(self.verified, bool):
            raise TypeError("agent verified must be a boolean")
        if not isinstance(self.sampled_probabilities, dict):
            raise TypeError("agent sampled_probabilities must be a dictionary")
        if self.agent_id in self.followees or self.agent_id in self.followers:
            raise ValueError("agents cannot follow themselves")
        for related_id in self.followees.union(self.followers):
            if isinstance(related_id, bool) or not isinstance(related_id, int) or related_id < 0:
                raise ValueError("follower and followee IDs must be non-negative integers")
        if isinstance(self.story_tweet_count, bool) or not isinstance(self.story_tweet_count, int) or self.story_tweet_count < 0:
            raise ValueError("story_tweet_count must be a non-negative integer")
        for probability_name, probability in self.sampled_probabilities.items():
            if probability_name not in ("p_online", "p_reshare", "p_reject"):
                raise ValueError("unknown sampled agent probability: %s" % probability_name)
            _validate_probability(probability_name, probability)


@dataclass
class WorldSnapshot:
    case_name: str
    story_id: str
    story_label: str
    seeds: WorldSeeds
    agents: Dict[int, PaperAgent]
    posts: Dict[str, PaperPost]
    next_post_sequence: int
    world_hash: str

    def __post_init__(self) -> None:
        if not self.case_name or not self.story_id or not self.story_label:
            raise ValueError("world case_name, story_id, and story_label are required")
        if not isinstance(self.seeds, WorldSeeds):
            raise TypeError("world seeds must be a WorldSeeds instance")
        if isinstance(self.next_post_sequence, bool) or not isinstance(self.next_post_sequence, int) or self.next_post_sequence < 0:
            raise ValueError("next_post_sequence must be a non-negative integer")
        if self.world_hash and not _is_sha256(self.world_hash):
            raise ValueError("world_hash must be empty during construction or a SHA-256 hex digest")
        for agent_id, agent in self.agents.items():
            if agent_id != agent.agent_id:
                raise ValueError("world agent mapping keys must match agent_id")
            missing_neighbors = agent.followees.union(agent.followers) - set(self.agents)
            if missing_neighbors:
                raise ValueError("world agents reference neighbors outside the snapshot")
        for post_id, post in self.posts.items():
            if post_id != post.post_id:
                raise ValueError("world post mapping keys must match post_id")
            if post.author_id not in self.agents:
                raise ValueError("world post author does not exist")
            if post.source_post_id is not None and post.source_post_id not in self.posts:
                raise ValueError("world retweet source post does not exist")
        if self.posts and self.next_post_sequence <= max(
            post.sequence for post in self.posts.values()
        ):
            raise ValueError("next_post_sequence must exceed every existing post sequence")
        for agent in self.agents.values():
            for post_id in agent.post_ids:
                if post_id not in self.posts or self.posts[post_id].author_id != agent.agent_id:
                    raise ValueError("agent post_ids must reference posts authored by that agent")

    def clone(self) -> "WorldSnapshot":
        return copy.deepcopy(self)


@dataclass(frozen=True)
class RunEvent:
    sequence: int
    timestep: int
    agent_id: int
    event: str
    post_id: Optional[str] = None
    source_post_id: Optional[str] = None
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 0:
            raise ValueError("event sequence must be a non-negative integer")
        if isinstance(self.timestep, bool) or not isinstance(self.timestep, int) or self.timestep < 0:
            raise ValueError("event timestep must be a non-negative integer")
        if isinstance(self.agent_id, bool) or not isinstance(self.agent_id, int) or self.agent_id < 0:
            raise ValueError("event agent_id must be a non-negative integer")
        if self.event not in RUN_EVENT_TYPES:
            raise ValueError("invalid paper2022 event type: %s" % self.event)
        if not isinstance(self.detail, Mapping):
            raise TypeError("event detail must be a mapping")
        for post_id in (self.post_id, self.source_post_id):
            if post_id is not None and not _is_stable_post_id(post_id):
                raise ValueError("event post references must use stable post IDs")


@dataclass(frozen=True)
class RunResult:
    case_name: str
    story_id: str
    story_label: str
    feed_algorithm: str
    world_hash: str
    seeds: WorldSeeds
    timesteps: int
    phi_by_timestep: Tuple[float, ...]
    belief_purity_by_timestep: Tuple[float, ...]
    event_counts_by_timestep: Tuple[Mapping[str, int], ...]
    state_counts_by_timestep: Tuple[Mapping[str, int], ...]
    phi_avg: float
    phi_max: float
    belief_purity_avg: float
    total_story_tweets: int
    post_retweet_counts: Mapping[str, int]
    events: Tuple[RunEvent, ...]
    final_world: WorldSnapshot = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.case_name or not self.story_id or not self.story_label:
            raise ValueError("run case_name, story_id, and story_label are required")
        if self.feed_algorithm not in FEED_ALGORITHMS:
            raise ValueError("invalid run feed algorithm: %s" % self.feed_algorithm)
        if not _is_sha256(self.world_hash):
            raise ValueError("run world_hash must be a SHA-256 hex digest")
        if not isinstance(self.seeds, WorldSeeds):
            raise TypeError("run seeds must be a WorldSeeds instance")
        _validate_positive_int("run timesteps", self.timesteps)
        series = (
            ("phi_by_timestep", self.phi_by_timestep),
            ("belief_purity_by_timestep", self.belief_purity_by_timestep),
            ("event_counts_by_timestep", self.event_counts_by_timestep),
            ("state_counts_by_timestep", self.state_counts_by_timestep),
        )
        for name, values in series:
            if len(values) != self.timesteps:
                raise ValueError("%s length must equal timesteps" % name)
        for value in self.phi_by_timestep:
            _validate_nonnegative_number("Phi timestep value", value)
        for value in self.belief_purity_by_timestep:
            _validate_probability("belief purity timestep value", value)
        for rows in (self.event_counts_by_timestep, self.state_counts_by_timestep):
            for row in rows:
                if not isinstance(row, Mapping) or any(
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or value < 0
                    for value in row.values()
                ):
                    raise ValueError("run count rows must contain non-negative integers")
        for name, value in (
            ("phi_avg", self.phi_avg),
            ("phi_max", self.phi_max),
        ):
            _validate_nonnegative_number(name, value)
        _validate_probability("belief_purity_avg", self.belief_purity_avg)
        if isinstance(self.total_story_tweets, bool) or not isinstance(self.total_story_tweets, int) or self.total_story_tweets < 0:
            raise ValueError("total_story_tweets must be a non-negative integer")
        if any(
            not _is_stable_post_id(post_id)
            or isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
            for post_id, count in self.post_retweet_counts.items()
        ):
            raise ValueError("post retweet counts require stable IDs and non-negative integers")
        if tuple(event.sequence for event in self.events) != tuple(range(len(self.events))):
            raise ValueError("run event sequence values must be contiguous from zero")
        if any(event.timestep >= self.timesteps for event in self.events):
            raise ValueError("run event timestep exceeds configured timesteps")
        if not isinstance(self.final_world, WorldSnapshot):
            raise TypeError("run final_world must be a WorldSnapshot")
        final_hash = self.final_world.world_hash
        if final_hash != self.world_hash:
            raise ValueError("run and final world hashes must identify the same initial world")

    def to_dict(self, include_events: bool = True) -> Dict[str, Any]:
        result = {
            "case_name": self.case_name,
            "story_id": self.story_id,
            "story_label": self.story_label,
            "feed_algorithm": self.feed_algorithm,
            "world_hash": self.world_hash,
            "seeds": self.seeds.as_dict(),
            "timesteps": self.timesteps,
            "phi_by_timestep": list(self.phi_by_timestep),
            "belief_purity_by_timestep": list(self.belief_purity_by_timestep),
            "event_counts_by_timestep": [dict(item) for item in self.event_counts_by_timestep],
            "state_counts_by_timestep": [dict(item) for item in self.state_counts_by_timestep],
            "phi_avg": self.phi_avg,
            "phi_max": self.phi_max,
            "belief_purity_avg": self.belief_purity_avg,
            "total_story_tweets": self.total_story_tweets,
            "post_retweet_counts": dict(self.post_retweet_counts),
        }
        if include_events:
            result["events"] = [_jsonable(asdict(event)) for event in self.events]
        return result


@dataclass(frozen=True)
class ExperimentResult:
    profile: str
    workflow: str
    status: str
    blockers: Tuple[str, ...]
    runs: Tuple[RunResult, ...] = field(default_factory=tuple)
    summaries: Mapping[str, Any] = field(default_factory=dict)
    verdicts: Tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.profile not in PAPER_PROFILES:
            raise ValueError("invalid experiment profile: %s" % self.profile)
        if self.workflow not in EXPERIMENT_WORKFLOWS:
            raise ValueError("invalid experiment workflow: %s" % self.workflow)
        if self.status not in EXPERIMENT_STATUSES:
            raise ValueError("invalid experiment status: %s" % self.status)
        if self.status == "completed" and self.blockers:
            raise ValueError("completed experiments cannot retain blockers")
        if self.status == "blocked" and not self.blockers:
            raise ValueError("blocked experiments must include at least one blocker")
        if any(not isinstance(blocker, str) or not blocker for blocker in self.blockers):
            raise ValueError("experiment blockers must be nonempty strings")
        if any(not isinstance(run, RunResult) for run in self.runs):
            raise TypeError("experiment runs must be RunResult instances")
        if not isinstance(self.summaries, Mapping) or not isinstance(self.metadata, Mapping):
            raise TypeError("experiment summaries and metadata must be mappings")
        for verdict in self.verdicts:
            if not isinstance(verdict, Mapping):
                raise TypeError("experiment verdicts must be mappings")
            if verdict.get("status") not in OUTCOME_STATUSES:
                raise ValueError("invalid experiment verdict status")

    def to_dict(self, include_events: bool = False) -> Dict[str, Any]:
        return {
            "profile": self.profile,
            "workflow": self.workflow,
            "status": self.status,
            "blockers": list(self.blockers),
            "runs": [run.to_dict(include_events=include_events) for run in self.runs],
            "summaries": _jsonable(self.summaries),
            "verdicts": _jsonable(self.verdicts),
            "metadata": _jsonable(self.metadata),
        }


def _parse_case(
    raw: Any,
    require_provenance: bool = False,
    lock_paper_values: bool = False,
) -> PaperCase:
    if not isinstance(raw, Mapping):
        raise TypeError("each case must be a mapping")
    case_name = str(raw.get("case_name", ""))
    probability_raw = raw.get("probabilities", raw.get("paper_probabilities", {}))
    if not isinstance(probability_raw, Mapping):
        raise TypeError("%s.probabilities must be a mapping" % case_name)

    probability_values = {}  # type: Dict[str, float]
    probability_items = []  # type: List[EvidenceItem]
    common_provenance = raw.get("probabilities_provenance")
    expected_case = PAPER_CASE_VALUES.get(case_name, {})
    if lock_paper_values and not expected_case:
        raise ValueError(
            "paper_literal replay cannot include unknown case %r" % case_name
        )
    for probability_name in ("p_online", "p_reshare", "p_reject"):
        if probability_name not in probability_raw:
            raise KeyError("%s.probabilities.%s is required" % (case_name, probability_name))
        value_raw = probability_raw[probability_name]
        evidence_id = "cases.%s.probabilities.%s" % (case_name, probability_name)
        if isinstance(value_raw, Mapping):
            item = EvidenceItem.from_raw(
                evidence_id,
                value_raw,
                force_model_defining=True,
            )
            value = item.value
        else:
            provenance_raw = _probability_provenance_for(
                common_provenance, probability_name
            )
            if provenance_raw is None and require_provenance:
                item = EvidenceItem.from_raw(
                    evidence_id,
                    value_raw,
                    force_model_defining=True,
                )
            elif provenance_raw is None:
                item = EvidenceItem(
                    evidence_id=evidence_id,
                    status="derived",
                    value=value_raw,
                    source="non-strict configuration",
                )
            else:
                merged = dict(provenance_raw)
                merged["value"] = value_raw
                item = EvidenceItem.from_raw(
                    evidence_id,
                    merged,
                    force_model_defining=True,
                )
            value = value_raw
        if value is None:
            raise ValueError("%s has no numeric value" % evidence_id)
        if require_provenance:
            _validate_paper_reported_value(
                item,
                expected_case.get(probability_name, _MISSING),
            )
            if item.status == "paper_reported":
                _validate_probability_paper_table(
                    item,
                    expected_case.get("probability_table", ""),
                )
        if lock_paper_values:
            _validate_locked_value(
                evidence_id,
                value,
                expected_case.get(probability_name, _MISSING),
            )
        probability_values[probability_name] = float(value)
        probability_items.append(item)

    case_evidence = []  # type: List[EvidenceItem]
    initially_infected_raw = raw.get(
        "initially_infected",
        raw.get("initial_infected", _MISSING),
    )
    initially_infected = _parse_optional_case_value(
        initially_infected_raw,
        "cases.%s.initially_infected" % case_name,
        case_evidence,
        float,
        require_provenance=require_provenance,
        paper_expected=expected_case.get("initially_infected", _MISSING),
        lock_paper_value=lock_paper_values,
    )
    timesteps = _parse_optional_case_value(
        raw.get("timesteps", _MISSING),
        "cases.%s.timesteps" % case_name,
        case_evidence,
        int,
        require_provenance=require_provenance,
        paper_expected=expected_case.get("timesteps", _MISSING),
        lock_paper_value=lock_paper_values,
    )
    return PaperCase(
        case_name=case_name,
        story_id=str(raw.get("story_id", case_name)),
        label=str(raw.get("label", raw.get("expected_label", "unknown"))),
        role=str(raw.get("role", "unspecified")),
        initially_infected=initially_infected,
        timesteps=timesteps,
        probabilities=ProbabilityParameters(**probability_values),
        probability_provenance=tuple(probability_items),
        case_evidence=tuple(case_evidence),
    )


_MISSING = object()


def _parse_optional_case_value(
    raw: Any,
    evidence_id: str,
    collected_evidence: List[EvidenceItem],
    converter: Any,
    require_provenance: bool = False,
    paper_expected: Any = _MISSING,
    lock_paper_value: bool = False,
) -> Any:
    if raw is _MISSING:
        collected_evidence.append(
            EvidenceItem(
                evidence_id=evidence_id,
                status="unresolved",
                value=None,
                source="not present in configuration",
                blocker="required case value is missing",
            )
        )
        return None
    if isinstance(raw, Mapping) and (
        "value" in raw or "status" in raw or "provenance" in raw
    ):
        item = EvidenceItem.from_raw(
            evidence_id,
            raw,
            force_model_defining=True,
        )
        collected_evidence.append(item)
        if item.value is None:
            return None
        if require_provenance:
            _validate_paper_reported_value(item, paper_expected)
        converted = converter(item.value)
        if lock_paper_value:
            _validate_locked_value(evidence_id, converted, paper_expected)
        return converted
    if raw is None:
        collected_evidence.append(
            EvidenceItem(
                evidence_id=evidence_id,
                status="unresolved",
                value=None,
                source="configuration",
                blocker="required case value is null",
            )
        )
        return None
    if require_provenance:
        collected_evidence.append(
            EvidenceItem.from_raw(
                evidence_id,
                raw,
                force_model_defining=True,
            )
        )
    converted = converter(raw)
    if lock_paper_value:
        _validate_locked_value(evidence_id, converted, paper_expected)
    return converted


def _probability_provenance_for(
    raw: Any,
    probability_name: str,
) -> Optional[Mapping[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    nested = raw.get(probability_name)
    if isinstance(nested, Mapping):
        return nested
    if "status" in raw or "provenance" in raw:
        return raw
    return None


def _parse_scalar(
    mapping: Mapping[str, Any],
    aliases: Sequence[str],
    evidence_id: str,
    collected_evidence: List[EvidenceItem],
    required: bool = False,
    default: Any = None,
    require_provenance: bool = False,
    paper_expected: Any = _MISSING,
    lock_paper_value: bool = False,
) -> Any:
    sentinel = object()
    raw = sentinel
    for alias in aliases:
        if alias in mapping:
            raw = mapping[alias]
            break
    if raw is sentinel:
        if required:
            raise KeyError("%s is required" % evidence_id)
        raw = default
    if isinstance(raw, Mapping) and (
        "value" in raw or "status" in raw or "provenance" in raw
    ):
        item = EvidenceItem.from_raw(
            evidence_id,
            raw,
            force_model_defining=True,
        )
        collected_evidence.append(item)
        if item.value is None:
            raise ValueError("%s has no value" % evidence_id)
        if paper_expected is not _MISSING:
            _validate_paper_reported_value(item, paper_expected)
        if lock_paper_value:
            _validate_locked_value(evidence_id, item.value, paper_expected)
        return item.value
    if require_provenance:
        collected_evidence.append(
            EvidenceItem.from_raw(
                evidence_id,
                raw,
                force_model_defining=True,
            )
        )
    if lock_paper_value:
        _validate_locked_value(evidence_id, raw, paper_expected)
    return raw


def _raw_value(raw: Any) -> Any:
    if isinstance(raw, Mapping) and "value" in raw:
        return raw["value"]
    return raw


def _normalize_feed_algorithm(name: str) -> str:
    aliases = {
        "beliefs": "belief",
        "shared_beliefs": "belief",
        "shared-beliefs": "belief",
    }
    return aliases.get(name, name)


def _validate_model_evidence(items: Iterable[EvidenceItem]) -> None:
    item_list = tuple(items)
    if any(not isinstance(item, EvidenceItem) for item in item_list):
        raise TypeError("model_evidence entries must be EvidenceItem instances")
    if len({item.evidence_id for item in item_list}) != len(item_list):
        raise ValueError("model_evidence IDs must be unique")
    by_id = {item.evidence_id: item for item in item_list}
    for key in REQUIRED_MODEL_EVIDENCE:
        item = by_id.get(key)
        if item is None or item.value is None:
            continue
        value = item.value
        if key.endswith("_standard_deviation"):
            _validate_nonnegative_number(key, value)
            if key.startswith("bayesian_") and float(value) == 0:
                raise ValueError("%s must be greater than zero" % key)
        elif key == "bayesian_true_distribution_mean":
            _validate_probability(key, value)
        elif key == "verified_user_proportion":
            _validate_probability(key, value)
        elif key == "verified_user_reshare_effect":
            multiplier = _numeric_effect(value)
            if multiplier <= 0:
                raise ValueError("verified_user_reshare_effect must be positive")
        elif key == "state_transition_thresholds":
            _validate_thresholds(value)
        elif key == "barabasi_albert_construction":
            _validate_ba_construction(value)
        elif key == "random_seeds":
            _validate_experiment_seed_specification(value)


def _validate_paper_reported_value(item: EvidenceItem, expected: Any) -> None:
    """Prevent arbitrary values from being labelled as paper-reported inputs."""

    if item.status != "paper_reported":
        return
    if expected is _MISSING:
        raise ValueError(
            "%s cannot be marked paper_reported because the strict schema has "
            "no locked paper value for it" % item.evidence_id
        )
    if not _values_match(item.value, expected):
        raise ValueError(
            "%s is marked paper_reported but value %r does not match locked "
            "paper value %r" % (item.evidence_id, item.value, expected)
        )


def _validate_locked_value(evidence_id: str, actual: Any, expected: Any) -> None:
    if expected is _MISSING:
        raise ValueError(
            "%s has no locked value for paper_literal replay" % evidence_id
        )
    if not _values_match(actual, expected):
        raise ValueError(
            "%s value %r does not match locked paper_literal value %r"
            % (evidence_id, actual, expected)
        )


def _values_match(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (tuple, list)):
        return (
            isinstance(actual, Sequence)
            and not isinstance(actual, str)
            and tuple(actual) == tuple(expected)
        )
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return (
            isinstance(actual, (int, float))
            and not isinstance(actual, bool)
            and abs(float(actual) - float(expected)) <= 1e-12
        )
    return actual == expected


def _validate_probability_paper_table(
    item: EvidenceItem,
    expected_table: str,
) -> None:
    if not expected_table:
        raise ValueError(
            "%s has no locked paper table provenance" % item.evidence_id
        )
    normalized_source = item.source.lower().replace(" ", "")
    if expected_table not in normalized_source:
        raise ValueError(
            "%s must cite paper Table %s, not %r"
            % (item.evidence_id, expected_table, item.source)
        )


def _validate_thresholds(raw: Any) -> None:
    if not isinstance(raw, Mapping):
        raise TypeError("state_transition_thresholds must be a mapping")
    deny_max = raw.get("deny_max", raw.get("deny_below"))
    believe_min = raw.get("believe_min", raw.get("believe_above"))
    if deny_max is None or believe_min is None:
        raise ValueError(
            "state_transition_thresholds needs deny_max and believe_min"
        )
    _validate_probability("state_transition_thresholds.deny_max", deny_max)
    _validate_probability("state_transition_thresholds.believe_min", believe_min)
    if float(deny_max) >= float(believe_min):
        raise ValueError("deny_max must be less than believe_min")


def _validate_experiment_seed_specification(raw: Any) -> None:
    """Validate the base seed that the five-run orchestrator actually consumes."""

    if isinstance(raw, bool):
        raise TypeError("random_seeds must be a non-negative base seed")
    if isinstance(raw, int):
        if raw < 0:
            raise ValueError("random_seeds base seed must be non-negative")
        return
    if isinstance(raw, Mapping) and set(raw) == {"base_seed"}:
        base_seed = raw["base_seed"]
        if isinstance(base_seed, bool) or not isinstance(base_seed, int):
            raise TypeError("random_seeds.base_seed must be an integer")
        if base_seed < 0:
            raise ValueError("random_seeds.base_seed must be non-negative")
        return
    raise ValueError(
        "random_seeds must be an integer or {'base_seed': integer}; explicit "
        "WorldSeeds mappings are not supported by the five-run orchestrator"
    )


def _validate_fidelity_ledger(
    path_value: str,
    config_schema_version: str,
) -> Tuple[str, str]:
    """Require a structurally valid ledger that agrees with locked paper inputs."""

    if not path_value:
        raise ValueError("paper_literal requires a nonempty fidelity_ledger_path")
    requested_path = Path(path_value).expanduser()
    if requested_path.is_absolute():
        candidates = (requested_path,)
    else:
        repository_root = Path(__file__).resolve().parents[3]
        candidates = (Path.cwd() / requested_path, repository_root / requested_path)
    ledger_path = next(
        (candidate.resolve() for candidate in candidates if candidate.is_file()),
        None,
    )
    if ledger_path is None:
        raise ValueError(
            "paper_literal fidelity ledger does not exist: %s" % requested_path
        )
    try:
        ledger_bytes = ledger_path.read_bytes()
        ledger = json.loads(ledger_bytes.decode("utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("paper_literal fidelity ledger is not valid JSON") from error
    if not isinstance(ledger, Mapping):
        raise ValueError("paper_literal fidelity ledger must contain a JSON object")
    if str(ledger.get("schema_version", "")) != config_schema_version:
        raise ValueError(
            "fidelity ledger schema_version must match the paper2022 config"
        )
    if set(ledger.get("status_vocabulary", ())) != set(EVIDENCE_STATUSES):
        raise ValueError(
            "fidelity ledger status_vocabulary must match the strict schema"
        )
    strict_gate = ledger.get("strict_gate")
    if not isinstance(strict_gate, Mapping) or set(
        strict_gate.get("blocking_statuses", ())
    ) != set(STRICT_BLOCKING_STATUSES):
        raise ValueError(
            "fidelity ledger strict_gate must declare assumed and unresolved blockers"
        )
    paper = ledger.get("paper")
    if not isinstance(paper, Mapping) or paper.get("year") != 2022:
        raise ValueError("fidelity ledger must identify the replicated 2022 paper")
    items_raw = ledger.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        raise ValueError("fidelity ledger items must be a nonempty list")
    items = {}  # type: Dict[str, Mapping[str, Any]]
    for index, item in enumerate(items_raw):
        if not isinstance(item, Mapping):
            raise ValueError("fidelity ledger item %d must be an object" % index)
        required_fields = {
            "id",
            "category",
            "status",
            "required_for_strict_execution",
            "paper_reference",
            "statement",
            "unit",
            "implementation",
            "tests",
        }
        missing_fields = sorted(required_fields - set(item))
        if missing_fields:
            raise ValueError(
                "fidelity ledger item %d is missing required fields: %s"
                % (index, ", ".join(missing_fields))
            )
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("every fidelity ledger item needs a nonempty id")
        if item_id in items:
            raise ValueError("duplicate fidelity ledger item id: %s" % item_id)
        if not isinstance(item.get("category"), str) or not item.get("category"):
            raise ValueError("fidelity ledger item %s needs a category" % item_id)
        if item.get("status") not in EVIDENCE_STATUSES:
            raise ValueError("invalid fidelity ledger status for %s" % item_id)
        if not isinstance(item.get("required_for_strict_execution"), bool):
            raise ValueError(
                "%s must declare required_for_strict_execution" % item_id
            )
        workflow_scopes = {}
        for field_name in (
            "blocking_workflows",
            "candidate_supplied_workflows",
        ):
            raw_workflows = item.get(field_name)
            if raw_workflows is None:
                workflow_scopes[field_name] = set()
                continue
            if (
                not isinstance(raw_workflows, list)
                or not raw_workflows
                or any(
                    not isinstance(workflow, str) or not workflow
                    for workflow in raw_workflows
                )
            ):
                raise ValueError(
                    "%s.%s must be a nonempty workflow list"
                    % (item_id, field_name)
                )
            if len(set(raw_workflows)) != len(raw_workflows):
                raise ValueError(
                    "%s.%s must not contain duplicates"
                    % (item_id, field_name)
                )
            unknown_workflows = sorted(
                set(raw_workflows) - set(EXPERIMENT_WORKFLOWS)
            )
            if unknown_workflows:
                raise ValueError(
                    "%s.%s contains unknown workflows: %s"
                    % (
                        item_id,
                        field_name,
                        ", ".join(unknown_workflows),
                    )
                )
            workflow_scopes[field_name] = set(raw_workflows)
        overlapping_workflows = sorted(
            workflow_scopes["blocking_workflows"]
            & workflow_scopes["candidate_supplied_workflows"]
        )
        if overlapping_workflows:
            raise ValueError(
                "%s cannot block and candidate-supply the same workflows: %s"
                % (item_id, ", ".join(overlapping_workflows))
            )
        paper_reference = item.get("paper_reference")
        if (
            not isinstance(paper_reference, Mapping)
            or not paper_reference.get("section")
            or "page" not in paper_reference
        ):
            raise ValueError(
                "%s must provide paper_reference section and page" % item_id
            )
        if not isinstance(item.get("statement"), str) or not item.get("statement"):
            raise ValueError("%s must provide a nonempty statement" % item_id)
        unit = item.get("unit")
        valid_unit = (
            isinstance(unit, str)
            and bool(unit)
        ) or (
            isinstance(unit, Mapping)
            and bool(unit)
            and all(
                isinstance(key, str)
                and bool(key)
                and isinstance(value, str)
                and bool(value)
                for key, value in unit.items()
            )
        )
        if not valid_unit:
            raise ValueError("%s must provide a nonempty unit" % item_id)
        implementation = item.get("implementation")
        if (
            not isinstance(implementation, Mapping)
            or not implementation.get("file")
            or not implementation.get("symbol")
        ):
            raise ValueError(
                "%s must provide implementation file and symbol" % item_id
            )
        tests = item.get("tests")
        if (
            not isinstance(tests, list)
            or not tests
            or any(not isinstance(test, str) or not test for test in tests)
        ):
            raise ValueError("%s must provide nonempty test references" % item_id)
        items[item_id] = item
    missing_items = sorted(set(REQUIRED_FIDELITY_LEDGER_ITEMS) - set(items))
    if missing_items:
        raise ValueError(
            "fidelity ledger is missing required items: %s"
            % ", ".join(missing_items)
        )

    expected_table_2_shared = {
        "n_agents": PAPER_SIMULATION_VALUES["simulation.n_agents"],
        "average_node_degree": PAPER_SIMULATION_VALUES[
            "simulation.average_node_degree"
        ],
        "average_posts_seen": PAPER_SIMULATION_VALUES[
            "simulation.average_posts_seen"
        ],
        "n_sims": PAPER_SIMULATION_VALUES["simulation.n_sims"],
    }
    expected_table_3 = {
        case_name: {
            key: value
            for key, value in case_values.items()
            if key in ("p_online", "p_reshare", "p_reject")
        }
        for case_name, case_values in PAPER_CASE_VALUES.items()
        if case_values.get("probability_table") == "3"
    }
    expected_table_6 = {
        key: value
        for key, value in PAPER_CASE_VALUES["false_helric_fredou"].items()
        if key in ("p_online", "p_reshare", "p_reject")
    }
    ledger_expectations = {
        "parameter_table_2_shared": expected_table_2_shared,
        "parameter_nposts_standard_deviation": PAPER_SIMULATION_VALUES[
            "simulation.average_posts_seen_standard_deviation"
        ],
        "parameter_table_2_false_case": {
            "initially_infected": PAPER_CASE_VALUES["false_tupac_hiding"][
                "initially_infected"
            ],
            "timesteps": PAPER_CASE_VALUES["false_tupac_hiding"]["timesteps"],
        },
        "parameter_table_2_non_false_case": {
            "initially_infected": PAPER_CASE_VALUES[
                "nonrumor_justin_bieber_loving_himself"
            ]["initially_infected"],
            "timesteps": PAPER_CASE_VALUES[
                "nonrumor_justin_bieber_loving_himself"
            ]["timesteps"],
        },
        "parameter_table_3_probability_means": expected_table_3,
        "parameter_table_6_probability_means": expected_table_6,
        **PAPER_TABLE_TARGET_VALUES,
    }
    for item_id, expected_value in ledger_expectations.items():
        _validate_locked_value(
            "fidelity_ledger.%s.value" % item_id,
            items[item_id].get("value", _MISSING),
            expected_value,
        )
    for item_id, expected_table in (
        ("table_4_false_targets", "4"),
        ("table_5_non_false_targets", "5"),
        ("table_7_appendix_targets", "7"),
    ):
        item = items[item_id]
        paper_reference = item.get("paper_reference")
        if (
            item.get("status") != "paper_reported"
            or not isinstance(paper_reference, Mapping)
            or str(paper_reference.get("table")) != expected_table
        ):
            raise ValueError(
                "%s must retain paper_reported provenance from Table %s"
                % (item_id, expected_table)
            )
    return str(ledger_path), hashlib.sha256(ledger_bytes).hexdigest()


def _validate_ba_construction(raw: Any) -> None:
    if not isinstance(raw, Mapping):
        raise TypeError("barabasi_albert_construction must be a mapping")
    attachment_m = raw.get("attachment_m", raw.get("m"))
    if attachment_m is None:
        raise ValueError("barabasi_albert_construction needs attachment_m")
    _validate_positive_int("barabasi_albert_construction.attachment_m", attachment_m)
    if not raw.get("initial_graph"):
        raise ValueError("barabasi_albert_construction needs initial_graph")
    if not raw.get("edge_projection", raw.get("projection")):
        raise ValueError("barabasi_albert_construction needs edge_projection")
    if not raw.get("attachment_rule"):
        raise ValueError("barabasi_albert_construction needs attachment_rule")


def _numeric_effect(raw: Any) -> float:
    if isinstance(raw, Mapping):
        raw = raw.get("multiplier", raw.get("value"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise TypeError("verified user effect must contain a numeric multiplier")
    return float(raw)


def _is_stable_post_id(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("post-"):
        return False
    suffix = value[len("post-") :]
    return len(suffix) >= 8 and suffix.isdigit()


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _validate_probability(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("%s must be numeric" % name)
    if not 0.0 <= float(value) <= 1.0:
        raise ValueError("%s must be between 0 and 1" % name)


def _validate_positive_int(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("%s must be a positive integer" % name)


def _validate_nonnegative_number(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("%s must be numeric" % name)
    if float(value) < 0:
        raise ValueError("%s must be non-negative" % name)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "__dataclass_fields__"):
        return _jsonable(asdict(value))
    try:
        json.dumps(value)
    except TypeError:
        return str(value)
    return value


def mean_or_zero(values: Sequence[float]) -> float:
    """Small shared helper that keeps result assembly dependency-free."""

    return mean(values) if values else 0.0
