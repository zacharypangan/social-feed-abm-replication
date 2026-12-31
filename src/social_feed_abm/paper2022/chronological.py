"""Fast story counts for the best-reading model under the chronological feed.

Calibration needs many chronological runs and only their story tweets.  Under
this feed the story spreads independently of beliefs, belief purity and
retweet counts, so ``best_reading.simulate_feed`` can be reduced without
changing its probability law:

* only agents that come online act, so only they are shuffled;
* a view matters only if a neighbour's latest post is a story tweet, and
  (unless views can end in deny) only if a reshare succeeds, so the feed is
  ordered only then.  With a posting probability below 1, an agent that did
  not post this step is renewed by any retweet, so its view also needs the
  feed's length;
* a feed is ordered by timestep with random ties, so the places of story
  tweets follow from the group sizes alone.

Runs are equal in distribution to ``simulate_feed``, not draw for draw; the
tests compare the two.  Sets of agents are integers used as bit masks.
Networks come from a fixed, seeded bank, because building one costs more than
a run.  When the chronological feed draws on the whole network
(``feed_pool``), every agent's sources are all other agents.  Readings outside the reduction are refused.
"""

from __future__ import annotations

import random
from functools import lru_cache
from typing import List, Tuple

from .best_reading import (
    WHOLE_NETWORK_FEEDS,
    BestReadingCase,
    Readings,
    SimulationSettings,
    _clipped_normal,
    build_network,
    clipped_normal_mean,
    derive_seed,
    initial_sharer_count,
    phi_denominator,
    probability_spreads,
)


NETWORK_BANK_SIZE = 200
_SUSCEPTIBLE, _BELIEVE, _DENY, _CURED = range(4)

# (case, settings, readings, base seed, network bank seed, first run, number of runs)
ChronologicalTask = Tuple[BestReadingCase, SimulationSettings, Readings, int, int, int, int]


def check_supported(readings: Readings) -> None:
    """Refuse readings whose chronological spread the reduction does not cover."""

    problems = []
    if readings.feed_unit != "neighbour_latest_post":
        problems.append("feed_unit must be neighbour_latest_post")
    if readings.post_probability < 1.0 and readings.exposure_rule != "retweet_only":
        problems.append("post_probability below 1 needs exposure_rule retweet_only")
    if readings.verified_proportion > 0.0:
        problems.append("verified users must be off")
    if readings.reshare_unit == "per_view" and readings.exposure_rule != "retweet_only":
        problems.append("per_view needs exposure_rule retweet_only")
    if problems:
        raise ValueError("fast chronological runs: %s" % "; ".join(problems))


def _count(mask: int) -> int:
    return bin(mask).count("1")


@lru_cache(maxsize=None)
def network_masks(
    settings: SimulationSettings, network: str, bank_seed: int, index: int
) -> Tuple[int, ...]:
    """Feed sources of every agent in one network of the bank, as bit masks."""

    rng = random.Random(derive_seed(bank_seed, "network_bank", index))
    sources, _ = build_network(settings, Readings(network=network), rng)
    return tuple(sum(1 << source for source in agent_sources) for agent_sources in sources)


@lru_cache(maxsize=None)
def whole_network_masks(n_agents: int) -> Tuple[int, ...]:
    """Feed sources when feeds draw on every other agent, as bit masks."""

    everyone = (1 << n_agents) - 1
    return tuple(everyone ^ (1 << agent) for agent in range(n_agents))


def chronological_sources(
    settings: SimulationSettings, readings: Readings, bank_seed: int, index: int
) -> Tuple[int, ...]:
    """Chronological feed sources of every agent under ``readings.feed_pool``."""

    if "chronological" in WHOLE_NETWORK_FEEDS[readings.feed_pool]:
        return whole_network_masks(settings.n_agents)
    return network_masks(settings, readings.network, bank_seed, index)


def story_places(
    posted: List[int],
    sources: int,
    stories: int,
    newest: int,
    oldest: int,
    n_posts: int,
    rng: random.Random,
) -> Tuple[int, List[int]]:
    """Length of one chronological feed and the places its story tweets take.

    ``posted[t]`` holds the agents whose latest post was made at timestep t.
    The feed is newest first with ties in random order, cut at ``n_posts``.
    """

    length = 0
    places = []  # type: List[int]
    for timestep in range(newest, oldest - 1, -1):
        group = posted[timestep] & sources
        if not group:
            continue
        size = _count(group)
        told = group & stories
        if told:
            places.extend(length + offset for offset in rng.sample(range(size), _count(told)))
        length += size
        if length >= n_posts:
            break
    return min(length, n_posts), sorted(place for place in places if place < n_posts)


def story_tweet_counts(
    case: BestReadingCase,
    settings: SimulationSettings,
    readings: Readings,
    neighbours: Tuple[int, ...],
    rng: random.Random,
) -> List[int]:
    """Story tweets per timestep of one chronological run, seed step first."""

    n_agents = settings.n_agents
    draw = rng.random
    online_sd, reshare_sd, reject_sd = probability_spreads(case, readings)

    def probabilities(average: float, sd: float) -> List[float]:
        if readings.probability_draw == "per_decision":
            return [clipped_normal_mean(average, sd)] * n_agents
        return [_clipped_normal(average, sd, rng) for _ in range(n_agents)]

    p_online = probabilities(case.p_online, online_sd)
    p_reshare = probabilities(case.p_reshare, reshare_sd)
    p_reject = probabilities(case.p_reject, reject_sd)

    per_view = readings.reshare_unit == "per_view"
    deny_unshared = readings.exposure_rule == "deny_unshared_story"
    deny_probability = readings.deny_probability
    attention = readings.reshare_attention
    once = readings.story_posting == "once"
    window = readings.feed_window
    post_probability = readings.post_probability
    always_post = post_probability >= 1.0

    state = [_SUSCEPTIBLE] * n_agents
    shared = [False] * n_agents
    latest = [-1] * n_agents  # timestep of each agent's latest post
    posted = [0] * case.timesteps  # agents whose latest post was made at each timestep
    stories = 0  # agents whose latest post is a story tweet
    seeds = rng.sample(range(n_agents), initial_sharer_count(case, settings, readings))
    for agent in seeds:
        state[agent] = _BELIEVE
        shared[agent] = True
        latest[agent] = 0
        stories |= 1 << agent
    posted[0] = stories
    counts = [len(seeds)]

    for timestep in range(1, case.timesteps):
        oldest = 0 if window is None else max(0, timestep - window + 1)
        recent = 0  # agents whose latest post a feed can show
        for earlier in range(oldest, timestep):
            recent |= posted[earlier]
        online = [agent for agent, chance in enumerate(p_online) if draw() < chance]
        rng.shuffle(online)
        story = 0
        for agent in online:
            bit = 1 << agent
            # Figure 1: an online agent tweets (with the posting probability);
            # without a tweet its latest post stays as it was.
            fresh = always_post or draw() < post_probability
            if fresh:
                if latest[agent] >= 0:
                    posted[latest[agent]] ^= bit
                latest[agent] = timestep
                posted[timestep] |= bit
                recent |= bit
                if state[agent] == _BELIEVE:
                    if once and shared[agent]:
                        stories &= ~bit
                    else:
                        story += 1
                        stories |= bit
                        shared[agent] = True
                else:
                    stories &= ~bit  # an ordinary tweet is now this agent's latest post

            if state[agent] == _BELIEVE:
                if draw() < p_reject[agent]:
                    state[agent] = _CURED
                continue
            if state[agent] != _SUSCEPTIBLE:
                continue
            visible = stories & neighbours[agent]
            if fresh and not visible:
                continue  # ordinary retweets would change nothing

            # Draw the rare successes first; without one, the view changes nothing.
            reshares = []  # type: List[bool]
            chance = attention * p_reshare[agent]
            if per_view:
                if draw() >= p_reshare[agent]:
                    continue
            elif not deny_unshared:
                reshares = [draw() < chance for _ in range(_count(visible))]
                if fresh and not any(reshares):
                    continue
            n_posts = max(0, int(round(rng.gauss(settings.posts_seen_mean, settings.posts_seen_sd))))
            if n_posts == 0:
                continue
            if visible & recent:
                length, places = story_places(
                    posted, neighbours[agent], visible, timestep, oldest, n_posts, rng
                )
            else:  # no story tweet in reach: only the feed's length matters
                length, places = min(n_posts, _count(recent & neighbours[agent])), []
            if not fresh:
                # Any retweet, story or ordinary, is now this agent's latest post.
                if per_view:
                    renewed = length > 0
                elif any(reshares[: len(places)]):
                    renewed = True
                else:
                    ordinary = length - len(places)
                    renewed = ordinary > 0 and draw() >= (1.0 - chance) ** ordinary
                if renewed:
                    if latest[agent] >= 0:
                        posted[latest[agent]] ^= bit
                    latest[agent] = timestep
                    posted[timestep] |= bit
                    recent |= bit
            if not places:
                continue

            if per_view:  # one viewed tweet gets the single reshare decision
                if rng.randrange(length) in places:
                    story += 1
                    stories |= bit
                    shared[agent] = True
                    state[agent] = _BELIEVE
                continue

            last_story = -1  # place of the story retweet that is still the latest post
            for index, place in enumerate(places):
                if deny_unshared:
                    if attention < 1.0 and draw() >= attention:
                        continue
                    reshare = draw() < p_reshare[agent]
                else:
                    reshare = reshares[index]
                if reshare:
                    if once and shared[agent]:
                        last_story = -1  # a repeat counts as an ordinary retweet
                    else:
                        story += 1
                        shared[agent] = True
                        last_story = place
                    state[agent] = _BELIEVE
                elif (
                    deny_unshared
                    and state[agent] == _SUSCEPTIBLE
                    and (deny_probability >= 1.0 or draw() < deny_probability)
                ):
                    state[agent] = _DENY
                    break  # deniers never retweet the story
            if last_story >= 0:
                # An ordinary retweet further down the feed would replace the story
                # as this agent's latest post.
                later = length - 1 - last_story - sum(1 for place in places if place > last_story)
                if draw() < (1.0 - attention * p_reshare[agent]) ** later:
                    stories |= bit
        counts.append(story)
    return counts


def chronological_runs(task: ChronologicalTask) -> List[List[float]]:
    """Process-pool entry point: Phi series of consecutive runs of one candidate."""

    case, settings, readings, base_seed, bank_seed, first_run, n_runs = task
    check_supported(readings)
    denominator = phi_denominator(settings, readings)
    series = []
    for run_index in range(first_run, first_run + n_runs):
        rng = random.Random(derive_seed(base_seed, case.case_name, run_index, "chronological"))
        neighbours = chronological_sources(
            settings, readings, bank_seed, rng.randrange(NETWORK_BANK_SIZE)
        )
        counts = story_tweet_counts(case, settings, readings, neighbours, rng)
        series.append([count / denominator for count in counts])
    return series
