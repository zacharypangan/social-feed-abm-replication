#!/usr/bin/env python3
"""Run strict two-case Paper-2022 recalibration and write an immutable record."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import shlex
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022 import (  # noqa: E402
    Paper2022Config,
    Paper2022RecalibrationResult,
    run_paper2022_recalibration,
)


DEPENDENCIES = ("networkx", "numpy", "scipy", "scikit-learn", "matplotlib")
EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2


class _RecalibrationArgumentParser(argparse.ArgumentParser):
    """Reserve exit 2 for evidence blocking, not malformed CLI input."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "{}: error: {}\n".format(self.prog, message))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _RecalibrationArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="Paper-2022 JSON config with a recalibration block",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Override the create-only recalibration output root",
    )
    args = parser.parse_args(argv)

    config_path = _resolve_input_path(args.config)
    try:
        raw_bytes = config_path.read_bytes()
        raw_config = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(raw_config, Mapping):
            raise ValueError("the root JSON value must be an object")
    except Exception as error:
        print("Paper-2022 recalibration config error: {}".format(error), file=sys.stderr)
        return EXIT_ERROR

    config_hash = _canonical_hash(raw_config)
    output_root = _output_root(args.output_root, raw_config)
    try:
        run_dir = _create_run_directory(output_root, config_hash)
    except Exception as error:
        print(
            "Could not create immutable recalibration directory: {}".format(error),
            file=sys.stderr,
        )
        return EXIT_ERROR

    command = [sys.executable, str(Path(__file__).resolve())]
    command.extend(
        sys.argv[1:] if argv is None else [str(value) for value in argv]
    )
    created_at = datetime.now(timezone.utc).isoformat()
    exit_code = EXIT_ERROR
    error_record: Optional[Mapping[str, Any]] = None
    result: Optional[Paper2022RecalibrationResult] = None

    try:
        _write_json_new(run_dir / "config_snapshot.json", raw_config)
        _write_json_new(
            run_dir / "command.json",
            {
                "argv": command,
                "shell_command": " ".join(
                    shlex.quote(value) for value in command
                ),
            },
        )
        config = Paper2022Config.from_dict(raw_config)
        result = run_paper2022_recalibration(config)
        serialized_result = result.to_dict()
        _write_json_new(run_dir / "recalibration_result.json", serialized_result)
        _write_json_new(
            run_dir / "observed_inputs.json",
            serialized_result["observed_inputs"],
        )
        if result.calibration is not None:
            case_logs = run_dir / "case_logs"
            case_logs.mkdir()
            for case_name in result.case_names:
                case_result = result.calibration.results_by_case[case_name]
                _write_json_new(
                    case_logs / "{}.json".format(case_name),
                    case_result.to_dict(),
                )
            _write_json_new(
                run_dir / "best_parameters.json",
                {
                    case_name: {
                        "parameters": dict(
                            result.calibration.results_by_case[
                                case_name
                            ].best_parameters
                        ),
                        "score": result.calibration.results_by_case[
                            case_name
                        ].best_score,
                    }
                    for case_name in result.case_names
                },
            )
        exit_code = (
            EXIT_SUCCESS if result.status == "completed" else EXIT_BLOCKED
        )
    except Exception as error:
        error_record = {
            "status": "error",
            "error_type": type(error).__name__,
            "message": str(error),
            "traceback": traceback.format_exc(),
        }
        _write_json_new(run_dir / "error.json", error_record)
        exit_code = EXIT_ERROR

    runtime = _runtime_record()
    _write_json_new(run_dir / "runtime.json", runtime)
    manifest = {
        "schema_version": "1.0",
        "created_at": created_at,
        "status": (
            "error"
            if error_record is not None
            else ("blocked" if exit_code == EXIT_BLOCKED else "completed")
        ),
        "execution_status": (
            "error"
            if error_record is not None
            else (
                "completed"
                if result is not None and result.status == "completed"
                else "not_executed"
            )
        ),
        "claim_eligibility": (
            "execution_error"
            if error_record is not None
            else (
                "calibration_completed_not_replication_claim"
                if result is not None and result.status == "completed"
                else "evidence_blocked"
            )
        ),
        "evaluation_counts": (
            None
            if result is None
            else result.metadata.get("evaluation_counts")
        ),
        "exit_code": exit_code,
        "run_directory": str(run_dir.resolve()),
        "config_path": str(config_path.resolve()),
        "config_hash_sha256": config_hash,
        "command": command,
        "git": _git_record(REPO_ROOT),
        "runtime": runtime,
        "data_checksums": _input_checksums(raw_config, config_path),
        "assumption_ids": _assumption_ids(raw_config, result),
        "artifact_hashes": _artifact_hashes(run_dir),
    }
    _write_json_new(run_dir / "manifest.json", manifest)

    if error_record is not None:
        print(
            "Paper-2022 recalibration failed; structured error written to {}".format(
                run_dir
            ),
            file=sys.stderr,
        )
    elif exit_code == EXIT_BLOCKED:
        print(
            "Paper-2022 recalibration blocked by unresolved evidence; record: {}".format(
                run_dir
            )
        )
    else:
        print("Paper-2022 recalibration completed; record: {}".format(run_dir))
    return exit_code


def _resolve_input_path(path: Path) -> Path:
    if path.is_absolute():
        return path
    cwd_candidate = Path.cwd() / path
    if cwd_candidate.exists():
        return cwd_candidate
    return REPO_ROOT / path


def _output_root(
    override: Optional[Path],
    raw_config: Mapping[str, Any],
) -> Path:
    if override is not None:
        root = override
    else:
        reporting = raw_config.get("reporting", {})
        configured = None
        if isinstance(reporting, Mapping):
            configured = reporting.get("recalibration_output_root")
            if configured is None:
                base = reporting.get("output_root", reporting.get("output_dir"))
                if base:
                    configured = str(Path(str(base)) / "recalibration")
        root = (
            Path(str(configured))
            if configured
            else Path("outputs/paper2022/recalibration")
        )
    return root if root.is_absolute() else REPO_ROOT / root


def _create_run_directory(
    output_root: Path,
    config_hash: str,
    now: Optional[datetime] = None,
) -> Path:
    timestamp = (now or datetime.now(timezone.utc)).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )
    run_dir = output_root / "{}_{}".format(timestamp, config_hash[:12])
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(exist_ok=False)
    return run_dir


def _runtime_record() -> Mapping[str, Any]:
    versions = {}
    for dependency in DEPENDENCIES:
        try:
            versions[dependency] = importlib.metadata.version(dependency)
        except importlib.metadata.PackageNotFoundError:
            versions[dependency] = None
    return {
        "python": sys.version,
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "dependencies": versions,
    }


def _git_record(repository_root: Path) -> Mapping[str, Any]:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repository_root),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repository_root),
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return {"sha": sha, "dirty": bool(status.strip()), "status_porcelain": status}
    except (OSError, subprocess.CalledProcessError) as error:
        return {"sha": None, "dirty": None, "error": str(error)}


def _input_checksums(
    raw_config: Mapping[str, Any],
    config_path: Path,
) -> Mapping[str, str]:
    paths = {config_path.resolve()}
    for key, value in _walk_key_values(raw_config):
        if not isinstance(value, str):
            continue
        normalized_key = key.lower()
        if not (
            normalized_key.endswith("_path")
            or normalized_key.endswith("_file")
            or normalized_key in {"path", "file"}
        ):
            continue
        if "output" in normalized_key or "dashboard" in normalized_key:
            continue
        candidate = Path(value)
        candidates = (
            [candidate]
            if candidate.is_absolute()
            else [REPO_ROOT / candidate, config_path.parent / candidate]
        )
        for resolved in candidates:
            if resolved.is_file():
                paths.add(resolved.resolve())
                break
    return {
        str(path): _sha256_file(path)
        for path in sorted(paths, key=str)
    }


def _walk_key_values(value: Any) -> Iterable[Tuple[str, Any]]:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            yield str(key), nested
            yield from _walk_key_values(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _walk_key_values(nested)


def _assumption_ids(
    raw_config: Mapping[str, Any],
    result: Optional[Paper2022RecalibrationResult],
) -> List[str]:
    identifiers: List[str] = []
    for path, row in _walk_mapping_paths(raw_config, ""):
        status = row.get("status", row.get("provenance"))
        if isinstance(status, str) and status in {"assumed", "unresolved"}:
            identifiers.append(path.lstrip("."))
    if result is not None:
        for blocker in result.blockers:
            prefix = str(blocker).split(":", 1)[0].strip()
            if prefix and " " not in prefix:
                identifiers.append(prefix)
    return list(dict.fromkeys(identifier for identifier in identifiers if identifier))


def _walk_mapping_paths(
    value: Any,
    prefix: str,
) -> Iterable[Tuple[str, Mapping[str, Any]]]:
    if isinstance(value, Mapping):
        yield prefix, value
        for key, nested in value.items():
            nested_prefix = "{}.{}".format(prefix, key) if prefix else str(key)
            yield from _walk_mapping_paths(nested, nested_prefix)
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            yield from _walk_mapping_paths(
                nested,
                "{}[{}]".format(prefix, index),
            )


def _artifact_hashes(run_dir: Path) -> Mapping[str, str]:
    hashes: Dict[str, str] = {}
    for path in sorted(run_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            hashes[str(path.relative_to(run_dir))] = _sha256_file(path)
    return hashes


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_new(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


if __name__ == "__main__":
    raise SystemExit(main())
