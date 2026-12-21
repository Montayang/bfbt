"""Content verification shared by multifactor studies and portfolio hand-offs."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

import polars as pl

from bfbt.data.hashing import canonical_json_bytes, content_sha256, sha256_file
from bfbt.research.multifactor.panel import MultifactorError


def write_json(path: Path, value: object) -> None:
    temporary = path.with_name(path.name+".tmp")
    with temporary.open("wb") as stream:
        stream.write(canonical_json_bytes(value)+b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def inventory(directory: Path, *, exclude: tuple[str, ...] = ("manifest.json",)) -> dict[str, dict[str, object]]:
    result = {}
    for file in sorted(directory.rglob("*")):
        if file.is_file() and file.relative_to(directory).as_posix() not in exclude:
            relative = file.relative_to(directory).as_posix()
            result[relative] = {"sha256": sha256_file(file), "bytes": file.stat().st_size}
    return result


def verify_inventory(directory: Path, parts: dict[str, dict[str, object]]) -> None:
    root = directory.resolve()
    for name, part in parts.items():
        rel = PurePosixPath(name)
        if not name or rel.is_absolute() or ".." in rel.parts or "\\" in name:
            raise MultifactorError("UNSAFE_ARTIFACT_PATH")
        path = (root/name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size != part["bytes"] or sha256_file(path) != part["sha256"]:
            raise MultifactorError(f"ARTIFACT_MISSING_OR_TAMPERED:{name}")


def load_study(directory: Path, *, expected_manifest_sha256: str | None = None) -> dict[str, object]:
    path = directory/"manifest.json"
    if not path.is_file():
        raise MultifactorError("PARTIALLY_PUBLISHED_STUDY")
    if expected_manifest_sha256 and sha256_file(path) != expected_manifest_sha256:
        raise MultifactorError("STUDY_MANIFEST_TAMPERED")
    manifest = json.loads(path.read_text())
    if manifest.get("schema_version") != "multifactor-research/v1":
        raise MultifactorError("UNKNOWN_STUDY_SCHEMA")
    if manifest["run_id"] != "mf-"+content_sha256(manifest["identity"])[:24] or directory.name != manifest["run_id"]:
        raise MultifactorError("STUDY_DIRECTORY_IDENTITY_MISMATCH")
    if manifest["result_hash"] != content_sha256(manifest["files"]):
        raise MultifactorError("STUDY_RESULT_HASH_MISMATCH")
    verify_inventory(directory, manifest["files"])
    required = {"resolved_config.json", "summary.json", "input_manifest.json", "plan.json", "signal_manifest.json",
                "metrics_summary.parquet", "metrics_by_fold.parquet", "metrics_by_phase.parquet",
                "report.html", "report.en.html", "report.zh-CN.html"}
    if not required <= set(manifest["files"]):
        raise MultifactorError("INCOMPLETE_STUDY_INVENTORY")
    spec = json.loads((directory/"resolved_config.json").read_text())
    panel = json.loads((directory/"input_manifest.json").read_text())
    summary = json.loads((directory/"summary.json").read_text())
    signal = json.loads((directory/"signal_manifest.json").read_text())
    if content_sha256(spec) != manifest["identity"]["spec_hash"] or content_sha256(panel) != manifest["identity"]["panel_hash"]:
        raise MultifactorError("STUDY_INPUT_IDENTITY_MISMATCH")
    if summary["status"] != manifest["status"] or summary["run_id"] != manifest["run_id"] or signal["run_id"] != manifest["run_id"]:
        raise MultifactorError("STUDY_STATUS_OR_SIGNAL_MISMATCH")
    if not set(signal["partitions"]) <= set(manifest["files"]):
        raise MultifactorError("UNVERIFIED_SIGNAL_PARTITION")
    return manifest


def prediction_scan(directory: Path, manifest: dict[str, object]) -> pl.LazyFrame:
    from bfbt.research.multifactor.rolling import PREDICTION_SCHEMA
    files = [directory/name for name in manifest["files"] if name.endswith("/predictions.parquet")]
    return pl.scan_parquet(files) if files else pl.DataFrame(schema=PREDICTION_SCHEMA).lazy()
