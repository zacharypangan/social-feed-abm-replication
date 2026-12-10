"""Create-only JSON and run-record helpers for the isolated proxy track."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize a JSON-compatible value for stable content addressing."""

    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_json_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json_object(path: Path) -> Mapping[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, Mapping):
        raise ValueError("{0} must contain a JSON object".format(path))
    return value


def write_json_new(path: Path, value: Any) -> None:
    """Write one formatted JSON artifact without replacing an existing file."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(
            value,
            handle,
            ensure_ascii=True,
            allow_nan=False,
            indent=2,
            sort_keys=True,
        )
        handle.write("\n")


def artifact_hashes(directory: Path) -> Mapping[str, str]:
    root = Path(directory)
    return {
        str(path.relative_to(root)): sha256_file(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }


@dataclass
class ImmutableProxyRun:
    """An incomplete workspace that can be atomically finalized exactly once."""

    working_directory: Path
    final_directory: Path
    finalized: bool = False

    @classmethod
    def begin(
        cls,
        output_root: Path,
        stage: str,
        config_hash: str,
        *,
        now: Optional[datetime] = None,
    ) -> "ImmutableProxyRun":
        if not stage or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for character in stage):
            raise ValueError("proxy run stage must be a safe lowercase name")
        if len(config_hash) != 64 or any(
            character not in "0123456789abcdef" for character in config_hash
        ):
            raise ValueError("config_hash must be a lowercase SHA-256 digest")
        root = Path(output_root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        stamp = (now or datetime.now(timezone.utc)).strftime(
            "%Y%m%dT%H%M%S%fZ"
        )
        name = "{0}_{1}_{2}".format(stamp, stage, config_hash[:12])
        final_directory = root / name
        working_directory = root / (".{0}.incomplete".format(name))
        if final_directory.exists() or working_directory.exists():
            raise FileExistsError(
                "proxy run directory already exists: {0}".format(name)
            )
        working_directory.mkdir()
        return cls(
            working_directory=working_directory,
            final_directory=final_directory,
        )

    def write_json(self, relative_path: str, value: Any) -> Path:
        if self.finalized:
            raise RuntimeError("cannot write to a finalized proxy run")
        relative = Path(relative_path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("proxy artifact path must stay inside the run")
        destination = self.working_directory / relative
        write_json_new(destination, value)
        return destination

    def finalize(self) -> Path:
        """Atomically publish the complete directory on the same filesystem."""

        if self.finalized:
            raise RuntimeError("proxy run was already finalized")
        if self.final_directory.exists():
            raise FileExistsError(self.final_directory)
        os.replace(self.working_directory, self.final_directory)
        self.finalized = True
        return self.final_directory

    def hashes(self) -> Mapping[str, str]:
        if self.finalized:
            return artifact_hashes(self.final_directory)
        return artifact_hashes(self.working_directory)


def source_lineage_id(
    *,
    input_checksums: Mapping[str, Any],
    split_hash: str,
    namespace: str = "paper2022-proxy-lineage-v1",
) -> str:
    return canonical_json_sha256(
        {
            "namespace": namespace,
            "input_checksums": dict(input_checksums),
            "split_hash": split_hash,
        }
    )

