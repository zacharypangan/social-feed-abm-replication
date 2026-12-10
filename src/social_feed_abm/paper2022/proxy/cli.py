"""Command-line orchestration and immutable records for the proxy track."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import platform
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .io import (
    ImmutableProxyRun,
    canonical_json_sha256,
    read_json_object,
    sha256_file,
)


EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2
REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEPENDENCIES = ("networkx", "numpy", "scipy", "scikit-learn", "matplotlib")


class ProxyArgumentParser(argparse.ArgumentParser):
    """Keep process code 2 reserved for evidence/workflow blockers."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "{0}: error: {1}\n".format(self.prog, message))


def prepare_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _base_parser("Prepare privacy-safe Paper-2022 proxy evidence.")
    return _run_cli(
        stage="prepare",
        parser=parser,
        argv=argv,
        operation=_prepare_operation,
    )


def estimate_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _base_parser("Estimate Paper-2022 proxy compatibility distributions.")
    parser.add_argument(
        "--dataset",
        required=True,
        type=Path,
        help="Finalized proxy_dataset.json from the preparation command",
    )
    return _run_cli(
        stage="estimate",
        parser=parser,
        argv=argv,
        operation=_estimate_operation,
    )


def evaluate_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _base_parser("Evaluate a frozen Paper-2022 proxy estimate.")
    parser.add_argument(
        "--estimate",
        required=True,
        type=Path,
        help="Frozen proxy estimate JSON",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Optional finalized dataset supplying declared holdout summaries",
    )
    return _run_cli(
        stage="evaluate",
        parser=parser,
        argv=argv,
        operation=_evaluate_operation,
    )


def sensitivity_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _base_parser("Run Paper-2022 proxy counterfactual sensitivity.")
    parser.add_argument(
        "--estimate",
        required=True,
        type=Path,
        help="Frozen proxy estimate JSON",
    )
    return _run_cli(
        stage="sensitivity",
        parser=parser,
        argv=argv,
        operation=_sensitivity_operation,
    )


def _base_parser(description: str) -> ProxyArgumentParser:
    parser = ProxyArgumentParser(description=description)
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="Dedicated paper_proxy JSON configuration",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Override reporting.output_root",
    )
    return parser


def _run_cli(
    *,
    stage: str,
    parser: ProxyArgumentParser,
    argv: Optional[Sequence[str]],
    operation: Any,
) -> int:
    args = parser.parse_args(argv)
    try:
        config_path = _resolve_input(args.config)
        raw_config = read_json_object(config_path)
        config = _parse_proxy_config(raw_config)
    except Exception as error:
        print("Paper-2022 proxy config error: {0}".format(error), file=sys.stderr)
        return EXIT_ERROR

    config_hash = canonical_json_sha256(raw_config)
    output_root = _output_root(args.output_root, raw_config)
    try:
        run = ImmutableProxyRun.begin(output_root, stage, config_hash)
    except Exception as error:
        print("Could not create proxy run workspace: {0}".format(error), file=sys.stderr)
        return EXIT_ERROR

    command = [sys.executable, str(Path(sys.argv[0]).resolve())]
    command.extend(sys.argv[1:] if argv is None else [str(value) for value in argv])
    created_at = datetime.now(timezone.utc).isoformat()
    inputs = _input_paths(args)
    exit_code = EXIT_ERROR
    result_payload: Optional[Mapping[str, Any]] = None
    error_payload: Optional[Mapping[str, Any]] = None
    blocker_payload: Optional[Mapping[str, Any]] = None
    try:
        run.write_json("config_snapshot.json", raw_config)
        run.write_json(
            "command.json",
            {
                "argv": command,
                "shell_command": " ".join(shlex.quote(value) for value in command),
            },
        )
        setattr(args, "_proxy_run", run)
        result = operation(config, raw_config, args)
        result_payload = _serialize_mapping(result)
        artifact = _result_envelope(
            stage=stage,
            config=config,
            raw_config=raw_config,
            payload=result_payload,
        )
        run.write_json(_result_filename(stage), artifact)
        frozen = result_payload.get("frozen_estimate")
        if isinstance(frozen, Mapping):
            run.write_json("frozen_estimate.json", frozen)
        status = str(result_payload.get("status", "completed"))
        exit_code = EXIT_BLOCKED if status == "blocked" else EXIT_SUCCESS
        run.write_json(
            "checkpoints/{0}_complete.json".format(stage),
            {
                "track": "paper_proxy",
                "artifact_kind": "proxy_checkpoint",
                "stage": stage,
                "status": status,
                "result_hash": canonical_json_sha256(result_payload),
            },
        )
    except (FileNotFoundError, ProxyWorkflowBlocked) as error:
        blocker_payload = {
            "status": "blocked",
            "blocker_type": type(error).__name__,
            "reason": (
                "A configured local source input is unavailable; the raw path "
                "is omitted from this privacy-safe artifact."
                if isinstance(error, FileNotFoundError)
                else str(error)
            ),
        }
        run.write_json("blocker.json", blocker_payload)
        exit_code = EXIT_BLOCKED
    except Exception as error:
        error_payload = {
            "status": "error",
            "error_type": type(error).__name__,
            "message": (
                "Execution failed. Raw exception text and traceback are omitted "
                "from the privacy-safe artifact; inspect the local console/test "
                "failure in a controlled environment."
            ),
        }
        run.write_json("error.json", error_payload)
        exit_code = EXIT_ERROR

    runtime = _runtime_record()
    run.write_json("runtime.json", runtime)
    status = (
        "error"
        if error_payload is not None
        else ("blocked" if exit_code == EXIT_BLOCKED else "completed")
    )
    manifest = {
        "schema_version": "1.0",
        "track": "paper_proxy",
        "artifact_kind": "proxy_run_manifest",
        "stage": stage,
        "status": status,
        "claim_class": _claim_class(config),
        "strict_eligible": False,
        "created_at_utc": created_at,
        "command": command,
        "config_path": str(config_path),
        "config_hash_sha256": config_hash,
        "source_lineage_id": _source_lineage(result_payload),
        "input_checksums": {
            "config": sha256_file(config_path),
            **{
                name: sha256_file(path)
                for name, path in inputs.items()
                if path.is_file()
            },
        },
        "assumption_ids": list(raw_config.get("assumption_ids", ())),
        "seeds": _seed_record(raw_config, result_payload),
        "git": _git_record(),
        "runtime": runtime,
        "blocker": blocker_payload,
        "error": error_payload,
        "artifact_hashes": dict(run.hashes()),
        "exit_code": exit_code,
    }
    run.write_json("manifest.json", manifest)
    final_directory = run.finalize()
    stream = sys.stderr if exit_code == EXIT_ERROR else sys.stdout
    print(
        "Paper-2022 proxy {0} {1}; record: {2}".format(
            stage, status, final_directory
        ),
        file=stream,
    )
    return exit_code


class ProxyWorkflowBlocked(RuntimeError):
    """Evidence, leakage, dependency, or circularity blocked proxy execution."""


def _prepare_operation(config: Any, raw_config: Mapping[str, Any], args: Any) -> Any:
    from .data import prepare_proxy_dataset

    return prepare_proxy_dataset(config)


def _estimate_operation(config: Any, raw_config: Mapping[str, Any], args: Any) -> Any:
    from .inference import estimate_proxy_parameters

    dataset = _unwrap_artifact(read_json_object(_resolve_input(args.dataset)))
    config_input, dataset_input = _wire_estimation_inputs(
        config,
        raw_config,
        dataset,
    )
    proxy_run = getattr(args, "_proxy_run", None)
    if proxy_run is not None:
        checkpoint_number = 0

        def write_checkpoint(checkpoint: Mapping[str, Any]) -> None:
            nonlocal checkpoint_number
            checkpoint_number += 1
            nested = checkpoint.get("checkpoint", {})
            kind = (
                str(nested.get("kind", "smc_population"))
                if isinstance(nested, Mapping)
                else "inference"
            )
            safe_kind = "".join(
                character
                if character in "abcdefghijklmnopqrstuvwxyz0123456789_-"
                else "_"
                for character in kind.lower()
            )
            proxy_run.write_json(
                "checkpoints/{0:06d}_{1}.json".format(
                    checkpoint_number, safe_kind
                ),
                checkpoint,
            )

        config_input["checkpoint_hook"] = write_checkpoint
    result = estimate_proxy_parameters(config_input, dataset_input)
    if str(getattr(result, "status", "")) == "blocked":
        reasons = getattr(result, "reasons", ())
        raise ProxyWorkflowBlocked("; ".join(str(value) for value in reasons))
    payload = result.to_dict()
    if str(raw_config.get("evidence_mode")) == "paper_target_conditioned":
        payload["cross_case_transfer"] = _run_cross_case_transfer_checks(
            config_input,
            dataset_input,
            raw_config,
        )
    payload["source_lineage_id"] = dataset.get("source_lineage_id")
    payload["split"] = _compact_split_record(dataset)
    return payload


def _evaluate_operation(config: Any, raw_config: Mapping[str, Any], args: Any) -> Any:
    from .inference import evaluate_proxy_holdout

    frozen = _unwrap_frozen(read_json_object(_resolve_input(args.estimate)))
    if args.dataset is None:
        raise ProxyWorkflowBlocked(
            "proxy evaluation requires the prepared dataset and its split lineage"
        )
    dataset = _unwrap_artifact(read_json_object(_resolve_input(args.dataset)))
    config_input: Dict[str, Any] = dict(_config_to_dict(config))
    conditional_input = dict(config_input)
    conditional_input.update(
        _holdout_inputs(config_input, raw_config, dataset, frozen)
    )
    forecast_input = dict(config_input)
    forecast_input.update(
        _temporal_forecast_inputs(config_input, raw_config, dataset, frozen)
    )
    try:
        forecast = evaluate_proxy_holdout(forecast_input, frozen)
        conditional = evaluate_proxy_holdout(conditional_input, frozen)
        return {
            "status": "completed",
            "claim_class": _claim_class(config),
            "source_lineage_id": dataset.get("source_lineage_id"),
            "split": _compact_split_record(dataset),
            "temporal_forecast": forecast.to_dict(),
            "conditional_holdout": conditional.to_dict(),
            "distribution_shift": _distribution_shift_diagnostic(dataset),
            "predictive_seeds": sorted(
                set(forecast.run_seeds) | set(conditional.run_seeds)
            ),
            "evaluation_order": [
                "temporal_forecast_final_25_percent",
                "conditional_helric",
            ],
        }
    except ValueError as error:
        if _is_evidence_blocker(error):
            raise ProxyWorkflowBlocked(str(error))
        raise


def _sensitivity_operation(
    config: Any, raw_config: Mapping[str, Any], args: Any
) -> Any:
    from .inference import run_proxy_sensitivity

    frozen = _unwrap_frozen(read_json_object(_resolve_input(args.estimate)))
    config_input = _sensitivity_inputs(
        dict(_config_to_dict(config)),
        raw_config,
        frozen,
    )
    try:
        result = run_proxy_sensitivity(config_input, frozen)
        payload = _serialize_mapping(result)
        payload["follower_proxy_estimates"] = config_input.get(
            "follower_proxy_estimates", ()
        )
        payload["follower_proxy_blockers"] = config_input.get(
            "follower_proxy_blockers", ()
        )
        lineage = frozen.get("lineage", {})
        payload["source_lineage_id"] = (
            lineage.get("source_lineage_id")
            if isinstance(lineage, Mapping)
            else None
        )
        payload["split"] = {
            "manifest_content_hash": (
                lineage.get("split_manifest_hash")
                if isinstance(lineage, Mapping)
                else None
            )
        }
        return payload
    except ValueError as error:
        if _is_evidence_blocker(error):
            raise ProxyWorkflowBlocked(str(error))
        raise


def _wire_estimation_inputs(
    config: Any,
    raw_config: Mapping[str, Any],
    dataset: Mapping[str, Any],
) -> Tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Attach executable callbacks to a serialized, code-free dataset."""

    config_input = dict(_config_to_dict(config))
    dataset_input = dict(dataset)
    target = dataset_input.get("calibration_target")
    if target is None:
        target = _derive_calibration_target(
            dataset_input,
            fit_fraction=float(
                _nested_value(
                    raw_config,
                    ("split", "main_case_fit_fraction"),
                    0.75,
                )
            ),
        )
        if target is not None:
            dataset_input["calibration_target"] = target
    if (
        isinstance(target, Mapping)
        and str(raw_config.get("evidence_mode")) == "paper_target_conditioned"
    ):
        target = _add_paper_effect_targets(
            target,
            raw_config,
            tables=("table_4", "table_5"),
        )
        dataset_input["calibration_target"] = target
    if isinstance(target, Mapping):
        descriptors = _split_target_descriptors(
            dataset_input,
            calibration_target_id=str(
                target.get("target_id", "repository_shape_target")
            ),
            holdout_target_id=(
                "repository_helric_raw_shape_within_proxy_horizon"
            ),
            raw_config=raw_config,
        )
        dataset_input.setdefault(
            "calibration_descriptors", descriptors["calibration"]
        )
        dataset_input.setdefault(
            "holdout_descriptors", descriptors["holdout"]
        )
    if isinstance(target, Mapping) and dataset_input.get("evaluator") is None:
        from .simulator import (
            MultiCasePaperProxySummaryEvaluator,
            PaperProxySummaryEvaluator,
            PaperProxyTargetConditionedEvaluator,
        )

        target_names = target.get("names")
        if not isinstance(target_names, Sequence) or isinstance(target_names, str):
            observed = target.get("observed", {})
            target_names = sorted(observed) if isinstance(observed, Mapping) else ()
        fit_fraction = float(
            _nested_value(
                raw_config,
                ("split", "main_case_fit_fraction"),
                0.75,
            )
        )
        case_targets = target.get("case_targets")
        if (
            str(raw_config.get("evidence_mode"))
            == "paper_target_conditioned"
            and isinstance(case_targets, Mapping)
            and case_targets
        ):
            dataset_input["evaluator"] = PaperProxyTargetConditionedEvaluator(
                raw_config,
                case_targets=case_targets,
                target_names=tuple(str(value) for value in target_names),
                fit_fraction=fit_fraction,
            )
        elif isinstance(case_targets, Mapping) and case_targets:
            dataset_input["evaluator"] = MultiCasePaperProxySummaryEvaluator(
                raw_config,
                case_targets=case_targets,
                fit_fraction=fit_fraction,
            )
        else:
            case_name = str(
                dataset_input.get("calibration_case_name", "false_tupac_hiding")
            )
            dataset_input["evaluator"] = PaperProxySummaryEvaluator(
                raw_config,
                case_name=case_name,
                target_names=tuple(str(value) for value in target_names),
                fit_fraction=fit_fraction,
            )
    return config_input, dataset_input


def _run_cross_case_transfer_checks(
    config: Mapping[str, Any],
    dataset: Mapping[str, Any],
    raw_config: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Fit one main paper table and evaluate the other without target leakage."""

    from .inference import estimate_proxy_parameters, evaluate_proxy_holdout
    from .simulator import PaperProxyTargetConditionedEvaluator

    target = dataset.get("calibration_target")
    case_targets = target.get("case_targets") if isinstance(target, Mapping) else None
    if not isinstance(target, Mapping) or not isinstance(case_targets, Mapping):
        raise ProxyWorkflowBlocked(
            "cross-case transfer requires the two-case target-conditioned target"
        )
    conditioned = _nested_value(
        raw_config, ("target_conditioned_evidence",), {}
    )
    hashes = (
        conditioned.get("canonical_content_hashes", {})
        if isinstance(conditioned, Mapping)
        else {}
    )
    if not isinstance(hashes, Mapping):
        raise ProxyWorkflowBlocked(
            "cross-case transfer lacks paper-table content hashes"
        )
    split = _compact_split_record(dataset)
    split_hashes = split.get("split_membership_hashes", {})
    main_hash = (
        split_hashes.get("main_case_fit")
        if isinstance(split_hashes, Mapping)
        else None
    )
    specs = (
        (
            "table_4",
            "false_tupac",
            "false_tupac_hiding",
            "table_5",
            "non_false_bieber",
            "nonrumor_justin_bieber_loving_himself",
        ),
        (
            "table_5",
            "non_false_bieber",
            "nonrumor_justin_bieber_loving_himself",
            "table_4",
            "false_tupac",
            "false_tupac_hiding",
        ),
    )
    rows = {}
    for (
        source_table,
        source_prefix,
        source_case,
        target_table,
        target_prefix,
        target_case,
    ) in specs:
        fit_target = _target_prefix_subset(
            target,
            prefix=source_prefix,
            effects_only=False,
            target_id="{0}_to_{1}_fit".format(source_table, target_table),
        )
        transfer_target = _target_prefix_subset(
            target,
            prefix=target_prefix,
            effects_only=True,
            target_id="{0}_to_{1}_transfer".format(
                source_table, target_table
            ),
        )
        fit_evaluator = PaperProxyTargetConditionedEvaluator(
            raw_config,
            case_targets={source_case: case_targets[source_case]},
            target_names=fit_target["names"],
            fit_fraction=float(
                _nested_value(
                    raw_config,
                    ("split", "main_case_fit_fraction"),
                    0.75,
                )
            ),
        )
        transfer_evaluator = PaperProxyTargetConditionedEvaluator(
            raw_config,
            case_targets={target_case: case_targets[target_case]},
            target_names=transfer_target["names"],
            fit_fraction=float(
                _nested_value(
                    raw_config,
                    ("split", "main_case_fit_fraction"),
                    0.75,
                )
            ),
        )
        calibration_descriptors = [
            {
                "target_id": source_case + "_repository_shape",
                "source_group": "acl2017_" + source_case,
                "split": "calibration",
                "origin": "observed_raw",
                "checksum": str(main_hash or canonical_json_sha256(fit_target)),
            },
            {
                "target_id": source_table + "_paper_effects",
                "source_group": "paper2022_" + source_table,
                "split": "calibration",
                "origin": "paper_table_target",
                "checksum": str(hashes.get(source_table, "")),
            },
        ]
        holdout_descriptors = [
            {
                "target_id": target_table + "_paper_effects",
                "source_group": "paper2022_" + target_table,
                "split": "holdout",
                "origin": "paper_table_target",
                "checksum": str(hashes.get(target_table, "")),
            }
        ]
        fit_dataset = {
            "calibration_target": fit_target,
            "evaluator": fit_evaluator,
            "calibration_descriptors": calibration_descriptors,
            "holdout_descriptors": holdout_descriptors,
            "source_lineage_id": dataset.get("source_lineage_id"),
            "split_manifest": dataset.get("split_manifest", {}),
        }
        fitted = estimate_proxy_parameters(config, fit_dataset)
        if fitted.status == "blocked" or fitted.frozen_estimate is None:
            raise ProxyWorkflowBlocked(
                "{0} to {1} transfer fitting was blocked: {2}".format(
                    source_table,
                    target_table,
                    "; ".join(fitted.reasons),
                )
            )
        frozen = fitted.frozen_estimate.to_dict()
        evaluation_config = dict(config)
        evaluation_config.update(
            {
                "holdout_target": transfer_target,
                "holdout_evaluator": transfer_evaluator,
                "calibration_descriptors": calibration_descriptors,
                "holdout_descriptors": holdout_descriptors,
                "holdout_runs": int(
                    _nested_value(
                        config,
                        ("predictive_checks", "independent_seed_sets"),
                        50,
                    )
                ),
                "training_seeds": _frozen_training_seeds(frozen),
            }
        )
        evaluated = evaluate_proxy_holdout(evaluation_config, frozen)
        row = {
            "source_table": source_table,
            "target_table": target_table,
            "fit_status": fitted.status,
            "fit_estimate_hash": frozen["estimate_hash"],
            "evaluation": evaluated.to_dict(),
            "claim_class": "target_conditioned_reconstruction",
            "strict_eligible": False,
        }
        row["result_hash"] = canonical_json_sha256(row)
        rows["{0}_to_{1}".format(source_table, target_table)] = row
    return {
        "status": "completed",
        "checks": rows,
        "result_hash": canonical_json_sha256(rows),
        "claim_class": "target_conditioned_reconstruction",
        "strict_eligible": False,
    }


def _target_prefix_subset(
    target: Mapping[str, Any],
    *,
    prefix: str,
    effects_only: bool,
    target_id: str,
) -> Mapping[str, Any]:
    names = tuple(str(value) for value in target.get("names", ()))
    observed = target.get("observed", {})
    covariance = target.get("covariance", ())
    if (
        not names
        or not isinstance(observed, Mapping)
        or not isinstance(covariance, Sequence)
        or len(covariance) != len(names)
    ):
        raise ProxyWorkflowBlocked("target-conditioned transfer target is malformed")
    selected_indexes = [
        index
        for index, name in enumerate(names)
        if name.startswith(prefix + "__")
        and (not effects_only or "__effect__" in name)
    ]
    if not selected_indexes:
        raise ProxyWorkflowBlocked(
            "target-conditioned transfer subset contains no summaries"
        )
    selected_names = [names[index] for index in selected_indexes]
    return {
        "target_id": target_id,
        "names": selected_names,
        "observed": {
            name: float(observed[name]) for name in selected_names
        },
        "covariance": [
            [
                float(covariance[row][column])
                for column in selected_indexes
            ]
            for row in selected_indexes
        ],
        "claim_boundary": (
            "cross-case paper-target transfer; not independent empirical validation"
        ),
    }


def _holdout_inputs(
    config: Mapping[str, Any],
    raw_config: Mapping[str, Any],
    dataset: Mapping[str, Any],
    frozen: Mapping[str, Any],
) -> Mapping[str, Any]:
    holdout_target = dataset.get("holdout_target")
    if not isinstance(holdout_target, Mapping):
        selected = dataset.get("selected_cascades")
        holdout_cascade = (
            selected.get("conditional_holdout")
            if isinstance(selected, Mapping)
            else None
        )
        if not isinstance(holdout_cascade, Mapping):
            raise ProxyWorkflowBlocked(
                "dataset does not contain the declared conditional holdout"
            )
        time_bin_minutes = float(
            _nested_value(
                raw_config,
                ("paper_fixed_values", "simulation", "time_bin_minutes"),
                60,
            )
        )
        timesteps = float(
            _nested_value(
                raw_config,
                (
                    "paper_fixed_values",
                    "cases",
                    "false_helric_fredou",
                    "timesteps",
                ),
                0,
            )
        )
        holdout_target = _fit_shape_target(
            holdout_cascade,
            fit_fraction=1.0,
            target_id="repository_helric_raw_shape_within_proxy_horizon",
            horizon_hours=(timesteps * time_bin_minutes / 60.0),
        )
    target_conditioned = (
        str(raw_config.get("evidence_mode")) == "paper_target_conditioned"
    )
    if target_conditioned:
        holdout_target = _prefix_single_case_target(
            holdout_target,
            case_name="false_helric_fredou",
            prefix="false_helric",
        )
        holdout_target = _add_paper_effect_targets(
            holdout_target,
            raw_config,
            tables=("table_7",),
        )
    from .simulator import (
        PaperProxySummaryEvaluator,
        PaperProxyTargetConditionedEvaluator,
    )

    names = holdout_target.get("names", ())
    calibration_target = _derive_calibration_target(
        dataset,
        fit_fraction=float(
            _nested_value(
                raw_config,
                ("split", "main_case_fit_fraction"),
                0.75,
            )
        ),
    )
    if target_conditioned and isinstance(calibration_target, Mapping):
        calibration_target = _add_paper_effect_targets(
            calibration_target,
            raw_config,
            tables=("table_4", "table_5"),
        )
    descriptors = _split_target_descriptors(
        dataset,
        calibration_target_id=(
            str(calibration_target.get("target_id"))
            if isinstance(calibration_target, Mapping)
            else "repository_two_main_cases_first_75_percent_shape"
        ),
        holdout_target_id=str(holdout_target.get("target_id")),
        raw_config=raw_config,
    )
    return {
        "holdout_target": holdout_target,
        "holdout_evaluator": (
            PaperProxyTargetConditionedEvaluator(
                raw_config,
                case_targets=holdout_target["case_targets"],
                target_names=tuple(str(value) for value in names),
            )
            if target_conditioned
            else PaperProxySummaryEvaluator(
                raw_config,
                case_name=str(
                    dataset.get("holdout_case_name", "false_helric_fredou")
                ),
                target_names=tuple(str(value) for value in names),
            )
        ),
        "calibration_descriptors": dataset.get(
            "calibration_descriptors", descriptors["calibration"]
        ),
        "holdout_descriptors": dataset.get(
            "holdout_descriptors", descriptors["holdout"]
        ),
        "evaluator_lineage_hashes": dataset.get(
            "evaluator_lineage_hashes", ()
        ),
        "holdout_runs": int(
            _nested_value(config, ("predictive_checks", "independent_seed_sets"), 50)
        ),
        "training_seeds": _frozen_training_seeds(frozen),
    }


def _temporal_forecast_inputs(
    config: Mapping[str, Any],
    raw_config: Mapping[str, Any],
    dataset: Mapping[str, Any],
    frozen: Optional[Mapping[str, Any]] = None,
) -> Mapping[str, Any]:
    target = _derive_temporal_forecast_target(dataset)
    if target is None:
        raise ProxyWorkflowBlocked(
            "dataset does not contain both declared temporal forecast splits"
        )
    from .simulator import PaperProxyTemporalForecastEvaluator

    manifest = dataset.get("split_manifest")
    membership_hashes = (
        manifest.get("split_membership_hashes", {})
        if isinstance(manifest, Mapping)
        else {}
    )
    if not isinstance(membership_hashes, Mapping):
        membership_hashes = {}
    descriptors = _split_target_descriptors(
        dataset,
        calibration_target_id=(
            "repository_two_main_cases_first_75_percent_shape"
        ),
        holdout_target_id=target["target_id"],
        raw_config=raw_config,
    )
    forecast_descriptor = {
        "target_id": target["target_id"],
        "source_group": "acl2017_two_main_case_temporal_forecasts",
        "split": "holdout",
        "origin": "observed_raw",
        "checksum": str(
            membership_hashes.get(
                "temporal_forecast",
                canonical_json_sha256(target),
            )
        ),
    }
    return {
        "holdout_target": target,
        "holdout_evaluator": PaperProxyTemporalForecastEvaluator(
            raw_config,
            case_targets=target["case_targets"],
            target_names=target["names"],
            start_fraction=float(
                _nested_value(
                    raw_config,
                    ("split", "main_case_fit_fraction"),
                    0.75,
                )
            ),
        ),
        "calibration_descriptors": descriptors["calibration"],
        "holdout_descriptors": [forecast_descriptor],
        "evaluator_lineage_hashes": dataset.get(
            "evaluator_lineage_hashes", ()
        ),
        "holdout_runs": int(
            _nested_value(config, ("predictive_checks", "independent_seed_sets"), 50)
        ),
        "training_seeds": _frozen_training_seeds(frozen or {}),
    }


def _distribution_shift_diagnostic(
    dataset: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Characterize both main cases against every sanitized Twitter16 cascade."""

    corpora = dataset.get("acl_corpora")
    twitter16 = (
        corpora.get("twitter16") if isinstance(corpora, Mapping) else None
    )
    records = (
        twitter16.get("cascade_records")
        if isinstance(twitter16, Mapping)
        else None
    )
    if (
        not isinstance(records, Sequence)
        or isinstance(records, (str, bytes))
        or not records
    ):
        raise ProxyWorkflowBlocked(
            "Twitter16 distribution-shift summaries are unavailable"
        )
    metric_paths = {
        "event_count": ("event_count",),
        "early_mass": (
            "early_middle_late",
            "early_event_fraction",
        ),
        "peak_mass": ("peak", "normalized_event_count"),
        "tree_max_depth": ("depth", "maximum"),
        "tree_max_width": ("width", "maximum"),
        "mean_offspring": ("offspring", "mean"),
        "root_subtree_max_fraction": (
            "root_subtrees",
            "largest_fraction_of_nonroot_events",
        ),
        "generation_time_q50": (
            "generation_time_minutes",
            "median",
        ),
        "generation_time_p90": ("generation_time_minutes", "p90"),
        "generation_time_p95": ("generation_time_minutes", "p95"),
    }
    distributions = {name: [] for name in metric_paths}
    for record in records:
        summary = record.get("summary") if isinstance(record, Mapping) else None
        if not isinstance(summary, Mapping):
            raise ProxyWorkflowBlocked(
                "Twitter16 distribution-shift record lacks a summary"
            )
        for name, path in metric_paths.items():
            value = _value_at_path(summary, path)
            if value is not None:
                distributions[name].append(float(value))
    selected = dataset.get("selected_cascades")
    if not isinstance(selected, Mapping):
        raise ProxyWorkflowBlocked(
            "main-case summaries are unavailable for distribution shift"
        )
    selected_roles = ("main_case_false", "main_case_non_false")
    rows = {}
    for name, values in distributions.items():
        if not values:
            raise ProxyWorkflowBlocked(
                "Twitter16 distribution is empty for {0}".format(name)
            )
        interval = (
            _numeric_quantile(values, 0.05),
            _numeric_quantile(values, 0.95),
        )
        case_values = {}
        for role in selected_roles:
            cascade = selected.get(role)
            summary = (
                cascade.get("summary")
                if isinstance(cascade, Mapping)
                else None
            )
            value = (
                _value_at_path(summary, metric_paths[name])
                if isinstance(summary, Mapping)
                else None
            )
            case_values[role] = {
                "value": value,
                "within_twitter16_90_interval": (
                    value is not None
                    and interval[0] <= float(value) <= interval[1]
                ),
            }
        rows[name] = {
            "twitter16_count": len(values),
            "twitter16_median": _numeric_quantile(values, 0.50),
            "twitter16_interval_90": list(interval),
            "main_cases": case_values,
        }
    manifest = dataset.get("split_manifest")
    split_hashes = (
        manifest.get("split_membership_hashes", {})
        if isinstance(manifest, Mapping)
        else {}
    )
    body = {
        "status": "completed",
        "track": "paper_proxy",
        "artifact_kind": "proxy_distribution_shift_diagnostic",
        "claim_class": "proxy_exploration",
        "strict_eligible": False,
        "twitter16_cascade_count": len(records),
        "split_membership_hash": (
            split_hashes.get("distribution_shift")
            if isinstance(split_hashes, Mapping)
            else None
        ),
        "metrics": rows,
        "claim_boundary": (
            "covariate-shift characterization only; not follower evidence or "
            "independent empirical validation"
        ),
    }
    return {**body, "result_hash": canonical_json_sha256(body)}


def _value_at_path(
    value: Mapping[str, Any],
    path: Sequence[str],
) -> Optional[float]:
    current: Any = value
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    if current is None:
        return None
    numeric = float(current)
    return numeric if math.isfinite(numeric) else None


def _sensitivity_inputs(
    config: Dict[str, Any],
    raw_config: Mapping[str, Any],
    frozen: Mapping[str, Any],
) -> Mapping[str, Any]:
    from .simulator import PaperProxyCounterfactualEvaluator

    config["sensitivity_evaluator"] = PaperProxyCounterfactualEvaluator(
        raw_config,
        case_name="false_tupac_hiding",
    )
    participant_counts = _nested_value(
        raw_config,
        (
            "snapshot_checks",
            "selected_in_horizon_distinct_participant_counts",
        ),
        {},
    )
    case_name = "false_tupac_hiding"
    if not isinstance(participant_counts, Mapping):
        raise ProxyWorkflowBlocked(
            "effective-participant scenario lacks distinct-participant counts"
        )
    center = float(participant_counts[case_name])
    multiplier_interval = _nested_value(
        raw_config,
        (
            "follower_scenarios",
            "effective_participant_population",
            "sensitivity_multiplier_interval",
        ),
        (0.75, 1.25),
    )
    if (
        not isinstance(multiplier_interval, Sequence)
        or len(multiplier_interval) != 2
    ):
        raise ProxyWorkflowBlocked(
            "effective participant sensitivity interval is malformed"
        )
    lower_multiplier = float(multiplier_interval[0])
    upper_multiplier = float(multiplier_interval[1])
    from .follower import effective_participant_population

    effective_estimate = effective_participant_population(
        case_name=case_name,
        distinct_participant_counts=(center,),
        lineage_id="acl2017_selected_distinct_participants",
        input_hashes={
            "snapshot_counts": canonical_json_sha256(participant_counts)
        },
        split_id="main_case_fit",
        role="secondary_only",
        root_seed=int(raw_config.get("root_seed", 2022)),
        sensitivity_multiplier_interval=(
            lower_multiplier,
            upper_multiplier,
        ),
    )
    scenarios = [
        {
            "scenario_id": "effective_participant_lower",
            "mode": "effective_participant_population",
            "denominator": effective_estimate.sensitivity_population_interval[0],
            "uncertainty_role": "lower_sensitivity_bound",
        },
        {
            "scenario_id": "effective_participant_center",
            "mode": "effective_participant_population",
            "denominator": center,
            "uncertainty_role": "central_exposure_proxy",
        },
        {
            "scenario_id": "effective_participant_upper",
            "mode": "effective_participant_population",
            "denominator": effective_estimate.sensitivity_population_interval[1],
            "uncertainty_role": "upper_sensitivity_bound",
        },
    ]
    follower_estimates = [effective_estimate.to_dict()]
    follower_blockers = []
    inverse = _nested_value(
        raw_config,
        ("follower_scenarios", "paper_figure_inverse"),
        {},
    )
    if isinstance(inverse, Mapping):
        digitized_path = inverse.get("digitized_points_path")
        if digitized_path:
            if str(raw_config.get("evidence_mode")) != "paper_target_conditioned":
                raise ProxyWorkflowBlocked(
                    "paper-figure follower inversion requires "
                    "evidence_mode=paper_target_conditioned"
                )
            figure_path = _resolve_input(Path(str(digitized_path)))
            figure_payload = json.loads(figure_path.read_text(encoding="utf-8"))
            points = (
                figure_payload.get("points")
                if isinstance(figure_payload, Mapping)
                else figure_payload
            )
            if (
                not isinstance(points, Sequence)
                or isinstance(points, (str, bytes))
                or not points
            ):
                raise ProxyWorkflowBlocked(
                    "digitized follower-scale evidence needs a nonempty points list"
                )
            if any(not isinstance(point, Mapping) for point in points):
                raise ProxyWorkflowBlocked(
                    "each digitized follower-scale point must be an object"
                )
            point_standard_deviations = tuple(
                math.sqrt(
                    sum(
                        float(point.get(field, 0.0)) ** 2
                        for field in (
                            "digitization_standard_deviation",
                            "event_ambiguity_standard_deviation",
                            "time_alignment_standard_deviation",
                        )
                    )
                )
                for point in points
            )
            if any(value <= 0.0 for value in point_standard_deviations):
                raise ProxyWorkflowBlocked(
                    "each digitized point needs positive digitization, event-"
                    "ambiguity, or time-alignment uncertainty"
                )
            from .follower import paper_figure_inverse

            inverse_estimate = paper_figure_inverse(
                case_name=case_name,
                event_counts=tuple(float(point["event_count"]) for point in points),
                phi_values=tuple(float(point["phi"]) for point in points),
                digitization_standard_deviations=point_standard_deviations,
                lineage_id="paper_figure_chronological_phi_digitization",
                input_hashes={"digitized_points": sha256_file(figure_path)},
                split_id="target_conditioned_follower_scale",
                role="secondary_only",
                root_seed=int(raw_config.get("root_seed", 2022)),
                bootstrap_repetitions=int(
                    inverse.get("bootstrap_repetitions", 2000)
                ),
                bootstrap_confidence=float(inverse.get("confidence", 0.95)),
            )
            follower_estimates.append(inverse_estimate.to_dict())
            for label, value in (
                ("lower", inverse_estimate.population_proxy_ci[0]),
                ("center", inverse_estimate.population_proxy),
                ("upper", inverse_estimate.population_proxy_ci[1]),
            ):
                scenarios.append(
                    {
                        "scenario_id": "paper_figure_inverse_" + label,
                        "mode": "paper_figure_inverse",
                        "denominator": float(value),
                        "uncertainty_role": (
                            "target_conditioned_secondary_" + label
                        ),
                    }
                )
        else:
            follower_blockers.append(
                {
                    "scenario": "paper_figure_inverse",
                    "status": "evidence_unavailable",
                    "reason": (
                        "no digitized chronological Phi point file is configured"
                    ),
                    "strict_eligible": False,
                }
            )
        interval = inverse.get("denominator_interval")
        estimate = inverse.get("denominator_estimate")
        if (
            isinstance(interval, Sequence)
            and not isinstance(interval, (str, bytes))
            and len(interval) == 2
            and estimate is not None
        ):
            for label, value in (
                ("lower", interval[0]),
                ("center", estimate),
                ("upper", interval[1]),
            ):
                scenarios.append(
                    {
                        "scenario_id": "paper_figure_inverse_" + label,
                        "mode": "paper_figure_inverse",
                        "denominator": float(value),
                        "uncertainty_role": (
                            "target_conditioned_secondary_" + label
                        ),
                    }
                )
    config["follower_scenarios"] = scenarios
    config["follower_proxy_estimates"] = follower_estimates
    config["follower_proxy_blockers"] = follower_blockers
    config["forbidden_seeds"] = _frozen_training_seeds(frozen)
    sensitivity = raw_config.get("sensitivity", {})
    if isinstance(sensitivity, Mapping):
        config["posterior_draws"] = int(
            sensitivity.get("posterior_draws", 100)
        )
        config["paired_worlds_per_draw"] = int(
            sensitivity.get("paired_worlds_per_draw", 5)
        )
        config["feed_algorithms"] = sensitivity.get(
            "feed_algorithms",
            ("chronological", "popularity", "belief", "random"),
        )
    return config


def _derive_calibration_target(
    dataset: Mapping[str, Any],
    *,
    fit_fraction: float = 0.75,
) -> Optional[Mapping[str, Any]]:
    target = dataset.get("shape_target")
    if isinstance(target, Mapping):
        observed = target.get("observed", target)
        if isinstance(observed, Mapping) and observed:
            names = tuple(sorted(str(name) for name in observed))
            return {
                "target_id": "repository_shape_target",
                "names": list(names),
                "observed": {name: float(observed[name]) for name in names},
                "covariance": [
                    [1e-3 if left == right else 0.0 for right in names]
                    for left in names
                ],
            }
    selected = dataset.get("selected_cascades")
    if isinstance(selected, Mapping):
        case_specs = (
            (
                "false_tupac_hiding",
                "main_case_false",
                "false_tupac",
                "repository_main_false_first_75_percent_shape",
            ),
            (
                "nonrumor_justin_bieber_loving_himself",
                "main_case_non_false",
                "non_false_bieber",
                "repository_main_non_false_first_75_percent_shape",
            ),
        )
        case_targets = {}
        for case_name, role, prefix, target_id in case_specs:
            cascade = selected.get(role)
            if not isinstance(cascade, Mapping):
                return None
            case_targets[case_name] = {
                "prefix": prefix,
                "target": _fit_shape_target(
                    cascade,
                    fit_fraction=fit_fraction,
                    target_id=target_id,
                ),
            }
        return _combine_case_targets(case_targets)
    return None


def _derive_temporal_forecast_target(
    dataset: Mapping[str, Any],
    *,
    start_fraction: float = 0.75,
) -> Optional[Mapping[str, Any]]:
    selected = dataset.get("selected_cascades")
    if not isinstance(selected, Mapping):
        return None
    case_specs = (
        (
            "false_tupac_hiding",
            "main_case_false",
            "false_tupac",
            "repository_main_false_final_25_percent_forecast",
        ),
        (
            "nonrumor_justin_bieber_loving_himself",
            "main_case_non_false",
            "non_false_bieber",
            "repository_main_non_false_final_25_percent_forecast",
        ),
    )
    case_targets = {}
    for case_name, role, prefix, target_id in case_specs:
        cascade = selected.get(role)
        if not isinstance(cascade, Mapping):
            return None
        case_targets[case_name] = {
            "prefix": prefix,
            "target": _forecast_shape_target(
                cascade,
                start_fraction=start_fraction,
                target_id=target_id,
            ),
        }
    return _combine_case_targets(
        case_targets,
        target_id="repository_two_main_cases_final_25_percent_forecast",
    )


def _forecast_shape_target(
    cascade: Mapping[str, Any],
    *,
    start_fraction: float,
    target_id: str,
) -> Mapping[str, Any]:
    if not 0.0 <= float(start_fraction) < 1.0:
        raise ValueError("forecast start_fraction must be in [0, 1)")
    summary = cascade.get("summary")
    events = cascade.get("events")
    if not isinstance(summary, Mapping) or not isinstance(events, Sequence):
        raise ProxyWorkflowBlocked(
            "selected proxy cascade lacks forecast events or summary"
        )
    horizon = float(summary.get("analysis_horizon_hours") or 0.0)
    if horizon <= 0.0:
        raise ProxyWorkflowBlocked(
            "selected proxy cascade lacks a forecast horizon"
        )
    start_hour = int(math.floor(horizon * start_fraction))
    end_hour = int(math.ceil(horizon))
    hourly = [0] * max(1, end_hour - start_hour)
    for event in events:
        if not isinstance(event, Mapping):
            continue
        delay = float(event.get("delay_minutes", -1.0))
        if (
            delay < horizon * start_fraction * 60.0
            or delay >= horizon * 60.0
        ):
            continue
        index = int(event.get("hour", -1)) - start_hour
        if 0 <= index < len(hourly):
            hourly[index] += 1
    count = sum(hourly)
    if count <= 0:
        raise ProxyWorkflowBlocked(
            "temporal forecast split contains no in-horizon events"
        )
    proportions = [value / count for value in hourly]
    names = [
        "hour_prop_{0:03d}".format(index)
        for index in range(len(proportions))
    ]
    variances = [
        max(
            1.0 / (count ** 2),
            value * (1.0 - value) / count,
        )
        for value in proportions
    ]
    return {
        "target_id": target_id,
        "names": names,
        "observed": dict(zip(names, proportions)),
        "covariance": [
            [
                variances[row] if row == column else 0.0
                for column in range(len(names))
            ]
            for row in range(len(names))
        ],
        "uncertainty": {
            "event_count": count,
            "window": [start_fraction, 1.0],
            "normalization": "conditional_within_forecast_window",
        },
    }


def _fit_shape_target(
    cascade: Mapping[str, Any],
    *,
    fit_fraction: float,
    target_id: str = "repository_main_false_first_75_percent_shape",
    horizon_hours: Optional[float] = None,
) -> Mapping[str, Any]:
    """Build a first-75%-only scale-free target from sanitized local events."""

    summary = cascade.get("summary")
    events_raw = cascade.get("events")
    if not isinstance(summary, Mapping) or not isinstance(events_raw, Sequence):
        raise ProxyWorkflowBlocked(
            "selected proxy cascade lacks sanitized events or summary"
        )
    horizon = float(
        horizon_hours
        if horizon_hours is not None
        else (summary.get("analysis_horizon_hours") or 0.0)
    )
    if horizon <= 0.0:
        raise ProxyWorkflowBlocked(
            "selected proxy cascade lacks a positive configured horizon"
        )
    boundary_minutes = horizon * 60.0 * fit_fraction
    fit_events = [
        event
        for event in events_raw
        if isinstance(event, Mapping)
        and 0.0 <= float(event.get("delay_minutes", -1.0)) < boundary_minutes
    ]
    if not fit_events:
        raise ProxyWorkflowBlocked("main-case fitting split contains no events")
    event_by_id = {
        str(event["event_id"]): event for event in fit_events
    }
    fit_ids = set(event_by_id)
    hour_count = max(1, int(math.ceil(horizon * fit_fraction)))
    hourly = [0] * hour_count
    for event in fit_events:
        hour = int(event.get("hour", -1))
        if 0 <= hour < hour_count:
            hourly[hour] += 1
    counted = sum(hourly)
    if counted != len(fit_events):
        raise ProxyWorkflowBlocked(
            "sanitized fitting events do not map to contiguous hourly bins"
        )
    proportions = [count / counted for count in hourly]
    parent_by_id = {
        event_id: (
            str(event.get("canonical_parent_event_id"))
            if event.get("canonical_parent_event_id") in fit_ids
            else None
        )
        for event_id, event in event_by_id.items()
    }
    children: Dict[str, list] = {event_id: [] for event_id in event_by_id}
    generation_times = []
    for event_id, parent_id in parent_by_id.items():
        if parent_id is None:
            continue
        children[parent_id].append(event_id)
        generation_times.append(
            max(
                0.0,
                float(event_by_id[event_id]["delay_minutes"])
                - float(event_by_id[parent_id]["delay_minutes"]),
            )
        )
    depths = [
        int(event["depth"])
        for event in fit_events
        if event.get("depth") is not None
    ]
    width_by_depth: Dict[int, int] = {}
    for value in depths:
        width_by_depth[value] = width_by_depth.get(value, 0) + 1
    offspring = [len(children[event_id]) for event_id in sorted(children)]
    roots = [
        event_id
        for event_id, event in event_by_id.items()
        if bool(event.get("is_source"))
    ]

    def subtree_size(event_id: str) -> int:
        return 1 + sum(subtree_size(child) for child in children[event_id])

    root_subtrees = [
        subtree_size(child)
        for root in roots[:1]
        for child in children[root]
    ]
    observed = {
        "early_mass": sum(
            float(event["delay_minutes"]) < boundary_minutes * 0.25
            for event in fit_events
        )
        / len(fit_events),
        "late_mass": sum(
            float(event["delay_minutes"]) >= boundary_minutes * 0.75
            for event in fit_events
        )
        / len(fit_events),
        "peak_mass": max(proportions, default=0.0),
        "peak_hour_fraction": (
            float(proportions.index(max(proportions))) / max(1, hour_count - 1)
            if proportions
            else 0.0
        ),
        "active_hour_fraction": (
            sum(count > 0 for count in hourly) / hour_count
        ),
        "tree_max_depth": float(max(depths, default=0)),
        "tree_max_width": float(max(width_by_depth.values(), default=0)),
        "mean_offspring": sum(offspring) / len(offspring) if offspring else 0.0,
        "root_subtree_max_fraction": (
            max(root_subtrees, default=0) / max(1, len(fit_events))
        ),
        "generation_time_q25": _numeric_quantile(generation_times, 0.25),
        "generation_time_q50": _numeric_quantile(generation_times, 0.50),
        "generation_time_q75": _numeric_quantile(generation_times, 0.75),
        "generation_time_p90": _numeric_quantile(generation_times, 0.90),
        "generation_time_p95": _numeric_quantile(generation_times, 0.95),
    }
    observed.update(
        {
            "hour_prop_{0:03d}".format(index): value
            for index, value in enumerate(proportions)
        }
    )
    names = tuple(sorted(observed))
    ambiguity_count = sum(bool(event.get("parent_ambiguous")) for event in fit_events)
    ambiguity_fraction = ambiguity_count / len(fit_events)
    diagonal = []
    for name in names:
        value = observed[name]
        if name.startswith("hour_prop_") or name.endswith("_mass"):
            variance = max(
                1.0 / (len(fit_events) ** 2),
                value * (1.0 - min(1.0, value)) / len(fit_events),
            )
        else:
            variance = max(1e-3, (0.10 * max(1.0, abs(value))) ** 2)
        diagonal.append(variance * (1.0 + ambiguity_fraction))
    covariance = [
        [
            diagonal[row] if row == column else 0.0
            for column in range(len(names))
        ]
        for row in range(len(names))
    ]
    return {
        "target_id": target_id,
        "names": list(names),
        "observed": {name: observed[name] for name in names},
        "covariance": covariance,
        "uncertainty": {
            "event_count": len(fit_events),
            "parent_ambiguity_fraction": ambiguity_fraction,
            "covariance_rule": (
                "binomial temporal variance and ten-percent morphology scale, "
                "inflated by sanitized parent ambiguity"
            ),
        },
    }


def _split_target_descriptors(
    dataset: Mapping[str, Any],
    *,
    calibration_target_id: str,
    holdout_target_id: str,
    raw_config: Optional[Mapping[str, Any]] = None,
) -> Mapping[str, Sequence[Mapping[str, str]]]:
    manifest = dataset.get("split_manifest")
    hashes = (
        manifest.get("split_membership_hashes", {})
        if isinstance(manifest, Mapping)
        else {}
    )
    if not isinstance(hashes, Mapping):
        hashes = {}
    calibration_checksum = str(
        hashes.get(
            "main_case_fit",
            canonical_json_sha256(
                {
                    "source_lineage_id": dataset.get("source_lineage_id"),
                    "target_id": calibration_target_id,
                }
            ),
        )
    )
    holdout_checksum = str(
        hashes.get(
            "conditional_holdout",
            canonical_json_sha256(
                {
                    "source_lineage_id": dataset.get("source_lineage_id"),
                    "target_id": holdout_target_id,
                }
            ),
        )
    )
    calibration = [
        {
            "target_id": calibration_target_id,
            "source_group": "acl2017_two_main_cases",
            "split": "calibration",
            "origin": "observed_raw",
            "checksum": calibration_checksum,
        }
    ]
    holdout = [
        {
            "target_id": holdout_target_id,
            "source_group": "acl2017_helric",
            "split": "holdout",
            "origin": "observed_raw",
            "checksum": holdout_checksum,
        }
    ]
    if (
        isinstance(raw_config, Mapping)
        and str(raw_config.get("evidence_mode"))
        == "paper_target_conditioned"
    ):
        hashes = _nested_value(
            raw_config,
            (
                "target_conditioned_evidence",
                "canonical_content_hashes",
            ),
            {},
        )
        if not isinstance(hashes, Mapping):
            raise ProxyWorkflowBlocked(
                "target-conditioned table hashes are unavailable"
            )
        for table_name in ("table_4", "table_5"):
            calibration.append(
                {
                    "target_id": table_name + "_paper_effects",
                    "source_group": "paper2022_" + table_name,
                    "split": "calibration",
                    "origin": "paper_table_target",
                    "checksum": str(hashes.get(table_name, "")),
                }
            )
        holdout.append(
            {
                "target_id": "table_7_paper_effects",
                "source_group": "paper2022_table_7",
                "split": "holdout",
                "origin": "paper_table_target",
                "checksum": str(hashes.get("table_7", "")),
            }
        )
    return {"calibration": calibration, "holdout": holdout}


def _add_paper_effect_targets(
    base_target: Mapping[str, Any],
    raw_config: Mapping[str, Any],
    *,
    tables: Sequence[str],
) -> Mapping[str, Any]:
    """Append target-conditioned feed effects without changing raw-shape evidence."""

    conditioned = _nested_value(raw_config, ("target_conditioned_evidence",), {})
    if not isinstance(conditioned, Mapping):
        raise ProxyWorkflowBlocked("target-conditioned evidence is not configured")
    paper_targets = conditioned.get("paper_effect_targets")
    canonical_hashes = conditioned.get("canonical_content_hashes")
    if not isinstance(paper_targets, Mapping) or not isinstance(
        canonical_hashes, Mapping
    ):
        raise ProxyWorkflowBlocked(
            "target-conditioned paper effects lack targets or canonical hashes"
        )
    names = [str(value) for value in base_target.get("names", ())]
    observed_raw = base_target.get("observed", {})
    covariance_raw = base_target.get("covariance", ())
    if (
        not names
        or not isinstance(observed_raw, Mapping)
        or not isinstance(covariance_raw, Sequence)
        or len(covariance_raw) != len(names)
    ):
        raise ProxyWorkflowBlocked("raw-shape calibration target is malformed")
    observed = {name: float(observed_raw[name]) for name in names}
    variances = []
    for index, row in enumerate(covariance_raw):
        if not isinstance(row, Sequence) or len(row) != len(names):
            raise ProxyWorkflowBlocked(
                "raw-shape calibration covariance is malformed"
            )
        variances.append(float(row[index]))
    table_specs = {
        "table_4": ("false_tupac", "false_tupac_hiding"),
        "table_5": (
            "non_false_bieber",
            "nonrumor_justin_bieber_loving_himself",
        ),
        "table_7": ("false_helric", "false_helric_fredou"),
    }
    table_lineage = {}
    metric_names = ("phi_avg", "phi_max", "belief_purity_avg")
    for table_name in tables:
        if table_name not in table_specs:
            raise ProxyWorkflowBlocked(
                "unsupported paper-effect table: {0}".format(table_name)
            )
        table = paper_targets.get(table_name)
        expected_hash = str(canonical_hashes.get(table_name, ""))
        if not isinstance(table, Mapping) or (
            canonical_json_sha256(table) != expected_hash
        ):
            raise ProxyWorkflowBlocked(
                "{0} target transcription fails its canonical hash".format(
                    table_name
                )
            )
        prefix, case_name = table_specs[table_name]
        table_lineage[table_name] = {
            "case_name": case_name,
            "canonical_content_hash": expected_hash,
        }
        for feed in ("popularity", "belief", "random"):
            values = table.get(feed)
            if (
                not isinstance(values, Sequence)
                or isinstance(values, (str, bytes))
                or len(values) != len(metric_names)
            ):
                raise ProxyWorkflowBlocked(
                    "{0}.{1} must contain three paper effects".format(
                        table_name, feed
                    )
                )
            for metric, raw_value in zip(metric_names, values):
                name = "{0}__effect__{1}__{2}".format(
                    prefix, feed, metric
                )
                value = float(raw_value)
                names.append(name)
                observed[name] = value
                # The article reports point targets but no target uncertainty.
                # This explicit compatibility scale is target-conditioned and
                # is never promoted to strict evidence.
                variances.append(
                    max(0.01, (0.10 * max(1.0, abs(value))) ** 2)
                )
    covariance = [
        [
            variances[row] if row == column else 0.0
            for column in range(len(names))
        ]
        for row in range(len(names))
    ]
    return {
        **dict(base_target),
        "target_id": "{0}_plus_{1}".format(
            str(base_target.get("target_id", "repository_shape")),
            "_".join(tables),
        ),
        "names": names,
        "observed": observed,
        "covariance": covariance,
        "target_conditioned_tables": table_lineage,
        "uncertainty": {
            "raw_shape": base_target.get("uncertainty", {}),
            "paper_effect_variance_rule": (
                "diagonal max(0.01, (0.10 * max(1, abs(target)))^2); "
                "repository assumption because the paper reports no target SD"
            ),
        },
        "claim_boundary": (
            "paper effects are fitting evidence; this artifact is not "
            "independent validation"
        ),
    }


def _prefix_single_case_target(
    target: Mapping[str, Any],
    *,
    case_name: str,
    prefix: str,
) -> Mapping[str, Any]:
    names = tuple(str(value) for value in target.get("names", ()))
    observed = target.get("observed", {})
    if not names or not isinstance(observed, Mapping):
        raise ProxyWorkflowBlocked("single-case proxy target is malformed")
    prefixed_names = ["{0}__{1}".format(prefix, name) for name in names]
    return {
        **dict(target),
        "target_id": str(target.get("target_id", "proxy_target"))
        + "_prefixed",
        "names": prefixed_names,
        "observed": {
            prefixed: float(observed[name])
            for prefixed, name in zip(prefixed_names, names)
        },
        "case_targets": {
            case_name: {
                "prefix": prefix,
                "names": list(names),
                "target_id": target.get("target_id"),
            }
        },
    }


def _combine_case_targets(
    case_targets: Mapping[str, Mapping[str, Any]],
    *,
    target_id: str = "repository_two_main_cases_first_75_percent_shape",
) -> Mapping[str, Any]:
    """Prefix two main-case targets and assemble block-diagonal uncertainty."""

    combined_names = []
    combined_observed = {}
    combined_variances = []
    evaluator_targets = {}
    uncertainty = {}
    for case_name, item in sorted(case_targets.items()):
        prefix = str(item["prefix"])
        target = item["target"]
        if not isinstance(target, Mapping):
            raise TypeError("combined proxy target entries must be mappings")
        names = tuple(str(value) for value in target.get("names", ()))
        observed = target.get("observed", {})
        covariance = target.get("covariance", ())
        if (
            not names
            or not isinstance(observed, Mapping)
            or not isinstance(covariance, Sequence)
            or len(covariance) != len(names)
        ):
            raise ValueError("combined proxy target contains malformed evidence")
        evaluator_targets[str(case_name)] = {
            "prefix": prefix,
            "names": list(names),
            "target_id": target.get("target_id"),
        }
        uncertainty[str(case_name)] = target.get("uncertainty", {})
        for index, name in enumerate(names):
            prefixed = "{0}__{1}".format(prefix, name)
            combined_names.append(prefixed)
            combined_observed[prefixed] = float(observed[name])
            row = covariance[index]
            if not isinstance(row, Sequence) or len(row) != len(names):
                raise ValueError(
                    "combined proxy target covariance must be square"
                )
            combined_variances.append(float(row[index]))
    covariance = [
        [
            combined_variances[row] if row == column else 0.0
            for column in range(len(combined_names))
        ]
        for row in range(len(combined_names))
    ]
    return {
        "target_id": target_id,
        "names": combined_names,
        "observed": combined_observed,
        "covariance": covariance,
        "case_targets": evaluator_targets,
        "uncertainty": {
            "cases": uncertainty,
            "covariance_rule": (
                "within-case diagonal uncertainty assembled as a block-diagonal "
                "joint compatibility target"
            ),
        },
    }


def _numeric_quantile(values: Sequence[float], probability: float) -> float:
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


def _parse_proxy_config(raw_config: Mapping[str, Any]) -> Any:
    from .schema import Proxy2022Config

    return Proxy2022Config.from_dict(raw_config)


def _result_envelope(
    *,
    stage: str,
    config: Any,
    raw_config: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    return {
        "schema_version": "1.0",
        "track": "paper_proxy",
        "artifact_kind": "proxy_{0}_result".format(stage),
        "source_lineage_id": _source_lineage(payload),
        "role": {
            "prepare": "evidence_preparation",
            "estimate": "calibration",
            "evaluate": "holdout",
            "sensitivity": "counterfactual_sensitivity",
        }[stage],
        "estimator": {
            "prepare": "privacy_safe_preprocessing",
            "estimate": "staged_lhs_smc_abc",
            "evaluate": "independent_seed_predictive_checks",
            "sensitivity": "paired_posterior_counterfactual_sensitivity",
        }[stage],
        "assumptions": list(raw_config.get("assumption_ids", ())),
        "uncertainty": _uncertainty_record(stage, raw_config, payload),
        "split": payload.get("split_manifest", payload.get("split")),
        "seeds": _seed_record(raw_config, payload),
        "claim_class": _claim_class(config),
        "strict_eligible": False,
        "payload": payload,
        "payload_canonical_sha256": canonical_json_sha256(payload),
    }


def _serialize_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if not callable(to_dict):
        raise TypeError("proxy operation result must provide to_dict()")
    payload = to_dict()
    if not isinstance(payload, Mapping):
        raise TypeError("proxy result to_dict() must return an object")
    return payload


def _unwrap_artifact(value: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = value.get("payload")
    return dict(payload) if isinstance(payload, Mapping) else value


def _unwrap_frozen(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if value.get("artifact_kind") == "proxy_estimate_result":
        payload = value.get("payload", {})
        if isinstance(payload, Mapping):
            frozen = payload.get("frozen_estimate")
            if isinstance(frozen, Mapping):
                return frozen
    frozen = value.get("frozen_estimate")
    if isinstance(frozen, Mapping):
        return frozen
    payload = value.get("payload")
    if isinstance(payload, Mapping) and isinstance(
        payload.get("frozen_estimate"), Mapping
    ):
        return payload["frozen_estimate"]
    return value


def _frozen_training_seeds(
    frozen: Mapping[str, Any],
) -> Tuple[int, ...]:
    lineage = frozen.get("lineage", {})
    values = (
        lineage.get("training_seeds", ())
        if isinstance(lineage, Mapping)
        else ()
    )
    if (
        not isinstance(values, Sequence)
        or isinstance(values, (str, bytes))
    ):
        raise ProxyWorkflowBlocked(
            "frozen estimate training-seed lineage is malformed"
        )
    return tuple(sorted({int(value) for value in values}))


def _compact_split_record(
    dataset: Mapping[str, Any],
) -> Mapping[str, Any]:
    manifest = dataset.get("split_manifest")
    if not isinstance(manifest, Mapping):
        return {}
    return {
        "source_lineage_id": manifest.get("source_lineage_id"),
        "manifest_content_hash": manifest.get("manifest_content_hash"),
        "split_membership_hashes": manifest.get(
            "split_membership_hashes", {}
        ),
        "disjointness_audit": manifest.get("disjointness_audit", {}),
    }


def _result_filename(stage: str) -> str:
    return {
        "prepare": "proxy_dataset.json",
        "estimate": "proxy_estimation_result.json",
        "evaluate": "proxy_evaluation_result.json",
        "sensitivity": "proxy_sensitivity_result.json",
    }[stage]


def _resolve_input(path: Path) -> Path:
    path = Path(path)
    if path.is_absolute():
        return path.resolve()
    cwd_candidate = (Path.cwd() / path).resolve()
    if cwd_candidate.exists():
        return cwd_candidate
    return (REPOSITORY_ROOT / path).resolve()


def _output_root(
    override: Optional[Path], raw_config: Mapping[str, Any]
) -> Path:
    if override is not None:
        root = override
    else:
        reporting = raw_config.get("reporting", {})
        configured = (
            reporting.get("output_root")
            if isinstance(reporting, Mapping)
            else None
        )
        root = Path(str(configured or "outputs/paper2022_proxy"))
    return root.resolve() if root.is_absolute() else (REPOSITORY_ROOT / root).resolve()


def _input_paths(args: Any) -> Mapping[str, Path]:
    paths = {}
    for name in ("dataset", "estimate"):
        value = getattr(args, name, None)
        if value is not None:
            paths[name] = _resolve_input(value)
    return paths


def _config_to_dict(config: Any) -> Mapping[str, Any]:
    if isinstance(config, Mapping):
        return config
    to_dict = getattr(config, "to_dict", None)
    if callable(to_dict):
        value = to_dict()
        if isinstance(value, Mapping):
            return value
    raise TypeError("proxy config must provide to_dict()")


def _claim_class(config: Any) -> str:
    value = getattr(config, "claim_class", None)
    if value is None:
        value = _config_to_dict(config).get("claim_class", "proxy_exploration")
    return str(value)


def _source_lineage(payload: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not isinstance(payload, Mapping):
        return None
    direct = payload.get("source_lineage_id")
    if isinstance(direct, str):
        return direct
    manifest = payload.get("split_manifest")
    if isinstance(manifest, Mapping):
        value = manifest.get("source_lineage_id")
        if isinstance(value, str):
            return value
    return None


def _seed_record(
    raw_config: Mapping[str, Any],
    payload: Optional[Mapping[str, Any]],
) -> Mapping[str, Any]:
    result: Dict[str, Any] = {"root_seed": raw_config.get("root_seed")}
    if isinstance(payload, Mapping):
        for key in ("run_seeds", "training_seeds", "predictive_seeds"):
            if key in payload:
                result[key] = payload[key]
    return result


def _uncertainty_record(
    stage: str,
    raw_config: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    return {
        "stage": stage,
        "follower_scenarios": raw_config.get("follower_scenarios", {}),
        "identifiability": payload.get("identifiability"),
        "intervals": payload.get("intervals", payload.get("effects")),
    }


def _runtime_record() -> Mapping[str, Any]:
    versions = {}
    for package in DEPENDENCIES:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return {
        "python": sys.version,
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "dependencies": versions,
    }


def _git_record() -> Mapping[str, Any]:
    def command(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=str(REPOSITORY_ROOT),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    try:
        sha = command("rev-parse", "HEAD")
        dirty = bool(command("status", "--porcelain"))
        return {"sha": sha, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError) as error:
        return {"sha": None, "dirty": None, "error": str(error)}


def _nested_value(
    mapping: Mapping[str, Any],
    path: Tuple[str, ...],
    default: Any,
) -> Any:
    value: Any = mapping
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return default
        value = value[key]
    return value


def _is_evidence_blocker(error: Exception) -> bool:
    text = str(error).lower()
    return any(
        token in text
        for token in (
            "leakage",
            "circular",
            "holdout",
            "lineage",
            "evidence",
            "frozen estimate",
            "dependency",
        )
    )


__all__ = [
    "EXIT_BLOCKED",
    "EXIT_ERROR",
    "EXIT_SUCCESS",
    "ProxyWorkflowBlocked",
    "estimate_main",
    "evaluate_main",
    "prepare_main",
    "sensitivity_main",
]
