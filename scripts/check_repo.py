"""Check that the research template repository has its expected structure."""

from __future__ import annotations

from pathlib import Path


REQUIRED_PATHS = [
    "AGENTS.md",
    "README.md",
    "pyproject.toml",
    ".env.example",
    ".agent/PROJECT_BRIEF.md",
    ".agent/TASK_LOG.md",
    "configs/phase1_acl2017_cases.json",
    "configs/paper2022_strict.json",
    "configs/paper2022_proxy.json",
    "configs/paper2022_best_reading.json",
    "configs",
    "data",
    "data/README.md",
    "docs/GETTING_STARTED.md",
    "docs/PROJECT_SETUP_CHECKLIST.md",
    "docs/REPRODUCIBILITY.md",
    "docs/AGENTIC_CODING_GUIDE.md",
    "experiments",
    "experiments/paper2022/ACQUISITION_NOTES.md",
    "experiments/paper2022/fidelity_ledger.json",
    "experiments/paper2022/best_reading_evidence.json",
    "notebooks",
    "outputs",
    "scripts/check_repo.py",
    "scripts/prepare_paper2022_observed.py",
    "scripts/prepare_paper2022_proxy_data.py",
    "scripts/estimate_paper2022_proxy_parameters.py",
    "scripts/evaluate_paper2022_proxy_holdout.py",
    "scripts/run_paper2022_proxy_sensitivity.py",
    "scripts/run_paper2022_recalibration.py",
    "scripts/run_paper2022_replication.py",
    "scripts/run_paper2022_best_reading.py",
    "scripts/new_experiment.py",
    "src/__init__.py",
    "src/social_feed_abm/paper2022/__init__.py",
    "src/social_feed_abm/paper2022/best_reading.py",
    "src/social_feed_abm/paper2022/calibration.py",
    "src/social_feed_abm/paper2022/empirical.py",
    "src/social_feed_abm/paper2022/model.py",
    "src/social_feed_abm/paper2022/observed_acl2017.py",
    "src/social_feed_abm/paper2022/recalibration_workflow.py",
    "src/social_feed_abm/paper2022/proxy/__init__.py",
    "src/social_feed_abm/paper2022/proxy/cli.py",
    "src/social_feed_abm/paper2022/proxy/data.py",
    "src/social_feed_abm/paper2022/proxy/follower.py",
    "src/social_feed_abm/paper2022/proxy/inference.py",
    "src/social_feed_abm/paper2022/proxy/io.py",
    "src/social_feed_abm/paper2022/proxy/schema.py",
    "src/social_feed_abm/paper2022/proxy/simulator.py",
    "tests/test_template_placeholder.py",
    "tests/test_paper2022_best_reading.py",
    "tests/test_paper2022_experiment.py",
    "tests/test_paper2022_calibration.py",
    "tests/test_paper2022_empirical.py",
    "tests/test_paper2022_model.py",
    "tests/test_paper2022_observed.py",
    "tests/test_paper2022_observed_pipeline.py",
    "tests/test_paper2022_recalibration_workflow.py",
    "tests/test_paper2022_proxy_data.py",
    "tests/test_paper2022_proxy_cli.py",
    "tests/test_paper2022_proxy_follower.py",
    "tests/test_paper2022_proxy_golden.py",
    "tests/test_paper2022_proxy_inference.py",
    "tests/test_paper2022_proxy_io.py",
    "tests/test_paper2022_proxy_schema.py",
    "tests/test_paper2022_proxy_simulator.py",
]


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    missing = [path for path in REQUIRED_PATHS if not (repo_root / path).exists()]

    if missing:
        print("Missing required template paths:")
        for path in missing:
            print(f"- {path}")
        return 1

    print("Template structure check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
