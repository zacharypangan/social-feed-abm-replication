"""Isolated, fail-closed implementation of the paper's Figure 1 model flow."""

from __future__ import annotations

import hashlib
import json
import math
import random
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .feeds import belief_purity, curate_feed, normalize_feed_algorithm
from .schema import (
    Paper2022Config,
    PaperAgent,
    PaperPost,
    RunEvent,
    RunResult,
    StrictConfigurationBlocked,
    WorldSeeds,
    WorldSnapshot,
    mean_or_zero,
)


LEGAL_STATES = ("susceptible", "believe", "deny", "cured")
LEGAL_STATE_TRANSITIONS = {
    "susceptible": frozenset(("susceptible", "believe", "deny")),
    "believe": frozenset(("believe", "cured")),
    "deny": frozenset(("deny",)),
    "cured": frozenset(("cured",)),
}


def initialize_paper_world(
    config: Paper2022Config,
    seeds: WorldSeeds,
) -> WorldSnapshot:
    """Create one deterministic world that can be cloned across feed objectives."""

    config.assert_runnable()
    paper_case = config.case
    if paper_case.initially_infected is None or paper_case.timesteps is None:
        raise StrictConfigurationBlocked(
            ("selected case has unresolved initially_infected or timesteps",)
        )
    runtime = _runtime_evidence(config)

    belief_rng = random.Random(seeds.beliefs)
    state_rng = random.Random(seeds.states)
    topology_rng = random.Random(seeds.topology)
    agents = {
        agent_id: PaperAgent(
            agent_id=agent_id,
            belief=_sample_initial_belief(runtime["initial_belief_distribution"], belief_rng),
        )
        for agent_id in range(config.n_agents)
    }
    _wire_barabasi_albert(
        agents,
        runtime["barabasi_albert_construction"],
        topology_rng,
    )
    _assign_initial_states(
        agents,
        paper_case.initially_infected,
        runtime["initial_state_assignment"],
        state_rng,
    )
    verified_probability = float(runtime["verified_user_proportion"])
    for agent_id in sorted(agents):
        agents[agent_id].verified = state_rng.random() < verified_probability

    _initialize_agent_probabilities(config, agents, runtime, seeds)

    world = WorldSnapshot(
        case_name=paper_case.case_name,
        story_id=paper_case.story_id,
        story_label=paper_case.label,
        seeds=seeds,
        agents=agents,
        posts={},
        next_post_sequence=0,
        world_hash="",
    )
    _seed_initial_story_posts(
        world,
        runtime["initial_story_post_rule"],
        random.Random(seeds.states),
    )
    world.world_hash = calculate_world_hash(world)
    return world


def run_paper2022(
    world: WorldSnapshot,
    config: Paper2022Config,
    feed_algorithm: str,
) -> RunResult:
    """Run one feed objective against a private clone of an initialized world."""

    config.assert_runnable()
    paper_case = config.case
    if paper_case.timesteps is None:
        raise StrictConfigurationBlocked(("selected case timesteps are unresolved",))
    if world.case_name != paper_case.case_name or world.story_id != paper_case.story_id:
        raise ValueError("world snapshot does not belong to the selected config case")
    calculated_world_hash = calculate_world_hash(world)
    if world.world_hash != calculated_world_hash:
        raise ValueError(
            "world snapshot hash is stale or does not match its current state"
        )
    feed_algorithm = normalize_feed_algorithm(feed_algorithm)
    runtime = _runtime_evidence(config)
    working = world.clone()

    phi_by_timestep = []  # type: List[float]
    purity_by_timestep = []  # type: List[float]
    event_counts_by_timestep = []  # type: List[Mapping[str, int]]
    state_counts_by_timestep = []  # type: List[Mapping[str, int]]
    events = []  # type: List[RunEvent]
    total_story_tweets = 0
    event_sequence = 0

    for timestep in range(paper_case.timesteps):
        timestep_story_tweets = 0
        timestep_purities = []  # type: List[float]
        counts = {
            "online": 0,
            "tweet": 0,
            "feed_view": 0,
            "reshare": 0,
            "belief_update": 0,
            "believe": 0,
            "deny": 0,
            "reject": 0,
        }
        agent_order = _agent_order(
            working.agents,
            runtime["scheduler_order"],
            _coordinate_rng(working.seeds.activity, timestep, "scheduler"),
        )
        for agent_id in agent_order:
            agent = working.agents[agent_id]
            p_online = _agent_probability(
                agent,
                "p_online",
                paper_case.probabilities.p_online,
                config.probability_standard_deviation("p_online"),
                runtime["probability_distribution_family"],
                runtime["probability_sampling_cadence"],
                working.seeds.activity,
                timestep,
            )
            online_draw_rng = _coordinate_rng(
                working.seeds.activity,
                timestep,
                agent_id,
                "online_draw",
            )
            if online_draw_rng.random() >= p_online:
                continue
            counts["online"] += 1
            event_sequence = _record_event(
                events,
                event_sequence,
                timestep,
                agent_id,
                "online",
            )

            post_when_online, read_when_susceptible = _online_rule(
                runtime["online_post_and_read_rule"]
            )
            if agent.state == "believe":
                if post_when_online:
                    post = _create_post(
                        working,
                        agent,
                        timestep,
                        is_story=True,
                        story_id=paper_case.story_id,
                        source_post_id=None,
                    )
                    counts["tweet"] += 1
                    timestep_story_tweets += 1
                    event_sequence = _record_event(
                        events,
                        event_sequence,
                        timestep,
                        agent_id,
                        "story_tweet",
                        post_id=post.post_id,
                    )
                p_reject = _agent_probability(
                    agent,
                    "p_reject",
                    paper_case.probabilities.p_reject,
                    config.probability_standard_deviation("p_reject"),
                    runtime["probability_distribution_family"],
                    runtime["probability_sampling_cadence"],
                    working.seeds.behavior,
                    timestep,
                )
                reject_draw_rng = _coordinate_rng(
                    working.seeds.behavior,
                    timestep,
                    agent_id,
                    "reject_draw",
                )
                if reject_draw_rng.random() < p_reject:
                    _transition_agent_state(agent, "cured")
                    counts["reject"] += 1
                    event_sequence = _record_event(
                        events,
                        event_sequence,
                        timestep,
                        agent_id,
                        "reject",
                    )
                continue

            if post_when_online:
                post = _create_post(
                    working,
                    agent,
                    timestep,
                    is_story=False,
                    story_id="ordinary",
                    source_post_id=None,
                )
                counts["tweet"] += 1
                event_sequence = _record_event(
                    events,
                    event_sequence,
                    timestep,
                    agent_id,
                    "ordinary_tweet",
                    post_id=post.post_id,
                )

            # Figure 1 sends deny and cured agents directly to the reporter.
            if agent.state != "susceptible" or not read_when_susceptible:
                continue

            post_count_rng = _coordinate_rng(
                working.seeds.feed_sampling,
                timestep,
                agent_id,
                "post_count",
            )
            post_count = _sample_post_count(
                config.average_posts_seen,
                config.average_posts_seen_standard_deviation,
                post_count_rng,
            )
            visible_before = _visibility_cutoff(
                runtime["tweet_visibility_window"], timestep
            )
            ranking_rng = _coordinate_rng(
                working.seeds.feed_sampling,
                timestep,
                agent_id,
                "ranking",
                feed_algorithm,
            )
            viewed = curate_feed(
                feed_algorithm,
                agent,
                working,
                post_count,
                runtime["popularity_score_combination"],
                ranking_rng,
                visible_before=visible_before,
            )
            processed_viewed = []  # type: List[PaperPost]
            for viewed_post in viewed:
                processed_viewed.append(viewed_post)
                counts["feed_view"] += 1
                event_sequence = _record_event(
                    events,
                    event_sequence,
                    timestep,
                    agent_id,
                    "view_post",
                    source_post_id=viewed_post.post_id,
                    detail={"is_story": viewed_post.is_story},
                )
                # The approved strict flow applies the story propagation and
                # update branch once per viewed story post. Ordinary posts
                # contribute to feed ranking and purity only.
                if not viewed_post.is_story:
                    continue
                p_reshare = _agent_probability(
                    agent,
                    "p_reshare",
                    paper_case.probabilities.p_reshare,
                    config.probability_standard_deviation("p_reshare"),
                    runtime["probability_distribution_family"],
                    runtime["probability_sampling_cadence"],
                    working.seeds.behavior,
                    timestep,
                    decision_id=viewed_post.post_id,
                )
                if working.agents[viewed_post.author_id].verified:
                    p_reshare = min(
                        1.0,
                        p_reshare
                        * _verified_multiplier(runtime["verified_user_reshare_effect"]),
                    )
                reshare_draw_rng = _coordinate_rng(
                    working.seeds.behavior,
                    timestep,
                    agent_id,
                    "reshare_draw",
                    viewed_post.post_id,
                )
                if reshare_draw_rng.random() >= p_reshare:
                    continue

                # Figure 1 routes a successful per-post reshare decision to
                # the update branch. Popularity feedback belongs to that
                # selected source post, not an author-level aggregate.
                viewed_post.retweet_count += 1
                retweet = _create_post(
                    working,
                    agent,
                    timestep,
                    is_story=True,
                    story_id=viewed_post.story_id,
                    source_post_id=viewed_post.post_id,
                )
                counts["reshare"] += 1
                timestep_story_tweets += 1
                event_sequence = _record_event(
                    events,
                    event_sequence,
                    timestep,
                    agent_id,
                    "story_reshare",
                    post_id=retweet.post_id,
                    source_post_id=viewed_post.post_id,
                )

                previous_belief = agent.belief
                evidence_belief = working.agents[viewed_post.author_id].belief
                event_sequence = _record_event(
                    events,
                    event_sequence,
                    timestep,
                    agent_id,
                    "story_evidence",
                    source_post_id=viewed_post.post_id,
                    detail={"author_belief": evidence_belief},
                )
                agent.belief = bayesian_posterior(
                    prior=agent.belief,
                    evidence=evidence_belief,
                    true_mean=float(runtime["bayesian_true_distribution_mean"]),
                    true_standard_deviation=float(
                        runtime["bayesian_true_distribution_standard_deviation"]
                    ),
                    agent_mean=_agent_distribution_mean(
                        runtime["bayesian_agent_distribution_mean_rule"],
                        agent.belief,
                    ),
                    agent_standard_deviation=float(
                        runtime["bayesian_agent_distribution_standard_deviation"]
                    ),
                    exponent_sign=runtime["bayesian_exponent_sign_interpretation"],
                )
                if abs(agent.belief - previous_belief) > 1e-15:
                    counts["belief_update"] += 1
                    event_sequence = _record_event(
                        events,
                        event_sequence,
                        timestep,
                        agent_id,
                        "belief_update",
                        source_post_id=viewed_post.post_id,
                        detail={"before": previous_belief, "after": agent.belief},
                    )
                previous_state = agent.state
                # The Figure 1 branch was entered while this agent was
                # susceptible. Once evidence moves it to believe or deny,
                # later posts in the already-curated feed may still update
                # belief, but cannot introduce an unreported reverse or
                # cross-terminal state transition.
                if previous_state == "susceptible":
                    _transition_agent_state(
                        agent,
                        _state_from_belief(
                            agent.belief,
                            runtime["state_transition_thresholds"],
                        ),
                    )
                if agent.state != previous_state and agent.state in ("believe", "deny"):
                    counts[agent.state] += 1
                    event_sequence = _record_event(
                        events,
                        event_sequence,
                        timestep,
                        agent_id,
                        "state_%s" % agent.state,
                        source_post_id=viewed_post.post_id,
                        detail={"from": previous_state, "to": agent.state},
                    )
            if processed_viewed:
                timestep_purities.append(
                    belief_purity(agent.belief, processed_viewed, working.agents)
                )

        total_story_tweets += timestep_story_tweets
        phi_by_timestep.append(timestep_story_tweets / config.n_agents)
        purity_by_timestep.append(mean_or_zero(timestep_purities))
        event_counts_by_timestep.append(dict(counts))
        state_counts_by_timestep.append(_state_counts(working.agents.values()))

    return RunResult(
        case_name=paper_case.case_name,
        story_id=paper_case.story_id,
        story_label=paper_case.label,
        feed_algorithm=feed_algorithm,
        world_hash=world.world_hash,
        seeds=world.seeds,
        timesteps=paper_case.timesteps,
        phi_by_timestep=tuple(phi_by_timestep),
        belief_purity_by_timestep=tuple(purity_by_timestep),
        event_counts_by_timestep=tuple(event_counts_by_timestep),
        state_counts_by_timestep=tuple(state_counts_by_timestep),
        phi_avg=mean_or_zero(phi_by_timestep),
        phi_max=max(phi_by_timestep) if phi_by_timestep else 0.0,
        belief_purity_avg=mean_or_zero(purity_by_timestep),
        total_story_tweets=total_story_tweets,
        post_retweet_counts={
            post_id: post.retweet_count
            for post_id, post in sorted(working.posts.items())
        },
        events=tuple(events),
        final_world=working,
    )


def bayesian_posterior(
    prior: float,
    evidence: float,
    true_mean: float,
    true_standard_deviation: float,
    agent_mean: float,
    agent_standard_deviation: float,
    exponent_sign: object,
) -> float:
    """Evaluate the paper's Equations 1--3 with an explicit exponent reading.

    The manuscript prints a positive Gaussian exponent.  ``exponent_sign`` is
    therefore required evidence and accepts either the literal-positive or the
    conventional-negative interpretation; this helper never silently repairs
    the possible typographical error.
    """

    _validate_unit_interval("prior", prior)
    _validate_unit_interval("evidence", evidence)
    _validate_unit_interval("true_mean", true_mean)
    _validate_unit_interval("agent_mean", agent_mean)
    if true_standard_deviation <= 0 or agent_standard_deviation <= 0:
        raise ValueError("Bayesian standard deviations must be greater than zero")
    sign = _exponent_sign(exponent_sign)
    if prior == 0:
        return 0.0
    log_posterior = (
        math.log(prior)
        + _normal_log_likelihood(
            evidence,
            agent_mean,
            agent_standard_deviation,
            sign,
        )
        - _normal_log_likelihood(
            evidence,
            true_mean,
            true_standard_deviation,
            sign,
        )
    )
    if log_posterior >= 0:
        return 1.0
    if log_posterior < -745:
        return 0.0
    return max(0.0, min(1.0, math.exp(log_posterior)))


def calculate_world_hash(world: WorldSnapshot) -> str:
    """Return a canonical hash of the complete initial world state."""

    payload = {
        "case_name": world.case_name,
        "story_id": world.story_id,
        "story_label": world.story_label,
        "seeds": world.seeds.as_dict(),
        "agents": [
            {
                "agent_id": agent.agent_id,
                "belief": agent.belief,
                "state": agent.state,
                "followees": sorted(agent.followees),
                "followers": sorted(agent.followers),
                "post_ids": list(agent.post_ids),
                "story_tweet_count": agent.story_tweet_count,
                "verified": agent.verified,
                "sampled_probabilities": dict(sorted(agent.sampled_probabilities.items())),
            }
            for agent in (world.agents[key] for key in sorted(world.agents))
        ],
        "posts": [
            {
                "post_id": post.post_id,
                "author_id": post.author_id,
                "timestamp": post.timestamp,
                "sequence": post.sequence,
                "story_id": post.story_id,
                "is_story": post.is_story,
                "source_post_id": post.source_post_id,
                "retweet_count": post.retweet_count,
            }
            for post in (world.posts[key] for key in sorted(world.posts))
        ],
        "next_post_sequence": world.next_post_sequence,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _runtime_evidence(config: Paper2022Config) -> Dict[str, Any]:
    values = {}  # type: Dict[str, Any]
    runtime_ids = (
        "probability_distribution_family",
        "probability_sampling_cadence",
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
    )
    for evidence_id in runtime_ids:
        value = config.evidence_value(evidence_id)
        if value is None:
            raise StrictConfigurationBlocked(("%s has no value" % evidence_id,))
        values[evidence_id] = value
    _probability_family(values["probability_distribution_family"])
    _probability_cadence(values["probability_sampling_cadence"])
    _exponent_sign(values["bayesian_exponent_sign_interpretation"])
    _initial_story_post_rule(values["initial_story_post_rule"])
    _online_rule(values["online_post_and_read_rule"])
    _visibility_cutoff(values["tweet_visibility_window"], 0)
    return values


def _create_post(
    world: WorldSnapshot,
    author: PaperAgent,
    timestamp: int,
    is_story: bool,
    story_id: str,
    source_post_id: Optional[str],
) -> PaperPost:
    sequence = world.next_post_sequence
    post_id = "post-%08d" % sequence
    if post_id in world.posts:
        raise RuntimeError("duplicate stable post id: %s" % post_id)
    post = PaperPost(
        post_id=post_id,
        author_id=author.agent_id,
        timestamp=timestamp,
        sequence=sequence,
        story_id=story_id,
        is_story=is_story,
        source_post_id=source_post_id,
        retweet_count=0,
    )
    world.posts[post_id] = post
    world.next_post_sequence += 1
    author.post_ids.append(post_id)
    if is_story:
        author.story_tweet_count += 1
    return post


def _initialize_agent_probabilities(
    config: Paper2022Config,
    agents: Mapping[int, PaperAgent],
    runtime: Mapping[str, Any],
    seeds: WorldSeeds,
) -> None:
    cadence = _probability_cadence(runtime["probability_sampling_cadence"])
    if cadence != "per_agent_initialization":
        return
    means = config.case.probabilities.as_dict()
    for agent_id in sorted(agents):
        agent = agents[agent_id]
        for probability_name in ("p_online", "p_reshare", "p_reject"):
            seed = seeds.activity if probability_name == "p_online" else seeds.behavior
            probability_rng = _coordinate_rng(
                seed,
                agent_id,
                probability_name,
                "initial_probability",
            )
            agent.sampled_probabilities[probability_name] = _sample_probability(
                means[probability_name],
                config.probability_standard_deviation(probability_name),
                runtime["probability_distribution_family"],
                probability_rng,
            )


def _seed_initial_story_posts(
    world: WorldSnapshot,
    raw_rule: object,
    rng: random.Random,
) -> None:
    rule = _initial_story_post_rule(raw_rule)
    believers = [
        world.agents[agent_id]
        for agent_id in sorted(world.agents)
        if world.agents[agent_id].state == "believe"
    ]
    if rule == "none" or not believers:
        return
    if rule == "source_once_lowest_id":
        selected = believers[:1]
    elif rule == "source_once_random":
        selected = [rng.choice(believers)]
    else:
        selected = believers
    for agent in selected:
        _create_post(
            world,
            agent,
            timestamp=-1,
            is_story=True,
            story_id=world.story_id,
            source_post_id=None,
        )


def _wire_barabasi_albert(
    agents: Dict[int, PaperAgent],
    construction: object,
    rng: random.Random,
) -> None:
    n_agents = len(agents)
    if n_agents <= 1:
        return
    if isinstance(construction, Mapping):
        attachment_m = int(
            construction.get("attachment_m", construction.get("m", 0))
        )
        projection = str(
            construction.get("edge_projection", construction.get("projection", ""))
        )
        initial_graph = str(construction.get("initial_graph", ""))
        attachment_rule = str(construction.get("attachment_rule", ""))
    else:
        raise TypeError("barabasi_albert_construction must be a mapping")
    if not 1 <= attachment_m < n_agents:
        raise ValueError("BA attachment_m must be between 1 and n_agents - 1")
    if projection not in (
        "bidirectional",
        "mutual",
        "new_agent_follows_targets",
        "new_follows_existing",
    ):
        raise ValueError("unsupported BA edge projection: %s" % projection)
    if initial_graph not in ("clique", "star"):
        raise ValueError("unsupported BA initial_graph: %s" % initial_graph)
    if attachment_rule not in ("degree_preferential", "linear_degree"):
        raise ValueError("unsupported BA attachment_rule: %s" % attachment_rule)

    initial_size = min(n_agents, attachment_m + 1)
    if initial_graph == "clique":
        for left in range(initial_size):
            for right in range(left + 1, initial_size):
                _connect(agents, left, right, projection)
    else:
        for target_id in range(1, initial_size):
            _connect(agents, 0, target_id, projection)
    degree_weights = []  # type: List[int]
    for agent_id in range(initial_size):
        degree = len(
            agents[agent_id].followees.union(agents[agent_id].followers)
        )
        degree_weights.extend([agent_id] * max(1, degree))
    for new_id in range(initial_size, n_agents):
        targets = set()
        target_count = min(attachment_m, new_id)
        while len(targets) < target_count:
            targets.add(rng.choice(degree_weights))
        for target_id in sorted(targets):
            _connect(agents, new_id, target_id, projection)
        degree_weights.extend(sorted(targets))
        degree_weights.extend([new_id] * target_count)


def _connect(
    agents: Dict[int, PaperAgent],
    new_id: int,
    target_id: int,
    projection: str,
) -> None:
    agents[new_id].followees.add(target_id)
    agents[target_id].followers.add(new_id)
    if projection in ("bidirectional", "mutual"):
        agents[target_id].followees.add(new_id)
        agents[new_id].followers.add(target_id)


def _sample_initial_belief(rule: object, rng: random.Random) -> float:
    if isinstance(rule, str):
        family = rule
        low = 0.0
        high = 1.0
        beta_shape = None
    elif isinstance(rule, Mapping):
        family = str(rule.get("family", rule.get("distribution", "")))
        low = float(rule.get("low", rule.get("minimum", 0.0)))
        high = float(rule.get("high", rule.get("maximum", 1.0)))
        shape_raw = rule.get("shape", rule.get("alpha"))
        concentration_raw = rule.get("concentration")
        if shape_raw is not None and concentration_raw is not None:
            raise ValueError(
                "symmetric-beta initial beliefs must specify shape or "
                "concentration, not both"
            )
        beta_shape = (
            float(shape_raw)
            if shape_raw is not None
            else (
                float(concentration_raw) / 2.0
                if concentration_raw is not None
                else None
            )
        )
    else:
        raise TypeError("initial_belief_distribution must be a string or mapping")
    if family in ("uniform", "uniform_0_1", "continuous_uniform"):
        if not 0.0 <= low < high <= 1.0:
            raise ValueError(
                "initial belief bounds must satisfy 0 <= low < high <= 1"
            )
        return rng.uniform(low, high)
    if family in ("symmetric_beta", "symmetric-beta", "beta_symmetric"):
        if beta_shape is None:
            raise ValueError(
                "symmetric-beta initial beliefs require a positive shape "
                "or concentration"
            )
        if not math.isfinite(beta_shape) or beta_shape <= 0.0:
            raise ValueError(
                "symmetric-beta initial belief shape must be positive"
            )
        return rng.betavariate(beta_shape, beta_shape)
    raise ValueError("unsupported initial belief distribution: %s" % family)


def _assign_initial_states(
    agents: Dict[int, PaperAgent],
    initially_infected: float,
    rule: object,
    rng: random.Random,
) -> None:
    if isinstance(rule, Mapping):
        rule_name = str(rule.get("rule", rule.get("mode", "")))
    else:
        rule_name = str(rule)
    if rule_name not in (
        "sample_without_replacement",
        "uniform_without_replacement",
        "exact_fraction_random_sample",
    ):
        raise ValueError("unsupported initial state assignment: %s" % rule_name)
    believer_count = int(round(len(agents) * initially_infected))
    believer_count = max(0, min(len(agents), believer_count))
    for agent_id in rng.sample(sorted(agents), believer_count):
        agents[agent_id].state = "believe"


def _agent_order(
    agents: Mapping[int, PaperAgent],
    rule: object,
    rng: random.Random,
) -> List[int]:
    if isinstance(rule, Mapping):
        rule_name = str(rule.get("order", rule.get("rule", "")))
    else:
        rule_name = str(rule)
    ordered = sorted(agents)
    if rule_name in ("fixed_ascending", "ascending", "sequential"):
        return ordered
    if rule_name in ("random_per_timestep", "shuffled_per_timestep"):
        rng.shuffle(ordered)
        return ordered
    raise ValueError("unsupported scheduler_order: %s" % rule_name)


def _online_rule(rule: object) -> Tuple[bool, bool]:
    if isinstance(rule, Mapping):
        rule_name = str(rule.get("rule", rule.get("mode", "")))
        post_when_online = rule.get("post_when_online", True)
        read_when_susceptible = rule.get("read_when_susceptible", True)
    else:
        rule_name = str(rule)
        post_when_online = True
        read_when_susceptible = True
    if rule_name not in (
        "figure1_deterministic_post_and_read",
        "deterministic_after_online",
        "online_agents_post_susceptible_agents_read",
    ):
        raise ValueError("unsupported online_post_and_read_rule: %s" % rule_name)
    if post_when_online is not True or read_when_susceptible is not True:
        raise ValueError(
            "the Figure 1 online rule requires believers to post and "
            "susceptible agents to read"
        )
    return True, True


def _visibility_cutoff(rule: object, timestep: int) -> Optional[int]:
    if isinstance(rule, Mapping):
        rule_name = str(rule.get("window", rule.get("rule", "")))
    else:
        rule_name = str(rule)
    if rule_name in ("immediate", "within_timestep", "posts_visible_immediately"):
        return None
    if rule_name in (
        "next_timestep",
        "previous_timesteps_only",
        "posts_visible_next_timestep",
    ):
        return timestep
    raise ValueError("unsupported tweet_visibility_window: %s" % rule_name)


def _sample_post_count(
    average: float,
    standard_deviation: float,
    rng: random.Random,
) -> int:
    if standard_deviation <= 0:
        return max(0, int(round(average)))
    return max(0, int(round(rng.gauss(average, standard_deviation))))


def _sample_probability(
    mean_value: float,
    standard_deviation: float,
    family: object,
    rng: random.Random,
) -> float:
    family_name = _probability_family(family)
    if family_name == "fixed" or standard_deviation == 0:
        return min(1.0, max(0.0, mean_value))
    if family_name == "normal":
        sampled = rng.gauss(mean_value, standard_deviation)
        return min(1.0, max(0.0, sampled))

    # A beta distribution is identified by its requested mean and variance.
    # Boundary means cannot have positive variance, and variance must remain
    # below the Bernoulli variance for positive alpha and beta shapes.
    variance = standard_deviation * standard_deviation
    maximum_variance = mean_value * (1.0 - mean_value)
    if not 0.0 < mean_value < 1.0:
        raise ValueError(
            "beta probability means at 0 or 1 require zero standard deviation"
        )
    if variance <= 0.0 or variance >= maximum_variance:
        raise ValueError(
            "beta probability variance must be positive and less than "
            "mean * (1 - mean)"
        )
    concentration = (maximum_variance / variance) - 1.0
    alpha = mean_value * concentration
    beta = (1.0 - mean_value) * concentration
    return rng.betavariate(alpha, beta)


def _agent_probability(
    agent: PaperAgent,
    probability_name: str,
    mean_value: float,
    standard_deviation: float,
    family: object,
    cadence_raw: object,
    stream_seed: int,
    timestep: int,
    decision_id: Optional[str] = None,
) -> float:
    cadence = _probability_cadence(cadence_raw)
    if cadence == "per_agent_initialization":
        if probability_name not in agent.sampled_probabilities:
            raise RuntimeError(
                "initialized world lacks sampled %s for agent %d"
                % (probability_name, agent.agent_id)
            )
        return agent.sampled_probabilities[probability_name]
    coordinates = [
        timestep,
        agent.agent_id,
        probability_name,
        "probability_sample",
    ]
    if cadence == "per_decision":
        coordinates.append(decision_id or "single_decision")
    probability_rng = _coordinate_rng(stream_seed, *coordinates)
    return _sample_probability(
        mean_value,
        standard_deviation,
        family,
        probability_rng,
    )


def _probability_cadence(raw: object) -> str:
    if isinstance(raw, Mapping):
        cadence = str(raw.get("cadence", raw.get("rule", "")))
    else:
        cadence = str(raw)
    aliases = {
        "once_per_agent": "per_agent_initialization",
        "per_agent": "per_agent_initialization",
        "per_timestep": "per_agent_per_timestep",
        "per_event": "per_decision",
    }
    cadence = aliases.get(cadence, cadence)
    if cadence not in (
        "per_agent_initialization",
        "per_agent_per_timestep",
        "per_decision",
    ):
        raise ValueError("unsupported probability_sampling_cadence: %s" % cadence)
    return cadence


def _probability_family(raw: object) -> str:
    if isinstance(raw, Mapping):
        family = str(raw.get("family", raw.get("distribution", "")))
    else:
        family = str(raw)
    aliases = {
        "gaussian": "normal",
        "normal_clipped_0_1": "normal",
        "clipped_normal": "normal",
        "clipped-normal": "normal",
        "deterministic": "fixed",
    }
    family = aliases.get(family, family)
    if family not in ("normal", "fixed", "beta"):
        raise ValueError("unsupported probability distribution family: %s" % family)
    return family


def _initial_story_post_rule(raw: object) -> str:
    if isinstance(raw, Mapping):
        rule = str(raw.get("rule", raw.get("mode", "")))
    else:
        rule = str(raw)
    aliases = {
        "no_preloaded_posts": "none",
        "one_source_lowest_id": "source_once_lowest_id",
        "one_source_random": "source_once_random",
        "all_initial_believers": "each_initial_believer",
    }
    rule = aliases.get(rule, rule)
    if rule not in (
        "none",
        "source_once_lowest_id",
        "source_once_random",
        "each_initial_believer",
    ):
        raise ValueError("unsupported initial_story_post_rule: %s" % rule)
    return rule


def _verified_multiplier(raw: object) -> float:
    if isinstance(raw, Mapping):
        raw = raw.get("multiplier", raw.get("value"))
    multiplier = float(raw)
    if multiplier <= 0:
        raise ValueError("verified user reshare multiplier must be positive")
    return multiplier


def _agent_distribution_mean(rule: object, prior: float) -> float:
    if isinstance(rule, (int, float)) and not isinstance(rule, bool):
        mean_value = float(rule)
    elif isinstance(rule, str):
        if rule not in ("current_belief", "prior", "agent_current_belief"):
            raise ValueError("unsupported Bayesian agent mean rule: %s" % rule)
        mean_value = prior
    elif isinstance(rule, Mapping):
        rule_name = str(rule.get("rule", rule.get("mode", "")))
        if rule_name in ("current_belief", "prior", "agent_current_belief"):
            mean_value = prior
        elif rule_name in ("fixed", "constant"):
            mean_value = float(rule["mean"])
        else:
            raise ValueError("unsupported Bayesian agent mean rule: %s" % rule_name)
    else:
        raise TypeError("Bayesian agent mean rule must be numeric, string, or mapping")
    _validate_unit_interval("agent distribution mean", mean_value)
    return mean_value


def _state_from_belief(belief: float, thresholds: object) -> str:
    if not isinstance(thresholds, Mapping):
        raise TypeError("state_transition_thresholds must be a mapping")
    deny_max = float(thresholds.get("deny_max", thresholds.get("deny_below")))
    believe_min = float(
        thresholds.get("believe_min", thresholds.get("believe_above"))
    )
    if belief <= deny_max:
        return "deny"
    if belief >= believe_min:
        return "believe"
    return "susceptible"


def _transition_agent_state(agent: PaperAgent, next_state: str) -> None:
    """Apply only state transitions represented by the paper's Figure 1."""

    if next_state not in LEGAL_STATES:
        raise ValueError("illegal paper2022 agent state: %s" % next_state)
    allowed = LEGAL_STATE_TRANSITIONS.get(agent.state)
    if allowed is None or next_state not in allowed:
        raise ValueError(
            "illegal paper2022 state transition: %s -> %s"
            % (agent.state, next_state)
        )
    agent.state = next_state


def _exponent_sign(raw: object) -> int:
    if isinstance(raw, Mapping):
        raw = raw.get("sign", raw.get("interpretation"))
    if raw in (-1, "negative", "conventional_negative", "standard_gaussian_negative"):
        return -1
    if raw in (1, "+1", "positive", "literal_positive", "manuscript_positive"):
        return 1
    raise ValueError("unsupported Bayesian exponent sign interpretation: %s" % raw)


def _normal_log_likelihood(
    value: float,
    distribution_mean: float,
    standard_deviation: float,
    exponent_sign: int,
) -> float:
    exponent = exponent_sign * (
        ((value - distribution_mean) ** 2) / (2.0 * standard_deviation ** 2)
    )
    return -math.log(standard_deviation * math.sqrt(2.0 * math.pi)) + exponent


def _coordinate_rng(seed: int, *coordinates: object) -> random.Random:
    material = ":".join([str(seed)] + [str(item) for item in coordinates])
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _record_event(
    events: List[RunEvent],
    sequence: int,
    timestep: int,
    agent_id: int,
    event: str,
    post_id: Optional[str] = None,
    source_post_id: Optional[str] = None,
    detail: Optional[Mapping[str, Any]] = None,
) -> int:
    events.append(
        RunEvent(
            sequence=sequence,
            timestep=timestep,
            agent_id=agent_id,
            event=event,
            post_id=post_id,
            source_post_id=source_post_id,
            detail=dict(detail or {}),
        )
    )
    return sequence + 1


def _state_counts(agents: Iterable[PaperAgent]) -> Dict[str, int]:
    counts = {state: 0 for state in LEGAL_STATES}
    for agent in agents:
        if agent.state not in counts:
            raise ValueError("illegal paper2022 agent state: %s" % agent.state)
        counts[agent.state] += 1
    return counts


def _validate_unit_interval(name: str, value: float) -> None:
    if not 0.0 <= float(value) <= 1.0:
        raise ValueError("%s must be between 0 and 1" % name)
