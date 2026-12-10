#!/usr/bin/env python3
"""Prepare one strict, sanitized ACL2017 observed-Phi case artifact."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import List, Optional


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.observed_acl2017 import (  # noqa: E402
    preprocess_acl2017_case,
)


EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2


class _Paper2022ObservedArgumentParser(argparse.ArgumentParser):
    """Reserve exit 2 for evidence blocking, not malformed invocation."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "{0}: error: {1}\n".format(self.prog, message))


def main(argv: Optional[List[str]] = None) -> int:
    parser = _Paper2022ObservedArgumentParser(
        description=(
            "Reconstruct strict hourly Phi for one configured paper2022 case "
            "without writing raw ACL2017 identifiers."
        )
    )
    parser.add_argument("--config", required=True, help="Strict paper2022 JSON config")
    parser.add_argument("--case", required=True, help="Configured case_name")
    parser.add_argument(
        "--output-dir",
        required=True,
        help="New output directory; the command refuses an existing directory",
    )
    parser.add_argument(
        "--dataset-dir",
        help=(
            "Optional local ACL2017 dataset directory containing label.txt, "
            "source_tweets.txt, and tree/"
        ),
    )
    args = parser.parse_args(argv)

    try:
        result = preprocess_acl2017_case(
            config_path=_repository_path(args.config),
            case_name=args.case,
            output_directory=_repository_path(args.output_dir),
            repository_root=REPO_ROOT,
            dataset_directory=(
                _repository_path(args.dataset_dir) if args.dataset_dir else None
            ),
        )
    except Exception as exc:  # CLI boundary: map execution/config errors to code 1.
        print("paper2022 observed preprocessing failed: {0}".format(exc), file=sys.stderr)
        return EXIT_ERROR

    print(
        "paper2022 observed preprocessing {0}: {1} ({2})".format(
            result.status, result.case_name, result.output_directory
        )
    )
    if result.blockers:
        for blocker in result.blockers:
            print("blocked: {0}: {1}".format(blocker.code, blocker.message))
    return EXIT_SUCCESS if result.exit_code == EXIT_SUCCESS else EXIT_BLOCKED


def _repository_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


if __name__ == "__main__":
    raise SystemExit(main())
