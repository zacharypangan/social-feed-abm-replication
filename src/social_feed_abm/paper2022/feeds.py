"""Feed candidate selection and ranking for the isolated paper2022 model."""

from __future__ import annotations

import random
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

from .schema import FEED_ALGORITHMS, PaperAgent, PaperPost, WorldSnapshot


def normalize_feed_algorithm(algorithm: str) -> str:
    aliases = {
        "beliefs": "belief",
        "shared_beliefs": "belief",
        "shared-beliefs": "belief",
    }
    normalized = aliases.get(algorithm, algorithm)
    if normalized not in FEED_ALGORITHMS:
        raise ValueError("Unknown paper2022 feed algorithm: %s" % algorithm)
    return normalized


def complete_neighbor_post_pool(
    viewer: PaperAgent,
    world: WorldSnapshot,
    visible_before: Optional[int] = None,
) -> List[PaperPost]:
    """Return every visible post from every followee, without a history cap."""

    posts = []  # type: List[PaperPost]
    for followee_id in sorted(viewer.followees):
        followee = world.agents[followee_id]
        for post_id in followee.post_ids:
            post = world.posts[post_id]
            if visible_before is not None and post.timestamp >= visible_before:
                continue
            posts.append(post)
    return posts


def rank_posts(
    algorithm: str,
    posts: Sequence[PaperPost],
    viewer_belief: float,
    agents: Mapping[int, PaperAgent],
    popularity_rule: object,
    rng: random.Random,
) -> List[PaperPost]:
    """Rank posts using per-post engagement and each author's current state."""

    algorithm = normalize_feed_algorithm(algorithm)
    if algorithm == "chronological":
        return sorted(
            posts,
            key=lambda post: (post.timestamp, post.sequence, post.post_id),
            reverse=True,
        )
    if algorithm == "belief":
        return sorted(
            posts,
            key=lambda post: (
                abs(agents[post.author_id].belief - viewer_belief),
                -post.timestamp,
                post.post_id,
            ),
        )
    if algorithm == "popularity":
        popularity_scores = _popularity_scores(posts, agents, popularity_rule)
        return sorted(
            posts,
            key=lambda post: (
                popularity_scores[post.post_id],
                post.timestamp,
                post.sequence,
                post.post_id,
            ),
            reverse=True,
        )
    shuffled = list(posts)
    rng.shuffle(shuffled)
    return shuffled


def curate_feed(
    algorithm: str,
    viewer: PaperAgent,
    world: WorldSnapshot,
    post_count: int,
    popularity_rule: object,
    rng: random.Random,
    visible_before: Optional[int] = None,
) -> List[PaperPost]:
    if post_count < 0:
        raise ValueError("post_count must be non-negative")
    pool = complete_neighbor_post_pool(viewer, world, visible_before=visible_before)
    ranked = rank_posts(
        algorithm,
        pool,
        viewer.belief,
        world.agents,
        popularity_rule,
        rng,
    )
    return ranked[:post_count]


def current_author_beliefs(
    posts: Iterable[PaperPost],
    agents: Mapping[int, PaperAgent],
) -> Tuple[float, ...]:
    """Read live author beliefs; posts intentionally do not freeze belief values."""

    return tuple(agents[post.author_id].belief for post in posts)


def belief_purity(
    viewer_belief: float,
    posts: Sequence[PaperPost],
    agents: Mapping[int, PaperAgent],
) -> float:
    if not posts:
        return 0.0
    distances = [
        abs(viewer_belief - agents[post.author_id].belief) for post in posts
    ]
    return max(0.0, min(1.0, 1.0 - (sum(distances) / len(distances))))


def _popularity_score(
    retweet_count: int,
    follower_count: int,
    rule: object,
) -> object:
    """Apply only an explicitly evidenced combination of the two paper inputs."""

    if isinstance(rule, str):
        rule_name = rule
        options = {}  # type: Mapping[str, object]
    elif isinstance(rule, Mapping):
        rule_name = str(rule.get("rule", rule.get("mode", "")))
        options = rule
    else:
        raise TypeError("popularity_score_combination must be a string or mapping")

    if rule_name in (
        "lexicographic_retweets_followers",
        "lexicographic_retweets_then_followers",
        "retweets_then_followers",
    ):
        return (retweet_count, follower_count)
    if rule_name in ("sum", "unweighted_sum"):
        return float(retweet_count + follower_count)
    if rule_name == "product":
        return float(retweet_count * follower_count)
    if rule_name in ("weighted_sum", "linear"):
        retweet_weight = float(options.get("retweet_weight", 1.0))
        follower_weight = float(options.get("follower_weight", 1.0))
        return (retweet_weight * retweet_count) + (follower_weight * follower_count)
    raise ValueError(
        "Unsupported popularity_score_combination rule: %s" % rule_name
    )


def _popularity_scores(
    posts: Sequence[PaperPost],
    agents: Mapping[int, PaperAgent],
    rule: object,
) -> Mapping[str, object]:
    """Return one auditable score per post for the configured mechanism.

    The normalized weighted-sum alternative uses maxima from the current
    candidate pool. This keeps retweet and follower inputs on comparable
    scales without importing a hidden population-level normalization.
    """

    if isinstance(rule, str):
        rule_name = rule
        options = {}  # type: Mapping[str, object]
    elif isinstance(rule, Mapping):
        rule_name = str(rule.get("rule", rule.get("mode", "")))
        options = rule
    else:
        raise TypeError("popularity_score_combination must be a string or mapping")

    if rule_name not in (
        "normalized_weighted_sum",
        "normalized-weighted-sum",
        "minmax_weighted_sum",
    ):
        return {
            post.post_id: _popularity_score(
                post.retweet_count,
                len(agents[post.author_id].followers),
                rule,
            )
            for post in posts
        }

    retweet_weight = float(options.get("retweet_weight", 0.5))
    follower_weight = float(options.get("follower_weight", 0.5))
    if (
        retweet_weight < 0.0
        or follower_weight < 0.0
        or retweet_weight + follower_weight <= 0.0
    ):
        raise ValueError(
            "normalized popularity weights must be non-negative and not both zero"
        )
    weight_total = retweet_weight + follower_weight
    retweet_weight /= weight_total
    follower_weight /= weight_total
    max_retweets = max((post.retweet_count for post in posts), default=0)
    max_followers = max(
        (len(agents[post.author_id].followers) for post in posts),
        default=0,
    )
    return {
        post.post_id: (
            retweet_weight
            * (post.retweet_count / max_retweets if max_retweets else 0.0)
            + follower_weight
            * (
                len(agents[post.author_id].followers) / max_followers
                if max_followers
                else 0.0
            )
        )
        for post in posts
    }
