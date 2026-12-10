from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.data import (  # noqa: E402
    ProxyDatasetArtifact as DataProxyDatasetArtifact,
)
from social_feed_abm.paper2022.proxy.schema import (  # noqa: E402
    CANONICAL_PROXY_ASSUMPTIONS,
    CompatibilityParticle,
    FrozenProxyEstimate,
    IdentifiabilityReport,
    PROXY_CLAIM_CLASSES,
    PROXY_EVIDENCE_MODES,
    Proxy2022Config,
    ProxyDatasetArtifact,
    ProxyEvidence,
    ProxySplitManifest,
)
from social_feed_abm.paper2022.schema import EVIDENCE_STATUSES  # noqa: E402


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Paper2022ProxySchemaTests(unittest.TestCase):
    def test_proxy_vocabulary_is_separate_from_strict_ledger_vocabulary(self):
        self.assertEqual(
            PROXY_EVIDENCE_MODES,
            ("repository_only", "paper_target_conditioned"),
        )
        self.assertEqual(
            PROXY_CLAIM_CLASSES,
            ("proxy_exploration", "target_conditioned_reconstruction"),
        )
        self.assertNotIn("proxy_estimated", EVIDENCE_STATUSES)
        self.assertEqual(
            EVIDENCE_STATUSES,
            (
                "paper_reported",
                "derived",
                "author_confirmed",
                "assumed",
                "unresolved",
            ),
        )

    def test_canonical_config_parses_and_preserves_data_preparation_blocks(self):
        raw = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text(
                encoding="utf-8"
            )
        )
        config = Proxy2022Config.from_dict(raw)
        serialized = config.to_dict()

        self.assertEqual(config.evidence_mode, "repository_only")
        self.assertEqual(config.claim_class, "proxy_exploration")
        self.assertEqual(config.root_seed, 2022)
        self.assertEqual(config.stage1.design_size, 256)
        self.assertEqual(config.stage1.runs_per_configuration, 3)
        self.assertEqual(config.stage1.retain_fraction, 0.10)
        self.assertEqual(config.smc.particles, 256)
        self.assertEqual(config.smc.tolerance_populations, 4)
        self.assertEqual(config.smc.runs_per_particle, 5)
        self.assertEqual(config.identifiability.interval_mass, 0.90)
        self.assertEqual(
            config.identifiability.max_prior_width_fraction, 0.60
        )
        self.assertEqual(
            config.identifiability.bound_margin_fraction, 0.025
        )
        self.assertTrue(
            config.identifiability.require_synthetic_recovery
        )
        self.assertEqual(config.predictive.run_sets, 50)
        self.assertEqual(config.sensitivity.posterior_draws, 100)
        self.assertEqual(config.sensitivity.paired_worlds_per_draw, 5)
        self.assertEqual(
            config.sensitivity.feeds,
            ("chronological", "popularity", "belief", "random"),
        )
        self.assertEqual(config.fit_fraction, 0.75)
        self.assertEqual(config.time_bin_minutes, 60)
        self.assertEqual(config.bootstrap_repetitions, 2000)
        self.assertEqual(config.bootstrap_confidence, 0.95)
        for assumption in CANONICAL_PROXY_ASSUMPTIONS:
            self.assertIn(assumption, serialized["assumptions"])
        for block in (
            "source_data",
            "paper_fixed_values",
            "split",
            "preprocessing",
            "snapshot_checks",
            "target_conditioned_evidence",
            "target_evidence_records",
            "parameter_specs",
            "belief_proxy",
        ):
            self.assertEqual(serialized[block], raw[block])

    def test_evidence_mode_determines_only_legal_claim_class(self):
        with self.assertRaises(ValueError):
            Proxy2022Config.from_dict(
                {
                    "evidence_mode": "repository_only",
                    "claim_class": "target_conditioned_reconstruction",
                }
            )
        conditioned = Proxy2022Config.from_dict(
            {"evidence_mode": "paper_target_conditioned"}
        )
        self.assertEqual(
            conditioned.claim_class, "target_conditioned_reconstruction"
        )

    def test_repository_mode_restricts_target_mechanisms(self):
        with self.assertRaises(ValueError):
            Proxy2022Config.from_dict(
                {
                    "evidence_mode": "repository_only",
                    "target_mechanisms": ["initial_belief_distribution"],
                }
            )
        conditioned = Proxy2022Config.from_dict(
            {
                "evidence_mode": "paper_target_conditioned",
                "target_mechanisms": [
                    "initial_belief_distribution",
                    "popularity_combination",
                ],
            }
        )
        self.assertEqual(
            conditioned.target_mechanisms,
            (
                "initial_belief_distribution",
                "popularity_combination",
            ),
        )

    def test_ranges_and_exact_mechanism_vocabularies_fail_closed(self):
        invalid = (
            {"stage1": {"retain_fraction": 0.0}},
            {"identifiability": {"bound_margin_fraction": 0.5}},
            {"fit_fraction": 1.0},
            {"time_bin_minutes": 0},
            {"mechanisms": {"scheduler_order": ["randomized"]}},
            {"sensitivity": {"feed_algorithms": ["chronological"]}},
        )
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(
                (TypeError, ValueError)
            ):
                Proxy2022Config.from_dict(raw)

    def test_proxy_evidence_requires_proxy_provenance_and_valid_hashes(self):
        evidence = ProxyEvidence(
            evidence_id="repository_shape",
            value=0.25,
            source="privacy-safe repository summary",
            lineage_id="lineage_001",
            estimator="hourly_shape_summary",
            uncertainty={"lower": 0.2, "upper": 0.3, "confidence": 0.95},
            input_hashes={"summary": _digest("summary")},
            seeds={"summary": 7},
        )
        self.assertEqual(
            ProxyEvidence.from_dict(evidence.to_dict()).to_dict(),
            evidence.to_dict(),
        )
        with self.assertRaises(ValueError):
            ProxyEvidence(
                evidence_id="bad",
                value=1.0,
                source="test",
                provenance="derived",
            )
        with self.assertRaises(ValueError):
            ProxyEvidence(
                evidence_id="bad_hash",
                value=1.0,
                source="test",
                input_hashes={"summary": "not-a-hash"},
            )

    def test_split_manifest_accepts_privacy_safe_data_wire_shape(self):
        payload = {
            "schema_version": "paper2022-proxy-split-v1",
            "track": "paper_proxy",
            "artifact_kind": "proxy_split_manifest",
            "source_lineage_id": "snapshot_001",
            "hash_algorithm": "sha256",
            "salt": "paper2022-proxy-split-v1",
            "split_definitions": {
                "main_case_fit": {"role": "calibration"},
                "temporal_forecast": {"role": "evaluation"},
            },
            "split_memberships": {
                "main_case_fit": {
                    "cases": [
                        {
                            "cascade_id": "cascade_000001",
                            "event_ids": ["event_000001"],
                        }
                    ]
                },
                "temporal_forecast": {
                    "cases": [
                        {
                            "cascade_id": "cascade_000001",
                            "event_ids": ["event_000002"],
                        }
                    ]
                },
            },
            "split_membership_hashes": {
                "main_case_fit": _digest("fit"),
                "temporal_forecast": _digest("forecast"),
            },
            "source_input_checksums": {"tree": _digest("tree")},
            "target_evidence": [
                {
                    "evidence_id": "holdout_target",
                    "lineage_id": "target_lineage",
                    "content_hash": _digest("target"),
                    "usage_role": "evaluation",
                    "split_name": "temporal_forecast",
                }
            ],
            "disjointness_audit": {"passed": True},
            "generated_counts": {
                "main_case_fit": {"cascade_count": 1, "event_count": 1},
                "temporal_forecast": {
                    "cascade_count": 1,
                    "event_count": 1,
                },
            },
        }
        manifest = ProxySplitManifest.from_dict(payload)
        self.assertEqual(manifest.track, "paper_proxy")
        self.assertEqual(len(manifest.manifest_content_hash), 64)
        self.assertEqual(
            ProxySplitManifest.from_dict(manifest.to_dict()).split_id,
            manifest.split_id,
        )
        broken = copy.deepcopy(payload)
        broken["disjointness_audit"]["passed"] = False
        with self.assertRaises(ValueError):
            ProxySplitManifest.from_dict(broken)

    def test_particle_identifiability_and_frozen_estimate_are_serializable(self):
        particle = CompatibilityParticle(
            parameters={"p_online_mean": 0.2, "scale": 2.0},
            weight=0.4,
            distance=0.1,
            population=2,
            particle_id="particle_001",
            seed=3,
        )
        self.assertEqual(
            CompatibilityParticle.from_dict(particle.to_dict()),
            particle,
        )
        report = IdentifiabilityReport(
            overall_status="non_identifiable",
            parameters={
                "belief_scale": {
                    "status": "non_identifiable",
                    "reason": "posterior interval remains prior-wide",
                }
            },
            reasons=("posterior interval remains prior-wide",),
        )
        self.assertEqual(
            IdentifiabilityReport.from_dict(report.to_dict()).to_dict(),
            report.to_dict(),
        )
        frozen = FrozenProxyEstimate(
            parameter_values={"p_online_mean": 0.2},
            intervals_90={"p_online_mean": (0.1, 0.3)},
            evidence_mode="repository_only",
            claim_class="proxy_exploration",
            lineage={"lineage_id": "estimate_001"},
            source_hashes=(_digest("source"),),
        )
        self.assertEqual(
            FrozenProxyEstimate.from_dict(frozen.to_dict()).to_dict(),
            frozen.to_dict(),
        )

    def test_schema_reexports_the_single_data_artifact_type(self):
        self.assertIs(ProxyDatasetArtifact, DataProxyDatasetArtifact)


if __name__ == "__main__":
    unittest.main()
