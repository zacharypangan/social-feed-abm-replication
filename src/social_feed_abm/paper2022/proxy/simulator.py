"""Paper-state-machine adapter used only by the isolated proxy estimators.

This module reuses the tested low-level world initialization and event loop,
but deliberately does not construct ``Paper2022Config`` or call the strict
experiment/reporting APIs. Proxy assumptions remain labelled in the enclosing
artifact and never become eligible strict evidence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from ..model import initialize_paper_world, run_paper2022
from ..schema import PaperCase, ProbabilityParameters, WorldSeeds


PROXY_MECHANISM_DEFAULTS = {
    "probability_family": "fixed",
    "probability_sampling_cadence": "per_agent_initialization",
    "initial_story_post_rule": "source_once",
    "scheduler_order": "fixed",
    "tweet_visibility": "next_timestep",
    "popularity_combination": "lexicographic",
    "barabasi_albert": "m50_bidirectional",
    "initial_belief_distribution": "uniform",
}


@dataclass(frozen=True)
class ProxyRuntimeConfig:
    """Minimal duck-typed config accepted by the Paper-2022 event loop."""

    profile: str
    strict: bool
    n_agents: int
    average_node_degree: float
    average_posts_seen: float
    average_posts_seen_standard_deviation: float
    n_sims: int
    feed_algorithms: Tuple[str, ...]
    time_bin_minutes: int
    case: PaperCase
    runtime_evidence: Mapping[str, Any]
    probability_standard_deviations: Mapping[str, float]

    def __post_init__(self) -> None:
        if self.profile != "paper_proxy" or self.strict:
            raise ValueError("proxy runtime must remain profile=paper_proxy, strict=false")
        if self.n_agents < 2:
            raise ValueError("proxy runtime needs at least two agents")
        if self.case.timesteps is None or self.case.initially_infected is None:
            raise ValueError("proxy runtime case must define its scenario horizon/state")

    def assert_runnable(self) -> None:
        """The proxy schema validates assumptions before this adapter is built."""

    def evidence_value(self, evidence_id: str) -> Any:
        if evidence_id not in self.runtime_evidence:
            raise KeyError("proxy runtime evidence is missing {0}".format(evidence_id))
        return self.runtime_evidence[evidence_id]

    def probability_standard_deviation(self, probability_name: str) -> float:
        try:
            return float(self.probability_standard_deviations[probability_name])
        except KeyError:
            raise KeyError(
                "proxy runtime lacks {0} standard deviation".format(probability_name)
            )


def build_proxy_runtime_config(
    raw_config: Mapping[str, Any],
    *,
    case_name: str,
    parameters: Mapping[str, float],
    mechanism: Optional[Mapping[str, Any]] = None,
) -> ProxyRuntimeConfig:
    """Translate one compatibility particle into an explicitly proxy runtime."""

    mechanism_values = dict(PROXY_MECHANISM_DEFAULTS)
    mechanism_values.update(dict(mechanism or {}))
    fixed = _mapping(raw_config.get("paper_fixed_values"), "paper_fixed_values")
    simulation = _mapping(fixed.get("simulation"), "paper_fixed_values.simulation")
    cases = _mapping(fixed.get("cases"), "paper_fixed_values.cases")
    case_raw = _mapping(cases.get(case_name), "paper_fixed_values.cases." + case_name)

    probability_family = _choice(
        mechanism_values["probability_family"],
        {
            "fixed": "fixed",
            "clipped_normal": "clipped_normal",
            "clipped-normal": "clipped_normal",
            "beta": "beta",
        },
        "probability_family",
    )
    cadence = _choice(
        mechanism_values["probability_sampling_cadence"],
        {
            "per_agent_initialization": "per_agent_initialization",
            "per_agent_per_timestep": "per_agent_per_timestep",
            "per_decision": "per_decision",
        },
        "probability_sampling_cadence",
    )
    initial_story = _choice(
        mechanism_values["initial_story_post_rule"],
        {
            "source_once": "source_once_random",
            "one_source": "source_once_random",
            "all_initial_believers": "each_initial_believer",
        },
        "initial_story_post_rule",
    )
    scheduler = _choice(
        mechanism_values["scheduler_order"],
        {
            "fixed": "fixed_ascending",
            "fixed_ascending": "fixed_ascending",
            "shuffled": "shuffled_per_timestep",
            "shuffled_per_timestep": "shuffled_per_timestep",
        },
        "scheduler_order",
    )
    visibility = _choice(
        mechanism_values["tweet_visibility"],
        {
            "immediate": "immediate",
            "next_timestep": "next_timestep",
        },
        "tweet_visibility",
    )
    popularity = _popularity_rule(
        mechanism_values["popularity_combination"],
        parameters,
    )
    ba = _ba_rule(mechanism_values["barabasi_albert"])
    initial_belief = _initial_belief_rule(
        mechanism_values["initial_belief_distribution"],
        parameters,
    )

    shared_scale = _bounded_parameter(
        parameters, "bayesian_shared_scale", 0.25, lower_exclusive=0.0
    )
    state_threshold = _bounded_parameter(
        parameters, "symmetric_state_threshold", 0.2, lower=0.0, upper=0.5
    )
    verified_composite = _bounded_parameter(
        parameters, "verified_influence_composite", 0.0, lower=0.0
    )
    verified_rate = float(mechanism_values.get("verified_rate_scenario", 0.1))
    if not 0.0 <= verified_rate <= 1.0:
        raise ValueError("verified_rate_scenario must be between zero and one")
    if verified_composite and verified_rate <= 0.0:
        raise ValueError(
            "positive verified composite needs a positive rate scenario"
        )
    verified_multiplier = (
        1.0
        if verified_composite == 0.0
        else 1.0 + (verified_composite / verified_rate)
    )
    label = str(case_raw.get("label", ""))
    true_center = 0.0 if label == "false" else 1.0
    runtime = {
        "probability_distribution_family": probability_family,
        "probability_sampling_cadence": cadence,
        "bayesian_true_distribution_mean": true_center,
        "bayesian_true_distribution_standard_deviation": shared_scale,
        "bayesian_agent_distribution_mean_rule": "current_belief",
        "bayesian_agent_distribution_standard_deviation": shared_scale,
        "bayesian_exponent_sign_interpretation": "standard_gaussian_negative",
        "initial_belief_distribution": initial_belief,
        "initial_state_assignment": "sample_without_replacement",
        "initial_story_post_rule": initial_story,
        "online_post_and_read_rule": "figure1_deterministic_post_and_read",
        "state_transition_thresholds": {
            "deny_max": state_threshold,
            "believe_min": 1.0 - state_threshold,
        },
        "verified_user_proportion": verified_rate,
        "verified_user_reshare_effect": verified_multiplier,
        "popularity_score_combination": popularity,
        "barabasi_albert_construction": ba,
        "scheduler_order": scheduler,
        "tweet_visibility_window": visibility,
    }
    probabilities = _mapping(case_raw.get("probabilities"), "case probabilities")
    paper_case = PaperCase(
        case_name=case_name,
        story_id="proxy-story",
        label=label,
        role=str(case_raw.get("role", "proxy")),
        initially_infected=float(case_raw["initially_infected"]),
        timesteps=int(case_raw["timesteps"]),
        probabilities=ProbabilityParameters(
            p_online=float(probabilities["p_online"]),
            p_reshare=float(probabilities["p_reshare"]),
            p_reject=float(probabilities["p_reject"]),
        ),
    )
    standard_deviations = {
        name: _bounded_parameter(
            parameters,
            name + "_standard_deviation",
            0.0,
            lower=0.0,
        )
        for name in ("p_online", "p_reshare", "p_reject")
    }
    return ProxyRuntimeConfig(
        profile="paper_proxy",
        strict=False,
        n_agents=int(simulation["n_agents"]),
        average_node_degree=float(simulation["average_node_degree"]),
        average_posts_seen=float(simulation["average_posts_seen"]),
        average_posts_seen_standard_deviation=float(
            simulation["average_posts_seen_standard_deviation"]
        ),
        n_sims=1,
        feed_algorithms=("chronological", "popularity", "belief", "random"),
        time_bin_minutes=int(simulation.get("time_bin_minutes", 60)),
        case=paper_case,
        runtime_evidence=runtime,
        probability_standard_deviations=standard_deviations,
    )


class PaperProxySummaryEvaluator:
    """Callable bridge from inference particles to scale-free ABM summaries."""

    def __init__(
        self,
        raw_config: Mapping[str, Any],
        *,
        case_name: str,
        target_names: Sequence[str],
        default_mechanism: Optional[Mapping[str, Any]] = None,
        feed_algorithm: str = "chronological",
        fit_fraction: float = 1.0,
    ) -> None:
        self.raw_config = dict(raw_config)
        self.case_name = case_name
        self.target_names = tuple(str(name) for name in target_names)
        self.default_mechanism = dict(default_mechanism or {})
        self.feed_algorithm = feed_algorithm
        if not 0.0 < float(fit_fraction) <= 1.0:
            raise ValueError("fit_fraction must be in (0, 1]")
        self.fit_fraction = float(fit_fraction)

    def __call__(
        self,
        parameters: Mapping[str, float],
        seed: int,
        context: Optional[Mapping[str, Any]] = None,
    ) -> Mapping[str, float]:
        context_values = dict(context or {})
        mechanism = dict(self.default_mechanism)
        mechanism.update(dict(context_values.get("mechanism", {})))
        runtime = build_proxy_runtime_config(
            self.raw_config,
            case_name=self.case_name,
            parameters=parameters,
            mechanism=mechanism,
        )
        world = initialize_paper_world(runtime, WorldSeeds.from_base_seed(int(seed)))
        feed = str(context_values.get("feed_algorithm", self.feed_algorithm))
        run = run_paper2022(world, runtime, feed)
        summaries = summarize_proxy_run(
            run,
            runtime.n_agents,
            fit_fraction=self.fit_fraction,
        )
        missing = sorted(set(self.target_names) - set(summaries))
        if missing:
            raise ValueError(
                "proxy evaluator cannot supply target summaries: {0}".format(
                    ", ".join(missing)
                )
            )
        return {name: summaries[name] for name in self.target_names}


class MultiCasePaperProxySummaryEvaluator:
    """Evaluate shared compatibility parameters against both main paper cases."""

    def __init__(
        self,
        raw_config: Mapping[str, Any],
        *,
        case_targets: Mapping[str, Mapping[str, Any]],
        default_mechanism: Optional[Mapping[str, Any]] = None,
        feed_algorithm: str = "chronological",
        fit_fraction: float = 1.0,
    ) -> None:
        if not case_targets:
            raise ValueError("multi-case proxy evaluator needs at least one case")
        self.evaluators = {}
        self.prefixes = {}
        for case_name, raw_target in sorted(case_targets.items()):
            if not isinstance(raw_target, Mapping):
                raise TypeError("each proxy case target must be an object")
            prefix = str(raw_target.get("prefix", case_name))
            names = raw_target.get("names", ())
            if (
                not prefix
                or not isinstance(names, Sequence)
                or isinstance(names, (str, bytes))
                or not names
            ):
                raise ValueError(
                    "each proxy case target needs a prefix and summary names"
                )
            self.prefixes[str(case_name)] = prefix
            self.evaluators[str(case_name)] = PaperProxySummaryEvaluator(
                raw_config,
                case_name=str(case_name),
                target_names=tuple(str(name) for name in names),
                default_mechanism=default_mechanism,
                feed_algorithm=feed_algorithm,
                fit_fraction=fit_fraction,
            )

    def __call__(
        self,
        parameters: Mapping[str, float],
        seed: int,
        context: Optional[Mapping[str, Any]] = None,
    ) -> Mapping[str, float]:
        combined = {}
        for case_name, evaluator in sorted(self.evaluators.items()):
            prefix = self.prefixes[case_name]
            values = evaluator(parameters, seed, context)
            combined.update(
                {
                    "{0}__{1}".format(prefix, name): value
                    for name, value in values.items()
                }
            )
        return combined


class PaperProxyTargetConditionedEvaluator:
    """Evaluate raw cascade shape plus Table 4/5 relative feed effects."""

    EFFECT_METRICS = ("phi_avg", "phi_max", "belief_purity_avg")
    EFFECT_FEEDS = ("popularity", "belief", "random")

    def __init__(
        self,
        raw_config: Mapping[str, Any],
        *,
        case_targets: Mapping[str, Mapping[str, Any]],
        target_names: Sequence[str],
        default_mechanism: Optional[Mapping[str, Any]] = None,
        fit_fraction: float = 1.0,
    ) -> None:
        if not case_targets:
            raise ValueError("target-conditioned evaluator needs paper cases")
        self.raw_config = dict(raw_config)
        self.case_targets = {
            str(case_name): dict(target)
            for case_name, target in case_targets.items()
        }
        self.target_names = tuple(str(name) for name in target_names)
        self.default_mechanism = dict(default_mechanism or {})
        if not 0.0 < float(fit_fraction) <= 1.0:
            raise ValueError("fit_fraction must be in (0, 1]")
        self.fit_fraction = float(fit_fraction)

    def __call__(
        self,
        parameters: Mapping[str, float],
        seed: int,
        context: Optional[Mapping[str, Any]] = None,
    ) -> Mapping[str, float]:
        context_values = dict(context or {})
        mechanism = dict(self.default_mechanism)
        mechanism.update(dict(context_values.get("mechanism", {})))
        combined = {}
        for case_name, raw_target in sorted(self.case_targets.items()):
            prefix = str(raw_target.get("prefix", case_name))
            runtime = build_proxy_runtime_config(
                self.raw_config,
                case_name=case_name,
                parameters=parameters,
                mechanism=mechanism,
            )
            initial_world = initialize_paper_world(
                runtime, WorldSeeds.from_base_seed(int(seed))
            )
            runs = {
                feed: run_paper2022(initial_world.clone(), runtime, feed)
                for feed in (
                    "chronological",
                    "popularity",
                    "belief",
                    "random",
                )
            }
            shape = summarize_proxy_run(
                runs["chronological"],
                runtime.n_agents,
                fit_fraction=self.fit_fraction,
            )
            for name in raw_target.get("names", ()):
                combined["{0}__{1}".format(prefix, name)] = shape[str(name)]
            baseline = runs["chronological"]
            for feed in self.EFFECT_FEEDS:
                intervention = runs[feed]
                for metric in self.EFFECT_METRICS:
                    baseline_value = float(getattr(baseline, metric))
                    intervention_value = float(getattr(intervention, metric))
                    if baseline_value == 0.0:
                        raise ValueError(
                            "target-conditioned relative effect is undefined "
                            "because chronological {0} is zero".format(metric)
                        )
                    combined[
                        "{0}__effect__{1}__{2}".format(
                            prefix, feed, metric
                        )
                    ] = (
                        intervention_value - baseline_value
                    ) / baseline_value
        missing = sorted(set(self.target_names) - set(combined))
        if missing:
            raise ValueError(
                "target-conditioned evaluator cannot supply summaries: {0}".format(
                    ", ".join(missing)
                )
            )
        return {name: combined[name] for name in self.target_names}


class PaperProxyTemporalForecastEvaluator:
    """Evaluate the untouched final quarter of both chronological cascades."""

    def __init__(
        self,
        raw_config: Mapping[str, Any],
        *,
        case_targets: Mapping[str, Mapping[str, Any]],
        target_names: Sequence[str],
        start_fraction: float = 0.75,
        default_mechanism: Optional[Mapping[str, Any]] = None,
    ) -> None:
        if not case_targets:
            raise ValueError("temporal forecast evaluator needs paper cases")
        if not 0.0 <= float(start_fraction) < 1.0:
            raise ValueError("forecast start_fraction must be in [0, 1)")
        self.raw_config = dict(raw_config)
        self.case_targets = {
            str(case_name): dict(target)
            for case_name, target in case_targets.items()
        }
        self.target_names = tuple(str(name) for name in target_names)
        self.start_fraction = float(start_fraction)
        self.default_mechanism = dict(default_mechanism or {})

    def __call__(
        self,
        parameters: Mapping[str, float],
        seed: int,
        context: Optional[Mapping[str, Any]] = None,
    ) -> Mapping[str, float]:
        context_values = dict(context or {})
        mechanism = dict(self.default_mechanism)
        mechanism.update(dict(context_values.get("mechanism", {})))
        combined = {}
        for case_name, raw_target in sorted(self.case_targets.items()):
            prefix = str(raw_target.get("prefix", case_name))
            runtime = build_proxy_runtime_config(
                self.raw_config,
                case_name=case_name,
                parameters=parameters,
                mechanism=mechanism,
            )
            world = initialize_paper_world(
                runtime, WorldSeeds.from_base_seed(int(seed))
            )
            run = run_paper2022(world, runtime, "chronological")
            summaries = summarize_proxy_temporal_window(
                run,
                runtime.n_agents,
                start_fraction=self.start_fraction,
            )
            for name in raw_target.get("names", ()):
                combined["{0}__{1}".format(prefix, name)] = summaries[
                    str(name)
                ]
        missing = sorted(set(self.target_names) - set(combined))
        if missing:
            raise ValueError(
                "temporal forecast evaluator cannot supply summaries: {0}".format(
                    ", ".join(missing)
                )
            )
        return {name: combined[name] for name in self.target_names}


class PaperProxyCounterfactualEvaluator:
    """Return follower-scaled spread and purity for paired feed sensitivity."""

    def __init__(
        self,
        raw_config: Mapping[str, Any],
        *,
        case_name: str,
        default_mechanism: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.raw_config = dict(raw_config)
        self.case_name = case_name
        self.default_mechanism = dict(default_mechanism or {})

    def __call__(
        self,
        parameters: Mapping[str, float],
        seed: int,
        context: Optional[Mapping[str, Any]] = None,
    ) -> Mapping[str, float]:
        context_values = dict(context or {})
        mechanism = dict(self.default_mechanism)
        mechanism.update(dict(context_values.get("mechanism", {})))
        runtime = build_proxy_runtime_config(
            self.raw_config,
            case_name=self.case_name,
            parameters=parameters,
            mechanism=mechanism,
        )
        world = initialize_paper_world(runtime, WorldSeeds.from_base_seed(int(seed)))
        run = run_paper2022(
            world,
            runtime,
            str(context_values.get("feed_algorithm", "chronological")),
        )
        scenario = context_values.get("follower_scenario", {})
        if not isinstance(scenario, Mapping):
            raise ValueError("counterfactual follower scenario must be a mapping")
        mode = str(scenario.get("mode", ""))
        if mode not in (
            "effective_participant_population",
            "paper_figure_inverse",
        ):
            raise ValueError("unsupported follower proxy scenario: {0}".format(mode))
        denominator = float(scenario.get("denominator", 0.0))
        if not math.isfinite(denominator) or denominator <= 0.0:
            raise ValueError(
                "{0} scenario requires a positive uncertain denominator".format(
                    mode
                )
            )
        story_counts = [
            float(value) * runtime.n_agents for value in run.phi_by_timestep
        ]
        if story_counts:
            story_counts[0] += 1.0
        scaled_phi = [value / denominator for value in story_counts]
        return {
            "phi_avg": mean(scaled_phi) if scaled_phi else 0.0,
            "phi_max": max(scaled_phi, default=0.0),
            "belief_purity_avg": float(run.belief_purity_avg),
        }


def summarize_proxy_run(
    run: Any,
    n_agents: int,
    *,
    fit_fraction: float = 1.0,
) -> Mapping[str, float]:
    """Return scale-free timing and generated reshare-tree morphology."""

    if not 0.0 < fit_fraction <= 1.0:
        raise ValueError("fit_fraction must be in (0, 1]")
    selected_hours = max(1, int(math.ceil(len(run.phi_by_timestep) * fit_fraction)))
    counts = [
        float(value) * n_agents
        for value in run.phi_by_timestep[:selected_hours]
    ]
    # The observed proxy corpus counts the source exactly once. Initial story
    # posts live at t=-1 in the ABM and are otherwise absent from Phi.
    if counts:
        counts[0] += 1.0
    total = sum(counts)
    proportions = [
        value / total if total > 0.0 else 0.0 for value in counts
    ]
    horizon = len(proportions)
    early_end = max(1, int(math.ceil(horizon * 0.25)))
    late_start = min(horizon, int(math.floor(horizon * 0.75)))
    peak_mass = max(proportions, default=0.0)
    peak_hour = (
        float(proportions.index(peak_mass)) / max(1, horizon - 1)
        if proportions
        else 0.0
    )

    story_posts = {
        post_id: post
        for post_id, post in run.final_world.posts.items()
        if post.is_story and post.timestamp < selected_hours
    }
    depths: Dict[str, int] = {}

    def depth(post_id: str, visiting: Tuple[str, ...] = ()) -> int:
        if post_id in depths:
            return depths[post_id]
        if post_id in visiting:
            raise ValueError("proxy simulation produced a cyclic post lineage")
        post = story_posts[post_id]
        parent = post.source_post_id
        if parent is None or parent not in story_posts:
            value = 0
        else:
            value = 1 + depth(parent, visiting + (post_id,))
        depths[post_id] = value
        return value

    for post_id in story_posts:
        depth(post_id)
    width_by_depth: Dict[int, int] = {}
    offspring: Dict[str, int] = {post_id: 0 for post_id in story_posts}
    generation_times = []
    for post_id, post in story_posts.items():
        post_depth = depths[post_id]
        width_by_depth[post_depth] = width_by_depth.get(post_depth, 0) + 1
        parent = post.source_post_id
        if parent in story_posts:
            offspring[parent] += 1
            generation_times.append(
                60.0
                * max(0.0, float(post.timestamp - story_posts[parent].timestamp))
            )
    root_subtree_sizes = _root_subtree_sizes(story_posts)
    result = {
        "early_mass": sum(proportions[:early_end]),
        "late_mass": sum(proportions[late_start:]),
        "peak_mass": peak_mass,
        "peak_hour_fraction": peak_hour,
        "active_hour_fraction": (
            sum(value > 0.0 for value in counts) / horizon if horizon else 0.0
        ),
        "tree_max_depth": float(max(depths.values(), default=0)),
        "tree_max_width": float(max(width_by_depth.values(), default=0)),
        "mean_offspring": mean(offspring.values()) if offspring else 0.0,
        "root_subtree_max_fraction": (
            max(root_subtree_sizes, default=0) / max(1, len(story_posts))
        ),
        "generation_time_q25": _quantile(generation_times, 0.25),
        "generation_time_q50": _quantile(generation_times, 0.50),
        "generation_time_q75": _quantile(generation_times, 0.75),
        "generation_time_p90": _quantile(generation_times, 0.90),
        "generation_time_p95": _quantile(generation_times, 0.95),
    }
    result.update(
        {
            "hour_prop_{0:03d}".format(index): value
            for index, value in enumerate(proportions)
        }
    )
    return result


def summarize_proxy_temporal_window(
    run: Any,
    n_agents: int,
    *,
    start_fraction: float,
) -> Mapping[str, float]:
    """Normalize arrivals only within an untouched chronological time window."""

    if not 0.0 <= float(start_fraction) < 1.0:
        raise ValueError("start_fraction must be in [0, 1)")
    start = int(math.floor(len(run.phi_by_timestep) * start_fraction))
    counts = [
        float(value) * n_agents
        for value in run.phi_by_timestep[start:]
    ]
    total = sum(counts)
    return {
        "hour_prop_{0:03d}".format(index): (
            value / total if total > 0.0 else 0.0
        )
        for index, value in enumerate(counts)
    }


def _root_subtree_sizes(story_posts: Mapping[str, Any]) -> Sequence[int]:
    children: Dict[str, list] = {post_id: [] for post_id in story_posts}
    roots = []
    for post_id, post in story_posts.items():
        if post.source_post_id in story_posts:
            children[post.source_post_id].append(post_id)
        else:
            roots.append(post_id)

    def size(post_id: str) -> int:
        return 1 + sum(size(child) for child in children[post_id])

    return tuple(size(root) for root in roots)


def _quantile(values: Sequence[float], probability: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    position = probability * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + fraction * (ordered[upper] - ordered[lower])


def _popularity_rule(raw: Any, parameters: Mapping[str, float]) -> Any:
    value = str(raw)
    if value == "lexicographic":
        return "lexicographic_retweets_then_followers"
    if value in ("sum", "product"):
        return value
    if value == "normalized_weighted_sum":
        retweet_weight = _bounded_parameter(
            parameters,
            "normalized_popularity_retweet_weight",
            0.5,
            lower=0.0,
            upper=1.0,
        )
        return {
            "rule": value,
            "retweet_weight": retweet_weight,
            "follower_weight": 1.0 - retweet_weight,
        }
    raise ValueError("unsupported proxy popularity mechanism: {0}".format(value))


def _ba_rule(raw: Any) -> Mapping[str, Any]:
    value = str(raw)
    if value == "m50_bidirectional":
        return {
            "attachment_m": 50,
            "initial_graph": "clique",
            "attachment_rule": "degree_preferential",
            "edge_projection": "bidirectional",
        }
    if value == "m100_directed":
        return {
            "attachment_m": 100,
            "initial_graph": "clique",
            "attachment_rule": "degree_preferential",
            "edge_projection": "new_agent_follows_targets",
        }
    raise ValueError("unsupported proxy BA mechanism: {0}".format(value))


def _initial_belief_rule(raw: Any, parameters: Mapping[str, float]) -> Any:
    value = str(raw)
    if value == "uniform":
        return {"family": "uniform", "low": 0.0, "high": 1.0}
    if value == "symmetric_beta":
        return {
            "family": "symmetric_beta",
            "shape": _bounded_parameter(
                parameters,
                "symmetric_beta_shape",
                1.0,
                lower_exclusive=0.0,
            ),
        }
    raise ValueError(
        "unsupported proxy initial-belief mechanism: {0}".format(value)
    )


def _bounded_parameter(
    values: Mapping[str, float],
    name: str,
    default: float,
    *,
    lower: Optional[float] = None,
    lower_exclusive: Optional[float] = None,
    upper: Optional[float] = None,
) -> float:
    value = float(values.get(name, default))
    if not math.isfinite(value):
        raise ValueError("{0} must be finite".format(name))
    if lower is not None and value < lower:
        raise ValueError("{0} must be at least {1}".format(name, lower))
    if lower_exclusive is not None and value <= lower_exclusive:
        raise ValueError("{0} must exceed {1}".format(name, lower_exclusive))
    if upper is not None and value > upper:
        raise ValueError("{0} must not exceed {1}".format(name, upper))
    return value


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("{0} must be an object".format(field))
    return value


def _choice(raw: Any, choices: Mapping[str, str], field: str) -> str:
    value = str(raw)
    if value not in choices:
        raise ValueError(
            "{0} must be one of {1}".format(field, ", ".join(sorted(choices)))
        )
    return choices[value]


__all__ = [
    "MultiCasePaperProxySummaryEvaluator",
    "PaperProxyTargetConditionedEvaluator",
    "PaperProxyTemporalForecastEvaluator",
    "PROXY_MECHANISM_DEFAULTS",
    "PaperProxyCounterfactualEvaluator",
    "PaperProxySummaryEvaluator",
    "ProxyRuntimeConfig",
    "build_proxy_runtime_config",
    "summarize_proxy_run",
    "summarize_proxy_temporal_window",
]
