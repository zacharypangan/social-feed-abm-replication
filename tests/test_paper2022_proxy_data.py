from __future__ import annotations

import csv
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.acl2017 import (  # noqa: E402
    PropagationEdge,
    TreeNode,
    parse_tree_file,
)
from social_feed_abm.paper2022.proxy.data import (  # noqa: E402
    CONDITIONAL_HOLDOUT,
    CONDITIONAL_HOLDOUT_ROLE,
    DISTRIBUTION_SHIFT,
    MAIN_CASE_FALSE_ROLE,
    MAIN_CASE_FIT,
    MAIN_CASE_NON_FALSE_ROLE,
    POPULATION_PRIOR_TRAIN,
    TEMPORAL_FORECAST,
    ProxyDatasetArtifact,
    TargetEvidenceReference,
    build_proxy_split_manifest,
    prepare_acl_cascade,
    prepare_proxy_dataset,
    summarize_fakenewsnet_aggregate_priors,
)


def _node(user: str, tweet: str, delay: float) -> TreeNode:
    return TreeNode(user_id=user, tweet_id=tweet, delay_minutes=delay)


def _edge(parent: TreeNode, child: TreeNode) -> PropagationEdge:
    return PropagationEdge(parent=parent, child=child)


def _synthetic_ambiguous_edges() -> tuple[PropagationEdge, ...]:
    root = _node("ROOT", "ROOT", 0.0)
    source = _node("raw_source_user", "raw_source_tweet", 0.0)
    early = _node("raw_user_early", "raw_tweet_early", 5.0)
    parent_first = _node("raw_user_first", "raw_tweet_first", 15.0)
    parent_second = _node("raw_user_second", "raw_tweet_second", 15.0)
    future_parent = _node("raw_user_future", "raw_tweet_future", 30.0)
    shared_child = _node("raw_user_child", "raw_tweet_child", 20.0)
    negative = _node("raw_user_negative", "raw_tweet_negative", -5.0)
    orphaned = _node("raw_user_orphaned", "raw_tweet_orphaned", 10.0)
    return (
        _edge(root, source),
        _edge(root, source),
        _edge(source, early),
        _edge(source, parent_first),
        _edge(source, parent_second),
        _edge(source, future_parent),
        _edge(early, shared_child),
        _edge(parent_first, shared_child),
        _edge(parent_second, shared_child),
        _edge(future_parent, shared_child),
        _edge(source, negative),
        _edge(negative, orphaned),
    )


def _timeline_cascade(
    *,
    cascade_id: str,
    fit_delay: float,
    forecast_delay: float,
    outside_delay: float,
) -> object:
    root = _node("ROOT", "ROOT", 0.0)
    source = _node("private_source", "private_source_tweet", 0.0)
    return prepare_acl_cascade(
        (
            _edge(root, source),
            _edge(source, _node("private_fit", "private_fit_tweet", fit_delay)),
            _edge(
                source,
                _node(
                    "private_forecast",
                    "private_forecast_tweet",
                    forecast_delay,
                ),
            ),
            _edge(
                source,
                _node("private_outside", "private_outside_tweet", outside_delay),
            ),
        ),
        cascade_id=cascade_id,
        horizon_hours=4,
    )


class Paper2022ProxyCascadeTests(unittest.TestCase):
    def test_exact_child_dedup_parent_rule_negative_policy_and_privacy(self):
        prepared = prepare_acl_cascade(
            _synthetic_ambiguous_edges(),
            horizon_hours=1,
        )

        self.assertEqual(len(prepared.events), 7)
        self.assertEqual(prepared.accounting["input_edge_row_count"], 12)
        self.assertEqual(prepared.accounting["exact_child_group_count"], 8)
        self.assertEqual(prepared.accounting["duplicate_child_edge_row_count"], 4)
        self.assertEqual(prepared.accounting["source_edge_row_count"], 2)
        self.assertEqual(prepared.accounting["counted_source_event_count"], 1)
        self.assertEqual(prepared.accounting["negative_delay_exact_child_count"], 1)
        self.assertEqual(
            prepared.accounting["in_horizon_distinct_participant_count"],
            7,
        )
        self.assertEqual(len(prepared.excluded_negative_delay_events), 1)

        ambiguous = next(
            event
            for event in prepared.events
            if len(event.candidate_parents) == 4
        )
        self.assertEqual(ambiguous.distinct_valid_parent_count, 3)
        self.assertTrue(ambiguous.parent_ambiguous)
        valid = [
            candidate
            for candidate in ambiguous.candidate_parents
            if candidate.is_valid
        ]
        self.assertEqual(len(valid), 3)
        self.assertEqual(ambiguous.canonical_parent_event_id, valid[1].parent_event_id)
        self.assertEqual(valid[1].parent_delay_minutes, 15.0)
        self.assertLess(valid[1].row_order, valid[2].row_order)
        invalid = [
            candidate
            for candidate in ambiguous.candidate_parents
            if not candidate.is_valid
        ]
        self.assertEqual(invalid[0].rejection_reason, "parent_after_child")

        self.assertTrue(prepared.time_shift_sensitivity.applied)
        self.assertEqual(prepared.time_shift_sensitivity.shift_minutes, 5.0)
        self.assertEqual(prepared.time_shift_sensitivity.event_count, 8)
        self.assertEqual(prepared.summary["depth"]["maximum"], 2)
        self.assertEqual(prepared.summary["width"]["maximum"], 4)
        self.assertEqual(
            prepared.summary["root_subtrees"]["sizes_descending"],
            [2, 1, 1, 1],
        )
        self.assertEqual(
            prepared.summary["generation_time_minutes"]["count"],
            5,
        )
        self.assertEqual(prepared.summary["hourly"][0]["event_count"], 7)
        self.assertEqual(prepared.summary["hourly"][0]["cumulative_event_count"], 7)
        self.assertAlmostEqual(
            prepared.summary["hourly"][0]["normalized_event_count"],
            1.0,
        )

        serialized = json.dumps(prepared.to_dict(), sort_keys=True)
        for raw_value in (
            "raw_source_user",
            "raw_source_tweet",
            "raw_user_child",
            "raw_tweet_child",
        ):
            self.assertNotIn(raw_value, serialized)
        self.assertEqual(
            [event.event_id for event in prepared.events],
            [
                "event_000001",
                "event_000002",
                "event_000003",
                "event_000004",
                "event_000005",
                "event_000006",
                "event_000007",
            ],
        )


class Paper2022FakeNewsNetProxyTests(unittest.TestCase):
    def test_aggregate_priors_report_missing_duplicates_skew_and_no_overlap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.csv"
            second = root / "second.csv"
            _write_csv(
                first,
                [
                    {
                        "id": "article_private_1",
                        "news_url": "",
                        "title": "private title one",
                        "tweet_ids": "private_tweet_1\tprivate_tweet_1\tprivate_tweet_2",
                    },
                    {
                        "id": "article_private_2",
                        "news_url": "https://private.invalid",
                        "title": "private title two",
                        "tweet_ids": "",
                    },
                ],
            )
            _write_csv(
                second,
                [
                    {
                        "id": "article_private_3",
                        "news_url": "https://private.invalid/three",
                        "title": "private title three",
                        "tweet_ids": "private_tweet_2\tprivate_tweet_3",
                    }
                ],
            )

            result = summarize_fakenewsnet_aggregate_priors(
                {"source_fake": first, "source_real": second},
                comparison_tweet_ids_by_role={
                    "selected_case": {"private_nonoverlap"}
                },
            )

        self.assertEqual(result.totals["article_count"], 3)
        self.assertEqual(result.totals["tweet_id_occurrence_count"], 5)
        self.assertEqual(result.totals["unique_tweet_id_count"], 3)
        self.assertEqual(result.totals["repeated_tweet_id_occurrence_count"], 2)
        self.assertEqual(result.totals["zero_tweet_article_count"], 1)
        self.assertTrue(result.overlap_audit["all_comparisons_have_no_overlap"])
        first_group = next(
            group for group in result.groups if group["group"] == "source_fake"
        )
        self.assertEqual(first_group["within_article_duplicate_occurrence_count"], 1)
        self.assertEqual(first_group["missing_field_counts"]["article_url"], 1)
        self.assertEqual(first_group["tweet_count_distribution"]["maximum"], 3.0)
        serialized = json.dumps(result.to_dict(), sort_keys=True)
        for private_value in (
            "article_private_1",
            "private title one",
            "private_tweet_1",
            "https://private.invalid",
        ):
            self.assertNotIn(private_value, serialized)


class Paper2022ProxySplitTests(unittest.TestCase):
    def _manifest(self, *, reverse_inputs: bool = False):
        first = _timeline_cascade(
            cascade_id="cascade_000001",
            fit_delay=60.0,
            forecast_delay=200.0,
            outside_delay=250.0,
        )
        second = _timeline_cascade(
            cascade_id="cascade_000002",
            fit_delay=120.0,
            forecast_delay=190.0,
            outside_delay=300.0,
        )
        holdout = _timeline_cascade(
            cascade_id="cascade_000003",
            fit_delay=30.0,
            forecast_delay=90.0,
            outside_delay=150.0,
        )
        t15 = ["raw_train_a", "raw_train_b", "raw_main_a", "raw_main_b", "raw_holdout"]
        t16 = ["raw_shift_a", "raw_shift_b"]
        if reverse_inputs:
            t15.reverse()
            t16.reverse()
        return build_proxy_split_manifest(
            twitter15_source_keys=t15,
            eligible_twitter16_source_keys=t16,
            selected_twitter15_source_keys={
                MAIN_CASE_FALSE_ROLE: "raw_main_a",
                MAIN_CASE_NON_FALSE_ROLE: "raw_main_b",
                CONDITIONAL_HOLDOUT_ROLE: "raw_holdout",
            },
            prepared_selected_cascades={
                MAIN_CASE_FALSE_ROLE: first,
                MAIN_CASE_NON_FALSE_ROLE: second,
                CONDITIONAL_HOLDOUT_ROLE: holdout,
            },
            main_case_horizons_hours={
                MAIN_CASE_FALSE_ROLE: 4,
                MAIN_CASE_NON_FALSE_ROLE: 4,
            },
            source_input_checksums={"synthetic_snapshot": "1" * 64},
            target_evidence=(
                TargetEvidenceReference(
                    evidence_id="fit_table",
                    lineage_id="paper_table_4",
                    content_hash="a" * 64,
                    usage_role="calibration",
                    split_name=MAIN_CASE_FIT,
                ),
                TargetEvidenceReference(
                    evidence_id="heldout_table",
                    lineage_id="paper_table_7",
                    content_hash="b" * 64,
                    usage_role="evaluation",
                    split_name=CONDITIONAL_HOLDOUT,
                ),
            ),
            source_lineage_id="synthetic_fixture",
        )

    def test_fixed_assignments_hashes_disjointness_and_privacy(self):
        manifest = self._manifest()
        replay = self._manifest(reverse_inputs=True)

        self.assertEqual(manifest.to_dict(), replay.to_dict())
        self.assertEqual(
            manifest.generated_counts[POPULATION_PRIOR_TRAIN]["cascade_count"],
            2,
        )
        self.assertEqual(
            manifest.generated_counts[DISTRIBUTION_SHIFT]["cascade_count"],
            2,
        )
        self.assertEqual(
            manifest.generated_counts[MAIN_CASE_FIT]["event_count"],
            4,
        )
        self.assertEqual(
            manifest.generated_counts[TEMPORAL_FORECAST]["event_count"],
            2,
        )
        self.assertEqual(
            manifest.generated_counts[CONDITIONAL_HOLDOUT]["cascade_count"],
            1,
        )
        self.assertTrue(manifest.disjointness_audit["passed"])
        self.assertEqual(len(manifest.split_membership_hashes), 5)
        self.assertRegex(manifest.manifest_content_hash, r"^[0-9a-f]{64}$")

        payload = manifest.to_dict()
        for split_payload in payload["split_memberships"].values():
            serialized_split = json.dumps(split_payload)
            for raw_value in (
                "raw_train_a",
                "raw_main_a",
                "raw_holdout",
                "raw_shift_a",
            ):
                self.assertNotIn(raw_value, serialized_split)
        all_local_cascade_ids = re.findall(
            r"cascade_[0-9]{6}",
            json.dumps(payload["split_memberships"]),
        )
        self.assertTrue(all_local_cascade_ids)

    def test_target_lineage_or_content_leakage_is_rejected(self):
        common = {
            "twitter15_source_keys": ["a", "b", "c"],
            "eligible_twitter16_source_keys": ["d"],
            "selected_twitter15_source_keys": {
                MAIN_CASE_FALSE_ROLE: "a",
                MAIN_CASE_NON_FALSE_ROLE: "b",
                CONDITIONAL_HOLDOUT_ROLE: "c",
            },
            "prepared_selected_cascades": {
                MAIN_CASE_FALSE_ROLE: _timeline_cascade(
                    cascade_id="cascade_000001",
                    fit_delay=60,
                    forecast_delay=200,
                    outside_delay=250,
                ),
                MAIN_CASE_NON_FALSE_ROLE: _timeline_cascade(
                    cascade_id="cascade_000002",
                    fit_delay=60,
                    forecast_delay=200,
                    outside_delay=250,
                ),
                CONDITIONAL_HOLDOUT_ROLE: _timeline_cascade(
                    cascade_id="cascade_000003",
                    fit_delay=60,
                    forecast_delay=200,
                    outside_delay=250,
                ),
            },
            "main_case_horizons_hours": {
                MAIN_CASE_FALSE_ROLE: 4,
                MAIN_CASE_NON_FALSE_ROLE: 4,
            },
            "source_input_checksums": {"fixture": "f" * 64},
            "source_lineage_id": "synthetic_fixture",
        }
        with self.assertRaisesRegex(ValueError, "lineage"):
            build_proxy_split_manifest(
                **common,
                target_evidence=(
                    TargetEvidenceReference(
                        "fit",
                        "same_lineage",
                        "a" * 64,
                        "calibration",
                        MAIN_CASE_FIT,
                    ),
                    TargetEvidenceReference(
                        "evaluation",
                        "same_lineage",
                        "b" * 64,
                        "evaluation",
                        CONDITIONAL_HOLDOUT,
                    ),
                ),
            )
        with self.assertRaisesRegex(ValueError, "content"):
            build_proxy_split_manifest(
                **common,
                target_evidence=(
                    TargetEvidenceReference(
                        "fit",
                        "fit_lineage",
                        "a" * 64,
                        "calibration",
                        MAIN_CASE_FIT,
                    ),
                    TargetEvidenceReference(
                        "evaluation",
                        "evaluation_lineage",
                        "a" * 64,
                        "evaluation",
                        CONDITIONAL_HOLDOUT,
                    ),
                ),
            )


class Paper2022ProxyRestrictedIntegrationTests(unittest.TestCase):
    RAW_ACL = REPO_ROOT / "data" / "rumor_detection_acl2017"
    RAW_FNN = REPO_ROOT / "data" / "FakeNewsNet dataset"

    @unittest.skipUnless(
        (RAW_ACL / "twitter15" / "tree").is_dir(),
        "restricted local ACL2017 snapshot is absent",
    )
    def test_selected_raw_counts_are_locked_after_exact_child_deduplication(self):
        config = json.loads(
            (REPO_ROOT / "configs" / "paper2022_proxy.json").read_text()
        )
        expected = {
            "false_tupac_hiding": (339, 333, 6, 35, 298),
            "nonrumor_justin_bieber_loving_himself": (
                3009,
                2990,
                19,
                729,
                2261,
            ),
            "false_helric_fredou": (294, 276, 18, None, 276),
        }
        for case_name, case in config["paper_fixed_values"]["cases"].items():
            edges = parse_tree_file(
                self.RAW_ACL
                / "twitter15"
                / "tree"
                / (str(case["story_id"]) + ".txt")
            )
            horizon = case["timesteps"] if case["role"] != "conditional_holdout" else None
            prepared = prepare_acl_cascade(edges, horizon_hours=horizon)
            (
                edge_count,
                distinct_count,
                duplicate_count,
                exclusions,
                participants,
            ) = expected[case_name]
            self.assertEqual(prepared.accounting["input_edge_row_count"], edge_count)
            self.assertEqual(
                prepared.accounting["exact_child_group_count"],
                distinct_count,
            )
            self.assertEqual(
                prepared.accounting["duplicate_child_edge_row_count"],
                duplicate_count,
            )
            self.assertEqual(prepared.accounting["counted_source_event_count"], 1)
            self.assertEqual(
                prepared.accounting["negative_delay_exact_child_count"],
                0,
            )
            self.assertEqual(
                prepared.accounting[
                    "in_horizon_distinct_participant_count"
                ],
                participants,
            )
            if exclusions is not None:
                self.assertEqual(
                    prepared.accounting["out_of_horizon_event_count"],
                    exclusions,
                )

    @unittest.skipUnless(
        (RAW_ACL / "twitter15" / "tree").is_dir()
        and (RAW_ACL / "twitter16" / "tree").is_dir()
        and (RAW_FNN / "politifact_fake.csv").is_file(),
        "restricted local ACL2017/FakeNewsNet snapshots are absent",
    )
    def test_complete_local_proxy_dataset_matches_snapshot_locks(self):
        config = json.loads(
            (REPO_ROOT / "configs" / "paper2022_proxy.json").read_text()
        )
        artifact = prepare_proxy_dataset(config)
        payload = artifact.to_dict()

        self.assertEqual(
            payload["acl_corpora"]["twitter15"]["cascade_count"],
            1490,
        )
        self.assertEqual(
            payload["acl_corpora"]["twitter16"]["cascade_count"],
            818,
        )
        self.assertEqual(
            payload["acl_corpora"]["twitter15"]["aggregate_accounting"][
                "edge_row_count"
            ],
            607289,
        )
        self.assertEqual(
            payload["acl_corpora"]["twitter16"]["aggregate_accounting"][
                "edge_row_count"
            ],
            352987,
        )
        self.assertEqual(
            payload["acl_corpora"]["twitter15"]["aggregate_accounting"][
                "distinct_child_count"
            ],
            599196,
        )
        self.assertEqual(
            payload["acl_corpora"]["twitter16"]["aggregate_accounting"][
                "distinct_child_count"
            ],
            347828,
        )
        self.assertEqual(
            payload["snapshot_validation"]["observed"][
                "negative_delay_exclusions"
            ],
            850,
        )
        self.assertEqual(
            payload["snapshot_validation"]["observed"][
                "selected_in_horizon_distinct_participant_counts"
            ],
            {
                "false_tupac_hiding": 298,
                "nonrumor_justin_bieber_loving_himself": 2261,
                "false_helric_fredou": 276,
            },
        )
        self.assertEqual(
            payload["fakenewsnet_aggregate_priors"]["totals"]["article_count"],
            23196,
        )
        self.assertEqual(
            payload["fakenewsnet_aggregate_priors"]["totals"][
                "tweet_id_occurrence_count"
            ],
            2063442,
        )
        self.assertTrue(
            payload["fakenewsnet_aggregate_priors"]["overlap_audit"][
                "all_comparisons_have_no_overlap"
            ]
        )
        split_counts = payload["split_manifest"]["generated_counts"]
        self.assertEqual(
            split_counts[POPULATION_PRIOR_TRAIN]["cascade_count"],
            1487,
        )
        self.assertEqual(split_counts[MAIN_CASE_FIT]["event_count"], 2395)
        self.assertEqual(split_counts[TEMPORAL_FORECAST]["event_count"], 164)
        self.assertEqual(
            split_counts[DISTRIBUTION_SHIFT]["cascade_count"],
            818,
        )
        self.assertEqual(
            split_counts[CONDITIONAL_HOLDOUT]["event_count"],
            276,
        )
        replay = ProxyDatasetArtifact.from_dict(payload)
        self.assertEqual(replay.to_dict(), payload)


def _write_csv(file_path: Path, rows: list[dict[str, str]]) -> None:
    with file_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("id", "news_url", "title", "tweet_ids"),
        )
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    unittest.main()
