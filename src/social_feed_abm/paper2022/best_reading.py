"""Documented best-reading model of Gausen, Luk and Guo (2022).

``paper_best_reading`` is a separate, explicitly labelled profile.  It leaves
the fail-closed ``paper_literal`` workflow and its fidelity ledger unchanged.
Every reading it uses is recorded in
``experiments/paper2022/best_reading_evidence.json``: values recovered from the
paper's published figures where those figures determine them, the most direct
reading of Figure 1 and the text where they are ambiguous, and labelled
assumptions elsewhere.  Results are best-reading results, not literal or
author-confirmed replication.

Main readings (see the evidence file for sources):

* Phi = story tweets per timestep / (N_agents / N_followers).
* round(initially_infected * N_agents / N_followers) agents start as believers
  and post one story tweet each in the first recorded step (the seed step).
* Figure 1 flow: every online agent tweets (content follows its state);
  believers may then reject; susceptible agents view a curated feed, decide
  to reshare per item, and a reshare updates belief (Eqs. 1-3) and state
  (resharing a story tweet makes the agent a believer).
* Feeds rank neighbours, each contributing its most recent post.

An exploratory option, ``exposure_rule = "deny_unshared_story"``, moves a
susceptible agent that views a story tweet without retweeting it to the deny
state (Section 3.1's definition of deny); see the config's
``exploratory_readings`` block.

Mechanism-estimation options (``paper2022.estimation``) cover details the
paper does not report.  Their defaults reproduce the readings above exactly
(no extra random draws are made at the defaults):

* ``reshare_attention``: chance that a viewed item gets a reshare decision
  under the per-item rule (1 = every item, as Fig. 1 draws it).
* ``deny_probability``: chance that a considered, unshared story tweet moves
  a susceptible agent to deny under ``deny_unshared_story``.
* ``post_probability``: chance that an online agent posts its own tweet (the
  posting probability Section 3.1 mentions but does not name).
* ``feed_window``: posts older than this many timesteps leave the feed
  (``None`` = every post stays visible).
* ``story_posting``: ``every_online_step`` (believers tweet the story every
  time they post) or ``once`` (an agent tweets the story at most once).

Probability-spread options (``paper2022.recovery``).  The paper calibrates a
mean and a standard deviation for each behaviour probability but prints only
the means (Table 3).  The defaults again reproduce the readings above exactly:

* ``p_online_sd``, ``p_reshare_sd``, ``p_reject_sd``: a probability's own
  standard deviation (``None`` = ``probability_sd_ratio`` x its mean).
* ``probability_draw``: ``per_agent`` draws each agent's probabilities once;
  ``per_decision`` draws a fresh one for every decision.  Comparing a uniform
  number with a fresh draw succeeds with the draw's expected value, so every
  agent then simply uses ``clipped_normal_mean``.

Feed-pool option (whole-network feed test, declared in
``experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md``).  The default
again reproduces the readings above exactly:

* ``feed_pool``: ``followed`` (a feed's candidates come from the viewer's
  followees), ``whole_network`` (every feed draws on every other agent) or
  ``whole_network_popularity_random`` (only the popularity and random feeds
  do; chronological and belief feeds keep followees).  The network is still
  built and still sets follower counts and the Phi scale.
"""

from __future__ import annotations

import ast
import hashlib
import heapq
import math
import random
from dataclasses import dataclass, fields, replace
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .model import bayesian_posterior
from .schema import PAPER_CASE_VALUES, PAPER_TABLE_TARGET_VALUES


PROFILE = "paper_best_reading"
FEEDS = ("chronological", "popularity", "belief", "random")
METRICS = ("phi_avg", "phi_max", "belief_purity_avg")
UNIFORM_SD = 1.0 / math.sqrt(12.0)
ZERO_BAND = 0.05

# Paper table holding each case's relative-change targets, and the metrics that
# are comparable.  Table 7's purity column is measured against a truncated
# chronological series (Fig. 9(a)), so it is reported but not scored.
CASE_TARGETS = {
    "false_tupac_hiding": ("4", "table_4_false_targets", METRICS),
    "nonrumor_justin_bieber_loving_himself": (
        "5",
        "table_5_non_false_targets",
        METRICS,
    ),
    "false_helric_fredou": (
        "7",
        "table_7_appendix_targets",
        ("phi_avg", "phi_max"),
    ),
}

_READING_CHOICES = {
    "network": ("undirected", "directed_follow"),
    "reshare_unit": ("per_item", "per_view"),
    "phi_scale": ("agents_per_follower", "agent_fraction"),
    "feed_unit": ("neighbour_latest_post", "post"),
    "retweet_count_scope": ("latest_post", "cumulative"),
    "popularity_score": ("retweets_plus_followers", "retweets_then_followers"),
    "bayes_exponent": ("conventional_negative", "literal_positive"),
    "exposure_rule": ("retweet_only", "deny_unshared_story"),
    "story_posting": ("every_online_step", "once"),
    "probability_draw": ("per_agent", "per_decision"),
    "feed_pool": ("followed", "whole_network", "whole_network_popularity_random"),
}

# Feeds that draw on the whole network under each feed_pool reading.
WHOLE_NETWORK_FEEDS = {
    "followed": frozenset(),
    "whole_network": frozenset(FEEDS),
    "whole_network_popularity_random": frozenset(("popularity", "random")),
}

# Indexes into post-level post records: [time, is_story, retweets].
_TIME, _STORY, _RETWEETS = 0, 1, 2


@dataclass(frozen=True)
class Readings:
    """Mechanism readings.  Defaults are the primary best reading."""

    network: str = "undirected"
    reshare_unit: str = "per_item"
    phi_scale: str = "agents_per_follower"
    feed_unit: str = "neighbour_latest_post"
    retweet_count_scope: str = "latest_post"
    popularity_score: str = "retweets_plus_followers"
    probability_sd_ratio: float = 0.5
    verified_proportion: float = 0.0
    verified_reshare_multiplier: float = 1.0
    bayes_true_mean: float = 0.5
    bayes_true_sd: float = UNIFORM_SD
    bayes_agent_sd: float = UNIFORM_SD
    bayes_exponent: str = "conventional_negative"
    exposure_rule: str = "retweet_only"
    reshare_attention: float = 1.0
    deny_probability: float = 1.0
    post_probability: float = 1.0
    feed_window: Optional[int] = None
    story_posting: str = "every_online_step"
    p_online_sd: Optional[float] = None
    p_reshare_sd: Optional[float] = None
    p_reject_sd: Optional[float] = None
    probability_draw: str = "per_agent"
    feed_pool: str = "followed"

    def __post_init__(self) -> None:
        for name, choices in _READING_CHOICES.items():
            if getattr(self, name) not in choices:
                raise ValueError(
                    "%s must be one of %s" % (name, ", ".join(choices))
                )
        if not 0.0 < self.reshare_attention <= 1.0:
            raise ValueError("reshare_attention must be within (0, 1]")
        if self.reshare_attention < 1.0 and self.reshare_unit != "per_item":
            raise ValueError("reshare_attention below 1 needs reshare_unit per_item")
        if not 0.0 <= self.deny_probability <= 1.0:
            raise ValueError("deny_probability must be within [0, 1]")
        if not 0.0 < self.post_probability <= 1.0:
            raise ValueError("post_probability must be within (0, 1]")
        if self.feed_window is not None and (
            isinstance(self.feed_window, bool)
            or not isinstance(self.feed_window, int)
            or self.feed_window < 1
        ):
            raise ValueError("feed_window must be None or an integer >= 1")
        if self.probability_sd_ratio < 0:
            raise ValueError("probability_sd_ratio must be non-negative")
        for name in ("p_online_sd", "p_reshare_sd", "p_reject_sd"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError("%s must be None or non-negative" % name)
        if not 0.0 <= self.verified_proportion <= 1.0:
            raise ValueError("verified_proportion must be within [0, 1]")
        if self.verified_reshare_multiplier < 0:
            raise ValueError("verified_reshare_multiplier must be non-negative")
        if not 0.0 <= self.bayes_true_mean <= 1.0:
            raise ValueError("bayes_true_mean must be within [0, 1]")
        if self.bayes_true_sd <= 0 or self.bayes_agent_sd <= 0:
            raise ValueError("Bayesian standard deviations must be positive")

    def with_overrides(self, overrides: Mapping[str, Any]) -> "Readings":
        known = {item.name for item in fields(self)}
        unknown = sorted(set(overrides) - known)
        if unknown:
            raise ValueError("unknown reading overrides: %s" % ", ".join(unknown))
        return replace(self, **dict(overrides))

    def to_dict(self) -> Dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class SimulationSettings:
    n_agents: int = 1000
    n_followers: int = 100
    posts_seen_mean: float = 40.0
    posts_seen_sd: float = 20.0
    n_sims: int = 5

    def __post_init__(self) -> None:
        if self.n_agents < 2:
            raise ValueError("n_agents must be at least 2")
        if not 2 <= self.n_followers < self.n_agents:
            raise ValueError("n_followers must be in [2, n_agents)")
        if self.posts_seen_mean < 0 or self.posts_seen_sd < 0:
            raise ValueError("posts-seen mean and sd must be non-negative")
        if self.n_sims < 1:
            raise ValueError("n_sims must be positive")

    def to_dict(self) -> Dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class BestReadingCase:
    case_name: str
    story_id: str
    label: str
    role: str
    initially_infected: float
    timesteps: int
    p_online: float
    p_reshare: float
    p_reject: float
    observed_denominator: Optional[float] = None
    observed_tree_path: Optional[str] = None

    def __post_init__(self) -> None:
        for name in ("initially_infected", "p_online", "p_reshare", "p_reject"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError("%s must be within [0, 1]" % name)
        if self.timesteps < 1:
            raise ValueError("timesteps must be positive")
        if self.observed_denominator is not None and self.observed_denominator <= 0:
            raise ValueError("observed_denominator must be positive")

    def to_dict(self) -> Dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class Variant:
    variant_id: str
    description: str
    overrides: Mapping[str, Any]


def _expand_grid(
    grid: Sequence[Tuple[str, Sequence[Any]]],
) -> List[Dict[str, Any]]:
    combinations = [{}]  # type: List[Dict[str, Any]]
    for name, values in grid:
        combinations = [
            dict(combination, **{name: value})
            for combination in combinations
            for value in values
        ]
    return combinations


def _grid_id(prefix: str, grid: Sequence[Tuple[str, Sequence[Any]]], overrides: Mapping[str, Any]) -> str:
    suffix = "__".join("%s-%s" % (name, overrides[name]) for name, _ in grid)
    return prefix + "__" + suffix if suffix else prefix


@dataclass(frozen=True)
class ExploratoryBlock:
    """A separately declared block of exploratory readings (stage 3).

    Its readings are tested with the stage-1 Fig. 2 rule within the block
    only; the stage-1 selection is never revisited.
    """

    block_id: str
    declared: str
    base_overrides: Mapping[str, Any]
    grid: Tuple[Tuple[str, Tuple[Any, ...]], ...]

    def variants(self) -> List[Tuple[str, Dict[str, Any]]]:
        return [
            (
                _grid_id(self.block_id, self.grid, combination),
                dict(self.base_overrides, **combination),
            )
            for combination in _expand_grid(self.grid)
        ]


@dataclass(frozen=True)
class BestReadingConfig:
    seed: int
    simulation: SimulationSettings
    readings: Readings
    cases: Tuple[BestReadingCase, ...]
    mechanism_grid: Tuple[Tuple[str, Tuple[Any, ...]], ...]
    selection_case: str
    selection_ratio_band: Tuple[float, float]
    robustness_variants: Tuple[Variant, ...]
    monte_carlo_n_sims: Optional[int]
    bootstrap_repetitions: int
    evidence_path: str
    output_root: str
    exploratory: Optional[ExploratoryBlock] = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "BestReadingConfig":
        if raw.get("profile") != PROFILE:
            raise ValueError("config profile must be %s" % PROFILE)
        simulation = SimulationSettings(**dict(raw.get("simulation", {})))
        readings = Readings(**dict(raw.get("readings", {})))
        cases = []
        for case_raw in raw.get("cases", ()):
            case = BestReadingCase(**dict(case_raw))
            _validate_case_against_paper(case)
            cases.append(case)
        if not cases:
            raise ValueError("config needs at least one case")
        names = [case.case_name for case in cases]
        if len(set(names)) != len(names):
            raise ValueError("case names must be unique")
        grid = tuple(
            (str(name), tuple(values))
            for name, values in sorted(dict(raw.get("mechanism_grid", {})).items())
        )
        for name, values in grid:
            if not values:
                raise ValueError("mechanism_grid.%s must list at least one value" % name)
            for value in values:
                readings.with_overrides({name: value})  # validate early
        selection = dict(raw.get("selection", {}))
        selection_case = str(selection.get("case", "false_tupac_hiding"))
        if grid and selection_case not in names:
            raise ValueError("selection case %s is not configured" % selection_case)
        band = tuple(float(value) for value in selection.get("ratio_band", (0.5, 2.0)))
        if len(band) != 2 or not 0 < band[0] < band[1]:
            raise ValueError("selection.ratio_band must be two increasing positive numbers")
        variants = []
        for variant_raw in raw.get("robustness_variants", ()):
            variant = Variant(
                variant_id=str(variant_raw["id"]),
                description=str(variant_raw.get("description", "")),
                overrides=dict(variant_raw.get("overrides", {})),
            )
            readings.with_overrides(variant.overrides)  # validate early
            variants.append(variant)
        variant_ids = [variant.variant_id for variant in variants]
        if len(set(variant_ids)) != len(variant_ids):
            raise ValueError("robustness variant ids must be unique")
        monte_carlo = raw.get("monte_carlo_check", {}) or {}
        monte_carlo_n_sims = monte_carlo.get("n_sims")
        if monte_carlo_n_sims is not None and int(monte_carlo_n_sims) < 2:
            raise ValueError("monte_carlo_check.n_sims must be at least 2")
        bootstrap_repetitions = int(raw.get("bootstrap_repetitions", 2000))
        if bootstrap_repetitions < 1:
            raise ValueError("bootstrap_repetitions must be positive")
        exploratory = _parse_exploratory_block(
            raw.get("exploratory_readings"), readings, variant_ids
        )
        if exploratory is not None and selection_case not in names:
            raise ValueError("selection case %s is not configured" % selection_case)
        reporting = raw.get("reporting", {})
        return cls(
            seed=int(raw["seed"]),
            simulation=simulation,
            readings=readings,
            cases=tuple(cases),
            mechanism_grid=grid,
            selection_case=selection_case,
            selection_ratio_band=(band[0], band[1]),
            robustness_variants=tuple(variants),
            monte_carlo_n_sims=(
                None if monte_carlo_n_sims is None else int(monte_carlo_n_sims)
            ),
            bootstrap_repetitions=bootstrap_repetitions,
            evidence_path=str(raw.get("evidence_path", "")),
            output_root=str(
                reporting.get("output_root", "outputs/paper2022_best_reading")
            ),
            exploratory=exploratory,
        )

    def mechanism_variants(self) -> List[Tuple[str, Dict[str, Any]]]:
        """Every combination of the mechanism grid, as (variant id, overrides)."""

        return [
            (_grid_id("grid", self.mechanism_grid, overrides), overrides)
            for overrides in _expand_grid(self.mechanism_grid)
        ]


def _parse_exploratory_block(
    raw: Optional[Mapping[str, Any]],
    readings: Readings,
    robustness_ids: Sequence[str],
) -> Optional[ExploratoryBlock]:
    if not raw:
        return None
    block_id = str(raw.get("id", ""))
    if not block_id or not all(
        character.islower() or character.isdigit() or character == "_"
        for character in block_id
    ):
        raise ValueError("exploratory_readings.id must be lower-case letters, digits or _")
    if block_id == "grid" or block_id in robustness_ids or block_id.startswith("monte_carlo"):
        raise ValueError("exploratory_readings.id %s clashes with another variant id" % block_id)
    base_overrides = dict(raw.get("base_overrides", {}))
    base = readings.with_overrides(base_overrides)  # validate early
    grid = tuple(
        (str(name), tuple(values))
        for name, values in sorted(dict(raw.get("grid", {})).items())
    )
    for name, values in grid:
        if not values:
            raise ValueError("exploratory_readings.grid.%s must list at least one value" % name)
        if name in base_overrides:
            raise ValueError("%s is set in both base_overrides and grid" % name)
        for value in values:
            base.with_overrides({name: value})  # validate early
    return ExploratoryBlock(
        block_id=block_id,
        declared=str(raw.get("declared", "")),
        base_overrides=base_overrides,
        grid=grid,
    )


def _validate_case_against_paper(case: BestReadingCase) -> None:
    """Keep transcribed paper values identical to the strict package's."""

    paper = PAPER_CASE_VALUES.get(case.case_name)
    if paper is None:
        return
    for name in ("p_online", "p_reshare", "p_reject"):
        if not math.isclose(getattr(case, name), paper[name], abs_tol=1e-12):
            raise ValueError(
                "%s %s does not match the paper table value %s"
                % (case.case_name, name, paper[name])
            )
    for name in ("initially_infected", "timesteps"):
        if name in paper and not math.isclose(
            float(getattr(case, name)), float(paper[name]), abs_tol=1e-12
        ):
            raise ValueError(
                "%s %s does not match Table 2 value %s"
                % (case.case_name, name, paper[name])
            )


class Agent:
    """One simulated user.

    ``neighbours`` are the accounts whose posts reach this agent's feed (its
    followees); ``follower_count`` is how many agents follow it.  On an
    undirected network the two coincide.
    """

    __slots__ = (
        "neighbours",
        "follower_count",
        "belief",
        "p_online",
        "p_reshare",
        "p_reject",
        "verified",
        "state",
        "last_post_time",
        "last_post_is_story",
        "last_post_retweets",
        "total_retweets",
        "posts",
        "story_shared",
    )

    def __init__(
        self,
        neighbours: Sequence[int],
        belief: float,
        p_online: float,
        p_reshare: float,
        p_reject: float,
        verified: bool = False,
        state: str = "susceptible",
        follower_count: Optional[int] = None,
    ) -> None:
        self.neighbours = tuple(neighbours)
        self.follower_count = (
            len(self.neighbours) if follower_count is None else follower_count
        )
        self.belief = belief
        self.p_online = p_online
        self.p_reshare = p_reshare
        self.p_reject = p_reject
        self.verified = verified
        self.state = state
        self.last_post_time = -1
        self.last_post_is_story = False
        self.last_post_retweets = 0
        self.total_retweets = 0
        self.posts = []  # type: List[List[Any]]
        self.story_shared = False  # has tweeted the story (story_posting = once)


@dataclass(frozen=True)
class RunSeries:
    feed: str
    run_index: int
    phi: Tuple[float, ...]
    belief_purity: Tuple[float, ...]
    story_tweets: Tuple[int, ...]
    believers: Tuple[int, ...]
    deniers: Tuple[int, ...] = ()

    @property
    def phi_avg(self) -> float:
        return mean(self.phi)

    @property
    def phi_max(self) -> float:
        return max(self.phi)

    @property
    def belief_purity_avg(self) -> float:
        return mean(self.belief_purity)

    def metric(self, name: str) -> float:
        return float(getattr(self, name))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feed": self.feed,
            "run_index": self.run_index,
            "phi_avg": self.phi_avg,
            "phi_max": self.phi_max,
            "belief_purity_avg": self.belief_purity_avg,
            "phi": list(self.phi),
            "belief_purity": list(self.belief_purity),
            "story_tweets": list(self.story_tweets),
            "believers": list(self.believers),
            "deniers": list(self.deniers),
        }


def barabasi_albert_edges(
    n_agents: int, attachment: int, rng: random.Random
) -> List[Tuple[int, int]]:
    """Barabasi-Albert edges ``(newer, older)`` using NetworkX's construction.

    A star of ``attachment + 1`` nodes (centre 0) seeds the graph; each later
    node links to ``attachment`` distinct existing nodes chosen with
    probability proportional to degree.
    """

    if not 1 <= attachment < n_agents:
        raise ValueError("attachment must be in [1, n_agents)")
    edges = [(leaf, 0) for leaf in range(1, attachment + 1)]
    repeated = [0] * attachment + list(range(1, attachment + 1))
    for source in range(attachment + 1, n_agents):
        targets = set()  # type: set
        while len(targets) < attachment:
            targets.add(rng.choice(repeated))
        ordered = sorted(targets)
        edges.extend((source, target) for target in ordered)
        repeated.extend(ordered)
        repeated.extend([source] * attachment)
    return edges


def build_network(
    settings: SimulationSettings, readings: Readings, rng: random.Random
) -> Tuple[List[Tuple[int, ...]], List[int]]:
    """Feed sources (followees) and follower counts for every agent.

    ``undirected``: m = N_followers / 2, so the mean degree is about
    N_followers; every neighbour is both follower and followee.
    ``directed_follow``: m = N_followers and each newer node follows the m
    older nodes it attached to, so the mean follower count is about
    N_followers and followers concentrate on early nodes.
    """

    n_agents = settings.n_agents
    if readings.network == "undirected":
        attachment = max(1, settings.n_followers // 2)
    else:
        attachment = settings.n_followers
    edges = barabasi_albert_edges(n_agents, attachment, rng)
    feed_sources = [set() for _ in range(n_agents)]  # type: List[set]
    follower_counts = [0] * n_agents
    for newer, older in edges:
        feed_sources[newer].add(older)
        follower_counts[older] += 1
        if readings.network == "undirected":
            feed_sources[older].add(newer)
            follower_counts[newer] += 1
    return [tuple(sorted(sources)) for sources in feed_sources], follower_counts


def phi_denominator(settings: SimulationSettings, readings: Readings) -> float:
    if readings.phi_scale == "agents_per_follower":
        return settings.n_agents / settings.n_followers
    return float(settings.n_agents)


def initial_sharer_count(
    case: BestReadingCase, settings: SimulationSettings, readings: Readings
) -> int:
    """Seed agents: the seed step's Phi equals Table 2's initially infected value."""

    count = int(math.floor(case.initially_infected * phi_denominator(settings, readings) + 0.5))
    return max(0, min(settings.n_agents, count))


def probability_spreads(
    case: BestReadingCase, readings: Readings
) -> Tuple[float, float, float]:
    """Standard deviations of P_online, P_reshare and P_reject, in that order."""

    ratio = readings.probability_sd_ratio
    return tuple(
        ratio * average if sd is None else sd
        for average, sd in (
            (case.p_online, readings.p_online_sd),
            (case.p_reshare, readings.p_reshare_sd),
            (case.p_reject, readings.p_reject_sd),
        )
    )


def initialise_world(
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    world_seed: int,
) -> List[Agent]:
    """Network, beliefs, per-agent probabilities, verified flags and seeds."""

    rng = random.Random(world_seed)
    neighbours, follower_counts = build_network(settings, readings, rng)
    online_sd, reshare_sd, reject_sd = probability_spreads(case, readings)
    redraw = readings.probability_draw == "per_decision"
    agents = []
    for agent_id in range(settings.n_agents):
        belief = rng.random()
        if redraw:
            p_online = clipped_normal_mean(case.p_online, online_sd)
            p_reshare = clipped_normal_mean(case.p_reshare, reshare_sd)
            p_reject = clipped_normal_mean(case.p_reject, reject_sd)
        else:
            p_online = _clipped_normal(case.p_online, online_sd, rng)
            p_reshare = _clipped_normal(case.p_reshare, reshare_sd, rng)
            p_reject = _clipped_normal(case.p_reject, reject_sd, rng)
        verified = rng.random() < readings.verified_proportion
        agents.append(
            Agent(
                neighbours[agent_id],
                belief,
                p_online,
                p_reshare,
                p_reject,
                verified,
                follower_count=follower_counts[agent_id],
            )
        )
    for agent_id in rng.sample(
        range(settings.n_agents), initial_sharer_count(case, settings, readings)
    ):
        agents[agent_id].state = "believe"
    return agents


def simulate_feed(
    agents: List[Agent],
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    feed: str,
    rng: random.Random,
    run_index: int = 0,
) -> RunSeries:
    """Run one feed objective on an initialised world (mutated in place)."""

    if feed not in FEEDS:
        raise ValueError("unknown feed: %s" % feed)
    denominator = phi_denominator(settings, readings)
    post_level = readings.feed_unit == "post"
    phi = []  # type: List[float]
    purity = []  # type: List[float]
    story_counts = []  # type: List[int]
    believers = []  # type: List[int]
    deniers = []  # type: List[int]

    def record(story: int, purities: Sequence[float]) -> None:
        story_counts.append(story)
        phi.append(story / denominator)
        purity.append(mean(purities) if purities else 0.0)
        believers.append(sum(1 for agent in agents if agent.state == "believe"))
        deniers.append(sum(1 for agent in agents if agent.state == "deny"))

    # Seed step: initial sharers post the story; nothing else happens.
    seed_posts = 0
    for agent in agents:
        if agent.state == "believe":
            _post(agent, 0, True, post_level)
            seed_posts += 1
    record(seed_posts, ())

    post_probability = readings.post_probability
    story_once = readings.story_posting == "once"
    order = list(range(len(agents)))
    for timestep in range(1, case.timesteps):
        rng.shuffle(order)
        story = 0
        purities = []  # type: List[float]
        for agent_id in order:
            agent = agents[agent_id]
            if rng.random() >= agent.p_online:
                continue
            is_believer = agent.state == "believe"
            # Figure 1: an online agent tweets (with post_probability, 1 by
            # default); content follows its state.  Under story_posting =
            # once, an agent that has tweeted the story posts ordinary tweets.
            if post_probability >= 1.0 or rng.random() < post_probability:
                posts_story = is_believer and not (story_once and agent.story_shared)
                _post(agent, timestep, posts_story, post_level)
                if posts_story:
                    story += 1
            if is_believer:
                if rng.random() < agent.p_reject:
                    agent.state = "cured"
                continue
            if agent.state != "susceptible":
                continue  # deny and cured agents go straight to the reporter
            n_posts = max(
                0,
                int(round(rng.gauss(settings.posts_seen_mean, settings.posts_seen_sd))),
            )
            items = _curate(
                agents, agent, feed, n_posts, readings, rng, post_level, timestep
            )
            if not items:
                continue
            story_retweets, item_purity = _view_feed(
                agent, items, agents, readings, rng, timestep, post_level
            )
            story += story_retweets
            purities.append(item_purity)
        record(story, purities)

    return RunSeries(
        feed=feed,
        run_index=run_index,
        phi=tuple(phi),
        belief_purity=tuple(purity),
        story_tweets=tuple(story_counts),
        believers=tuple(believers),
        deniers=tuple(deniers),
    )


def _view_feed(
    agent: Agent,
    items: Sequence[Tuple[int, Optional[List[Any]]]],
    agents: Sequence[Agent],
    readings: Readings,
    rng: random.Random,
    timestep: int,
    post_level: bool,
) -> Tuple[int, float]:
    """One susceptible agent views its curated feed (Figure 1).

    Returns the number of story retweets and the view's belief purity
    (Eqs. 5 and 6).  Under ``exposure_rule = "deny_unshared_story"`` a story
    tweet viewed and not retweeted moves the agent to deny, and a denier
    never retweets the story.
    """

    deny_unshared = readings.exposure_rule == "deny_unshared_story"
    deny_probability = readings.deny_probability
    attention = readings.reshare_attention
    story = 0
    if readings.reshare_unit == "per_item":
        distance_sum = 0.0
        for author_id, post in items:
            author = agents[author_id]
            distance_sum += abs(agent.belief - author.belief)
            if deny_unshared and agent.state == "deny" and _is_story_item(author, post):
                continue  # deniers never retweet the story
            if attention < 1.0 and rng.random() >= attention:
                continue  # scrolled past without a reshare decision
            if rng.random() < _reshare_probability(agent, author, readings):
                story += _retweet(agent, author, post, timestep, readings, post_level)
            elif (
                deny_unshared
                and agent.state == "susceptible"
                and _is_story_item(author, post)
                and (deny_probability >= 1.0 or rng.random() < deny_probability)
            ):
                agent.state = "deny"  # seen and not believed
    else:
        distance_sum = sum(
            abs(agent.belief - agents[author_id].belief) for author_id, _ in items
        )
        author_id, post = items[rng.randrange(len(items))]
        if rng.random() < _reshare_probability(agent, agents[author_id], readings):
            story += _retweet(
                agent, agents[author_id], post, timestep, readings, post_level
            )
        if (
            deny_unshared
            and agent.state == "susceptible"
            and any(_is_story_item(agents[viewed], viewed_post) for viewed, viewed_post in items)
            and (deny_probability >= 1.0 or rng.random() < deny_probability)
        ):
            agent.state = "deny"  # saw the story and did not retweet it
    return story, 1.0 - distance_sum / len(items)


def _is_story_item(author: Agent, post: Optional[List[Any]]) -> bool:
    if post is not None:
        return bool(post[_STORY])
    return author.last_post_is_story


def _reshare_probability(viewer: Agent, author: Agent, readings: Readings) -> float:
    if author.verified:
        return min(1.0, viewer.p_reshare * readings.verified_reshare_multiplier)
    return viewer.p_reshare


def _retweet(
    agent: Agent,
    author: Agent,
    post: Optional[List[Any]],
    timestep: int,
    readings: Readings,
    post_level: bool,
) -> int:
    """Post a retweet, then update belief and state (Figure 1).  Returns 1 for a story retweet."""

    if post is not None:
        is_story = bool(post[_STORY])
        post[_RETWEETS] += 1
    else:
        is_story = author.last_post_is_story
        author.last_post_retweets += 1
    author.total_retweets += 1
    if is_story and readings.story_posting == "once" and agent.story_shared:
        is_story = False  # the story was already tweeted once: an ordinary retweet
    _post(agent, timestep, is_story, post_level)
    agent.belief = bayesian_posterior(
        prior=agent.belief,
        evidence=author.belief,
        true_mean=readings.bayes_true_mean,
        true_standard_deviation=readings.bayes_true_sd,
        agent_mean=agent.belief,
        agent_standard_deviation=readings.bayes_agent_sd,
        exponent_sign=readings.bayes_exponent,
    )
    if is_story and agent.state == "susceptible":
        agent.state = "believe"
    return 1 if is_story else 0


def _post(agent: Agent, timestep: int, is_story: bool, post_level: bool) -> None:
    agent.last_post_time = timestep
    agent.last_post_is_story = is_story
    agent.last_post_retweets = 0
    if is_story:
        agent.story_shared = True
    if post_level:
        agent.posts.append([timestep, is_story, 0])


def feed_sources(
    agents: Sequence[Agent], viewer: Agent, feed: str, readings: Readings
) -> Sequence[int]:
    """Accounts whose posts can enter ``viewer``'s ``feed`` (``readings.feed_pool``)."""

    if feed in WHOLE_NETWORK_FEEDS[readings.feed_pool]:
        return [author_id for author_id, author in enumerate(agents) if author is not viewer]
    return viewer.neighbours


def feed_candidates(
    agents: Sequence[Agent],
    viewer: Agent,
    feed: str,
    readings: Readings,
    post_level: bool,
    timestep: Optional[int] = None,
) -> List[Tuple[int, Optional[List[Any]]]]:
    """Every (author_id, post) item one feed view can choose from, before ranking.

    With ``readings.feed_window`` set, only posts made within the last
    ``feed_window`` timesteps (the current one included) are candidates.
    """

    window = readings.feed_window
    if window is not None and timestep is None:
        raise ValueError("feed_window needs the current timestep")
    sources = feed_sources(agents, viewer, feed, readings)
    if post_level:
        if window is None:
            return [
                (author_id, post)
                for author_id in sources
                for post in agents[author_id].posts
            ]
        cutoff = timestep - window
        return [
            (author_id, post)
            for author_id in sources
            for post in agents[author_id].posts
            if post[_TIME] > cutoff
        ]
    cutoff = -1 if window is None else max(-1, timestep - window)
    return [
        (author_id, None)
        for author_id in sources
        if agents[author_id].last_post_time > cutoff
    ]


def _curate(
    agents: Sequence[Agent],
    viewer: Agent,
    feed: str,
    n_posts: int,
    readings: Readings,
    rng: random.Random,
    post_level: bool,
    timestep: Optional[int] = None,
) -> List[Tuple[int, Optional[List[Any]]]]:
    """Return up to ``n_posts`` (author_id, post) items for one feed view.

    With ``readings.feed_window`` set, only posts made within the last
    ``feed_window`` timesteps (the current one included) are candidates.
    """

    if n_posts <= 0:
        return []
    pool = feed_candidates(agents, viewer, feed, readings, post_level, timestep)
    if not pool:
        return []
    if feed == "random":
        return rng.sample(pool, min(n_posts, len(pool)))
    rng.shuffle(pool)  # ties fall back to a random order
    if feed == "chronological":
        if post_level:
            return heapq.nlargest(n_posts, pool, key=lambda item: item[1][_TIME])
        return heapq.nlargest(
            n_posts, pool, key=lambda item: agents[item[0]].last_post_time
        )
    if feed == "belief":
        return heapq.nsmallest(
            n_posts, pool, key=lambda item: abs(agents[item[0]].belief - viewer.belief)
        )

    def popularity(item: Tuple[int, Optional[List[Any]]]) -> Any:
        author = agents[item[0]]
        if readings.retweet_count_scope == "cumulative":
            retweets = author.total_retweets
        elif item[1] is not None:
            retweets = item[1][_RETWEETS]
        else:
            retweets = author.last_post_retweets
        followers = author.follower_count
        if readings.popularity_score == "retweets_then_followers":
            return (retweets, followers)
        return retweets + followers

    return heapq.nlargest(n_posts, pool, key=popularity)


def _clipped_normal(average: float, sd: float, rng: random.Random) -> float:
    if sd <= 0:
        return average
    return min(1.0, max(0.0, rng.gauss(average, sd)))


def clipped_normal_mean(average: float, sd: float) -> float:
    """Expected value of Normal(average, sd) clipped to [0, 1]."""

    if sd <= 0:
        return average
    low, high = -average / sd, (1.0 - average) / sd
    inside = _normal_cdf(high) - _normal_cdf(low)
    return (
        average * inside
        + sd * (_normal_pdf(low) - _normal_pdf(high))
        + (1.0 - _normal_cdf(high))
    )


def _normal_pdf(value: float) -> float:
    return math.exp(-0.5 * value * value) / math.sqrt(2.0 * math.pi)


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def derive_seed(*parts: Any) -> int:
    material = ":".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


@dataclass(frozen=True)
class CaseResult:
    case: BestReadingCase
    readings: Readings
    settings: SimulationSettings
    base_seed: int
    runs: Mapping[str, Tuple[RunSeries, ...]]

    def metric_mean(self, feed: str, metric: str) -> float:
        return mean(run.metric(metric) for run in self.runs[feed])

    def relative_changes(self) -> Dict[str, Dict[str, Optional[float]]]:
        return {
            feed: {
                metric: _relative_change(
                    [run.metric(metric) for run in self.runs[feed]],
                    [run.metric(metric) for run in self.runs["chronological"]],
                )
                for metric in METRICS
            }
            for feed in FEEDS
        }


def run_case(
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    base_seed: int,
    run_indices: Optional[Sequence[int]] = None,
) -> CaseResult:
    """Paired runs per feed (``n_sims`` by default); worlds are shared within a run.

    ``run_indices`` runs a subset, so runs can be spread over processes and
    merged with ``merge_case_results``; seeds depend only on the run index.
    """

    indices = range(settings.n_sims) if run_indices is None else run_indices
    runs = {feed: [] for feed in FEEDS}  # type: Dict[str, List[RunSeries]]
    for run_index in indices:
        world_seed = derive_seed(base_seed, case.case_name, run_index, "world")
        for feed in FEEDS:
            agents = initialise_world(case, settings, readings, world_seed)
            rng = random.Random(
                derive_seed(base_seed, case.case_name, run_index, feed, "dynamics")
            )
            runs[feed].append(
                simulate_feed(agents, case, settings, readings, feed, rng, run_index)
            )
    return CaseResult(
        case=case,
        readings=readings,
        settings=settings,
        base_seed=base_seed,
        runs={feed: tuple(series) for feed, series in runs.items()},
    )


def merge_case_results(parts: Sequence[CaseResult]) -> CaseResult:
    """Combine run subsets of one case and reading, ordered by run index."""

    if not parts:
        raise ValueError("nothing to merge")
    first = parts[0]
    for part in parts[1:]:
        if (part.case, part.readings, part.base_seed) != (
            first.case,
            first.readings,
            first.base_seed,
        ):
            raise ValueError("can only merge runs of the same case, reading and seed")
    runs = {}
    for feed in FEEDS:
        merged = sorted(
            (run for part in parts for run in part.runs[feed]),
            key=lambda run: run.run_index,
        )
        indexes = [run.run_index for run in merged]
        if len(set(indexes)) != len(indexes):
            raise ValueError("duplicate run index while merging")
        runs[feed] = tuple(merged)
    return CaseResult(
        case=first.case,
        readings=first.readings,
        settings=replace(first.settings, n_sims=len(runs[FEEDS[0]])),
        base_seed=first.base_seed,
        runs=runs,
    )


def _relative_change(values: Sequence[float], baseline: Sequence[float]) -> Optional[float]:
    base = mean(baseline)
    if base == 0:
        return None
    return (mean(values) - base) / base


def bootstrap_relative_change_interval(
    result: CaseResult,
    feed: str,
    metric: str,
    repetitions: int = 2000,
    confidence: float = 0.95,
) -> Optional[Tuple[float, float]]:
    """Paired bootstrap over run indices (feed and chronological resampled together)."""

    feed_values = [run.metric(metric) for run in result.runs[feed]]
    base_values = [run.metric(metric) for run in result.runs["chronological"]]
    count = len(feed_values)
    rng = random.Random(derive_seed(result.base_seed, result.case.case_name, feed, metric, "bootstrap"))
    estimates = []
    for _ in range(repetitions):
        indexes = [rng.randrange(count) for _ in range(count)]
        estimate = _relative_change(
            [feed_values[index] for index in indexes],
            [base_values[index] for index in indexes],
        )
        if estimate is not None:
            estimates.append(estimate)
    if not estimates:
        return None
    estimates.sort()
    tail = (1.0 - confidence) / 2.0
    low = estimates[int(math.floor(tail * (len(estimates) - 1)))]
    high = estimates[int(math.ceil((1.0 - tail) * (len(estimates) - 1)))]
    return (low, high)


def load_raw_hourly_counts(tree_path: Path) -> Dict[int, int]:
    """Raw records per hour: every tree line, ROOT and duplicates included."""

    counts = {}  # type: Dict[int, int]
    with Path(tree_path).open(encoding="utf-8") as handle:
        for line in handle:
            if "->" not in line:
                continue
            child = ast.literal_eval(line.split("->", 1)[1].strip())
            hour = int(math.floor(float(child[2]) / 60.0))
            counts[hour] = counts.get(hour, 0) + 1
    return counts


def observed_phi(
    counts: Mapping[int, int], denominator: float, timesteps: int
) -> Dict[int, float]:
    """Observed Phi by hour for hours with records inside the horizon."""

    return {
        hour: count / denominator
        for hour, count in sorted(counts.items())
        if 0 <= hour < timesteps and count > 0
    }


def fit_to_observed(
    simulated_phi: Sequence[float], observed: Mapping[int, float]
) -> Dict[str, Any]:
    """Fig. 2 convention: simulated step k against observed hour k, observed hours only."""

    points = [
        (hour, simulated_phi[hour], value)
        for hour, value in sorted(observed.items())
        if hour < len(simulated_phi)
    ]
    if not points:
        return {"points": 0, "rmse": None, "nrmse": None}
    rmse = math.sqrt(mean((sim - obs) ** 2 for _, sim, obs in points))
    span = max(simulated_phi) - min(simulated_phi)
    return {
        "points": len(points),
        "rmse": rmse,
        "nrmse": rmse / span if span > 0 else None,
    }


def paper_targets(case_name: str) -> Optional[Dict[str, Any]]:
    entry = CASE_TARGETS.get(case_name)
    if entry is None:
        return None
    table, key, scored_metrics = entry
    raw = PAPER_TABLE_TARGET_VALUES[key]
    return {
        "table": table,
        "scored_metrics": scored_metrics,
        "values": {
            feed: dict(zip(METRICS, raw[feed])) for feed in FEEDS
        },
    }


def _category(value: float) -> int:
    if abs(value) <= ZERO_BAND:
        return 0
    return 1 if value > 0 else -1


def cell_verdict(actual: Optional[float], target: float) -> Dict[str, Any]:
    """Direction (with a +/-0.05 zero band) and factor-of-two magnitude checks."""

    if actual is None:
        return {"direction_match": False, "magnitude_within_factor_2": False}
    direction = _category(actual) == _category(target)
    if _category(target) == 0:
        magnitude = abs(actual) <= 2 * ZERO_BAND
    else:
        ratio = actual / target
        magnitude = 0.5 <= ratio <= 2.0
    return {"direction_match": direction, "magnitude_within_factor_2": magnitude}


def summarize_case(result: CaseResult, bootstrap_repetitions: int = 2000) -> Dict[str, Any]:
    """JSON-ready metrics, relative changes, paper comparison and fit."""

    relative = result.relative_changes()
    targets = paper_targets(result.case.case_name)
    rows = []
    for feed in FEEDS:
        if feed == "chronological":
            continue
        for metric in METRICS:
            actual = relative[feed][metric]
            row = {
                "feed": feed,
                "metric": metric,
                "relative_change": actual,
                "bootstrap_95": bootstrap_relative_change_interval(
                    result, feed, metric, repetitions=bootstrap_repetitions
                ),
            }
            if targets is not None:
                target = targets["values"][feed][metric]
                row["paper_target"] = target
                row["paper_table"] = targets["table"]
                row["scored"] = metric in targets["scored_metrics"]
                row.update(cell_verdict(actual, target))
            rows.append(row)
    ordering = {}
    if targets is not None:
        ordering = _ordering_checks(relative, targets)
    chronological_runs = result.runs["chronological"]
    summary = {
        "case": result.case.to_dict(),
        "seed_agents": initial_sharer_count(result.case, result.settings, result.readings),
        "phi_denominator": phi_denominator(result.settings, result.readings),
        "metric_means": {
            feed: {metric: result.metric_mean(feed, metric) for metric in METRICS}
            for feed in FEEDS
        },
        "relative_changes": rows,
        "ordering": ordering,
        "timestep_summary": {
            feed: _timestep_summary(result.runs[feed]) for feed in FEEDS
        },
        "final_believers_mean": {
            feed: mean(run.believers[-1] for run in result.runs[feed]) for feed in FEEDS
        },
        "final_deniers_mean": {
            feed: mean(run.deniers[-1] if run.deniers else 0 for run in result.runs[feed])
            for feed in FEEDS
        },
        "runs": {
            feed: [run.to_dict() for run in result.runs[feed]] for feed in FEEDS
        },
    }
    tree_path = result.case.observed_tree_path
    denominator = result.case.observed_denominator
    if tree_path and denominator and Path(tree_path).is_file():
        observed = observed_phi(
            load_raw_hourly_counts(Path(tree_path)), denominator, result.case.timesteps
        )
        run_fits = [fit_to_observed(run.phi, observed) for run in chronological_runs]
        mean_series = [
            mean(values) for values in zip(*(run.phi for run in chronological_runs))
        ]
        summary["chronological_fit"] = {
            "status": "computed",
            "convention": "simulated step k vs observed hour k at observed hours; NRMSE over the simulated range",
            "observed_points": len(observed),
            "per_run": run_fits,
            "rmse_mean_over_runs": mean(fit["rmse"] for fit in run_fits),
            "nrmse_mean_over_runs": _mean_or_none(fit["nrmse"] for fit in run_fits),
            "mean_series_fit": fit_to_observed(mean_series, observed),
            "paper_reported": (
                {"rmse": 0.18, "nrmse": 0.25}
                if result.case.case_name == "false_tupac_hiding"
                else None
            ),
            "observed_phi": {str(hour): value for hour, value in observed.items()},
        }
    else:
        summary["chronological_fit"] = {
            "status": "observed_data_unavailable",
            "tree_path": tree_path,
        }
    return summary


def _ordering_checks(
    relative: Mapping[str, Mapping[str, Optional[float]]],
    targets: Mapping[str, Any],
) -> Dict[str, Any]:
    def order(values: Mapping[str, float]) -> List[str]:
        return sorted(values, key=lambda feed: values[feed], reverse=True)

    actual_phi = {feed: relative[feed]["phi_avg"] or 0.0 for feed in FEEDS}
    paper_phi = {feed: targets["values"][feed]["phi_avg"] for feed in FEEDS}
    checks = {
        "phi_avg_order_actual": order(actual_phi),
        "phi_avg_order_paper": order(paper_phi),
        "phi_avg_order_match": order(actual_phi) == order(paper_phi),
        # The paper's headline: which feed raises Phi_avg most.
        "phi_avg_top_feed_match": order(actual_phi)[0] == order(paper_phi)[0],
    }
    if "belief_purity_avg" in targets["scored_metrics"]:
        actual_purity = {
            feed: relative[feed]["belief_purity_avg"] or 0.0 for feed in FEEDS
        }
        paper_purity = {
            feed: targets["values"][feed]["belief_purity_avg"] for feed in FEEDS
        }
        checks.update(
            {
                "purity_order_actual": order(actual_purity),
                "purity_order_paper": order(paper_purity),
                "purity_extremes_match": (
                    order(actual_purity)[0] == order(paper_purity)[0]
                    and order(actual_purity)[-1] == order(paper_purity)[-1]
                ),
            }
        )
    return checks


def _timestep_summary(runs: Sequence[RunSeries]) -> Dict[str, List[float]]:
    phi_columns = list(zip(*(run.phi for run in runs)))
    purity_columns = list(zip(*(run.belief_purity for run in runs)))
    return {
        "phi_mean": [mean(column) for column in phi_columns],
        "phi_sd": [pstdev(column) for column in phi_columns],
        "belief_purity_mean": [mean(column) for column in purity_columns],
        "belief_purity_sd": [pstdev(column) for column in purity_columns],
    }


def _mean_or_none(values: Any) -> Optional[float]:
    present = [value for value in values if value is not None]
    return mean(present) if present else None


def scorecard(case_summaries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Count scored paper cells that match in direction and magnitude."""

    scored = [
        row
        for summary in case_summaries
        for row in summary["relative_changes"]
        if row.get("scored")
    ]
    orderings = [
        summary["ordering"] for summary in case_summaries if summary.get("ordering")
    ]
    return {
        "scored_cells": len(scored),
        "direction_matches": sum(1 for row in scored if row["direction_match"]),
        "magnitude_matches": sum(
            1 for row in scored if row["magnitude_within_factor_2"]
        ),
        "phi_avg_order_matches": sum(
            1 for checks in orderings if checks.get("phi_avg_order_match")
        ),
        "phi_avg_top_feed_matches": sum(
            1 for checks in orderings if checks.get("phi_avg_top_feed_match")
        ),
        "phi_avg_order_cases": len(orderings),
        "purity_extremes_matches": sum(
            1 for checks in orderings if checks.get("purity_extremes_match")
        ),
        "purity_extremes_cases": sum(
            1 for checks in orderings if "purity_extremes_match" in checks
        ),
    }


def run_and_summarize(
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    base_seed: int,
    bootstrap_repetitions: int = 2000,
) -> Dict[str, Any]:
    """Process-pool entry point: run one case under one reading and summarise it."""

    return summarize_case(
        run_case(case, settings, readings, base_seed),
        bootstrap_repetitions=bootstrap_repetitions,
    )


def chronological_consistency(
    chronological_phi_runs: Sequence[Sequence[float]],
    figure_markers: Mapping[Any, float],
    ratio_band: Tuple[float, float] = (0.5, 2.0),
) -> Dict[str, Any]:
    """Compare chronological runs with the paper's published simulated run (Fig. 2).

    Fig. 2 plots simulated step k at x = k + 1.  The seed step (x = 1) is fixed
    by construction and is left out.  The criterion is the ratio of mean Phi at
    the marker steps (simulated mean series over runs / paper markers), with
    RMSE as a secondary measure.
    """

    markers = {
        int(x) - 1: float(value)
        for x, value in figure_markers.items()
        if int(x) - 1 >= 1
    }
    mean_series = [mean(values) for values in zip(*chronological_phi_runs)]
    pairs = [
        (mean_series[step], value)
        for step, value in sorted(markers.items())
        if step < len(mean_series)
    ]
    if not pairs:
        raise ValueError("no Fig. 2 marker steps fall inside the simulated horizon")
    paper_mean = mean(value for _, value in pairs)
    simulated_mean = mean(simulated for simulated, _ in pairs)
    ratio = simulated_mean / paper_mean if paper_mean > 0 else None
    low, high = ratio_band
    return {
        "marker_steps": len(pairs),
        "paper_mean_phi": paper_mean,
        "simulated_mean_phi": simulated_mean,
        "ratio": ratio,
        "ratio_band": [low, high],
        "rmse_vs_paper_markers": math.sqrt(
            mean((simulated - value) ** 2 for simulated, value in pairs)
        ),
        "consistent": ratio is not None and low <= ratio <= high,
    }


def select_reading(candidates: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """Pre-declared rule: the consistent candidate with the lowest RMSE.

    ``candidates`` maps a variant id to its ``chronological_consistency``
    result.  If no candidate is consistent, the lowest-RMSE candidate is
    returned and flagged.
    """

    if not candidates:
        raise ValueError("no candidate readings to select from")
    consistent = {
        variant_id: check
        for variant_id, check in candidates.items()
        if check["consistent"]
    }
    pool = consistent or candidates
    selected = min(
        sorted(pool), key=lambda variant_id: pool[variant_id]["rmse_vs_paper_markers"]
    )
    return {
        "selected": selected,
        "any_consistent": bool(consistent),
        "consistent_candidates": sorted(consistent),
    }
